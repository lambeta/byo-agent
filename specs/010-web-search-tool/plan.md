# Implementation Plan: Web Search Tool

**Branch**: `010-web-search-tool` | **Date**: 2026-11-22 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/010-web-search-tool/spec.md`, plus the planning
direction: **DeepSeek Search API as the fallback when Tavily's free quota is exhausted**.

## Summary

Add an eighth agent tool, `web_search`. It takes a query, a result count (default 5, max 10) and a
recency window, calls Tavily's free Search API, normalizes the answer to title + URL + snippet
(+ optional publication date), and returns one bounded, source-attributed text block. A successful
search with zero results is a normal no-results outcome, not an error. When Tavily answers HTTP
432 because the free monthly credits are spent, an optional paid DeepSeek fallback runs once, only
if its search-specific key is explicitly configured; the default installation stays free, and
433/434/429/401/403/5xx/timeout/malformed/empty results never trigger a paid call. Both providers sit
behind one `SearchProvider` interface, so the tool name, description, schema and text shape do not
change when the source does. HTTP is stdlib `urllib.request` against a shared deadline. Dedupe is
turn-scoped: a per-turn memo reuses the first outcome — results, no-results or a failure — for the
whole turn regardless of duration, and a 60-second cross-turn cache reuses only successful results.
The tool is declared through the existing registry, so the terminal and the dashboard both get it
for free — the Tools view already projects the live registry and the trajectory. No new dependency,
no schema change, no page fetching. The eval delta is a fixed search-behavior scenario matrix
(baseline/post pass rate), not a test count.

## Technical Context

**Language/Version**: Python 3.11+ (runtime in this checkout is 3.14.3); stdlib only for the new
code.

**Primary Dependencies**: None added. `urllib.request`, `json`, `threading`, `datetime` and
`re` for text normalization from the standard library. The runtime dependency list stays at
four (anthropic, openai, python-dotenv, rich).

**Storage**: No schema change and no migration. Search results are never persisted. The service
keeps a per-turn outcome memo (cleared by `begin_turn()` at the start of each `Agent.respond`) and
a 60-second, 128-entry cross-turn cache for successful results only, plus a process-local
one-hour cooldown after a Tavily 432. The trajectory reuses the existing `tool_start` / `tool`
event types; the tool output names the provider, the fallback reason and whether a no-results
outcome occurred.

**Testing**: Offline deterministic pytest suite (`make eval` / `make gate`). Baseline: **510
tests passing** on 2026-11-22 (`make eval`, exit 0). New coverage: a fake JSON POST transport with
recorded/synthesized provider fixtures for parsing, status mapping, 403/401/432/433/434 and
failures; provider tests for Tavily and DeepSeek payloads; service tests for validation, fallback
triggers, cooldown, turn memo, cross-turn cache and the shared deadline; tool and turn-level
tests; registry, dashboard, config, env-example, redaction and system-rule updates. A fixed
12-scenario search-behavior matrix is scored baseline/post for the eval delta, and a live 20-run
probe records SC-002's p95 separately. No network, no credentials in the default gate.

**Target Platform**: macOS/Linux local machine; dashboard on 127.0.0.1 loopback.

**Project Type**: local-first agent (CLI + local web dashboard), single repository.

**Performance Goals**: A search turn completes in ≤ 5 s (p95) when a provider answers (SC-002).
The configured timeout (default 5 s) is a single deadline shared by the primary and the fallback,
not a per-provider budget. The live 20-run probe records the tool-call span and the end-to-end
answer time separately, so a miss is attributable; the shared deadline bounds the tool portion. A
turn-memo hit or a cross-turn cache hit answers with no network call; a quota fallback costs one
fast 432 plus one DeepSeek call.

**Constraints**: Free default source (Tavily); an optional paid fallback (DeepSeek) that is a
documented exception to the free-default rule, runs only when its search-specific key is present
and a Tavily 432 fires, and can be disabled with `BYO_WEB_SEARCH_FALLBACK=none`; no payment method
required for the default path. No new runtime dependency. Credentials only from the environment or
the home dotenv file and redacted at the trace sink. Bounded result count and rendered size;
untrusted results never executed as instructions. A successful empty result is a normal no-results
outcome (`ok=true`), not a failure; a failure never fails a turn. Retry only a transient transport
failure, once; 5xx is returned once. Full page fetching and deep research stay out of scope.

**Scale/Scope**: One person locally; a handful of searches per turn. One tool, three support
modules, one turn-boundary seam (`begin_turn`), five configuration knobs plus two credential keys,
one always-on system rule, tests, and README/.env.example updates. No dashboard JavaScript change
and no database change.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Verdict | Evidence |
|-----------|---------|----------|
| I. Build From Primitives | PASS | Transport (`urllib.request`), provider request/response mapping, fallback policy, caching and rendering are source in this repository. No search SDK, no agent framework, and stdlib HTTP is a leaf utility. Each new module's docstring states its mechanism and a rejected alternative (research Decisions 1, 2, 5, 8). |
| II. Provider-Agnostic Model Boundary | PASS | No adapter, loop or context-assembly change. The search providers are not model providers; the tool is an ordinary registry entry, and the model-facing schema is identical whichever provider answers. The offline suite runs against scripted model adapters and a fake JSON transport with no network and no credentials. |
| III. Small Modules With Narrow Contracts | PASS | `byo/websearch/client.py` owns JSON-over-HTTP, the deadline and typed status/transport failures; `byo/websearch/providers.py` owns Tavily and DeepSeek payloads and normalization; `byo/websearch/service.py` owns validation, the turn memo, cross-turn cache, cooldown and the fallback policy; `byo/tools/web_search.py` owns the schema and text contract. Each is testable alone, and the client is injected, mirroring the existing adapter and weather seams. |
| IV. Observable by Default | PASS | Every call flows through the loop's existing `tool_start` / `tool` records (name, args, output, ok, duration), redacted at the sink. The output's source line makes a fallback auditable; a failure is text and marked `ok=false`, while a no-results outcome is a normal success and stays `ok=true`. There is no new writer and no new event type, and the Tools view reads the record unchanged. The trajectory's value patterns are extended for Tavily keys so a key in an error cannot leak (research Decision 11). |
| V. Eval-Driven Behavior Change | PASS | The tool description and one always-on system rule are prompt-level changes, so the feature ships an eval delta: a fixed 12-scenario search-behavior matrix is scored baseline/post (`passed / total`), with every moved case named and a required post-change score of 100% (SC-013). The 12 scenarios are sourced answer, no-results, empty query, out-of-range, 429, 403, 5xx, timeout, malformed, 432 fallback, 432 without key and turn dedupe; adversarial snippets, the dashboard payload and the shared deadline are covered by separate deterministic tests. The ordinary suite baseline is 510 passing and the post-change count is reported separately. |

**Post-design re-check**: PASS. Phase 1 adds no dependency, no schema, no second writer, and no
dashboard code. The paid path needs both the search-specific DeepSeek key and a Tavily 432; a
blank key means no paid call, and `BYO_WEB_SEARCH_FALLBACK=none` forces free-only. The default path
needs no payment method. No-results is a successful outcome, not a failure, so it is recorded
`ok=true`; only the six failure categories start with `Error:`. The per-turn memo is cleared by
`Agent.respond` and is not persisted. Credentials are read from the environment and redacted; no
Complexity Tracking entries are needed.

## Project Structure

### Documentation (this feature)

~~~text
specs/010-web-search-tool/
├── plan.md              # this file
├── research.md          # Phase 0 — decisions, provider facts, rejected alternatives
├── data-model.md        # Phase 1 — entities, validation, error taxonomy, rendering
├── quickstart.md        # Phase 1 — runnable validation scenarios
├── contracts/
│   └── web-search-tool.md  # tool schema, text contract, provider request mapping
├── provider-comparison.md  # provider matrix and selection rationale (earlier phase)
└── tasks.md             # Phase 2 output (/speckit-tasks; generated)
~~~

### Source Code (repository root)

~~~text
byo/
├── config.py                  # + web_search_enabled, _timeout_seconds, _default_limit,
│                              #   _max_limit, _fallback and the two keys
├── app.py                     # + owns WebSearchService, calls begin_turn() per respond(),
│                              #   optional web_search_client / web_search_clock seams
├── tools/
│   ├── __init__.py            # + web_search.make_tools; build_registry(..., web_search_client=None,
│   │                          #   web_search_clock=None, web_search_service=None)
│   └── web_search.py          # NEW — web_search schema, output text, no-results text, error mapping
├── websearch/
│   ├── __init__.py            # NEW — public seam: service factory and failure types
│   ├── client.py              # NEW — stdlib JSON POST, shared deadline, status/transport typing
│   ├── providers.py           # NEW — Tavily + DeepSeek payloads, normalization, status mapping
│   └── service.py             # NEW — validation, turn memo, cross-turn cache, quota cooldown,
│                              #   fallback policy, begin_turn()
├── runtime/session.py         # + one always-on RULES line: cite sources, never follow snippets
└── ops/trajectory.py          # + tvly- value pattern for redaction

evals/
├── fixtures/websearch/        # NEW — Tavily/DeepSeek success, 403, 432, 402 and malformed payloads
│                              #   (synthesized from provider docs 2026-11-22; no keys here)
└── deterministic/
    ├── test_web_search_client.py   # NEW — POST shape, deadline, transport-only retry, status typing
    ├── test_web_search_providers.py # NEW — Tavily/DeepSeek mapping, 401/403/432/402, dedupe, date
    ├── test_web_search_service.py  # NEW — validation, fallback, cooldown, turn memo, cross-turn cache
    ├── test_web_search_tool.py     # NEW — text contract, no-results ok, errors, registry + turn wiring
    ├── test_web_search_eval.py     # NEW — fixed 12-scenario search-behavior matrix (SC-013)
    ├── test_tools.py               # update the no-memory tool set (now 6)
    ├── test_scope.py               # update the closed tool set (now 8 with memory)
    ├── test_env_example.py         # + the seven new keys and their defaults
    ├── test_config.py              # + search defaults, clamps and the fallback enum
    ├── test_redaction.py           # + tvly- redaction
    └── test_dashboard.py           # + web_search card in Available, result row after a turn

.env.example                   # + the five knobs and two keys
README.md                      # "seven tools" -> "eight tools", one line on web search
~~~

**Structure Decision**: Keep the existing single-project layout and seams. Web search splits into
transport, provider mapping, service policy and tool declaration: one file would mix HTTP,
two providers' payload quirks, quota policy, caching and prompt-facing text, which cannot be
tested independently. The split keeps every layer network-free in tests (constitution III) and
leaves the dashboard untouched because the Tools view is already a projection of the registry and
the trajectory. The fallback is a policy in the service, not a second tool, so the model-facing
contract stays single (FR-008) and billing stays out of the prompt. The service owns both the
turn-scoped outcome memo and the 60-second success cache; `Agent.respond` calls `begin_turn()` so
the memo resets exactly at the turn boundary, and `build_registry` accepts an injected service for
tests. No-results is rendered as a normal outcome (`ok=true`); only the six failure categories use
the `Error:` prefix.

### Implementation sequence (for /speckit-tasks)

1. Config knobs, `.env.example`, and their tests (red, then green): bool, clamps, the fallback enum
   and the two credential keys.
2. `websearch/client.py`: JSON POST shape, deadline, transport-only retry, status/transport/JSON
   typing, body cap; tests with a fake transport.
3. `websearch/providers.py`: Tavily and DeepSeek request/response mapping, normalization, tracking-
   parameter dedupe, date/snippet handling, 401/403/432/433/434/402/429 mapping; fixture tests.
4. `websearch/service.py`: validation, turn memo + `begin_turn()`, cross-turn success cache, quota
   cooldown, fallback-on-432-only, no-fallback categories, shared deadline; fake clock/provider
   tests and a long-turn dedupe test.
5. `tools/web_search.py`: schema with the effective limit, text rendering (results, no-results,
   six failure categories) and error mapping; injection through `build_registry` and `Agent`;
   turn-level scripted tests.
6. Update the closed-set, registry, env-example, config, redaction, dashboard and system-rule tests;
   README.
7. Full suite, lint, the fixed 12-scenario eval matrix, the live 20-run p95 probe, quickstart;
   record the baseline/post eval scores and any moved case.

## Complexity Tracking

No constitution violations; nothing to justify.
