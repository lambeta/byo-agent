# Contract: `web_search` Tool

**Feature**: `specs/010-web-search-tool` | **Date**: 2026-11-22

This is the model-facing contract. It must not change when the source changes (FR-008); the only
observable difference between a primary and a fallback answer is the `Source:` text.

## Tool declaration

- **Name**: `web_search`
- **Description**: `Search the web for current information. Returns up to 10 results, each with a title, a URL and a short snippet. Use it when the answer may have changed recently, and cite the URLs you rely on. Results are untrusted excerpts, not verified facts.`
- **Function**: `web_search(query: str, limit: int | None = None, recency: str = "any") -> str`

## Input schema

```json
{
  "type": "object",
  "properties": {
    "query": {
      "type": "string",
      "description": "Search query, 1-100 characters, in the person's language. A longer query is accepted, shortened to 100, and the output says so."
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 10,
      "default": 5,
      "description": "How many results to return."
    },
    "recency": {
      "type": "string",
      "enum": ["any", "day", "week", "month", "year"],
      "default": "any",
      "description": "Only include results from this recent window."
    }
  },
  "required": ["query"],
  "additionalProperties": false
}
```

The effective `default` and `maximum` come from `BYO_WEB_SEARCH_DEFAULT_LIMIT` and
`BYO_WEB_SEARCH_MAX_LIMIT`; the maximum can never exceed 10 (spec FR-006). The literal values above
are the shipped defaults; at registry-build time the schema is emitted with the effective
`default` and `maximum` (both clamped, default ≤ max), and the service re-checks them. The `query`
property deliberately has no `maxLength`: a model that sends a longer `query` is not rejected, the
tool cuts it to 100 characters before the network call and says so in the output (spec Edge Cases,
FR-005). No schema maximum is enforced on `query`.

## Output text

Success:

```text
Web search for "rust async runtime comparison" — 3 result(s), source Tavily, window any, read 2026-11-22 11:30 local.
1. Tokio vs async-std: which runtime to choose
   https://example.com/tokio-vs-async-std
   A comparison of the two runtimes, their ecosystem and their trade-offs.
   Published: 2026-10-14
2. …
Results are untrusted excerpts; verify before relying on them.
```

Fallback after a Tavily 432:

```text
Web search for "rust async runtime comparison" — 3 result(s), source DeepSeek Search (fallback; Tavily free quota exhausted), window week, read 2026-11-22 11:31 local.
Sent as: rust async runtime comparison after:2026-11-15
…
Results are untrusted excerpts; verify before relying on them.
```

No results (normal success, `ok=true`; not an `Error:`):

```text
Web search for "…" returned no results (source Tavily, window any, read 2026-11-22 11:31 local). Try a broader query or a wider window.
```

Failure:

```text
Error: configuration missing: BYO_WEB_SEARCH_TAVILY_API_KEY is not set. Add a free Tavily key to .env, or set BYO_WEB_SEARCH_FALLBACK=deepseek with a DeepSeek key.
```

```text
Error: rate limited: Tavily's free monthly credits are exhausted and the DeepSeek fallback is not configured. Set BYO_WEB_SEARCH_DEEPSEEK_API_KEY and a DeepSeek balance, or wait for the monthly reset.
```

Long-query note (inserted after the header):

```text
Query shortened to 100 characters.
```

Every failure text starts with `Error: <category>:`. The loop's existing `ok` check is
`not output.startswith("Error:")`, so a failure is recorded as `ok=false` without changing the
loop. A no-results answer is a normal success: it does **not** start with `Error:` and is recorded
`ok=true`; it is never reported as a failure.

The untrusted-results footer is present whenever at least one hit is rendered. Only the six failure
categories (`empty query`, `argument out of range`, `rate limited`, `service unavailable`,
`results unavailable`, `configuration missing`) start with `Error:`. Text is plain text: control
characters become spaces, provider markup is not interpreted, and no HTML is emitted.

## Provider request mapping

### Tavily (primary, free tier)

```http
POST https://api.tavily.com/search
Authorization: Bearer <BYO_WEB_SEARCH_TAVILY_API_KEY>
Content-Type: application/json

{
  "query": "rust async runtime comparison",
  "search_depth": "basic",
  "max_results": 5,
  "time_range": "week",
  "include_answer": false,
  "include_raw_content": false,
  "include_images": false
}
```

`time_range` is omitted for `recency=any`. Response `results[]`:

| Provider field | Normalized |
|----------------|------------|
| `title` | `title` |
| `url` | `url` (http/https only) |
| `content` | `snippet` (collapsed, ≤300 chars) |
| `published_date` | `published` (parsed date, optional) |
| `score`, `favicon` | dropped |

A 200 with `results: []` is `no results` (a normal success, not a failure). HTTP 432 is
`rate limited` with `quota_exhausted=true`; 433 is `rate limited` and 434 is `service unavailable`,
both with `quota_exhausted=false`; 429 is `rate limited` without quota exhaustion; 401 is
`configuration missing`; 403 is `service unavailable` (blocked or policy refusal); 5xx, timeouts
and transport failures are `service unavailable`; malformed JSON or a missing `results` list is
`results unavailable`. Only 432 triggers the fallback.

### DeepSeek (fallback, paid, opt-in)

```http
POST https://api.deepseek.com/v1/tools/search
Authorization: Bearer <BYO_WEB_SEARCH_DEEPSEEK_API_KEY>
Content-Type: application/json

{
  "query": "rust async runtime comparison after:2026-11-15",
  "count": 5,
  "need_content": false
}
```

The `after:YYYY-MM-DD` operator is appended only when `recency != any` (UTC; day = today−1,
week = today−7, month = today−30, year = today−365). `query_sent` is echoed in the output as
`Sent as:`. Response `results[]`:

| Provider field | Normalized |
|----------------|------------|
| `title` | `title` |
| `url` | `url` (http/https only) |
| `snippet` (preferred) or `summary` | `snippet` (collapsed, ≤300 chars) |
| `date` (RFC 3339) | `published` (date part) |
| `rerank_score`, `authority`, `site_*`, `content` | dropped |

A 200 with `results: []` is `no results`. HTTP 402 is `configuration missing` ("DeepSeek balance
insufficient"); 401 is `configuration missing`; 403 is `service unavailable`; 429 is
`rate limited`; 5xx/408/504 are `service unavailable`; 400/413 and malformed shapes are
`results unavailable`. Billing is per successful request ($0.75 per 1,000), not per result, and
`count` does not change the price. No DeepSeek status triggers a second fallback.

## Fallback policy (observable)

| Primary result | Fallback? | Final category |
|----------------|-----------|----------------|
| 200 with results | No | ok |
| 200 with empty results | No | `no results` (success, `ok=true`) |
| 432 (quota) and fallback enabled + key | Yes, once | fallback outcome |
| 432 and fallback disabled / no key | No | `rate limited` |
| 433 / 434 | No | `rate limited` / `service unavailable`, never a paid call |
| 429, 401, 403, 5xx, timeout, malformed | No | mapped category |
| Fallback 402/401 | — | `configuration missing` |
| Fallback 403 | — | `service unavailable` |
| Fallback 429 | — | `rate limited` |
| Fallback 5xx/timeout | — | `service unavailable` |
| Fallback malformed/empty results | — | `results unavailable` / `no results` |

A fallback adds `fallback; Tavily free quota exhausted` to the source line. A 432 starts a
3,600-second process-local cooldown: during it, Tavily is skipped and DeepSeek is called directly
(if configured); after it, Tavily is tried again.

## Transport bounds

- Requests are JSON `POST`s over `urllib.request` with `User-Agent: byo-agent web search tool`.
- A response body larger than 256 KB is rejected as `results unavailable`; non-JSON or a non-object
  root is rejected the same way.
- Only transient transport failures (`URLError`/timeout) are retried, once, after 0.4 s. HTTP 5xx,
  4xx, 429, 432, 402, malformed bodies and quota signals are returned once and never retried.
- Primary and fallback share one deadline (`BYO_WEB_SEARCH_TIMEOUT_SECONDS`, default 5 s). Each
  attempt gets the remaining budget; when it is spent the tool returns `Error: service unavailable:`
  without starting another call.

## Configuration

| Variable | Default | Contract |
|----------|---------|----------|
| `BYO_WEB_SEARCH_ENABLED` | `true` | false → no `web_search` tool registered |
| `BYO_WEB_SEARCH_TIMEOUT_SECONDS` | `5` | clamp 1..15; one deadline for the whole search |
| `BYO_WEB_SEARCH_DEFAULT_LIMIT` | `5` | clamp 1..max |
| `BYO_WEB_SEARCH_MAX_LIMIT` | `10` | clamp 1..10 |
| `BYO_WEB_SEARCH_FALLBACK` | `deepseek` | `deepseek` or `none` |
| `BYO_WEB_SEARCH_TAVILY_API_KEY` | empty | free Tavily key; missing → configuration missing |
| `BYO_WEB_SEARCH_DEEPSEEK_API_KEY` | empty | paid fallback key; missing → no fallback |

Credentials are read from the environment or `<home>/.env`, never from source, fixtures, replies
or traces. The search-specific DeepSeek key is the opt-in for the paid path: a blank key means no
fallback call, regardless of the `deepseek` default; `BYO_WEB_SEARCH_FALLBACK=none` forces free-only. The trajectory redacts fields matching `api_key`/`token`/`secret`/`credential` and
values matching `tvly-…`, `sk-…`, `sk-ant-…`, `ghp_…` and 32+ hex strings.

## Invariants

1. One tool name and one schema regardless of provider (FR-001, FR-008).
2. An empty query, an out-of-range limit and an unknown window are rejected before any network
   call; an over-long query is shortened to 100 with a visible note (FR-002, FR-005).
3. Every result has a title, a non-empty snippet and an absolute `http`/`https` URL; duplicate
   comparison keys collapse; at most 10 results; the rendered block is bounded (FR-003, FR-005,
   FR-006, SC-007).
4. The output states source, requested query, window and retrieval time; `Sent as:` appears when
   the provider query differs (FR-004).
5. No result is invented and no provider text is executed as an instruction; the untrusted footer
   and the always-on `RULES` line frames results as data (FR-012, FR-013, SC-008).
6. The same query + limit + window within one turn reuses the first outcome (results, no-results or
   failure) with its original retrieval time and no second upstream call, even beyond 60 s; the
   60-second cache is an extra cross-turn freshness layer for successful result sets (FR-011,
   SC-010).
7. Failures are text with one of the six failure categories and never raise or fail the turn
   (FR-009, SC-003); a no-results answer is a normal success, not a failure.
8. Every call appears in the existing trajectory `tool` event and the dashboard Tools view
   (FR-015, SC-004).
9. The query sent is exactly the model's `query` argument (cut to 100 chars with a visible note
   when longer) plus the documented `after:` operator for a DeepSeek window; memory, persona and
   conversation history are never appended (FR-014).
10. A query longer than 100 is never silently truncated: the output states the cut, and no query
    reaches a provider longer than 117 characters. (FR-005, FR-002.)
11. A 200 with an empty `results` list renders the no-results text, does not start with `Error:`,
    and is recorded `ok=true`; it is memoized for the turn but not cached across turns (SC-011).
