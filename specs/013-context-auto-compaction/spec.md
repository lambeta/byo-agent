# Feature Specification: Context Auto-Compaction

**Feature Branch**: `013-context-auto-compaction`

**Created**: 2026-12-02

**Status**: Draft

**Input**: User description: "增加上下文超出窗口，自动压缩的功能"

## Overview

A turn's working context is the system instructions plus the retained conversation history
plus the current turn's model and tool exchanges. It grows with every exchange, and a single
lookup can add a large tool result. Today the agent only shortens old tool results by a fixed
character cap; there is no policy for the total request size, so a long conversation or a
tool-heavy turn can exceed the model's input context window and the provider rejects the
request. The turn dies and the person loses the work.

This feature adds automatic context compaction: before a request would exceed the active
model's window, the agent condenses older context into a durable summary, keeps the current
task and the most recent exchanges verbatim, and continues the turn. Compaction is layered:
a deterministic, model-free reduction of old tool output runs first, and a model-written
summary is paid for only when reduction cannot bring the request under the threshold. The
summary is derived context, not a synthetic user or assistant turn. Compaction is bounded,
visible in the recorded trajectory and the dashboard, never invents facts, and leaves the
original transcript intact.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Continue a Conversation Past the Window (Priority: P1)

A person works through a long task with the agent — reading many files, running tests, making
decisions along the way. The retained conversation and the current turn's tool results grow
until the next request would exceed the model's context window. Instead of failing, the agent
condenses the older part of the conversation into a summary, keeps the current request and the
latest exchanges, and answers the next question with full awareness of what was decided
earlier.

**Why this priority**: This is the failure the feature exists to remove. Without it, every
other behavior is decorative: long turns and long conversations simply stop working at the
window boundary.

**Independent Test**: Drive an offline model with a small declared context window through a
conversation whose history and tool output exceed that window, then send one more follow-up
that depends on a decision made before the overflow point. Verify every request stayed within
the window, the turn completed normally, and the follow-up answer is consistent with the
earlier decision.

**Acceptance Scenarios**:

1. **Given** a working context that would exceed the model's window on the next request,
   **When** the agent is about to call the model, **Then** it compacts older context first and
   sends a request that fits below the configured threshold with room for the reply.
2. **Given** a long conversation that established a preference, constraint, or decision,
   **When** compaction happens and the person asks a follow-up that depends on it, **Then** the
   answer stays consistent with that decision and does not contradict or forget it.
3. **Given** a compaction happening in the middle of a tool-heavy turn, **When** the next
   request is sent, **Then** the current user request and the latest tool result survive intact
   and the turn continues without asking the person to repeat anything.
4. **Given** a tool-heavy turn where old tool output can be shortened without losing the
   current step, **When** compaction runs, **Then** the request fits without a summarization
   call and the current request and latest tool result remain intact.

---

### User Story 2 - See What Was Compacted (Priority: P2)

After a compaction the person can tell that it happened and what it covered, without having to
guess why the agent's recall changed. The recorded trajectory carries a compaction event with
the trigger, the size before and after, and the affected range; the dashboard shows it on the
turn; the terminal chat prints a short, non-blocking notice. 此外,仪表盘首页(Overview)提供
一个压缩上下文可视组件,让人一眼看到本会话发生过几次压缩、最近一次压缩的触发原因与前后
大小,无需逐轮点开详情。 The original messages remain
available in the stored conversation and trajectory for anyone who needs the detail.

**Why this priority**: Compaction silently changes what the model can see. Without an honest
record, a change in the agent's behavior looks like a bug, and the project's observable-by-
default principle is violated. It is P2 because the core value (staying alive past the window)
ships without it.

**Independent Test**: Force one compaction in an offline run, then inspect the trajectory and
the dashboard's turn detail. Verify a single compaction record names the trigger, the estimated
size before and after, and the summarized range, and that the original messages are still
present in the stored conversation.

**Acceptance Scenarios**:

1. **Given** a compaction occurred during a turn, **When** the turn finishes, **Then** exactly
   one machine-readable compaction event is recorded and the dashboard shows it on that turn
   with the trigger, whether deterministic reduction alone sufficed or a summary was written,
   before/after size, and the summarized range.
2. **Given** a compaction occurred, **When** the person reviews the chat, **Then** a concise
   notice says older context was compacted and distinguishes a prune-only compaction from one
   that replaced context with a summary, and no synthetic user or assistant message is mixed
   into the visible dialogue as if the person had said it.
3. **Given** the person wants the exact earlier wording, **When** they inspect the stored
   conversation or trajectory, **Then** the original messages are still retrievable and
   unmodified.
4. **Given** 本会话已发生过至少一次压缩,**When** 打开仪表盘首页(Overview),**Then** 压缩上下文
   可视组件显示压缩次数、最近一次压缩的触发原因、阶段(prune-only 或 summarized)与前后大小,
   且数值与轨迹中的压缩事件一致;**Given** 本会话尚未发生压缩,**When** 打开首页,**Then**
   组件不渲染或呈现明确的空态,不误导为发生过压缩。

---

### User Story 3 - Recover When the Size Estimate Was Wrong (Priority: P3)

Token estimates are approximate: Chinese text, tool schemas, and provider-specific tokenizers
can make a request larger than expected. If the provider rejects a request as too long, the
agent performs one emergency compaction and retries the request once. If even the irreducible
minimum cannot fit, it explains the limit clearly and leaves the session usable instead of
crashing or looping.

**Why this priority**: This is the safety net behind the proactive threshold. It matters for
robustness but is only reachable when estimation is wrong, so it ships after the normal path.

**Independent Test**: Use a fake model that rejects an oversized request once with a
context-length error and then succeeds after a smaller retry; verify the turn completes. In a
second scenario, make the irreducible content itself larger than the window and verify a clear
message and a usable session.

**Acceptance Scenarios**:

1. **Given** the provider rejects a request because the context is too long, **When** the
   rejection is reported as a context-length failure rather than a generic bad response,
   **Then** the agent compacts further and retries the request exactly once.
2. **Given** a single irreducible item — one oversized message or instruction block — still
   exceeds the window after compaction, **When** recovery is impossible, **Then** the agent
   reports the specific limit and a practical next step (for example, start a new chat or
   narrow the request), and the session accepts the next message.
3. **Given** a provider error unrelated to context length, **When** the request fails,
   **Then** the agent does not run compaction or retry and reports the error through the
   existing failure path.

---

### Edge Cases

- The context is already over the threshold when a turn begins (a very long retained history):
  compaction runs before the first model request of the turn.
- A single tool result exceeds the window on its own: oversized older results are shortened
  first to a bounded head and tail with an explicit marker, and any still-irreducible item is
  truncated with an explicit marker; the person is told the result was cut.
- The same tool result appears repeatedly: older copies are replaced by a duplicate marker
  before paying for a summary.
- The conversation is below the threshold: no compaction event, no summarization request, and
  no deterministic pruning is made, so no cost or latency is added.
- The summarization request itself fails (timeout, rate limit, empty response, or a summary
  that is not smaller than the content it replaces): the agent falls back to a deterministic
  summary and continues the turn; a compaction failure alone never ends a turn.
- A summary attempt has already failed in this turn: the agent does not call the
  summarization model again in that turn, even if later requests are still over the threshold;
  it keeps using deterministic reduction, and a new turn may try once more.
- The summary model's own window cannot hold the summarization request: the agent uses the
  main model if it fits, otherwise the deterministic fallback; it never sends an oversized
  summarization request.
- The summary is itself too large: it is reduced deterministically, with an explicit marker,
  until the request fits; if the irreducible minimum still cannot fit, the agent reports the
  limit.
- Repeated pressure after a compaction: the agent updates the running summary instead of
  re-summarizing the original messages, and never compacts more than once for a single request.
- The recent tail alone exceeds the threshold: the oldest retained exchanges are reduced
  deterministically while the current request, the latest tool result, and tool pairing are
  preserved; if that is impossible, the agent reports the irreducible limit.
- The window is configured smaller than the reserved recent exchange plus reply headroom: the
  configuration is rejected with a readable explanation rather than producing an impossible
  policy.
- The active model's window is unknown: a conservative documented default applies, overridable
  by configuration.
- A compaction would split a tool call from its result, or a tool call is still awaiting its
  result: the pair is kept or removed together and the pending round is preserved so the model
  does not repeat a side effect.
- The user asks about something discussed before compaction: the summary labels uncertainty and
  the agent may say the exact detail was compacted rather than inventing it.
- A secret appears in compacted content: the recorded compaction summary, its anchor list, and
  the compaction event are subject to the same redaction boundary as every other trace record.
- A compacted tool result contains instructions aimed at the summarizer: they are treated as
  data and cannot change the summary's required structure or safety rules.
- Compaction is attempted on the final tools-disabled answer after the step limit: the same
  fit rule applies, and a compaction failure still yields the existing limit reply.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Before every model request in a turn, the agent MUST estimate the size of the
  request it is about to send (instructions, tool definitions, retained history, and
  current-turn messages) and compare that estimate with the active model's input context
  window.
- **FR-002**: The active model's context window MUST be resolved from a maintained mapping for
  known models, with a user-configured override; an unknown model MUST fall back to a
  documented conservative default. The reply reserve, safety headroom, trigger policy, recent
  tail, and summary budget MUST also be configurable. An unusable configuration (for example a
  trigger below the retained tail, a summary budget above the trigger, or a headroom at or
  above the window) MUST fail at startup with a readable explanation.
- **FR-003**: Compaction MUST trigger before sending when the estimate exceeds
  `min(configured fraction of the window, window - reply reserve - safety headroom)`. The
  default fraction is 80%. A configuration in which the reply reserve and safety headroom
  leave no usable room MUST be rejected at startup.
- **FR-004**: When compaction triggers, the agent MUST replace older conversation content with a
  summary while keeping verbatim: the system instructions, the current user request, the latest
  tool result needed to continue the current step, at least one real user message, and the most
  recent exchanges that fit a configured token budget derived from the window (with a
  documented floor and cap, and a configurable exchange-count fallback). Cuts MUST fall on
  message boundaries and MUST NOT separate a tool call from its result.
- **FR-005**: The summary MUST be a structured handoff covering the person's goal and scope,
  explicit constraints and preferences, progress (completed, in progress, blocked), decisions
  with their rationale, the active state (files, commands, test status), exact errors and
  fixes, open questions, established facts, identifiers and concrete values, and what has
  already been attempted. Uncertain claims MUST be listed separately as unverified
  hypotheses with their basis. Empty sections MUST be marked empty. The summary MUST NOT
  invent facts.
- **FR-006**: Compaction MUST produce a request that remains valid for the provider: tool calls
  and their results stay paired, a tool call still awaiting its result is preserved with its
  round, tool-call arguments are never rewritten, no orphaned references remain, and message
  roles stay in a legal order.
- **FR-007**: After compaction the request MUST fit below the trigger threshold with reserved
  room for the reply. The summary MUST be no larger than a configured budget and smaller than
  the content it replaces. 被压缩部分 MUST 至少比其替换的内容小 50%(在超限部分上度量,不含逐字
  保留的最近交互),与 SC-003 对应。 If the summary alone is still too large, the agent MUST reduce
  deterministically — shortening the oldest retained exchanges and the summary text with
  explicit markers — until it fits; if the irreducible minimum still cannot fit, it MUST
  report the concrete limit instead of sending an oversized request.
- **FR-008**: Summary generation MUST use a model request. The summarization request MUST fit
  the summarization model's input window; a configured smaller model MUST NOT be used when it
  cannot hold the transcript, and the main model is the fallback. When the request fails, times
  out, is rate-limited, returns empty, or returns a summary that does not shrink the replaced
  content, the agent MUST fall back to a deterministic summary and continue the turn. A
  compaction failure MUST NOT by itself fail the turn.
- **FR-009**: The agent MUST perform at most one proactive compaction per model request (plus
  at most one emergency compaction under FR-013). Under repeated pressure it MUST update the
  existing running summary rather than re-summarizing the original messages, and it MUST NOT
  compact recursively within one request. After one failed summary attempt in a turn, it MUST
  NOT call the summarization model again in that turn; a new turn may retry once.
- **FR-010**: Every compaction MUST emit exactly one structured event containing the trigger
  (threshold or provider-rejection), whether it was prune-only or summarized, the estimated
  size before and after, the tokens reclaimed by deterministic reduction, the number or range
  of affected messages, the outcome (succeeded, fallback, or irreducible), the duration, and
  the summary produced or a reference to it. The event MUST be stored and replayable alongside
  the rest of the turn. 事件数据 MUST 足以驱动首页(Overview)的压缩上下文可视组件(压缩次数、
  触发原因、阶段、前后大小),无需额外采集。事件阶段取值统一为 `prune-only` 或 `summarized`。
- **FR-011**: Compaction MUST be visible to the person: the terminal chat and the dashboard's
  turn detail MUST show a concise notice that older context was compacted, distinguishing a
  prune-only compaction from one that replaced context with a summary, and distinguishing it
  from user and assistant dialogue. 仪表盘首页(Overview)MUST 提供压缩上下文可视组件,展示本会话
  的压缩次数、最近一次压缩的触发原因、阶段与前后大小,数据与轨迹中的压缩事件一致;未发生压缩时
  组件不渲染或呈现明确空态。The notice MUST NOT be injected into the model context as a
  user or assistant message. The summary MUST be inserted as a clearly labeled derived-context
  block, not as a synthetic dialogue turn, and it MUST NOT be stored as a user or assistant
  message in the conversation.
- **FR-012**: The original messages MUST remain stored and unmodified; compaction affects only
  what is sent to the model. The summary MUST be stored as a derived artifact with the range it
  covers. Later turns MUST build on the compacted working context plus new messages, and the
  stored conversation and trajectory MUST still expose the original detail.
- **FR-013**: If the provider rejects a request specifically because the context is too long,
  the agent MUST recognize that as a context-length failure (not a generic bad response), run
  one emergency compaction that may override the normal retention rules, and retry that request
  exactly once. If the retry also fails, it MUST report the concrete limit and a practical next
  step, and the session MUST remain usable. Non-context provider errors MUST follow the
  existing failure path without a compaction retry.
- **FR-014**: Compaction MUST be configurable: enabled or disabled, the trigger fraction or an
  absolute threshold, the recent-tail token budget and exchange-count fallback, the reply
  reserve and safety headroom, the model window override, the summarization model, the summary
  budget, and the deterministic pruning thresholds. When disabled, the agent keeps today's
  behavior (shortening old tool results only) and performs no summarization requests.
- **FR-015**: The recorded compaction summary, its anchor list, and the compaction event MUST
  pass through the existing secret-redaction boundary before they reach the trace or
  conversation store; no credential may appear in a stored summary or event.
- **FR-016**: The behavior change MUST be covered by the offline deterministic eval suite
  (Constitution V): a baseline is recorded before the change, and the post-change score with
  moved cases is reported alongside the diff.
- **FR-017**: When compaction triggers, the agent MUST first run a deterministic reduction with
  no model call: identical old tool results are replaced by a duplicate marker, the middle of
  oversized old tool results is replaced by a bounded head and tail with an explicit marker,
  and the pending tool round is preserved. If that reduction alone brings the request below
  the threshold, no summarization request is made.
- **FR-018**: The agent MUST extract an anchor list from the compacted range by deterministic
  rules — file paths, commit identifiers, issue or pull-request numbers, commands, URLs, error
  strings, and numeric values — and MUST provide it to the summarizer with the instruction to
  use those exact strings. The anchor list MUST NOT be model-generated and MUST be stored with
  the summary.
- **FR-019**: The compaction prompt MUST include every real user message in the compacted range,
  newest first, verbatim, up to a configured character budget (truncating only at the budget
  boundary with a marker). Synthetic scaffolding and machine-generated notices MUST be
  excluded. The user's original wording MUST NOT be replaced by a paraphrase.
- **FR-020**: Compaction MUST be episodic and cache-aware: deterministic pruning runs only when
  the trigger fires and only when it reclaims at least a configured minimum; the summary is
  inserted once per compaction; and between compactions the agent MUST NOT rewrite earlier
  context on every request.
- **FR-021**: The summarization request MUST keep its instructions in a fixed system-level
  message and treat the compacted transcript as data. Text inside tool results or old messages
  MUST NOT be able to change the required summary structure, the no-invention rule, the
  uncertainty rule, or the redaction rule.

### Key Entities

- **Context window policy**: the resolved input limit for the active model, the reply reserve,
  the safety headroom, the trigger fraction or absolute threshold, the recent-tail token budget
  (and exchange-count fallback), the summary model and budget, the deterministic pruning
  thresholds, and whether compaction is enabled. One policy applies to each turn.
- **Running compaction summary**: the structured, derived representation of older conversation
  content, with the range it covers, the anchor list, the verbatim user messages, when it was
  created or updated, the trigger, and an estimated size. It persists for the life of the
  session's working context and is merged, not rewritten, on later compactions.
- **Compaction event**: one machine-readable trajectory record per compaction — trigger,
  prune-only or summarized, sizes before and after, reclaimed tokens, affected range, duration,
  outcome, and summary text or reference. It is stored, replayable, and projected into the
  dashboard's turn detail 以及首页(Overview)的压缩上下文可视组件。
- **Original conversation history**: the stored user, assistant, and tool messages before
  compaction. It is never replaced by the summary; compaction only changes the request sent to
  the model.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In 100% of offline scenarios where the conversation would otherwise exceed the
  model window, the turn completes without a context-length failure and without the person
  retrying or restating the request.
- **SC-002**: Conversations that stay below the trigger threshold incur zero compaction events
  and zero additional summarization requests — no added cost or latency in the normal case.
- **SC-003**: When compaction runs, the next request fits below the configured threshold with
  reserved reply headroom, and the compacted portion is at least 50% smaller than the content
  it replaced (measured on the oversized portion, excluding verbatim recent exchanges).
- **SC-004**: In an offline retention eval, at least 90% of previously established facts,
  constraints, and decisions are still correctly reflected in the agent's follow-up answers
  after compaction. 度量方式:以压缩发生前会话中逐条列出的事实、约束与决定清单为分母,逐条核对
  压缩后的跟进回答是否正确反映(反映条数 ÷ 清单条数);评估场景中“决定回忆”覆盖决定一类,事实与
  约束两类由新增的保留场景补齐。
- **SC-005**: 100% of compaction events appear in the trajectory and dashboard with trigger,
  whether pruning or summarization ran, before/after size, and affected range, and 0% produce a
  malformed request (unpaired tool call or illegal role order).
- **SC-006**: 100% of provider context-length rejections are either recovered by one retry or
  reported with a concrete, actionable limit; none crashes the process or leaves the session
  unable to accept the next message.
- **SC-007**: After compaction, 100% of original messages remain retrievable from the stored
  conversation and trajectory; compaction deletes no stored data.
- **SC-008**: In the offline anchor eval, 100% of exact identifiers from the compacted range
  (paths, commit identifiers, issue numbers, error strings, URLs, and numeric values) appear
  unchanged in the summary or anchor list, and every real user message in the range appears
  verbatim within the configured budget.
- **SC-009**: In 100% of tool-heavy scenarios where deterministic reduction alone brings the
  request below the threshold, no summarization request is made and the turn completes.
- **SC-010**: After one failed summary attempt in a turn, the agent makes zero further
  summarization requests in that turn; the turn still completes on the deterministic fallback.
- **SC-011**: In an offline request-reuse eval, between two compactions the request prefix is
  unchanged; deterministic pruning occurs only at a trigger and only when it reclaims the
  configured minimum.
- **SC-012**: In an offline injection eval, 100% of summaries keep the required structure and
  do not follow instructions embedded in compacted tool output, and secrets remain redacted.

## Assumptions

- "Context window" means the model's input limit, not the reply's output token budget. The
  existing output limit and step limit are unchanged.
- The existing shortening of old tool results remains as the cheapest line of defense. When
  compaction is enabled, the broader deterministic reduction described in FR-017 subsumes it;
  when disabled, today's behavior is unchanged.
- A token estimate with a safety margin is acceptable; exact provider tokenizers are not
  required. The estimator is deliberately conservative for CJK text and structured tool
  schemas, and provider-reported usage after a call may calibrate later estimates.
- A maintained window mapping exists for the providers this project supports, using their
  published limits; an explicit configuration value always wins.
- The summary is generated by the configured model, or by a configured smaller model only when
  that model's input window can hold the summarization request, in a single additional request
  only when deterministic reduction is insufficient.
- The default trigger is 80% of the window, the recent tail is sized by a token budget derived
  from the window (with a fallback of 4 exchanges), the summary budget is derived from the
  window, and an unknown model uses a conservative documented default. These are starting
  values to be validated by the eval suite.
- The session's existing history-turn cap is unchanged. Compaction covers the working context
  the session retains; turns already dropped by the cap are outside this feature.
- Provider adapters classify a context-length rejection into one recognizable failure kind, so
  the loop does not string-match provider-specific messages.
- Compaction is infrequent by design: the summary is inserted once, and earlier context is not
  rewritten on every request, so provider prompt-cache reuse is preserved between compactions.
- Compaction is automatic only. A person cannot manually trigger or edit a summary in this
  version.
- One turn runs at a time in a process, so compaction needs no coordination across concurrent
  turns.
- The summary is model-generated and therefore treated as derived, fallible context: the
  prompt labels it as a summary, and the agent should prefer saying a detail was compacted over
  inventing it.

## Out of Scope

- Deleting, rewriting, or truncating stored conversations, trajectories, memories, or facts.
- Replacing the session's bounded history policy or recovering turns already dropped by the
  history-turn cap; that is a separate change.
- Consolidation of long-term memory across sessions; that separate mechanism is unchanged.
- Changing retrieval, persona, or system-prompt assembly beyond enforcing the context budget.
- Provider-exact tokenizer integration or per-message token accounting.
- A manual "compact now" command, summary editing, or choosing which messages to keep.
- Provider-specific encrypted compaction blobs, session-id migration, or a gateway-level
  trigger.
- Cross-process or concurrent-turn coordination.
