"""The local ontology pipeline: vocabulary prompt, writer, executor, answer.

A throwaway home holds a small graph (twelve buying groups and one person); a
fake adapter plays the query writer and the summariser, while the Agent's own
adapter is scripted. Nothing here touches the network.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from scripted import script, text, tool_call

from byo.app import Agent
from byo.loop.types import Response, TextBlock, Usage
from byo.ontology.service import (
    MAX_PROMPT_CHARS,
    MAX_VISIBLE_ROWS,
    PHASE_ANSWER,
    PHASE_CYPHER,
    PHASE_EXPLORE,
    OntologyFailure,
    OntologyService,
    build_prompt,
)
from byo.ontology.store import OntologyStore, PropertySpec
from byo.tools import build_registry

QUESTION = "How many buying groups are there?"
CYPHER = "MATCH (b:BuyingGroup) RETURN b.name AS name ORDER BY name"
PROSE = "There are 12 buying groups; the first is BG00."

PERSON_PROPS = (
    PropertySpec("id", "string", required=True, is_key=True, position=0),
    PropertySpec("name", "string", required=True, position=1),
    PropertySpec("email", "string", position=2),
)
BUYING_PROPS = (
    PropertySpec("name", "string", required=True, is_key=True, position=0),
    PropertySpec("region", "string", position=1),
)


class FakeAdapter:
    """One reply per ``complete`` call; records the requests it was given."""

    def __init__(self, replies: list[str | Exception]) -> None:
        self.replies = list(replies)
        self.requests: list = []

    def complete(self, request):
        self.requests.append(request)
        if not self.replies:
            raise AssertionError("the pipeline called the adapter more times than scripted")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Response(
            blocks=(TextBlock(reply),),
            stop_reason="end_turn",
            usage=Usage(input_tokens=10, output_tokens=5),
            model=request.model,
        )


@pytest.fixture
def store(conn) -> OntologyStore:
    store = OntologyStore(conn, clock=lambda: 1_000.0)
    store.create_object_type(
        "Person",
        display_name="Person",
        description="A person",
        properties=PERSON_PROPS,
    )
    store.create_object_type(
        "BuyingGroup",
        display_name="Buying Group",
        description="A group of people",
        properties=BUYING_PROPS,
    )
    store.create_link_type(
        "MEMBER_OF",
        "Person",
        "BuyingGroup",
        display_name="Member of",
        cardinality="one_to_many",
    )
    groups = [
        store.create_object("BuyingGroup", {"name": f"BG{index:02d}", "region": "EU"})
        for index in range(12)
    ]
    person = store.create_object("Person", {"id": "p1", "name": "Ada", "email": "ada@example.com"})
    store.create_link("MEMBER_OF", person.id, groups[0].id)
    return store


def make_service(store: OntologyStore, adapter=None, sink=None) -> OntologyService:
    return OntologyService(
        store=store,
        adapter=adapter,
        model="test-model",
        step_sink=sink,
        clock=lambda: 100.0,
    )


def fenced(query: str) -> str:
    return f"```cypher\n{query}\n```"


# --- the prompt -------------------------------------------------------


def test_build_prompt_names_types_keys_and_link_direction(store):
    prompt = build_prompt(store)
    assert "BuyingGroup" in prompt
    assert '("Buying Group")' in prompt
    assert "name (key)" in prompt
    assert "Person -[MEMBER_OF]-> BuyingGroup" in prompt
    assert "one_to_many" in prompt
    assert len(prompt) <= MAX_PROMPT_CHARS


def test_build_prompt_is_capped():
    types = [
        SimpleNamespace(
            api_name=f"Type{index}",
            display_name=f"Type {index}",
            description="",
            object_count=index,
            properties=[PropertySpec("name", "string", is_key=True)],
        )
        for index in range(400)
    ]
    stub = SimpleNamespace(vocabulary=lambda: SimpleNamespace(types=types, link_types=[]))
    prompt = build_prompt(stub)
    assert len(prompt) <= MAX_PROMPT_CHARS
    assert prompt.endswith("…")


# --- ask --------------------------------------------------------------


def test_ask_runs_the_local_pipeline_and_records_three_phases(store):
    emitted: list[dict] = []
    adapter = FakeAdapter([fenced(CYPHER), PROSE])
    answer = make_service(store, adapter, sink=emitted.append).ask(QUESTION)

    assert answer.cypher == CYPHER
    assert answer.answer == PROSE
    assert [step.label for step in answer.steps] == [
        "Writing Cypher",
        "Exploring the graph",
        "Summarising the answer",
    ]
    assert len(answer.rows) == MAX_VISIBLE_ROWS
    assert answer.row_count == 12
    assert answer.columns == ["name"]
    assert [event["phase"] for event in emitted] == [
        "start",
        "end",
        "cypher",
        "start",
        "end",
        "start",
        "end",
    ]
    assert emitted[2]["cypher"] == CYPHER
    assert emitted[4]["node"] == PHASE_EXPLORE
    assert emitted[4]["thought"] == "12 row(s) across 1 column(s)"
    assert emitted[6]["node"] == PHASE_ANSWER
    assert len(adapter.requests) == 2
    assert "Ontology vocabulary" in adapter.requests[0].messages[0].text()
    assert "BuyingGroup" in adapter.requests[0].messages[0].text()
    assert "stored facts" in adapter.requests[1].system


def test_stripping_a_fence_leaves_the_query(store):
    adapter = FakeAdapter(["Here it is:\n" + fenced(CYPHER), PROSE])
    answer = make_service(store, adapter).ask(QUESTION)
    assert answer.cypher == CYPHER


def test_empty_question_fails_before_any_adapter_call():
    service = make_service(store=None, adapter=None)
    with pytest.raises(OntologyFailure) as excinfo:
        service.ask("   ")
    assert excinfo.value.category == "empty query"


def test_a_missing_adapter_is_an_agent_failure(store):
    with pytest.raises(OntologyFailure) as excinfo:
        make_service(store, adapter=None).ask(QUESTION)
    assert excinfo.value.category == "agent failed"


def test_an_empty_writer_reply_is_an_agent_failure(store):
    with pytest.raises(OntologyFailure) as excinfo:
        make_service(store, FakeAdapter(["   "])).ask(QUESTION)
    assert excinfo.value.category == "agent failed"


def test_a_failing_summariser_falls_back_to_the_table(store):
    class Broken:
        def __init__(self):
            self.calls = 0

        def complete(self, request):
            self.calls += 1
            if self.calls == 1:
                return Response(
                    blocks=(TextBlock(CYPHER),),
                    stop_reason="end_turn",
                    usage=Usage(),
                    model=request.model,
                )
            raise RuntimeError("model down")

    answer = make_service(store, Broken()).ask(QUESTION)
    assert answer.answer.startswith("Returned 12 row(s).")
    assert "| name |" in answer.answer
    assert len(answer.rows) == MAX_VISIBLE_ROWS


def test_an_unknown_type_keeps_the_unknown_type_category(store):
    with pytest.raises(OntologyFailure) as excinfo:
        make_service(store, FakeAdapter(["MATCH (x:Missing) RETURN x"])).ask(QUESTION)
    assert excinfo.value.category == "unknown type"
    assert "unknown type 'Missing'" in excinfo.value.message
    assert "at offset 9" in excinfo.value.message


@pytest.mark.parametrize(
    ("parser_category", "failure_category", "offset"),
    [
        ("syntax", "unsupported query", 4),
        ("unsupported", "unsupported query", 7),
        ("unknown type", "unknown type", 9),
        ("unknown property", "unknown property", 12),
        ("too broad", "too broad", 3),
    ],
)
def test_parser_categories_map_to_their_failure_categories(
    parser_category, failure_category, offset
):
    from byo.ontology.query import QueryError
    from byo.ontology.service import _query_failure

    failure = _query_failure(QueryError(parser_category, "refused", offset))
    assert failure.category == failure_category
    assert failure.message == f"{parser_category}: refused at offset {offset}"


def test_a_parser_refusal_without_an_offset_omits_the_suffix():
    from byo.ontology.query import QueryError
    from byo.ontology.service import _query_failure

    failure = _query_failure(QueryError("too broad", "refused"))
    assert failure.category == "too broad"
    assert failure.message == "too broad: refused"


def test_terms_reads_the_local_vocabulary(store):
    service = make_service(store, adapter=None)
    report = service.terms("buying")
    assert [entry.name for entry in report.object_types] == ["BuyingGroup"]
    assert report.objects_total == 2
    assert report.link_types == []
    links = service.terms("member")
    assert [entry.name for entry in links.link_types] == ["MEMBER_OF"]
    assert links.links_total == 1


def test_terms_matches_property_names_and_rejects_an_empty_query(store):
    service = make_service(store, adapter=None)
    assert [entry.name for entry in service.terms("region").object_types] == ["BuyingGroup"]
    assert service.terms("zzzz").object_types == []
    with pytest.raises(OntologyFailure) as excinfo:
        service.terms("  ")
    assert excinfo.value.category == "empty query"


# --- one turn through the loop ---------------------------------------


def test_ontology_ask_in_a_turn_records_steps_and_a_bounded_table(settings, store):
    adapter = FakeAdapter([fenced(CYPHER), PROSE])
    service = make_service(store, adapter)
    agent = Agent(
        settings,
        adapter=script(
            tool_call("ontology_ask", {"question": QUESTION}),
            text("There are 12 buying groups."),
        ),
        memory=None,
        ontology_service=service,
    )
    result = agent.respond("how many buying groups?")
    assert "12 buying groups" in result.reply
    events = agent.trajectory.events
    kinds = [event["type"] for event in events]
    steps = [event for event in events if event["type"] == "ontology_step"]
    start = kinds.index("tool_start")
    cypher = next(
        index
        for index, event in enumerate(events)
        if event["type"] == "ontology_step" and event.get("phase") == "cypher"
    )
    explore_end = next(
        index
        for index, event in enumerate(events)
        if event["type"] == "ontology_step"
        and event.get("node") == PHASE_EXPLORE
        and event.get("phase") == "end"
    )
    answer_end = next(
        index
        for index, event in enumerate(events)
        if event["type"] == "ontology_step"
        and event.get("node") == PHASE_ANSWER
        and event.get("phase") == "end"
    )
    tool = kinds.index("tool")
    assert start < cypher < explore_end < answer_end < tool
    assert {event["node"] for event in steps if event["phase"] == "start"} == {
        PHASE_CYPHER,
        PHASE_EXPLORE,
        PHASE_ANSWER,
    }
    tool_event = next(event for event in events if event["type"] == "tool")
    assert tool_event["tool"] == "ontology_ask"
    assert tool_event["ok"] is True
    table_lines = [line for line in tool_event["output"].splitlines() if line.startswith("|")]
    assert len(table_lines) - 2 == MAX_VISIBLE_ROWS
    assert "… showing the first 10 row(s)." in tool_event["output"]
    agent.close()


def test_missing_type_advice_reaches_the_tool_output(settings, conn, store):
    adapter = FakeAdapter(["MATCH (x:Missing) RETURN x"])
    registry = build_registry(
        conn,
        settings,
        ontology_service=make_service(store, adapter),
    )
    output = registry.execute("ontology_ask", {"question": "anything?"})
    assert output.startswith("Error: unknown type:")
    assert "unknown type 'Missing'" in output
    assert "at offset" in output
    assert "ontology_terms" in output
