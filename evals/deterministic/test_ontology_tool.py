"""The ontology tools: config, schema, rendering, failures, registry and turn behaviour.

The intent is the approved plan (BYA-3, piece 1): ontology_ask and ontology_terms
call the local Auto Ontology REST API, default on, honestly reporting a service
that is down. Fixtures are real responses recorded from the deployment.
"""

from __future__ import annotations

import pytest
from ontology_fakes import FakeOntologyClient, load_fixture
from scripted import script, text, tool_call

from byo.app import Agent
from byo.config import ConfigError, load_settings
from byo.ontology.client import OntologyUnavailable
from byo.ontology.service import OntologyService
from byo.tools import build_registry


def ontology_registry(settings, conn, client=None):
    client = client or FakeOntologyClient(
        chat=load_fixture("ask-buying-groups"),
        terms=load_fixture("terms-buying"),
        search=load_fixture("global-search-buying"),
    )
    registry = build_registry(conn, settings, ontology_service=OntologyService(client))
    return registry, client


def run_ask(settings, conn, args, **kwargs):
    registry, client = ontology_registry(settings, conn, **kwargs)
    return registry.execute("ontology_ask", args), client


def run_terms(settings, conn, args, **kwargs):
    registry, client = ontology_registry(settings, conn, **kwargs)
    return registry.execute("ontology_terms", args), client


# --- configuration -----------------------------------------------------------


def test_ontology_defaults(home):
    settings = load_settings(env={"BYO_MCP_SERVERS": "[]"}, home=home)
    assert settings.ontology_enabled is True
    assert settings.ontology_base_url == "http://localhost:3001"
    assert settings.ontology_timeout_seconds == 300


@pytest.mark.parametrize("value", ["false", "0", "no", "off"])
def test_ontology_enabled_falsy(value, home):
    settings = load_settings(
        env={"BYO_MCP_SERVERS": "[]", "BYO_ONTOLOGY_ENABLED": value}, home=home
    )
    assert settings.ontology_enabled is False


def test_ontology_enabled_typo_is_a_config_error(home):
    with pytest.raises(ConfigError):
        load_settings(env={"BYO_MCP_SERVERS": "[]", "BYO_ONTOLOGY_ENABLED": "maybe"}, home=home)


def test_ontology_timeout_clamped_and_base_url_read(home):
    settings = load_settings(
        env={
            "BYO_ONTOLOGY_TIMEOUT_S": "99999",
            "BYO_ONTOLOGY_BASE_URL": "http://localhost:9999/",
        },
        home=home,
    )
    assert settings.ontology_timeout_seconds == 900
    assert settings.ontology_base_url == "http://localhost:9999/"


# --- registry contract -------------------------------------------------------


def test_ontology_tools_are_in_the_registry_with_a_clear_contract(settings, conn):
    registry, _ = ontology_registry(settings, conn)
    assert "ontology_ask" in registry.names()
    assert "ontology_terms" in registry.names()
    schemas = {item["name"]: item for item in registry.schemas()}
    ask = schemas["ontology_ask"]["input_schema"]
    assert ask["required"] == ["question"]
    terms = schemas["ontology_terms"]["input_schema"]
    assert terms["required"] == ["query"]
    assert terms["properties"]["limit"]["maximum"] == 25


def test_ontology_tools_absent_when_disabled(settings, conn):
    settings.ontology_enabled = False
    registry = build_registry(conn, settings)
    assert "ontology_ask" not in registry.names()
    assert "ontology_terms" not in registry.names()
    assert registry.execute("ontology_ask", {"question": "q"}) == (
        "Error: unknown tool 'ontology_ask'"
    )


# --- ontology_ask ------------------------------------------------------------


def test_ask_renders_steps_sql_answer_and_rows(settings, conn):
    output, client = run_ask(
        settings, conn, {"question": "How many buying groups are there?"}
    )
    assert client.chat_bodies == [{"question": "How many buying groups are there?"}]
    assert output.startswith(
        'Ontology answer for "How many buying groups are there?" — 2 reasoning step(s).'
    )
    assert "1. Searching the data and writing SQL — Submitting the final query." in output
    assert "2. Formatting response" in output
    assert "SELECT COUNT(*) AS buying_group_count FROM sales.buyinggroups" in output
    assert "Answer: There are 2 buying groups in the sales.buyinggroups table" in output
    assert "Rows: 1 returned." in output
    assert "{'buying_group_count': 2}" in output


def test_ask_empty_question_is_an_argument_error(settings, conn):
    output, client = run_ask(settings, conn, {"question": "  "})
    assert output.startswith("Error: empty query:")
    assert client.chat_bodies == []  # no network call on a bad argument


def test_ask_service_unavailable_is_honest_text(settings, conn):
    client = FakeOntologyClient(chat=OntologyUnavailable("connection refused"))
    output, _ = run_ask(settings, conn, {"question": "q"}, client=client)
    assert output.startswith("Error: service unavailable: connection refused")
    assert "Do not call this tool again this turn" in output


def test_ask_agent_error_event_is_reported(settings, conn):
    client = FakeOntologyClient(chat=[{"type": "error", "message": "Agent failed: boom"}])
    output, _ = run_ask(settings, conn, {"question": "q"}, client=client)
    assert output.startswith("Error: agent failed: Agent failed: boom")


def test_ask_stream_without_result_is_no_answer(settings, conn):
    client = FakeOntologyClient(
        chat=[{"type": "step", "phase": "start", "node": "react_sql_agent"}]
    )
    output, _ = run_ask(settings, conn, {"question": "q"}, client=client)
    assert output.startswith("Error: no answer:")


# --- ontology_terms ----------------------------------------------------------


def test_terms_renders_terms_and_related_objects(settings, conn):
    output, client = run_terms(settings, conn, {"query": "buying"})
    assert client.term_params == [{"query": "buying", "limit": 10}]
    assert output.startswith('Ontology terms matching "buying" — ')
    assert "1. Archived Buying Group (schema: sales)" in output
    assert "Related columns and tables:" in output
    assert "[Column]" in output


def test_terms_empty_query_is_an_argument_error(settings, conn):
    output, client = run_terms(settings, conn, {"query": ""})
    assert output.startswith("Error: empty query:")
    assert client.term_params == []


def test_terms_limit_out_of_range_is_an_argument_error(settings, conn):
    output, _ = run_terms(settings, conn, {"query": "buying", "limit": 99})
    assert output.startswith("Error: argument out of range: limit must be an integer")


def test_terms_service_unavailable_is_honest_text(settings, conn):
    client = FakeOntologyClient(terms=OntologyUnavailable("timed out"))
    output, _ = run_terms(settings, conn, {"query": "buying"}, client=client)
    assert output.startswith("Error: service unavailable: timed out")


def test_terms_no_match_says_so(settings, conn):
    client = FakeOntologyClient(terms={"terms": [], "total": 0}, search={"data": []})
    output, _ = run_terms(settings, conn, {"query": "zzzz"}, client=client)
    assert "Nothing matched" in output


# --- a turn through the loop -------------------------------------------------


def test_ontology_call_in_a_turn_is_recorded(settings):
    client = FakeOntologyClient(chat=load_fixture("ask-buying-groups"))
    agent = Agent(
        settings,
        adapter=script(
            tool_call("ontology_ask", {"question": "How many buying groups are there?"}),
            text("There are 2 buying groups."),
        ),
        memory=None,
        ontology_service=OntologyService(client),
    )
    result = agent.respond("How many buying groups are there?")
    assert "2 buying groups" in result.reply
    events = [event for event in agent.trajectory.events if event["type"] == "tool"]
    assert len(events) == 1
    assert events[0]["tool"] == "ontology_ask"
    assert events[0]["ok"] is True
    assert "buying_group_count" in events[0]["output"]
    agent.close()
