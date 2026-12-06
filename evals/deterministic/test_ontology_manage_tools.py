"""The four management tools: CRUD through ToolRegistry.execute and write events.

A throwaway home holds a small graph and a service whose step sink collects every
event; the tools are called exactly as the model calls them, so the schemas, the
confirm checks, the store errors and the ontology_write records are all exercised
end to end. No network and no model.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from byo.ontology.service import OntologyService
from byo.ontology.store import OntologyStore, PropertySpec
from byo.tools.ontology import make_tools
from byo.tools.registry import ToolRegistry

WRITE_KEYS = {
    "phase",
    "kind",
    "action",
    "api_name",
    "object_id",
    "changed",
    "removed",
}


@pytest.fixture
def store(conn):
    return OntologyStore(conn)


@pytest.fixture
def harness(settings, store):
    store.create_object_type(
        "Person",
        display_name="Person",
        properties=(
            PropertySpec("name", "string", required=True, is_key=True),
            PropertySpec("age", "number"),
        ),
    )
    store.create_object_type(
        "BuyingGroup",
        properties=(PropertySpec("name", "string", required=True, is_key=True),),
    )
    person = store.create_object("Person", {"name": "Ada", "age": 36})
    group = store.create_object("BuyingGroup", {"name": "Alpha"})
    store.create_link_type("MEMBER_OF", "BuyingGroup", "Person", cardinality="many_to_many")
    store.create_link("MEMBER_OF", group.id, person.id)

    events: list[dict] = []
    service = OntologyService(store)
    service.set_step_sink(events.append)
    registry = ToolRegistry()
    for tool in make_tools(settings, service):
        registry.register(tool)
    return SimpleNamespace(
        registry=registry,
        service=service,
        store=store,
        events=events,
        person=person,
        group=group,
    )


def writes(events: list[dict]) -> list[dict]:
    return [event for event in events if event.get("phase") == "write"]


def test_the_registry_exposes_the_six_ontology_tools(harness):
    assert harness.registry.names() == [
        "ontology_ask",
        "ontology_terms",
        "ontology_types",
        "ontology_link_types",
        "ontology_objects",
        "ontology_links",
    ]


# --- ontology_types ---------------------------------------------------------


def test_object_type_create_get_list_update_delete(harness):
    registry = harness.registry
    created = registry.execute(
        "ontology_types",
        {
            "action": "create",
            "api_name": "Company",
            "display_name": "Company",
            "properties": [
                {"name": "name", "value_type": "string", "is_key": True},
            ],
        },
    )
    assert created.startswith("Created object type 'Company'")

    detail = registry.execute("ontology_types", {"action": "get", "api_name": "Company"})
    assert "Object type Company" in detail
    assert "| name | string | False | True | 0 |" in detail

    listing = registry.execute("ontology_types", {"action": "list"})
    assert "Company" in listing
    assert "key: name" in listing

    updated = registry.execute(
        "ontology_types", {"action": "update", "api_name": "Company", "display_name": "Company"}
    )
    assert updated == "Updated object type 'Company'; changed: display_name."

    refused = registry.execute("ontology_types", {"action": "delete", "api_name": "Company"})
    assert refused.startswith("Error: invalid:")
    assert "needs confirm 'Company'" in refused
    assert registry.execute("ontology_types", {"action": "get", "api_name": "Company"})

    deleted = registry.execute(
        "ontology_types", {"action": "delete", "api_name": "Company", "confirm": "Company"}
    )
    assert deleted.startswith("Deleted object type 'Company'")
    missing = registry.execute("ontology_types", {"action": "get", "api_name": "Company"})
    assert missing.startswith("Error: not found:")


def test_duplicate_object_type_create_is_a_conflict(harness):
    output = harness.registry.execute("ontology_types", {"action": "create", "api_name": "Person"})
    assert output.startswith("Error: conflict:")
    assert "'Person'" in output


def test_object_type_update_without_a_field_is_invalid(harness):
    output = harness.registry.execute("ontology_types", {"action": "update", "api_name": "Person"})
    assert output.startswith("Error: invalid:")
    assert "needs at least one of" in output


# --- ontology_link_types ----------------------------------------------------


def test_link_type_create_get_list_update_delete(harness):
    registry = harness.registry
    created = registry.execute(
        "ontology_link_types",
        {
            "action": "create",
            "api_name": "WORKS_AT",
            "source": "Person",
            "target": "BuyingGroup",
            "cardinality": "many_to_one",
        },
    )
    assert created == "Created link type 'WORKS_AT' (Person -> BuyingGroup, many_to_one)."

    detail = registry.execute("ontology_link_types", {"action": "get", "api_name": "WORKS_AT"})
    assert "endpoints: Person -> BuyingGroup" in detail
    assert "cardinality: many_to_one" in detail

    listing = registry.execute("ontology_link_types", {"action": "list"})
    assert "WORKS_AT" in listing
    assert "MEMBER_OF" in listing

    updated = registry.execute(
        "ontology_link_types",
        {"action": "update", "api_name": "WORKS_AT", "cardinality": "many_to_many"},
    )
    assert updated == "Updated link type 'WORKS_AT'; changed: cardinality."

    refused = registry.execute("ontology_link_types", {"action": "delete", "api_name": "WORKS_AT"})
    assert refused.startswith("Error: invalid:")
    assert "needs confirm 'WORKS_AT'" in refused
    assert registry.execute("ontology_link_types", {"action": "get", "api_name": "WORKS_AT"})

    deleted = registry.execute(
        "ontology_link_types",
        {"action": "delete", "api_name": "WORKS_AT", "confirm": "WORKS_AT"},
    )
    assert deleted.startswith("Deleted link type 'WORKS_AT'")


def test_link_type_create_needs_declared_endpoints(harness):
    output = harness.registry.execute(
        "ontology_link_types",
        {
            "action": "create",
            "api_name": "MANAGES",
            "source": "Person",
            "target": "Missing",
        },
    )
    assert output.startswith("Error: not found:")
    assert "Missing" in output


def test_link_type_duplicate_create_is_a_conflict(harness):
    output = harness.registry.execute(
        "ontology_link_types",
        {
            "action": "create",
            "api_name": "MEMBER_OF",
            "source": "BuyingGroup",
            "target": "Person",
        },
    )
    assert output.startswith("Error: conflict:")


# --- ontology_objects -------------------------------------------------------


def test_object_create_get_search_list_update_delete(harness):
    registry = harness.registry
    created = registry.execute(
        "ontology_objects",
        {"action": "create", "type": "Person", "props": {"name": "Grace", "age": 41}},
    )
    assert created.startswith("Created object")
    assert 'key label "Grace"' in created

    duplicate = registry.execute(
        "ontology_objects",
        {"action": "create", "type": "Person", "props": {"name": "Grace", "age": 41}},
    )
    assert duplicate.startswith("Error: conflict:")

    listing = registry.execute("ontology_objects", {"action": "list", "type": "Person"})
    assert "2 total" in listing
    assert "Ada" in listing
    assert "Grace" in listing

    found = registry.execute(
        "ontology_objects", {"action": "search", "type": "Person", "query": "gra"}
    )
    assert "1 total" in found
    assert "Grace" in found

    object_id = harness.store.list_objects("Person", query="Grace")[0][0].id
    detail = registry.execute(
        "ontology_objects", {"action": "get", "type": "Person", "object_id": object_id}
    )
    assert f"Object {object_id} of type Person" in detail
    assert "- name: Grace" in detail
    assert "MEMBER_OF" not in detail  # Grace has no links

    updated = registry.execute(
        "ontology_objects",
        {
            "action": "update",
            "type": "Person",
            "object_id": object_id,
            "props": {"age": 42},
        },
    )
    assert updated == f"Updated object {object_id} of type 'Person'; changed: age."

    refused = registry.execute(
        "ontology_objects", {"action": "delete", "type": "Person", "object_id": object_id}
    )
    assert refused.startswith("Error: invalid:")
    assert "needs confirm 'Grace'" in refused
    assert registry.execute(
        "ontology_objects", {"action": "get", "type": "Person", "object_id": object_id}
    )

    deleted = registry.execute(
        "ontology_objects",
        {
            "action": "delete",
            "type": "Person",
            "object_id": object_id,
            "confirm": "Grace",
        },
    )
    assert deleted.startswith(f"Deleted object {object_id}")
    missing = registry.execute(
        "ontology_objects", {"action": "get", "type": "Person", "object_id": object_id}
    )
    assert missing.startswith("Error: not found:")


def test_object_get_with_the_wrong_type_is_invalid(harness):
    output = harness.registry.execute(
        "ontology_objects",
        {"action": "get", "type": "Person", "object_id": harness.group.id},
    )
    assert output.startswith("Error: invalid:")
    assert "not a 'Person'" in output


def test_object_list_rejects_a_props_map_and_an_out_of_range_limit(harness):
    props = harness.registry.execute(
        "ontology_objects",
        {"action": "list", "type": "Person", "props": {"name": "Ada"}},
    )
    assert props.startswith("Error: invalid:")
    assert "does not take props" in props
    limit = harness.registry.execute(
        "ontology_objects", {"action": "list", "type": "Person", "limit": 201}
    )
    assert limit == "Error: invalid: limit must be at most 200, got 201"


# --- ontology_links ---------------------------------------------------------


def test_link_list_create_and_delete_without_confirm(harness):
    registry = harness.registry
    listed = registry.execute("ontology_links", {"action": "list", "object_id": harness.person.id})
    assert "1 total" in listed
    assert "MEMBER_OF" in listed

    beta = harness.store.create_object("BuyingGroup", {"name": "Beta"})
    created = registry.execute(
        "ontology_links",
        {
            "action": "create",
            "type": "MEMBER_OF",
            "from_id": beta.id,
            "to_id": harness.person.id,
        },
    )
    assert created.startswith("Created link ")
    assert "MEMBER_OF" in created

    duplicate = registry.execute(
        "ontology_links",
        {"action": "create", "type": "MEMBER_OF", "from_id": beta.id, "to_id": harness.person.id},
    )
    assert duplicate.startswith("Error: conflict:")

    links, total = harness.store.list_links(type_api_name="MEMBER_OF")
    assert total == 2
    link = links[-1]

    deleted = registry.execute("ontology_links", {"action": "delete", "link_id": link.id})
    assert deleted.startswith(f"Deleted link {link.id}")
    assert harness.store.list_links(type_api_name="MEMBER_OF")[1] == 1
    duplicate = registry.execute("ontology_links", {"action": "delete", "link_id": link.id})
    assert duplicate.startswith("Error: not found:")


def test_link_list_needs_type_or_object_id(harness):
    output = harness.registry.execute("ontology_links", {"action": "list"})
    assert output.startswith("Error: invalid:")
    assert "needs type or object_id" in output


def test_link_direction_filters_the_list(harness):
    registry = harness.registry
    out = registry.execute(
        "ontology_links",
        {"action": "list", "object_id": harness.person.id, "direction": "out"},
    )
    assert "No links matched." in out
    into = registry.execute(
        "ontology_links",
        {"action": "list", "object_id": harness.person.id, "direction": "in"},
    )
    assert "MEMBER_OF" in into


# --- ontology_write ---------------------------------------------------------


def test_each_mutation_emits_exactly_one_write_with_the_declared_keys(harness):
    registry = harness.registry
    events = harness.events
    registry.execute(
        "ontology_types",
        {
            "action": "create",
            "api_name": "Company",
            "properties": [
                {"name": "name", "value_type": "string", "is_key": True},
                {"name": "website", "value_type": "string"},
            ],
        },
    )
    registry.execute(
        "ontology_types", {"action": "update", "api_name": "Company", "display_name": "Company"}
    )
    registry.execute(
        "ontology_link_types",
        {
            "action": "create",
            "api_name": "WORKS_AT",
            "source": "Company",
            "target": "Person",
        },
    )
    registry.execute(
        "ontology_link_types",
        {"action": "update", "api_name": "WORKS_AT", "cardinality": "one_to_many"},
    )
    registry.execute(
        "ontology_objects",
        {"action": "create", "type": "Company", "props": {"name": "Acme"}},
    )
    company = harness.store.list_objects("Company")[0][0]
    registry.execute(
        "ontology_objects",
        {
            "action": "update",
            "type": "Company",
            "object_id": company.id,
            "props": {"website": "https://acme.example"},
        },
    )
    registry.execute(
        "ontology_links",
        {
            "action": "create",
            "type": "WORKS_AT",
            "from_id": company.id,
            "to_id": harness.person.id,
        },
    )
    link = harness.store.list_links(type_api_name="WORKS_AT")[0][0]
    registry.execute("ontology_links", {"action": "delete", "link_id": link.id})
    registry.execute(
        "ontology_objects",
        {"action": "delete", "type": "Company", "object_id": company.id, "confirm": "Acme"},
    )
    registry.execute(
        "ontology_link_types",
        {"action": "delete", "api_name": "WORKS_AT", "confirm": "WORKS_AT"},
    )
    registry.execute(
        "ontology_types",
        {"action": "delete", "api_name": "Company", "confirm": "Company"},
    )

    emitted = writes(events)
    assert len(emitted) == 11
    assert all(set(event) == WRITE_KEYS for event in emitted)
    assert [event["phase"] for event in emitted] == ["write"] * 11
    assert [event["kind"] for event in emitted] == [
        "object_type",
        "object_type",
        "link_type",
        "link_type",
        "object",
        "object",
        "link",
        "link",
        "object",
        "link_type",
        "object_type",
    ]
    assert [event["action"] for event in emitted] == [
        "create",
        "update",
        "create",
        "update",
        "create",
        "update",
        "create",
        "delete",
        "delete",
        "delete",
        "delete",
    ]
    assert emitted[0]["changed"] == ["api_name", "properties"]
    assert emitted[1]["changed"] == ["display_name"]
    assert emitted[2]["changed"] == ["api_name", "source", "target", "cardinality"]
    assert emitted[3]["changed"] == ["cardinality"]
    assert emitted[4]["api_name"] == "Company"
    assert emitted[4]["object_id"] == company.id
    assert emitted[4]["changed"] == ["name"]
    assert emitted[5]["changed"] == ["website"]
    assert emitted[6]["api_name"] == "WORKS_AT"
    assert emitted[6]["object_id"] == link.id
    assert emitted[6]["changed"] == ["from_id", "to_id"]
    assert emitted[7]["removed"] == {"links": 1}
    assert emitted[8]["removed"] == {"links": 0}
    assert emitted[9]["removed"] == {"links": 0}
    assert emitted[10]["removed"] == {
        "properties": 2,
        "objects": 0,
        "links": 0,
        "link_types": 0,
    }
    assert all(event["removed"] is None for event in emitted[:7])


def test_failed_mutations_emit_no_write(harness):
    registry = harness.registry
    before = len(writes(harness.events))
    assert registry.execute(
        "ontology_types", {"action": "create", "api_name": "Person"}
    ).startswith("Error: conflict:")
    assert registry.execute(
        "ontology_types", {"action": "delete", "api_name": "Person"}
    ).startswith("Error: invalid:")
    assert registry.execute(
        "ontology_objects",
        {"action": "create", "type": "Person", "props": {"age": 1}},
    ).startswith("Error: invalid:")
    assert len(writes(harness.events)) == before
