"""The one writer of the ontology store: validation, identity and deletes.

Mechanism: the five ``ontology_*`` tables live in the same per-home SQLite file
that already holds facts, episodes and the chat log. This module is their only
writer; every mutation is validated in memory first and then written inside one
``with conn:`` transaction, so a failure rolls back completely. Object identity is
a SHA-256 over the canonical JSON of the declared key values and is unique per
type; deletes remove dependants explicitly instead of relying on the
``foreign_keys`` pragma.

Rejected alternative: a separate ontology database, or an embedded graph engine
such as Neo4j. Both add a second file, a second backup story and a second
transaction boundary for data that is small, local, and always read beside the
rest of the agent's memory. Keeping the graph in the one SQLite file preserves
join-free reads and an honest offline test suite.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,63}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALUE_TYPES = ("string", "number", "boolean", "date")
_CARDINALITIES = ("one_to_one", "one_to_many", "many_to_one", "many_to_many")
# (max targets per source, max sources per target); None means unbounded.
# Read each label source-end to target-end, the same way openKMS and Fabric do:
# ``one_to_many`` is one source to many targets, ``many_to_one`` is many sources
# to one target.
_CARDINALITY_LIMITS: dict[str, tuple[int | None, int | None]] = {
    "one_to_one": (1, 1),
    "one_to_many": (None, 1),
    "many_to_one": (1, None),
    "many_to_many": (None, None),
}
_MAX_PAGE = 200


class StoreError(Exception):
    """A user-facing store failure with one of three categories."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class PropertySpec:
    name: str
    value_type: str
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
    cardinality: str
    link_count: int = 0


@dataclass(frozen=True)
class OntologyObject:
    id: int
    type_api_name: str
    props: dict
    created_at: float
    updated_at: float
    # Internal: the declared key properties in canonical order, so ``label`` never
    # has to guess which value is the key. Excluded from equality and repr.
    key_names: tuple[str, ...] = field(default=(), repr=False, compare=False)

    @property
    def label(self) -> str:
        """The first key value, used in confirmations and listings."""
        for name in self.key_names:
            value = self.props.get(name)
            if value is not None:
                return str(value)
        # A hand-built object has no key metadata; the first property is the best
        # available label and keeps the dataclass usable outside the store.
        for value in self.props.values():
            if value is not None:
                return str(value)
        return ""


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
    kind: str
    api_name: str
    removed: dict[str, int]


@dataclass(frozen=True)
class Vocabulary:
    types: tuple[ObjectType, ...]
    link_types: tuple[LinkType, ...]


def normalize_name(name: object, *, label: str = "api_name") -> str:
    """Return a validated api/property name or raise ``invalid``.

    The two namespaces share the same rule: one ASCII letter followed by 1-63
    letters, digits or underscores.
    """
    if not isinstance(name, str):
        raise StoreError("invalid", f"{label} must be a string, got {type(name).__name__}")
    candidate = name.strip()
    if not _NAME_RE.fullmatch(candidate):
        raise StoreError(
            "invalid",
            f"{label} {name!r} must match ^[A-Za-z][A-Za-z0-9_]{1, 63}$",
        )
    return candidate


def _clamp_limit(limit: object, *, default: int = 50) -> int:
    if limit is None:
        return default
    try:
        value = int(limit)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise StoreError("invalid", "limit must be a whole number") from exc
    return max(1, min(_MAX_PAGE, value))


def _clamp_offset(offset: object) -> int:
    if offset is None:
        return 0
    try:
        value = int(offset)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise StoreError("invalid", "offset must be a whole number") from exc
    return max(0, value)


def _key_specs(specs: tuple[PropertySpec, ...]) -> tuple[PropertySpec, ...]:
    keyed = (spec for spec in specs if spec.is_key)
    return tuple(sorted(keyed, key=lambda s: (s.position, s.name)))


def _label_from_props(props: dict, key_names: Sequence[str]) -> str:
    for name in key_names:
        value = props.get(name)
        if value is not None:
            return str(value)
    return ""


def _canonical_json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def _props_json(props: dict) -> str:
    return json.dumps(props, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _like_pattern(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _valid_date(value: str) -> bool:
    if not _DATE_RE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _check_value(spec: PropertySpec, value: object) -> None:
    kind = spec.value_type
    if kind == "string":
        if not isinstance(value, str):
            raise StoreError("invalid", f"property '{spec.name}' expects a string, got {value!r}")
    elif kind == "number":
        is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not is_number or not math.isfinite(value):  # type: ignore[arg-type]
            raise StoreError("invalid", f"property '{spec.name}' expects a number, got {value!r}")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise StoreError("invalid", f"property '{spec.name}' expects a boolean, got {value!r}")
    elif kind == "date":
        if not isinstance(value, str) or not _valid_date(value):
            raise StoreError(
                "invalid",
                f"property '{spec.name}' expects a date as YYYY-MM-DD, got {value!r}",
            )
    else:  # pragma: no cover - property creation rejected this already
        raise StoreError("invalid", f"property '{spec.name}' has unknown value_type {kind!r}")


def _normalise_properties(properties: Sequence[PropertySpec]) -> tuple[PropertySpec, ...]:
    specs: list[PropertySpec] = []
    seen: dict[str, str] = {}
    for item in properties:
        if not isinstance(item, PropertySpec):
            raise StoreError("invalid", "properties must be PropertySpec values")
        name = normalize_name(item.name, label="property name")
        folded = name.casefold()
        if folded in seen:
            raise StoreError("invalid", f"property '{name}' is declared more than once")
        if item.value_type not in _VALUE_TYPES:
            raise StoreError(
                "invalid",
                f"property '{name}' has value_type {item.value_type!r}; "
                f"expected one of {', '.join(_VALUE_TYPES)}",
            )
        seen[folded] = name
        specs.append(
            PropertySpec(
                name=name,
                value_type=item.value_type,
                required=bool(item.required),
                is_key=bool(item.is_key),
                position=int(item.position),
            )
        )
    return tuple(specs)


def _normalise_object_props(specs: tuple[PropertySpec, ...], props: object, api_name: str) -> dict:
    """Validate a full property dict for create and return its canonical form."""
    if not isinstance(props, dict):
        raise StoreError("invalid", "props must be a JSON object")
    by_name = {spec.name.casefold(): spec for spec in specs}
    canonical: dict = {}
    seen: set[str] = set()
    for raw_name, value in props.items():
        if not isinstance(raw_name, str):
            raise StoreError("invalid", "property names must be strings")
        spec = by_name.get(raw_name.casefold())
        if spec is None:
            raise StoreError(
                "invalid", f"property {raw_name!r} is not declared on type '{api_name}'"
            )
        if spec.name.casefold() in seen:
            raise StoreError("invalid", f"property '{spec.name}' is given more than once")
        seen.add(spec.name.casefold())
        if value is None:
            if spec.required:
                raise StoreError("invalid", f"required property '{spec.name}' is missing")
            if spec.is_key:
                raise StoreError("invalid", f"key property '{spec.name}' must have a value")
            continue
        _check_value(spec, value)
        canonical[spec.name] = value
    _require_present(specs, canonical)
    return canonical


def _normalise_patch(specs: tuple[PropertySpec, ...], props: object, api_name: str) -> dict:
    """Validate an update patch; ``None`` marks an optional property to clear."""
    if not isinstance(props, dict):
        raise StoreError("invalid", "props must be a JSON object")
    by_name = {spec.name.casefold(): spec for spec in specs}
    patch: dict = {}
    seen: set[str] = set()
    for raw_name, value in props.items():
        if not isinstance(raw_name, str):
            raise StoreError("invalid", "property names must be strings")
        spec = by_name.get(raw_name.casefold())
        if spec is None:
            raise StoreError(
                "invalid", f"property {raw_name!r} is not declared on type '{api_name}'"
            )
        if spec.name.casefold() in seen:
            raise StoreError("invalid", f"property '{spec.name}' is given more than once")
        seen.add(spec.name.casefold())
        if value is None:
            if spec.is_key:
                raise StoreError("invalid", f"key property '{spec.name}' cannot be cleared")
            if spec.required:
                raise StoreError("invalid", f"required property '{spec.name}' cannot be cleared")
            patch[spec.name] = None
        else:
            _check_value(spec, value)
            patch[spec.name] = value
    return patch


def _require_present(specs: tuple[PropertySpec, ...], props: dict) -> None:
    for spec in specs:
        if spec.is_key and spec.name not in props:
            raise StoreError("invalid", f"key property '{spec.name}' must have a value")
        if spec.required and spec.name not in props:
            raise StoreError("invalid", f"required property '{spec.name}' is missing")


def _key_hash(specs: tuple[PropertySpec, ...], props: dict, api_name: str) -> str:
    keys = _key_specs(specs)
    if not keys:
        raise StoreError("invalid", f"type '{api_name}' declares no key property")
    pairs = [[spec.name, props[spec.name]] for spec in keys]
    return hashlib.sha256(_canonical_json(pairs).encode("utf-8")).hexdigest()


class OntologyStore:
    """Validated reads and writes over the five ``ontology_*`` tables."""

    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], float] = time.time) -> None:
        self._conn = conn
        self._clock = clock

    # -- small helpers -----------------------------------------------------

    def _now(self) -> float:
        return float(self._clock())

    def _scalar(self, sql: str, params: Sequence[object] = ()) -> int:
        row = self._conn.execute(sql, tuple(params)).fetchone()
        return int(row[0])

    def _type_row(self, api_name: str):
        return self._conn.execute(
            "SELECT id, api_name, display_name, description FROM ontology_object_types "
            "WHERE api_name = ? COLLATE NOCASE",
            (api_name,),
        ).fetchone()

    def _require_type(self, api_name: str):
        row = self._type_row(api_name)
        if row is None:
            raise StoreError("not found", f"object type '{api_name}' was not found")
        return row

    def _properties_for(self, type_id: int) -> tuple[PropertySpec, ...]:
        rows = self._conn.execute(
            "SELECT name, value_type, required, is_key, position FROM ontology_properties "
            "WHERE type_id = ? ORDER BY position, name COLLATE NOCASE",
            (type_id,),
        ).fetchall()
        return tuple(
            PropertySpec(row[0], row[1], bool(row[2]), bool(row[3]), int(row[4])) for row in rows
        )

    def _insert_properties(self, type_id: int, specs: tuple[PropertySpec, ...], now: float) -> None:
        self._conn.executemany(
            "INSERT INTO ontology_properties "
            "(type_id, name, value_type, required, is_key, position, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    type_id,
                    spec.name,
                    spec.value_type,
                    1 if spec.required else 0,
                    1 if spec.is_key else 0,
                    spec.position,
                    now,
                )
                for spec in specs
            ],
        )

    def _object_count(self, type_id: int) -> int:
        return self._scalar("SELECT COUNT(*) FROM ontology_objects WHERE type_id = ?", (type_id,))

    def _build_object_type(self, row) -> ObjectType:
        type_id = row[0]
        return ObjectType(
            id=type_id,
            api_name=row[1],
            display_name=row[2],
            description=row[3],
            properties=self._properties_for(type_id),
            object_count=self._object_count(type_id),
        )

    _LINK_TYPE_SELECT = (
        "SELECT lt.id, lt.api_name, lt.display_name, lt.description, "
        "src.api_name, tgt.api_name, lt.cardinality, "
        "(SELECT COUNT(*) FROM ontology_links l WHERE l.link_type_id = lt.id) "
        "FROM ontology_link_types lt "
        "JOIN ontology_object_types src ON src.id = lt.source_type_id "
        "JOIN ontology_object_types tgt ON tgt.id = lt.target_type_id "
    )

    def _link_type_row(self, api_name: str):
        return self._conn.execute(
            self._LINK_TYPE_SELECT + "WHERE lt.api_name = ? COLLATE NOCASE",
            (api_name,),
        ).fetchone()

    def _require_link_type(self, api_name: str):
        row = self._link_type_row(api_name)
        if row is None:
            raise StoreError("not found", f"link type '{api_name}' was not found")
        return row

    @staticmethod
    def _build_link_type(row) -> LinkType:
        return LinkType(
            id=row[0],
            api_name=row[1],
            display_name=row[2],
            description=row[3],
            source_api_name=row[4],
            target_api_name=row[5],
            cardinality=row[6],
            link_count=int(row[7]),
        )

    _OBJECT_SELECT = (
        "SELECT o.id, o.type_id, o.key_hash, o.props, o.created_at, o.updated_at, t.api_name "
        "FROM ontology_objects o "
        "JOIN ontology_object_types t ON t.id = o.type_id "
    )

    def _object_row(self, object_id: object):
        return self._conn.execute(self._OBJECT_SELECT + "WHERE o.id = ?", (object_id,)).fetchone()

    def _require_object(self, object_id: object):
        row = self._object_row(object_id)
        if row is None:
            raise StoreError("not found", f"object {object_id!r} was not found")
        return row

    def _build_object(
        self,
        row,
        specs: tuple[PropertySpec, ...] | None = None,
        type_api_name: str | None = None,
    ) -> OntologyObject:
        specs = specs if specs is not None else self._properties_for(row[1])
        key_names = tuple(spec.name for spec in _key_specs(specs))
        return OntologyObject(
            id=row[0],
            type_api_name=type_api_name if type_api_name is not None else row[6],
            props=json.loads(row[3]),
            created_at=float(row[4]),
            updated_at=float(row[5]),
            key_names=key_names,
        )

    _LINK_SELECT = (
        "SELECT l.id, lt.api_name, l.from_object_id, ft.api_name, fo.props, fo.type_id, "
        "l.to_object_id, tt.api_name, tob.props, tob.type_id, l.props "
        "FROM ontology_links l "
        "JOIN ontology_link_types lt ON lt.id = l.link_type_id "
        "JOIN ontology_objects fo ON fo.id = l.from_object_id "
        "JOIN ontology_object_types ft ON ft.id = fo.type_id "
        "JOIN ontology_objects tob ON tob.id = l.to_object_id "
        "JOIN ontology_object_types tt ON tt.id = tob.type_id "
    )

    def _key_names_by_type(self) -> dict[int, list[str]]:
        rows = self._conn.execute(
            "SELECT type_id, name FROM ontology_properties WHERE is_key = 1 "
            "ORDER BY type_id, position, name COLLATE NOCASE"
        ).fetchall()
        names: dict[int, list[str]] = {}
        for row in rows:
            names.setdefault(int(row[0]), []).append(row[1])
        return names

    def _build_link(self, row, key_names: dict[int, list[str]]) -> OntologyLink:
        return OntologyLink(
            id=row[0],
            link_type_api_name=row[1],
            from_id=row[2],
            from_type=row[3],
            from_label=_label_from_props(json.loads(row[4]), key_names.get(row[5], ())),
            to_id=row[6],
            to_type=row[7],
            to_label=_label_from_props(json.loads(row[8]), key_names.get(row[9], ())),
            props=json.loads(row[10]),
        )

    def _link_row(self, link_id: object):
        return self._conn.execute(self._LINK_SELECT + "WHERE l.id = ?", (link_id,)).fetchone()

    # -- object types ------------------------------------------------------

    def list_object_types(self, limit: int | None = None) -> list[ObjectType]:
        """Every object type ordered by api_name; ``limit`` is optional per T006."""
        sql = (
            "SELECT id, api_name, display_name, description "
            "FROM ontology_object_types ORDER BY api_name COLLATE NOCASE"
        )
        params: list[object] = []
        if limit is not None:
            sql += " LIMIT ?"
            params.append(_clamp_limit(limit))
        rows = self._conn.execute(sql, params).fetchall()
        return [self._build_object_type(row) for row in rows]

    def get_object_type(self, api_name: str) -> ObjectType:
        return self._build_object_type(self._require_type(api_name))

    def create_object_type(
        self,
        api_name: str,
        *,
        display_name: str = "",
        description: str = "",
        properties: Sequence[PropertySpec] = (),
    ) -> ObjectType:
        name = normalize_name(api_name)
        specs = _normalise_properties(properties)
        display = _text(display_name, "display_name")
        desc = _text(description, "description")
        if self._type_row(name) is not None:
            raise StoreError("conflict", f"object type '{name}' already exists")
        now = self._now()
        try:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO ontology_object_types "
                    "(api_name, display_name, description, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (name, display, desc, now, now),
                )
                self._insert_properties(int(cur.lastrowid), specs, now)
        except sqlite3.IntegrityError as exc:
            raise StoreError("conflict", f"object type '{name}' already exists") from exc
        return self.get_object_type(name)

    def update_object_type(
        self,
        api_name: str,
        *,
        display_name: str | None = None,
        description: str | None = None,
        properties: Sequence[PropertySpec] | None = None,
    ) -> ObjectType:
        row = self._require_type(api_name)
        type_id = int(row[0])
        stored_name = row[1]
        current = self._properties_for(type_id)
        new_specs: tuple[PropertySpec, ...] | None = None
        if properties is not None:
            new_specs = _normalise_properties(properties)
            object_count = self._object_count(type_id)
            if object_count:
                old_by_name = {spec.name.casefold(): spec for spec in current}
                new_by_name = {spec.name.casefold(): spec for spec in new_specs}
                for folded, old in old_by_name.items():
                    replacement = new_by_name.get(folded)
                    if replacement is None:
                        raise StoreError(
                            "invalid",
                            f"property '{old.name}' cannot be removed while type "
                            f"'{stored_name}' has {object_count} object(s)",
                        )
                    if replacement.value_type != old.value_type:
                        raise StoreError(
                            "invalid",
                            f"property '{old.name}' value_type cannot change while type "
                            f"'{stored_name}' has objects",
                        )
                    if replacement.is_key != old.is_key:
                        raise StoreError(
                            "invalid",
                            f"property '{old.name}' key flag cannot change while type "
                            f"'{stored_name}' has objects",
                        )
        display = None if display_name is None else _text(display_name, "display_name")
        desc = None if description is None else _text(description, "description")
        now = self._now()
        with self._conn:
            self._conn.execute(
                "UPDATE ontology_object_types SET "
                "display_name = COALESCE(?, display_name), "
                "description = COALESCE(?, description), updated_at = ? WHERE id = ?",
                (display, desc, now, type_id),
            )
            if new_specs is not None:
                self._conn.execute("DELETE FROM ontology_properties WHERE type_id = ?", (type_id,))
                self._insert_properties(type_id, new_specs, now)
        return self.get_object_type(stored_name)

    def delete_object_type(self, api_name: str, confirm: str) -> DeleteReport:
        row = self._require_type(api_name)
        type_id = int(row[0])
        stored_name = row[1]
        prop_count = self._scalar(
            "SELECT COUNT(*) FROM ontology_properties WHERE type_id = ?", (type_id,)
        )
        object_count = self._object_count(type_id)
        link_type_rows = self._conn.execute(
            "SELECT id, api_name FROM ontology_link_types "
            "WHERE source_type_id = ? OR target_type_id = ?",
            (type_id, type_id),
        ).fetchall()
        link_type_ids = [int(item[0]) for item in link_type_rows]
        link_filter = (
            "from_object_id IN (SELECT id FROM ontology_objects WHERE type_id = ?) "
            "OR to_object_id IN (SELECT id FROM ontology_objects WHERE type_id = ?)"
        )
        link_params: list[object] = [type_id, type_id]
        if link_type_ids:
            link_filter += " OR link_type_id IN (" + ",".join("?" for _ in link_type_ids) + ")"
            link_params.extend(link_type_ids)
        link_count = self._scalar(
            f"SELECT COUNT(*) FROM ontology_links WHERE {link_filter}", link_params
        )
        if confirm != stored_name:
            raise StoreError(
                "invalid",
                f"deleting object type '{stored_name}' needs confirm '{stored_name}'; "
                f"it would remove {prop_count} properties, {object_count} objects, "
                f"{link_count} links and {len(link_type_ids)} link types",
            )
        with self._conn:
            removed_links = self._conn.execute(
                f"DELETE FROM ontology_links WHERE {link_filter}", link_params
            ).rowcount
            removed_objects = self._conn.execute(
                "DELETE FROM ontology_objects WHERE type_id = ?", (type_id,)
            ).rowcount
            removed_link_types = 0
            if link_type_ids:
                removed_link_types = self._conn.execute(
                    "DELETE FROM ontology_link_types WHERE id IN ("
                    + ",".join("?" for _ in link_type_ids)
                    + ")",
                    link_type_ids,
                ).rowcount
            removed_properties = self._conn.execute(
                "DELETE FROM ontology_properties WHERE type_id = ?", (type_id,)
            ).rowcount
            self._conn.execute("DELETE FROM ontology_object_types WHERE id = ?", (type_id,))
        return DeleteReport(
            kind="object_type",
            api_name=stored_name,
            removed={
                "properties": removed_properties,
                "objects": removed_objects,
                "links": removed_links,
                "link_types": removed_link_types,
            },
        )

    # -- link types --------------------------------------------------------

    def list_link_types(
        self, *, type_api_name: str | None = None, limit: int | None = None
    ) -> list[LinkType]:
        sql = self._LINK_TYPE_SELECT
        params: list[object] = []
        if type_api_name is not None:
            type_row = self._require_type(type_api_name)
            type_id = int(type_row[0])
            sql += "WHERE lt.source_type_id = ? OR lt.target_type_id = ? "
            params.extend([type_id, type_id])
        sql += "ORDER BY lt.api_name COLLATE NOCASE"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(_clamp_limit(limit))
        rows = self._conn.execute(sql, params).fetchall()
        return [self._build_link_type(row) for row in rows]

    def get_link_type(self, api_name: str) -> LinkType:
        return self._build_link_type(self._require_link_type(api_name))

    def create_link_type(
        self,
        api_name: str,
        source_api_name: str,
        target_api_name: str,
        *,
        display_name: str = "",
        description: str = "",
        cardinality: str = "many_to_many",
    ) -> LinkType:
        name = normalize_name(api_name)
        source = self._require_type(source_api_name)
        target = self._require_type(target_api_name)
        if cardinality not in _CARDINALITIES:
            raise StoreError(
                "invalid",
                f"cardinality {cardinality!r} must be one of {', '.join(_CARDINALITIES)}",
            )
        display = _text(display_name, "display_name")
        desc = _text(description, "description")
        if self._link_type_row(name) is not None:
            raise StoreError("conflict", f"link type '{name}' already exists")
        now = self._now()
        try:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO ontology_link_types "
                    "(api_name, display_name, description, source_type_id, "
                    "target_type_id, cardinality, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (name, display, desc, source[0], target[0], cardinality, now, now),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreError("conflict", f"link type '{name}' already exists") from exc
        return self.get_link_type(name)

    def update_link_type(
        self,
        api_name: str,
        *,
        display_name: str | None = None,
        description: str | None = None,
        cardinality: str | None = None,
    ) -> LinkType:
        row = self._require_link_type(api_name)
        if cardinality is not None and cardinality not in _CARDINALITIES:
            raise StoreError(
                "invalid",
                f"cardinality {cardinality!r} must be one of {', '.join(_CARDINALITIES)}",
            )
        display = None if display_name is None else _text(display_name, "display_name")
        desc = None if description is None else _text(description, "description")
        now = self._now()
        with self._conn:
            self._conn.execute(
                "UPDATE ontology_link_types SET "
                "display_name = COALESCE(?, display_name), "
                "description = COALESCE(?, description), "
                "cardinality = COALESCE(?, cardinality), updated_at = ? WHERE id = ?",
                (display, desc, cardinality, now, row[0]),
            )
        return self.get_link_type(row[1])

    def delete_link_type(self, api_name: str, confirm: str) -> DeleteReport:
        row = self._require_link_type(api_name)
        link_type_id = int(row[0])
        stored_name = row[1]
        link_count = self._scalar(
            "SELECT COUNT(*) FROM ontology_links WHERE link_type_id = ?",
            (link_type_id,),
        )
        if confirm != stored_name:
            raise StoreError(
                "invalid",
                f"deleting link type '{stored_name}' needs confirm '{stored_name}'; "
                f"it would remove {link_count} links",
            )
        with self._conn:
            removed = self._conn.execute(
                "DELETE FROM ontology_links WHERE link_type_id = ?", (link_type_id,)
            ).rowcount
            self._conn.execute("DELETE FROM ontology_link_types WHERE id = ?", (link_type_id,))
        return DeleteReport(kind="link_type", api_name=stored_name, removed={"links": removed})

    # -- objects -----------------------------------------------------------

    def list_objects(
        self,
        type_api_name: str,
        *,
        limit: int = 50,
        offset: int = 0,
        query: str = "",
    ) -> tuple[list[OntologyObject], int]:
        row = self._require_type(type_api_name)
        type_id = int(row[0])
        specs = self._properties_for(type_id)
        page_limit = _clamp_limit(limit)
        page_offset = _clamp_offset(offset)
        where = "type_id = ?"
        params: list[object] = [type_id]
        if query:
            where += " AND props LIKE ? ESCAPE '\\'"
            params.append(_like_pattern(str(query)))
        total = self._scalar(f"SELECT COUNT(*) FROM ontology_objects WHERE {where}", params)
        rows = self._conn.execute(
            "SELECT id, type_id, key_hash, props, created_at, updated_at FROM ontology_objects "
            f"WHERE {where} ORDER BY id LIMIT ? OFFSET ?",
            [*params, page_limit, page_offset],
        ).fetchall()
        objects = [self._build_object(item, specs, type_api_name=row[1]) for item in rows]
        return objects, total

    def get_object(self, object_id: int) -> OntologyObject:
        return self._build_object(self._require_object(object_id))

    def create_object(self, type_api_name: str, props: dict) -> OntologyObject:
        type_row = self._require_type(type_api_name)
        type_id = int(type_row[0])
        stored_name = type_row[1]
        specs = self._properties_for(type_id)
        if not any(spec.is_key for spec in specs):
            raise StoreError("invalid", f"type '{stored_name}' declares no key property")
        canonical = _normalise_object_props(specs, props, stored_name)
        key_hash = _key_hash(specs, canonical, stored_name)
        existing = self._conn.execute(
            "SELECT id FROM ontology_objects WHERE type_id = ? AND key_hash = ?",
            (type_id, key_hash),
        ).fetchone()
        if existing is not None:
            raise StoreError(
                "conflict",
                f"an object with the same key already exists as id {existing[0]}",
            )
        now = self._now()
        try:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO ontology_objects "
                    "(type_id, key_hash, props, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (type_id, key_hash, _props_json(canonical), now, now),
                )
                object_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise StoreError("conflict", "an object with the same key already exists") from exc
        return self.get_object(object_id)

    def update_object(self, object_id: int, props: dict) -> OntologyObject:
        raw = self._require_object(object_id)
        type_id = int(raw[1])
        stored_name = raw[6]
        specs = self._properties_for(type_id)
        current = json.loads(raw[3])
        patch = _normalise_patch(specs, props, stored_name)
        for spec in _key_specs(specs):
            if spec.name in patch and current.get(spec.name) != patch[spec.name]:
                raise StoreError("conflict", f"key property '{spec.name}' cannot change")
        merged = dict(current)
        for name, value in patch.items():
            if value is None:
                merged.pop(name, None)
            else:
                merged[name] = value
        _require_present(specs, merged)
        new_hash = _key_hash(specs, merged, stored_name)
        if new_hash != raw[2]:
            raise StoreError("conflict", "an object key cannot change")
        now = self._now()
        with self._conn:
            self._conn.execute(
                "UPDATE ontology_objects SET props = ?, updated_at = ? WHERE id = ?",
                (_props_json(merged), now, object_id),
            )
        return self.get_object(object_id)

    def delete_object(self, object_id: int, confirm: str) -> DeleteReport:
        raw = self._require_object(object_id)
        specs = self._properties_for(int(raw[1]))
        props = json.loads(raw[3])
        label = _label_from_props(props, [spec.name for spec in _key_specs(specs)])
        link_count = self._scalar(
            "SELECT COUNT(*) FROM ontology_links WHERE from_object_id = ? OR to_object_id = ?",
            (object_id, object_id),
        )
        if confirm != label:
            raise StoreError(
                "invalid",
                f"deleting object {object_id} needs confirm '{label}'; "
                f"it would remove {link_count} links",
            )
        with self._conn:
            removed = self._conn.execute(
                "DELETE FROM ontology_links WHERE from_object_id = ? OR to_object_id = ?",
                (object_id, object_id),
            ).rowcount
            self._conn.execute("DELETE FROM ontology_objects WHERE id = ?", (object_id,))
        return DeleteReport(kind="object", api_name=label, removed={"links": removed})

    # -- links -------------------------------------------------------------

    def list_links(
        self,
        *,
        type_api_name: str | None = None,
        object_id: int | None = None,
        direction: str = "both",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[OntologyLink], int]:
        if direction not in ("in", "out", "both"):
            raise StoreError("invalid", f"direction {direction!r} must be one of in, out, both")
        conditions: list[str] = []
        params: list[object] = []
        if type_api_name is not None:
            link_type = self._require_link_type(type_api_name)
            conditions.append("l.link_type_id = ?")
            params.append(link_type[0])
        if object_id is not None:
            self._require_object(object_id)
            if direction == "out":
                conditions.append("l.from_object_id = ?")
                params.append(object_id)
            elif direction == "in":
                conditions.append("l.to_object_id = ?")
                params.append(object_id)
            else:
                conditions.append("(l.from_object_id = ? OR l.to_object_id = ?)")
                params.extend([object_id, object_id])
        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        total = self._scalar("SELECT COUNT(*) FROM ontology_links l " + where, params)
        rows = self._conn.execute(
            self._LINK_SELECT + where + " ORDER BY l.id LIMIT ? OFFSET ?",
            [*params, _clamp_limit(limit), _clamp_offset(offset)],
        ).fetchall()
        key_names = self._key_names_by_type()
        return [self._build_link(row, key_names) for row in rows], total

    def get_link(self, link_id: int) -> OntologyLink:
        """The link with this id; ``not found`` names the missing id."""
        row = self._link_row(link_id)
        if row is None:
            raise StoreError("not found", f"link {link_id} was not found")
        return self._build_link(row, self._key_names_by_type())

    def create_link(
        self,
        link_type_api_name: str,
        from_id: int,
        to_id: int,
        props: dict | None = None,
    ) -> OntologyLink:
        link_type = self._require_link_type(link_type_api_name)
        link_type_id = int(link_type[0])
        stored_name = link_type[1]
        source_type = link_type[4]
        target_type = link_type[5]
        cardinality = link_type[6]
        from_object = self._require_object(from_id)
        to_object = self._require_object(to_id)
        if from_object[6] != source_type:
            raise StoreError(
                "invalid",
                f"link type '{stored_name}' requires source type '{source_type}', "
                f"but object {from_id} is a '{from_object[6]}'",
            )
        if to_object[6] != target_type:
            raise StoreError(
                "invalid",
                f"link type '{stored_name}' requires target type '{target_type}', "
                f"but object {to_id} is a '{to_object[6]}'",
            )
        link_props = _normalise_link_props(props)
        existing = self._conn.execute(
            "SELECT id FROM ontology_links WHERE link_type_id = ? "
            "AND from_object_id = ? AND to_object_id = ?",
            (link_type_id, from_id, to_id),
        ).fetchone()
        if existing is not None:
            raise StoreError("conflict", f"link already exists as id {existing[0]}")
        max_targets, max_sources = _CARDINALITY_LIMITS[cardinality]
        if max_targets == 1:
            outgoing = self._conn.execute(
                "SELECT id FROM ontology_links WHERE link_type_id = ? "
                "AND from_object_id = ? LIMIT 1",
                (link_type_id, from_id),
            ).fetchone()
            if outgoing is not None:
                raise StoreError(
                    "conflict",
                    f"link type '{stored_name}' allows at most one target per source; "
                    f"existing link id {outgoing[0]}",
                )
        if max_sources == 1:
            incoming = self._conn.execute(
                "SELECT id FROM ontology_links WHERE link_type_id = ? AND to_object_id = ? LIMIT 1",
                (link_type_id, to_id),
            ).fetchone()
            if incoming is not None:
                raise StoreError(
                    "conflict",
                    f"link type '{stored_name}' allows at most one source per target; "
                    f"existing link id {incoming[0]}",
                )
        now = self._now()
        try:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO ontology_links "
                    "(link_type_id, from_object_id, to_object_id, props, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (link_type_id, from_id, to_id, _props_json(link_props), now),
                )
                link_id = int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise StoreError("conflict", "link already exists") from exc
        key_names = self._key_names_by_type()
        return self._build_link(self._link_row(link_id), key_names)

    def delete_link(self, link_id: int) -> None:
        row = self._conn.execute(
            "SELECT id FROM ontology_links WHERE id = ?", (link_id,)
        ).fetchone()
        if row is None:
            raise StoreError("not found", f"link {link_id} was not found")
        with self._conn:
            self._conn.execute("DELETE FROM ontology_links WHERE id = ?", (link_id,))

    # -- read models -------------------------------------------------------

    def vocabulary(self) -> Vocabulary:
        return Vocabulary(
            types=tuple(self.list_object_types()),
            link_types=tuple(self.list_link_types()),
        )

    def stats(self) -> dict[str, int]:
        return {
            "object_types": self._scalar("SELECT COUNT(*) FROM ontology_object_types"),
            "link_types": self._scalar("SELECT COUNT(*) FROM ontology_link_types"),
            "objects": self._scalar("SELECT COUNT(*) FROM ontology_objects"),
            "links": self._scalar("SELECT COUNT(*) FROM ontology_links"),
        }


def _text(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise StoreError("invalid", f"{label} must be a string")
    return value


def _normalise_link_props(props: dict | None) -> dict:
    if props is None:
        return {}
    if not isinstance(props, dict):
        raise StoreError("invalid", "props must be a JSON object")
    try:
        _props_json(props)
    except (TypeError, ValueError) as exc:
        raise StoreError("invalid", "props must be JSON-serializable") from exc
    return props
