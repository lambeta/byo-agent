# Contract: Dashboard and CLI surfaces

Both surfaces are read-only over the ontology. Every write happens through the agent's manage tools in a chat turn; the CLI only reads the store to export it.

## Dashboard HTTP endpoints

All routes live beside the existing `/api/ontology` in `byo/ops/dashboard.py` and are GET-only; any other method returns 405. Responses are JSON with `Content-Type: application/json`. Unknown type or object returns 404 with `{"error": "<message>"}`.

### GET /api/ontology?window=today|7d|all

Unchanged: existing question-run read model from `byo/ops/ontology.py` (`runs`, `window`, `skipped_lines`, `generated_at`).

### GET /api/ontology/types

```json
{"types": [{"api_name": "BuyingGroup", "display_name": "Buying Group", "description": "", "object_count": 12, "properties": [{"name": "id", "value_type": "string", "required": true, "is_key": true}], "link_types": [{"api_name": "MEMBER_OF", "direction": "in", "other": "Person"}]}], "generated_at": "2026-12-05T12:00:00Z"}
```

`link_types` lists each link type touching the type with `direction` `in`/`out` and the other endpoint's api_name.

### GET /api/ontology/types/{api_name}

```json
{"type": {"api_name": "BuyingGroup", "display_name": "", "description": "", "object_count": 12, "properties": [...]}, "objects": {"items": [{"id": 1, "label": "BG-7", "props": {...}, "updated_at": 1790000000.0}], "total": 12}, "links": [{"api_name": "MEMBER_OF", "direction": "in", "other": "Person", "count": 30}]}
```

First page only (50 objects); the UI pages through `/api/ontology/objects`.

### GET /api/ontology/objects?type={api_name}&page={n}&page_size={n}&q={text}

`page` starts at 1, `page_size` defaults to 50 and is clamped to 200, `q` is a case-insensitive substring over properties and key label.

```json
{"items": [{"id": 1, "type": "BuyingGroup", "label": "BG-7", "props": {...}, "updated_at": 1790000000.0}], "page": 1, "page_size": 50, "total": 12, "generated_at": "2026-12-05T12:00:00Z"}
```

`type` is optional; without it the list spans all types.

### GET /api/ontology/objects/{object_id}

```json
{"object": {"id": 1, "type": "BuyingGroup", "label": "BG-7", "props": {...}, "created_at": 1790000000.0, "updated_at": 1790000000.0}, "links": [{"link_id": 9, "api_name": "MEMBER_OF", "direction": "in", "other": {"id": 4, "type": "Person", "label": "P-1"}}]}
```

## Dashboard UI

`byo/ops/static/js/ontology.js` gains two read-only tabs beside Runs: **Types** (list from `/api/ontology/types`, click for details and a paged object table) and **Instances** (search box plus paged `/api/ontology/objects` results with a detail drawer showing properties and links). No create, edit or delete control exists in the UI. The existing Runs tab is unchanged.

## CLI

Entry point: `byo/__main__.py` gains the subcommand `ontology`, with its parser and runner beside the other commands. USAGE text and `--help` list it next to chat, dashboard, trajectory and mcp.

```text
byo ontology --home PATH export --output PATH [--type TYPE]
```

`--home` is a command-level flag and comes before `export`; it selects the agent home whose `state.db` is read and defaults to the home the terminal chat uses. The CLI has no write command: content is created in place through the manage tools.

### export

- Writes `byo-ontology/1` JSON (schema in `data-model.md`) to `--output`, atomically (temp file then rename), so an interrupted run leaves any previous good file intact.
- `--type` narrows the export to one object type, the link types whose endpoints are both exported, and the objects they name; an unknown name is a fatal error that lists the known types. Without it everything is exported.
- Human output example:

```text
$ byo ontology --home /tmp/byo-ontology-demo export --output /tmp/onto.json
exported 2 object types, 1 link types, 2 objects, 1 links to /tmp/onto.json
```

- Exit codes: `0` success; `1` fatal error (unknown `--type`, unwritable output); `2` a malformed command line (argparse). A `--home` that does not exist yet is initialised empty and exports zero counts.
- The file lists objects and links by type plus key values, never by row id, so it is portable across homes. Export is one-way in this release: there is no import or restore command, and the same content is created in another home through the manage tools.
