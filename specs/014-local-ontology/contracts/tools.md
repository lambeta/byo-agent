# Contract: Ontology Tools

Module: `byo/tools/ontology.py`, registered by `build_registry` when `settings.ontology_enabled`. Six tools keep the existing registry shape (`Tool(name, description, input_schema, fn)`), so `ToolRegistry.execute` already turns exceptions into `Error: <Type>: <message>` text.

Descriptions stay under roughly 200 characters each: they are sent on every turn and count against the tool payload budget.

## Shared rules

- Every tool returns plain text. A failure is `Error: <category>: <message>` where category is one of `invalid`, `conflict`, `not found`, `unsupported query`, `agent failed`, `service unavailable`, `http error`, `invalid response`, `no answer`, `empty query`. The advice map in `failure_text` keeps its current entries and adds the store categories.
- Success output starts with one status line, then the detail (a table for rows, bullet lines for types and links). The rendered table keeps the current caps: 10 visible rows, 8 visible columns, 40 characters per cell, with a `showing the first N row(s)` note when truncated.
- Destructive actions (`delete`) require `confirm`: for `ontology_types` and `ontology_link_types` it must equal the type's `api_name`; for `ontology_objects` it must equal the object's key label. A missing or wrong value returns `invalid` naming the expected value and the dependant counts, and changes nothing.
- Each successful mutation emits exactly one `ontology_step` event with `phase: "write"` through the same guarded `step_sink` the ask pipeline uses: `{"phase": "write", "kind": "object_type|link_type|object|link", "action": "create|update|delete", "api_name": str, "object_id": int|None, "changed": [field names], "removed": {counts}|None}`. Failures emit none. No property values and no secrets. `Agent._record_ontology_step` forwards it to the trajectory unchanged.
- Argument validation happens in the function, not the registry: wrong combinations (e.g. `action=list` with a `props` map) return `Error: invalid: ...` instead of raising.

## ontology_ask

```json
{"type": "object", "properties": {"question": {"type": "string", "description": "natural-language question about the ontology"}}, "required": ["question"], "additionalProperties": false}
```

Runs the local pipeline: vocabulary → query writer → read-only executor → answer. Output keeps today's shape: steps, the Cypher block, the answer, the table. Failures use the categories above; `unsupported query` includes the offset.

## ontology_terms

```json
{"type": "object", "properties": {"query": {"type": "string", "description": "term to look up"}, "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10}}, "required": ["query"], "additionalProperties": false}
```

Matches `query` case-insensitively against type/link-type api names, display names, descriptions and property names; prints counts and the top matches. Served from the local store, no network.

## ontology_types

```json
{"type": "object", "properties": {
  "action": {"type": "string", "enum": ["list", "get", "create", "update", "delete"]},
  "api_name": {"type": "string", "description": "object type api_name / Cypher label"},
  "display_name": {"type": "string"},
  "description": {"type": "string"},
  "properties": {"type": "array", "items": {"type": "object", "properties": {
      "name": {"type": "string"},
      "value_type": {"type": "string", "enum": ["string", "number", "boolean", "date"]},
      "required": {"type": "boolean", "default": false},
      "is_key": {"type": "boolean", "default": false},
      "position": {"type": "integer", "default": 0}}, "required": ["name", "value_type"]}},
  "confirm": {"type": "string", "description": "for delete: the api_name being confirmed"}},
 "required": ["action"], "additionalProperties": false}
```

`list` prints every type with object count and key properties; `get` adds properties and link types; `create` needs `api_name` (properties are optional, but objects can only be stored once one property is flagged `is_key`); `update` accepts `display_name`, `description`, `properties` and obeys the store's superset rule while objects exist; `delete` needs `confirm`.

## ontology_link_types

```json
{"type": "object", "properties": {
  "action": {"type": "string", "enum": ["list", "get", "create", "update", "delete"]},
  "api_name": {"type": "string"},
  "source": {"type": "string", "description": "source object type api_name"},
  "target": {"type": "string", "description": "target object type api_name"},
  "display_name": {"type": "string"},
  "description": {"type": "string"},
  "cardinality": {"type": "string", "enum": ["one_to_one", "one_to_many", "many_to_one", "many_to_many"], "default": "many_to_many"},
  "confirm": {"type": "string"}},
 "required": ["action"], "additionalProperties": false}
```

`create` needs `api_name`, `source` and `target`; `update` cannot change endpoints (delete and recreate instead); `delete` needs `confirm` and reports removed link count.

## ontology_objects

```json
{"type": "object", "properties": {
  "action": {"type": "string", "enum": ["list", "get", "search", "create", "update", "delete"]},
  "type": {"type": "string", "description": "object type api_name"},
  "object_id": {"type": "integer"},
  "props": {"type": "object", "description": "property map; key properties must be present on create"},
  "query": {"type": "string", "description": "case-insensitive search text"},
  "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
  "offset": {"type": "integer", "minimum": 0, "default": 0},
  "confirm": {"type": "string", "description": "for delete: the object's key label"}},
 "required": ["action", "type"], "additionalProperties": false}
```

`list` and `search` print id, key label and updated time with the total; `get` prints all properties and both directions of links; `create` prints the new id and label; `update` prints changed field names only; `delete` needs `confirm` and reports removed link count. Undeclared property names are refused by the store and surfaced as `invalid` naming the field.

## ontology_links

```json
{"type": "object", "properties": {
  "action": {"type": "string", "enum": ["list", "create", "delete"]},
  "type": {"type": "string", "description": "link type api_name"},
  "link_id": {"type": "integer"},
  "from_id": {"type": "integer"},
  "to_id": {"type": "integer"},
  "object_id": {"type": "integer", "description": "list links touching this object"},
  "direction": {"type": "string", "enum": ["in", "out", "both"], "default": "both"},
  "props": {"type": "object"},
  "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
  "offset": {"type": "integer", "minimum": 0, "default": 0}},
 "required": ["action"], "additionalProperties": false}
```

`list` needs one of `type` or `object_id`; `create` needs `type`, `from_id` and `to_id`; `delete` by `link_id` is not treated as a destructive schema change (FR-008 lists objects, types and link types), so it needs no `confirm`, but it still emits one `ontology_step` with `phase: "write"`.

## Not tools

Export is CLI-only (see `dashboard-and-cli.md`): it runs at the terminal, is report-oriented and does not run inside a model turn. Creating content is exactly what the six tools above are for.
