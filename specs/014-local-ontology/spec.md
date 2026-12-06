# Feature Specification: Local Ontology

**Feature Branch**: none — implementation happened in the working tree on main (no branch was created)

**Created**: 2026-12-05

**Status**: Draft

**Input**: User description: "将 openKMS 中的 ontology 相关功能迁移到当前项目" — localize the ontology capability inside byo-agent (no external openKMS service at runtime), with read and write.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ask the business data a question offline (Priority: P1)

A person has ontology data in byo-agent: object types such as products and diseases, and the links between them. They ask a plain-language question ("which critical-illness products cover carcinoma in situ?"). The agent finds the relevant types, runs a read-only graph query against the local ontology, and answers with the query and the rows behind it. No external ontology service is running and the machine is offline.

**Why this priority**: The person's own business data must answer questions without a second service to install, start and secure. Every other story only makes this one possible or trustworthy.

**Independent Test**: With no external service and no network, ask a question that needs a link traversal against a fixture ontology; the reply shows the query, a row sample and step timings, and no request leaves the machine.

**Acceptance Scenarios**:

1. **Given** locally created data and no external service, **When** a question needs a join across two object types, **Then** the reply states the answer, the read-only query, a row sample and the per-step record.
2. **Given** a question naming a type or property that is not defined, **When** it is asked, **Then** the reply names the closest known types and asks for a narrower question instead of inventing data.
3. **Given** a generated query containing a write or schema operation, **When** the run starts, **Then** it is refused before execution, names the offending construct, and changes nothing.
4. **Given** more rows than the display cap, **When** the query returns, **Then** the reply states the true total, shows the capped sample, and keeps the applied cap in the stored run.

---

### User Story 2 - Govern schema and instances locally (Priority: P2)

An operator, or the agent acting for them, creates object types with properties and key properties, link types between them, then objects and links. They edit values, correct mistakes and remove records. Every write is validated, and destructive actions need an explicit confirmation naming what will disappear.

**Why this priority**: Data is only useful if it can be corrected in place; otherwise every fix needs a second tool instead of the one reading the data.

**Independent Test**: From an empty store, create two types with keys, objects, a link type and a link, read them back, then attempt invalid writes and confirm each is refused with a reason and nothing partial is stored.

**Acceptance Scenarios**:

1. **Given** an empty store, **When** a type is created with a display name, stable code name, declared properties and a key property, **Then** it lists with its property count; a duplicate display name or code name is refused and quoted.
2. **Given** two types, **When** a link type is created with source, target and cardinality, **Then** it lists with both endpoints and the cardinality; a missing endpoint type is refused.
3. **Given** a type with key properties, **When** an object missing a key value is created, **Then** the write is refused naming the missing property; a second object with the same key values is refused as a duplicate.
4. **Given** two objects and a link type, **When** a link is created, **Then** it is readable from both endpoints; a missing endpoint or a one-to-one cardinality violation is refused with the reason.
5. **Given** a type with dependents, **When** deletion runs without confirmation, **Then** it is refused and the dependent counts are quoted; **When** repeated with confirmation naming the type, **Then** type and dependents are removed and the counts are reported.
6. **Given** any successful write, **When** the recorded run is inspected, **Then** exactly one `ontology_step` event with `phase: "write"` records the action, the affected type and object id, and the changed field names.

---

### ~~User Story 3 - Migrate an existing openKMS ontology~~ (removed)

Removed 2026-12-06: ontology import (openKMS REST/file) was dropped; ontologies are created in place.

Creating content was moved into User Story 2's manage tools: types, objects, link types and links are created, corrected and deleted in a chat turn. The export in FR-018 remains the only CLI surface.

---

### User Story 4 - Browse the local ontology in the dashboard (Priority: P4)

A person opens the dashboard's Ontology view to see the object and link types, one type's properties, keys and instances, the links around an instance, and recent questions with their queries. The view is read-only in this release; corrections go through the agent's manage tools.

**Why this priority**: People trust data they can inspect; the current Ontology view only shows question pipelines, so locally created data would be invisible.

**Independent Test**: With a fixture ontology, walk from the type list to a type's instance table, search an instance value, open a recent question run, and confirm each screen matches stored data.

**Acceptance Scenarios**:

1. **Given** locally created data, **When** the Ontology view opens, **Then** it lists object and link types with counts and states the scope shown.
2. **Given** a type, **When** it is opened, **Then** properties, key properties, display property, description and a page of instances are shown with the total count.
3. **Given** a type with instances, **When** the person searches a property value, **Then** matching rows return and the empty state says no matches rather than showing an error.
4. **Given** recorded runs, **When** one is opened, **Then** its query, row sample, duration and steps are shown; an unfinished run is labelled, not omitted.
5. **Given** an empty store, **When** the view opens, **Then** it explains how to create a type instead of showing a blank table.

---

### Edge Cases

- Two types claim the same display name or code name.
- A code name is edited after creation while queries and links already use the old one.
- Key properties change on a type that already has instances.
- An object write carries an undeclared property or omits a required one.
- Deleting an object that ends several links: no dangling links may survive.
- An export is interrupted: the previous file stays intact (temp file plus rename).
- A generated query names an unknown label or an unsupported construct.
- The dashboard reads while a tool write is in flight.
- The store is missing, empty or from an older schema version.
- The ontology has 0 types: questions fail with "nothing defined yet", not a stack trace.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The ontology MUST be readable, writable and queryable with no external ontology service running and no network access.
- **FR-002**: An object type MUST carry a display name, a stable code name, a description, declared properties (name, value type, required), one or more key properties, and an optional display property.
- **FR-003**: A link type MUST carry a display name, a stable code name, a description, a source type, a target type, and cardinality (one-to-one, one-to-many, many-to-one, many-to-many).
- **FR-004**: Users MUST be able to create, read, update and delete object and link types, subject to: unique names and code names, immutable code names once created, and key/display properties naming declared properties.
- **FR-005**: Users MUST be able to create, read, update and delete object instances. Identity is the key property values; a missing key value or duplicate identity MUST be refused, as MUST undeclared properties.
- **FR-006**: Users MUST be able to create and delete link instances. Both endpoints MUST exist and match the link type's source and target; duplicate links and cardinality violations MUST be refused.
- **FR-007**: Deleting an object MUST delete the links that name it in the same operation and report the count. Deleting a type with dependents MUST be refused unless the request carries explicit confirmation naming the target; a confirmed delete MUST report the dependents removed.
- **FR-008**: Every destructive operation MUST require that confirmation; without it the store MUST be unchanged and the refusal MUST name what is required.
- **FR-009**: A natural-language question MUST be translated into a read-only graph query, executed only locally, and answered with the query, columns, a row sample, the answer and the per-step record. Failure MUST be a named failure; no answer may be fabricated.
- **FR-010**: The query path MUST reject write and schema constructs before execution, cap returned rows and state the cap, and report a timeout as a named failure.
- **FR-011**: The agent MUST be given ontology tools for vocabulary, type and instance search, one object with its links, question answering, and the writes in FR-004 to FR-007. Write tools MUST NOT bypass validation or confirmation.
- **FR-012**: Every successful mutation MUST append exactly one `ontology_step` event with `phase: "write"`, carrying the action, the affected type/object id and the changed field names; failures MUST append none. Question runs MUST keep the existing per-step vocabulary so the current Ontology view keeps working.
- **FR-013**: (removed 2026-12-06 — no import; ontologies are created in place)
- **FR-014**: (removed 2026-12-06 — no import; there are no import-only credentials)
- **FR-015**: The dashboard Ontology view MUST list object and link types with counts, show properties, keys and a page of instances, support search by property value, and show recent runs with query and row sample. It MUST be read-only for ontology content in this release.
- **FR-016**: Configuration MUST cover enabling the local ontology; the store MUST live in the home's existing database, result caps are fixed in code, and the default MUST let a fresh install work with no setup.
- **FR-017**: The previous remote-dependent question path MUST no longer exist. Runtime MUST NOT fall back to a remote service, and no ontology address or credential MUST be required.
- **FR-018**: An operator MUST be able to export the whole ontology to one portable `byo-ontology/1` file, atomically, optionally narrowed to one object type, with objects and links addressed by type plus key values rather than row ids. There is no import or restore command in this release.
- **FR-019**: Instance listing MUST support pagination, equality filtering by property and substring search, with stable order and a stated total.
- **FR-020**: The offline deterministic suite MUST cover question answering, schema/instance CRUD, every validation rule, and dashboard ontology payloads, with no network and no credentials.

### Key Entities *(include if feature involves data)*

- **Object Type**: Schema of an entity class: display name, stable code name, description, declared properties, key properties, display property, timestamps; owns objects.
- **Link Type**: Schema of a relationship: display name, stable code name, description, source and target types, cardinality, timestamps; owns links.
- **Object Instance**: One record of a type; identity is its key property values; carries property values and links.
- **Link Instance**: One relationship between two objects, constrained by its link type's endpoints and cardinality.
- **Property Definition**: A named, typed, optional-or-required field declared by a type, whose value type drives validation.
- **Question Run**: One question, its generated read-only query, rows, answer, per-step record, timing and terminal state (complete, failed, unfinished).
- **Export File**: One `byo-ontology/1` document holding object types, link types, objects and links, addressed by type plus key values rather than row ids; valid without the home that wrote it.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: With no external ontology service running and the network disabled, 100% of the acceptance questions are answered from local data with zero outbound requests.
- **SC-002**: A full export writes one `byo-ontology/1` file whose per-kind counts equal the home's `stats()`; `--type` writes that type and its objects and only the link types whose endpoints are both exported.
- **SC-003**: From an empty store, creating a type, an object and a link and reading them back in the dashboard takes under 5 seconds.
- **SC-004**: 100% of invalid writes (duplicate name, missing key, dangling endpoint, undeclared property, cardinality violation) are refused with a reason and leave no partial record.
- **SC-005**: Every question run shows the query and either a row sample or a named failure; no run reports an answer without evidence.
- **SC-006**: An ontology with 200 types and 100,000 objects lists its types within 1 second and pages instances without loading all rows.
- **SC-007**: The deterministic suite passes with no network, no credentials and no external service.
- **SC-008**: 100% of attempts to delete a type with dependents are refused with counts or confirmed by a request naming the target; none delete silently.
- **SC-009**: 100% of successful writes appear in the trajectory with their action and target, and a restart preserves all written data.

## Assumptions

- Single-user, local product: one machine, one operator, no login, roles, sharing or access control. Authorization is out of scope; auditability is not.
- This feature covers the core ontology only. Out of scope: Functions and their runtime, action types, webhooks, datasets and external connectors, Neo4j projection and indexing semantics, the knowledge map, ontology groups, evaluations, schema-versioning UI and approvals; these may be specified separately.
- There is no runtime dependency on any external ontology service: no address, credential or background connection is configured.
- Removed 2026-12-06: ontology import (openKMS REST/file) was dropped; ontologies are created in place.
- The query capability is a read-only subset of the graph query language the current product exposes; unsupported constructs fail with a named reason, with no remote fallback and no promise of full language emulation.
- The dashboard is read-only for ontology content in this release; writes go through the agent's tools, one audited path before a second is added.
- Expected volume: up to 200 types, 100,000 objects and 1,000,000 links per home, with a typical question answering within 10 seconds. Far larger volumes are a separate scaling feature.
- A fresh install starts with an empty ontology; its tools and dashboard say how to create the first type, and nothing is fetched automatically.
- Existing recorded question history stays readable, and new local runs reuse the same event vocabulary so the current view needs no fork.
- The interface language stays English; questions and answers may be in the person's language.
