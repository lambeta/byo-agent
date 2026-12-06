"""The query executor against a seeded store (T015).

Every test seeds a throwaway home through ``OntologyStore``, compiles with the
store's own ``vocabulary()`` and runs the plan with ``execute``. Assertions pin
the exact column names, row tuples and ``truncated`` flag so a change in either
the SQL reads or the Python join/group order fails loudly instead of silently
reordering a table.

The size tests at the bottom seed 501 and 20001 objects with one direct-SQL
``executemany`` instead of the store API. ``OntologyStore.create_object`` writes
one transaction per object and costs about two seconds at 20k rows; these
fixtures only need rows the executor can read (``type_id`` plus ``props``), so
they write in bulk while still computing the real canonical ``key_hash``. The
store remains the writer under test everywhere else.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from byo.ontology.query import QueryError, QueryResult, compile_query, execute
from byo.ontology.store import OntologyStore, PropertySpec


def _seed_graph(store: OntologyStore) -> None:
    store.create_object_type(
        "Buyer",
        display_name="Buyer",
        properties=(
            PropertySpec("id", "string", required=True, is_key=True, position=0),
            PropertySpec("name", "string", required=True, position=1),
            PropertySpec("segment", "string", position=2),
        ),
    )
    store.create_object_type(
        "BuyingGroup",
        display_name="Buying Group",
        properties=(
            PropertySpec("id", "string", required=True, is_key=True, position=0),
            PropertySpec("name", "string", required=True, position=1),
            PropertySpec("status", "string", position=2),
        ),
    )
    store.create_object_type(
        "Person",
        display_name="Person",
        properties=(
            PropertySpec("email", "string", required=True, is_key=True, position=0),
            PropertySpec("name", "string", required=True, position=1),
            PropertySpec("country", "string", position=2),
            PropertySpec("active", "boolean", position=3),
        ),
    )
    store.create_object_type(
        "Supplier",
        display_name="Supplier",
        properties=(
            PropertySpec("id", "string", required=True, is_key=True, position=0),
            PropertySpec("region", "string", required=True, is_key=True, position=1),
            PropertySpec("name", "string", position=2),
        ),
    )

    store.create_link_type("buys", "Buyer", "BuyingGroup", cardinality="many_to_many")
    store.create_link_type("leads", "Person", "BuyingGroup", cardinality="many_to_one")
    store.create_link_type("contacts", "Person", "BuyingGroup", cardinality="many_to_many")
    store.create_link_type("supplies", "Supplier", "BuyingGroup", cardinality="many_to_one")

    buyers = {
        "BUY-1": store.create_object(
            "Buyer", {"id": "BUY-1", "name": "Acme", "segment": "enterprise"}
        ),
        "BUY-2": store.create_object("Buyer", {"id": "BUY-2", "name": "Globex", "segment": "smb"}),
        "BUY-3": store.create_object("Buyer", {"id": "BUY-3", "name": "Initech"}),
    }
    groups = {
        "BG-1": store.create_object(
            "BuyingGroup", {"id": "BG-1", "name": "North", "status": "active"}
        ),
        "BG-2": store.create_object(
            "BuyingGroup", {"id": "BG-2", "name": "West", "status": "active"}
        ),
        "BG-3": store.create_object(
            "BuyingGroup", {"id": "BG-3", "name": "South", "status": "paused"}
        ),
        "BG-4": store.create_object(
            "BuyingGroup", {"id": "BG-4", "name": "East", "status": "active"}
        ),
        "BG-5": store.create_object("BuyingGroup", {"id": "BG-5", "name": "Central"}),
    }
    people = {
        "alice@example.com": store.create_object(
            "Person",
            {
                "email": "alice@example.com",
                "name": "Alice",
                "country": "CN",
                "active": True,
            },
        ),
        "bob@example.com": store.create_object(
            "Person",
            {"email": "bob@example.com", "name": "Bob", "country": "CN", "active": True},
        ),
        "carol@example.com": store.create_object(
            "Person",
            {"email": "carol@example.com", "name": "Carol", "country": "DE", "active": False},
        ),
        "dave@example.com": store.create_object(
            "Person",
            {"email": "dave@example.com", "name": "Dave", "country": "US", "active": True},
        ),
        "erin@example.com": store.create_object(
            "Person",
            {"email": "erin@example.com", "name": "Erin", "active": False},
        ),
    }
    suppliers = {
        "SUP-1": store.create_object("Supplier", {"id": "SUP-1", "region": "EU", "name": "Alpha"}),
        "SUP-2": store.create_object("Supplier", {"id": "SUP-2", "region": "EU", "name": "Beta"}),
        "SUP-3": store.create_object(
            "Supplier", {"id": "SUP-3", "region": "APAC", "name": "Gamma"}
        ),
        "SUP-4": store.create_object("Supplier", {"id": "SUP-4", "region": "NA", "name": "Delta"}),
    }

    for buyer, group in (("BUY-1", "BG-1"), ("BUY-1", "BG-2"), ("BUY-2", "BG-3")):
        store.create_link("buys", buyers[buyer].id, groups[group].id)
    for person, group in (
        ("alice@example.com", "BG-1"),
        ("bob@example.com", "BG-2"),
        ("carol@example.com", "BG-3"),
    ):
        store.create_link("leads", people[person].id, groups[group].id)
    for person, group in (
        ("alice@example.com", "BG-1"),
        ("alice@example.com", "BG-2"),
        ("bob@example.com", "BG-1"),
        ("carol@example.com", "BG-2"),
        ("dave@example.com", "BG-3"),
        ("erin@example.com", "BG-4"),
    ):
        store.create_link("contacts", people[person].id, groups[group].id)
    for supplier, group in (
        ("SUP-1", "BG-1"),
        ("SUP-2", "BG-1"),
        ("SUP-3", "BG-2"),
        ("SUP-4", "BG-3"),
    ):
        store.create_link("supplies", suppliers[supplier].id, groups[group].id)


def _run(conn, store: OntologyStore, text: str) -> QueryResult:
    return execute(conn, compile_query(text, vocabulary=store.vocabulary()))


def _assert_result(
    conn,
    store: OntologyStore,
    text: str,
    *,
    columns: tuple[str, ...],
    rows: tuple[tuple[object, ...], ...],
    truncated: bool = False,
) -> None:
    result = _run(conn, store, text)
    assert result.columns == columns
    assert result.rows == rows
    assert result.truncated is truncated


def _bulk_objects(conn, store: OntologyStore, count: int, *, prefix: str) -> None:
    """Write ``count`` one-property objects for the row/candidate cap tests.

    ``OntologyStore`` is the writer under test in the tests above; here the
    values are uniform and the only requirement is that the executor can read
    them, so one ``executemany`` replaces thousands of store transactions.
    """
    store.create_object_type(
        "Bulk",
        properties=(PropertySpec("id", "string", required=True, is_key=True, position=0),),
    )
    type_id = store.get_object_type("Bulk").id
    now = 1_000.0
    rows = []
    for index in range(count):
        key = f"{prefix}-{index:05d}"
        key_hash = hashlib.sha256(
            json.dumps([["id", key]], separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        props = json.dumps({"id": key}, sort_keys=True, separators=(",", ":"))
        rows.append((type_id, key_hash, props, now, now))
    with conn:
        conn.executemany(
            "INSERT INTO ontology_objects (type_id, key_hash, props, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )


@pytest.fixture
def store(conn) -> OntologyStore:
    return OntologyStore(conn, clock=lambda: 1_000.0)


@pytest.fixture
def seeded(store: OntologyStore) -> OntologyStore:
    _seed_graph(store)
    return store


# -- the four contract examples --------------------------------------------


def test_contract_example_one_single_node(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (b:BuyingGroup) RETURN b.id AS id, b.name AS name ORDER BY b.name",
        columns=("id", "name"),
        rows=(
            ("BG-5", "Central"),
            ("BG-4", "East"),
            ("BG-1", "North"),
            ("BG-3", "South"),
            ("BG-2", "West"),
        ),
    )


def test_contract_example_two_one_hop_to_suppliers(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (s:Supplier)-[:supplies]->(b:BuyingGroup) "
        "RETURN s.id AS id, s.name AS name, s.region AS region, b.id AS group "
        "ORDER BY id",
        columns=("id", "name", "region", "group"),
        rows=(
            ("SUP-1", "Alpha", "EU", "BG-1"),
            ("SUP-2", "Beta", "EU", "BG-1"),
            ("SUP-3", "Gamma", "APAC", "BG-2"),
            ("SUP-4", "Delta", "NA", "BG-3"),
        ),
    )


def test_contract_example_three_two_hops_only_complete_paths(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person)-[:contacts]->(b:BuyingGroup)<-[:supplies]-(s:Supplier) "
        "RETURN p.email AS email, b.id AS group, s.id AS supplier "
        "ORDER BY email, group, supplier",
        columns=("email", "group", "supplier"),
        rows=(
            ("alice@example.com", "BG-1", "SUP-1"),
            ("alice@example.com", "BG-1", "SUP-2"),
            ("alice@example.com", "BG-2", "SUP-3"),
            ("bob@example.com", "BG-1", "SUP-1"),
            ("bob@example.com", "BG-1", "SUP-2"),
            ("carol@example.com", "BG-2", "SUP-3"),
            ("dave@example.com", "BG-3", "SUP-4"),
        ),
    )


def test_contract_example_four_count_star_group_by(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (s:Supplier)-[:supplies]->(b:BuyingGroup) "
        "RETURN b.id AS group, COUNT(*) AS suppliers ORDER BY group",
        columns=("group", "suppliers"),
        rows=(("BG-1", 2), ("BG-2", 1), ("BG-3", 1)),
    )
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person) RETURN COUNT(*) AS total",
        columns=("total",),
        rows=((5,),),
    )


# -- traversal and projection edge cases ------------------------------------


def test_undirected_relationship_returns_each_link_once_from_both_sides(conn, seeded):
    expected = (
        ("alice@example.com", "BG-1"),
        ("alice@example.com", "BG-2"),
        ("bob@example.com", "BG-1"),
        ("carol@example.com", "BG-2"),
        ("dave@example.com", "BG-3"),
        ("erin@example.com", "BG-4"),
    )
    forward = (
        "MATCH (p:Person)-[:contacts]-(b:BuyingGroup) "
        "RETURN p.email AS person, b.id AS group ORDER BY person, group"
    )
    reverse = (
        "MATCH (b:BuyingGroup)-[:contacts]-(p:Person) "
        "RETURN p.email AS person, b.id AS group ORDER BY person, group"
    )
    _assert_result(conn, seeded, forward, columns=("person", "group"), rows=expected)
    _assert_result(conn, seeded, reverse, columns=("person", "group"), rows=expected)


def test_count_star_mixed_with_non_aggregate_returns_grouped_counts(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (b:BuyingGroup)<-[:contacts]-(p:Person) "
        "RETURN b.name AS name, COUNT(*) AS people "
        "ORDER BY people DESC, name",
        columns=("name", "people"),
        rows=(("North", 2), ("West", 2), ("East", 1), ("South", 1)),
    )


def test_count_distinct_counts_ten_bindings_as_five_people(conn, seeded):
    # The second hop makes every contact edge pair with both people in the group:
    # ten bindings in total, but only five distinct Person objects.
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person)-[:contacts]->(b:BuyingGroup)<-[:contacts]-(other:Person) "
        "RETURN COUNT(DISTINCT p) AS people",
        columns=("people",),
        rows=((5,),),
    )


def test_count_distinct_property_counts_per_group(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person)-[:contacts]->(b:BuyingGroup) "
        "WHERE p.country IS NOT NULL "
        "RETURN b.name AS name, COUNT(DISTINCT p.country) AS countries ORDER BY name",
        columns=("name", "countries"),
        rows=(("North", 1), ("South", 1), ("West", 2)),
    )


def test_count_distinct_property_without_alias_names_the_column(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person) WHERE p.country IS NOT NULL "
        "RETURN COUNT(DISTINCT p.country)",
        columns=("count(distinct p.country)",),
        rows=((3,),),
    )


def test_count_distinct_mixes_with_count_star_and_return_distinct(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person)-[:contacts]->(b:BuyingGroup) "
        "RETURN DISTINCT b.status AS status, COUNT(*) AS rows, "
        "COUNT(DISTINCT p) AS people ORDER BY status",
        columns=("status", "rows", "people"),
        rows=(("active", 5, 4), ("paused", 1, 1)),
    )


def test_skip_and_order_by_desc(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (b:BuyingGroup) RETURN b.name AS name ORDER BY name DESC",
        columns=("name",),
        rows=(("West",), ("South",), ("North",), ("East",), ("Central",)),
    )
    _assert_result(
        conn,
        seeded,
        "MATCH (b:BuyingGroup) RETURN b.name AS name ORDER BY name LIMIT 2 SKIP 2",
        columns=("name",),
        rows=(("North",), ("South",)),
    )


def test_return_distinct_dedupes_projected_rows_keeping_first_occurrence(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person) RETURN DISTINCT p.active AS active",
        columns=("active",),
        rows=((True,), (False,)),
    )
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person)-[:contacts]->(b:BuyingGroup) "
        "RETURN DISTINCT p.country AS country, b.status AS status",
        columns=("country", "status"),
        rows=(("CN", "active"), ("DE", "active"), ("US", "paused"), (None, "active")),
    )


def test_return_distinct_applies_before_limit_and_order(conn, seeded):
    # Four persons are active: if LIMIT ran before dedupe, it would keep only
    # duplicate rows and return a single active row.
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person) RETURN DISTINCT p.active AS active LIMIT 2",
        columns=("active",),
        rows=((True,), (False,)),
    )
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person) RETURN DISTINCT p.active AS active ORDER BY active LIMIT 1",
        columns=("active",),
        rows=((False,),),
    )
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person) RETURN DISTINCT p.country AS country ORDER BY country LIMIT 5 SKIP 1",
        columns=("country",),
        rows=(("DE",), ("US",), (None,)),
    )


def test_return_distinct_leaves_count_star_grouping_unchanged(conn, seeded):
    _assert_result(
        conn,
        seeded,
        "MATCH (b:BuyingGroup)<-[:contacts]-(p:Person) "
        "RETURN DISTINCT b.status AS status, COUNT(*) AS people ORDER BY status",
        columns=("status", "people"),
        rows=(("active", 5), ("paused", 1)),
    )
    _assert_result(
        conn,
        seeded,
        "MATCH (p:Person) RETURN DISTINCT COUNT(*) AS total",
        columns=("total",),
        rows=((5,),),
    )


def test_property_filters_contains_starts_with_in_and_null(conn, seeded):
    _assert_result(
        conn,
        seeded,
        'MATCH (b:BuyingGroup {status: "active"}) RETURN b.id AS id ORDER BY id',
        columns=("id",),
        rows=(("BG-1",), ("BG-2",), ("BG-4",)),
    )
    _assert_result(
        conn,
        seeded,
        'MATCH (p:Person) WHERE p.country = "CN" AND p.active = TRUE '
        "RETURN p.email AS email ORDER BY email",
        columns=("email",),
        rows=(("alice@example.com",), ("bob@example.com",)),
    )
    _assert_result(
        conn,
        seeded,
        'MATCH (p:Person) WHERE p.name STARTS WITH "A" RETURN p.name AS name',
        columns=("name",),
        rows=(("Alice",),),
    )
    _assert_result(
        conn,
        seeded,
        'MATCH (p:Person) WHERE p.name CONTAINS "ar" RETURN p.name AS name',
        columns=("name",),
        rows=(("Carol",),),
    )
    _assert_result(
        conn,
        seeded,
        'MATCH (p:Person) WHERE p.email IN ["alice@example.com", "dave@example.com"] '
        "RETURN p.email AS email ORDER BY email",
        columns=("email",),
        rows=(("alice@example.com",), ("dave@example.com",)),
    )
    _assert_result(
        conn,
        seeded,
        "MATCH (b:BuyingGroup) WHERE b.status IS NULL RETURN b.id AS id",
        columns=("id",),
        rows=(("BG-5",),),
    )
    _assert_result(
        conn,
        seeded,
        "MATCH (b:BuyingGroup) WHERE b.status IS NOT NULL RETURN COUNT(*) AS total",
        columns=("total",),
        rows=((4,),),
    )


# -- refusals and limits ----------------------------------------------------


def test_unknown_type_and_property_are_refused_at_compile_time(seeded):
    vocabulary = seeded.vocabulary()

    query = "MATCH (x:Missing) RETURN x.id"
    with pytest.raises(QueryError) as caught:
        compile_query(query, vocabulary=vocabulary)
    assert caught.value.category == "unknown type"
    assert caught.value.message == "unknown type 'Missing'"
    assert caught.value.offset == query.index("Missing")

    query = "MATCH (b:BuyingGroup) RETURN b.missing"
    with pytest.raises(QueryError) as caught:
        compile_query(query, vocabulary=vocabulary)
    assert caught.value.category == "unknown property"
    assert caught.value.message == "unknown property 'missing' on type 'BuyingGroup'"
    assert caught.value.offset == query.index("missing")

    query = "MATCH (b:BuyingGroup)-[:missing]->(x:BuyingGroup) RETURN b.id"
    with pytest.raises(QueryError) as caught:
        compile_query(query, vocabulary=vocabulary)
    assert caught.value.category == "unknown type"
    assert caught.value.message == "unknown type 'missing'"
    assert caught.value.offset == query.index("missing")


def test_default_limit_is_fifty_rows(conn, store):
    _bulk_objects(conn, store, 60, prefix="B")

    result = _run(conn, store, "MATCH (x:Bulk) RETURN x.id AS id ORDER BY id")

    assert result.columns == ("id",)
    assert len(result.rows) == 50
    assert result.rows[0] == ("B-00000",)
    assert result.rows[-1] == ("B-00049",)
    assert result.truncated is False


def test_limit_500_caps_result_and_sets_truncated(conn, store):
    _bulk_objects(conn, store, 505, prefix="T")

    result = _run(conn, store, "MATCH (x:Bulk) RETURN x.id AS id ORDER BY id LIMIT 500")

    assert result.columns == ("id",)
    assert len(result.rows) == 500
    assert result.rows[0] == ("T-00000",)
    assert result.rows[-1] == ("T-00499",)
    assert result.truncated is True


def test_too_broad_when_candidates_exceed_20000(conn, store):
    _bulk_objects(conn, store, 20_001, prefix="W")

    plan = compile_query("MATCH (x:Bulk) RETURN COUNT(*)", vocabulary=store.vocabulary())
    with pytest.raises(QueryError) as caught:
        execute(conn, plan)

    assert caught.value.category == "too broad"
    assert caught.value.message == "too many candidates (20001 > 20000)"
    assert caught.value.offset is None


def test_count_distinct_patients_in_department_on_the_lamna_dataset(home):
    # The real second failure from the trajectory: a node count across a three-hop
    # path. Department 5 (Oncology) has rooms 16, 17 and 18 holding five patients.
    from byo.db import connect
    from examples.lamna_healthcare.load import load

    load(home)
    connection = connect(home)
    try:
        store = OntologyStore(connection)
        result = execute(
            connection,
            compile_query(
                "MATCH (p:Patients)-[:admittedTo]->(r:Rooms)-[:inDepartment]->(d:Departments)"
                " WHERE d.DepartmentId = 5 RETURN count(DISTINCT p) AS patientCount",
                vocabulary=store.vocabulary(),
            ),
        )
    finally:
        connection.close()

    assert result.columns == ("patientCount",)
    assert result.rows == ((5,),)
