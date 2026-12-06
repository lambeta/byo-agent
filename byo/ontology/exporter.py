"""Write the local ontology as a portable ``byo-ontology/1`` JSON export.

Mechanism: :func:`export_records` reads through :class:`OntologyStore` and renders
objects and link endpoints by ``type`` + key values, never by row id, so the file
is self-describing and imports into a different home with the same identities.
:func:`export_home` writes that payload to a temporary file beside the target,
fsyncs it and renames it into place, so an interrupted export never leaves a
half-written file where a previous good export was.

Rejected alternative: streaming the JSON while querying. The store is local and
small (a home's ontology is thousands of rows at most), and a single in-memory
payload keeps the rename atomic without a second pass to close the document.

Rejected alternative: exporting an opaque database copy. It would not be portable
across releases, would leak unrelated tables, and could not be reviewed by hand.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from byo.ontology.store import OntologyObject, OntologyStore, normalize_name

FORMAT = "byo-ontology/1"
_MAX_PAGE = 200


class ExportError(Exception):
    """A user-facing export failure, such as an unknown ``--type``."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _all_objects(store: OntologyStore, api_name: str) -> list[OntologyObject]:
    objects: list[OntologyObject] = []
    offset = 0
    while True:
        page, total = store.list_objects(api_name, limit=_MAX_PAGE, offset=offset)
        objects.extend(page)
        offset += len(page)
        if not page or offset >= total:
            break
    return objects


def _all_links(store: OntologyStore, api_name: str) -> list[Any]:
    links: list[Any] = []
    offset = 0
    while True:
        page, total = store.list_links(type_api_name=api_name, limit=_MAX_PAGE, offset=offset)
        links.extend(page)
        offset += len(page)
        if not page or offset >= total:
            break
    return links


def _key_values(object_: OntologyObject) -> Any:
    """A single-key object exports a scalar, exactly like the source format."""
    names: Iterable[str] = object_.key_names or tuple(object_.props)
    key: dict[str, Any] = {}
    for name in names:
        if name in object_.props:
            key[name] = object_.props[name]
    if len(key) == 1:
        return next(iter(key.values()))
    return key


def _exported_at() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def export_records(conn: Any, *, type_filter: str | None = None) -> dict[str, Any]:
    """Build the export payload; the tests call this instead of a CLI subprocess."""
    store = OntologyStore(conn)
    all_types = store.list_object_types()
    if type_filter is not None:
        wanted = normalize_name(type_filter)
        selected = [item for item in all_types if item.api_name == wanted]
        if not selected:
            known = ", ".join(item.api_name for item in all_types) or "none"
            raise ExportError(
                f"unknown object type '{type_filter}'; the local ontology has: {known}"
            )
        object_types = selected
    else:
        object_types = all_types

    selected_names = {item.api_name for item in object_types}
    link_types = [
        item
        for item in store.list_link_types()
        if item.source_api_name in selected_names and item.target_api_name in selected_names
    ]
    objects: list[dict[str, Any]] = []
    by_id: dict[int, tuple[str, dict[str, Any], dict[str, Any]]] = {}
    for type_record in object_types:
        for item in _all_objects(store, type_record.api_name):
            objects.append({"type": type_record.api_name, "props": dict(item.props)})
            by_id[item.id] = (type_record.api_name, dict(item.props), _key_values(item))

    links: list[dict[str, Any]] = []
    for link_type in link_types:
        for link in _all_links(store, link_type.api_name):
            source = by_id.get(link.from_id)
            target = by_id.get(link.to_id)
            if source is None or target is None:
                # Endpoints outside the selected types cannot be represented by
                # type + key without exporting them too; skip rather than dangle.
                continue
            links.append(
                {
                    "type": link_type.api_name,
                    "from": {"type": source[0], "key": source[2]},
                    "to": {"type": target[0], "key": target[2]},
                    "props": dict(link.props),
                }
            )

    return {
        "format": FORMAT,
        "exported_at": _exported_at(),
        "object_types": [
            {
                "api_name": item.api_name,
                "display_name": item.display_name,
                "description": item.description,
                "properties": [
                    {
                        "name": prop.name,
                        "value_type": prop.value_type,
                        "required": prop.required,
                        "is_key": prop.is_key,
                        "position": prop.position,
                    }
                    for prop in item.properties
                ],
            }
            for item in object_types
        ],
        "link_types": [
            {
                "api_name": item.api_name,
                "display_name": item.display_name,
                "description": item.description,
                "source": item.source_api_name,
                "target": item.target_api_name,
                "cardinality": item.cardinality,
            }
            for item in link_types
        ],
        "objects": objects,
        "links": links,
    }


def export_home(
    conn: Any,
    output: str | Path,
    type_filter: str | None = None,
) -> dict[str, Any]:
    """Write the export atomically (temp file then rename) and return the payload."""
    payload = export_records(conn, type_filter=type_filter)
    target = Path(output)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ExportError(f"cannot create {target.parent}: {exc.strerror or exc}") from None
    handle = None
    temporary: str | None = None
    try:
        descriptor, temporary = tempfile.mkstemp(
            dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
        )
        handle = os.fdopen(descriptor, "w", encoding="utf-8")
        json.dump(payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        handle = None
        os.replace(temporary, target)
        temporary = None
    except OSError as exc:
        raise ExportError(f"cannot write {target}: {exc.strerror or exc}") from None
    except (TypeError, ValueError) as exc:
        raise ExportError(f"cannot serialise the ontology: {exc}") from None
    finally:
        if handle is not None:
            handle.close()
        if temporary is not None:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
    return payload


__all__ = [
    "ExportError",
    "FORMAT",
    "export_home",
    "export_records",
]
