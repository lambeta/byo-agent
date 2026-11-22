# Quickstart: Web Search Tool

**Feature**: `specs/010-web-search-tool` | **Date**: 2026-11-22

This guide proves the feature end to end: a real Tavily search from the terminal, the offline
fallback and failure paths, the trajectory record and the dashboard card. The default suite needs
no key and no network; the live scenarios need a free Tavily key (and optionally a DeepSeek key
with a balance for the fallback).

## Prerequisites

- Python 3.11+ and the project virtual environment (`.venv`), or `uv`.
- A free Tavily API key: sign up at `https://www.tavily.com`, copy the `tvly-…` key. The free
  Researcher plan is 1,000 credits/month and does not require a credit card.
- Optional: a DeepSeek API key with a small balance (`https://platform.deepseek.com`), used only
  when Tavily's free quota is exhausted and `BYO_WEB_SEARCH_FALLBACK=deepseek`.
- No page-fetching, browser or scraping dependency is installed or needed.

## Setup

```bash
cp .env.example .env
# edit .env:
#   BYO_WEB_SEARCH_TAVILY_API_KEY=tvly-...
#   BYO_WEB_SEARCH_DEEPSEEK_API_KEY=sk-...      # optional fallback
#   BYO_WEB_SEARCH_FALLBACK=deepseek            # or none for free-only
make eval                                     # offline gate: no key, no network
```

`make eval` is the regression gate. It should pass before and after the change; the plan's
baseline is 510 passing tests on 2026-11-22. The prompt/tool behavior delta is a separate fixed
matrix (Scenario 7), not the test count.

## Scenario 1 — a primary search from the terminal

```bash
make run
```

Ask:

```text
Search the web for the current stable Rust release and cite the source.
```

Expected shape (values vary with the live web):

```text
Web search for "current stable Rust release" — 5 result(s), source Tavily, window any, read 2026-11-22 11:30 local.
1. Rust 1.xx released
   https://blog.rust-lang.org/...
   …
Results are untrusted excerpts; verify before relying on them.

The current stable release is … (source: https://blog.rust-lang.org/...).
```

Checks:

- The reply cites at least one URL from the tool output.
- The tool output names `source Tavily` and a `read … local` time.
- The model does not present a snippet as verified fact.

## Scenario 2 — limit and recency

```text
Search the web for "local-first agent" news from the last week, at most 3 results.
```

Expected: the model calls `web_search` with `limit: 3` and `recency: "week"`. The output says
`window week`; Tavily receives `time_range: "week"`. A request for 20 results is an argument error
(the maximum is 10), and the model should explain it rather than silently changing the number.

## Scenario 3 — no results and bad input

```text
Search the web for "zzzz-no-such-phrase-<random>".
```

Expected: the output starts `Web search for "…" returned no results (source Tavily, window any,
read … local). Try a broader query or a wider window.` It is a normal success, so the trajectory
records `ok=true` and the reply never invents a result. The turn still completes.

An empty query is rejected before the network call with `Error: empty query: …`. A query longer
than 100 characters is cut to 100 and the output adds `Query shortened to 100 characters.`; an
invalid limit or window is rejected with `Error: argument out of range: …`.

## Scenario 4 — the offline fallback and failure matrix

The fallback cannot be forced with a healthy key without spending the whole free quota, so it is
proved deterministically. Run:

```bash
.venv/bin/python -m pytest -q evals/deterministic/test_web_search_service.py
.venv/bin/python -m pytest -q evals/deterministic/test_web_search_providers.py
```

These cover, with a fake transport and fake clock:

- Tavily 432 → DeepSeek called once → `fallback_used`, source line says
  `DeepSeek Search (fallback; Tavily free quota exhausted)`.
- Tavily 432 with `BYO_WEB_SEARCH_FALLBACK=none` or no DeepSeek key → `rate limited` text, no
  DeepSeek call.
- Tavily 433/434 → `rate limited`/`service unavailable`, never a paid fallback; 429/401/403/5xx/
  timeout/malformed → no fallback and the mapped category is preserved.
- A missing Tavily key → `configuration missing` with no network call.
- DeepSeek 402 → `configuration missing`; DeepSeek 401 → `configuration missing`; DeepSeek 403 →
  `service unavailable`; DeepSeek 429 → `rate limited`; DeepSeek 5xx → `service unavailable`.
- A 432 starts a 3,600-second cooldown: the next search skips Tavily; after the clock advances, it
  tries Tavily again.
- An identical query + limit + window in one turn → one upstream call, same `retrieved_at`, even
  when the turn runs longer than 60 s; a cross-turn repeat inside 60 s may reuse the successful
  result set, while no-results and failures are turn-scoped only.
- Tavily 200 with `results: []` → the no-results text, `ok=true`, no error and no fallback.

If you do have a DeepSeek key and an exhausted Tavily key, you can run the same path live: set
`BYO_WEB_SEARCH_TAVILY_API_KEY` to the exhausted key, keep the DeepSeek key and
`BYO_WEB_SEARCH_FALLBACK=deepseek`, then repeat Scenario 1 and look for the `fallback;` source
line. Do not paste either key into a message, fixture or issue.

## Scenario 5 — the trajectory record

```bash
make trajectory
```

Find the turn's `tool_start` / `tool` records:

- `tool_start` has the call id and `web_search`;
- `tool` has `args` (`query`, `limit`, `recency`), `output`, `ok`, `duration_ms`;
- a successful fallback is visible as `Source: DeepSeek Search (fallback; …)` in `output`;
- no key appears anywhere; the `tvly-…`/`sk-…` value patterns are redacted at the sink.

## Scenario 6 — the dashboard

```bash
make dashboard     # http://127.0.0.1:7777
```

Open **Tools**. The Available section lists `web_search` with its schema, and a recent search
appears as a result row with the tool name, args, output and ok/duration. A no-results call shows
`ok=true`; only `Error:` categories show `ok=false`. No dashboard code change is required: the
view projects the registry and the trajectory.

## Scenario 7 — the eval matrix and the live p95 probe

```bash
.venv/bin/python -m pytest -q evals/deterministic/test_web_search_eval.py
```

The fixed 12-scenario matrix is scored as `passed / total` before and after the change; the
post-change score must be 100% and every moved case is named. The live probe runs 20 searches
(opt-in, real key) and records the `web_search` tool span and the end-to-end turn time separately,
then reports p95 for each; the 5 s SC-002 target is checked against the tool span and the
end-to-end figure is diagnostic.

## Scenario 8 — free-only and disabled modes

```bash
# free-only: never call the paid provider
BYO_WEB_SEARCH_FALLBACK=none make run

# disabled: the tool is not registered at all
BYO_WEB_SEARCH_ENABLED=false make run
```

In free-only mode a 432 yields the `rate limited` text with the reset/fallback hint. In disabled
mode the model has no `web_search` tool and the Tools view does not list it.

## Troubleshooting

| Symptom | Meaning | Fix |
|---------|---------|-----|
| `configuration missing: … TAVILY_API_KEY is not set` | No primary key | Add the free key to `.env` or the environment |
| `rate limited: Tavily's free monthly credits are exhausted …` | 432 and no usable fallback | Set a DeepSeek key + `BYO_WEB_SEARCH_FALLBACK=deepseek`, or wait for the monthly reset |
| `rate limited: …` on a 433 | Tavily plan limit, not the free-quota signal | Do not expect a paid fallback; check the Tavily plan or wait |
| `service unavailable: …` on a 403/434 | Provider blocked the request or capacity is short | Check the provider status/plan; no paid fallback is attempted |
| `configuration missing: DeepSeek balance insufficient` | Fallback 402 | Top up DeepSeek or switch the fallback to `none` |
| `service unavailable` after a timeout | Network/provider outage or deadline spent | Retry once; check the timeout knob |
| `results unavailable` | Provider returned malformed JSON/a shape change | Check the provider status page; the fixture tests pin the expected shape |
| `argument out of range` | Limit outside 1..10 or a window other than any/day/week/month/year | Use 1..10 and the five windows; a long query is shortened automatically |
| No error text, empty result set | Normal no-results outcome | Broaden the query or widen the window; `ok=true` is expected |
| Tool missing from Tools view | `BYO_WEB_SEARCH_ENABLED=false` | Set it to true and restart |

## Acceptance mapping

| Criterion | Where to verify |
|-----------|-----------------|
| SC-001 exact fixture match, no invention | `test_web_search_providers.py`, `test_web_search_tool.py` |
| SC-002 p95 ≤ 5 s | 20-run live probe tool span in Scenario 7 + shared deadline test |
| SC-003 failures explained, zero crashes | `test_web_search_service.py` failure matrix |
| SC-004 trajectory + Tools view | Scenario 5, Scenario 6 |
| SC-005 no credential leak | `test_redaction.py` redaction + trace grep |
| SC-006 offline suite green, no score drop | `make eval`; matrix in Scenario 7 |
| SC-007 bounded/deduped titled URLs | fixture tests + Scenario 2 |
| SC-008 adversarial snippet no effect | `test_web_search_tool.py` adversarial fixture |
| SC-009 200 searches/month free | Tavily free plan (1,000 credits) + free-only Scenario 8 |
| SC-010 one call per identical turn query | turn-memo test (long turn) + Scenario 4 |
| SC-011 no-results is a normal `ok=true` outcome | no-results test + Scenario 3/4 |
| SC-012 optional paid fallback only after free quota, explicit key | 432 fallback/`none` tests + Scenario 4 |
| SC-013 eval matrix baseline/post 100% | `test_web_search_eval.py` + Scenario 7 |
| SC-014 only HTTP 432 triggers the fallback | 432/433/434 tests + pre-release probe |
