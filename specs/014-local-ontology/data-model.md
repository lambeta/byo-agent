# Data Model: Local Ontology

Storage lives in the existing per-home `state.db`. All tables are additive: `CREATE TABLE IF NOT EXISTS` statements appended to `SCHEMA` in `byo/db.py`, no destructive migration. Timestamps are float epoch seconds supplied by an injectable clock so tests are deterministic. Foreign keys are declared for documentation, but the store deletes dependants explicitly in one transaction, so behaviour does not depend on the connection's `foreign_keys` pragma.

## Tables

### ontology_object_types

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PRIMARY KEY AUTOINCREMENT | |
| `api_name` | TEXT NOT NULL COLLATE NOCASE UNIQUE | Cypher label; `^[A-Za-z][A-Za-z0-9_]{1,63}$`; immutable after create |
| `display_name` | TEXT NOT NULL DEFAULT '' | human label for the dashboard and tools |
| `description` | TEXT NOT NULL DEFAULT '' | one or two sentences, filled by the model's prompt |
| `created_at` | REAL NOT NULL | epoch seconds |
| `updated_at` | REAL NOT NULL | epoch seconds |

### ontology_properties

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PRIMARY KEY AUTOINCREMENT | |
| `type_id` | INTEGER NOT NULL | references `ontology_object_types(id)` |
| `name` | TEXT NOT NULL COLLATE NOCASE | `^[A-Za-z][A-Za-z0-9_]{1,63}$`; unique per type |
| `value_type` | TEXT NOT NULL | one of `string`, `number`, `boolean`, `date` |
| `required` | INTEGER NOT NULL DEFAULT 0 | 0 or 1 |
| `is_key` | INTEGER NOT NULL DEFAULT 0 | 0 or 1; at least one key property is required before objects can be stored |
| `position` | INTEGER NOT NULL DEFAULT 0 | declaration order, used for display and key hashing |
| `created_at` | REAL NOT NULL | |

Unique: `(type_id, name)`. Index: `(type_id)`.

### ontology_objects

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PRIMARY KEY AUTOINCREMENT | |
| `type_id` | INTEGER NOT NULL | references `ontology_object_types(id)` |
| `key_hash` | TEXT NOT NULL | SHA-256 hex of the canonical key values |
| `props` | TEXT NOT NULL DEFAULT '{}' | JSON object, keys sorted on write |
| `created_at` | REAL NOT NULL | |
| `updated_at` | REAL NOT NULL | |

Unique: `(type_id, key_hash)`. Index: `(type_id, id)`.

### ontology_link_types

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PRIMARY KEY AUTOINCREMENT | |
| `api_name` | TEXT NOT NULL COLLATE NOCASE UNIQUE | relationship type in Cypher |
| `display_name` | TEXT NOT NULL DEFAULT '' | |
| `description` | TEXT NOT NULL DEFAULT '' | |
| `source_type_id` | INTEGER NOT NULL | references `ontology_object_types(id)` |
| `target_type_id` | INTEGER NOT NULL | references `ontology_object_types(id)` |
| `cardinality` | TEXT NOT NULL DEFAULT 'many_to_many' | one of `one_to_one`, `one_to_many`, `many_to_one`, `many_to_many` |
| `created_at` | REAL NOT NULL | |
| `updated_at` | REAL NOT NULL | |

### ontology_links

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PRIMARY KEY AUTOINCREMENT | |
| `link_type_id` | INTEGER NOT NULL | references `ontology_link_types(id)` |
| `from_object_id` | INTEGER NOT NULL | references `ontology_objects(id)` |
| `to_object_id` | INTEGER NOT NULL | references `ontology_objects(id)` |
| `props` | TEXT NOT NULL DEFAULT '{}' | link properties, JSON object |
| `created_at` | REAL NOT NULL | |

Unique: `(link_type_id, from_object_id, to_object_id)`. Indexes: `(link_type_id, from_object_id)` for forward traversal, `(to_object_id, link_type_id)` for reverse traversal.

Cardinality is read as *(max targets per source, max sources per target)*: `one_to_one` = (1, 1), `one_to_many` = (many, 1), `many_to_one` = (1, many), `many_to_many` = (many, many). Labels are read from the source end to the target end, matching openKMS and Fabric (`one_to_many` means one source to many targets). A create that would exceed the declared maximum is refused with a conflict that names the existing link.

## Identity

A type's key values are the values of its properties with `is_key = 1`, ordered by `position` then `name`. The canonical form is `json.dumps([[name, value], ...], separators=(",", ":"))` encoded as UTF-8; `key_hash` is its SHA-256 hex digest. Storing an object for a type with no key property is refused with `invalid: type 'X' declares no key property`. Changing a key value on update is refused with `invalid: key property 'k' cannot change`; identity moves only through delete plus create.

Link identity is the triple `(link_type_id, from_object_id, to_object_id)`; a duplicate create is refused with `conflict` and the existing link id.

## Validation rules

1. `api_name` and property names match `^[A-Za-z][A-Za-z0-9_]{1,63}$` and are unique case-insensitively; `api_name` cannot be changed by update.
2. `value_type` must be one of the four declared types; a value is checked against its declared type on write (`string` str, `number` int/float but not bool, `boolean` bool, `date` ISO-8601 `YYYY-MM-DD` string).
3. Object `props` may not contain undeclared property names; the error names the field. Required properties must be present and non-null.
4. A link's endpoints must be objects of the declared source and target types; a mismatch names the declared endpoints.
5. Duplicate object identity inside the same type is refused with `conflict` and the existing object id (`an object with the same key already exists as id N`); updating an object in place uses `ontology_objects` with the existing id.
6. Deletes are transactional and report counts; nothing is soft-deleted.

## Delete semantics

| Target | Requires `confirm` equal to | Removes | Report `removed` |
|---|---|---|---|
| object type | its `api_name` | its properties, its objects, every link touching those objects, and link types sourced from or targeting it | `{properties, objects, links, link_types}` |
| link type | its `api_name` | its links | `{links}` |
| object | its key label (first key value) | its links | `{links}` |

A missing or mismatched `confirm` returns `invalid` naming the target, the expected confirmation and the dependant counts, and changes nothing.

## Export format (`byo-ontology/1`)

```json
{
  "format": "byo-ontology/1",
  "exported_at": "2026-12-05T12:00:00Z",
  "object_types": [{"api_name": "BuyingGroup", "display_name": "Buying Group", "description": "", "properties": [{"name": "id", "value_type": "string", "required": true, "is_key": true, "position": 0}]}],
  "link_types": [{"api_name": "MEMBER_OF", "display_name": "member of", "source": "Person", "target": "BuyingGroup", "cardinality": "many_to_many"}],
  "objects": [{"type": "BuyingGroup", "props": {"id": "BG-7", "name": "North"}}],
  "links": [{"type": "MEMBER_OF", "from": {"type": "Person", "key": "P-1"}, "to": {"type": "BuyingGroup", "key": "BG-7"}, "props": {}}]
}
```

Objects and links reference each other by type plus key values, never by row id, so the document is portable: another home reads the same identities. Export is one-way in this release; there is no import or restore command.

## Entities to requirements

| Entity / rule | Requirements |
|---|---|
| object type, properties, link type, link | FR-002, FR-004 |
| object props validation, identity, duplicate refusal | FR-003, FR-005, FR-006 |
| delete semantics and counts | FR-007 |
| confirmation strings | FR-008 |
| read-only query over these tables | FR-009, FR-010 |
| export document and its identity rules | FR-018 |
| dashboard read models | FR-015 |
