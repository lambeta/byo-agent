"""Write the Lamna dataset as a portable ``byo-ontology/1`` JSON document.

Run ``python -m examples.lamna_healthcare.build [--output PATH]`` to regenerate
``examples/lamna_healthcare/ontology.json``. Output is byte-stable: types are
sorted by api_name, objects by key, links by endpoint key, and ``exported_at``
is a fixed timestamp so a clean checkout and a rebuild compare equal.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from examples.lamna_healthcare.generate import Dataset, generate
from examples.lamna_healthcare.model import LINK_TYPES, OBJECT_TYPES, TYPE_BY_NAME

FORMAT = "byo-ontology/1"
EXPORTED_AT = "2025-11-03T00:00:00Z"
DEFAULT_OUTPUT = Path(__file__).with_name("ontology.json")


def _key_of(object_type: str, props: dict[str, Any]) -> Any:
    return props[TYPE_BY_NAME[object_type].key]


def build_document(dataset: Dataset | None = None) -> dict[str, Any]:
    """Return the ontology as a sorted, JSON-ready dictionary."""
    dataset = dataset or generate()
    document: dict[str, Any] = {
        "format": FORMAT,
        "exported_at": EXPORTED_AT,
        "object_types": [
            {
                "api_name": definition.api_name,
                "display_name": definition.display_name,
                "description": definition.description,
                "properties": [
                    {
                        "name": prop.name,
                        "value_type": prop.value_type,
                        "required": prop.required,
                        "is_key": prop.name == definition.key,
                        "position": position,
                    }
                    for position, prop in enumerate(definition.properties)
                ],
            }
            for definition in sorted(OBJECT_TYPES, key=lambda item: item.api_name)
        ],
        "link_types": [
            {
                "api_name": definition.api_name,
                "display_name": definition.display_name,
                "description": definition.description,
                "source": definition.source,
                "target": definition.target,
                "cardinality": definition.cardinality,
            }
            for definition in sorted(LINK_TYPES, key=lambda item: item.api_name)
        ],
        "objects": [
            {"type": type_name, "props": dict(sorted(props.items()))}
            for type_name in sorted(dataset.objects)
            for props in sorted(
                dataset.objects[type_name], key=lambda row: _key_of(type_name, row)
            )
        ],
        "links": [
            dict(link)
            for link in sorted(
                dataset.links,
                key=lambda link: (
                    link["type"],
                    link["from"]["type"],
                    str(link["from"]["key"]),
                    link["to"]["type"],
                    str(link["to"]["key"]),
                ),
            )
        ],
    }
    return document


def render(document: dict[str, Any]) -> str:
    """Serialise with stable key order and a trailing newline."""
    return json.dumps(document, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def write(output: Path, document: dict[str, Any] | None = None) -> Path:
    """Write the document to ``output`` (parents created) and return the path."""
    document = document or build_document()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(document), encoding="utf-8")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Lamna Healthcare ontology JSON.")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"output path (default: {DEFAULT_OUTPUT})",
    )
    args = parser.parse_args(argv)
    document = build_document()
    path = write(args.output, document)
    objects = len(document["objects"])
    links = len(document["links"])
    print(
        f"wrote {path}: {len(document['object_types'])} object types, "
        f"{len(document['link_types'])} link types, {objects} objects, {links} links"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
