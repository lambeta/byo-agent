"""ontology_step events: emitted by the tool, projected by ops, drawn by the map.

The recorded fixture evals/fixtures/trajectories/ontology-run.jsonl holds three
Q&A runs (complete, failed, interrupted) in the shape the ontology tools write;
the live-emission tests replay the SSE fixture captured from the local Auto
Ontology deployment. No network anywhere.
"""

from __future__ import annotations

import json
import shutil
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from ontology_fakes import FakeOntologyClient, load_fixture
from scripted import script, text, tool_call

from byo.app import Agent
from byo.ontology.service import OntologyService
from byo.ops import map as map_ops
from byo.ops import observability
from byo.ops import ontology as ontology_ops
from byo.ops.highlight import cues, final_states
from byo.ops.show_trajectory import render, summary

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "trajectories" / "ontology-run.jsonl"


def write_fixture(settings) -> None:
    settings.trajectories_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURE, settings.trajectories_dir / "2026-11-18.jsonl")


def make_service(sink=None, chat=None) -> OntologyService:
    return OntologyService(
        FakeOntologyClient(chat=load_fixture("ask-buying-groups") if chat is None else chat),
        step_sink=sink,
    )


# ---- emission --------------------------------------------------------


def test_ask_emits_one_ontology_step_event_per_pipeline_event():
    emitted: list[dict] = []
    service = make_service(sink=emitted.append)
    service.ask("How many buying groups are there?")
    phases = [event["phase"] for event in emitted]
    assert phases == ["start", "end", "sql", "start", "end"]
    start, end, sql = emitted[0], emitted[1], emitted[2]
    assert start["node"] == "react_sql_agent"
    assert start["label"] == "Searching the data and writing SQL"
    assert start["question"] == "How many buying groups are there?"
    assert end["thought"] == "Submitting the final query."
    assert isinstance(end["duration_ms"], int) and end["duration_ms"] >= 0
    assert sql["sql"] == "SELECT COUNT(*) AS buying_group_count FROM sales.buyinggroups"
    assert sql["node"] == "react_sql_agent"
    assert emitted[-1]["node"] == "format_and_respond"


def test_ask_without_a_sink_still_answers():
    answer = make_service().ask("How many buying groups are there?")
    assert answer.answer


def test_a_failing_sink_never_loses_the_answer():
    def broken(event):
        raise OSError("disk full")

    answer = make_service(sink=broken).ask("How many buying groups are there?")
    assert answer.answer


def test_agent_records_ontology_steps_inside_the_turn(settings):
    agent = Agent(
        settings,
        adapter=script(
            tool_call("ontology_ask", {"question": "How many buying groups are there?"}),
            text("There are 2 buying groups."),
        ),
        memory=None,
        ontology_service=make_service(),
    )
    agent.respond("how many buying groups?")
    events = agent.trajectory.events
    kinds = [event["type"] for event in events]
    assert "ontology_step" in kinds
    first_step = kinds.index("ontology_step")
    assert kinds.index("tool_start") < first_step < kinds.index("tool")
    steps = [event for event in events if event["type"] == "ontology_step"]
    assert {event["turn_id"] for event in steps} == {agent.trajectory.turn_id}
    # The turn vocabulary test pins the completion types; ontology_step is an
    # additive record like the start markers and must survive redaction intact.
    assert all("question" in event for event in steps)
    agent.close()


def test_agent_records_steps_read_back_from_the_file(settings):
    agent = Agent(
        settings,
        adapter=script(
            tool_call("ontology_ask", {"question": "How many buying groups are there?"}),
            text("There are 2 buying groups."),
        ),
        memory=None,
        ontology_service=make_service(),
    )
    agent.respond("how many buying groups?")
    agent.close()
    events, skipped = observability.read_events(settings.home)
    assert skipped == 0
    steps = [event for event in events if event.get("type") == "ontology_step"]
    assert len(steps) == 5


def test_terms_calls_emit_no_step_events(settings):
    service = OntologyService(
        FakeOntologyClient(
            terms=load_fixture("terms-buying"), search=load_fixture("global-search-buying")
        ),
        step_sink=pytest.fail,
    )
    assert service.terms("buying").terms


# ---- the ops read model ----------------------------------------------


def test_runs_projection_groups_steps_by_qa(settings):
    write_fixture(settings)
    payload = ontology_ops.payload(settings.home, "all")
    runs = payload["runs"]
    assert [run["question"] for run in runs] == [
        "List the buying groups.",
        "Which buying groups were archived last year?",
        "How many buying groups are there?",
    ]
    complete = runs[2]
    assert complete["state"] == "complete"
    assert complete["ok"] is True
    assert complete["turn_id"] == "t_onto000001"
    steps = complete["steps"]
    assert [step["label"] for step in steps] == [
        "Searching the data and writing SQL",
        "Formatting response",
    ]
    assert steps[0]["thought"] == "Submitting the final query."
    assert steps[0]["duration_ms"] == 18500
    assert steps[0]["sql"] == "SELECT COUNT(*) AS buying_group_count FROM sales.buyinggroups"
    assert steps[1]["duration_ms"] == 2200
    assert complete["duration_ms"] == 21000
    failed = runs[1]
    assert failed["state"] == "failed"
    assert failed["ok"] is False
    interrupted = runs[0]
    assert interrupted["state"] == "unfinished"
    assert interrupted["steps"][0]["label"] == "Searching the data and writing SQL"


def test_runs_projection_on_an_empty_home(settings):
    payload = ontology_ops.payload(settings.home, "7d")
    assert payload["runs"] == []
    assert payload["window"] == "7d"


def test_runs_projection_rejects_an_unknown_window(settings):
    with pytest.raises(ValueError):
        ontology_ops.payload(settings.home, "decade")


def test_projection_survives_steps_without_a_tool_call(settings):
    """A hand-truncated file (steps, no tool_start/tool) still projects a run."""
    settings.trajectories_dir.mkdir(parents=True, exist_ok=True)
    events = [
        {
            "type": "ontology_step",
            "turn_id": "t_orphan",
            "phase": "start",
            "node": "react_sql_agent",
            "label": "Searching the data and writing SQL",
            "question": "orphan?",
            "ts": "2026-11-18T10:00:00.000+08:00",
        }
    ]
    (settings.trajectories_dir / "2026-11-18.jsonl").write_text(
        "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8"
    )
    payload = ontology_ops.payload(settings.home, "all")
    assert payload["runs"][0]["question"] == "orphan?"
    assert payload["runs"][0]["state"] == "unfinished"


# ---- renderer compatibility ------------------------------------------


def test_show_trajectory_renders_ontology_steps(settings, capsys):
    write_fixture(settings)
    count = render(FIXTURE)
    assert count == 23
    out = capsys.readouterr().out
    assert "ontology · Searching the data and writing SQL · start" in out
    assert "ontology · Searching the data and writing SQL · done" in out


def test_summary_line_for_each_phase():
    base = {"type": "ontology_step", "node": "react_sql_agent", "label": "Writing SQL"}
    assert summary({**base, "phase": "start"}) == "ontology · Writing SQL · start"
    done = summary({**base, "phase": "end", "duration_ms": 18500})
    assert done == "ontology · Writing SQL · done · 18500 ms"
    sql = summary({**base, "phase": "sql", "sql": "SELECT 1"})
    assert sql.startswith("ontology · SQL submitted · SELECT 1")


def test_observability_steps_ignore_ontology_step_records(settings):
    """Sub-steps belong to the Ontology view; the turn timeline keeps its shape."""
    write_fixture(settings)
    events, _ = observability.read_events(settings.home)
    turns = [observability.build_turn(turn) for turn in observability.group_turns(events)]
    first = turns[0]
    assert [step["kind"] for step in first["steps"]] == ["llm", "tool", "llm"]


# ---- the map ----------------------------------------------------------


def test_map_has_the_ontology_node_beside_tools():
    data = map_ops.graph()
    nodes = {node["id"]: node for node in data["nodes"]}
    ontology = nodes["ontology"]
    tools = nodes["tools"]
    assert ontology["group"] == "harness"
    assert ontology["destination"] == "ontology"
    assert ontology["y"] == tools["y"]
    edges = {edge["id"]: edge for edge in data["edges"]}
    edge = edges["e-tools-ontology"]
    assert edge["source"] == "tools" and edge["target"] == "ontology"
    entry = data["event_map"]["ontology_step"]
    assert entry["nodes"] == ["ontology"]
    assert entry["edges"] == ["e-tools-ontology"]


def test_map_summaries_count_ontology_calls(settings, conn):
    write_fixture(settings)
    payload = map_ops.payload(
        settings.home, conn, settings, "all", memory_enabled=True, tool_count=17
    )
    by_id = {node["id"]: node["summary"] for node in payload["map"]["nodes"]}
    # Two of the fixture's three runs finished; the interrupted one has no tool
    # record, so the measured summary counts the two completed calls.
    assert by_id["ontology"] == "2 calls"


def test_cues_light_ontology_on_step_events():
    events = [
        {"type": "turn_start", "turn_id": "t1", "source": "cli", "ts": "2026-11-18T10:00:00Z"},
        {
            "type": "ontology_step",
            "turn_id": "t1",
            "phase": "start",
            "node": "react_sql_agent",
            "label": "Writing SQL",
            "ts": "2026-11-18T10:00:01Z",
        },
        {
            "type": "ontology_step",
            "turn_id": "t1",
            "phase": "end",
            "node": "react_sql_agent",
            "label": "Writing SQL",
            "duration_ms": 10,
            "ts": "2026-11-18T10:00:02Z",
        },
        {"type": "turn_end", "turn_id": "t1", "reply": "ok", "iterations": 1,
         "ts": "2026-11-18T10:00:03Z"},
    ]
    lit = [cue for cue in cues(events) if "ontology" in cue["states"]]
    assert [cue["states"]["ontology"] for cue in lit] == ["live", "done"]
    assert lit[0]["edges"] == ["e-tools-ontology"]
    assert all("unmapped" not in cue["label"] for cue in cues(events))
    states = final_states(events)
    assert states["ontology"] == "done"


def test_final_states_leave_ontology_idle_when_never_called():
    events = [
        {"type": "turn_start", "turn_id": "t1", "source": "cli", "ts": "2026-11-18T10:00:00Z"},
        {"type": "turn_end", "turn_id": "t1", "reply": "ok", "iterations": 1,
         "ts": "2026-11-18T10:00:01Z"},
    ]
    assert final_states(events)["ontology"] == "idle"


# ---- the dashboard surface -------------------------------------------


@pytest.fixture
def server(settings):
    from byo.ops.dashboard import make_server

    write_fixture(settings)
    agent = Agent(settings, adapter=script(text("hi")), memory=None)
    srv = make_server(settings, agent=agent, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def get(server, path):
    host, port = server.server_address
    with urllib.request.urlopen(f"http://{host}:{port}{path}") as response:
        return response.status, json.loads(response.read())


def test_dashboard_serves_the_ontology_view_payload(server):
    status, payload = get(server, "/api/ontology?window=all")
    assert status == 200
    assert len(payload["runs"]) == 3
    assert payload["runs"][-1]["steps"][0]["sql"].startswith("SELECT COUNT(*)")


def test_dashboard_ontology_rejects_a_bad_window(server):
    host, port = server.server_address
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(f"http://{host}:{port}/api/ontology?window=decade")
    assert excinfo.value.code == 400


def test_shell_links_the_ontology_view():
    static = Path(__file__).resolve().parents[2] / "byo" / "ops" / "static"
    shell = (static / "index.html").read_text(encoding="utf-8")
    assert 'data-view="ontology"' in shell
    assert "/static/js/ontology.js" in shell
    assert shell.index("ontology.js") < shell.index("main.js")
    script = (static / "js" / "ontology.js").read_text(encoding="utf-8")
    assert "ontologyView" in script
    main = (static / "js" / "main.js").read_text(encoding="utf-8")
    assert "/api/ontology" in main
    map_js = (static / "js" / "map.js").read_text(encoding="utf-8")
    assert "#ontology" in map_js
