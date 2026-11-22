# Data Model: Web Search Tool

**Feature**: `specs/010-web-search-tool` | **Date**: 2026-11-22

All entities are in-process, frozen dataclasses unless stated otherwise. Nothing here is
persisted: the database schema, memory stores and trajectory event types do not change.

## Constants

| Name | Value | Meaning |
|------|-------|---------|
| `MAX_QUERY_CHARS` | 100 | Leaves room for the ` after:YYYY-MM-DD` fallback operator within DeepSeek's 128-char cap |
| `TITLE_MAX` | 200 | Rendered title cap; a cut title gets `…` |
| `SNIPPET_MAX` | 300 | Rendered snippet cap; a cut snippet gets `…` |
| `RENDER_MAX` | 6,000 | Whole tool-output cap in characters |
| `CACHE_TTL_SECONDS` | 60 | Cross-turn freshness for a successful identical query; turn reuse is the outcome memo |
| `CACHE_MAX` | 128 | In-process cross-turn cache entries |
| `QUOTA_COOLDOWN_SECONDS` | 3,600 | How long a 432 suppresses the primary |
| `MAX_RESULTS_HARD` | 10 | Spec ceiling, also the config clamp |
| `TRACKING_PARAMS` | `utm_*`, `gclid`, `fbclid`, `msclkid`, `mc_cid`, `mc_eid` | Removed only from the dedupe comparison key; the displayed URL keeps them |

## SearchQuery

The validated request. The query is trimmed and bounded, the bounds are checked, and only then
does a network call happen; an invalid bound returns a failure text without any network call.

| Field | Type | Rules |
|-------|------|-------|
| `text` | `str` | Trimmed; if longer than 100 Unicode chars, cut to 100 and `shortened=True`; 1–100 after the cut; no leading/trailing whitespace |
| `limit` | `int` | 1..`min(settings.web_search_max_limit, 10)`; defaults to `settings.web_search_default_limit` |
| `window` | `Literal["any", "day", "week", "month", "year"]` | Defaults to `any` |
| `shortened` | `bool` | True when the input query was longer than 100 and was visibly truncated |

**Derived values**: `cache_key = (text, limit, window)`; `window_days` = 1 / 7 / 30 / 365 for the
DeepSeek `after:` operator (0 for `any`).

**Rejections** (all category `argument out of range`, except the empty case):

| Input | Category | Network call? |
|-------|----------|---------------|
| `query` missing, not a string, or empty after trim | `empty query` | No |
| `limit` not an integer, < 1, or > the effective max | `argument out of range` | No |
| `recency` not one of the five values | `argument out of range` | No |

A query longer than 100 is **not** rejected: it is cut to 100 and the rendered response adds
`Query shortened to 100 characters.` (spec Edge Cases, FR-005). The cut happens before the
DeepSeek `after:` operator is appended, so the provider query stays within 117 characters.

## SearchResult

One normalized hit; provider-specific fields are dropped here.

| Field | Type | Rules |
|-------|------|-------|
| `rank` | `int` | 1-based position after filtering and dedupe |
| `title` | `str` | Non-empty after whitespace collapse; truncated to 200 chars with `…` |
| `url` | `str` | Absolute `http`/`https` URL with a host, ≤2,048 chars; control chars rejected; longer URLs are dropped, not truncated; fragment and tracking params are preserved in the displayed address |
| `snippet` | `str` | Non-empty after whitespace collapse; truncated to 300 chars with `…` |
| `published` | `date \| None` | Provider date if parseable (RFC 3339 or ISO date); never invented |
| `source` | `str` | `Tavily` or `DeepSeek Search` |

**Invariants**: title, snippet and URL are always present; a hit missing any is dropped. Duplicate
comparison keys collapse to the first occurrence. Results with a non-web scheme are dropped. At
most `limit` results survive; more are truncated and `SearchResponse.truncated` is set. `rank` is
assigned after dedupe, so it is contiguous from 1.

**URL comparison key**: lowercase the scheme and host, ignore the fragment, remove
`TRACKING_PARAMS`, sort the remaining query parameters and strip a single trailing slash from an
empty path. The displayed URL keeps the fragment and tracking parameters exactly as returned, so
FR-005's exact-match rule holds; only the comparison key is canonicalized.

## ProviderResult

What a provider returns before the service decides the outcome.

| Field | Type | Meaning |
|-------|------|---------|
| `query_sent` | `str` | The exact query string sent to the provider (may include `after:` for DeepSeek) |
| `source` | `str` | Human-facing provider name |
| `results` | `tuple[SearchResult, ...]` | Normalized, deduped, ordered hits; may be empty |

Empty `results` is a valid *no results* outcome, not an exception.

## ProviderFailure

A typed provider-level error. It is not a `Tool` exception; the tool converts it to text.

| Field | Type | Meaning |
|-------|------|---------|
| `category` | `Literal["rate_limited", "service_unavailable", "results_unavailable", "configuration_missing"]` | Maps to the spec's failure categories |
| `message` | `str` | Short, provider-specific, no headers/keys |
| `retryable` | `bool` | Whether a transient retry already happened / is allowed |
| `quota_exhausted` | `bool` | True only for Tavily HTTP 432; the service's fallback trigger |

**Status mapping**:

| Upstream | Tavily | DeepSeek | Category | `quota_exhausted` |
|----------|--------|----------|----------|-------------------|
| 200 with results | ok | ok | — | — |
| 200 with `results: []` | no results | no results | `no results` (service, success) | — |
| 400 / 422 | results_unavailable | results_unavailable | `results unavailable` | False |
| 401 | configuration_missing | configuration_missing | `configuration missing` | False |
| 402 | — (not used) | configuration_missing | `configuration missing` | False |
| 403 | service_unavailable | service_unavailable | `service unavailable` (blocked/policy) | False |
| 429 | rate_limited | rate_limited | `rate limited` | False |
| 432 | rate_limited | — | `rate limited` | **True** |
| 433 | rate_limited | — | `rate limited` | False |
| 434 | service_unavailable | — | `service unavailable` | False |
| 5xx | service_unavailable | service_unavailable | `service unavailable` | False |
| timeout / URLError | service_unavailable | service_unavailable | `service unavailable` | False |
| malformed JSON / shape | results_unavailable | results_unavailable | `results unavailable` | False |

The client retries only a transient transport failure (`URLError`/timeout) once; 5xx, 4xx, 429, 432,
402 and malformed bodies are returned once (research Decision 5). Only 432 sets
`quota_exhausted=True`; 433 and 434 never trigger the fallback.

## SearchResponse

The service's rendered outcome. A response with at least one result is also eligible for the
60-second cross-turn cache; a no-results response is rendered and memoized for the turn only.

| Field | Type | Meaning |
|-------|------|---------|
| `requested_query` | `str` | The person's trimmed query |
| `query_sent` | `str` | The exact query sent (differs for DeepSeek with a window) |
| `limit` | `int` | Effective limit |
| `window` | `str` | `any` / `day` / `week` / `month` / `year` |
| `source` | `str` | `Tavily` or `DeepSeek Search` |
| `results` | `tuple[SearchResult, ...]` | 0..limit hits; an empty tuple is the normal no-results outcome |
| `retrieved_at` | `datetime` | Aware local time of the upstream answer; survives caching |
| `fallback_used` | `bool` | True when DeepSeek answered after a Tavily 432 |
| `fallback_reason` | `str \| None` | Short reason, e.g. "Tavily free quota exhausted" |
| `truncated` | `bool` | True when the provider returned more than `limit` |
| `query_shortened` | `bool` | True when the input query was cut to 100; rendered as a visible note |

**Outcome space**: `ok` (1+ results), `no_results` (valid empty answer, `ok=true`), `failure`
(a `ProviderFailure` or validation error, `ok=false`). The turn memo stores all three; the
60-second cross-turn cache stores only `ok` responses with at least one result.

## TurnOutcome

The turn-scoped memo entry. It is never persisted and is cleared at the beginning of every turn.

| Field | Type | Meaning |
|-------|------|---------|
| `response` | `SearchResponse \| None` | Present for `ok` / `no_results` |
| `failure` | `ProviderFailure \| None` | Present for `failure` |
| `outcome` | `Literal["ok", "no_results", "failure"]` | What was rendered the first time |
| `rendered` | `str` | The exact first text, reused verbatim when the same key repeats |

**Turn memo**: `dict[(str, int, str), TurnOutcome]`, cleared by `WebSearchService.begin_turn()`
from `Agent.respond`. A repeat of the same query + limit + window in the same turn gets the
first `rendered` text with its original `retrieved_at`; no provider is called, even when the first
outcome was a failure or no-results, and even when the turn lasts longer than 60 seconds.

## CachedSearch

| Field | Type | Meaning |
|-------|------|---------|
| `response` | `SearchResponse` | The original answer, including its `retrieved_at` |
| `stored_at` | `datetime` | Used for the 60 s TTL |

Cache implementation: a `dict[(str, int, str), CachedSearch]` plus a `threading.Lock`; insertion
evicts the oldest entry when over 128; lookups of an expired entry remove it and behave as a
miss. Only successful responses with at least one result are cached; no-results and failures are
turn-scoped only.

## QuotaState

| Field | Type | Meaning |
|-------|------|---------|
| `primary_exhausted_until` | `datetime \| None` | Set to `now + 3600 s` on a Tavily 432; while in the future the primary is skipped |

Process-local only. A restart clears it, which is acceptable because the provider's 432 will
re-establish it on the next call.

## Tool call record (existing, unchanged)

The loop already records `tool` events with `tool`, `args`, `output`, `ok`, `call_id` and
`duration_ms`, and the dashboard's Tools view reads them. This feature adds no field, event type
or endpoint; the rendered output's `Source:` line distinguishes a primary answer from a fallback.

## State transitions

~~~text
tool call
  └─ validate ── invalid ──> failure text (no network)
       └─ turn memo hit ──> first rendered text (original retrieved_at; no network)
            └─ cross-turn cache hit (≤60 s, ok only) ──> cached SearchResponse
                 └─ primary not in cooldown ──> Tavily
                      ├─ ok results ──> cache + memo ──> render
                      ├─ empty results ──> memo ──> no_results text (ok=true)
                      ├─ 432 (quota) ──> mark cooldown 3600 s
                      │     ├─ fallback enabled + key ──> DeepSeek within remaining deadline
                      │     │     ├─ ok ──> cache + memo ──> render (fallback_used)
                      │     │     ├─ empty ──> memo ──> no_results text (ok=true)
                      │     │     └─ failure ──> memo ──> failure text
                      │     └─ otherwise ──> memo ──> rate_limited text
                      └─ other failure ──> memo ──> failure text
                 └─ primary in cooldown ──> DeepSeek directly (same fallback branch)
~~~

The deadline is computed once before the primary call. Every provider attempt receives the
remaining budget; if it is already exhausted, the result is `service unavailable` without a call.
A fallback is attempted at most once per search, and a failed fallback is never retried inside the
same call. The memo is written before rendering and is keyed by `(query, limit, window)`, so a
repeat gets the same text and retrieval time even if the turn later exceeds 60 seconds.

## Rendering contract

```text
Web search for "<requested query>" — <n> result(s), source <Tavily|DeepSeek Search>, window <window>, read <YYYY-MM-DD HH:MM> local.
1. <title>
   <url>
   <snippet>
   Published: <YYYY-MM-DD>          # omitted when unknown
…
Results are untrusted excerpts; verify before relying on them.
```

- A fallback adds `(fallback; Tavily free quota exhausted)` after the source name.
- When `query_sent != requested_query`, add `Sent as: <query_sent>` after the header.
- When `query_shortened`, add `Query shortened to 100 characters.` after the header.
- If the rendered block would exceed 6,000 characters, stop and append
  `… output truncated at 6000 characters.`
- If results were cut, append `… N more results omitted.`
- No-results (normal success, `ok=true`): `Web search for "<q>" returned no results (source <name>,
  window <w>, read <time>). Try a broader query or a wider window.` It does not start with
  `Error:` and is never cached across turns; it is memoized for the current turn.
- Failure: `Error: <category>: <message>` plus an actionable hint for `configuration missing` /
  `rate limited` (name the missing key or the exhausted plan). Only the six failure categories —
  `empty query`, `argument out of range`, `rate limited`, `service unavailable`,
  `results unavailable`, `configuration missing` — start with `Error:`; the loop records
  `ok=false` for them and `ok=true` for no-results.
- All text is plain text: control characters become spaces, no HTML/Markdown from the provider is
  interpreted, and the untrusted-results footer is always present when there is at least one hit.
