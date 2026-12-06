"""Load the Lamna dataset into a local ``byo-ontology/1`` store.

Usage::

    python -m examples.lamna_healthcare.load --home /tmp/lamna_home [--reset]

``--reset`` deletes the six object types this example owns (their links and link
types go with them) before loading. Without it the loader refuses to touch a
store that already has any of them and exits with status 2.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from byo.db import connect
from byo.ontology.store import OntologyStore, PropertySpec, StoreError
from examples.lamna_healthcare.generate import Dataset, generate
from examples.lamna_healthcare.model import LINK_TYPES, OBJECT_TYPES, TYPE_BY_NAME

# Reverse dependency order: children first, then their parents.
_DELETE_ORDER = tuple(reversed([definition.api_name for definition in OBJECT_TYPES]))


class LoadError(Exception):
    """A refusal or store failure reported with exit status 2."""


def _specs(type_name: str) -> list[PropertySpec]:
    definition = TYPE_BY_NAME[type_name]
    return [
        PropertySpec(
            name=prop.name,
            value_type=prop.value_type,
            required=prop.required,
            is_key=prop.name == definition.key,
            position=position,
        )
        for position, prop in enumerate(definition.properties)
    ]


def _existing_types(store: OntologyStore) -> set[str]:
    return {item.api_name for item in store.list_object_types()}


def _reset(store: OntologyStore) -> list[str]:
    existing = _existing_types(store)
    removed: list[str] = []
    for type_name in _DELETE_ORDER:
        if type_name in existing:
            store.delete_object_type(type_name, confirm=type_name)
            removed.append(type_name)
    return removed


def _create_schema(store: OntologyStore) -> None:
    for definition in OBJECT_TYPES:
        store.create_object_type(
            definition.api_name,
            display_name=definition.display_name,
            description=definition.description,
            properties=_specs(definition.api_name),
        )
    for definition in LINK_TYPES:
        store.create_link_type(
            definition.api_name,
            definition.source,
            definition.target,
            display_name=definition.display_name,
            description=definition.description,
            cardinality=definition.cardinality,
        )


def _insert_objects(
    store: OntologyStore, dataset: Dataset
) -> dict[str, dict[str, int]]:
    ids: dict[str, dict[str, int]] = {}
    for definition in OBJECT_TYPES:
        key_name = definition.key
        rows = dataset.objects[definition.api_name]
        index: dict[str, int] = {}
        for props in rows:
            created = store.create_object(definition.api_name, dict(props))
            index[str(props[key_name])] = created.id
        ids[definition.api_name] = index
        print(f"{definition.api_name}: {len(rows)} objects")
    return ids


def _insert_links(store: OntologyStore, dataset: Dataset, ids: dict[str, dict[str, int]]) -> None:
    counts: dict[str, int] = {definition.api_name: 0 for definition in LINK_TYPES}
    for link in dataset.links:
        from_type = link["from"]["type"]
        to_type = link["to"]["type"]
        try:
            from_id = ids[from_type][str(link["from"]["key"])]
            to_id = ids[to_type][str(link["to"]["key"])]
        except KeyError as exc:
            raise LoadError(
                f"link {link['type']!r} references {from_type}/{link['from']['key']} -> "
                f"{to_type}/{link['to']['key']}, which was not inserted"
            ) from exc
        store.create_link(link["type"], from_id, to_id)
        counts[link["type"]] += 1
    for definition in LINK_TYPES:
        print(f"{definition.api_name}: {counts[definition.api_name]} links")


def load(home: Path, dataset: Dataset | None = None, *, reset: bool = False) -> dict[str, int]:
    """Create the schema and all objects/links under ``home``; return store stats."""
    dataset = dataset or generate()
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    conn = connect(home)
    try:
        store = OntologyStore(conn)
        existing = _existing_types(store)
        targets = {definition.api_name for definition in OBJECT_TYPES}
        conflicts = sorted(existing & targets)
        if conflicts and not reset:
            raise LoadError(
                f"store at {home} already contains {', '.join(conflicts)}; "
                "pass --reset to delete and rebuild the Lamna types"
            )
        if conflicts:
            for type_name in _reset(store):
                print(f"deleted {type_name}")
        _create_schema(store)
        ids = _insert_objects(store, dataset)
        _insert_links(store, dataset, ids)
        stats = store.stats()
        print(
            f"total: {stats['objects']} objects, {stats['links']} links "
            f"({stats['object_types']} object types, {stats['link_types']} link types)"
        )
        return stats
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load the Lamna Healthcare ontology.")
    parser.add_argument("--home", type=Path, required=True, help="state directory to write")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="delete the six Lamna types first (their links go with them)",
    )
    args = parser.parse_args(argv)
    try:
        load(args.home, reset=args.reset)
    except LoadError as exc:
        print(f"load refused: {exc}", file=sys.stderr)
        return 2
    except StoreError as exc:
        print(f"load failed: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
