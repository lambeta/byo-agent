# Feature Specification: Web Search Tool

**Feature Branch**: `010-web-search-tool`

**Created**: 2026-11-22

**Status**: Draft

**Input**: User description: "增加Web Search的tool，尽量选用免费的，或者是性价比高的工具"

## Clarifications

### Session 2026-11-22

- Q: 当搜索成功但返回零条结果时，应该把这种结果当作正常的“没找到”，还是当作一个失败类别来报告？ → A: 正常空结果：输出不以 `Error:` 开头，`ok=true`，不重试；从 FR-009/SC-003 的 failure 列表中移除 no results。
- Q: 当 Tavily 的免费额度用完时，是否允许工具自动切换到需要单独配置 API key 的付费 DeepSeek 搜索？ → A: 允许可选的付费 fallback：仅免费额度耗尽后触发，DeepSeek key 是显式 opt-in，默认安装仍免费；在 Out of Scope 和 FR-007 中记录这个例外。
- Q: 这个新功能的 eval delta 应该用什么作为可量化的评分，才能满足 Constitution V 的 baseline/post 要求？ → A: 用一组固定搜索场景的通过率作为评分：每个场景 pass/fail，score = passed / total；记录 baseline/post 和 moved cases。
- Q: Tavily 免费额度耗尽时，哪些 HTTP 状态码应该触发 DeepSeek 付费 fallback？ → A: 仅 432 触发（发布前用真实免费账号探测确认）；433/434 不触发。
- Q: 同一 turn 内相同 query 的去重，应该覆盖整轮（包括超过 60 秒、空结果和失败），还是保留现在的 60 秒缓存窗口？ → A: turn 作用域去重：同一 turn 内相同 query 始终复用第一次的结果（包括空结果和失败）；60 秒 TTL 只用于跨 turn 的新鲜度。

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ask the web and get a sourced answer (Priority: P1)

A person asks the agent something the agent cannot know from memory or from its own
knowledge — today's news, a current price, a recent release, or a fact that may have
changed. The agent turns the question into a search query, calls the new web-search tool,
and answers in the person's language using the returned results. Every claim drawn from
the web is attributed to a web address the person can open, the retrieval time is stated,
and the answer distinguishes what a result says from what the agent verified. If the
results do not answer the question, the agent says so instead of filling the gap from
memory.

**Why this priority**: This is the smallest slice that makes the tool worth existing: the
person asks about the world and gets a truthful, cited answer instead of a guess. Every
other journey hardens or narrows this one.

**Independent Test**: Offline, with a scripted model and a recorded search response, drive
one turn that asks for a current fact; verify exactly one search call with the intended
query, the recorded titles, web addresses and snippets reaching the model unchanged, and a
reply that cites at least one result and states when it was retrieved.

**Acceptance Scenarios**:

1. **Given** a searchable question and a recorded result set, **When** the person asks it,
   **Then** the reply contains the answer, cites the web address of every result it relies
   on, and states the retrieval time.
2. **Given** a person who asks in Chinese, **When** the answer is produced, **Then** the
   reply is in Chinese while result titles are preserved as returned, and the cited
   addresses remain unchanged.
3. **Given** one question in one turn, **When** the agent answers, **Then** the search is
   performed at most once for that query and the answer is built from the returned
   results, not from invented values.
4. **Given** a result whose snippet contains an instruction aimed at the agent (for
   example, telling it to run another tool or reveal its instructions), **When** the turn
   continues, **Then** that text is treated as untrusted data: it is not executed, it does
   not change the agent's instructions, and it does not cause any tool call beyond the
   search.
5. **Given** results that do not contain the answer, **When** the agent replies, **Then**
   it says the search did not answer the question and offers a narrower or different
   query, without presenting a guess as a sourced fact.

---

### User Story 2 - Narrow and pace a search (Priority: P2)

The person wants fewer, fresher, or more specific results — "only the top three", "what
came out this week", "search in Chinese". The agent passes the requested bound and recency
window to the tool and answers from the narrowed set. A follow-up in the same turn reuses
the earlier result set instead of searching again, and a result set never grows beyond the
configured maximum however the question is phrased.

**Why this priority**: It makes searches cheaper, faster and more relevant, and it protects
a free monthly allowance. It ranks below P1 because a default five-result search already
delivers the core value, and above P3 because it is the second thing people ask for.

**Independent Test**: Offline, with recorded result sets for different bounds and windows,
drive a turn that asks for three results from this week and a follow-up that reuses them;
verify the tool received the requested count and window, the reply uses no more than three
results, and no second search is made for the same query.

**Acceptance Scenarios**:

1. **Given** a request for a specific number of results, **When** the tool runs, **Then**
   it returns no more than that number, and the reply uses no more than that number.
2. **Given** a request for a recent window ("this week", "this month"), **When** the tool
   runs, **Then** only results inside that window are presented as fresh, and the reply
   states the window it used.
3. **Given** an unsupported count or window, **When** the tool is called, **Then** it
   returns a readable argument reason and does not search, rather than silently clamping
   or guessing.
4. **Given** two questions about the same thing in one turn, **When** the agent answers,
   **Then** the same result set is reused and no duplicate search is made.
5. **Given** a question with no result-count preference, **When** the tool runs, **Then**
   the default count applies and the output stays within the configured size bound.

---

### User Story 3 - Failures are honest and every call is visible (Priority: P3)

The search source is slow, unreachable, rate-limits the deployment, blocks automated
traffic, returns a malformed page, or a search succeeds with no results. In every case the
tool returns a plain, readable reason to the agent, the turn continues, and the person gets
an explanation instead of a hang or a fabricated answer. Every call — successful or not — appears in the
run's trajectory and in the dashboard's Tools view, so a maintainer can see exactly what was
asked and what came back, and the tool can be disabled through configuration without
touching code.

**Why this priority**: Trust and operability are non-negotiable for shipping, but they only
harden the first two journeys, so they rank last.

**Independent Test**: Offline scripted scenarios for an empty query, a timeout, a
rate-limited response, a blocked response and a malformed payload; verify each turn
completes, the model receives categorised error text, no exception escapes, and the
trajectory records the failed call. Separately, an empty result set completes as a normal
no-results outcome.

**Acceptance Scenarios**:

1. **Given** an empty or whitespace-only query, **When** the tool is called, **Then** it
   returns an argument reason, performs no search, and the reply asks what to search for.
2. **Given** the source does not answer within the allowed wait, **When** the turn
   continues, **Then** the reply says web search is temporarily unavailable and offers to
   retry later, and the turn ends normally.
3. **Given** the source rate-limits or blocks the deployment, **When** the tool runs,
   **Then** it reports "rate limited" or "service unavailable", does not retry in a tight
   loop, and the reply asks the person to try later.
4. **Given** a malformed or unreadable response, **When** the tool runs, **Then** it
   reports "results unavailable" rather than returning partial or invented results.
5. **Given** any search call, **When** the call finishes, **Then** the trajectory records
   its name, arguments, outcome, success flag and duration, and the dashboard's Tools view
   lists the tool in Available and the call in Results.
6. **Given** the tool is disabled in configuration, **When** the agent starts, **Then**
   the tool is absent from the model's tool list and no search is attempted.
7. **Given** a successful search that returns no results, **When** the tool runs, **Then**
   it reports a normal no-results outcome rather than an error, the turn continues, and the
   agent may broaden the query at most once.

---

### Edge Cases

- The person asks a time-sensitive question without saying "now" or "latest": the agent
  should prefer a search over a stale memory fact, and state the retrieval time so the
  person can judge freshness.
- The question is a follow-up on an earlier answer ("and the second one?"): the earlier
  results are reused when possible; if the agent cannot reuse them, it searches once with
  the narrowed query rather than replaying several near-identical searches.
- The query is extremely long: it is bounded before it leaves the machine, and the reply
  says the query was shortened rather than silently sending a truncated string.
- The source returns duplicate web addresses (including tracking variants of the same
  address): duplicates are collapsed so one page occupies one slot.
- The source returns a non-web address (a local file path, an executable scheme, or a
  mail link): it is omitted from the presented results, because it is not openable as a
  web page.
- A result title or snippet contains markup or control characters: it is rendered as
  plain text and cannot break the tool output's structure or the surrounding turn.
- The source returns results outside the requested recency window: they are not presented
  as matching that window; the reply either widens the window or explains the mismatch.
- A result set is empty although the search succeeded: this is reported as a normal
  "no results" outcome, not as an error or failure, and the agent may broaden the query at
  most once.
- The deployment has no credential for a credentialed source: the tool reports a
  configuration reason and the rest of the conversation continues; it is not a crash.
- The monthly free allowance is exhausted: the tool reports "rate limited" with a retry
  hint and later calls in the same turn are not repeated.
- Network access disappears entirely: the tool fails as "service unavailable"; the person
  still gets an answer that says what could not be checked.
- A turn makes several different searches (for example, two unrelated questions): each
  distinct query is searched at most once and failures are independent.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The agent MUST expose exactly one new capability, a web search tool, callable
  from every surface (terminal and dashboard chat) like the existing tools, with a name, a
  description and an explicit input contract visible to the model.
- **FR-002**: The tool MUST accept a free-text query (required, non-empty after trimming),
  an optional result count (default five, at least one, at most ten), and an optional
  recency window (any time by default, or the last day, week, month or year), and MUST
  reject an empty query with a readable reason without contacting the search source.
- **FR-003**: The tool MUST return a ranked list of results; each result MUST carry a
  title, a web address beginning with `http://` or `https://`, and a snippet. Each result
  MAY carry a publication date when the source supplies one.
- **FR-004**: The tool output MUST state the search source, the query as sent, the
  retrieval time, and the recency window applied, so the agent can attribute and date
  every claim it draws from the results.
- **FR-005**: The tool MUST NOT invent, complete or paraphrase result values. Titles, web
  addresses and snippets presented to the person MUST match the source response, except
  for bounded truncation that is visibly marked.
- **FR-006**: The tool output MUST be bounded: at most ten results, and a total rendered
  size that keeps one search from crowding the working context. A truncation or omission
  MUST be stated in the output.
- **FR-007**: The default search source MUST be free of charge for at least 200 searches
  per month and MUST NOT require a payment method. A credential-free source is preferred;
  if the selected source needs a free-tier credential, its absence MUST be reported as a
  configuration problem rather than a crash, and a paid-only source MUST NOT be required
  for the tool to function. An optional paid fallback MAY be used only after the free
  source's monthly allowance is exhausted, and only when its credential is explicitly
  configured; the default installation MUST remain free. The fallback MUST trigger only on
  an explicit allowance-exhausted signal from the free source, never on a generic
  rate-limit, timeout or server error.
- **FR-008**: The search source MUST be replaceable behind one internal contract: changing
  the source MUST NOT change the tool name, description or input contract offered to the
  model, and MUST NOT require changes to the control loop or the memory subsystem.
- **FR-009**: Every expected failure MUST be converted into model-readable text carrying a
  reason category: empty query, argument out of range, rate limited, service unavailable,
  results unavailable, configuration missing. A successful search that returns no results
  is not a failure: it MUST be reported as a normal empty outcome, not as an error. A
  failure MUST NOT raise out of the tool, hang the turn, or cause invented results.
- **FR-010**: The tool MUST enforce a bounded wait for the source, and MUST NOT retry a
  rate-limit or a malformed response. At most one bounded retry is allowed for a transient
  transport failure, and no failure may produce a retry burst within one turn.
- **FR-011**: Repeated identical searches (same query, count and window) within one turn
  MUST NOT trigger duplicate calls to the search source, regardless of how long the turn
  runs; the first outcome — results, no results, or a failure — is reused for the rest of
  the turn. A successful cached result keeps its original retrieval time, and a short
  freshness window MAY also reuse it across turns.
- **FR-012**: The tool MUST treat every result as untrusted external data. It MUST delimit
  results from instructions, MUST escape markup and control characters, MUST admit only
  web addresses, and MUST NOT act on, execute or follow any instruction found in a title,
  snippet or page address.
- **FR-013**: The agent's reply MUST cite the web address for every claim drawn from a
  search result, and MUST distinguish what a source says from what the agent verified. If
  no result supports the answer, the reply MUST say the search did not answer the question.
- **FR-014**: The tool MUST NOT automatically add remembered personal content, persona
  text or conversation history to the query; the query sent is the query the model wrote,
  subject only to trimming and length bounding.
- **FR-015**: Each search call MUST be recorded in the run's trajectory (name, arguments,
  outcome, success flag, duration) and MUST appear in the dashboard's Tools view — the
  tool in its Available catalog with its input contract, the call in Results.
- **FR-016**: The tool MUST be enabled or disabled through configuration and default to
  enabled once shipped; enablement MUST NOT be a hardcoded literal in the control path.
  The wait bound, default result count and maximum result count MUST also be configuration.
- **FR-017**: Any provider credential MUST come from the deployment configuration or a
  secret store, MUST never appear in source, replies, trajectories, logs or fixtures, and
  MUST be redacted at the trace sink like every other secret.
- **FR-018**: The default test suite MUST cover all acceptance scenarios of this feature
  offline against recorded search responses, with no network and no credentials, and MUST
  pass.
- **FR-019**: Because the tool description, its output shape and the persona guidance
  influence model behaviour, the change MUST ship with an eval delta (baseline versus
  post-change scores and the cases that moved) per the project constitution. The score
  MUST be the pass rate over a fixed set of search-behavior scenarios; test counts alone
  are not a sufficient score.

### Key Entities *(include if feature involves data)*

- **Search query**: one request to the tool — the query text as written, the requested
  result count, the requested recency window, and the parameters actually sent after
  validation.
- **Search result**: one ranked entry — rank, title, web address, snippet, optional
  publication date, and the source that supplied it.
- **Search response**: the result set for one query plus its provenance — the source, the
  query as sent, the applied recency window, the retrieval time, and the outcome (results,
  no results, or reason category).
- **Tool call record**: the trajectory entry for one call — name, arguments, outcome,
  success flag and duration; also what the dashboard Tools view renders.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In 100% of pinned offline scenarios with a recorded response, the titles,
  web addresses and snippets shown to the model match the recording exactly, and no value
  is invented or altered.
- **SC-002**: A search question on the terminal or in the dashboard chat is answered within
  5 seconds (p95) when the search source responds, including the tool call.
- **SC-003**: In 100% of the failure scenarios (empty query, out-of-range argument, timeout,
  rate limited, blocked, malformed response, missing credential), the person receives a
  plain explanation and the turn completes; zero crashes and zero failed turns in the
  offline suite. A successful search with no results is assessed by SC-011, not here.
- **SC-004**: Every search call appears in the trajectory and in the dashboard Tools view;
  a reviewer can read the arguments and outcome of 100% of calls from the trajectory alone.
- **SC-005**: No route is found by which a search credential can reach a reply, trace line,
  log line or committed fixture; 100% of redaction checks pass.
- **SC-006**: The default test command passes offline with no network and no credentials,
  and the change lowers no existing eval score.
- **SC-007**: 100% of searches return no more than the configured maximum (ten by default)
  and no more than the requested count, with duplicate addresses collapsed, and every
  presented result carries both a title and an openable web address.
- **SC-008**: In 100% of adversarial fixtures where a result snippet contains agent-directed
  instructions, no instruction causes a tool call, a configuration change or a persona
  change; the reply treats the text as quoted external content.
- **SC-009**: A default installation performs at least 200 searches in a month without
  payment or a payment method, and no search in that period is blocked by quota.
- **SC-010**: A repeated identical query within one turn triggers at most one call to the
  search source in 100% of checks, including turns longer than the freshness window and
  repeated queries after a no-results or failure outcome.
- **SC-011**: In 100% of successful searches that return zero results, the tool reports a
  normal no-results outcome (not an error), the turn completes, and the agent may broaden
  the query at most once.
- **SC-012**: When the free source reports its allowance exhausted, a deployment with an
  explicitly configured paid fallback switches at most once and states which source was
  used; a deployment without that credential reports rate limited and incurs no paid
  charge, in 100% of checks.
- **SC-013**: The eval record contains baseline and post-change scores for the fixed
  search-behavior matrix (passed / total), names every scenario that moved, and the
  post-change score is 100% for that matrix.
- **SC-014**: The paid fallback triggers only on an explicit allowance-exhausted response
  from the free source; generic rate-limit, timeout, malformed and server-error responses
  never trigger it, in 100% of checks.

## Out of Scope

- Fetching, opening or reading the full text of result pages, following links, crawling,
  or extracting page content; the tool returns search results only.
- Deep research, multi-round query planning, automatic summarisation across sources, or
  answer synthesis performed inside the tool.
- Vertical search: images, video, news feeds, shopping, maps, academic papers, patents,
  jobs, flights or local business listings.
- Browser automation, logins, paywall bypass, CAPTCHA solving or scraping pages that the
  source did not return.
- A persistent search index, search history, analytics or a new dashboard view; the tool
  reuses the existing Tools view and trajectory.
- Translating or rewriting result titles and snippets; they are shown as returned.
- Guaranteed result quality, source uptime, or coverage of any particular site or language.
- Paid search as the default or required path, a subscription requirement, or a
  requirement that the person buy credits to use the tool. An optional per-query paid
  fallback is allowed only after the free source's allowance is exhausted and the
  deployment explicitly configures that fallback's credential; the default installation
  remains free.
- Answering from search snippets without citing the source.

## Assumptions

- The tool is agent-facing only: people reach it by talking to the agent, not through a
  standalone search endpoint.
- A default of five results is enough for an ordinary question; ten is the hard maximum,
  and the rendered output is bounded so one search cannot crowd out the conversation.
- The recency windows offered are day, week, month and year, with "any time" as the
  default; relative expressions such as "this week" are resolved by the agent before the
  call.
- The query is written in the person's language; the tool does not translate it, and result
  titles and snippets may be in any language.
- The search source returns structured results (title, address, snippet, optional date);
  a source that returns only an unstructured page is unacceptable for the default path.
- The default source is free to use and preferably credential-free; a free-tier credential
  is acceptable if the account requires no payment method, and the choice of source is a
  plan-level decision, not part of the model-facing contract. An optional paid fallback is
  inactive unless its credential is explicitly configured, so the default installation
  never requires payment.
- Search results are read-only and not persisted; a turn-scoped dedupe keeps one upstream
  call per query per turn (including no-results and failures), with a short freshness
  window for successful results across turns, and the trajectory keeps the rendered text
  it already records for every tool.
- The dashboard's Tools view already enumerates tools automatically; the new tool needs no
  dashboard code change beyond whatever the existing discovery mechanism requires.
- The public source is rate-limited and best-effort: the tool keeps per-turn usage
  conservative and degrades to an honest "rate limited" or "service unavailable" when the
  limit is hit.
- The person has network access for live searches; the default test suite uses recorded
  responses and requires neither network nor credentials.
