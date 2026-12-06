"""The local ontology store: CRUD, identity, validation and delete semantics.

Everything runs against a throwaway home created by ``byo.db.connect``; no network,
no remote service. The store is the only writer of the ``ontology_*`` tables, so these
tests seed and inspect through its public API and, where a count must be proven
exact, through plain parameterised SQL.
"""

from __future__ import annotations

import json

import pytest

from byo.ontology.store import (
    OntologyStore,
    PropertySpec,
    StoreError,
    normalize_name,
)

PERSON_PROPS = (
    PropertySpec("id", "string", required=True, is_key=True, position=0),
    PropertySpec("name", "string", required=True, position=1),
    PropertySpec("age", "number", position=2),
    PropertySpec("active", "boolean", position=3),
    PropertySpec("born", "date", position=4),
)


@pytest.fixture
def store(conn) -> OntologyStore:
    return OntologyStore(conn, clock=lambda: 1_000.0)


def person_type(store: OntologyStore):
    return store.create_object_type(
        "Person",
        display_name="Person",
        description="someone",
        properties=PERSON_PROPS,
    )


def group_type(store: OntologyStore):
    return store.create_object_type(
        "BuyingGroup",
        display_name="Buying Group",
        properties=(PropertySpec("id", "string", required=True, is_key=True, position=0),),
    )


def add_person(store: OntologyStore, key: str, name: str = "Ada", **extra):
    props = {"id": key, "name": name, **extra}
    return store.create_object("Person", props)


def add_group(store: OntologyStore, key: str):
    return store.create_object("BuyingGroup", {"id": key})


def member_link_type(store: OntologyStore, cardinality: str = "many_to_many"):
    return store.create_link_type("MEMBER_OF", "Person", "BuyingGroup", cardinality=cardinality)


def expect_error(category: str, call):
    with pytest.raises(StoreError) as caught:
        call()
    assert caught.value.category == category, caught.value
    return caught.value


# --- object types -----------------------------------------------------


def test_create_object_type_round_trip(store):
    created = person_type(store)

    assert created.api_name == "Person"
    assert created.display_name == "Person"
    assert created.description == "someone"
    assert [spec.name for spec in created.properties] == [
        "id",
        "name",
        "age",
        "active",
        "born",
    ]
    assert created.properties[0].is_key is True
    assert created.object_count == 0
    assert store.get_object_type("person") == created
    assert store.list_object_types() == [created]


def test_list_object_types_limit_is_optional(store):
    person_type(store)
    group_type(store)
    assert [item.api_name for item in store.list_object_types(limit=1)] == ["BuyingGroup"]
    assert len(store.list_object_types(limit=50)) == 2


@pytest.mark.parametrize("bad", ["A", "1Person", "Person-1", "has space", "x" * 65, ""])
def test_api_name_rule(store, bad):
    error = expect_error("invalid", lambda: store.create_object_type(bad))
    assert "api_name" in error.message


def test_property_name_rule(store):
    error = expect_error(
        "invalid",
        lambda: store.create_object_type(
            "Person", properties=(PropertySpec("bad name", "string"),)
        ),
    )
    assert "property name" in error.message


def test_duplicate_type_names_conflict_case_insensitively(store):
    person_type(store)
    error = expect_error("conflict", lambda: store.create_object_type("person"))
    assert "already exists" in error.message


def test_duplicate_property_names_invalid(store):
    expect_error(
        "invalid",
        lambda: store.create_object_type(
            "Person",
            properties=(PropertySpec("id", "string"), PropertySpec("ID", "string")),
        ),
    )


@pytest.mark.parametrize("value_type", ["text", "integer", "String", ""])
def test_property_value_type_rule(store, value_type):
    error = expect_error(
        "invalid",
        lambda: store.create_object_type("Person", properties=(PropertySpec("id", value_type),)),
    )
    assert "value_type" in error.message


# --- objects ----------------------------------------------------------


def test_create_and_get_object(store):
    person_type(store)
    created = add_person(store, "P-1", "Ada", age=36, active=True, born="1990-02-03")

    assert created.type_api_name == "Person"
    assert created.label == "P-1"
    assert created.created_at == 1_000.0
    assert created.updated_at == 1_000.0
    assert created.props == {
        "active": True,
        "age": 36,
        "born": "1990-02-03",
        "id": "P-1",
        "name": "Ada",
    }
    assert store.get_object(created.id) == created


def test_props_are_stored_as_sorted_json(store):
    person_type(store)
    created = add_person(store, "P-1")
    raw = store._conn.execute(
        "SELECT key_hash, props FROM ontology_objects WHERE id = ?", (created.id,)
    ).fetchone()
    assert json.loads(raw[1]) == created.props
    assert list(json.loads(raw[1])) == sorted(created.props)
    assert len(raw[0]) == 64 and int(raw[0], 16) >= 0


def test_duplicate_key_conflict_names_existing_object(store):
    person_type(store)
    first = add_person(store, "P-1")
    error = expect_error("conflict", lambda: add_person(store, "P-1", "Grace"))
    assert str(first.id) in error.message


def test_unknown_property_invalid(store):
    person_type(store)
    error = expect_error(
        "invalid",
        lambda: store.create_object("Person", {"id": "P-1", "name": "Ada", "email": "a@b"}),
    )
    assert "email" in error.message


def test_required_and_key_properties_missing_invalid(store):
    person_type(store)
    expect_error("invalid", lambda: store.create_object("Person", {"id": "P-1"}))
    expect_error(
        "invalid",
        lambda: store.create_object("Person", {"id": "P-1", "name": None}),
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("age", "36"),
        ("age", True),
        ("active", "yes"),
        ("born", "1990-2-3"),
        ("born", "1990-13-01"),
        ("name", 7),
    ],
)
def test_value_type_checks(store, field, value):
    person_type(store)
    props = {"id": "P-1", "name": "Ada", field: value}
    error = expect_error("invalid", lambda: store.create_object("Person", props))
    assert field in error.message


def test_type_without_key_refuses_objects(store):
    store.create_object_type("Note", properties=(PropertySpec("text", "string"),))
    error = expect_error("invalid", lambda: store.create_object("Note", {"text": "hi"}))
    assert "declares no key property" in error.message


def test_update_object_is_a_patch_and_none_clears_optional(store):
    person_type(store)
    created = add_person(store, "P-1", "Ada", age=36)

    renamed = store.update_object(created.id, {"name": "Ada Lovelace"})
    assert renamed.props["name"] == "Ada Lovelace"
    assert renamed.props["age"] == 36
    assert store.update_object(created.id, {"age": None}).props == {
        "id": "P-1",
        "name": "Ada Lovelace",
    }
    # An empty patch is a no-op on the data.
    assert store.update_object(created.id, {}).props == {
        "id": "P-1",
        "name": "Ada Lovelace",
    }


def test_update_object_key_change_conflict(store):
    person_type(store)
    created = add_person(store, "P-1")
    error = expect_error("conflict", lambda: store.update_object(created.id, {"id": "P-2"}))
    assert "key property 'id' cannot change" in error.message
    assert store.get_object(created.id).props["id"] == "P-1"


def test_update_object_cannot_clear_required_or_key(store):
    person_type(store)
    created = add_person(store, "P-1")
    expect_error("invalid", lambda: store.update_object(created.id, {"id": None}))
    expect_error("invalid", lambda: store.update_object(created.id, {"name": None}))


def test_update_object_unknown_property_invalid(store):
    person_type(store)
    created = add_person(store, "P-1")
    expect_error("invalid", lambda: store.update_object(created.id, {"email": "a@b"}))


def test_update_object_type_with_objects(store):
    person_type(store)
    add_person(store, "P-1")
    extra = PERSON_PROPS + (PropertySpec("nickname", "string", position=5),)
    updated = store.update_object_type("Person", properties=extra)
    assert [spec.name for spec in updated.properties][-1] == "nickname"
    assert updated.object_count == 1

    # Changing required/position is allowed for a property objects use.
    relaxed = tuple(
        PropertySpec(spec.name, spec.value_type, False, spec.is_key, spec.position + 10)
        for spec in extra
    )
    assert store.update_object_type("Person", properties=relaxed).object_count == 1

    # Removing a property objects rely on, and changing value_type/is_key, are refused.
    removed = expect_error(
        "invalid",
        lambda: store.update_object_type(
            "Person", properties=tuple(s for s in extra if s.name != "age")
        ),
    )
    assert "age" in removed.message and "1 object" in removed.message
    retyped = tuple(
        PropertySpec(
            s.name, "string" if s.name == "age" else s.value_type, s.required, s.is_key, s.position
        )
        for s in extra
    )
    expect_error("invalid", lambda: store.update_object_type("Person", properties=retyped))
    rekeyed = tuple(
        PropertySpec(
            s.name, s.value_type, s.required, True if s.name == "name" else s.is_key, s.position
        )
        for s in extra
    )
    expect_error("invalid", lambda: store.update_object_type("Person", properties=rekeyed))


def test_update_object_type_without_objects_can_replace_anything(store):
    created = person_type(store)
    updated = store.update_object_type(
        "Person", properties=(PropertySpec("slug", "string", is_key=True),)
    )
    assert updated.id == created.id
    assert [spec.name for spec in updated.properties] == ["slug"]
    assert store.update_object_type("Person", properties=()).properties == ()


# --- link types and links ---------------------------------------------


def test_link_crud(store):
    person_type(store)
    group_type(store)
    link_type = member_link_type(store)
    person = add_person(store, "P-1", "Ada")
    group = add_group(store, "BG-1")

    link = store.create_link("MEMBER_OF", person.id, group.id, {"role": "owner"})
    assert link.link_type_api_name == "MEMBER_OF"
    assert (link.from_id, link.from_type, link.from_label) == (person.id, "Person", "P-1")
    assert (link.to_id, link.to_type, link.to_label) == (group.id, "BuyingGroup", "BG-1")
    assert link.props == {"role": "owner"}
    assert link_type.link_count == 0
    assert store.get_link_type("MEMBER_OF").link_count == 1

    links, total = store.list_links()
    assert total == 1 and links == [link]
    assert store.delete_link(link.id) is None
    assert store.list_links() == ([], 0)
    expect_error("not found", lambda: store.delete_link(link.id))


def test_link_endpoint_mismatch_invalid(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    person = add_person(store, "P-1")
    group = add_group(store, "BG-1")
    error = expect_error("invalid", lambda: store.create_link("MEMBER_OF", group.id, person.id))
    assert "source type 'Person'" in error.message


def test_duplicate_link_conflict(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    person = add_person(store, "P-1")
    group = add_group(store, "BG-1")
    first = store.create_link("MEMBER_OF", person.id, group.id)
    error = expect_error("conflict", lambda: store.create_link("MEMBER_OF", person.id, group.id))
    assert str(first.id) in error.message


@pytest.mark.parametrize(
    ("cardinality", "second_outgoing", "second_incoming"),
    [
        ("one_to_one", "conflict", "conflict"),
        ("one_to_many", "ok", "conflict"),
        ("many_to_one", "conflict", "ok"),
        ("many_to_many", "ok", "ok"),
    ],
)
def test_cardinality_gates(store, cardinality, second_outgoing, second_incoming):
    person_type(store)
    group_type(store)
    member_link_type(store, cardinality)
    p1 = add_person(store, "P-1")
    p2 = add_person(store, "P-2")
    g1 = add_group(store, "BG-1")
    g2 = add_group(store, "BG-2")
    store.create_link("MEMBER_OF", p1.id, g1.id)

    if second_outgoing == "conflict":
        expect_error("conflict", lambda: store.create_link("MEMBER_OF", p1.id, g2.id))
    else:
        store.create_link("MEMBER_OF", p1.id, g2.id)
    if second_incoming == "conflict":
        expect_error("conflict", lambda: store.create_link("MEMBER_OF", p2.id, g1.id))
    else:
        store.create_link("MEMBER_OF", p2.id, g1.id)


def test_self_link_allowed_when_endpoints_share_a_type(store):
    person_type(store)
    store.create_link_type("KNOWS", "Person", "Person")
    p1 = add_person(store, "P-1")
    p2 = add_person(store, "P-2")
    assert store.create_link("KNOWS", p1.id, p1.id).from_label == "P-1"
    assert store.create_link("KNOWS", p1.id, p2.id).to_label == "P-2"


def test_link_props_must_be_an_object(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    person = add_person(store, "P-1")
    group = add_group(store, "BG-1")
    expect_error("invalid", lambda: store.create_link("MEMBER_OF", person.id, group.id, []))


def test_update_link_type(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    updated = store.update_link_type(
        "MEMBER_OF", display_name="member of", description="who belongs", cardinality="one_to_many"
    )
    assert updated.display_name == "member of"
    assert updated.description == "who belongs"
    assert updated.cardinality == "one_to_many"
    expect_error(
        "invalid",
        lambda: store.update_link_type("MEMBER_OF", cardinality="sometimes"),
    )


def test_list_link_types_filters_by_endpoint(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    store.create_link_type("MANAGES", "Person", "Person")
    names = [item.api_name for item in store.list_link_types(type_api_name="BuyingGroup")]
    assert names == ["MEMBER_OF"]
    assert [item.api_name for item in store.list_link_types()] == ["MANAGES", "MEMBER_OF"]
    assert store.list_link_types(limit=1)[0].api_name == "MANAGES"
    expect_error("not found", lambda: store.list_link_types(type_api_name="Ghost"))


# --- deletes ----------------------------------------------------------


def seeded_graph(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    person = add_person(store, "P-1")
    group = add_group(store, "BG-1")
    link = store.create_link("MEMBER_OF", person.id, group.id)
    return person, group, link


def test_delete_without_confirm_changes_nothing(store):
    person, group, link = seeded_graph(store)
    before = store.stats()

    expect_error("invalid", lambda: store.delete_object_type("Person", "person"))
    expect_error("invalid", lambda: store.delete_link_type("MEMBER_OF", ""))
    expect_error("invalid", lambda: store.delete_object(person.id, "not-the-label"))

    assert store.stats() == before
    assert store.get_object_type("Person").object_count == 1
    assert store.get_object(person.id) == person
    assert store.list_links()[0] == [link]


def test_delete_object_type_removes_dependents_and_reports_counts(store):
    person, group, _ = seeded_graph(store)
    report = store.delete_object_type("Person", "Person")

    assert report.kind == "object_type"
    assert report.api_name == "Person"
    assert report.removed == {
        "properties": len(PERSON_PROPS),
        "objects": 1,
        "links": 1,
        "link_types": 1,
    }
    expect_error("not found", lambda: store.get_object_type("Person"))
    expect_error("not found", lambda: store.get_object(person.id))
    assert store.list_link_types() == []
    assert store.get_object(group.id) == group
    assert store.stats() == {
        "object_types": 1,
        "link_types": 0,
        "objects": 1,
        "links": 0,
    }


def test_delete_link_type_reports_links(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    person = add_person(store, "P-1")
    group = add_group(store, "BG-1")
    store.create_link("MEMBER_OF", person.id, group.id)
    expect_error("invalid", lambda: store.delete_link_type("MEMBER_OF", "member_of"))
    report = store.delete_link_type("MEMBER_OF", "MEMBER_OF")
    assert report.removed == {"links": 1}
    expect_error("not found", lambda: store.get_link_type("MEMBER_OF"))
    assert store.get_object(person.id) == person


def test_delete_object_reports_and_removes_its_links(store):
    person, group, _ = seeded_graph(store)
    expect_error("invalid", lambda: store.delete_object(person.id, "P-2"))
    report = store.delete_object(person.id, "P-1")

    assert report.kind == "object"
    assert report.api_name == "P-1"
    assert report.removed == {"links": 1}
    expect_error("not found", lambda: store.get_object(person.id))
    assert store.get_object(group.id) == group
    assert store.list_links() == ([], 0)


# --- lists, search, read models --------------------------------------


def test_list_objects_totals_pagination_and_search(store):
    person_type(store)
    for index, name in enumerate(["Ada", "Grace", "Alan", "Edsger", "Barbara"], start=1):
        add_person(store, f"P-{index}", name)

    page, total = store.list_objects("Person", limit=2)
    assert total == 5
    assert [item.props["id"] for item in page] == ["P-1", "P-2"]

    tail, total = store.list_objects("Person", limit=2, offset=4)
    assert total == 5 and [item.props["id"] for item in tail] == ["P-5"]

    hits, total = store.list_objects("Person", query="ada")
    assert total == 1 and hits[0].props["name"] == "Ada"
    assert store.list_objects("Person", query="GRACE")[1] == 1
    assert store.list_objects("Person", query="nobody") == ([], 0)

    assert store.list_objects("Person", limit=0)[1] == 5
    assert len(store.list_objects("Person", limit=0)[0]) == 1
    assert len(store.list_objects("Person", limit=999)[0]) == 5


def test_list_objects_search_treats_wildcards_literally(store):
    person_type(store)
    add_person(store, "P-1", "100%")
    add_person(store, "P-2", "someone_else")
    hits, total = store.list_objects("Person", query="%")
    assert total == 1 and hits[0].props["id"] == "P-1"
    hits, total = store.list_objects("Person", query="_")
    assert total == 1 and hits[0].props["id"] == "P-2"


def test_list_links_direction_and_pagination(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    p1 = add_person(store, "P-1")
    p2 = add_person(store, "P-2")
    g1 = add_group(store, "BG-1")
    first = store.create_link("MEMBER_OF", p1.id, g1.id)
    second = store.create_link("MEMBER_OF", p2.id, g1.id)

    out, total = store.list_links(object_id=p1.id, direction="out")
    assert total == 1 and [item.id for item in out] == [first.id]
    assert store.list_links(object_id=p1.id, direction="in") == ([], 0)
    assert store.list_links(object_id=p1.id, direction="both")[1] == 1

    incoming, total = store.list_links(object_id=g1.id, direction="in")
    assert total == 2 and [item.id for item in incoming] == [first.id, second.id]
    assert store.list_links(object_id=g1.id, direction="out") == ([], 0)

    page, total = store.list_links(object_id=g1.id, direction="in", limit=1, offset=1)
    assert total == 2 and [item.id for item in page] == [second.id]
    assert store.list_links(type_api_name="MEMBER_OF")[1] == 2
    expect_error("invalid", lambda: store.list_links(direction="sideways"))
    expect_error("not found", lambda: store.list_links(type_api_name="Ghost"))
    expect_error("not found", lambda: store.list_links(object_id=9_999))


def test_vocabulary_and_stats(store):
    person_type(store)
    group_type(store)
    member_link_type(store)
    add_person(store, "P-1")
    add_group(store, "BG-1")

    vocabulary = store.vocabulary()
    assert [item.api_name for item in vocabulary.types] == ["BuyingGroup", "Person"]
    assert [item.api_name for item in vocabulary.link_types] == ["MEMBER_OF"]
    assert vocabulary.types[1].object_count == 1
    assert vocabulary.link_types[0].source_api_name == "Person"
    assert vocabulary.link_types[0].target_api_name == "BuyingGroup"
    assert store.stats() == {
        "object_types": 2,
        "link_types": 1,
        "objects": 2,
        "links": 0,
    }


def test_not_found_messages_name_the_target(store):
    for category, call in [
        ("not found", lambda: store.get_object_type("Nope")),
        ("not found", lambda: store.get_link_type("Nope")),
        ("not found", lambda: store.get_object(404)),
        ("not found", lambda: store.delete_object_type("Nope", "Nope")),
        ("not found", lambda: store.delete_link_type("Nope", "Nope")),
        ("not found", lambda: store.create_object("Nope", {})),
    ]:
        assert expect_error(category, call) is not None


def test_normalize_name_is_shared_by_both_namespaces():
    assert normalize_name("BuyingGroup") == "BuyingGroup"
    assert normalize_name(" id ", label="property name") == "id"
    with pytest.raises(StoreError) as caught:
        normalize_name("_x", label="property name")
    assert caught.value.category == "invalid"
