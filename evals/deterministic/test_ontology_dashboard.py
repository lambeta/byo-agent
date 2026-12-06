"""The ontology browser: payload shapes, seed round-trips and the GET-only routes.

The payload builders read the store database read-only; the routes serve them
behind ``/api/ontology``. Everything here is local: no network, no model.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from datetime import datetime

import pytest
from scripted import script, text

from byo.app import Agent
from byo.ontology.store import OntologyStore, PropertySpec
from byo.ops import ontology as ontology_ops
from byo.ops.dashboard import make_server

TYPE_KEYS = {
    "api_name",
    "display_name",
    "description",
    "object_count",
    "properties",
    "link_types",
}
OBJECT_KEYS = {"id", "type", "label", "props", "updated_at"}
OBJECT_DETAIL_KEYS = {"id", "type", "label", "props", "created_at", "updated_at"}
LINK_KEYS = {"link_id", "api_name", "direction", "other"}


def seed(conn) -> OntologyStore:
    store = OntologyStore(conn)
    store.create_object_type(
        "Person",
        display_name="Person",
        description="people",
        properties=(
            PropertySpec("id", "string", required=True, is_key=True),
            PropertySpec("name", "string"),
        ),
    )
    store.create_object_type(
        "Company",
        display_name="Company",
        properties=(PropertySpec("id", "string", is_key=True),),
    )
    store.create_link_type("WORKS_AT", "Person", "Company", cardinality="many_to_one")
    store.create_link_type("ADVISES", "Company", "Person", cardinality="one_to_many")
    person = store.create_object("Person", {"id": "p1", "name": "Ada"})
    other = store.create_object("Person", {"id": "p2", "name": "Grace"})
    company = store.create_object("Company", {"id": "acme"})
    store.create_link("WORKS_AT", person.id, company.id)
    store.create_link("ADVISES", company.id, other.id)
    return store


@pytest.fixture
def ontology(conn):
    return seed(conn)


@pytest.fixture
def server(settings):
    agent = Agent(settings, adapter=script(text("hi")), memory=None)
    srv = make_server(settings, agent=agent, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def get(server, path):
    host, port = server.server_address
    try:
        with urllib.request.urlopen(f"http://{host}:{port}{path}", timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def method_call(server, path, method):
    host, port = server.server_address
    request = urllib.request.Request(
        f"http://{host}:{port}{path}", data=b"" if method == "POST" else None, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


# -- builders ---------------------------------------------------------------


def test_types_payload_lists_types_with_properties_and_link_directions(settings, ontology):
    payload = ontology_ops.types_payload(settings.home)

    assert set(payload) == {"types", "generated_at"}
    datetime.fromisoformat(payload["generated_at"])
    assert [item["api_name"] for item in payload["types"]] == ["Company", "Person"]

    person = payload["types"][1]
    assert set(person) == TYPE_KEYS
    assert person["display_name"] == "Person"
    assert person["description"] == "people"
    assert person["object_count"] == 2
    assert [prop["name"] for prop in person["properties"]] == ["id", "name"]
    assert person["properties"][0]["is_key"] is True
    assert person["properties"][0]["required"] is True
    assert person["link_types"] == [
        {
            "api_name": "ADVISES",
            "direction": "in",
            "other": "Company",
            "cardinality": "one_to_many",
        },
        {
            "api_name": "WORKS_AT",
            "direction": "out",
            "other": "Company",
            "cardinality": "many_to_one",
        },
    ]

    company = payload["types"][0]
    assert {entry["direction"] for entry in company["link_types"]} == {"in", "out"}


def test_types_payload_is_empty_without_an_import(tmp_path):
    payload = ontology_ops.types_payload(tmp_path / "nothing")

    assert payload["types"] == []
    assert datetime.fromisoformat(payload["generated_at"])


def test_type_payload_returns_the_type_first_page_and_link_counts(settings, ontology):
    payload = ontology_ops.type_payload(settings.home, "person")

    assert payload is not None
    assert set(payload) == {"type", "objects", "links"}
    assert set(payload["type"]) == TYPE_KEYS - {"link_types"}
    assert payload["type"]["api_name"] == "Person"
    assert payload["objects"]["total"] == 2
    assert [item["label"] for item in payload["objects"]["items"]] == ["p1", "p2"]
    assert set(payload["objects"]["items"][0]) == OBJECT_KEYS - {"type"}
    assert payload["links"] == [
        {
            "api_name": "ADVISES",
            "direction": "in",
            "other": "Company",
            "cardinality": "one_to_many",
            "count": 1,
        },
        {
            "api_name": "WORKS_AT",
            "direction": "out",
            "other": "Company",
            "cardinality": "many_to_one",
            "count": 1,
        },
    ]


def test_type_payload_is_none_for_an_absent_type(settings, ontology):
    assert ontology_ops.type_payload(settings.home, "Ghost") is None


def test_link_payloads_cover_every_cardinality(settings, ontology):
    ontology.create_link_type("OWNS", "Person", "Company", cardinality="one_to_one")
    ontology.create_link_type("SUPPLIES", "Company", "Person", cardinality="many_to_many")

    types = {item["api_name"]: item for item in ontology_ops.types_payload(settings.home)["types"]}
    person_links = {
        entry["api_name"]: entry["cardinality"] for entry in types["Person"]["link_types"]
    }
    assert person_links == {
        "ADVISES": "one_to_many",
        "OWNS": "one_to_one",
        "SUPPLIES": "many_to_many",
        "WORKS_AT": "many_to_one",
    }
    assert set(person_links.values()) == {
        "one_to_one",
        "one_to_many",
        "many_to_one",
        "many_to_many",
    }

    detail = ontology_ops.type_payload(settings.home, "Person")
    assert detail is not None
    detail_links = {entry["api_name"]: entry["cardinality"] for entry in detail["links"]}
    assert detail_links == person_links


def test_objects_payload_pages_and_reports_the_unfiltered_total(settings, ontology):
    payload = ontology_ops.objects_payload(settings.home)

    assert set(payload) == {"items", "page", "page_size", "total", "generated_at"}
    assert payload["page"] == 1
    assert payload["page_size"] == 50
    assert payload["total"] == 3
    assert [item["id"] for item in payload["items"]] == [1, 2, 3]
    first = payload["items"][0]
    assert set(first) == OBJECT_KEYS
    assert first["type"] == "Person"
    assert first["label"] == "p1"
    assert first["props"] == {"id": "p1", "name": "Ada"}
    assert isinstance(first["updated_at"], float)


def test_objects_payload_filters_by_type_and_searches_properties(settings, ontology):
    companies = ontology_ops.objects_payload(settings.home, type="company")
    assert companies["total"] == 1
    assert [item["label"] for item in companies["items"]] == ["acme"]

    matched = ontology_ops.objects_payload(settings.home, q="ada")
    assert matched["total"] == 1
    assert matched["items"][0]["label"] == "p1"

    assert ontology_ops.objects_payload(settings.home, q="GRACE")["total"] == 1
    assert ontology_ops.objects_payload(settings.home, type="Ghost")["total"] == 0


def test_objects_payload_paginates_and_clamps_the_page_size(settings, ontology):
    second = ontology_ops.objects_payload(settings.home, page=2, page_size=2)
    assert second["page"] == 2
    assert second["total"] == 3
    assert [item["id"] for item in second["items"]] == [3]

    clamped = ontology_ops.objects_payload(settings.home, page_size=1000)
    assert clamped["page_size"] == 200
    assert ontology_ops.objects_payload(settings.home, page_size=0)["page_size"] == 1


def test_object_payload_reports_both_link_directions(settings, ontology):
    payload = ontology_ops.object_payload(settings.home, 3)

    assert payload is not None
    assert set(payload) == {"object", "links"}
    assert set(payload["object"]) == OBJECT_DETAIL_KEYS
    assert payload["object"] == {
        "id": 3,
        "type": "Company",
        "label": "acme",
        "props": {"id": "acme"},
        "created_at": payload["object"]["created_at"],
        "updated_at": payload["object"]["updated_at"],
    }
    assert isinstance(payload["object"]["created_at"], float)
    assert [link["direction"] for link in payload["links"]] == ["in", "out"]
    incoming = payload["links"][0]
    assert set(incoming) == LINK_KEYS
    assert incoming["api_name"] == "WORKS_AT"
    assert incoming["other"] == {"id": 1, "type": "Person", "label": "p1"}
    outgoing = payload["links"][1]
    assert outgoing["api_name"] == "ADVISES"
    assert outgoing["other"] == {"id": 2, "type": "Person", "label": "p2"}


def test_object_payload_is_none_for_an_absent_object(settings, ontology):
    assert ontology_ops.object_payload(settings.home, 999) is None


def test_builders_are_empty_without_a_database(tmp_path):
    missing = tmp_path / "missing"
    assert ontology_ops.type_payload(missing, "Person") is None
    assert ontology_ops.object_payload(missing, 1) is None
    assert ontology_ops.objects_payload(missing)["total"] == 0


# -- routes -----------------------------------------------------------------


def test_types_route_serves_the_browser_payload(server, ontology):
    status, body = get(server, "/api/ontology/types")

    assert status == 200
    assert set(body) == {"types", "generated_at"}
    assert [item["api_name"] for item in body["types"]] == ["Company", "Person"]


def test_type_route_and_unknown_type_404(server, ontology):
    status, body = get(server, "/api/ontology/types/Person")
    assert status == 200
    assert set(body) == {"type", "objects", "links"}

    status, body = get(server, "/api/ontology/types/Ghost")
    assert status == 404
    assert body == {"error": "object type 'Ghost' was not found"}


def test_objects_route_passes_filters_and_pagination(server, ontology):
    status, body = get(server, "/api/ontology/objects?type=Company&page=1&page_size=10")
    assert status == 200
    assert set(body) == {"items", "page", "page_size", "total", "generated_at"}
    assert body["total"] == 1

    status, body = get(server, "/api/ontology/objects/1")
    assert status == 200
    assert set(body) == {"object", "links"}

    status, body = get(server, "/api/ontology/objects/999")
    assert status == 404
    assert body == {"error": "object 999 was not found"}

    status, body = get(server, "/api/ontology/objects/not-a-number")
    assert status == 404
    assert set(body) == {"error"}


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/api/ontology/types", "POST"),
        ("/api/ontology/types/Person", "POST"),
        ("/api/ontology/objects", "POST"),
        ("/api/ontology/objects/1", "POST"),
        ("/api/ontology/types", "DELETE"),
        ("/api/ontology/objects/1", "PUT"),
    ],
)
def test_browser_routes_are_get_only(server, path, method):
    status, body = method_call(server, path, method)

    assert status == 405
    assert body == {"error": "method not allowed"}


def test_existing_ontology_runs_route_is_kept(server):
    status, body = get(server, "/api/ontology?window=all")

    assert status == 200
    assert set(body) == {"window", "runs", "skipped_lines", "generated_at"}
    assert body["window"] == "all"
