# Data Model: Overview Demo GIF

**Feature**: `specs/011-overview-demo-gif/spec.md` | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md) | **Date**: 2026-11-24

The feature introduces no database tables and no product data model. The "data" is a committed
fixture, a throwaway local home, one binary asset and the embeds that point at it. Entities below
are the objects the harness, the checks and the documentation must agree on.

## 1. Demo turn

The scripted conversation recorded in the GIF.

| Field | Type | Rules |
|-------|------|-------|
| `prompt` | text | Fixed: `成都今天适合穿什么衣服？` Short, neutral, no personal data. |
| `gate_response` | response | First scripted response; must parse as the gate JSON `{"needs_memory": false, "reason": "..."}`. |
| `tool_name` | text | Exactly `query_weather`, served from the committed snapshot (no network, no path in the result). |
| `tool_args` | object | `{"place": "成都"}` — pinned; the weather clock is pinned to `2026-11-24T07:15Z`, so "today" never moves. |
| `tool_output` | text | Rendered from `evals/fixtures/models/overview-weather.json`: current 13.2 °C overcast plus four daily lines (no path, no personal data). |
| `reply` | text | Fixed: `成都今天 9.9–13.8°C，阴有小雨，建议穿薄羽绒或风衣加毛衣，出门带伞。` |
| `iterations` | integer | 2 (one tool round, then the final reply). |
| `observed_stages` | ordered list | `gate` → `llm/tool_use` → `tool/query_weather` → `llm/end_turn` → `reply` → `receipt/timeline`. |

**Validation**: replaying the fixture through `Agent` twice yields the same `tool_name`, `tool_args`,
`reply` and iteration count, with exactly one tool call and no model/network call.

**State transitions during a recording**:

```text
idle Overview
  → user sends prompt
  → gate_start (gate lane "deciding")
  → gate (skip; reason visible)
  → loop step / model call (loop lit)
  → tool_start → tool (query_weather card, 成都 snapshot result)
  → reply streams (output lane) → receipt/timeline
  → idle Overview with the completed turn in the list
```

## 2. Scripted response (fixture entry)

One element of `responses` in `evals/fixtures/models/overview-demo.json`; it is the existing
`ScriptedAdapter` schema, not a new format.

| Field | Type | Rules |
|-------|------|-------|
| `text` | text (optional) | Present on the gate JSON and the final reply; also the "thinking" line before a tool call. |
| `tool_calls` | list (optional) | At most one; `name` = `query_weather`, `args` = the pinned object; stable `id`. |
| `stop_reason` | text | `tool_use` for the tool round, `end_turn` otherwise (defaults follow the existing adapter). |
| `usage` | object | Fixed small integers; keeps the receipt stable for the recording. |
| `delay_ms` | integer | Gate 500, tool decision 900, final reply 700 — pacing floors only, never a correctness input. |

**Validation**: exactly three responses, in the order gate → tool call → reply; the first is valid
gate JSON; the fixture loads via `load_script("overview-demo")`.

## 3. Demo home

A temporary, disposable `BYO_HOME` for the recording.

| Field | Type | Rules |
|-------|------|-------|
| `home` | path | `tempfile.mkdtemp(prefix="byo-demo-")`, removed or left under the OS temp dir. |
| `state.db` | SQLite | Created empty by `Settings.ensure_home()`; no rows seeded. |
| `trajectories/` | directory | One JSON Lines trace from the recorded turn (proves the turn ran). |
| `TZ` | text | `UTC` for the demo process, so clocks in frames are stable. |
| `api_key` | none | Never read: the scripted adapter is injected, so no credential is required or loaded. |

**Validation**: after a demo run, the real `~/.byo` is byte-for-byte unchanged (the harness never
calls `load_settings()` without an explicit home), and every written file is under the temp home.

## 4. Demo asset (GIF)

| Field | Value / rule |
|-------|--------------|
| `path` | `docs/media/overview.gif` (regular committed file, not LFS, not a submodule) |
| `format` | GIF87a or GIF89a |
| `width` | 960–1280 px (target 1200) |
| `height` | aspect from the 1200×750 capture; not otherwise constrained |
| `duration` | 8–15 s |
| `fps` | ≥ 12 (target 15) |
| `size` | ≤ 5 MB (target ≤ 3 MB) |
| `loop` | infinite loop (`-loop 0`) |
| `content` | The Overview during one demo turn; no key, credential, email, real name, host name or absolute path in any frame |
| `theme` | The dashboard's light theme (default); self-contained background |

**Validation**: the checks in §6 read these fields from the file bytes and the README.

**Lifecycle**: `missing` → `recorded locally` → `trimmed/encoded` → `verified by checks` →
`committed in the same change as the UI change it reflects`; any later Overview change moves it
back to `stale` until re-recorded (or explicitly waived in the same change).

## 5. Embed entry

| Field | README entry | HTML snippet |
|-------|--------------|--------------|
| `src` | `docs/media/overview.gif` | `docs/media/overview.gif` (copied asset adjusts path) |
| `alt` | Non-empty; names gate, tool call, reply | Same text as README |
| `width` | Rendered via Markdown image, natural size | `width="1200"` |
| `caption` | One sentence naming the same stages | Optional paragraph next to the image |
| `runtime` | None | None: no `<script>`, `<video>`, audio or autoplay |

**Validation**: the README contains the path and a non-empty alt text; `docs/overview-demo.md`
contains an `<img` snippet with the same path and alt text; no `<video>`/`<script>` in either.

## 6. Demo checks (offline)

| Check | Input | Pass condition |
|-------|-------|----------------|
| `asset_present` | `docs/media/overview.gif` | Regular file exists |
| `gif_magic` | first 6 bytes | `GIF87a` or `GIF89a` |
| `gif_dimensions` | logical screen descriptor | 960 ≤ width ≤ 1280; height > 0 |
| `gif_size` | file bytes | ≤ 5 × 1024 × 1024 |
| `gif_duration` | sum of graphic-control delays | 8 ≤ seconds ≤ 15 |
| `gif_fps` | frame count / duration | ≥ 12 |
| `readme_embed` | `README.md` | Contains `docs/media/overview.gif` and a non-empty `alt` text |
| `docs_snippet` | `docs/overview-demo.md` | Contains `<img`, the asset path and the alt text |
| `demo_deterministic` | fixture replay ×2 | Same stages, `query_weather` only, fixed reply, 2 iterations |
| `demo_offline_home` | replay settings | Home under the temp dir; no read/write of `~/.byo` |
| `no_secret_or_path` | text sources (fixture, docs, README) | No key patterns, emails, `$HOME`/`/Users/`/`/home/` paths in text sources; frames are checked in the manual review (a GIF cannot be read as text) |

Relationships: the **demo turn** is defined by the **scripted responses**; it runs in the **demo
home**; the **demo asset** is a recording of that turn; the **embed entries** point at the asset;
the **demo checks** assert all of the above.
