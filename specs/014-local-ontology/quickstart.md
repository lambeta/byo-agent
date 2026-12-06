# Quickstart: Local Ontology

Runnable validation for feature 014. Each scenario states the command, what to look at, and the expected outcome. Commands assume the repo root and an editable install (`pip install -e ".[dev]"`); `HOME` below means the agent home, selected with the command flag `byo ontology --home PATH ...`, the `BYO_HOME` environment variable (the dashboard only reads this one), or left at the default.

## 0. Offline gate

```bash
make eval
```

Expected: the deterministic suite passes with no network. Ontology cases exercised here are store CRUD and validation, query parsing/planning/rejection, the ask pipeline against a scripted adapter, the manage tools, and the dashboard endpoints. Baseline before this feature: the same suite without the ontology cases passes; record `git rev-parse HEAD` and the pass count as the baseline note in the PR.

## 1. Manage an ontology locally

```bash
byo
# in the chat, with no external service running:
#   "Create an object type BuyingGroup with key property id, plus name and status."
#   "Add object BG-7 to BuyingGroup."
```

Expected: the model calls `ontology_types` then `ontology_objects`; the replies name the type, the new object id and its key label. `byo trajectory` records the two `tool` events and one write step per mutation (`type: ontology_step`, `phase: "write"`, carrying the action and the affected type/object). Write steps without an `ontology_ask` run are not shown in the dashboard's Runs tab.

Direct check without a model:

```bash
python - <<'PY'
from byo.db import connect
from byo.ontology.store import OntologyStore, PropertySpec
s = OntologyStore(connect('/tmp/byo-ontology-demo'))
t = s.create_object_type('BuyingGroup', display_name='Buying Group',
                          properties=[PropertySpec('id', 'string', required=True, is_key=True),
                                      PropertySpec('name', 'string'),
                                      PropertySpec('status', 'string')])
o = s.create_object('BuyingGroup', {'id': 'BG-7', 'name': 'North', 'status': 'active'})
print(t.api_name, o.id, o.label, s.stats())
PY
```

Expected: `BuyingGroup 1 BG-7 {'object_types': 1, 'link_types': 0, 'objects': 1, 'links': 0}`. Repeating the same snippet raises `StoreError` with category `conflict`: the type create names the existing type (`object type 'BuyingGroup' already exists`), and the object create names the existing id.

## 2. Ask a question

```bash
byo
# "Which buying groups are active, and who belongs to them?"
```

Expected: a step header for writing the query, a Cypher block, a step header for exploring, and an answer whose table shows at most 10 rows (note says how many were shown). The query is a subset-Cypher `MATCH` with `RETURN`; a query containing `SET`, `CREATE` or an unsupported construct is refused with `unsupported query: ... at offset N`, and no data changes.

With a scripted adapter this is what the offline ask test asserts; for a live check, point `BYO_PROVIDER` and `BYO_API_KEY` at a small model and read the answer against the objects seeded in the home.

## 3. Create an ontology from scratch

Types first, then objects, then link types and links, all in one chat turn. Use the demo home from section 1; the same six tools are available through any client of the agent.

```bash
byo
# in the chat:
#   "Create an object type Person with key property email, plus name."
#   "Add object P-1 to Person."
#   "Create a link type MEMBER_OF from Person to BuyingGroup, many-to-many."
#   "Link P-1 to BG-7 with MEMBER_OF."
```

Expected: each reply names what it created (the type `Person`, the object id, the link type with both endpoints, the link id), and `byo trajectory` records one write step per mutation (`type: ontology_step`, `phase: "write"`, carrying the action and the affected type/object; no actor or before/after values). Create a link type only after both endpoint types exist; the tool refuses an unknown source or target, just as it refuses an object of an undeclared type.

Then export the home:

```bash
byo ontology --home /tmp/byo-ontology-demo export --output /tmp/onto.json
```

Expected: `exported 2 object types, 1 link types, 2 objects, 1 links to /tmp/onto.json`.

## 4. Export and inspect

```bash
# everything
byo ontology --home /tmp/byo-ontology-demo export --output /tmp/onto.json

# one type only: its objects and the link types whose endpoints are both exported
byo ontology --home /tmp/byo-ontology-demo export --output /tmp/onto-person.json --type Person

python - <<'PY'
import json
for path in ('/tmp/onto.json', '/tmp/onto-person.json'):
    payload = json.load(open(path))
    print(path, payload['format'], len(payload['object_types']), len(payload['link_types']),
          len(payload['objects']), len(payload['links']))
PY
```

Expected: `byo-ontology/1 2 1 2 1` for the full export — the same counts as `OntologyStore(connect(...)).stats()` — and `byo-ontology/1 1 0 1 0` for `--type Person`, because `MEMBER_OF` has an endpoint outside the selection. An unknown `--type` exits 1 with `unknown object type 'X'; the local ontology has: ...` and writes nothing; a previous good file survives an interrupted run (temp file plus rename).

Export is one-way in this release: there is no import or restore command. To copy content into another home, create it there through the manage tools.

## 5. Read-only dashboard

```bash
# the dashboard embeds chat, so it needs the same BYO_API_KEY
BYO_HOME=/tmp/byo-ontology-demo byo dashboard   # open the printed 127.0.0.1 URL
```

Open the Ontology view. Expected: **Runs** lists the `ontology_step` events recorded in this home — a freshly created home has none until an `ontology_ask` runs against it; **Types** lists the created types with object counts and properties; **Instances** searches and pages objects and shows a detail panel with properties and links. There is no create, edit or delete control anywhere. `curl -X POST <url>/api/ontology/types` returns `405`.

## 6. Limits (optional, manual)

On a home at the scale in `plan.md` (200 types, 100k objects, 1M links), confirm SC-006: the Types tab lists within a second and instance paging never renders every row. Then open the same view at a phone-sized viewport and confirm the three tabs stay usable, tables scroll horizontally and no write control appears.

## Troubleshooting

- `agent failed` / `invalid response` — the model adapter failed or its reply could not be read; with the local store these never mean a missing service. Check the provider and `BYO_API_KEY`.
- `unsupported query` — the writer produced a construct outside the subset; the message names it and the offset. Retry with a narrower question or add the schema term via `ontology_terms`.
- `conflict` on create — the identity already exists; use `update` with the existing id, or ask for `get` first.
- `invalid: type 'X' declares no key property` — mark a key property on the type before adding objects; `ontology_objects` refuses the create and names the type.
