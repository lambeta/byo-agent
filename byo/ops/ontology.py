"""The Ontology view's read model: each Q&A's reasoning pipeline, from the record.

Mechanism: read the trajectory, find ontology_ask calls bracketed by their
tool_start/tool records, and gather the ontology_step events written between
them into ordered pipeline steps (start/end pairs with the node's thought and
duration, plus the Cypher it ran). Nothing is cached and nothing is written:
the recorded trajectory stays the only source.

Rejected alternative: projecting from the tool's text output. The output is
prose for the model; parsing it back would drift from the wording and lose the
per-step timing the events already carry.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from byo.ops.observability import _preview, read_events

WINDOWS = ("today", "7d", "all")
ASK_TOOL = "ontology_ask"
OUTPUT_PREVIEW = 400


def _moment(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _elapsed_ms(started: Any, ended: Any) -> int | None:
    start, end = _moment(started), _moment(ended)
    if start is None or end is None:
        return None
    return max(0, int((end - start).total_seconds() * 1000))


def _new_run(turn_id: str, at: Any) -> dict[str, Any]:
    return {
        "turn_id": turn_id,
        "question": "",
        "started_at": at,
        "ended_at": None,
        "state": "unfinished",
        "ok": None,
        "duration_ms": None,
        "output": "",
        "steps": [],
    }


def _apply_step(run: dict[str, Any], event: dict[str, Any]) -> None:
    phase = event.get("phase")
    node = str(event.get("node") or "unknown")
    if not run["question"]:
        run["question"] = str(event.get("question") or "")
    if phase == "start":
        run["steps"].append(
            {
                "node": node,
                "label": str(event.get("label") or node),
                "thought": "",
                "duration_ms": None,
                "cypher": "",
            }
        )
        return
    step = next(
        (item for item in reversed(run["steps"]) if item["node"] == node),
        None,
    )
    if phase == "end":
        if step is None:
            step = {
                "node": node,
                "label": str(event.get("label") or node),
                "thought": "",
                "duration_ms": None,
                "cypher": "",
            }
            run["steps"].append(step)
        step["thought"] = str(event.get("thought") or "")
        duration = event.get("duration_ms")
        step["duration_ms"] = duration if isinstance(duration, (int, float)) else None
    elif phase == "cypher":
        cypher = str(event.get("cypher") or "")
        if step is not None:
            step["cypher"] = cypher
            _apply_refusal(step, event)
        else:
            step = {
                "node": node,
                "label": node,
                "thought": "",
                "duration_ms": None,
                "cypher": cypher,
            }
            _apply_refusal(step, event)
            run["steps"].append(step)


def _apply_refusal(step: dict[str, Any], event: dict[str, Any]) -> None:
    """Carry a refused query's category and message onto its step.

    The success path keeps exactly its old shape; only an ``ok: false`` record
    adds the two fields, so a reader can tell a submitted query from a refused one.
    """
    if event.get("ok") is not False:
        return
    step["ok"] = False
    error = event.get("error")
    if isinstance(error, dict):
        step["error"] = {
            "category": str(error.get("category") or ""),
            "message": str(error.get("message") or ""),
        }


def runs(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Q&A runs in recorded order, newest last; interrupted runs stay open-ended."""
    ordered: list[dict[str, Any]] = []
    open_by_turn: dict[str, dict[str, Any]] = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        turn_id = str(event.get("turn_id") or "")
        if kind == "tool_start" and event.get("tool") == ASK_TOOL:
            run = _new_run(turn_id, event.get("ts"))
            open_by_turn[turn_id] = run
            ordered.append(run)
        elif kind == "ontology_step":
            if event.get("phase") == "write" and turn_id not in open_by_turn:
                continue
            run = open_by_turn.get(turn_id)
            if run is None:
                run = _new_run(turn_id, event.get("ts"))
                open_by_turn[turn_id] = run
                ordered.append(run)
            _apply_step(run, event)
        elif kind == "tool" and event.get("tool") == ASK_TOOL:
            run = open_by_turn.pop(turn_id, None)
            if run is None:
                continue
            run["ended_at"] = event.get("ts")
            run["ok"] = event.get("ok") is not False
            run["state"] = "complete" if run["ok"] else "failed"
            run["output"] = _preview(event.get("output", ""), OUTPUT_PREVIEW)
            args = event.get("args") or {}
            if not run["question"] and isinstance(args, dict):
                run["question"] = str(args.get("question") or "")
            duration = event.get("duration_ms")
            run["duration_ms"] = (
                duration
                if isinstance(duration, (int, float))
                else _elapsed_ms(run["started_at"], run["ended_at"])
            )
    return list(reversed(ordered))


def payload(home: Path, window: str = "7d") -> dict[str, Any]:
    if window not in WINDOWS:
        raise ValueError("window must be today, 7d or all")
    events, skipped = read_events(home, window)
    return {
        "window": window,
        "runs": runs(events),
        "skipped_lines": skipped,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


# -- the browser read model ------------------------------------------------
#
# The dashboard's Types and Instances tabs read the local store directly. The
# connection is opened read-only (``mode=ro``) so a projection can never create
# or upgrade the database, and a missing database or schema answers an empty
# payload instead of an error.

_PAGE_SIZE = 50
_MAX_PAGE_SIZE = 200
_MAX_LINKS = 10_000


def _database(home: Path) -> sqlite3.Connection | None:
    """The store database, read-only; None when the home has no ontology tables yet."""
    path = Path(home) / "state.db"
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:  # pragma: no cover - an unreadable file is an empty browser
        return None
    conn.row_factory = sqlite3.Row
    return conn


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _rows(conn: sqlite3.Connection, sql: str, params: list[Any] | None = None) -> list[Any]:
    try:
        return conn.execute(sql, params or []).fetchall()
    except sqlite3.OperationalError:  # a database from before the ontology tables existed
        return []


def _scalar(conn: sqlite3.Connection, sql: str, params: list[Any] | None = None) -> int:
    rows = _rows(conn, sql, params)
    return int(rows[0][0]) if rows else 0


def _key_names(conn: sqlite3.Connection) -> dict[int, list[str]]:
    keyed: dict[int, list[str]] = {}
    sql = (
        "SELECT type_id, name FROM ontology_properties WHERE is_key = 1 "
        "ORDER BY type_id, position, name"
    )
    for row in _rows(conn, sql):
        keyed.setdefault(int(row[0]), []).append(str(row[1]))
    return keyed


def _label(props: dict, key_names: list[str]) -> str:
    for name in key_names:
        value = props.get(name)
        if value is not None:
            return str(value)
    return ""


def _json_props(raw: Any) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _type_rows(conn: sqlite3.Connection) -> list[Any]:
    return _rows(
        conn,
        "SELECT id, api_name, display_name, description FROM ontology_object_types "
        "ORDER BY api_name COLLATE NOCASE",
    )


def _type_properties(conn: sqlite3.Connection) -> dict[int, list[dict]]:
    properties: dict[int, list[dict]] = {}
    sql = (
        "SELECT type_id, name, value_type, required, is_key FROM ontology_properties "
        "ORDER BY type_id, position, name"
    )
    for row in _rows(conn, sql):
        properties.setdefault(int(row[0]), []).append(
            {
                "name": str(row[1]),
                "value_type": str(row[2]),
                "required": bool(row[3]),
                "is_key": bool(row[4]),
            }
        )
    return properties


def _object_counts(conn: sqlite3.Connection) -> dict[int, int]:
    counts: dict[int, int] = {}
    for row in _rows(conn, "SELECT type_id, COUNT(*) FROM ontology_objects GROUP BY type_id"):
        counts[int(row[0])] = int(row[1])
    return counts


def _link_type_rows(conn: sqlite3.Connection) -> list[Any]:
    return _rows(
        conn,
        "SELECT id, api_name, source_type_id, target_type_id, cardinality "
        "FROM ontology_link_types ORDER BY api_name COLLATE NOCASE",
    )


def _link_entries(conn: sqlite3.Connection, type_id: int, others: dict[int, str]) -> list[dict]:
    entries: list[dict] = []
    for row in _link_type_rows(conn):
        source, target = int(row[2]), int(row[3])
        if source == type_id:
            entries.append(
                {
                    "api_name": str(row[1]),
                    "direction": "out",
                    "other": others.get(target, ""),
                    "cardinality": str(row[4]),
                }
            )
        elif target == type_id:
            entries.append(
                {
                    "api_name": str(row[1]),
                    "direction": "in",
                    "other": others.get(source, ""),
                    "cardinality": str(row[4]),
                }
            )
    return entries


def types_payload(home: Path) -> dict[str, Any]:
    """Every object type with its properties and the link types touching it."""
    conn = _database(home)
    if conn is None:
        return {"types": [], "generated_at": _now()}
    try:
        types = _type_rows(conn)
        properties = _type_properties(conn)
        counts = _object_counts(conn)
        others = {int(row[0]): str(row[1]) for row in types}
        payload: list[dict[str, Any]] = [
            {
                "api_name": str(row[1]),
                "display_name": str(row[2]),
                "description": str(row[3]),
                "object_count": counts.get(int(row[0]), 0),
                "properties": properties.get(int(row[0]), []),
                "link_types": _link_entries(conn, int(row[0]), others),
            }
            for row in types
        ]
        return {"types": payload, "generated_at": _now()}
    finally:
        conn.close()


def type_payload(home: Path, api_name: str) -> dict[str, Any] | None:
    """One type, its first page of objects and the count per touching link type."""
    conn = _database(home)
    if conn is None:
        return None
    try:
        rows = _rows(
            conn,
            "SELECT id, api_name, display_name, description FROM ontology_object_types "
            "WHERE api_name = ? COLLATE NOCASE",
            [str(api_name)],
        )
        if not rows:
            return None
        type_row = rows[0]
        type_id = int(type_row[0])
        page_items, total = _object_page(conn, type_id=type_id, page=1, page_size=50, query="")
        items = [
            {key: item[key] for key in ("id", "label", "props", "updated_at")}
            for item in page_items
        ]
        links: list[dict[str, Any]] = []
        for row in _link_type_rows(conn):
            source, target = int(row[2]), int(row[3])
            if type_id not in (source, target):
                continue
            other = target if source == type_id else source
            count = _scalar(
                conn, "SELECT COUNT(*) FROM ontology_links WHERE link_type_id = ?", [int(row[0])]
            )
            links.append(
                {
                    "api_name": str(row[1]),
                    "direction": "out" if source == type_id else "in",
                    "other": str(
                        _rows(
                            conn,
                            "SELECT api_name FROM ontology_object_types WHERE id = ?",
                            [other],
                        )[0][0]
                    ),
                    "cardinality": str(row[4]),
                    "count": count,
                }
            )
        return {
            "type": {
                "api_name": str(type_row[1]),
                "display_name": str(type_row[2]),
                "description": str(type_row[3]),
                "object_count": total,
                "properties": _type_properties(conn).get(type_id, []),
            },
            "objects": {"items": items, "total": total},
            "links": links,
        }
    finally:
        conn.close()


def _object_page(
    conn: sqlite3.Connection,
    *,
    type_id: int | None,
    page: int,
    page_size: int,
    query: str,
) -> tuple[list[dict[str, Any]], int]:
    page = max(1, int(page))
    page_size = max(1, min(_MAX_PAGE_SIZE, int(page_size)))
    where: list[str] = []
    params: list[Any] = []
    if type_id is not None:
        where.append("o.type_id = ?")
        params.append(type_id)
    if query:
        where.append("o.props LIKE ? ESCAPE '\\'")
        params.append(_like(query))
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = _scalar(conn, "SELECT COUNT(*) FROM ontology_objects o" + clause, params)
    sql = (
        "SELECT o.id, o.type_id, o.props, o.updated_at, t.api_name "
        "FROM ontology_objects o JOIN ontology_object_types t ON t.id = o.type_id"
        + clause
        + " ORDER BY o.id LIMIT ? OFFSET ?"
    )
    rows = _rows(conn, sql, [*params, page_size, (page - 1) * page_size])
    keyed = _key_names(conn)
    items = [
        {
            "id": int(row[0]),
            "type": str(row[4]),
            "label": _label(_json_props(row[2]), keyed.get(int(row[1]), [])),
            "props": _json_props(row[2]),
            "updated_at": float(row[3]),
        }
        for row in rows
    ]
    return items, total


def objects_payload(
    home: Path,
    type: str | None = None,
    page: int = 1,
    page_size: int = _PAGE_SIZE,
    q: str = "",
) -> dict[str, Any]:
    """One page of objects, optionally filtered by type and a case-insensitive query."""
    conn = _database(home)
    if conn is None:
        return {
            "items": [],
            "page": max(1, int(page)),
            "page_size": max(1, min(_MAX_PAGE_SIZE, int(page_size))),
            "total": 0,
            "generated_at": _now(),
        }
    try:
        type_id: int | None = None
        if type and str(type).strip():
            rows = _rows(
                conn,
                "SELECT id FROM ontology_object_types WHERE api_name = ? COLLATE NOCASE",
                [str(type).strip()],
            )
            if not rows:
                return {
                    "items": [],
                    "page": max(1, int(page)),
                    "page_size": max(1, min(_MAX_PAGE_SIZE, int(page_size))),
                    "total": 0,
                    "generated_at": _now(),
                }
            type_id = int(rows[0][0])
        items, total = _object_page(
            conn,
            type_id=type_id,
            page=page,
            page_size=page_size,
            query=str(q or "").strip(),
        )
        return {
            "items": items,
            "page": max(1, int(page)),
            "page_size": max(1, min(_MAX_PAGE_SIZE, int(page_size))),
            "total": total,
            "generated_at": _now(),
        }
    finally:
        conn.close()


def _other_object(conn: sqlite3.Connection, object_id: int, keyed: dict[int, list[str]]) -> dict:
    rows = _rows(
        conn,
        "SELECT o.id, o.type_id, o.props, t.api_name FROM ontology_objects o "
        "JOIN ontology_object_types t ON t.id = o.type_id WHERE o.id = ?",
        [object_id],
    )
    if not rows:
        return {"id": object_id, "type": "", "label": ""}
    row = rows[0]
    return {
        "id": int(row[0]),
        "type": str(row[3]),
        "label": _label(_json_props(row[2]), keyed.get(int(row[1]), [])),
    }


def object_payload(home: Path, object_id: int) -> dict[str, Any] | None:
    """One object with every link touching it, each from this object's side."""
    conn = _database(home)
    if conn is None:
        return None
    try:
        rows = _rows(
            conn,
            "SELECT o.id, o.type_id, o.props, o.created_at, o.updated_at, t.api_name "
            "FROM ontology_objects o JOIN ontology_object_types t ON t.id = o.type_id "
            "WHERE o.id = ?",
            [int(object_id)],
        )
        if not rows:
            return None
        row = rows[0]
        keyed = _key_names(conn)
        props = _json_props(row[2])
        links: list[dict[str, Any]] = []
        sql = (
            "SELECT l.id, lt.api_name, l.from_object_id, l.to_object_id "
            "FROM ontology_links l JOIN ontology_link_types lt ON lt.id = l.link_type_id "
            "WHERE l.from_object_id = ? OR l.to_object_id = ? ORDER BY l.id LIMIT ?"
        )
        for link in _rows(conn, sql, [int(object_id), int(object_id), _MAX_LINKS]):
            outgoing = int(link[2]) == int(object_id)
            other = _other_object(conn, int(link[3] if outgoing else link[2]), keyed)
            links.append(
                {
                    "link_id": int(link[0]),
                    "api_name": str(link[1]),
                    "direction": "out" if outgoing else "in",
                    "other": other,
                }
            )
        return {
            "object": {
                "id": int(row[0]),
                "type": str(row[5]),
                "label": _label(props, keyed.get(int(row[1]), [])),
                "props": props,
                "created_at": float(row[3]),
                "updated_at": float(row[4]),
            },
            "links": links,
        }
    finally:
        conn.close()
