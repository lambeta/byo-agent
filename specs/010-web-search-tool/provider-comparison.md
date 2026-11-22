# Web Search 提供方对比（含 DeepSeek Search API）

**Feature**: [spec.md](./spec.md) · 010-web-search-tool
**Date**: 2026-11-22
**Purpose**: 为 plan 阶段选型提供依据，不改变 spec 的模型侧契约（FR-008）。价格与额度会变动，落地前请按文末来源复核。

## TL;DR

- **默认选 Tavily（免费档）**：1,000 credits/月、无需信用卡、JSON、按查询返回 title/url/content/score，最直接满足 spec 的 FR-007 / SC-009（≥200 次/月、无需支付方式）。
- **DeepSeek Search API 是“性价比最高的付费选项”，但不能做默认**：$0.75/1,000 次（¥5/1,000），无免费额度、需账户余额；结果带 `rerank_score` / `authority` / `date`，元数据最丰富，且可复用现有 DeepSeek key。它满足“可替换后端”，不满足“默认免费、无需支付方式”。
- **Brave 是第二免费选项**：每月 $5 赠送额度 ≈ 1,000 次，$5/1,000 次，索引独立、50 rps；免费额度是否需绑卡以注册页为准。
- **DuckDuckGo HTML 仅作无 key 兜底**：实测可用、零成本，但是非官方抓取，ToS/封禁/结构变更风险高，不能作为默认承诺。
- **不要用 DeepSeek 的 server-side `deepseek_web_search`**：搜索由 DeepSeek 服务端执行，违背本项目的工具所有权与 provider-agnostic 边界（Principle I/II），即便它不收搜索费。

## 对比总表

| 维度 | DeepSeek Search API | Tavily | Brave Search API | DuckDuckGo HTML |
|---|---|---|---|---|
| 接入方式 | `POST https://api.deepseek.com/v1/tools/search`，JSON | `POST https://api.tavily.com/search`，JSON | `GET https://api.search.brave.com/res/v1/web/search`，JSON | `GET https://html.duckduckgo.com/html/?q=...`，HTML |
| 鉴权 | `Authorization: Bearer <DeepSeek API Key>` | `Authorization: Bearer tvly-...` | `X-Subscription-Token` | 无 |
| 免费额度 | **无**（可用赠送/充值余额，按成功请求扣费） | **1,000 credits/月，无需信用卡** | 每月 $5 抵扣 ≈ **1,000 次** | 无官方额度；免费但可能被封 |
| 超出后单价 | $0.75 / 1,000 次（¥5 / 1,000） | $0.008/credit；basic 搜索 = 1 credit（≈$8/1,000） | $5 / 1,000 次 | ¥0 |
| 计费口径 | 仅 HTTP 200 且 results 非空计费；失败/空结果/超时不计费；`count` 不影响价格 | 按 credit；basic 1、advanced 2；失败不扣 | 按请求；免费额度按月发放 | 无 |
| 200 次/月成本 | ≈ $0.15（¥1） | ¥0（免费额度内） | ¥0（免费额度内） | ¥0 |
| 1,000 次/月成本 | $0.75（¥5） | ¥0（额度内）/ $8（超额） | ¥0（额度内）/ $5（超额） | ¥0 |
| 5,000 次/月成本 | $3.75（¥25） | $32 | $20 | ¥0（前提是不被封） |
| 结果结构 | `title` / `url` / `snippet` / `summary` / `content` / `site_name` / `date` / `rerank_score` / `authority` | `title` / `url` / `content` / `score` / `published_date`(beta) / `favicon` | `title` / `url` / `description` / `age` / `page_age` / `profile` | HTML 解析：`result__a` / `result__snippet`；跳转链接需解码 `uddg` |
| 时间过滤 | query 操作符 `after:` / `before:`（无独立参数） | `time_range=day/week/month/year`、`start_date` / `end_date` | `freshness=pd/pw/pm/py` | `df=d/w/m/y` |
| 查询能力 | `site:`、`-site:`、`-term`、`"phrase"`、`lang:`、`after:`、`before:`；`ori_question` 辅助理解 | `include_domains` / `exclude_domains`、`topic=general/news/finance`、`country`、`language`、`exact_match` | Goggles 自定义排序、`country`、`search_lang`、`extra_snippets` | 基础语法 + 区域/时间筛选 |
| 速率限制 | Search 100 QPS（账号级） | 免费档较低（以控制台为准）；429/432/433/434 需区分 | 50 rps | 无公开值；反爬严格 |
| 质量信号 | `rerank_score` 0–3（≥1.5 高质量）、`authority` -1–4（≥3 高权威） | `score` | 独立索引，无统一 authority 字段 | 无 |
| 中文能力 | 强（自带中文索引/排序） | 较好 | 较好 | 依赖上游 |
| 主要风险 | 付费；128 字符 query 上限；402 余额不足 | 免费档速率/容量限制；`published_date` 仍为 beta | 免费额度是否需绑卡需注册确认；结果字段与 LLM Context 端点不同 | 非官方、ToS/robots、封禁、HTML 变更、无日期 |
| 与本 spec 的匹配 | 可替换后端；**不满足默认免费** | **满足 FR-007 / SC-009** | 满足免费额度；绑卡待确认 | 满足“无 key”，但稳定性不满足默认承诺 |

## DeepSeek Search API（重点）

### 请求

```http
POST https://api.deepseek.com/v1/tools/search
Authorization: Bearer <DeepSeek API Key>
Content-Type: application/json
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | 是 | 1–128 个 Unicode 字符，不能全空白；支持 `site:`、`-site:`、`-词`、`-"短语"`、`"短语"`、`lang:zh,en`、`after:2025-01-01`、`before:2026-06-01` |
| `count` | integer | 否 | 1–50，默认 10；本 feature 的模型侧上限仍是 10（FR-002/FR-006） |
| `ori_question` | string | 否 | 1–128 字符，原始问题，帮助理解 query；默认不发，避免把对话上下文带出（FR-014） |
| `localization` | string | 否 | 可选 IP，用于本地化结果；默认不发，避免泄露用户 IP |
| `need_content` | boolean | 否 | 默认 `false`；本 feature 只取 snippet，不取正文（正文读取在 Out of Scope） |

**注意**：`query` 上限 128 字符，比常见搜索 API 更紧。工具必须在发送前截断并明确告知（spec 的 Edge Cases 已要求“缩短而非静默截断”）。

### 响应

```json
{
  "results": [
    {
      "rerank_score": 2.4,
      "title": "…",
      "url": "https://…",
      "snippet": "…（约 100–200 字符）",
      "summary": "…（约 600–800 字符）",
      "content": "",
      "site_name": "…",
      "site_icon": "https://…",
      "date": "2026-06-01T00:00:00+00:00",
      "authority": 3
    }
  ]
}
```

- 无结果时返回 HTTP 200 + 空 `results` 数组（不是 404）。
- `date` 为 RFC 3339 UTC，可为 `null`；`authority` 为 `-1` 表示未知。
- 可作为内部排序/过滤依据，但模型侧只暴露 spec 规定的 title/url/snippet/date（FR-003），不新增字段契约。

### 计费与限额

- **$0.75 / 1,000 次成功请求**（中文价 ¥5 / 1,000）。只对 HTTP 200 且 `results` 非空的请求计费；失败、空结果、超时不计费；`count` 不影响单价。
- **无免费额度**；需要充值余额或赠送余额（文档提到优先扣赠送余额）。余额不足返回 **402**。
- 速率限制：Search **100 QPS**（账号级，跨 key 共享），超限 **429**。
- 常见错误：400 参数错误、401 key 无效、402 余额不足、408 请求体超时、429 QPS、500 内部错误、504 下游超时；408/429/5xx 可等待重试，其他 4xx 不要原样重试。
- 也提供 Fetch API（`POST /v1/tools/fetch`，$0.75/1,000，返回 Markdown），但本 feature 的“读取整页”在 Out of Scope，暂不接入。

### 为什么不用 server-side `deepseek_web_search`

DeepSeek 的 server-side web tools 允许在 Messages/Responses/Chat Completions 里声明 `deepseek_web_search`，由模型决定何时搜索、DeepSeek 服务端执行并回填引用。自 2026-11-18 12:00（北京时间）起，这类搜索/抓取不再单独计费，只按 token 计费，看起来“免费”。

但本项目的 constitution 明确：工具由 agent 执行、模型边界 provider-agnostic（Principle I/II）。server-side 方案把工具执行交给模型厂商，且绑定 DeepSeek 的模型 API，与现有 `ToolRegistry`、轨迹、离线测试都不兼容。因此本 feature 只考虑 **standalone Search API**，server-side 方案仅作为“不做”的对照记录。

## Tavily（建议默认）

- **接口**：`POST https://api.tavily.com/search`，`Authorization: Bearer tvly-...`，JSON body。
- **关键参数**：`query`；`search_depth`（`basic`/`fast`/`ultra-fast` = 1 credit，`advanced` = 2）；`max_results` 默认 10、最大 20；`topic=general/news/finance`；`time_range=day/week/month/year`；`include_published_date`（beta；`news` 自动开启）；`filter_by_published_date`；`include_domains` / `exclude_domains`；`country`；`language`。
- **响应**：`results[]` = `title` / `url` / `content`（约 500 字符片段，`advanced` 约 800）/ `score` / `published_date`（`Tue, 11 Mar 2025 17:00:00 GMT` 格式）/ `favicon`；另有 `response_time`、`usage.credits`。
- **免费**：1,000 credits/月，**No credit card required**；超出按 $0.008/credit（basic 搜索 1 credit ≈ $8/1,000）。
- **计费要点**：basic 1 credit、advanced 2 credits；失败/提取失败不扣。免费档用尽后请求会停止，直到下月重置或升级。
- **错误**：401 key 无效；429 限流；432 计划额度超限；433 PayGo 限额；434 Flex 容量不足（可重试或去掉 `max_age_hours`）；500 内部错误。
- **与本 spec 的匹配**：默认 `max_results` 10，正好符合 FR-006 上限；`time_range` 与 spec 的 day/week/month/year 一一对应；`include_published_date` 提供可选发布日期。`include_answer` 会生成 LLM 答案，属于“工具内合成答案”，不做（Out of Scope）。
- **注意**：免费档速率/容量低于付费档；`published_date` 仍是 beta，可能为 `null`。不要把 `search_depth=advanced` 设为默认，避免双倍 credit。

## Brave Search API

- **接口**：`GET https://api.search.brave.com/res/v1/web/search`，header `X-Subscription-Token: <key>`，query 参数 `q`、`count`（最大 20）、`freshness=pd/pw/pm/py`、`country`、`search_lang`、`safesearch`、`extra_snippets`。
- **响应**：`web.results[]` = `title` / `url` / `description` / `age` / `page_age` / `profile`；`description` 即 snippet 语义。另有独立的 **LLM Context** 端点（`/res/v1/llm/context`），返回按 token 预算抽取的正文片段——更适合“读页面”，不符合本 feature 只返回搜索结果的契约，暂不用。
- **价格**：$5 / 1,000 请求；**每月赠送 $5 credits**（≈1,000 次）；预付、无订阅；50 rps。
- **免费额度是否需绑卡**：官网未明确写“无需信用卡”，以注册页为准；这是它相对 Tavily 的唯一不确定点。
- **优势**：独立索引（不依赖 Google/Bing）、50 rps、支持 Goggles 自定义排序、`freshness` 语义清晰。
- **与本 spec 的匹配**：`count` 需映射到 spec 的 1–10；`freshness` 与 recency 一一对应；无 `authority` 字段，但 spec 不要求。

## DuckDuckGo HTML（仅兜底）

- **接口**：`GET https://html.duckduckgo.com/html/?q=<query>`，可选 `df=d|w|m|y`。无 key。
- **实测**：2026-11-22 在本机网络直接请求返回 HTTP 200 和结果页，说明“技术上可用”，但这不是官方 API。
- **解析**：结果链接是 `//duckduckgo.com/l/?uddg=<urlencoded>`，需要解码 `uddg`；标题在 `result__a`，摘要在 `result__snippet`；页面结构变更会导致解析失败。
- **风险**：非官方抓取，可能违反 ToS/robots；高频访问会触发验证码/封禁；无发布日期、无权威度、无稳定 SLA；HTML 变更即坏。
- **定位**：作为“无 key 环境”的 fallback，默认关闭；一旦启用，失败分类必须落到 spec 的 `rate limited` / `service unavailable` / `results unavailable`，不能假装成功。
- **不要混淆**：`api.duckduckgo.com` 的 Instant Answer API 是百科/即时答案，不是通用网页搜索，不满足本 feature。

## 其他候选（不推荐）

| 选项 | 结论 |
|---|---|
| Google Custom Search JSON API | 对新客户关闭/额度有限（100 次/天量级），不作为默认 |
| Bing Search API | 已退役（Microsoft 已停止） |
| SearXNG 自建 | 免费开源、隐私好，但需要自托管与维护，且上游引擎仍可能封禁；不适合“开箱即用” |
| SerpAPI / Exa / Parallel 等 | 能力强但以付费为主，免费额度不足以覆盖“默认免费”约束 |

## 与 spec 约束的逐条对应

| spec 约束 | DeepSeek | Tavily | Brave | DDG |
|---|---|---|---|---|
| FR-007 默认免费 ≥200 次/月、无需支付方式 | ❌ 无免费额度 | ✅ 1,000/月、无需卡 | ⚠️ 有 $5/月额度，绑卡待确认 | ✅ 无 key，但稳定性/ToS 不达标 |
| FR-007 付费 provider 不得成为必需 | ✅ 仅可选 | ✅ | ✅ | ✅ |
| FR-002 count 1–10 | ✅（API 支持 1–50，工具侧截到 10） | ✅（`max_results` 10/20） | ✅（`count` 映射到 10） | ✅（取前 N 条） |
| FR-002 recency day/week/month/year | ✅ `after:` / `before:` 映射 | ✅ `time_range` | ✅ `freshness` | ✅ `df` |
| FR-003 title + http(s) URL + snippet (+date) | ✅ 全有，且有 `date` | ✅ 全有，`published_date` beta | ✅ 全有，`age`/`page_age` | ⚠️ 需 HTML 解析，日期不可靠 |
| FR-009 失败分类 | 400/401/402/408/429/5xx 可映射 | 401/429/432/433/434/5xx 可映射 | 401/403/429/5xx 可映射 | 封禁页/解析失败可映射，但不可靠 |
| FR-010 有界等待、不重试 429/畸形 | ✅ | ✅ | ✅ | ⚠️ 反爬下重试更危险 |
| SC-009 200 次/月不付费 | ❌ | ✅ | ✅（若额度可用） | ✅（若未被封） |

## 建议

1. **默认后端：Tavily 免费档**。它把“免费、无需信用卡、结构化 JSON、1,000 次/月”同时满足，最贴合 FR-007/SC-009；默认 `search_depth=basic`，`max_results` 取 spec 的 count（默认 5，最大 10），`time_range` 映射 recency。
2. **可选付费后端：DeepSeek Search API**。作为 `provider=deepseek` 的可选实现，复用 `DEEPSEEK_API_KEY`（或独立 key），仅在配置了 key 且余额可用时启用；缺 key/402 时按 `configuration missing` 处理，不影响默认路径。它的 `rerank_score`/`authority` 可在内部用于排序，但不进入模型侧字段契约。
3. **第二免费后端：Brave**。给已有 Brave 账号的用户一个 50 rps、独立索引的选择；免费额度绑卡问题在 plan 时确认。
4. **无 key 兜底：DuckDuckGo HTML**，默认关闭，文档标注 ToS/稳定性风险；不要把“200 次/月免费”的承诺建立在它上面。
5. **明确不做**：server-side `deepseek_web_search`（工具执行权在厂商）、Fetch 读正文（Out of Scope）、`include_answer` 类“工具内合成答案”（Out of Scope）。

## 来源（访问日期 2026-11-22）

- DeepSeek Search & Fetch 指南：https://api-docs.deepseek.com/guides/search
- DeepSeek Search API Reference：https://api-docs.deepseek.com/api/search/
- DeepSeek 价格（含 Search/Fetch 计费）：https://api-docs.deepseek.com/quick_start/pricing
- DeepSeek server-side Web Tools 与计费说明：https://api-docs.deepseek.com/guides/web_tools/
- DeepSeek 全功能 App API 发布说明（2026-11-13）：https://api-docs.deepseek.com/news/news261113
- Tavily Credits & Pricing（1,000 credits/月、无需卡、basic=1 credit）：https://docs.tavily.com/documentation/api-credits
- Tavily Search API Reference：https://docs.tavily.com/documentation/api-reference/endpoint/search
- Brave Search API 价格（$5/1,000、每月 $5 赠送）：https://api-dashboard.search.brave.com/documentation/pricing
- Brave Search API 首页：https://brave.com/search/api/
- DuckDuckGo HTML 端点（非官方）：https://html.duckduckgo.com/html/
