"""The Ontology view's read model: each Q&A's reasoning pipeline, from the record.

Mechanism: read the trajectory, find ontology_ask calls bracketed by their
tool_start/tool records, and gather the ontology_step events written between
them into ordered pipeline steps (start/end pairs with the node's thought and
duration, plus the SQL it submitted). Nothing is cached and nothing is written:
the recorded trajectory stays the only source.

Rejected alternative: projecting from the tool's text output. The output is
prose for the model; parsing it back would drift from the wording and lose the
per-step timing the events already carry.
"""

from __future__ import annotations

from datetime import datetime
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
                "sql": "",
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
                "sql": "",
            }
            run["steps"].append(step)
        step["thought"] = str(event.get("thought") or "")
        duration = event.get("duration_ms")
        step["duration_ms"] = duration if isinstance(duration, (int, float)) else None
    elif phase == "sql":
        sql = str(event.get("sql") or "")
        if step is not None:
            step["sql"] = sql
        else:
            run["steps"].append(
                {"node": node, "label": node, "thought": "", "duration_ms": None, "sql": sql}
            )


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
