# Research: Local Ontology

Phase 0 output for `plan.md`. Each decision names the alternative that was rejected and why, so a later reader can re-open it deliberately instead of guessing.

## R1 — Where the ontology lives

**Decision**: five `ontology_*` tables inside the existing per-home `state.db`, property values kept in a JSON text column, instances and links in their own rows with indexes on type, from and to.

**Rationale**: one file per home (a backup is one file copy), the same WAL and `busy_timeout` settings, the same `sqlite3.Connection` already handed to tools, ops and the dashboard, and no second migration mechanism.

**Alternatives considered**: a separate `ontology.db` — two WAL files, two backup paths, no cross-file joins, and a second connection in every entry point; Neo4j or an embedded graph engine — an external runtime contradicts FR-001 and SC-003 and the offline constitution; JSON documents on disk — no paging, filtering or joins at 100k objects.

## R2 — What the model writes

**Decision**: the model writes Cypher text; an in-repo bounded subset parses and executes it.

**Rationale**: the query is the reviewable artifact FR-009 and SC-005 require; the existing `cypher` trajectory event, the tool rendering and the dashboard already render exactly this text; and a generated query is text a person can read, replay and compare against stored rows.

**Alternatives considered**: a JSON pattern DSL — safe by construction, but it changes the artifact the user inspects, the dashboard, the trajectory shape and the replay story; tool-only composition (`ontology_objects` lookups chained by the model) — no single auditable query, no paging story, and the model has to orchestrate joins by hand.

## R3 — Execution engine

**Decision**: the planner turns the AST into an ordered plan; the executor runs one indexed SQL statement per pattern (label scan for the first node, index seek plus join for each relationship), projects the requested columns, and caps the result at 500 rows.

**Rationale**: SQLite already indexes type, from and to; nothing is materialised into memory; the cap makes the worst case bounded and testable.

**Alternatives considered**: loading the graph into dictionaries per question — 1M links makes cold start and memory the dominant cost; a recursive CTE — unbounded and impossible to reject syntactically, which breaks the read-only gate; hand-rolled hash joins in Python — reimplements indexes badly.

## R4 — Text-to-query

**Decision**: one adapter call per question with a static system prompt plus a compact vocabulary rendered from the store (object type api_name, declared properties with key flags, link types with endpoints). Model failure maps to the existing `OntologyFailure("agent failed")` category.

**Rationale**: the adapter keeps the provider boundary (constitution II); grounding in the local vocabulary is what made openKMS answers usable and is the main defence against hallucinated labels; no remote text-to-cypher endpoint is needed.

**Alternatives considered**: deterministic keyword-to-template matching — covers a small share of real questions and hides the rest; calling openKMS `/api/ontology/text-to-cypher` — requires the service we are removing; fine-tuning — no eval budget for it.

## R5 — Answer composition

**Decision**: a second adapter call composes prose from the returned columns and rows; if it fails or returns empty, a deterministic rendering (counts, first rows as a table) is used instead. Both paths record the same steps and the rows stay visible in the tool output.

**Rationale**: FR-009 asks for the answer plus evidence; SC-005 requires that a fabricated answer is detectable by reading the query and rows. Model latency dominates the round trip, so one extra call is acceptable within the 10 s goal.

**Alternatives considered**: deterministic-only summary — cheap and honest but stilted, and fails the SC-001 intent of an answer that reads like an answer; model-only prose with no rows — unverifiable.

## R6 — Import source (removed)

Removed 2026-12-06: ontology import (openKMS REST/file) was dropped; ontologies are created in place.

**History**: the planned decision was openKMS REST by default (list object types, list link types, page instances per type, read links) with a `byo-ontology/1` JSON file as the offline path, both normalised into one `SourceRecord` shape. It was dropped because creation now happens in place through the manage tools; the export file remains a backup and inspection artifact. The format fixture was subsequently removed; the format example now lives in `specs/014-local-ontology/data-model.md` and `byo/ontology/exporter.py`.

## R7 — Identity and idempotency

**Decision**: object identity is the SHA-256 of the canonical JSON array of the type's key-property values, unique per type (`UNIQUE(type_id, key_hash)`); link identity is `(link_type, from_object, to_object)`. A second create with the same identity is refused as `conflict` and names the existing id; updates take the existing object or link by id.

**Rationale**: stable across homes and exports; satisfies FR-005 without trusting client-supplied row ids. A type that declares no key property cannot store objects: the store refuses the create with a named error, so the tool surfaces it before anything is written.

**Alternatives considered**: client-supplied ids as primary keys — collide or dangle across homes; deduplicating on full property equality — expensive and ambiguous; soft-deleted duplicates — violates FR-007's plain removal.

## R8 — Destructive confirmation

**Decision**: deleting an object type or link type through a tool requires `confirm` to equal the target's api_name, and deleting an object requires `confirm` to equal its key label; a mismatch returns an error naming what would be removed and how many dependants exist. Deletes remove rows (no soft-delete) and report counts.

**Rationale**: one call, bound to the exact target, satisfies FR-007 and FR-008 without a second endpoint or session state.

**Alternatives considered**: a preview endpoint followed by a second call — the target can change between calls and the binding lives in the client; soft delete — keeps stale rows and complicates every read path.

## R9 — Object search

**Decision**: `LIKE` over the JSON property text, scoped to the type where given, ordered by id, limited to 50 with a total count.

**Rationale**: correct at the specified scale, no schema churn, and it is only used by FR-003 listing/search.

**Alternatives considered**: an FTS5 mirror over JSON — shadow tables plus triggers per property plus reindex on every write; generated columns per property — schema changes on every type edit.

## R10 — Dashboard

**Decision**: read-only JSON endpoints under `/api/ontology*` (types, one type, objects, one object with its links) consumed by `ontology.js`, which gains Types and Instances tabs next to the existing Runs tab.

**Rationale**: matches the existing `/api/ontology` pattern, keeps SC-006's read-only promise, and the HTML shell stays a shell.

**Alternatives considered**: server-rendered HTML — mixes view and data, no reuse by tests; a write UI — out of scope and would weaken the read-only guarantee.

## R11 — Dependencies

**Decision**: no new runtime or dev dependency; the lexer and parser are hand-written.

**Rationale**: the dependency budget in the constitution; the grammar is deliberately small, and a third-party Cypher parser would still not give us the planner or the read-only guarantees.

**Alternatives considered**: `lark`/`lark-parser` — generic grammar tool, more code than a targeted lexer; `pycypher` or a Neo4j client parser — large surface, unclear subset, new runtime dependency.

## Open questions carried into implementation

- `LIKE` search at 100k objects — not yet profiled at that volume; an FTS5 mirror stays a documented follow-up if the measurement is poor.
