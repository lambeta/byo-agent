"""The ontology tools: config, schema, rendering, failures, registry and turn behaviour.

The tools run the local pipeline: ``ontology_ask`` writes and executes a query
against the store on the throwaway home, and ``ontology_terms`` reads that store's
vocabulary. A fake adapter plays the model; nothing here touches the network.
"""

from __future__ import annotations

import pytest
from scripted import script, text, tool_call

from byo.app import Agent
from byo.config import ConfigError, load_settings
from byo.loop.types import Response, TextBlock, Usage
from byo.ontology.service import MAX_VISIBLE_ROWS, OntologyService
from byo.ontology.store import OntologyStore, PropertySpec
from byo.tools import build_registry, default_ontology_service

QUESTION = "How many buying groups are there?"
CYPHER = "MATCH (b:BuyingGroup) RETURN count(*) AS buying_group_count"
PROSE = "There are 2 buying groups in the graph."


class FakeAdapter:
    """One reply per ``complete`` call; records the requests it was given."""

    def __init__(self, replies):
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


PERSON_PROPS = (
    PropertySpec("id", "string", required=True, is_key=True, position=0),
    PropertySpec("name", "string", required=True, position=1),
)
BUYING_PROPS = (
    PropertySpec("name", "string", required=True, is_key=True, position=0),
    PropertySpec("region", "string", position=1),
)


@pytest.fixture
def store(conn) -> OntologyStore:
    store = OntologyStore(conn, clock=lambda: 1_000.0)
    store.create_object_type(
        "Person", display_name="Person", description="A person", properties=PERSON_PROPS
    )
    store.create_object_type(
        "BuyingGroup",
        display_name="Buying Group",
        description="A group of people",
        properties=BUYING_PROPS,
    )
    store.create_object_type(
        "ArchivedBuyingGroup",
        display_name="Archived Buying Group",
        description="A retired group",
        properties=BUYING_PROPS,
    )
    person = store.create_object("Person", {"id": "p1", "name": "Ada"})
    first = store.create_object("BuyingGroup", {"name": "Alpha", "region": "EU"})
    store.create_object("BuyingGroup", {"name": "Beta", "region": "EU"})
    store.create_object("ArchivedBuyingGroup", {"name": "Old", "region": "EU"})
    store.create_link_type("MEMBER_OF", "Person", "BuyingGroup", display_name="Member of")
    store.create_link("MEMBER_OF", person.id, first.id)
    return store


def service(store: OntologyStore, adapter=None) -> OntologyService:
    return OntologyService(store=store, adapter=adapter, model="test-model")


def ontology_registry(settings, conn, store, adapter=None):
    fake = adapter or FakeAdapter([f"```cypher\n{CYPHER}\n```", PROSE])
    registry = build_registry(conn, settings, ontology_service=service(store, fake))
    return registry, fake


def run_ask(settings, conn, store, args, adapter=None):
    registry, fake = ontology_registry(settings, conn, store, adapter)
    return registry.execute("ontology_ask", args), fake


def run_terms(settings, conn, store, args):
    registry, _ = ontology_registry(settings, conn, store)
    return registry.execute("ontology_terms", args)


# --- configuration -----------------------------------------------------------


def test_ontology_defaults(home):
    settings = load_settings(env={"BYO_MCP_SERVERS": "[]"}, home=home)
    assert settings.ontology_enabled is True


@pytest.mark.parametrize("value", ["false", "0", "no", "off"])
def test_ontology_enabled_falsy(value, home):
    settings = load_settings(
        env={"BYO_MCP_SERVERS": "[]", "BYO_ONTOLOGY_ENABLED": value}, home=home
    )
    assert settings.ontology_enabled is False


def test_ontology_enabled_typo_is_a_config_error(home):
    with pytest.raises(ConfigError):
        load_settings(env={"BYO_MCP_SERVERS": "[]", "BYO_ONTOLOGY_ENABLED": "maybe"}, home=home)


# --- registry contract -------------------------------------------------------


def test_ontology_tools_are_in_the_registry_with_a_clear_contract(settings, conn, store):
    registry, _ = ontology_registry(settings, conn, store)
    assert "ontology_ask" in registry.names()
    assert "ontology_terms" in registry.names()
    schemas = {item["name"]: item for item in registry.schemas()}
    ask = schemas["ontology_ask"]["input_schema"]
    assert ask["required"] == ["question"]
    terms = schemas["ontology_terms"]["input_schema"]
    assert terms["required"] == ["query"]
    assert terms["properties"]["limit"]["maximum"] == 25
    assert terms["properties"]["limit"]["default"] == 10


def test_ontology_tools_absent_when_disabled(settings, conn):
    settings.ontology_enabled = False
    registry = build_registry(conn, settings)
    assert "ontology_ask" not in registry.names()
    assert "ontology_terms" not in registry.names()
    assert registry.execute("ontology_ask", {"question": "q"}) == (
        "Error: unknown tool 'ontology_ask'"
    )


def test_default_service_is_the_local_store(settings, conn):
    local = default_ontology_service(settings, conn)
    report = local.terms("buying")
    assert report.objects_total == 0


# --- ontology_ask ------------------------------------------------------------


def test_ask_runs_the_local_pipeline_and_renders_cypher_answer_and_rows(settings, conn, store):
    output, fake = run_ask(settings, conn, store, {"question": QUESTION})
    assert len(fake.requests) == 2
    assert "BuyingGroup" in fake.requests[0].messages[0].text()
    assert output.startswith(f'Ontology answer for "{QUESTION}" — 3 step(s).')
    assert "1. Writing Cypher — Wrote a read-only query against the local vocabulary." in output
    assert "2. Exploring the graph — 1 row(s) across 1 column(s)" in output
    assert "3. Summarising the answer" in output
    assert f"Cypher:\n{CYPHER}" in output
    assert f"Answer: {PROSE}" in output
    assert "Rows: 1 returned." in output
    assert "| buying_group_count |" in output
    assert "| 2 |" in output


def test_ask_empty_question_is_an_argument_error(settings, conn, store):
    output, fake = run_ask(settings, conn, store, {"question": "  "})
    assert output.startswith("Error: empty query:")
    assert fake.requests == []  # no model call on a bad argument


def test_ask_missing_type_keeps_the_unknown_type_category(settings, conn, store):
    output, _ = run_ask(
        settings,
        conn,
        store,
        {"question": "who?"},
        adapter=FakeAdapter(["MATCH (x:Missing) RETURN x"]),
    )
    assert output.startswith("Error: unknown type:")
    assert "unknown type 'Missing'" in output
    assert "at offset" in output
    assert "ontology_terms" in output


def test_ask_adapter_failure_is_agent_failed(settings, conn, store):
    output, _ = run_ask(
        settings,
        conn,
        store,
        {"question": "q"},
        adapter=FakeAdapter([RuntimeError("model down")]),
    )
    assert output.startswith("Error: agent failed:")
    assert "a narrower or differently worded question may work" in output


def test_ask_without_an_adapter_is_agent_failed(settings, conn, store):
    registry = build_registry(conn, settings, ontology_service=service(store, None))
    output = registry.execute("ontology_ask", {"question": "q"})
    assert output.startswith("Error: agent failed:")
    assert "no model adapter is configured" in output


def test_ask_table_never_shows_more_than_ten_rows(settings, conn, store):
    for index in range(12):
        store.create_object("BuyingGroup", {"name": f"Extra{index}", "region": "EU"})
    query = "MATCH (b:BuyingGroup) RETURN b.name AS name ORDER BY name"
    output, _ = run_ask(
        settings,
        conn,
        store,
        {"question": "list them"},
        adapter=FakeAdapter([query, "There are many groups."]),
    )
    table = [line for line in output.splitlines() if line.startswith("|")]
    assert len(table) - 2 == MAX_VISIBLE_ROWS
    assert "… showing the first 10 row(s)." in output


# --- ontology_terms ----------------------------------------------------------


def test_terms_reads_the_local_vocabulary(settings, conn, store):
    output = run_terms(settings, conn, store, {"query": "buying"})
    assert output.startswith(
        'Ontology vocabulary matching "buying" — 2 of 3 object type(s), 0 of 1 link type(s).'
    )
    assert "1. ArchivedBuyingGroup (label: Archived Buying Group, 1 instance(s))" in output
    assert "2. BuyingGroup (label: Buying Group, 2 instance(s)) — A group of people" in output


def test_terms_match_names_case_insensitively(settings, conn, store):
    output = run_terms(settings, conn, store, {"query": "ARCHIVED"})
    assert "1. ArchivedBuyingGroup" in output
    assert "2. BuyingGroup " not in output


def test_terms_match_link_types(settings, conn, store):
    output = run_terms(settings, conn, store, {"query": "member"})
    assert "Link types:" in output
    assert "1. MEMBER_OF" in output


def test_terms_empty_query_is_an_argument_error(settings, conn, store):
    output = run_terms(settings, conn, store, {"query": ""})
    assert output.startswith("Error: empty query:")


def test_terms_limit_out_of_range_is_an_argument_error(settings, conn, store):
    output = run_terms(settings, conn, store, {"query": "buying", "limit": 99})
    assert output.startswith("Error: argument out of range: limit must be an integer")


def test_terms_no_match_says_so(settings, conn, store):
    output = run_terms(settings, conn, store, {"query": "zzzz"})
    assert "Nothing matched" in output


# --- a turn through the loop -------------------------------------------------


def test_ontology_call_in_a_turn_is_recorded(settings, conn, store):
    agent = Agent(
        settings,
        adapter=script(
            tool_call("ontology_ask", {"question": QUESTION}),
            text("There are 2 buying groups."),
        ),
        memory=None,
        ontology_service=service(store, FakeAdapter([CYPHER, PROSE])),
    )
    result = agent.respond(QUESTION)
    assert "2 buying groups" in result.reply
    events = [event for event in agent.trajectory.events if event["type"] == "tool"]
    assert len(events) == 1
    assert events[0]["tool"] == "ontology_ask"
    assert events[0]["ok"] is True
    assert "buying_group_count" in events[0]["output"]
    steps = [event for event in agent.trajectory.events if event["type"] == "ontology_step"]
    assert len(steps) == 7
    agent.close()
