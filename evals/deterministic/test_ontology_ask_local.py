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
    MAX_SUMMARISER_TOKENS,
    MAX_VISIBLE_ROWS,
    MAX_WRITER_TOKENS,
    PHASE_ANSWER,
    PHASE_CYPHER,
    PHASE_EXPLORE,
    TRUNCATION_ERROR,
    TRUNCATION_HINT,
    WRITER_SYSTEM,
    OntologyFailure,
    OntologyService,
    _extract_query,
    build_prompt,
)
from byo.ontology.store import OntologyStore, PropertySpec
from byo.tools import build_registry

QUESTION = "How many buying groups are there?"
CYPHER = "MATCH (b:BuyingGroup) RETURN b.name AS name ORDER BY name"
PROSE = "There are 12 buying groups; the first is BG00."
BAD_PROPERTY = "MATCH (b:BuyingGroup) RETURN b.nam AS name"
BAD_TYPE = "MATCH (b:Missing) RETURN b.name"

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


TRUNCATED_FENCE = "```cypher\n```"


class StopReasonAdapter:
    """Each scripted turn is ``(reply_text, stop_reason)``; records requests.

    A real reasoning model can return a fence-only body with
    ``finish_reason="length"`` (mapped to ``max_tokens``), which is exactly the
    case the writer must not mistake for an empty reply.
    """

    def __init__(self, turns: list[tuple[str, str]]) -> None:
        self.turns = list(turns)
        self.requests: list = []

    def complete(self, request):
        self.requests.append(request)
        if not self.turns:
            raise AssertionError("the pipeline called the adapter more times than scripted")
        reply, stop_reason = self.turns.pop(0)
        return Response(
            blocks=(TextBlock(reply),),
            stop_reason=stop_reason,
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
    assert (
        '- api_name: BuyingGroup — label: "Buying Group" — 12 object(s); '
        "properties: name (key), region"
    ) in prompt
    assert (
        '- api_name: Person — label: "Person" — 1 object(s); '
        "properties: id (key), name (required), email"
    ) in prompt
    # The old ambiguous shape made the quoted display label look like the type.
    assert '("Buying Group")' not in prompt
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


@pytest.mark.parametrize(
    "reply",
    [
        f"```cypher {CYPHER}```",  # one-line fence
        f"```\n{CYPHER}\n```",  # fence without a language tag
        f"```CYPHER\n{CYPHER}\n```",  # language tag is case-insensitive
        f"```cypher\r\n{CYPHER}\r\n```",  # CRLF line endings
        f"Cypher: {CYPHER}",  # label prefix
        f"Cypher:\n{CYPHER}",  # label on its own line
        f"```\n{CYPHER}",  # unterminated fence still yields the query
    ],
)
def test_extract_query_accepts_the_reply_shapes(reply):
    assert _extract_query(reply) == CYPHER


def test_extract_query_drops_english_and_chinese_preamble():
    assert _extract_query("Here is the query:\n" + CYPHER) == CYPHER
    assert _extract_query("好的，这是查询：\n" + CYPHER) == CYPHER
    assert _extract_query("我先说明一下：\n" + fenced(CYPHER)) == CYPHER


def test_extract_query_strips_bom_and_surrounding_whitespace():
    assert _extract_query("\ufeff  \n```cypher\n" + CYPHER + "\n```  \n") == CYPHER


def test_extract_query_does_not_cut_string_literals():
    query = "MATCH (p:Person) WHERE p.name = 'MATCH (x) RETURN' RETURN p.name"
    assert _extract_query("Cypher:\n" + query) == query


def test_ask_accepts_a_single_line_cypher_fence(store):
    adapter = FakeAdapter([f"```cypher {CYPHER}```", PROSE])
    answer = make_service(store, adapter).ask(QUESTION)
    assert answer.cypher == CYPHER
    assert len(adapter.requests) == 2


def test_a_refused_first_query_is_repaired_once(store):
    emitted: list[dict] = []
    adapter = FakeAdapter([BAD_PROPERTY, CYPHER, PROSE])
    answer = make_service(store, adapter, sink=emitted.append).ask(QUESTION)

    assert answer.cypher == CYPHER
    assert len(adapter.requests) == 3
    repair = adapter.requests[1].messages[0].text()
    assert QUESTION in repair
    assert BAD_PROPERTY in repair
    assert "unknown property" in repair
    assert "at offset" in repair
    cypher_event = next(event for event in emitted if event["phase"] == "cypher")
    assert cypher_event["cypher"] == CYPHER
    assert "ok" not in cypher_event


def test_a_display_label_type_is_repaired_with_the_api_name(store):
    store.create_object_type(
        "Rooms",
        display_name="Room",
        properties=(PropertySpec("RoomId", "string", required=True, is_key=True),),
    )
    store.create_object("Rooms", {"RoomId": "R1"})
    store.create_object("Rooms", {"RoomId": "R2"})
    label_query = "MATCH (r:Room) RETURN COUNT(DISTINCT r) AS rooms"
    api_query = "MATCH (r:Rooms) RETURN COUNT(DISTINCT r) AS rooms"
    adapter = FakeAdapter([label_query, api_query, PROSE])

    answer = make_service(store, adapter).ask("How many rooms are there?")

    assert answer.cypher == api_query
    assert answer.row_count == 1
    assert answer.rows == [{"rooms": 2}]
    repair = adapter.requests[1].messages[0].text()
    assert label_query in repair
    assert "Did you mean the declared api_name 'Rooms'?" in repair
    assert "'Room' is a display label, not an api_name" in repair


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
    adapter = FakeAdapter(["   ", ""])
    with pytest.raises(OntologyFailure) as excinfo:
        make_service(store, adapter).ask(QUESTION)
    assert excinfo.value.category == "agent failed"
    assert len(adapter.requests) == 2
    assert "after one repair attempt" in excinfo.value.message


def test_an_empty_writer_reply_is_repaired_once(store):
    emitted: list[dict] = []
    adapter = FakeAdapter(["", CYPHER, PROSE])
    answer = make_service(store, adapter, sink=emitted.append).ask(QUESTION)

    assert answer.cypher == CYPHER
    assert answer.answer == PROSE
    assert len(adapter.requests) == 3
    repair = adapter.requests[1].messages[0].text()
    assert QUESTION in repair
    assert "no query" in repair or "empty" in repair or "没有" in repair
    assert "Previous reply:" not in repair
    assert adapter.requests[0].max_tokens >= 1024
    cypher_event = next(event for event in emitted if event["phase"] == "cypher")
    assert cypher_event["cypher"] == CYPHER
    assert "ok" not in cypher_event


def test_an_empty_writer_reply_twice_fails_with_both_attempts(store):
    emitted: list[dict] = []
    adapter = FakeAdapter(["", "   "])
    with pytest.raises(OntologyFailure) as excinfo:
        make_service(store, adapter, sink=emitted.append).ask(QUESTION)

    failure = excinfo.value
    assert failure.category == "agent failed"
    assert failure.message.startswith(
        "after one repair attempt (first: the model returned no query; "
        "retry: the model returned no query);"
    )
    assert "both attempts" in failure.message
    assert len(adapter.requests) == 2

    end = next(
        event
        for event in emitted
        if event["phase"] == "end" and event["node"] == PHASE_CYPHER
    )
    assert end["thought"].startswith("Query refused:")
    refusal = next(event for event in emitted if event["phase"] == "cypher")
    assert refusal["ok"] is False
    assert refusal["cypher"] == ""
    assert refusal["error"]["category"] == "agent failed"
    assert refusal["error"]["message"].startswith("after one repair attempt")


@pytest.mark.parametrize(
    ("replies", "category", "query"),
    [
        (["", BAD_PROPERTY], "unknown property", BAD_PROPERTY),
        ([BAD_PROPERTY, ""], "unknown property", ""),
    ],
)
def test_a_mixed_empty_and_refused_repair_keeps_the_parser_category(
    store, replies, category, query
):
    adapter = FakeAdapter(replies)
    with pytest.raises(OntologyFailure) as excinfo:
        make_service(store, adapter).ask(QUESTION)

    failure = excinfo.value
    assert failure.category == category
    assert failure.message.startswith("after one repair attempt (first: ")
    assert failure.query == query
    assert len(adapter.requests) == 2


def test_writer_and_summariser_have_different_token_budgets(store):
    adapter = FakeAdapter([CYPHER, PROSE])
    make_service(store, adapter).ask(QUESTION)

    writer, summariser = adapter.requests
    assert writer.max_tokens == MAX_WRITER_TOKENS == 8192
    assert summariser.max_tokens == MAX_SUMMARISER_TOKENS == 512


def test_writer_prompt_asks_for_the_requested_fields():
    # A question that names an id, label or properties should project those
    # properties rather than returning the node and losing the requested fields.
    assert "RETURN those properties" in WRITER_SYSTEM
    assert "`RETURN e.EquipmentId, e.EquipmentType`" in WRITER_SYSTEM
    assert "return a whole node only when the question asks for the object itself" in (
        WRITER_SYSTEM
    )
    # The one-MATCH and read-only rules stay in place.
    assert "exactly one MATCH clause" in WRITER_SYSTEM
    assert "Never write CREATE, MERGE, DELETE" in WRITER_SYSTEM


def test_a_truncated_writer_reply_is_retried_with_a_short_ask(store):
    """``finish_reason=length`` must not be reported or repaired as an empty reply."""
    emitted: list[dict] = []
    adapter = StopReasonAdapter(
        [(TRUNCATED_FENCE, "max_tokens"), (CYPHER, "end_turn"), (PROSE, "end_turn")]
    )
    answer = make_service(store, adapter, sink=emitted.append).ask(QUESTION)

    assert answer.cypher == CYPHER
    assert answer.row_count == 12
    writer_calls = [request for request in adapter.requests if request.system == WRITER_SYSTEM]
    assert len(writer_calls) == 2  # one retry, not an endless loop
    retry = writer_calls[1]
    assert retry.max_tokens == MAX_WRITER_TOKENS == 8192
    message = retry.messages[0].text()
    assert TRUNCATION_HINT in message
    assert TRUNCATION_ERROR in message
    assert "ran out of output tokens while thinking" in message
    assert "no alternative" in message
    # The partial fence was never compiled, so the step event carries the retry.
    cypher_event = next(event for event in emitted if event["phase"] == "cypher")
    assert cypher_event["cypher"] == CYPHER
    assert "ok" not in cypher_event


def test_two_truncated_writer_replies_fail_on_the_token_budget(store):
    adapter = StopReasonAdapter(
        [(TRUNCATED_FENCE, "max_tokens"), (TRUNCATED_FENCE, "length")]
    )
    with pytest.raises(OntologyFailure) as excinfo:
        make_service(store, adapter).ask(QUESTION)

    failure = excinfo.value
    assert failure.category == "agent failed"
    assert "output tokens" in failure.message
    assert "returned no query" not in failure.message
    assert len(adapter.requests) == 2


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


def test_a_query_refused_twice_names_both_errors_and_the_attempted_text(store):
    emitted: list[dict] = []
    adapter = FakeAdapter([BAD_PROPERTY, BAD_TYPE])
    with pytest.raises(OntologyFailure) as excinfo:
        make_service(store, adapter, sink=emitted.append).ask(QUESTION)

    failure = excinfo.value
    assert failure.category == "unknown type"
    assert failure.message.startswith("after one repair attempt (first: ")
    assert "unknown property" in failure.message
    assert "unknown type 'Missing'" in failure.message
    assert failure.query == BAD_TYPE
    assert len(adapter.requests) == 2

    end = next(
        event
        for event in emitted
        if event["phase"] == "end" and event["node"] == PHASE_CYPHER
    )
    assert end["thought"].startswith("Query refused:")
    assert "Wrote a read-only query" not in end["thought"]
    refusal = next(event for event in emitted if event["phase"] == "cypher")
    assert emitted.index(end) < emitted.index(refusal)
    assert refusal["ok"] is False
    assert refusal["cypher"] == BAD_TYPE
    assert refusal["error"]["category"] == "unknown type"
    assert refusal["error"]["message"].startswith("after one repair attempt (first: ")
    assert "unknown property" in refusal["error"]["message"]
    assert "unknown type 'Missing'" in refusal["error"]["message"]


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


def test_a_twice_refused_query_reaches_the_tool_output(settings, conn, store):
    adapter = FakeAdapter([BAD_PROPERTY, BAD_TYPE])
    registry = build_registry(
        conn,
        settings,
        ontology_service=make_service(store, adapter),
    )
    output = registry.execute("ontology_ask", {"question": "anything?"})
    assert output.startswith("Error: unknown type:")
    assert "after one repair attempt (first: " in output
    assert "unknown property" in output
    assert "unknown type 'Missing'" in output
    assert "at offset" in output
    assert "ontology_terms" in output
