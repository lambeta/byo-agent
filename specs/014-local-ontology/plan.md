# Implementation Plan: Local Ontology

**Branch**: `014-local-ontology` (working tree is on `main`; no branch was created) | **Date**: 2026-12-05 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `/specs/014-local-ontology/spec.md`

## Summary

Bring the ontology capability into byo-agent itself: a local ontology store in the existing per-home `state.db`, a bounded Cypher reader that can only read, adapter-backed question answering that keeps today's three-phase step vocabulary, CRUD tools for object types, link types, objects and links, a one-way file export for backup, and a read-only dashboard view. When this lands, questions are answered and the ontology is managed with no external service running.

## Technical Context

**Language/Version**: Python 3.11+ (`requires-python = ">=3.11"`, ruff `target-version = "py311"`)
**Primary Dependencies**: none added — standard library `sqlite3`, `json`, `hashlib`, `urllib`, `dataclasses`; existing runtime dependencies (anthropic, openai, mcp, rich, python-dotenv) untouched; model work goes through `byo.loop.adapters`
**Storage**: SQLite — five `ontology_*` tables added to the existing `state.db` (WAL already enabled by `byo/db.py`)
**Testing**: pytest offline deterministic suite in `evals/deterministic` (fake adapters, scripted model answers, temporary homes); `make eval`
**Target Platform**: macOS/Linux local CLI (`byo`) and localhost dashboard (127.0.0.1)
**Project Type**: single Python package `byo/` with `evals/`
**Performance Goals**: type and link-type listing under 100 ms at 200 types; question round trip p95 under 10 s with a hosted model (model latency dominates); a capped graph query over 100k objects and 1M links under 2 s
**Constraints**: no external ontology service needed; offline by default; no new runtime dependencies; generated queries are read-only; destructive changes require explicit confirmation; model credentials come from environment or config and never reach traces
**Scale/Scope**: 200 object types, 100k objects, 1M links per home; single user; dashboard read-only; creation happens through the agent's tools; export is one-way for backup

## Constitution Check

*GATE: evaluated before Phase 0; re-checked after Phase 1.*

| Principle | How the plan satisfies it | Status |
|---|---|---|
| I. Build From Primitives | The lexer, parser, planner, executor and exporter are written in-repo; no graph database, ORM or agent framework; `sqlite3` is a storage primitive, not control flow | PASS |
| II. Provider-Agnostic Model Boundary | Query writer and answer summariser call the existing adapter; prompts are static in-repo text; offline tests run a scripted adapter | PASS — one nested-call helper, tracked in Complexity Tracking |
| III. Small Modules, Narrow Contracts | `store.py`, `query.py`, `service.py`, `exporter.py` each own one concern behind a typed interface documented in `contracts/` | PASS |
| IV. Observable by Default | Question runs keep `ontology_step` events verbatim; every successful mutation appends one `ontology_step` trajectory event with `phase: "write"`; dashboard reads the trace | PASS |
| V. Eval-Driven Behavior Change | Each slice lands with offline cases; question-answering cases record a baseline before and after the prompt/loop change | PASS |

Post-Phase 1 re-check: PASS. Two bounded items are declared below: the hand-written Cypher subset and the in-tool model calls.

## Project Structure

### Documentation (this feature)

```text
specs/014-local-ontology/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── checklists/requirements.md
└── contracts/
    ├── query-language.md
    ├── store.md
    ├── tools.md
    └── dashboard-and-cli.md
```

### Source Code (repository root)

```text
byo/
├── db.py                      # additive ontology_* tables in SCHEMA
├── __main__.py                # the `byo ontology --home PATH export ...` subcommand
├── config.py                  # ontology enable flag, no new required settings
├── ontology/
│   ├── __init__.py
│   ├── store.py               # SQLite access, validation, CRUD, vocabulary, search
│   ├── query.py               # lexer, parser, planner, executor (read-only subset)
│   ├── service.py             # ask()/terms(): writer, executor and answer over the store
│   └── exporter.py            # store -> byo-ontology/1 JSON, atomic, optional --type
├── tools/
│   └── ontology.py            # ontology_ask, ontology_terms, ontology_types,
│                              # ontology_link_types, ontology_objects, ontology_links
├── ops/
│   ├── ontology.py            # existing runs + schema and instance read models
│   ├── dashboard.py           # read-only /api/ontology* endpoints
│   └── static/js/ontology.js  # Runs, Types and Instances tabs

evals/
├── deterministic/
│   ├── test_ontology_store.py
│   ├── test_query_engine.py
│   ├── test_ontology_query_exec.py
│   ├── test_ontology_ask_local.py
│   ├── test_ontology_steps.py
│   ├── test_ontology_tool.py
│   ├── test_ontology_manage_tools.py
│   ├── test_ontology_ops.py
│   └── test_ontology_dashboard.py
```

**Structure Decision**: the project stays a single package. The subsystem mirrors the existing layering — `ontology/` for domain and storage, `tools/` for model-facing tools, `ops/` for read models — and the CLI subcommand sits in `byo/__main__.py` beside chat and dashboard, so each layer is testable offline and the store shares `state.db` with the rest of the home.

## Phase 0: Research Output

`research.md` records ten decisions with rationale and rejected alternatives: storage location, query surface, execution engine, text-to-query, answer composition, identity and idempotency, destructive confirmation, object search, dashboard shape, and dependency policy. The import-source decision is kept only as a removed note. No `NEEDS CLARIFICATION` remains.

## Phase 1: Design Output

`data-model.md` defines tables, identity, validation and delete semantics; `contracts/` defines the query language, store API, tool schemas, and dashboard/CLI surfaces; `quickstart.md` gives runnable validation scenarios.

## Implementation Slices

1. **Store** — `ontology_*` schema in `byo/db.py`, `store.py`, validation, and the store test suite (FR-002 through FR-008, storage half).
2. **Query engine** — lexer, parser, planner, executor over the store, plus rejection cases (FR-009 read path, FR-010).
3. **Ask** — writer, answer, service, `ontology_ask` and `ontology_terms`, keeping the existing step vocabulary (FR-009, FR-011, FR-012, FR-019).
4. **Manage** — `ontology_types`, `ontology_link_types`, `ontology_objects`, `ontology_links`, write events, confirmation (FR-003 through FR-008, FR-012).
5. **Export** — `exporter.py` and the `byo ontology export` command (FR-018). Removed 2026-12-06: ontology import (openKMS REST/file) was dropped; ontologies are created in place by slice 4's manage tools.
6. **Surface** — dashboard tabs and endpoints (FR-015), config and docs (FR-016, FR-017), eval coverage (FR-020).

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| Hand-written Cypher subset (lexer, parser, planner, executor; roughly 700 lines with tests) | The query text is the auditable artifact FR-009 and SC-005 demand, and the existing `cypher` step event, tool output and dashboard rendering are built on it; a grammar subset keeps the read-only rejection in FR-010 provable by construction | A JSON pattern DSL is trivial to validate but drops the artifact the user inspects, changes the model contract and the dashboard, and cannot be compared with an existing query artifact; tool-only composition gives no single query to audit or replay |
| Query writer and answer summariser make model calls inside a tool | Natural-language question to query and rows to prose are model work; putting them behind the adapter keeps the model boundary honest and testable offline | A deterministic template writer and summariser avoid the calls but only answer keyword-shaped questions and produce stilted answers, failing the SC-001 bar for "answerable" |
| Object search uses `LIKE` over the JSON property column | Zero-migration and correct at the specified 100k-object scale with the type index; synonym handling stays in the writer prompt | An FTS5 mirror over JSON needs shadow tables and triggers per property; it stays a documented follow-up if measurements show LIKE is insufficient |
