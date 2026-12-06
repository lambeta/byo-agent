"""The local ontology tool surface: ask, terms and four management tools.

Mechanism: the tools declare their schemas, map expected failures to text and
render a bounded report from the service and store. They return strings; they
never raise for an expected failure, so the registry's ok flag and the trajectory
stay honest. ontology_ask runs one question through the local pipeline —
vocabulary, query writer, read-only executor, answer — and reports the Cypher,
the answer and a sample of the rows; ontology_terms reads the declared types;
ontology_types, ontology_link_types, ontology_objects and ontology_links are the
model-facing mutations, and each successful mutation emits one ``write`` step
through the same guarded sink the ask phases use.

Rejected alternative: letting the model call the ontology API through a generic
HTTP tool. The person would then depend on the model choosing endpoints and
composing three calls in the right order.

Rejected alternative: one generic ``ontology_manage`` tool with an ``entity``
argument. Four tools keep each schema's enums and confirm rule in front of the
model instead of hiding them behind a stringly typed entity switch.
"""

from __future__ import annotations

import time
from typing import Any

from byo.ontology.service import (
    MAX_VISIBLE_ROWS,
    OntologyAnswer,
    OntologyFailure,
    OntologyService,
    SchemaEntry,
    TermsReport,
    markdown_table,
)
from byo.ontology.store import (
    LinkType,
    ObjectType,
    OntologyLink,
    OntologyObject,
    PropertySpec,
    StoreError,
)
from byo.tools.registry import Tool

ASK_DESCRIPTION = (
    "Ask the local ontology a question about its stored data. It writes Cypher "
    "against the declared object and link types, runs it read-only, and returns "
    "the answer with the query and its steps."
)

ASK_SCHEMA = {
    "type": "object",
    "properties": {
        "question": {
            "type": "string",
            "description": "The question, in plain language, in the person's language.",
        },
    },
    "required": ["question"],
    "additionalProperties": False,
}

TERMS_DESCRIPTION = (
    "Look up the local ontology vocabulary: object and link types with names, "
    "graph labels, descriptions and counts. Use it to see which names a question "
    "may use."
)

TERMS_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "Name or part of a name to match, case-insensitively.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 25,
            "default": 10,
            "description": "How many entries to return per section.",
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}

MAX_STEPS_SHOWN = 12
MAX_THOUGHT_CHARS = 240
MAX_DESCRIPTION_CHARS = 200
MAX_ANSWER_CHARS = 4000
MAX_PROPERTY_PREVIEW = 2
MAX_BATCH_OBJECT_IDS = 25
MAX_VOCABULARY_FALLBACK = 25


_FAILURE_ADVICE: dict[str, str] = {
    "empty query": "Provide a non-empty question or term query.",
    "argument out of range": "Check the limit argument.",
    "invalid response": (
        "Do not call this tool again this turn; tell the person the ontology "
        "service answered with something unreadable."
    ),
    "agent failed": (
        "Retry once; if it still fails, a narrower or differently worded question "
        "may work, and ontology_terms shows the declared names."
    ),
    "unsupported query": (
        "The query was repaired once automatically; if it still fails, ask the "
        "person to narrow the question or call ontology_terms for the declared "
        "names, then try again — do not give up yet."
    ),
    "unknown type": (
        "Call ontology_terms to find a declared object or link type, or ontology_types "
        "to create it, then try again with that exact name."
    ),
    "unknown property": (
        "Call ontology_types with action 'get' to see the type's declared properties, "
        "or ontology_terms, then try again with one of them."
    ),
    "too broad": (
        "Add a filter or a smaller LIMIT and try again; the query matched too many candidate rows."
    ),
    "invalid": (
        "Correct the argument named in the message and try again; list or get shows "
        "the declared names and ids."
    ),
    "conflict": (
        "The ontology already holds that identity or the change would breach a "
        "cardinality; use list or get to read the existing entries, then choose a "
        "different name or link."
    ),
    "not found": (
        "Call the list action to see the declared names and ids, then try again with one of them."
    ),
    "no answer": (
        "Tell the person the ontology run ended without an answer; a narrower "
        "or differently worded question may work."
    ),
    "http error": (
        "Tell the person the ontology service refused the request, with the detail quoted."
    ),
}


def failure_text(failure: OntologyFailure) -> str:
    advice = _FAILURE_ADVICE.get(failure.category, "")
    text = f"Error: {failure.category}: {failure.message}"
    if advice:
        text += f" {advice}"
    return text


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_answer(result: OntologyAnswer) -> str:
    lines = [f'Ontology answer for "{result.question}" — {len(result.steps)} step(s).']
    for index, step in enumerate(result.steps[:MAX_STEPS_SHOWN], start=1):
        line = f"{index}. {step.label}"
        if step.thought:
            line += f" — {_clip(step.thought, MAX_THOUGHT_CHARS)}"
        lines.append(line)
    if len(result.steps) > MAX_STEPS_SHOWN:
        lines.append(f"… and {len(result.steps) - MAX_STEPS_SHOWN} more step(s).")
    if result.cypher:
        lines.append("Cypher:")
        lines.append(result.cypher.strip())
    if result.answer:
        lines.append(f"Answer: {_clip(result.answer, MAX_ANSWER_CHARS)}")
    table = markdown_table(result.columns, result.rows)
    if table:
        lines.append(f"Rows: {result.row_count} returned.")
        lines.extend(table.splitlines())
        if result.row_count > MAX_VISIBLE_ROWS:
            lines.append(f"… showing the first {MAX_VISIBLE_ROWS} row(s).")
    if not result.answer and not result.row_count:
        lines.append("The ontology returned neither an answer nor rows.")
    return "\n".join(lines)


def _entry_detail(entry: SchemaEntry) -> str:
    facts = []
    if entry.label and entry.label != entry.name:
        facts.append(f"label: {entry.label}")
    if entry.count is not None:
        facts.append(f"{entry.count} instance(s)")
    detail = f" ({', '.join(facts)})" if facts else ""
    if entry.description:
        detail += f" — {_clip(entry.description, MAX_DESCRIPTION_CHARS)}"
    return detail


def render_terms(report: TermsReport) -> str:
    lines = [
        f'Ontology vocabulary matching "{report.query}" — '
        f"{len(report.object_types)} of {report.objects_total} object type(s), "
        f"{len(report.link_types)} of {report.links_total} link type(s)."
    ]
    for index, entry in enumerate(report.object_types, start=1):
        lines.append(f"{index}. {entry.name}{_entry_detail(entry)}")
    if report.link_types:
        lines.append("Link types:")
        for index, entry in enumerate(report.link_types, start=1):
            lines.append(f"{index}. {entry.name}{_entry_detail(entry)}")
    if not report.object_types and not report.link_types:
        lines.append("Nothing matched; try a broader or different name.")
    return "\n".join(lines)


def _render_vocabulary_fallback(store: Any) -> str:
    """Every declared name after a zero-hit search, so the model does not guess English."""
    vocabulary = store.vocabulary()
    types = list(getattr(vocabulary, "types", ()) or ())
    links = list(getattr(vocabulary, "link_types", ()) or ())
    if not types and not links:
        return ""
    lines = ["Declared vocabulary (use these api_names exactly):", "Object types:"]
    if not types:
        lines.append("- (none declared)")
    for entry in types[:MAX_VOCABULARY_FALLBACK]:
        label = ""
        display = str(getattr(entry, "display_name", "") or "")
        if display and display != entry.api_name:
            label = f' ("{display}")'
        count = getattr(entry, "object_count", None)
        suffix = f" — {count} object(s)" if isinstance(count, int) else ""
        lines.append(f"- {entry.api_name}{label}{suffix}")
    if len(types) > MAX_VOCABULARY_FALLBACK:
        lines.append(f"… and {len(types) - MAX_VOCABULARY_FALLBACK} more object type(s).")
    lines.append("Link types (source -[api_name]-> target):")
    if not links:
        lines.append("- (none declared)")
    for entry in links[:MAX_VOCABULARY_FALLBACK]:
        source = str(getattr(entry, "source_api_name", "") or "?")
        target = str(getattr(entry, "target_api_name", "") or "?")
        cardinality = str(getattr(entry, "cardinality", "") or "")
        suffix = f" ({cardinality})" if cardinality else ""
        lines.append(f"- {entry.api_name}: {source} -[{entry.api_name}]-> {target}{suffix}")
    if len(links) > MAX_VOCABULARY_FALLBACK:
        lines.append(f"… and {len(links) - MAX_VOCABULARY_FALLBACK} more link type(s).")
    return "\n".join(lines)


TYPE_ACTIONS = ("list", "get", "create", "update", "delete")
LINK_TYPE_ACTIONS = ("list", "get", "create", "update", "delete")
OBJECT_ACTIONS = ("list", "get", "search", "create", "update", "delete")
LINK_ACTIONS = ("list", "create", "delete")
VALUE_TYPES = ("string", "number", "boolean", "date")
CARDINALITIES = ("one_to_one", "one_to_many", "many_to_one", "many_to_many")
DIRECTIONS = ("in", "out", "both")

TYPES_DESCRIPTION = (
    "Manage local ontology object types. action is list|get|create|update|delete; "
    "value_type is string|number|boolean|date; delete needs confirm equal to api_name."
)

TYPES_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(TYPE_ACTIONS),
            "description": "One of list, get, create, update, delete.",
        },
        "api_name": {
            "type": "string",
            "description": "The type's api_name; required for get, create, update and delete.",
        },
        "display_name": {"type": "string", "description": "Human-readable label."},
        "description": {"type": "string", "description": "What the type means."},
        "properties": {
            "type": "array",
            "description": "The declared properties; on update this replaces the list.",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "The property api_name."},
                    "value_type": {
                        "type": "string",
                        "enum": list(VALUE_TYPES),
                        "description": "One of string, number, boolean, date.",
                    },
                    "required": {"type": "boolean", "default": False},
                    "is_key": {"type": "boolean", "default": False},
                    "position": {"type": "integer", "minimum": 0, "default": 0},
                },
                "required": ["name", "value_type"],
                "additionalProperties": False,
            },
        },
        "confirm": {
            "type": "string",
            "description": "Required for delete; must equal api_name exactly.",
        },
    },
    "required": ["action"],
    "additionalProperties": False,
}

LINK_TYPES_DESCRIPTION = (
    "Manage local ontology link types. action is list|get|create|update|delete; "
    "cardinality is one_to_one|one_to_many|many_to_one|many_to_many; delete needs "
    "confirm equal to api_name."
)

LINK_TYPES_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(LINK_TYPE_ACTIONS),
            "description": "One of list, get, create, update, delete.",
        },
        "api_name": {
            "type": "string",
            "description": "The link type's api_name; required for get, create, update and delete.",
        },
        "source": {
            "type": "string",
            "description": "Source object type api_name; required for create.",
        },
        "target": {
            "type": "string",
            "description": "Target object type api_name; required for create.",
        },
        "display_name": {"type": "string", "description": "Human-readable label."},
        "description": {"type": "string", "description": "What the link type means."},
        "cardinality": {
            "type": "string",
            "enum": list(CARDINALITIES),
            "default": "many_to_many",
            "description": "One of one_to_one, one_to_many, many_to_one, many_to_many.",
        },
        "confirm": {
            "type": "string",
            "description": "Required for delete; must equal api_name exactly.",
        },
    },
    "required": ["action"],
    "additionalProperties": False,
}

OBJECTS_DESCRIPTION = (
    "Manage local ontology objects of one declared type. action is "
    "list|get|search|create|update|delete; get takes object_id or object_ids "
    "(1..25, one call); limit is 1..200; delete needs confirm equal to the "
    "object's key label."
)

OBJECTS_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(OBJECT_ACTIONS),
            "description": "One of list, get, search, create, update, delete.",
        },
        "type": {"type": "string", "description": "The object type api_name."},
        "object_id": {
            "type": "integer",
            "minimum": 1,
            "description": "The object id; required for get, update and delete.",
        },
        "object_ids": {
            "type": "array",
            "items": {"type": "integer", "minimum": 1},
            "minItems": 1,
            "maxItems": 25,
            "description": (
                "For action 'get': up to 25 object ids, returning each object's "
                "detail in one call instead of one call per object."
            ),
        },
        "props": {
            "type": "object",
            "description": (
                "Property values by api_name; on update a patch, where null clears "
                "an optional property."
            ),
        },
        "query": {
            "type": "string",
            "description": "Case-insensitive text to search; required by action 'search'.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 200,
            "default": 20,
            "description": "Page size between 1 and 200.",
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "default": 0,
            "description": "Rows to skip.",
        },
        "confirm": {
            "type": "string",
            "description": "Required for delete; must equal the object's key label.",
        },
    },
    "required": ["action", "type"],
    "additionalProperties": False,
}

LINKS_DESCRIPTION = (
    "Manage local ontology links. action is list|create|delete; list needs type, "
    "object_id or object_ids (1..25, merged in one call); direction is in|out|both; "
    "delete is by link_id and needs no confirm."
)

LINKS_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(LINK_ACTIONS),
            "description": "One of list, create, delete.",
        },
        "type": {
            "type": "string",
            "description": "The link type api_name; required for create.",
        },
        "link_id": {
            "type": "integer",
            "minimum": 1,
            "description": "The link id; required for delete.",
        },
        "from_id": {
            "type": "integer",
            "minimum": 1,
            "description": "Source object id; required for create.",
        },
        "to_id": {
            "type": "integer",
            "minimum": 1,
            "description": "Target object id; required for create.",
        },
        "object_id": {
            "type": "integer",
            "minimum": 1,
            "description": "List links touching this object.",
        },
        "object_ids": {
            "type": "array",
            "items": {"type": "integer", "minimum": 1},
            "minItems": 1,
            "maxItems": 25,
            "description": (
                "List links touching any of up to 25 objects, merged and "
                "deduplicated by link id in one call."
            ),
        },
        "direction": {
            "type": "string",
            "enum": list(DIRECTIONS),
            "default": "both",
            "description": "One of in, out, both; applies when object_id or object_ids is given.",
        },
        "props": {"type": "object", "description": "Link property values by api_name."},
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 200,
            "default": 20,
            "description": "Page size between 1 and 200.",
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "default": 0,
            "description": "Rows to skip.",
        },
    },
    "required": ["action"],
    "additionalProperties": False,
}


class _InvalidArgument(ValueError):
    """A refused argument combination; the tool turns it into ``Error: invalid``."""


def _invalid(message: str) -> None:
    raise _InvalidArgument(message)


def _action(value: Any, allowed: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in allowed:
        _invalid(f"action must be one of {', '.join(allowed)}, got {value!r}")
    return value


def _name(value: Any, field: str = "api_name") -> str:
    if not isinstance(value, str) or not value.strip():
        _invalid(f"{field} must be a non-empty string")
    return value.strip()


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        _invalid(f"{field} must be a string")
    return value


def _integer(value: Any, field: str, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _invalid(f"{field} must be an integer, got {value!r}")
    if value < minimum:
        _invalid(f"{field} must be at least {minimum}, got {value!r}")
    if maximum is not None and value > maximum:
        _invalid(f"{field} must be at most {maximum}, got {value!r}")
    return value


def _limit(value: Any) -> int:
    if value is None:
        return 20
    return _integer(value, "limit", 1, 200)


def _offset(value: Any) -> int:
    if value is None:
        return 0
    return _integer(value, "offset", 0)


def _object_ids(value: Any) -> list[int] | None:
    """Validate a batch of object ids; duplicates collapse, order is kept."""
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        _invalid("object_ids must be a non-empty array of integers")
    if len(value) > MAX_BATCH_OBJECT_IDS:
        _invalid(f"object_ids must hold at most {MAX_BATCH_OBJECT_IDS} ids, got {len(value)}")
    ids: list[int] = []
    for index, item in enumerate(value, start=1):
        identifier = _integer(item, f"object_ids[{index}]", 1)
        if identifier not in ids:
            ids.append(identifier)
    return ids


def _enum(value: Any, field: str, allowed: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in allowed:
        _invalid(f"{field} must be one of {', '.join(allowed)}, got {value!r}")
    return value


def _properties(value: Any) -> tuple[PropertySpec, ...]:
    if not isinstance(value, list):
        _invalid("properties must be an array of objects")
    specs: list[PropertySpec] = []
    seen: set[str] = set()
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            _invalid(f"properties[{index}] must be an object")
        unknown = set(item) - {"name", "value_type", "required", "is_key", "position"}
        if unknown:
            _invalid(f"properties[{index}] has unknown field(s): {', '.join(sorted(unknown))}")
        name = _name(item.get("name"), f"properties[{index}].name")
        if name in seen:
            _invalid(f"property '{name}' is declared more than once")
        seen.add(name)
        value_type = _enum(item.get("value_type"), f"properties[{index}].value_type", VALUE_TYPES)
        required = item.get("required", False)
        is_key = item.get("is_key", False)
        if not isinstance(required, bool):
            _invalid(f"properties[{index}].required must be a boolean")
        if not isinstance(is_key, bool):
            _invalid(f"properties[{index}].is_key must be a boolean")
        position = _integer(item.get("position", index - 1), f"properties[{index}].position", 0)
        specs.append(
            PropertySpec(
                name=name,
                value_type=value_type,
                required=required,
                is_key=is_key,
                position=position,
            )
        )
    return tuple(specs)


def _props(value: Any) -> dict:
    if not isinstance(value, dict):
        _invalid("props must be a JSON object")
    return value


def _forbid(action: str, **values: Any) -> None:
    for field, value in values.items():
        if value is not None:
            _invalid(f"action {action!r} does not take {field}")


def _store_failure(exc: StoreError) -> str:
    return failure_text(OntologyFailure(exc.category, exc.message))


def _emit_write(
    service: OntologyService,
    *,
    kind: str,
    action: str,
    api_name: str,
    changed: list[str],
    object_id: int | None = None,
    removed: dict[str, int] | None = None,
) -> None:
    """One write record per successful mutation; the sink is guarded by the service."""
    service.emit_step(
        {
            "phase": "write",
            "kind": kind,
            "action": action,
            "api_name": api_name,
            "object_id": object_id,
            "changed": changed,
            "removed": dict(removed) if removed is not None else None,
        }
    )


def _timestamp(value: Any) -> str:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return "unknown"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(seconds)) + " UTC"


def _counts(removed: dict[str, int]) -> str:
    parts = [
        f"{count} {name[:-1] if count == 1 and name.endswith('s') else name}"
        for name, count in removed.items()
        if count
    ]
    return ", ".join(parts) if parts else "nothing"


def _key_names(entry: ObjectType) -> str:
    names = [prop.name for prop in entry.properties if prop.is_key]
    return ", ".join(names) if names else "none"


def _render_type_list(types: list[ObjectType]) -> str:
    if not types:
        return "The ontology has no object types yet; create one with action 'create'."
    lines = [f"The ontology has {len(types)} object type(s)."]
    for index, entry in enumerate(types[:MAX_VISIBLE_ROWS], start=1):
        label = f' — "{entry.display_name}"' if entry.display_name else ""
        lines.append(
            f"{index}. {entry.api_name}{label}: {entry.object_count} object(s); "
            f"key: {_key_names(entry)}"
        )
    if len(types) > MAX_VISIBLE_ROWS:
        lines.append(f"… showing the first {MAX_VISIBLE_ROWS} of {len(types)} type(s).")
    return "\n".join(lines)


def _render_link_type_list(types: list[LinkType]) -> str:
    if not types:
        return "The ontology has no link types yet; create one with action 'create'."
    lines = [f"The ontology has {len(types)} link type(s)."]
    for index, entry in enumerate(types[:MAX_VISIBLE_ROWS], start=1):
        label = f' — "{entry.display_name}"' if entry.display_name else ""
        lines.append(
            f"{index}. {entry.api_name}{label}: {entry.source_api_name} -> "
            f"{entry.target_api_name}, {entry.cardinality}; {entry.link_count} link(s)"
        )
    if len(types) > MAX_VISIBLE_ROWS:
        lines.append(f"… showing the first {MAX_VISIBLE_ROWS} of {len(types)} link type(s).")
    return "\n".join(lines)


def _render_type_detail(store: Any, entry: ObjectType) -> str:
    title = f"Object type {entry.api_name}"
    if entry.display_name:
        title += f' — "{entry.display_name}"'
    lines = [title, f"id: {entry.id}", f"objects: {entry.object_count}"]
    if entry.description:
        lines.append(f"description: {_clip(entry.description, MAX_DESCRIPTION_CHARS)}")
    if entry.properties:
        lines.append("properties:")
        rows = [
            {
                "name": prop.name,
                "value_type": prop.value_type,
                "required": prop.required,
                "is_key": prop.is_key,
                "position": prop.position,
            }
            for prop in entry.properties
        ]
        lines.append(markdown_table(["name", "value_type", "required", "is_key", "position"], rows))
        if len(entry.properties) > MAX_VISIBLE_ROWS:
            lines.append(
                f"… showing the first {MAX_VISIBLE_ROWS} of {len(entry.properties)} property(ies)."
            )
    else:
        lines.append(
            "properties: none (an object type needs a key property before objects can be stored)."
        )
    link_types = store.list_link_types(type_api_name=entry.api_name)
    lines.append(f"link types: {len(link_types)}")
    for link in link_types[:MAX_VISIBLE_ROWS]:
        lines.append(
            f"- {link.api_name} ({link.source_api_name} -> {link.target_api_name}, "
            f"{link.cardinality}); {link.link_count} link(s)"
        )
    if len(link_types) > MAX_VISIBLE_ROWS:
        lines.append(f"… showing the first {MAX_VISIBLE_ROWS} of {len(link_types)} link type(s).")
    return "\n".join(lines)


def _render_link_type_detail(entry: LinkType) -> str:
    title = f"Link type {entry.api_name}"
    if entry.display_name:
        title += f' — "{entry.display_name}"'
    lines = [
        title,
        f"id: {entry.id}",
        f"endpoints: {entry.source_api_name} -> {entry.target_api_name}",
        f"cardinality: {entry.cardinality}",
        f"links: {entry.link_count}",
    ]
    if entry.description:
        lines.append(f"description: {_clip(entry.description, MAX_DESCRIPTION_CHARS)}")
    return "\n".join(lines)


def _preview_properties(entry: OntologyObject) -> str:
    """Up to two non-key values, so a list shows what the rows are."""
    keys = set(entry.key_names)
    values = [
        str(value)
        for name, value in entry.props.items()
        if name not in keys and value is not None and value != ""
    ]
    if not values:
        return "—"
    return ", ".join(values[:MAX_PROPERTY_PREVIEW])


def _render_object_list(
    type_name: str, objects: list[OntologyObject], total: int, offset: int, query: str = ""
) -> str:
    matching = f' matching "{query}"' if query else ""
    if not objects:
        if total:
            return f"No objects of type '{type_name}'{matching} at offset {offset} ({total} total)."
        return f"No objects of type '{type_name}'{matching} yet."
    shown = min(len(objects), MAX_VISIBLE_ROWS)
    lines = [
        f"Objects of type '{type_name}'{matching} — {total} total, showing {shown} "
        f"row(s) from offset {offset}."
    ]
    rows = [
        {
            "id": entry.id,
            "label": entry.label,
            "updated": _timestamp(entry.updated_at),
            "properties": _preview_properties(entry),
        }
        for entry in objects
    ]
    lines.append(markdown_table(["id", "label", "updated", "properties"], rows))
    if len(objects) > MAX_VISIBLE_ROWS:
        lines.append(
            f"… showing the first {MAX_VISIBLE_ROWS} of {len(objects)} returned row(s); "
            f"use offset {offset + len(objects)} for the next page."
        )
    elif offset + len(objects) < total:
        lines.append(f"… use offset {offset + len(objects)} for the next page.")
    return "\n".join(lines)


def _render_object_detail(store: Any, entry: OntologyObject) -> str:
    title = f"Object {entry.id} of type {entry.type_api_name}"
    if entry.label:
        title += f' — "{entry.label}"'
    lines = [
        title,
        f"created: {_timestamp(entry.created_at)}",
        f"updated: {_timestamp(entry.updated_at)}",
        "properties:",
    ]
    if entry.props:
        for name, value in entry.props.items():
            lines.append(f"- {name}: {_clip(str(value), MAX_DESCRIPTION_CHARS)}")
    else:
        lines.append("- none")
    links, total = store.list_links(object_id=entry.id, direction="both", limit=200)
    lines.append(f"links: {total}")
    for link in links[:MAX_VISIBLE_ROWS]:
        if link.from_id == entry.id:
            lines.append(
                f"- out: -[{link.link_type_api_name}]-> {link.to_id} {link.to_type} "
                f'"{link.to_label}"'
            )
        else:
            lines.append(
                f"- in: <-[{link.link_type_api_name}]- {link.from_id} {link.from_type} "
                f'"{link.from_label}"'
            )
    if total > MAX_VISIBLE_ROWS:
        lines.append(f"… showing the first {MAX_VISIBLE_ROWS} of {total} link(s).")
    return "\n".join(lines)


def _render_link_list(links: list[OntologyLink], total: int, offset: int) -> str:
    if not links:
        if total:
            return f"No links at offset {offset} ({total} total)."
        return "No links matched."
    shown = min(len(links), MAX_VISIBLE_ROWS)
    lines = [f"Links — {total} total, showing {shown} row(s) from offset {offset}."]
    rows = [
        {
            "id": link.id,
            "type": link.link_type_api_name,
            "from": f'{link.from_id} {link.from_type} "{link.from_label}"',
            "to": f'{link.to_id} {link.to_type} "{link.to_label}"',
        }
        for link in links
    ]
    lines.append(markdown_table(["id", "type", "from", "to"], rows))
    if len(links) > MAX_VISIBLE_ROWS:
        lines.append(
            f"… showing the first {MAX_VISIBLE_ROWS} of {len(links)} returned row(s); "
            f"use offset {offset + len(links)} for the next page."
        )
    elif offset + len(links) < total:
        lines.append(f"… use offset {offset + len(links)} for the next page.")
    return "\n".join(lines)


def _ensure_type(entry: OntologyObject, type_name: str) -> None:
    if entry.type_api_name.casefold() != type_name.casefold():
        _invalid(f"object {entry.id} is a '{entry.type_api_name}', not a '{type_name}'")


def _manage_types(
    service: OntologyService,
    action: Any,
    api_name: Any,
    display_name: Any,
    description: Any,
    properties: Any,
    confirm: Any,
) -> str:
    action = _action(action, TYPE_ACTIONS)
    store = service.store
    display_name = _optional_text(display_name, "display_name")
    description = _optional_text(description, "description")
    if action == "list":
        _forbid(action, properties=properties, confirm=confirm)
        return _render_type_list(store.list_object_types())
    if action == "get":
        _forbid(action, properties=properties, confirm=confirm)
        return _render_type_detail(store, store.get_object_type(_name(api_name)))
    if action == "create":
        _forbid(action, confirm=confirm)
        name = _name(api_name)
        specs = _properties(properties) if properties is not None else ()
        entry = store.create_object_type(
            name,
            display_name=display_name or "",
            description=description or "",
            properties=specs,
        )
        changed = ["api_name"]
        if display_name is not None:
            changed.append("display_name")
        if description is not None:
            changed.append("description")
        if properties is not None:
            changed.append("properties")
        _emit_write(
            service,
            kind="object_type",
            action="create",
            api_name=entry.api_name,
            changed=changed,
        )
        return f"Created object type '{entry.api_name}' with {len(entry.properties)} property(ies)."
    if action == "update":
        _forbid(action, confirm=confirm)
        name = _name(api_name)
        changes: dict[str, Any] = {}
        if display_name is not None:
            changes["display_name"] = display_name
        if description is not None:
            changes["description"] = description
        if properties is not None:
            changes["properties"] = _properties(properties)
        if not changes:
            _invalid("action 'update' needs at least one of display_name, description, properties")
        entry = store.update_object_type(name, **changes)
        _emit_write(
            service,
            kind="object_type",
            action="update",
            api_name=entry.api_name,
            changed=list(changes),
        )
        return f"Updated object type '{entry.api_name}'; changed: {', '.join(changes)}."
    _forbid(action, display_name=display_name, description=description, properties=properties)
    name = _name(api_name)
    report = store.delete_object_type(name, confirm if isinstance(confirm, str) else "")
    _emit_write(
        service,
        kind="object_type",
        action="delete",
        api_name=report.api_name,
        changed=[],
        removed=report.removed,
    )
    return f"Deleted object type '{report.api_name}'; removed {_counts(report.removed)}."


def _manage_link_types(
    service: OntologyService,
    action: Any,
    api_name: Any,
    source: Any,
    target: Any,
    display_name: Any,
    description: Any,
    cardinality: Any,
    confirm: Any,
) -> str:
    action = _action(action, LINK_TYPE_ACTIONS)
    store = service.store
    display_name = _optional_text(display_name, "display_name")
    description = _optional_text(description, "description")
    if action == "list":
        _forbid(action, source=source, target=target, cardinality=cardinality, confirm=confirm)
        return _render_link_type_list(store.list_link_types())
    if action == "get":
        _forbid(action, source=source, target=target, cardinality=cardinality, confirm=confirm)
        return _render_link_type_detail(store.get_link_type(_name(api_name)))
    if action == "create":
        _forbid(action, confirm=confirm)
        name = _name(api_name)
        source_name = _name(source, "source")
        target_name = _name(target, "target")
        selected = _enum(cardinality or "many_to_many", "cardinality", CARDINALITIES)
        entry = store.create_link_type(
            name,
            source_name,
            target_name,
            display_name=display_name or "",
            description=description or "",
            cardinality=selected,
        )
        changed = ["api_name", "source", "target", "cardinality"]
        if display_name is not None:
            changed.append("display_name")
        if description is not None:
            changed.append("description")
        _emit_write(
            service,
            kind="link_type",
            action="create",
            api_name=entry.api_name,
            changed=changed,
        )
        return (
            f"Created link type '{entry.api_name}' ({entry.source_api_name} -> "
            f"{entry.target_api_name}, {entry.cardinality})."
        )
    if action == "update":
        _forbid(action, source=source, target=target, confirm=confirm)
        name = _name(api_name)
        changes: dict[str, Any] = {}
        if display_name is not None:
            changes["display_name"] = display_name
        if description is not None:
            changes["description"] = description
        if cardinality is not None:
            changes["cardinality"] = _enum(cardinality, "cardinality", CARDINALITIES)
        if not changes:
            _invalid("action 'update' needs at least one of display_name, description, cardinality")
        entry = store.update_link_type(name, **changes)
        _emit_write(
            service,
            kind="link_type",
            action="update",
            api_name=entry.api_name,
            changed=list(changes),
        )
        return f"Updated link type '{entry.api_name}'; changed: {', '.join(changes)}."
    _forbid(
        action,
        source=source,
        target=target,
        display_name=display_name,
        description=description,
        cardinality=cardinality,
    )
    name = _name(api_name)
    report = store.delete_link_type(name, confirm if isinstance(confirm, str) else "")
    _emit_write(
        service,
        kind="link_type",
        action="delete",
        api_name=report.api_name,
        changed=[],
        removed=report.removed,
    )
    return f"Deleted link type '{report.api_name}'; removed {_counts(report.removed)}."


def _manage_objects(
    service: OntologyService,
    action: Any,
    type: Any,
    object_id: Any,
    object_ids: Any,
    props: Any,
    query: Any,
    limit: Any,
    offset: Any,
    confirm: Any,
) -> str:
    action = _action(action, OBJECT_ACTIONS)
    store = service.store
    type_name = _name(type, "type")
    if action == "list":
        _forbid(
            action,
            props=props,
            query=query,
            object_id=object_id,
            object_ids=object_ids,
            confirm=confirm,
        )
        start = _offset(offset)
        objects, total = store.list_objects(type_name, limit=_limit(limit), offset=start)
        return _render_object_list(type_name, objects, total, start)
    if action == "search":
        _forbid(action, props=props, object_id=object_id, object_ids=object_ids, confirm=confirm)
        query_text = _name(query, "query")
        start = _offset(offset)
        objects, total = store.list_objects(
            type_name, limit=_limit(limit), offset=start, query=query_text
        )
        return _render_object_list(type_name, objects, total, start, query_text)
    if action == "get":
        _forbid(action, props=props, query=query, confirm=confirm)
        batch = _object_ids(object_ids)
        if batch is not None:
            if object_id is not None:
                _invalid("action 'get' takes object_id or object_ids, not both")
            entries = [store.get_object(identifier) for identifier in batch]
            for entry in entries:
                _ensure_type(entry, type_name)
            return "\n\n".join(_render_object_detail(store, entry) for entry in entries)
        entry = store.get_object(_integer(object_id, "object_id", 1))
        _ensure_type(entry, type_name)
        return _render_object_detail(store, entry)
    if action == "create":
        _forbid(action, object_id=object_id, object_ids=object_ids, query=query, confirm=confirm)
        if props is None:
            _invalid("action 'create' needs a props object")
        values = _props(props)
        entry = store.create_object(type_name, values)
        _emit_write(
            service,
            kind="object",
            action="create",
            api_name=entry.type_api_name,
            object_id=entry.id,
            changed=sorted(values),
        )
        label = f' (key label "{entry.label}")' if entry.label else ""
        return f"Created object {entry.id} of type '{entry.type_api_name}'{label}."
    if action == "update":
        _forbid(action, query=query, confirm=confirm, object_ids=object_ids)
        entry_id = _integer(object_id, "object_id", 1)
        if props is None:
            _invalid("action 'update' needs a props patch")
        patch = _props(props)
        if not patch:
            _invalid("action 'update' needs a non-empty props patch")
        _ensure_type(store.get_object(entry_id), type_name)
        entry = store.update_object(entry_id, patch)
        _emit_write(
            service,
            kind="object",
            action="update",
            api_name=entry.type_api_name,
            object_id=entry.id,
            changed=sorted(patch),
        )
        return (
            f"Updated object {entry.id} of type '{entry.type_api_name}'; "
            f"changed: {', '.join(sorted(patch))}."
        )
    _forbid(action, props=props, query=query, object_ids=object_ids)
    entry_id = _integer(object_id, "object_id", 1)
    entry = store.get_object(entry_id)
    _ensure_type(entry, type_name)
    report = store.delete_object(entry_id, confirm if isinstance(confirm, str) else "")
    _emit_write(
        service,
        kind="object",
        action="delete",
        api_name=entry.type_api_name,
        object_id=entry_id,
        changed=[],
        removed=report.removed,
    )
    return (
        f"Deleted object {entry_id} of type '{entry.type_api_name}'; "
        f"removed {_counts(report.removed)}."
    )


def _manage_links(
    service: OntologyService,
    action: Any,
    type: Any,
    link_id: Any,
    from_id: Any,
    to_id: Any,
    object_id: Any,
    object_ids: Any,
    direction: Any,
    props: Any,
    limit: Any,
    offset: Any,
) -> str:
    action = _action(action, LINK_ACTIONS)
    store = service.store
    selected_direction = _enum(direction or "both", "direction", DIRECTIONS)
    if action == "list":
        _forbid(action, link_id=link_id, from_id=from_id, to_id=to_id, props=props)
        batch = _object_ids(object_ids)
        if batch is not None and object_id is not None:
            _invalid("action 'list' takes object_id or object_ids, not both")
        if type is None and object_id is None and batch is None:
            _invalid("action 'list' needs type or object_id")
        type_name = _name(type, "type") if type is not None else None
        start = _offset(offset)
        page_limit = _limit(limit)
        if batch is not None:
            merged: dict[int, OntologyLink] = {}
            for identifier in batch:
                links, _ = store.list_links(
                    type_api_name=type_name,
                    object_id=identifier,
                    direction=selected_direction,
                    limit=200,
                )
                for link in links:
                    merged.setdefault(link.id, link)
            unique = [merged[key] for key in sorted(merged)]
            page = unique[start : start + page_limit]
            return _render_link_list(page, len(unique), start)
        touched = _integer(object_id, "object_id", 1) if object_id is not None else None
        links, total = store.list_links(
            type_api_name=type_name,
            object_id=touched,
            direction=selected_direction,
            limit=page_limit,
            offset=start,
        )
        return _render_link_list(links, total, start)
    if action == "create":
        _forbid(action, link_id=link_id, object_id=object_id, object_ids=object_ids)
        type_name = _name(type, "type")
        source_id = _integer(from_id, "from_id", 1)
        target_id = _integer(to_id, "to_id", 1)
        link_props = _props(props) if props is not None else {}
        entry = store.create_link(type_name, source_id, target_id, link_props)
        _emit_write(
            service,
            kind="link",
            action="create",
            api_name=entry.link_type_api_name,
            object_id=entry.id,
            changed=["from_id", "to_id", *sorted(link_props)],
        )
        return (
            f"Created link {entry.id} of type '{entry.link_type_api_name}' from "
            f'{entry.from_id} "{entry.from_label}" to {entry.to_id} "{entry.to_label}".'
        )
    _forbid(
        action,
        type=type,
        from_id=from_id,
        to_id=to_id,
        object_id=object_id,
        object_ids=object_ids,
        props=props,
    )
    entry_id = _integer(link_id, "link_id", 1)
    entry = store.get_link(entry_id)
    store.delete_link(entry_id)
    _emit_write(
        service,
        kind="link",
        action="delete",
        api_name=entry.link_type_api_name,
        object_id=entry.id,
        changed=[],
        removed={"links": 1},
    )
    return (
        f"Deleted link {entry.id} of type '{entry.link_type_api_name}' "
        f'({entry.from_id} "{entry.from_label}" -> {entry.to_id} "{entry.to_label}").'
    )


def make_tools(settings, service: OntologyService) -> list[Tool]:
    """Build the ontology tools, or [] when disabled."""
    if not getattr(settings, "ontology_enabled", True):
        return []

    def ontology_ask(question: str = "") -> str:
        try:
            return render_answer(service.ask(question))
        except OntologyFailure as failure:
            return failure_text(failure)

    def ontology_terms(query: str = "", limit: int = 10) -> str:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 25:
            return (
                "Error: argument out of range: limit must be an integer "
                f"between 1 and 25, got {limit!r}."
            )
        try:
            report = service.terms(query, limit=limit)
            text = render_terms(report)
            if not report.object_types and not report.link_types:
                fallback = _render_vocabulary_fallback(service.store)
                if fallback:
                    text = f"{text}\n{fallback}"
            return text
        except OntologyFailure as failure:
            return failure_text(failure)

    def ontology_types(
        action: str = "",
        api_name: str | None = None,
        display_name: str | None = None,
        description: str | None = None,
        properties: list | None = None,
        confirm: str | None = None,
    ) -> str:
        try:
            return _manage_types(
                service, action, api_name, display_name, description, properties, confirm
            )
        except _InvalidArgument as exc:
            return f"Error: invalid: {exc}"
        except StoreError as exc:
            return _store_failure(exc)

    def ontology_link_types(
        action: str = "",
        api_name: str | None = None,
        source: str | None = None,
        target: str | None = None,
        display_name: str | None = None,
        description: str | None = None,
        cardinality: str | None = None,
        confirm: str | None = None,
    ) -> str:
        try:
            return _manage_link_types(
                service,
                action,
                api_name,
                source,
                target,
                display_name,
                description,
                cardinality,
                confirm,
            )
        except _InvalidArgument as exc:
            return f"Error: invalid: {exc}"
        except StoreError as exc:
            return _store_failure(exc)

    def ontology_objects(
        action: str = "",
        type: str = "",
        object_id: int | None = None,
        object_ids: list | None = None,
        props: dict | None = None,
        query: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        confirm: str | None = None,
    ) -> str:
        try:
            return _manage_objects(
                service,
                action,
                type,
                object_id,
                object_ids,
                props,
                query,
                limit,
                offset,
                confirm,
            )
        except _InvalidArgument as exc:
            return f"Error: invalid: {exc}"
        except StoreError as exc:
            return _store_failure(exc)

    def ontology_links(
        action: str = "",
        type: str | None = None,
        link_id: int | None = None,
        from_id: int | None = None,
        to_id: int | None = None,
        object_id: int | None = None,
        object_ids: list | None = None,
        direction: str | None = None,
        props: dict | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> str:
        try:
            return _manage_links(
                service,
                action,
                type,
                link_id,
                from_id,
                to_id,
                object_id,
                object_ids,
                direction,
                props,
                limit,
                offset,
            )
        except _InvalidArgument as exc:
            return f"Error: invalid: {exc}"
        except StoreError as exc:
            return _store_failure(exc)

    return [
        Tool("ontology_ask", ASK_DESCRIPTION, ASK_SCHEMA, ontology_ask),
        Tool("ontology_terms", TERMS_DESCRIPTION, TERMS_SCHEMA, ontology_terms),
        Tool("ontology_types", TYPES_DESCRIPTION, TYPES_SCHEMA, ontology_types),
        Tool(
            "ontology_link_types",
            LINK_TYPES_DESCRIPTION,
            LINK_TYPES_SCHEMA,
            ontology_link_types,
        ),
        Tool("ontology_objects", OBJECTS_DESCRIPTION, OBJECTS_SCHEMA, ontology_objects),
        Tool("ontology_links", LINKS_DESCRIPTION, LINKS_SCHEMA, ontology_links),
    ]
