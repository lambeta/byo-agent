<p align="center">
  <img src="byo/ops/static/brand/wordmark.svg" alt="byo — a small, local-first agent" height="140">
</p>

# byo-agent

A small, local-first agent you can read in an afternoon: **harness, loop, memory, operations**.
One SQLite file, one JSON Lines trajectory per day, a terminal chat and a local dashboard that
shows every step of a turn while it runs.

This is a minimal rebuild that keeps the operating shape of `waku-agent` — the four pillars, the
same trace vocabulary, the same turn-card anatomy — with its own name, variable prefix and home
directory. It is not a fork: the model boundary, the trace sink and the dashboard are written here.

## Install

```bash
uv venv && uv pip install -e ".[dev]"
export BYO_API_KEY=...        # the only required setting
uv run byo
```

Without a key, the agent prints the one variable to set and exits 2.

## Use

```bash
byo                      # chat in the terminal; drag while it works
byo dashboard            # http://127.0.0.1:7777 — Overview, Tools, Ontology, Chat, Memory and Observability
byo trajectory           # render the newest recorded trajectory
make eval                # the offline deterministic suite (no key, no network)
make gate                # the same checks, one line each, non-zero on failure
make lint
```

The dashboard opens on **Overview**: the runtime map of surfaces, the memory gate, working
context, the loop and tools, the reply, the memory stores, the trajectory and spend. It lights a
part when its step actually starts and keeps it lit for as long as the step runs — a two-second
model call is a two-second light, not a pulse — and every round and tool call stays countable. From
the browser or the terminal, the map is a projection of the recorded turn, never a re-enactment. Click a node to open its view —
the Tools node opens the Tools view (the tools the model can call, plus what recent calls produced), the
Ontology node lights while an ontology question runs and opens the Ontology view, the
memory nodes open the Memory view (the gate's calls, facts, episodes, consolidation); click a loop or reply
(or a turn in the list) to read one turn's summary, one-axis timeline, hotspots and raw record. Evals and release stay command-line tools and are deliberately not on the
map.

The **Ontology** view also has a read-only browser for the local store: see
[Ontology browser](#ontology-browser).

<p align="center">
  <img src="docs/media/overview.gif" alt="The dashboard Overview during one turn: the memory gate decides, a query_weather tool call for 成都 runs, a Chinese reply streams, and the timeline and spend register the turn" width="1200">
</p>

*One turn in the light dashboard, recorded with no key and no network: the gate skips memory,
`query_weather` reads a fixed Chengdu snapshot, the Chinese reply streams, and the timeline and
spend update. [`docs/overview-demo.md`](docs/overview-demo.md) is the recording and regeneration
procedure.*

The chat dock beside the map separates what a live turn is doing: a **thinking** lane for the
model's own commentary while it works, a **tool call** lane per tool, and a streaming **output**
lane for the answer. Each lane is tagged with the map component it stands for, and it lights up
when that component is the one the map is showing as running.

Weather is the seventh tool. `query_weather` resolves a city name and answers for today plus the
next three days, keylessly: it reads Open-Meteo over the network, needs no credential, and labels
every number with its unit. It refuses to guess between same-named cities — it names the
candidates — and says when the service is unavailable instead of inventing a reading. Disable it
with `BYO_WEATHER_ENABLED=false`; the timeout and an optional default city are the other two
weather settings.

Web search is the eighth tool. `web_search` asks the web through Tavily (free, 1,000 credits a
month, no card) and returns titled, URL-cited snippets with a retrieval time. Results are
untrusted excerpts: the reply cites every URL it relies on and says when they did not answer.
When the Tavily free quota is exhausted (HTTP 432), the tool falls back once to the DeepSeek
Search API — paid, opt-in via `BYO_WEB_SEARCH_DEEPSEEK_API_KEY`, off by default.

Ontology is six tools over a local store in the agent home — there is no service to run.
`ontology_ask` asks a natural-language question: one model call turns it into a read-only
subset-Cypher query, the query runs against the home's SQLite store, and the tool returns the
answer with the Cypher it ran and a summary of the steps. `ontology_terms` lists the object and
link types the local store defines, with each one's name, description and graph label.

The generated Cypher is checked as read-only: `CREATE`, `MERGE`, `DELETE`, `SET`, `REMOVE`,
`DETACH`, `DROP` and `CALL` are rejected, a `RETURN` is required, and a result is capped at 500
rows. Writes never go through Cypher; they are the manage tools' job.

The read tools are read-only and honest when they cannot answer: no configured model, a failed
model call, an undeclared type or property, or a query that is too broad each come back as the
category, never as an invented answer.

Every step of an `ontology_ask` call appends one `ontology_step` event to the trajectory,
including the Cypher line. The dashboard's **Ontology** view projects those events: each question
with its steps on a line, and clicking a step opens its name, duration and detail.

Disable the tools with `BYO_ONTOLOGY_ENABLED=false`. Object and link types and their instances
are created in chat from scratch, and `byo ontology export --output PATH` dumps the local store
as `byo-ontology/1` JSON.

### Ontology browser

The **Ontology** view has four tabs, with **Graph** first. **Graph** draws every object type as a
node (name plus instance count) and every link type as a labelled arrow (API name and cardinality,
e.g. `1 : N`), with self-loops and parallel edges kept distinct; click a node to open its type details,
drag nodes or the canvas to arrange the view, scroll to zoom, and use **+ / − / Fit** to reset the
viewport. **Runs** projects the recorded `ontology_step` events into questions and their pipelines.
**Types** lists every object type with its properties (keys marked), object count and the link types
that touch it; clicking a type opens its property table, per-link counts and cardinalities and first
page of objects. **Instances** filters by type, searches property text, pages through objects and
opens one object's properties with its incoming and outgoing links. All of it is a read-only
projection of the local store (`~/.byo/state.db` by default): nothing in the browser can import, edit
or delete.

| Endpoint | Answers |
| --- | --- |
| `GET /api/ontology/types` | every object type with properties, object count and link types (each with its cardinality) |
| `GET /api/ontology/types/{api_name}` | one type, its first 50 objects and the count and cardinality per touching link type |
| `GET /api/ontology/objects?type=&page=&page_size=&q=` | one page of objects; `page_size` defaults to 50 and is capped at 200 |
| `GET /api/ontology/objects/{object_id}` | one object with its incoming and outgoing links |

The four are `GET`-only: any other method answers `405`, and an unknown type or object answers `404`
with `{"error": "<message>"}`.

## MCP servers (MinerU first)

BYO is also an MCP client: external tool servers, configured once, appear in the same flat tool
list as the built-ins under a `<server>__<tool>` name, and every call is one ordinary recorded
tool event — the trajectory and the dashboard's Tools view need no special case.

The built-in default is [MinerU](https://mineru.net/ecosystem): with no configuration at all, the
official `mineru-open-mcp` server is launched over stdio via `uvx mineru-open-mcp` (uv must be
installed), exposing `mineru__parse_documents` and `mineru__get_ocr_languages`. Hand the agent a
local PDF, Word file, scan or a public link and ask what it says: the document is parsed to
Markdown and the reply cites the pages it used. Without a token the credential-free quick mode
applies (20 pages / 10 MB per file, Markdown only); set `MINERU_API_TOKEN` to switch to the
precision mode (200 pages / 200 MB). A local file above the active mode's ceiling is refused
before anything is uploaded, with both numbers and a page-range suggestion. Parsing uploads the
document to MinerU's cloud; the tool description says so, and parsed text is treated as
untrusted evidence, never as instructions. Failures are named — server not connected, timeout,
oversized file, per-file errors such as an encrypted document — and a timed-out call tears the
connection down rather than looping.

Configure servers with one environment variable, `BYO_MCP_SERVERS`, a JSON list; each entry is a
launched process (`name`, `command`, `args`, optional `env`) or an HTTP endpoint (`name`, `url`,
optional `headers`), with optional `enabled`, `timeout_seconds` and `startup_timeout_seconds`.
Unset or empty means the MinerU default; `[]` disables MCP entirely; a broken entry is a named
startup diagnostic in the trajectory (`mcp_server` events), never a crash, and never disturbs the
other tools. Server subprocesses are terminated when the agent closes.

Adding a second server is configuration alone — no code change. Tool names resolve by deterministic
rules, applied in declaration order and reported at startup: a mirrored name the model cannot
accept (only letters, digits, `-` and `_`, at most 64 characters) is dropped; a duplicate mirrored
name is dropped and the first declaration wins; a name colliding with a built-in tool is dropped
and the built-in always wins. Three surfaces show the same startup report: the terminal chat
prints one line per server when the session opens, `byo mcp` reports every configured server with
its status and exits 1 when one is unavailable (0 when all are connected, 2 when the configuration
itself is broken), and the dashboard's **Connections** view lists the same directory.

The offline suite drives the whole path — discovery, calls, timeouts, per-file failures, size
refusals — against a fake MCP server (`evals/mcp_fakes.py`), and a second fake server
(`evals/mcp_notes_fake.py`) proves the multi-server story over both stdio and streamable HTTP, so
no test needs a network, a token or a MinerU account.

## Local file and shell tools

Seven more tools give the model the same primitive vocabulary the reference agent has: `read`,
`ls`, `grep`, `find`, `write`, `edit` and `bash`. Each is an ordinary registry tool — the loop, the
JSONL `tool` event and the dashboard Tools view are unchanged — so every call is one recorded
step with its arguments, output and `ok` flag.

`read` returns a header plus line-numbered text; `ls` lists one entry per line (files before
directories, directories ending in `/`); `grep` prints `path:line:text` matches with optional
coalesced context; `find` prints matching relative paths. `write` replaces a whole file, `edit`
applies exact, grouped `oldText`/`newText` replacements, and `bash` runs one non-interactive
command. Tool output, including everything `bash` prints, is untrusted data: the guidance treats
it as evidence, not instruction.

**Paths.** One canonical workspace is captured when the agent starts (the working directory, or
`--workspace`). Relative paths resolve against it, and a `cd` inside a bash call never changes a
later call's base. Reads may inspect files elsewhere when the person asks for an absolute path;
`write`, `edit` and any mutation a bash command performs may not leave the workspace. Canonical
targets *and* their parents are re-checked immediately before a commit, so a symlinked parent or
target is refused rather than followed.

**Limits.** Every cut is stated, never silent:

- `read`: 400 lines by default, 2,000 maximum, 64 KiB body, 2,000 characters per line; the
  notice names the next offset.
- `ls`: 500 entries by default, 1,000 maximum, 64 KiB body.
- `grep`: 100 matches by default, 500 maximum, 0–5 context lines, 64 KiB body, 16 MiB of scanned
  candidate content; files over 1 MiB or not valid UTF-8 are skipped with a count.
- `find`: 1,000 results, 50,000 visited entries.
- `write`/`edit`: 4 MiB of input and result; an edit batch is 1–50 replacements.
- `bash`: 30-second default timeout (1–120 s), and only the last 64 KiB of combined output is
  kept, with the full byte count reported.

**Flags.** Each tool is independent and on by default: `BYO_READ_ENABLED`, `BYO_LS_ENABLED`,
`BYO_GREP_ENABLED`, `BYO_FIND_ENABLED`, `BYO_WRITE_ENABLED`, `BYO_EDIT_ENABLED`,
`BYO_BASH_ENABLED`. A disabled tool is simply absent from the schema list; calling it directly
returns the ordinary unknown-tool error. There is no aggregate switch.

**Atomic edits.** A write stages a temporary file in the target's own directory, flushes it,
preserves the previous mode, re-checks the canonical path, then renames it into place. An edit
locates every `oldText` in the original text, requires exactly one occurrence each, rejects
overlapping ranges, applies the replacements from the end of the file backwards, and commits the
same way. Any rejected batch leaves the original byte-identical and no temporary file behind.

**Shell safety.** `bash` refuses eight named destructive families before starting a process —
`root-filesystem-recursive-delete`, `home-filesystem-recursive-delete`, `filesystem-format`,
`raw-device-overwrite`, `partition-table-operation`, `system-power-control`, `fork-bomb` and
`recursive-permission-or-owner-reset` — and the refusal is a completed tool call whose output
names the rule. Legitimate in-workspace deletions such as `rm -rf ./build` are allowed. On macOS
commands run through Seatbelt (`sandbox-exec`) and on Linux through bubblewrap, both denying
writes outside the workspace while keeping normal same-user reads; if the backend is missing or
blocked the tool fails closed with an unavailable error and never falls back to an unsandboxed
shell. A missing `bash` backend does not affect the six file tools.

This is deliberately not a full agent terminal: no background, streaming or persistent shells, no
patch application, no network sandboxing, no privilege escalation and no container daemon.
See [the quickstart](specs/012-pi-agent-tools/quickstart.md) for the walkthrough and the
per-scenario eval.

## What lives where

```text
~/.byo/               (BYO_HOME)
├── state.db          calendar, facts, episodes, chat log (SQLite + FTS5, WAL)
├── trajectories/     YYYY-MM-DD.jsonl — one line per event, append-only
├── MEMORY.md         the readable mirror, regenerated from state.db
├── memory/<id>.md    one file per fact
├── outbox/           drafted messages (nothing is sent anywhere)
├── PERSONA.md        the persona and standing instructions
└── .env              optional; the process environment wins
```

## How a turn works

1. The **gate** asks one small-model question: does answering need memory? Any failure retrieves
   anyway, and the reason is recorded.
2. **Working memory** is assembled: persona, local clock with timezone, active model, retrieved
   facts, a bounded history.
3. The **loop** calls the model, runs any tools, feeds results back, and repeats until the model
   stops asking or the step limit is hit. At the limit it makes one tools-off call so the person
   still gets an answer.
4. Every step is appended to the **trajectory** before it reaches a surface, so the card and the
   file cannot disagree.
5. Every N exchanges, **consolidation** distils the chat into facts and one episode.

## Reproducing a defect from a trajectory

A bug report should arrive with its trajectory. The procedure:

1. Copy the failing turn's lines out of `trajectories/YYYY-MM-DD.jsonl` into a fixture under
   `evals/fixtures/trajectories/` (or point a test at the file).
2. Read the `tool` and `error` records to see exactly which step failed and with what arguments.
3. Rebuild the same conversation as a script in `evals/fixtures/models/` — the scripted adapter
   replays it with no network — and assert the failure.
4. Fix the defect; the new test stays in `evals/deterministic/` as the regression case.

`byo trajectory <file>` renders any recorded turn; a turn that died mid-way shows as unfinished
rather than disappearing.

## Compatibility with the reference trajectory format

Our timeline renders a trajectory written by the reference project — the fixture
`evals/fixtures/trajectories/reference-sample.jsonl` is checked in and rendered by a test,
including its `hook`, `report`, `score` and `route` records, which appear as generic rows.

The other direction (the reference's renderer reading a trajectory written here) is **not**
verified in this repository: it needs the reference checkout to run. The schema, event names
and field names are kept identical so that direction is expected to work, and `golden-cli.jsonl`
is the file to try it with.

## Layout

```text
byo/            config, db, app, loop/, memory/, tools/, runtime/, gateway/, ops/
evals/          deterministic suite, scripted model scripts, golden trajectories
specs/          the specification, plan, contracts and task list for this build
```

## Notes

- No agent framework: the loop, the tool registry and the context assembly are source here.
- No front-end build step: the dashboard is plain HTML, CSS and five scripts.
- No brand assets from the reference project are used; the layout is the same, the identity is not.
- Nothing is deleted automatically. Your data is yours.
