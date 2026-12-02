# Phase 0 Research: Context Auto-Compaction

**Date**: 2026-12-02  
**Feature**: `013-context-auto-compaction`  
**Outcome**: the two reference products' mechanisms are understood and the adopt/reject
decisions are recorded below; no NEEDS CLARIFICATION remains in `spec.md`.

## References

- Hermes Agent (Nous Research): <https://github.com/NousResearch/hermes-agent>, especially
  `agent/context_compressor.py`, `agent/context_compressor_prompt_rules.py`,
  `agent/context_compressor_tail.py`, `agent/context_compressor_prune.py`,
  `agent/micro_compaction.py`, `agent/context_engine.py`, and
  `agent/conversation_compression.py`.
- Hermes compaction write-ups: <https://hermes-agent.ai/blog/hermes-agent-token-overhead>,
  <https://hermes-agent.nousresearch.com/marketplace/llmslim>, and
  <https://hermes-agent.nousresearch.com/marketplace/memlock>.
- DeepSeek Harness packages (local install, v0.2.1-rc.3):
  `@deepseek-ai/dsh-compaction`, `@deepseek-ai/dsh-compaction-basic`,
  `@deepseek-ai/dsh-compaction-tool-result-pruner`, `@deepseek-ai/dsh-command-compact`,
  and `@deepseek-ai/dsh-token-meter`.
- Cross-harness comparison: <https://developer.aliyun.com/article/1783628>.
- Pi's compaction (prior art for byo): `contextTokens > contextWindow - reserveTokens`,
  message-boundary tails, structured summary, append-only `CompactionEntry`.
- byo seams: `byo/loop/agent.py`, `byo/loop/trim.py`, `byo/loop/types.py`,
  `byo/runtime/session.py`, `byo/app.py`, `byo/config.py`, `byo/ops/trajectory.py`,
  `byo/ops/turn_detail.py`, `byo/ops/dashboard.py`, and `byo/db.py`.

The feature is deliberately narrower than any of these products. byo has a small,
provider-agnostic loop, an in-memory working history with a turn cap, a JSONL trajectory,
and a deterministic offline eval suite. The research therefore borrows the parts that
survive without a session event log, a gateway, background automation, or a large-window
tokenizer.

## How Hermes compacts

**Trigger.** The in-agent compressor defaults to 50% of the context window and raises the
floor to 75% for windows below `512_000` tokens. `threshold_tokens` and per-model
`model_thresholds` can override it. The effective window subtracts the output reservation:
`effective_window = context_length - max_tokens`, then `floor(effective_window *
threshold_percent)` is clamped so it never becomes a trigger at or above the window; the
floor is capped at `_MIN_CTX_TRIGGER_RATIO = 0.85`. A gateway also compacts at 85% on the
way in — two independent lines of defense.

**Shape.** Protect a fixed head (the first 3 messages: system plus the first turn), protect
a recent tail by token budget, and compress the middle. The cut point moves so a
`tool_call` and its `tool_result` are kept or dropped together. The tail is walked
newest-first; `tail_mode="lean"` uses a small budget (`LEAN_TAIL_FLOOR_TOKENS = 10_000`,
`LEAN_TAIL_CAP_TOKENS = 25_000`, never more than 20% of the window) and guarantees at least
one real user message (`min_tail_user_messages = 1`).

**Stage 1 — free pruning.** No model call. Identical old tool results are replaced by
`[Duplicate tool output — same content as a more recent call]`; old tool results over
`_PRUNE_MIN_CHARS = 200` become a one-line summary of tool name, arguments, and outcome;
the pending tool round is spared so the model does not repeat side effects or answer
blind; just-loaded skill bodies get a reload marker; stale images are retired; the tool-call
arguments themselves are never rewritten. Proactive pruning is episodic and only fires when
it can reclaim at least `proactive_prune_min_reclaim_tokens = 4096`, because every prune
breaks the prompt cache.

**Stage 2 — summary.** An auxiliary model writes a structured handoff into these sections:
`Historical Task Snapshot`, `Goal`, `Constraints & Preferences`, `Completed Actions`
(numbered, each as `N. ACTION target — outcome [tool: name]`), `Active State`, `Blocked`,
`Key Decisions` (with why), `Errors & Fixes`, `Resolved Questions`, `Relevant Files`,
`Critical Context`, and `Unverified / Working Hypotheses`. The historical snapshot must
reflect the user's most recent unfulfilled input. The update instruction merges into the
existing summary: preserve what is still true, continue action numbering, move finished
items, remove only clearly obsolete material.

**User words and anchors.** Lean mode adds `## User Messages (verbatim, newest first)` with
a 24,000-character budget (4,000 per message), and a mechanically extracted `## Anchor
Index` (PR numbers, commit SHAs, paths, error strings; 7,000-character budget). The anchors
are produced by regex, not by the model, so `a3f9c2e` cannot drift to `a3f9c2f`.

**Epistemic stance.** Compression tends to drop qualifiers first. Hermes adds an
`## Unverified / Working Hypotheses` section with the rule `UNVERIFIED: <claim> — <basis>`
and cites arXiv:2608.06953. The rule is interpolated only into the summarizer prompt, never
into the system prompt or the persisted handoff prefix.

**Failure handling.** Summary failure enters a 600-second cooldown, with a 60/300/900-second
timeout ladder; after repeated failures a deterministic fallback summary is used. A distinct
summary model whose window is smaller than the main model causes compaction to re-trigger on
every turn, so the threshold is lowered to the summary model's window and the user is told
how to fix the configuration. Anti-thrash checks verify that a compaction actually cleared
the threshold.

**Continuity.** The original session is archived, not deleted; compacted messages remain
searchable with `session_search`. The same session id is kept, and later compactions update
the previous summary instead of rewriting the original messages.

## How DeepSeek Harness compacts

**Seam.** `ctx.compaction` is an abstract service with `compactIfNeeded` (automatic
`pressure` or `context-overflow` triggers), `compactNow` (explicit), and `compactRegion`
(caller-chosen range). A successful run appends `compaction/start`, a `compaction/summary`,
and `compaction/end`; the selected surface range is replaced by one `user/message` carrying
the summary and `surfaceOp {op: 'replace', startSeq, endSeq}`. The original events stay in
the session log, so replay reproduces the compacted conversation deterministically.

**Trigger.** `thresholdRatio: 0.8` and `headroomTokens: 65536` by default, with
`threshold = floor(min(W * 0.8, W - O - B))` where `W` is the window, `O` the request output
budget, and `B` the headroom. `retainRatio: 0.16` of `(W - O)` (or an absolute
`retainTokens`) keeps the recent tail. `maxTokens` defaults to the headroom. A
`context-overflow` rejection bypasses the threshold and retention rules and performs one
maximal balanced head reduction, then retries once after the surface generation advances.

**Pruning.** `dsh-compaction-tool-result-pruner` replaces the middle of each oversized text
tool result with `\n\n[... tool result middle pruned ...]\n\n`, keeping
`thresholdChars: 8192`, `headChars: 4096`, and `tailChars: 1024` at the defaults. It works
on Unicode code points, is replay-safe, and runs only after the pressure trigger — never
below the threshold. It can reclaim enough to skip summarization entirely.

**Summary.** The summarizer is a separate `ctx.llm.stream()` call that replays the system,
tools, and shadowed messages to reuse the provider's hot prefix, then appends a frozen
instruction as the final user message. The instruction asks for
`Primary Request and Intent`, `Key Technical Concepts`, `Files and Code`,
`Errors and Fixes`, `Pending Jobs`, `Current Work`, `Next Step`, and `Critical Context`,
in terse bullets, preserving exact paths, commands, error strings, identifiers, numbers,
and signatures. The checkpoint is wrapped in `<compacted-summary>` tags and prefixed with a
preamble that tells the next model this is established background, not a message to
acknowledge.

**Replay and commands.** The summary is a log event and the replacement is a surface
operation; the checkpoint is not a synthetic dialogue turn in the product UI. `/compact` is
a command that is log-only and never enters model history; it is rejected while a turn is
running or a compaction is active.

**Token meter.** `ctx.tokenMeter.measure(session, requestHeader?)` is a replay-aware,
deterministic estimate with a fixed heuristic of four characters per token plus structural
overhead. It deliberately underestimates CJK text and JSON schema, reuses provider-reported
usage only when the canonical request envelope matches exactly, and exposes
`contextPressure` (`pressureTokens`, `projectedTokens`, `contextWindow`) and
`contextBreakdown` (system, tools, messages).

**Known limits.** No system-prompt, tool-schema, or session-prefix shrinking; no splitting
of an indivisible node; overflow recovery only for normalized `CONTEXT_WINDOW_EXCEEDED`;
summary failure leaves the over-budget history intact; default ratios are not corpus-tuned;
the heuristic is not a tokenizer; manual compaction is idle-only.

## Where the products agree and where they differ

| Concern | Hermes | DeepSeek Harness | byo decision |
|---|---|---|---|
| Trigger | 50% default, 75% floor for small windows, gateway 85% | `min(80%, W - O - B)` | `min(fraction, W - O - headroom)`, default 80% |
| First defense | free prune of tool results and duplicates | free head/middle/tail prune | free deterministic prune, then summary |
| Recent tail | token budget, at least one user message | `retainRatio` of `W - O` | token budget with floor/cap, current request + latest result guaranteed |
| Summary | structured sections, lean user quotes + anchors | structured sections, exact identifiers | structured sections + verbatim user messages + anchors |
| Update | merge into previous summary | merge into previous summary | one running summary, updated in place |
| Failure | cooldown ladder, deterministic fallback | warning, leave over-budget history | deterministic fallback, no repeated model attempts in the turn |
| Originals | archived and searchable | session log, replayable | stored transcript and trajectory unchanged |
| Visibility | preflight/status message | `compaction` events + `/compact` report | one trajectory event + terminal/dashboard notice |
| Manual action | available | `/compact` | out of scope in v1 |

## Decisions

### Decision 1: Compact in two layers; do not pay for a summary first

**Decision**: Run a deterministic, model-free reduction of old tool output first. Call the
summarization model only if the request is still above the trigger threshold. If reduction
alone brings the request under the threshold, record a prune-only compaction and stop.

**Rationale**: Tool results dominate an agent's context. Hermes clears them before paying
for a summary, DSH's pruner can make summarization unnecessary, and pi truncates tool
results to 2,000 characters. This also keeps the common tool-heavy turn fast and cheap.

**Alternatives considered**: Summarize first, then prune the summary (wastes a model call
and loses exact tool detail); prune on every request (breaks the prompt cache and adds
latency for no benefit); only rely on the existing 2,000-character `shrink` (too coarse and
does not handle duplicates or aggregate growth).

### Decision 2: Use a threshold with an explicit reply reserve and safety headroom

**Decision**: Trigger when the estimate exceeds
`min(floor(W * fraction), W - reply_reserve - safety_headroom)`, rejecting a configuration
in which the reply reserve and headroom leave no usable room. `reply_reserve` is the
request's `max_tokens`; `safety_headroom` is a small configurable margin. Default
`fraction = 0.80`.

**Rationale**: A fraction alone is unsafe when the output budget is large relative to a
small window. Hermes subtracts `max_tokens`; DSH subtracts both the output budget and a
headroom (`B`). The explicit subtraction makes the policy testable at the window boundary.

**Alternatives considered**: Fixed token threshold (does not travel across models); 85%
gateway trigger (too late for a reply); 50% default (too eager for byo's short turns, and
would make normal conversations pay for compaction).

### Decision 3: Keep a token-budget tail, not a fixed exchange count

**Decision**: Retain the most recent exchanges that fit a tail budget derived from the
window, clamped by a documented floor and cap, and always retain the current user request
and the latest tool result needed to continue. The tail budget is configurable; a recent
exchange count remains available as a fallback for users who prefer turns over tokens.
Never cut inside a tool call/result pair.

**Rationale**: A fixed count of exchanges is wrong when one exchange is 40,000 tokens and
another is 300. Hermes and DSH both size the tail by tokens; Hermes additionally guarantees
at least one real user message. The current request and latest tool result are the model's
only way to continue the step.

**Alternatives considered**: Keep four exchanges verbatim (the current spec default; can
retain a huge result and blow the budget); keep the last N messages (can split a tool pair);
keep nothing recent (guarantees the model repeats work).

### Decision 4: Write a structured handoff, not a free-form paragraph

**Decision**: The summary uses a fixed section order:
`Goal`, `Constraints & Preferences`, `Progress` (completed, in progress, blocked),
`Key Decisions` (each with why), `Active State` (files, commands, test status),
`Errors & Fixes` (exact error text and the fix), `Open Questions`,
`Critical Context` (values, identifiers, configuration), and
`Unverified / Working Hypotheses`. Empty sections say `None.`; the model must not invent.

**Rationale**: Hermes, DSH, Claude Code, and pi converge on nearly the same sections. The
convergence is evidence that these are the fields a continuation actually needs. The
active state and exact errors are the two fields most often lost by free-form summaries.

**Alternatives considered**: One prose paragraph (hard to test and easy to omit decisions);
a JSON summary (more brittle to generate, harder to read in a trace); copying Hermes's full
section list (too large for byo's small windows — `Detailed Session Log`, `Resolved
Questions`, and `Last Dropped Turns` are unnecessary here).

### Decision 5: Preserve the user's words and exact anchors deterministically

**Decision**: The compaction prompt must include every real user message from the compacted
range verbatim, newest first, up to a configured character budget, and the compactor must
extract an anchor index by regex: file paths, commit SHAs, PR/issue numbers, commands,
error strings, URLs, and numeric values. The anchor list is injected into the summarizer
prompt and stored with the summary; the model is told to use those strings verbatim. User
messages that are synthetic scaffolding (system reminders, tool scaffolding) are excluded.

**Rationale**: The user's own words are the highest-authority record of intent, and models
paraphrase identifiers. Hermes's lean mode exists specifically because a model turned
`a3f9c2e` into `a3f9c2f`. Regex extraction is cheap and deterministic, so it belongs outside
the model.

**Alternatives considered**: Trust the model to copy identifiers (unacceptable drift);
store only the summary (loses exact wording); quote every message without a budget (can
re-inflate the context).

### Decision 6: Separate hypotheses from facts

**Decision**: Require `## Unverified / Working Hypotheses` with
`UNVERIFIED: <claim> — <basis>` entries, and require empty sections to say `None.`. The
prompt must state that an uncertain claim is never restated as fact.

**Rationale**: Compression sheds qualifiers first, turning "the timeout is probably in the
retry wrapper" into "the timeout is in the retry wrapper". That changes the next model's
behavior. Hermes treats this as a named failure mode and cites arXiv:2608.06953.

**Alternatives considered**: Rely on the model's judgment (the failure is systematic, not
random); omit uncertain material entirely (loses the investigative thread).

### Decision 7: One running summary, merged on every compaction

**Decision**: Keep one summary per session. On a later compaction, pass the previous
summary and the newly compacted range to the summarizer and ask it to merge: keep what is
still true, continue action numbering, move finished work to completed, remove only clearly
obsolete material. Do not re-summarize the original messages.

**Rationale**: Hermes and DSH both update rather than rewrite. Re-summarizing originals
costs more and loses earlier detail; chaining summaries without merging compounds loss.

**Alternatives considered**: Re-summarize everything from the original transcript (more
tokens, worse fidelity); append a second summary block (the model sees two competing
handoffs).

### Decision 8: Bound the summary and verify that it shrank

**Decision**: The summary has a configured token budget (derived from the window, with a
documented ceiling) and must be smaller than the content it replaces. After the summary is
inserted, re-estimate the request; if it is still above the trigger, reduce deterministically
(tail oldest-first, then summary text with an explicit marker). If the irreducible minimum
still cannot fit, report the limit rather than sending an oversized request.

**Rationale**: A summary is not automatically small. DSH rejects a summary that does not
shrink its source; Hermes gives the summary an explicit budget; the existing byo failure
mode is a request that still does not fit after the "fix".

**Alternatives considered**: Trust the model's length (unreliable); hard-truncate the
summary at a character count (can cut mid-identifier; a marker plus deterministic reduction
is safer).

### Decision 9: Fail over deterministically and stop retrying within the turn

**Decision**: If the summary request fails, times out, is rate-limited, or returns empty,
build a deterministic fallback summary from the same sections using the anchors and the
user messages, then continue. After one failed summary attempt in a turn, do not call the
summarization model again in that turn; a new turn may try once more. A compaction failure
never fails the turn.

**Rationale**: Hermes uses a cooldown ladder and a deterministic fallback; DSH logs a
warning and keeps the latest durable surface. byo turns are short and user-driven, so a
per-turn attempt budget is simpler than wall-clock cooldowns and is deterministic in tests.
Without the stop, every subsequent model request in the turn would pay for another failing
summary call.

**Alternatives considered**: Retry every request (cost and latency storm); fail the turn
(contradicts the feature); silently skip compaction (request still over budget).

### Decision 10: The summary request must fit the summarization model

**Decision**: Use the main model by default. If a smaller summary model is configured, its
input window must be able to hold the summarization request; if it cannot, use the main
model, and if neither can, use the deterministic fallback. This is checked at request time,
not only at startup.

**Rationale**: Hermes documents that an auxiliary model with a smaller window than the main
model makes compaction fail or re-trigger on every turn. A summary model that cannot read
the transcript is worse than no summary model.

**Alternatives considered**: Always use the configured small model (can fail silently);
require a startup equality check (the transcript size is not known until runtime).

### Decision 11: Make compaction episodic and prompt-cache aware

**Decision**: Deterministic pruning runs only when the trigger fires and only when it
reclaims a meaningful amount (a documented token threshold, default 4,096 or 5% of the
window, whichever is smaller). The summary is inserted once at the compaction point as a
single derived-context block. Do not rewrite earlier context on every request.

**Rationale**: Every change to the prefix invalidates provider prompt-cache reuse. Hermes
makes proactive pruning episodic for this reason; DSH notes that a replacement invalidates
cache from the first shadowed token. Compaction should be a rare, visible event, not a
per-request optimization.

**Alternatives considered**: Prune on every request (cache churn, higher latency); insert a
fresh summary each turn (same problem, plus cost).

### Decision 12: Represent the summary as derived context, never as a dialogue turn

**Decision**: Insert the summary as a clearly labeled derived-context block
(`<compacted-summary>...</compacted-summary>` or an equivalent typed block) in the request.
It is not a user or assistant message in the visible conversation, and it must not be
counted as one. The current user request remains the last user message.

**Rationale**: Hermes and DSH both wrap the checkpoint and warn that later text can be read
as background; `memlock` documents "instruction smuggling/decay" when a synthetic summary
is mistaken for a turn. byo's `Message` type has only user/assistant roles, so the
implementation needs a distinct block type (or a labeled block) rather than reusing a user
message.

**Alternatives considered**: A user-role message containing the summary (looks like the
person said it, can be trusted as an instruction); prepend to the system prompt (changes
instructions and invalidates the system prefix every time); a fake assistant message (same
problem plus dialogue pollution).

### Decision 13: Normalize context-length errors and retry exactly once

**Decision**: Adapters classify provider context-length failures into one typed error kind
(or one documented attribute on the existing error). On that kind, bypass the normal
threshold and retention rules, perform one maximal balanced reduction, and retry the request
exactly once. Any other error follows the existing failure path. A second rejection reports
the concrete limit and leaves the session usable.

**Rationale**: DSH normalizes recognizable context-limit failures to
`CONTEXT_WINDOW_EXCEEDED` and retries once; Hermes and pi have the same one-retry rule. The
proactive threshold is an estimate; this is the safety net. Retrying more than once risks a
loop and duplicate tool side effects.

**Alternatives considered**: String-match the provider message in the loop (adapter-specific
and brittle); retry indefinitely (loop); no retry (one estimation error kills the turn).

### Decision 14: Record one event with both phases and a replayable summary reference

**Decision**: One trajectory event per compaction, with `trigger`, `phase`
(`prune-only` or `summarized`), `before_tokens`, `after_tokens`, `prune_reclaimed_tokens`,
`affected_range`, `duration_ms`, `outcome` (`ok`, `fallback`, `irreducible`), and either the
summary text or a reference to the stored summary. The dashboard projects it onto the turn;
the terminal prints a one-line notice. The summary itself is stored in the trajectory or
conversation store, never only in memory.

**Rationale**: DSH separates compaction start/summary/end events for replay; byo's
trajectory is JSONL and replayable, so one event with explicit fields is enough. The
existing `RECORDED` set and turn-detail projection need the new kind.

**Alternatives considered**: Separate start/end events (more state, no benefit for a
single-threaded turn); log-only text (not machine-readable); store only a hash (cannot
explain the change).

### Decision 15: Leave originals untouched, and store the derived summary separately

**Decision**: Compaction never rewrites the stored conversation, trajectory, or memories.
The summary is an additional derived artifact with a coverage range. Later turns use the
compacted working context plus new messages; the stored transcript still exposes the
original detail.

**Rationale**: This is a project principle (observable by default, no silent data loss) and
matches Hermes (archive/search) and DSH (session log + surface operation). It also makes
replay and debugging possible.

**Alternatives considered**: Delete or rewrite old messages (irreversible, breaks audit);
store the summary only in memory (lost on restart).

### Decision 16: Keep the existing history-turn cap out of scope

**Decision**: Do not change `Session.bound()` or the `history_turns` cap in this feature.
Compaction operates on the working context the session retains. Covering turns that the cap
already dropped is a separate change; note it as a known limitation and a follow-up.

**Rationale**: Replacing the cap changes session-memory semantics, persistence, and the
dashboard's notion of a conversation; it is a larger product decision than "don't overflow
the window". The cap also keeps byo's working set small, so the overflow path is mostly
intra-turn and large-message pressure. Mixing the two changes would make the compaction
eval ambiguous.

**Alternatives considered**: Fold dropped turns into the running summary before `bound()`
trims them (the right long-term fix, but it needs a persisted transcript and a retention
policy); remove the cap entirely (unbounded memory and cost).

### Decision 17: Reject these borrowed mechanisms for v1

**Decision**: Do not add a manual `/compact` command, summary editing, cross-session
memory consolidation, remote encrypted compaction blobs, session-id migration, a gateway
trigger, or an LLM-based pruner.

**Rationale**: Manual compaction is useful but needs a command surface and user education;
byo is single-process and automatic only in this version. Encrypted remote blobs are a
provider-specific Codex mechanism. Session-id migration exists in Hermes because compaction
creates a new session; byo keeps one session and one summary. A gateway does not exist in
byo. LLM-based pruning duplicates the summarizer and loses exact tool output.

**Alternatives considered**: Include `/compact` now (scope creep; the spec's automatic path
is the requested feature); migrate session ids (no need without a session event log).

### Decision 18: Keep the summarizer's instructions above the transcript

**Decision**: Put the summarizer's instructions in a fixed system-level message and serialize
the compacted range as delimited data in the user slot. Do not replay raw tool results as
instructions. The summary schema, the no-invention rule, the uncertainty rule, and the
redaction rule live in that fixed instruction and cannot be changed by transcript content.

**Rationale**: Hermes puts the instructions in the system slot and treats the compacted turns
as data; the `memlock` critique shows what happens when a checkpoint is mistaken for an
instruction. DSH appends a frozen instruction to a replayed transcript, which preserves the
cache but still exposes the summarizer to injected text. byo's summarizer is a one-off call,
so a dedicated system prompt plus a serialized transcript is simpler and safer, at the cost
of not reusing the main conversation's cache prefix.

**Alternatives considered**: Replay raw messages with an appended instruction (cache benefit,
higher injection risk); put the instruction after the transcript in the same user message
(weaker hierarchy); trust the model to distinguish data from instructions (not a guarantee).

### Decision 19: 密钥脱敏复用现有边界,在写入前统一执行

**Decision**: 压缩摘要、锚点清单与压缩事件在写入轨迹或会话存储之前,MUST 通过与其它轨迹记录
相同的现有密钥脱敏边界(同一套脱敏规则与调用点);不引入压缩专用的第二套脱敏逻辑。脱敏发生在
持久化与仪表盘投影之前,因此首页与轮次详情看到的永远是已脱敏的内容;发送给模型的摘要文本不做
脱敏改写,以免破坏锚点的逐字要求(锚点的逐字保真针对标识符,而非凭据;若锚点本身命中脱敏规则,
以脱敏优先并在事件中可观测)。

**Rationale**: FR-015 要求“与每条其它轨迹记录相同的脱敏边界”。项目已有统一的脱敏边界,复用它
既满足宪法 IV(observable by default)又避免两套规则漂移;把脱敏放在持久化前,保证原始消息不改
写(FR-012)的同时,存储层永不出现凭据。

**Alternatives considered**: 压缩专用脱敏规则(与主边界漂移,漏脱风险);只在仪表盘展示时脱敏
(存储层仍留凭据,违反 FR-015);对发送给模型的摘要也脱敏改写(破坏锚点逐字性,且模型本就看过
原文)。

## Proposed defaults

| Setting | Default | Basis |
|---|---|---|
| Enabled | true | feature is opt-out, like DSH `auto: true` |
| Trigger fraction | 0.80 | DSH; spec default |
| Effective trigger | `min(fraction * W, W - max_tokens - headroom)`; must be positive | Hermes subtracts output; DSH subtracts headroom |
| Headroom | `min(8,192, max(1,024, 10% of W))` tokens | small-window safe; DSH uses 65,536 for large windows |
| Tail budget | `clamp(15% of W, 2,048, 16,384)` tokens | Hermes lean 10K–25K; DSH 16% of `W - O`; scaled down for byo |
| Tail minimum | current request + latest tool result + at least one real user message | Hermes `min_tail_user_messages = 1`; feature requirement |
| Summary budget | `clamp(10% of W, 512, 4,096)` tokens | Hermes summary 2K–10K; byo windows are smaller |
| Prune threshold | tool result over 8,192 chars | DSH `thresholdChars`; Hermes 200-char demotion is too aggressive for byo |
| Prune head/tail | 4,096 / 1,024 chars | DSH defaults |
| Prune minimum reclaim | `min(4,096 tokens, 5% of W)` | Hermes `proactive_prune_min_reclaim_tokens` |
| Summary attempts | 1 per turn | simpler than Hermes's time cooldown; deterministic in tests |
| Emergency retries | 1 | DSH `maxOverflowRetries: 1`; Hermes/pi same |

These are starting values; the eval suite (SC-002, SC-003, SC-004) is the arbiter. They are
configuration, not constants in the loop.

## Eval plan

Baseline must be recorded before implementation with `make eval`; the known red baseline
from spec 012 (23 failures: live_api 6, map 2, map_api 6, map_scale 1, turn_detail 8) is
not caused by this feature and must be reported separately.

A new offline test module, `evals/deterministic/test_compaction.py`, drives a fake adapter
with a declared small window and a deterministic token estimate. Scenarios:

1. Below threshold: zero compaction events, zero summarization calls.
2. Tool-heavy turn: duplicate and oversized results are pruned; request fits; prune-only
   event; no summarization call.
3. Prune insufficient: summary runs; current request and latest tool result are intact;
   next request fits.
4. Decision recall: a decision from before the cut is reflected in the follow-up answer.
5. Anchor fidelity: paths, SHAs, error strings, and numbers from the compacted range are
   present verbatim in the summary or anchors.
6. User words: every real user message in the range is quoted verbatim within budget;
   synthetic scaffolding is excluded.
7. Tool pairing: after the cut, no orphaned call or result; request is accepted by the fake
   validator.
8. Summary failure: fallback summary is used, turn completes, exactly one summarization
   attempt in the turn.
9. Oversized summary: deterministic reduction with a marker; request fits.
10. Provider rejection: one emergency compaction, one retry; a second rejection yields an
    actionable message and the session accepts the next turn.
11. Non-context error: no compaction, no retry, existing error path.
12. Disabled: today's behavior, no summary requests.
13. Unknown window: conservative default applies; configuration error paths fail at
    startup.
14. Irreducible item: actionable limit; no crash; session usable.
15. Visibility: trajectory and dashboard show one event with trigger, phases, before/after,
    range; originals remain retrievable.
16. Prompt-cache discipline: between compactions, the request prefix is unchanged; a prune
    only happens at the trigger and only when it reclaims enough.
17. Injection: a compacted tool result contains instructions aimed at the summarizer; the
    summary keeps its schema, does not follow them, and still redacts secrets.
18. 压缩率(对应 SC-003 与 FR-007):压缩后被替换部分(摘要加确定性裁剪所替换的内容,在超限
    部分上度量,不含逐字保留的最近交互)至少比原内容小 50%。
19. 事实与约束保留(补齐 SC-004 的覆盖):压缩前建立的事实与约束清单,在压缩后的跟进回答中
    至少 90% 被正确反映;与场景 4 的“决定回忆”合计构成 SC-004 的完整度量。
20. 首页可视组件(对应 FR-010/FR-011 的 Overview 要求):发生过压缩的会话在仪表盘首页
    (Overview)呈现压缩上下文可视组件,数值与轨迹事件一致;未压缩会话呈现空态或不渲染。

## Requirement mapping

| Requirement | Decisions |
|---|---|
| FR-001, FR-002, FR-003 | 2, 10, 13 |
| FR-004 | 3, 7 |
| FR-005 | 4, 5, 6 |
| FR-006 | 3, 12, 13 |
| FR-007 | 8 |
| FR-008 | 9, 10 |
| FR-009 | 7, 9 |
| FR-010, FR-011 | 12, 14 |
| FR-012 | 15 |
| FR-013 | 13 |
| FR-014 | 2, 3, 8, 9 |
| FR-015 | 15, 19 |
| FR-016 | Eval plan |
| FR-017 (deterministic reduction) | 1, 11 |
| FR-018 (anchors) | 5 |
| FR-019 (verbatim user messages) | 5 |
| FR-020 (episodic/cache) | 11 |
| FR-021 (instruction hierarchy) | 18 |

## Open items for the plan phase

- Where the hook lives: `run_loop` needs a pre-request preparation callable (wider than the
  current `trim`), or `app.py` prepares messages before each iteration. The former keeps
  the fit guarantee inside the loop; the latter keeps the loop small.
- The token estimator: start with a conservative characters-per-token heuristic with a CJK
  adjustment, calibrated by provider-reported input usage when available.
- The typed block: add a `SummaryBlock` to `byo/loop/types.py` and render it as a labeled
  user-role text block for providers that accept only user/assistant roles, while keeping
  it out of the visible chat log.
- The `ModelError` surface: add a `ContextLength` kind or a boolean attribute; adapters
  normalize their provider messages.
- The storage location for the summary: trajectory event plus a session field, or a new
  table in `byo/db.py`; the event must remain replayable without the in-memory summary.
- The dashboard projection: `byo/ops/turn_detail.py` and `byo/ops/dashboard.py` need the
  new event kind and a compact notice;`dashboard.py` 的 Overview(首页)数据载荷还需为压缩上下文
  可视组件提供聚合字段(压缩次数、最近一次压缩的触发原因、阶段与前后大小)。
- Configuration keys and `.env.example` updates; invalid combinations (trigger below
  retained tail, summary budget above trigger, headroom above window) fail at startup.
