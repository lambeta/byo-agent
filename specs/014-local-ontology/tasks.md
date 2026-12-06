---

description: "Task list for feature implementation"
---

# Tasks: Local Ontology (types, objects, links, Q&A, export, read-only browser)

**Input**: Design documents from `/specs/014-local-ontology/`

**Prerequisites**: plan.md (required), spec.md (required for user stories), research.md, data-model.md, contracts/

**Tests**: Included deliberately. The project constitution makes eval-driven behavior change non-negotiable (V) and the spec's Independent Test criteria are executable, so every story phase starts with failing tests written against fakes and a temporary home. All tests run offline in `evals/deterministic/` under `make eval`.

**Organization**: Tasks are grouped by user story so each story is a shippable increment. P1 is the MVP slice (offline Q&A over a store seeded in tests or through the manage tools). P2 adds local writes, P3 adds export only (import was removed), P4 adds the read-only browser.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (US1, US2, US4)
- Include exact file paths in descriptions

## Path Conventions

- Single project, package at repository root: `byo/` (source), `evals/` (tests), `specs/014-local-ontology/` (design docs).

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Wire the new package into the running application without changing behavior.

- [x] T001 Add the five `ontology_*` tables to `byo/db.py`'s `SCHEMA` per data-model.md: `ontology_object_types`, `ontology_properties`, `ontology_objects`, `ontology_link_types`, `ontology_links`, with `UNIQUE` constraints (`api_name` COLLATE NOCASE, `UNIQUE(type_id, name)` on properties, `UNIQUE(type_id, key_hash)` on objects, `UNIQUE(link_type_id, from_object_id, to_object_id)` on links) and indexes `(link_type_id, from_object_id)`, `(to_object_id, link_type_id)`. Leave the rest of the schema text unchanged; FTS untouched.
- [x] T002 [P] Add the `ontology` command to `byo/__main__.py` with a command-level `--home PATH` flag (default: chat home) and an `export` subcommand parsing `--output`/`--type`; list `ontology` in `USAGE` and `--help`.
- [x] T003 [P] Add an export fixture under `evals/fixtures/ontology/` in `byo-ontology/1` shape: 3 object types, 4 link types, 12 objects, 15 links, every type has a key property (a BuyingGroup/Person/Product graph is fine). The fixture was deleted on 2026-12-06 with the import path; the format reference now lives in `specs/014-local-ontology/data-model.md` and `byo/ontology/exporter.py`.
- [x] T004 [P] Add one sentence to README.md's feature list saying ontology is local-first with no service to run; touch no other README section.

**Checkpoint**: `python -m byo --help` lists `ontology`; a fresh home initialises the tables and `PRAGMA integrity_check` returns `ok`.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The local store and query engine every story builds on. No user-story work starts until this phase is complete.

**⚠️ CRITICAL**: T005–T015 block every story.

- [x] T005 [P] Create `byo/ontology/store.py` with dataclasses `PropertySpec(name, value_type, required=False, is_key=False, position=0)`, `ObjectType(id, api_name, display_name, description, properties, object_count=0)`, `LinkType(id, api_name, display_name, description, source_api_name, target_api_name, cardinality, link_count=0)`, `OntologyObject(id, type_api_name, props, created_at, updated_at)` with `.label`, `OntologyLink(id, link_type_api_name, from_id, from_type, from_label, to_id, to_type, to_label, props)`, `DeleteReport(kind, api_name, removed)`, `Vocabulary(types, link_types)`, `StoreError(category, message)` (`invalid|conflict|not found`). Implement `normalize_name` enforcing `^[A-Za-z][A-Za-z0-9_]{1,63}$` for type api_names and property names; wrap `sqlite3.IntegrityError` as `StoreError("conflict", ...)`.
- [x] T006 Implement `OntologyStore(conn, clock=time.time)` in `byo/ontology/store.py`: `list_object_types(limit=50)` with `object_count`, `get_object_type(api_name)`, `create_object_type(api_name, *, display_name, description, properties)`, `update_object_type(api_name, *, display_name, description, properties)` (partial patch; api_name immutable), `delete_object_type(api_name, confirm)` where confirm equals `api_name` and `DeleteReport.removed` carries exact counts. Property replacement happens in one transaction.
- [x] T007 [P] Add link-type methods: `list_link_types(limit=50)` with `link_count`, `get_link_type`, `create_link_type(api_name, *, source_api_name, target_api_name, display_name, cardinality="many_to_many", description)`, `update_link_type`, `delete_link_type(api_name, confirm)`. Source/target must exist (`not found`); cardinality in `one_to_one|one_to_many|many_to_one|many_to_many`.
- [x] T008 [P] Add object methods: `create_object(type_api_name, props)`, `update_object(object_id, props)` (patch: `None` clears optional, key change is `conflict`), `delete_object(object_id, confirm)`, `get_object(object_id)`, `list_objects(type_api_name, *, limit=50, offset=0, query="")` → `(objects, total)` with LIKE search and limit cap 200. Enforce declared properties only, required present, `string|number|boolean|date` checks (`date` = `YYYY-MM-DD`), identity `key_hash = sha256(canonical JSON of key values).hexdigest()` with `UNIQUE(type_id, key_hash)` conflicts as `conflict`, and the message `type 'X' declares no key property` when no `is_key` exists.
- [x] T009 [P] Add link methods: `create_link(link_type_api_name, from_id, to_id, props)` (objects exist, endpoints match link type), `delete_link(link_id)`, `list_links(*, type_api_name=None, object_id=None, direction="both", limit=50, offset=0)` → `(links, total)`; cardinality enforced (`one_to_one`/`one_to_many` reject a second outgoing link, `many_to_one`/`one_to_one` reject a second incoming). Deleting a type removes its links in the same transaction.
- [x] T010 Add `vocabulary()` → `Vocabulary(types, link_types)` and `stats()` → `{"object_types", "link_types", "objects", "links"}` counts to `byo/ontology/store.py` (depends on T006–T009).
- [x] T011 [P] Write `evals/deterministic/test_ontology_store.py` with `connect(tmp_path)` fixtures: type/property/link CRUD round-trip, duplicate api_name and duplicate key hash raise `conflict`, no-key type refuses objects, required/bad-date raise `invalid`, delete counts exact, deleting a type removes its objects and links.
- [x] T012 [P] Create `byo/ontology/query.py`: lexer + recursive-descent parser for contracts/query-language.md — `MATCH pattern [WHERE expr] RETURN projection [ORDER BY ...] [LIMIT n] [SKIP n]`, node `(var? :Label? {prop: literal}?)`, rel `-[:TYPE]->` / `<-[:TYPE]-` / `-[:TYPE]-`, WHERE `AND|OR|NOT|comparison|CONTAINS|STARTS WITH|ENDS WITH|IN|IS [NOT] NULL`, projection `*|var|var.prop|COUNT(*)|AS alias`, query ≤ 2000 chars, 2–4 nodes, ≤ 3 relationships. `compile_query(text) -> Plan` frozen dataclass; `QueryError(category, message, offset)` with `syntax|unsupported`; refuse CREATE/MERGE/DELETE/DETACH/SET/REMOVE/DROP/CALL/LOAD CSV/FOREACH/WITH/UNWIND/UNION/subqueries/comma patterns/variable-length `*`/`$params`/pattern predicates with `"<construct> is not supported"`.
- [x] T013 [P] Add planner/executor in `byo/ontology/query.py`: nodes via indexed `ontology_objects` lookup (type + JSON props), rels via `ontology_links`, WHERE in Python over joined rows, group-by for `COUNT(*)` mixed with non-aggregate projections, ORDER BY, OFFSET/LIMIT (default 50, clamp 500), `truncated=True` at 500, `QueryError("too broad", "too many candidates (N > 20000)", offset)` at the cap, unknown type/property as `syntax` errors. `execute_plan(conn, plan) -> QueryResult(columns, rows, truncated)`.
- [x] T014 [P] Write `evals/deterministic/test_query_engine.py`: valid/invalid per clause, offset accuracy, `unsupported` for every refused construct, 2000-char and 20000-candidate limits.
- [x] T015 [P] Write `evals/deterministic/test_ontology_query_exec.py` over a seeded tmp store: property/label filters, CONTAINS/STARTS WITH/IN/IS NULL, 1–3 hop traversals, undirected dedupe, `COUNT(*)` grouped and ungrouped, ORDER BY/LIMIT/SKIP, row cap/`truncated`, `too broad`, and `MATCH (b:BuyingGroup)<-[:MEMBER_OF]-(p:Person) RETURN b.name, count(*) AS people ORDER BY people DESC`.

**Checkpoint**: `make eval` green; a Cypher statement returns rows without HTTP.

---

## Phase 3: User Story 1 - Ask questions and explore the graph offline (Priority: P1) 🎯 MVP

**Goal**: The chat agent answers ontology questions from the local store, keeps the three-step trace (Cypher → exploration → answer) and renders a bounded table, with no external ontology service running.

**Independent Test**: Seed a temporary home through `OntologyStore`, ask a relationship question via a scripted adapter. Expect a `cypher` step, exploration events, an answer naming seeded facts, a table capped at 10 rows/8 columns, and the unsupported-query advice for an undeclared type.

- [x] T016 [P] [US1] In `byo/ontology/service.py`, add `build_prompt(store)` rendering the vocabulary (api_name, display name, properties with key/required marks, link types with direction/cardinality) capped at 4000 chars, and `_write_query(question, prompt, adapter, model)` calling the adapter once with static system text; empty/unparsable response → `OntologyFailure("agent failed", ...)`.
- [x] T017 [P] [US1] In `byo/ontology/service.py`, add `_summarise(question, cypher, rows, adapter, model)` asking the adapter for prose over the bounded rows with an instruction to name only stored facts, falling back to a deterministic Markdown table plus `Returned N row(s)` text (SC-005).
- [x] T018 [US1] Rewrite `OntologyService.__init__` and `ask()` in `byo/ontology/service.py`: `OntologyService(store, adapter=None, model=None, step_sink=None, clock=None)`; sequence empty-question check (`empty query`), emit `start`/`cypher`/`start`(explore)/`end`(explore)/`start`(answer)/`end`(answer) with existing keys (`phase`, `node`, `label`, `thought`, `duration_ms`, `question`, `cypher`), compile, execute, summarise, return `OntologyAnswer` (≤ 10 visible rows, 8 columns) (depends on T016, T017, T012, T013).
- [x] T019 [US1] Map failures in `byo/ontology/service.py` to `OntologyFailure(category, message)` with exact categories `empty query`, `agent failed`, `unsupported query`, `unknown type`, `unknown property`, `too broad`, `invalid response`, `no answer`; parser refusals carry `at offset N` (depends on T018).
- [x] T020 [US1] Update `byo/tools/ontology.py` `make_tools(settings, service)`: keep `ontology_ask` (required `question`) and `ontology_terms` (`query`, `limit` 1..25 default 10) schemas and tool names stable; extend failure text with `unsupported query`, `unknown type`, `unknown property`, `too broad` (depends on T019).
- [x] T021 [US1] Update `byo/tools/__init__.py`: `default_ontology_service(settings, conn)` builds `OntologyService(store=OntologyStore(conn), adapter=build_adapter(settings), model=settings.model)`; pass `conn` through `build_registry`; keep `ontology_service` injection (depends on T019).
- [x] T022 [US1] Update `byo/app.py`: construct the local service with `conn`, keep `set_step_sink(self._record_ontology_step)`, make `_record_ontology_step` tolerate unknown phases (depends on T021).
- [x] T023 [P] [US1] Write `evals/deterministic/test_ontology_ask_local.py`: seed tmp home, script adapter `tool_call("ontology_ask", {"question": ...})` then `text(...)`; assert trajectory order `tool_start` → `tool` → `ontology_step` (cypher/explore/answer), rendered table, and `unsupported query` advice for a missing type.
- [x] T024 [US1] Update `evals/deterministic/test_ontology_tool.py` to run against the local store through `OntologyService(store=...)`, deleting only assertions that require a remote base URL (depends on T023).

**Checkpoint**: chat answers from the local store; `byo trajectory` shows the cypher step; answers cite seeded objects only.

---

## Phase 4: User Story 2 - Create and curate the ontology locally (Priority: P2)

**Goal**: Through the chat agent a user creates, updates and deletes object types, link types, objects and links, with confirmations on deletes and an audit record of every change.

**Independent Test**: In chat, create a type with two properties, add an object, link it, then delete the type after a refused delete without `confirm`; list types and confirm counts; check the trajectory has one `ontology_step` with `phase: "write"` for each mutation.

- [x] T025 [P] [US2] Add the `ontology_types` tool to `byo/tools/ontology.py`: `action` enum `list|get|create|update|delete`, `api_name` required for get/update/delete, `display_name`, `description`, `properties` array of `{name, value_type, required, is_key, position}`, `confirm` for delete; errors `Error: <category>: <message>` (depends on T010).
- [x] T026 [P] [US2] Add the `ontology_link_types` tool to `byo/tools/ontology.py`: `action` enum, `api_name`, `source`, `target`, `display_name`, `description`, `cardinality`, `confirm`; validate source/target exist and cardinality is in the enum (depends on T010).
- [x] T027 [P] [US2] Add the `ontology_objects` tool to `byo/tools/ontology.py`: `action` enum `list|get|search|create|update|delete`, `type`, `object_id`, `props`, `query`, `limit` 1..200 default 20, `offset`, `confirm`; delete confirm equals the object's key label (depends on T010).
- [x] T028 [P] [US2] Add the `ontology_links` tool to `byo/tools/ontology.py`: `action` enum `list|create|delete`, `type`, `link_id`, `from_id`, `to_id`, `object_id`, `direction` in `in|out|both`, `props`, `limit`, `offset`; delete needs no confirm (depends on T010).
- [x] T029 [US2] In `byo/tools/ontology.py`, emit one `ontology_step` with `phase: "write"` per successful mutation through `service.step_sink`: `{"phase": "write", "kind": "object_type|link_type|object|link", "action": "create|update|delete", "api_name": ..., "object_id": ..., "changed": [field names], "removed": {counts}}`; emit nothing on failure (depends on T025–T028).
- [x] T030 [P] [US2] Write `evals/deterministic/test_ontology_manage_tools.py`: every tool's create/get/list/update/delete via `ToolRegistry.execute`, delete without `confirm` → `Error: invalid: ...` leaving the row, delete with `confirm` removes, duplicate create → `conflict`, exactly one `ontology_step` with `phase: "write"` per mutation with the declared keys.
- [x] T031 [P] [US2] Extend `evals/deterministic/test_ontology_ops.py`: `ontology_step` events with `phase: "write"` interleaved with an `ontology_ask` run leave the run intact and open no extra run; runs still start at the `ontology_ask` `tool_start`.
- [x] T032 [US2] Update the four management tools' descriptions in `byo/tools/ontology.py` so the model sees the confirm rule and enum values verbatim (depends on T025–T028).

**Checkpoint**: FR-006…FR-010 hold through tools; `make eval` green; a chat session can seed a home end to end.

---

## Phase 5: Import (removed)

Removed 2026-12-06: ontology import (openKMS REST/file) was dropped; ontologies are created in place.

This phase used to be User Story 3, "Migrate existing ontology content from openKMS". The tasks below were removed or narrowed when the import path was deleted; they are named here so the earlier plan stays traceable:

- **T033–T036** (importer module, `FileSource`, `RestSource`, import engine), **T039** (import trajectory record) and **T040** (`test_ontology_import.py`) were deleted.
- **T037** (`byo/ontology/exporter.py`) and the export half of **T038** remain (`--output`, `--type`, exit 0/1). The `import` half of **T038** (the `byo ontology import` subcommand and `byo/ontology/importer.py`) had been implemented earlier in this work and was deleted on 2026-12-06 together with the rest of the migration path.
- **T041**'s conflict fixture was deleted on 2026-12-06 with the rest of the import path; no code consumed it.
- **T050** (import-only credentials in `config.py`/`.env.example`) was removed; the only ontology setting left is `ontology_enabled`.

Creation happens in place through Phase 4's manage tools, and the export is exercised with `byo ontology export`.

---

## Phase 6: User Story 4 - Browse the ontology read-only in the dashboard (Priority: P4)

**Goal**: The dashboard gains read-only Types and Instances views over the local store, on laptop and phone, with no write path.

**Independent Test**: On a seeded home, open `/dashboard/`: three tabs; Types lists object/link types with counts; Instances filters by type and searches; the detail panel lists incoming/outgoing links; `POST /api/ontology/types` returns 405.

- [x] T042 [P] [US4] Add payload builders to `byo/ops/ontology.py`: `types_payload(home)`, `type_payload(home, api_name)` (None when absent), `objects_payload(home, type=None, page=1, page_size=50, q="")` (`items` with id/type/label/props/updated_at, page, page_size, total, generated_at), `object_payload(home, object_id)` (object + links with direction and other side) (depends on T010, T009).
- [x] T043 [US4] Add routes to `byo/ops/dashboard.py`: `/api/ontology/types`, `/api/ontology/types/<api_name>`, `/api/ontology/objects`, `/api/ontology/objects/<object_id>` beside `/api/ontology`; GET only (405 otherwise), 404 `{"error": ...}` for unknown names (depends on T042).
- [x] T044 [P] [US4] Add the Types tab to `byo/ops/static/js/ontology.js`: table of object types (api_name, display name, properties with key marks, object count, link types) plus a link-type section; no write controls.
- [x] T045 [P] [US4] Add the Instances tab to `byo/ops/static/js/ontology.js`: type filter, search box, paginated rows, detail panel with properties and incoming/outgoing links; reuse existing fetch/escape helpers.
- [x] T046 [US4] Add styles to `byo/ops/static/css/dashboard.css` for the new tables, detail panel and tabs, keeping the desktop three-column layout and the phone single-column layout (depends on T044, T045).
- [x] T047 [P] [US4] Write `evals/deterministic/test_ontology_dashboard.py`: payload shapes for all four endpoints (incl. 404), a seed → payload round-trip, and a 405 assertion at the handler level where exercisable without a socket.
- [x] T048 [US4] Add a README subsection `Ontology browser` (one paragraph + endpoint table), cross-linked from the dashboard section; no other README edits (depends on T043).

**Checkpoint**: all 9 SCs observable through dashboard and CLI; the browser has no write path.

---

## Phase 7: Polish & Cross-Cutting Concerns

- [x] T049 [P] Run every quickstart.md section literally on a scratch home (`/tmp/byo-ontology-demo`), fixing documentation mismatches only, and record commands + observed output for the PR description (depends on T024, T030, T047).
- [x] T051 [P] Add the new ontology test modules (store, query grammar, query executor, ask-local, manage tools, ops, dashboard) to the eval suite's README index line, with the offline guarantee (depends on T047).
- [x] T052 Run `make eval` and `make lint` (ruff), triage pre-existing failures separately, leave the tree green for the ontology modules (depends on T049–T051).
- [x] T053 [P] Re-read FR-001…FR-020 against implemented tools/endpoints and note partially observable FRs in the PR description instead of expanding scope (depends on T052).

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: no dependencies.
- **Foundational (Phase 2)**: depends on Setup; blocks all stories. Store (T005–T011) and query engine (T012–T015) are independent and parallel.
- **US1 (Phase 3)**: depends on Foundational (store + query engine).
- **US2 (Phase 4)**: depends on Foundational (store); independent of US1.
- **US4 (Phase 6)**: depends on Foundational (store); testable with a seeded home.
- **Polish (Phase 7)**: depends on all desired stories.

### User Story Dependencies

- US1 (P1): query engine + service; no cross-story dependency.
- US2 (P2): store CRUD + tools; no cross-story dependency.
- Export CLI (no story now): store + `exporter.py` + `byo ontology export`; independent of the stories.
- US4 (P4): store reads; no cross-story dependency (fixture-seeded).

### Within Each User Story

- Tests before implementation (constitution V); each test task pairs with the implementation task it validates.
- Dataclasses before services, services before tools/endpoints, core before integration.

### Parallel Opportunities

- All Setup [P] tasks run together.
- T005 precedes T006–T009; T012 precedes T013; T011/T014/T015 run after their implementation tasks.
- US1: T016/T017 together; T018/T019 sequential; T020/T023 after.
- US2: T025–T028 together; T030/T031 in parallel afterwards.
- Export: T037 is independent of every story; the export half of T038 follows it.
- US4: T044/T045 together; T046 after both; T047 after T043.

---

## Parallel Example: User Story 1

```bash
Task: "T016 [US1] build_prompt + _write_query in byo/ontology/service.py"
Task: "T017 [US1] _summarise fallback in byo/ontology/service.py"
```

## Parallel Example: User Story 2

```bash
Task: "T025 [US2] ontology_types tool in byo/tools/ontology.py"
Task: "T026 [US2] ontology_link_types tool in byo/tools/ontology.py"
Task: "T027 [US2] ontology_objects tool in byo/tools/ontology.py"
Task: "T028 [US2] ontology_links tool in byo/tools/ontology.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Phase 1 Setup → Phase 2 Foundational (store + query engine) → Phase 3 US1.
2. **STOP and VALIDATE**: seed a home through `OntologyStore`, ask three questions in chat, check the cypher step and bounded table.
3. Ship the MVP: local Q&A with no openKMS dependency.

### Incremental Delivery

1. Setup + Foundational → foundation ready.
2. US1 → demo offline Q&A (MVP).
3. US2 → demo creating a type, an object and a link in chat.
4. Export → run `byo ontology export` on the demo home and inspect the `byo-ontology/1` JSON.
5. US4 → browse the same data read-only in the dashboard.

### Parallel Team Strategy

- After Foundational: one teammate per story (US1, US2, US4) with fixture-based tests; merge US1 → US2 → US4 to keep the store API stable.

---

## Notes

- [P] tasks touch different files or independent sections with no dependency on incomplete work.
- The store is the only writer; tools, exporter and dashboard go through it.
- Query execution is read-only by construction; writes never go through Cypher.
- The export carries ontology content only; never put credentials or unrelated tables in it.
- Keep `ontology_ask`/`ontology_terms` names and `phase` keys stable: `byo/ops/ontology.py` and `byo trajectory` depend on them.
