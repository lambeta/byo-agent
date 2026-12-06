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
from byo.tools.ontology import LINKS_SCHEMA, OBJECTS_SCHEMA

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


HOSPITAL_PROPS = (
    PropertySpec("HospitalId", "number", required=True, is_key=True, position=0),
    PropertySpec("HospitalName", "string", required=True, position=1),
)
DEPARTMENT_PROPS = (
    PropertySpec("DepartmentId", "number", required=True, is_key=True, position=0),
    PropertySpec("DepartmentName", "string", required=True, position=1),
    PropertySpec("Floor", "number", position=2),
)
ROOM_PROPS = (
    PropertySpec("RoomId", "number", required=True, is_key=True, position=0),
    PropertySpec("RoomNumber", "string", required=True, position=1),
)
PATIENT_PROPS = (
    PropertySpec("PatientId", "number", required=True, is_key=True, position=0),
    PropertySpec("PatientName", "string", required=True, position=1),
)
DEPARTMENT_NAMES = (
    "Intensive Care Unit",
    "Emergency",
    "Surgical Services",
    "Cardiology",
    "Oncology",
)


@pytest.fixture
def hospital_store(conn) -> OntologyStore:
    """A small Lamna-shaped graph, so batch output is easy to predict by id."""
    local = OntologyStore(conn, clock=lambda: 1_000.0)
    local.create_object_type("Hospitals", display_name="Hospital", properties=HOSPITAL_PROPS)
    local.create_object_type("Departments", display_name="Department", properties=DEPARTMENT_PROPS)
    local.create_object_type("Rooms", display_name="Room", properties=ROOM_PROPS)
    local.create_object_type("Patients", display_name="Patient", properties=PATIENT_PROPS)
    seattle = local.create_object("Hospitals", {"HospitalId": 1, "HospitalName": "Seattle"})
    local.create_object("Hospitals", {"HospitalId": 2, "HospitalName": "Bellevue"})
    for index, name in enumerate(DEPARTMENT_NAMES, start=1):
        local.create_object(
            "Departments",
            {"DepartmentId": index, "DepartmentName": name, "Floor": index},
        )
    local.create_object("Rooms", {"RoomId": 1, "RoomNumber": "101"})
    local.create_object("Rooms", {"RoomId": 2, "RoomNumber": "102"})
    local.create_object("Patients", {"PatientId": 1, "PatientName": "Alice"})
    local.create_object("Patients", {"PatientId": 2, "PatientName": "Bob"})
    local.create_link_type("inHospital", "Departments", "Hospitals", cardinality="many_to_one")
    local.create_link_type("inDepartment", "Rooms", "Departments", cardinality="many_to_one")
    local.create_link_type("admittedTo", "Patients", "Rooms", cardinality="many_to_one")
    local.create_link_type("adjacentTo", "Departments", "Departments", cardinality="many_to_many")
    departments = local.list_objects("Departments", limit=200)[0]
    for department in departments:
        local.create_link("inHospital", department.id, seattle.id)
    local.create_link("adjacentTo", departments[0].id, departments[1].id)
    rooms = local.list_objects("Rooms", limit=200)[0]
    patients = local.list_objects("Patients", limit=200)[0]
    local.create_link("admittedTo", patients[0].id, rooms[0].id)
    return local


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


def run_objects(settings, conn, store, args):
    registry, _ = ontology_registry(settings, conn, store)
    return registry.execute("ontology_objects", args)


def run_links(settings, conn, store, args):
    registry, _ = ontology_registry(settings, conn, store)
    return registry.execute("ontology_links", args)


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
        adapter=FakeAdapter(["MATCH (x:Missing) RETURN x", "MATCH (x:Missing) RETURN x"]),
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


# --- fallback efficiency: lists, vocabulary, batches -------------------------


def test_department_list_shows_a_properties_preview(settings, conn, hospital_store):
    output = run_objects(settings, conn, hospital_store, {"action": "list", "type": "Departments"})
    assert output.startswith("Objects of type 'Departments' — 5 total")
    assert "| properties |" in output
    assert "Surgical Services, 3" in output
    assert "Intensive Care Unit, 1" in output


def test_object_list_without_a_non_key_property_shows_a_dash(settings, conn):
    local = OntologyStore(conn, clock=lambda: 1_000.0)
    local.create_object_type(
        "Tags",
        properties=(PropertySpec("name", "string", required=True, is_key=True, position=0),),
    )
    local.create_object("Tags", {"name": "alpha"})
    output = run_objects(settings, conn, local, {"action": "list", "type": "Tags"})
    assert "| — |" in output


def test_terms_no_match_lists_the_declared_vocabulary(settings, conn, hospital_store):
    output = run_terms(settings, conn, hospital_store, {"query": "病人"})
    assert "Nothing matched" in output
    assert "Declared vocabulary (use these api_names exactly):" in output
    assert "Object types:" in output
    assert "\n- Patients" in output
    assert "\n- Departments" in output
    assert "Link types (source -[api_name]-> target):" in output
    assert "\n- admittedTo:" in output


def test_terms_fallback_caps_the_vocabulary(settings, conn):
    local = OntologyStore(conn, clock=lambda: 1_000.0)
    for index in range(27):
        local.create_object_type(
            f"Type{index:02d}",
            properties=(PropertySpec("id", "number", required=True, is_key=True, position=0),),
        )
    output = run_terms(settings, conn, local, {"query": "no-such-name"})
    assert "Nothing matched" in output
    assert "… and 2 more object type(s)." in output


def test_objects_get_accepts_a_batch_of_five_departments(settings, conn, hospital_store):
    output = run_objects(
        settings,
        conn,
        hospital_store,
        {"action": "get", "type": "Departments", "object_ids": [3, 4, 5, 6, 7]},
    )
    assert output.count("of type Departments") == 5
    assert output.count("\n\n") == 4
    assert "Object 5 of type Departments" in output
    assert "Surgical Services" in output


def test_objects_get_batch_checks_every_object_type(settings, conn, hospital_store):
    output = run_objects(
        settings,
        conn,
        hospital_store,
        {"action": "get", "type": "Departments", "object_ids": [3, 8]},
    )
    assert output.startswith("Error: invalid:")
    assert "not a 'Departments'" in output


def test_objects_get_accepts_the_maximum_batch(settings, conn, hospital_store):
    output = run_objects(
        settings,
        conn,
        hospital_store,
        {"action": "get", "type": "Departments", "object_ids": [5] * 25},
    )
    assert output.count("of type Departments") == 1


def test_links_list_merges_object_ids_and_deduplicates(settings, conn, hospital_store):
    output = run_links(
        settings, conn, hospital_store, {"action": "list", "object_ids": [3, 4, 5, 6, 7]}
    )
    assert "Links — 6 total, showing 6 row(s) from offset 0." in output
    assert output.count("| inHospital |") == 5
    assert output.count("| adjacentTo |") == 1


def test_links_list_object_ids_still_filters_by_type(settings, conn, hospital_store):
    output = run_links(
        settings,
        conn,
        hospital_store,
        {"action": "list", "type": "inHospital", "object_ids": [3, 4, 5]},
    )
    assert "Links — 3 total" in output
    assert output.count("| inHospital |") == 3


def test_links_list_accepts_the_maximum_batch(settings, conn, hospital_store):
    output = run_links(settings, conn, hospital_store, {"action": "list", "object_ids": [5] * 25})
    assert "Links — 1 total, showing 1 row(s) from offset 0." in output


def test_batch_object_ids_fields_are_in_the_schemas(settings, conn, hospital_store):
    registry, _ = ontology_registry(settings, conn, hospital_store)
    schemas = {item["name"]: item["input_schema"] for item in registry.schemas()}
    for schema in (schemas["ontology_objects"], schemas["ontology_links"]):
        assert schema["additionalProperties"] is False
        field = schema["properties"]["object_ids"]
        assert field["type"] == "array"
        assert field["items"] == {"type": "integer", "minimum": 1}
        assert field["minItems"] == 1
        assert field["maxItems"] == 25
    assert OBJECTS_SCHEMA["properties"]["object_ids"]["maxItems"] == 25
    assert LINKS_SCHEMA["properties"]["object_ids"]["maxItems"] == 25


@pytest.mark.parametrize(
    "args",
    [
        {"action": "get", "type": "Departments", "object_ids": []},
        {"action": "get", "type": "Departments", "object_ids": list(range(1, 27))},
        {"action": "get", "type": "Departments", "object_ids": [0]},
        {"action": "get", "type": "Departments", "object_ids": [3.5]},
        {"action": "get", "type": "Departments", "object_ids": [True]},
        {"action": "get", "type": "Departments", "object_ids": ["3"]},
        {"action": "get", "type": "Departments", "object_id": 3, "object_ids": [4]},
    ],
)
def test_objects_get_rejects_bad_object_ids(settings, conn, hospital_store, args):
    output = run_objects(settings, conn, hospital_store, args)
    assert output.startswith("Error: invalid:")


@pytest.mark.parametrize(
    "args",
    [
        {"action": "list", "object_ids": []},
        {"action": "list", "object_ids": list(range(1, 27))},
        {"action": "list", "object_id": 3, "object_ids": [4]},
        {"action": "list", "type": "inHospital", "object_ids": [0]},
    ],
)
def test_links_list_rejects_bad_object_ids(settings, conn, hospital_store, args):
    output = run_links(settings, conn, hospital_store, args)
    assert output.startswith("Error: invalid:")


def test_object_ids_are_only_for_get_or_list(settings, conn, hospital_store):
    created = run_objects(
        settings,
        conn,
        hospital_store,
        {
            "action": "create",
            "type": "Departments",
            "object_ids": [3],
            "props": {"DepartmentId": 9, "DepartmentName": "New", "Floor": 1},
        },
    )
    assert created.startswith("Error: invalid:")
    assert "object_ids" in created
    deleted = run_objects(
        settings,
        conn,
        hospital_store,
        {"action": "delete", "type": "Departments", "object_ids": [3]},
    )
    assert deleted.startswith("Error: invalid:")
    assert "object_ids" in deleted
    linked = run_links(
        settings,
        conn,
        hospital_store,
        {"action": "create", "type": "inHospital", "object_ids": [3]},
    )
    assert linked.startswith("Error: invalid:")
    assert "object_ids" in linked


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
