# Contract: Ontology Store

Module: `byo/ontology/store.py`. It is the only writer of the `ontology_*` tables and the single place where validation lives. It receives the same `sqlite3.Connection` that `byo.db.connect` already hands to tools and the dashboard; no new connection, no new file.

Concurrency and transactions: every mutating method validates fully first, then executes all of its statements inside one `with conn:` block. A failure rolls back completely. Reads may run outside an explicit transaction. Timestamps come from an injectable clock so tests are deterministic.

## Types

```python
@dataclass(frozen=True)
class PropertySpec:
    name: str
    value_type: str          # "string" | "number" | "boolean" | "date"
    required: bool = False
    is_key: bool = False
    position: int = 0

@dataclass(frozen=True)
class ObjectType:
    id: int
    api_name: str
    display_name: str
    description: str
    properties: tuple[PropertySpec, ...]
    object_count: int = 0

@dataclass(frozen=True)
class LinkType:
    id: int
    api_name: str
    display_name: str
    description: str
    source_api_name: str
    target_api_name: str
    cardinality: str         # one_to_one | one_to_many | many_to_one | many_to_many
    link_count: int = 0

@dataclass(frozen=True)
class OntologyObject:
    id: int
    type_api_name: str
    props: dict
    created_at: float
    updated_at: float

    @property
    def label(self) -> str:  # first key value, used in confirmation and listings
        ...

@dataclass(frozen=True)
class OntologyLink:
    id: int
    link_type_api_name: str
    from_id: int
    from_type: str
    from_label: str
    to_id: int
    to_type: str
    to_label: str
    props: dict

@dataclass(frozen=True)
class DeleteReport:
    kind: str                # "object_type" | "link_type" | "object"
    api_name: str
    removed: dict[str, int]

@dataclass(frozen=True)
class Vocabulary:
    types: tuple[ObjectType, ...]
    link_types: tuple[LinkType, ...]
```

## Errors

```python
class StoreError(Exception):
    category: str   # "invalid" | "conflict" | "not found"
    message: str
```

`invalid` is a validation failure; `conflict` is a duplicate identity, a cardinality breach or a key change; `not found` names the missing object. Messages are user-facing sentences naming the offending field or value and never include secret material.

## API

```python
class OntologyStore:
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], float] = time.time) -> None: ...

    # object types
    def list_object_types(self) -> list[ObjectType]: ...
    def get_object_type(self, api_name: str) -> ObjectType: ...
    def create_object_type(self, api_name: str, *, display_name: str = "", description: str = "", properties: Sequence[PropertySpec] = ()) -> ObjectType: ...
    def update_object_type(self, api_name: str, *, display_name: str | None = None, description: str | None = None, properties: Sequence[PropertySpec] | None = None) -> ObjectType: ...
    def delete_object_type(self, api_name: str, confirm: str) -> DeleteReport: ...

    # link types
    def list_link_types(self, *, type_api_name: str | None = None) -> list[LinkType]: ...
    def get_link_type(self, api_name: str) -> LinkType: ...
    def create_link_type(self, api_name: str, source_api_name: str, target_api_name: str, *, display_name: str = "", description: str = "", cardinality: str = "many_to_many") -> LinkType: ...
    def update_link_type(self, api_name: str, *, display_name: str | None = None, description: str | None = None, cardinality: str | None = None) -> LinkType: ...
    def delete_link_type(self, api_name: str, confirm: str) -> DeleteReport: ...

    # objects
    def list_objects(self, type_api_name: str, *, limit: int = 50, offset: int = 0, query: str = "") -> tuple[list[OntologyObject], int]: ...
    def get_object(self, object_id: int) -> OntologyObject: ...
    def create_object(self, type_api_name: str, props: dict) -> OntologyObject: ...
    def update_object(self, object_id: int, props: dict) -> OntologyObject: ...
    def delete_object(self, object_id: int, confirm: str) -> DeleteReport: ...

    # links
    def list_links(self, *, type_api_name: str | None = None, object_id: int | None = None, direction: str = "both", limit: int = 50, offset: int = 0) -> tuple[list[OntologyLink], int]: ...
    def create_link(self, link_type_api_name: str, from_id: int, to_id: int, props: dict | None = None) -> OntologyLink: ...
    def delete_link(self, link_id: int) -> None: ...

    # read models
    def vocabulary(self) -> Vocabulary: ...
    def stats(self) -> dict[str, int]: ...   # object_types, link_types, objects, links
```

## Method semantics

- `update_object_type.properties` replaces the declared list. While the type holds objects, the new list must be a superset of the old names with the same `value_type` and `is_key`; adding properties, and changing `required`, `position`, `display_name` or `description` is allowed. Removing a property that objects use is refused with `invalid` naming the property and the object count. Without objects, any change is allowed except `api_name`.
- `update_object` treats `props` as a patch: keys present are written, keys absent are untouched, and a `None` value clears an optional property. Clearing a required or key property is refused. Changing a key value is refused with `conflict`.
- `list_objects` clamps `limit` to 1..200, filters case-insensitively on the JSON text and the key label, orders by `id`, and returns the total matching count independently of paging.
- `list_links` filters by `object_id` with `direction` in `in`/`out`/`both`; `type_api_name` and `object_id` combine with AND; ordering is by `id`; returns total plus page.
- `create_link` verifies both endpoints exist, match the declared source/target types, and do not breach cardinality; a self-link is allowed only when source and target types are equal. `props` must be a JSON object.
- `delete_*` requires `confirm` to equal the api_name (types) or the object's label. Counts come from the actual rows removed in the same transaction. See `data-model.md` for the counts reported per kind.
- `vocabulary()` returns every type with its properties and every link type with endpoints, ordered by `api_name`; `writer.py` renders this into the model prompt and `service.py` uses it for `terms()`.

## Read path for the query engine

`byo/ontology/query/executor.py` receives the same `sqlite3.Connection` and reads the tables directly with parameterised SQL. It never writes. The table and column names in `data-model.md` are the contract between store and executor; neither module reaches into the other's private helpers.
