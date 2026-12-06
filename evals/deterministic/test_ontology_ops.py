"""`ontology_write` steps and the ontology_ask run projection.

The browser's Ontology view groups the recorded steps of one Q&A pipeline. The
management tools also record `phase: "write"` steps; those records must never be
mistaken for the start of a Q&A run or for a pipeline step. The trajectories are
hand-built so the exact event order a turn records is pinned, offline.
"""

from __future__ import annotations

import json

from byo.ops import ontology as ontology_ops

QUESTION = "How many buying groups are there?"
CYPHER = "MATCH (bg:BuyingGroup) RETURN count(bg) AS buying_group_count"
PROSE = "There are 2 buying groups."
TURN = "t_onto000001"


def event(etype: str, at: str, **fields) -> dict:
    """One trajectory record stamped at a second of 2026-11-18 10:00."""
    return {
        "type": etype,
        "turn_id": TURN,
        "ts": f"2026-11-18T10:00:{at}.000+08:00",
        **fields,
    }


def ask_events(*, start: str = "00") -> list[dict]:
    """The seven ontology_step records a complete ask writes, plus its brackets."""
    base = int(start)
    stamps = [f"{base + index:02d}" for index in range(8)]
    return [
        event("tool_start", stamps[0], tool="ontology_ask", args={"question": QUESTION}),
        event(
            "ontology_step",
            stamps[1],
            phase="start",
            node="cypher",
            label="Writing Cypher",
            question=QUESTION,
        ),
        event(
            "ontology_step",
            stamps[2],
            phase="end",
            node="cypher",
            thought="Count the nodes.",
            duration_ms=12,
        ),
        event("ontology_step", stamps[2], phase="cypher", node="cypher", cypher=CYPHER),
        event(
            "ontology_step",
            stamps[3],
            phase="start",
            node="explore",
            label="Exploring the graph",
            question=QUESTION,
        ),
        event(
            "ontology_step",
            stamps[4],
            phase="end",
            node="explore",
            thought="One table.",
            duration_ms=7,
        ),
        event(
            "ontology_step",
            stamps[5],
            phase="start",
            node="answer",
            label="Summarising the answer",
            question=QUESTION,
        ),
        event(
            "ontology_step",
            stamps[6],
            phase="end",
            node="answer",
            thought="Quote the count.",
            duration_ms=9,
        ),
        event("tool", stamps[7], tool="ontology_ask", ok=True, output=PROSE, duration_ms=28000),
    ]


def write_event(at: str, **changes) -> dict:
    fields = {
        "kind": "object_type",
        "action": "create",
        "api_name": "Company",
        "object_id": None,
        "changed": ["api_name", "properties"],
        "removed": None,
    }
    fields.update(changes)
    return event("ontology_step", at, phase="write", **fields)


def test_a_write_inside_an_ask_run_is_not_a_step_and_opens_no_run():
    events = ask_events()
    events.insert(1, write_event("00"))
    runs = ontology_ops.runs(events)
    assert len(runs) == 1
    run = runs[0]
    assert run["started_at"] == events[0]["ts"]
    assert [step["label"] for step in run["steps"]] == [
        "Writing Cypher",
        "Exploring the graph",
        "Summarising the answer",
    ]
    assert run["state"] == "complete"
    assert run["ok"] is True
    assert run["steps"][0]["cypher"] == CYPHER


def test_a_write_after_the_ask_call_opens_no_extra_run():
    """A turn can manage the ontology after its Q&A; the next write is not a run."""
    events = ask_events(start="00")
    events.extend(
        [
            event(
                "tool_start",
                "10",
                tool="ontology_types",
                args={"action": "create", "api_name": "Company"},
            ),
            write_event("10"),
            event(
                "tool",
                "11",
                tool="ontology_types",
                ok=True,
                output="Created object type 'Company'.",
            ),
        ]
    )
    runs = ontology_ops.runs(events)
    assert len(runs) == 1
    run = runs[0]
    assert run["started_at"] == events[0]["ts"]
    assert run["state"] == "complete"
    assert len(run["steps"]) == 3


def test_a_write_without_an_ask_is_not_a_run():
    events = [
        event(
            "tool_start",
            "20",
            tool="ontology_objects",
            args={"action": "create", "type": "BuyingGroup"},
        ),
        write_event("20", kind="object", api_name="BuyingGroup", object_id=3, changed=["name"]),
        event("tool", "21", tool="ontology_objects", ok=True, output="Created object 3."),
    ]
    assert ontology_ops.runs(events) == []


def test_the_projection_reads_writes_from_a_recorded_file(settings):
    settings.trajectories_dir.mkdir(parents=True, exist_ok=True)
    events = ask_events()
    events.insert(1, write_event("00"))
    (settings.trajectories_dir / "2026-11-18.jsonl").write_text(
        "".join(json.dumps(item) + "\n" for item in events), encoding="utf-8"
    )
    payload = ontology_ops.payload(settings.home, "all")
    assert payload["skipped_lines"] == 0
    assert len(payload["runs"]) == 1
    assert payload["runs"][0]["question"] == QUESTION


def test_a_refused_cypher_record_keeps_its_error_on_the_step():
    events = ask_events()
    events[3] = event(
        "ontology_step",
        "02",
        phase="cypher",
        node="cypher",
        ok=False,
        cypher="MATCH (x:Missing) RETURN x",
        error={
            "category": "unsupported query",
            "message": "unknown type 'Missing' at offset 9",
        },
    )
    run = ontology_ops.runs(events)[0]
    step = next(item for item in run["steps"] if item["node"] == "cypher")
    assert step["ok"] is False
    assert step["error"] == {
        "category": "unsupported query",
        "message": "unknown type 'Missing' at offset 9",
    }
    assert step["cypher"] == "MATCH (x:Missing) RETURN x"


def test_a_successful_step_keeps_its_old_shape():
    run = ontology_ops.runs(ask_events())[0]
    assert set(run["steps"][0]) == {"node", "label", "thought", "duration_ms", "cypher"}
