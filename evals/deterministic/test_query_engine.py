"""Grammar and planning tests for the local-ontology query engine (T014).

These tests exercise the compiler only: no SQLite connection is opened, so the
vocabulary fixtures are plain dicts shaped like ``OntologyStore.vocabulary()``.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest

from byo.ontology.query import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    Plan,
    QueryError,
    WhereAnd,
    WhereCompare,
    WhereIsNull,
    WhereNot,
    WhereOr,
    compile_query,
    execute,
    execute_plan,
    explain,
    tokenize,
)

VOCAB = {
    "types": [
        {
            "api_name": "Person",
            "properties": [
                {"name": "name", "is_key": True, "position": 0},
                {"name": "age", "position": 1},
                {"name": "country", "position": 2},
                {"name": "status", "position": 3},
            ],
        },
        {
            "api_name": "BuyingGroup",
            "properties": {
                "name": {"is_key": True, "position": 0},
                "status": {"position": 1},
                "region": {"position": 2},
            },
        },
    ],
    "link_types": [
        {
            "api_name": "MEMBER_OF",
            "source_api_name": "Person",
            "target_api_name": "BuyingGroup",
        },
    ],
}

# The exact query a real ``ontology_ask`` run generated for the Lamna dataset.
# Only the DISTINCT modifier is under test here; the vocabulary mirrors the
# fixture so the shape can be asserted.
HOSPITAL_VOCAB = {
    "types": [
        {"api_name": "VitalSignEquipment", "properties": ["EquipmentId"]},
        {"api_name": "Patients", "properties": ["PatientId"]},
        {"api_name": "Rooms", "properties": ["RoomId"]},
        {"api_name": "Departments", "properties": ["DepartmentName"]},
    ],
    "link_types": [
        {
            "api_name": "assignedToPatient",
            "source_api_name": "VitalSignEquipment",
            "target_api_name": "Patients",
        },
        {
            "api_name": "admittedTo",
            "source_api_name": "Patients",
            "target_api_name": "Rooms",
        },
        {
            "api_name": "inDepartment",
            "source_api_name": "Rooms",
            "target_api_name": "Departments",
        },
    ],
}

HOSPITAL_DISTINCT_QUERY = (
    "MATCH (e:VitalSignEquipment)-[:assignedToPatient]->(p:Patients)"
    "-[:admittedTo]->(r:Rooms)-[:inDepartment]->(d:Departments)"
    " WHERE d.DepartmentName = '外科服务科'"
    " RETURN DISTINCT e"
)


def _compile(text: str, vocabulary: object = VOCAB) -> Plan:
    return compile_query(text, vocabulary=vocabulary)


def _error(text: str, vocabulary: object = VOCAB) -> QueryError:
    with pytest.raises(QueryError) as caught:
        _compile(text, vocabulary)
    return caught.value


def _offset_after(query: str, marker: str, prefix: str) -> int:
    start = query.index(prefix) + len(prefix) if prefix else 0
    return query.index(marker, start)


# -- tokenizer -------------------------------------------------------------


def test_tokenize_identifiers_keep_offsets_and_case() -> None:
    tokens = tokenize("MATCH match Match")
    assert [token.kind for token in tokens] == ["ident", "ident", "ident", "eof"]
    assert [token.text for token in tokens[:3]] == ["MATCH", "match", "Match"]
    assert [token.offset for token in tokens] == [0, 6, 12, 17]


def test_tokenize_punctuation_sequence() -> None:
    tokens = tokenize("a->b<-c-[:MEMBER_OF]-d")
    assert [token.text for token in tokens if token.kind != "eof"] == [
        "a",
        "->",
        "b",
        "<-",
        "c",
        "-",
        "[",
        ":",
        "MEMBER_OF",
        "]",
        "-",
        "d",
    ]


def test_tokenize_literals() -> None:
    tokens = tokenize("1.5 42 -2 'x' \"y\" null")
    assert [(token.kind, token.value) for token in tokens[:-1]] == [
        ("number", 1.5),
        ("number", 42),
        ("punct", "-"),
        ("number", 2),
        ("string", "x"),
        ("string", "y"),
        ("ident", "null"),
    ]


def test_tokenize_comparison_and_brace_punctuation() -> None:
    texts = [token.text for token in tokenize("( ) { } [ ] , . * = <> <= >= < >")]
    assert texts[:11] == ["(", ")", "{", "}", "[", "]", ",", ".", "*", "=", "<>"]
    assert texts[11:14] == ["<=", ">=", "<"]
    assert texts[14] == ">"


def test_tokenize_string_escapes() -> None:
    tokens = tokenize('"O\\"Brien" \'line\\nbreak\'')
    assert tokens[0].value == 'O"Brien'
    assert tokens[1].value == "line\nbreak"


def test_tokenize_skips_line_comments() -> None:
    tokens = tokenize("// note\nMATCH (p:Person)")
    assert tokens[0].text == "MATCH"
    assert tokens[0].offset == len("// note\n")


def test_tokenize_tracks_utf8_byte_offsets() -> None:
    tokens = tokenize('MATCH (p:Person {name: "张三"}) RETURN p.name')
    string = next(token for token in tokens if token.kind == "string")
    assert string.value == "张三"
    assert string.byte_offset == string.offset
    close = next(token for token in tokens if token.text == "}")
    assert close.byte_offset - close.offset == 4
    assert tokens[-1].kind == "eof"
    assert tokens[-1].offset == len('MATCH (p:Person {name: "张三"}) RETURN p.name')


def test_tokenize_eof_byte_offset_counts_bytes() -> None:
    tokens = tokenize('"张三"')
    assert tokens[-1].offset == 4
    assert tokens[-1].byte_offset == 8


def test_tokenize_rejects_unterminated_string() -> None:
    text = 'MATCH (p {name: "oops)'
    with pytest.raises(QueryError) as caught:
        tokenize(text)
    assert caught.value.category == "syntax"
    assert "unterminated string literal" in caught.value.message
    assert caught.value.offset == text.index('"')


def test_tokenize_marks_unexpected_character_as_other() -> None:
    tokens = tokenize("MATCH %")
    assert (tokens[-2].kind, tokens[-2].text, tokens[-2].offset) == ("other", "%", 6)


def test_unexpected_character_in_expression_is_syntax() -> None:
    text = "MATCH (p:Person) RETURN p.name %"
    error = _error(text)
    assert error.category == "syntax"
    assert "unexpected character" in error.message
    assert error.offset == text.index("%")


# -- query length ----------------------------------------------------------


def test_query_length_cap_accepts_exactly_2000_characters() -> None:
    base = "MATCH (p:Person) RETURN p.name"
    text = base + " " * (2000 - len(base))
    assert len(text) == 2000
    assert _compile(text).limit == DEFAULT_LIMIT


def test_query_length_cap_rejects_2001_characters() -> None:
    base = "MATCH (p:Person) RETURN p.name"
    text = base + " " * (2001 - len(base))
    error = _error(text)
    assert error.category == "syntax"
    assert error.offset == 2000
    assert "too long" in error.message


# -- errors ----------------------------------------------------------------


def test_query_error_renders_category_message_and_offset() -> None:
    error = _error("MATCH (p:Person) RETURN")
    assert error.category == "syntax"
    assert error.message == "RETURN requires a projection"
    assert error.offset == len("MATCH (p:Person) RETURN")
    assert str(error) == "syntax: RETURN requires a projection at offset 23"


def test_empty_query_is_a_syntax_error() -> None:
    error = _error("   ")
    assert error.category == "syntax"
    assert error.offset == 0


def test_match_is_required() -> None:
    error = _error("RETURN 1")
    assert error.category == "syntax"
    assert error.message == "MATCH is required"
    assert error.offset == 0


def test_return_is_required() -> None:
    text = "MATCH (p:Person)"
    error = _error(text)
    assert error.message == "RETURN is required"
    assert error.offset == len(text)


def test_return_needs_a_projection() -> None:
    text = "MATCH (p:Person) RETURN"
    error = _error(text)
    assert error.message == "RETURN requires a projection"
    assert error.offset == len(text)


def test_trailing_comma_in_projection_is_syntax() -> None:
    text = "MATCH (p:Person) RETURN p.name,"
    error = _error(text)
    assert error.message == "expected a projection item after ','"
    assert error.offset == len(text)


def test_unclosed_node_is_syntax() -> None:
    text = "MATCH (p:Person RETURN p.name"
    error = _error(text)
    assert error.category == "syntax"
    assert error.offset == text.index("RETURN")


def test_parenthesis_without_comparison_is_syntax() -> None:
    text = "MATCH (p:Person) WHERE (p) RETURN p.name"
    error = _error(text)
    assert error.category == "syntax"
    assert "comparison operator" in error.message


def test_where_cannot_be_empty() -> None:
    text = "MATCH (p:Person) WHERE RETURN p.name"
    error = _error(text)
    assert error.category == "syntax"
    assert error.offset == text.index("RETURN")


# -- vocabulary errors: unknown type vs unknown property vs syntax ----------


def test_unknown_label_is_unknown_type() -> None:
    text = "MATCH (x:Missing) RETURN x.name"
    error = _error(text)
    assert error.category == "unknown type"
    assert error.message == "unknown type 'Missing'"
    assert error.offset == text.index("Missing")


def test_unknown_label_in_pattern_node_is_unknown_type() -> None:
    text = "MATCH (p:Person)-[:MEMBER_OF]->(b:Missing) RETURN p.name"
    error = _error(text)
    assert error.category == "unknown type"
    assert error.offset == text.index("Missing")


def test_unknown_relationship_type_is_unknown_type() -> None:
    text = "MATCH (p:Person)-[:WORKS_AT]->(b:BuyingGroup) RETURN p.name"
    error = _error(text)
    assert error.category == "unknown type"
    assert error.message == "unknown type 'WORKS_AT'"
    assert error.offset == text.index("WORKS_AT")


def test_unknown_property_in_projection_is_unknown_property() -> None:
    text = "MATCH (p:Person) RETURN p.nope"
    error = _error(text)
    assert error.category == "unknown property"
    assert error.message == "unknown property 'nope' on type 'Person'"
    assert error.offset == text.index("nope")


def test_unknown_property_in_where_is_unknown_property() -> None:
    text = "MATCH (p:Person) WHERE p.nope = 1 RETURN p.name"
    error = _error(text)
    assert error.category == "unknown property"
    assert error.offset == text.index("nope")


def test_unknown_property_in_node_pattern_is_unknown_property() -> None:
    text = "MATCH (p:Person {nope: 1}) RETURN p.name"
    error = _error(text)
    assert error.category == "unknown property"
    assert error.offset == text.index("nope")


def test_property_on_unlabelled_node_is_unknown_property() -> None:
    text = "MATCH (p {age: 1}) RETURN p.name"
    error = _error(text)
    assert error.category == "unknown property"
    assert error.message == "unknown property 'age'"
    assert error.offset == text.index("age")


def test_unknown_variable_in_projection_is_syntax() -> None:
    text = "MATCH (p:Person) RETURN q.name"
    error = _error(text)
    assert error.category == "syntax"
    assert error.message == "unknown variable 'q'"
    assert error.offset == text.index("q")


def test_unknown_variable_in_where_is_syntax() -> None:
    text = "MATCH (p:Person) WHERE q.age > 1 RETURN p.name"
    error = _error(text)
    assert error.category == "syntax"
    assert error.message == "unknown variable 'q'"


def test_property_without_name_is_syntax() -> None:
    text = "MATCH (p:Person) RETURN p."
    error = _error(text)
    assert error.category == "syntax"
    assert error.offset == len(text)


# -- contract examples -----------------------------------------------------


def test_contract_example_one_compiles() -> None:
    text = "MATCH (b:BuyingGroup) RETURN b.name, b.status LIMIT 10"
    plan = _compile(text)
    assert [(node.var, node.type, node.props) for node in plan.nodes] == [("b", "BuyingGroup", ())]
    assert plan.rels == ()
    assert [(item.kind, item.var, item.prop) for item in plan.projection] == [
        ("prop", "b", "name"),
        ("prop", "b", "status"),
    ]
    assert (plan.limit, plan.skip, plan.order) == (10, 0, ())
    assert plan.where is None


def test_contract_example_two_compiles() -> None:
    text = (
        'MATCH (p:Person {country: "CN"})-[:MEMBER_OF]->(b:BuyingGroup)'
        ' WHERE b.status = "active" RETURN p.name, b.name ORDER BY p.name'
    )
    plan = _compile(text)
    assert [node.type for node in plan.nodes] == ["Person", "BuyingGroup"]
    assert plan.nodes[0].props == (("country", "CN"),)
    relation = plan.rels[0]
    assert (relation.type, relation.direction, relation.start, relation.end) == (
        "MEMBER_OF",
        "out",
        0,
        1,
    )
    assert isinstance(plan.where, WhereCompare)
    assert (plan.where.left.kind, plan.where.left.var, plan.where.left.prop) == (
        "prop",
        "b",
        "status",
    )
    assert (plan.where.op, plan.where.right.value) == ("=", "active")
    assert [(item.kind, item.var, item.prop) for item in plan.order] == [("prop", "p", "name")]
    assert plan.order[0].desc is False
    assert plan.limit == DEFAULT_LIMIT


def test_contract_example_three_compiles() -> None:
    text = "MATCH (b:BuyingGroup)<-[:MEMBER_OF]-(p:Person) RETURN b.name, count(*) AS people"
    plan = _compile(text)
    assert plan.rels[0].direction == "in"
    assert plan.rels[0].type == "MEMBER_OF"
    assert [(item.kind, item.alias) for item in plan.projection] == [
        ("prop", None),
        ("count", "people"),
    ]
    assert plan.limit == DEFAULT_LIMIT


def test_generated_hospital_distinct_query_compiles() -> None:
    plan = _compile(HOSPITAL_DISTINCT_QUERY, HOSPITAL_VOCAB)
    assert [node.type for node in plan.nodes] == [
        "VitalSignEquipment",
        "Patients",
        "Rooms",
        "Departments",
    ]
    assert [relation.type for relation in plan.rels] == [
        "assignedToPatient",
        "admittedTo",
        "inDepartment",
    ]
    assert plan.distinct is True
    assert [(item.kind, item.var) for item in plan.projection] == [("var", "e")]
    assert isinstance(plan.where, WhereCompare)
    assert (plan.where.left.prop, plan.where.op, plan.where.right.value) == (
        "DepartmentName",
        "=",
        "外科服务科",
    )


def test_contract_example_refusal_set_offsets_to_the_construct() -> None:
    text = (
        'MATCH (p:Person)-[:MEMBER_OF]->(b:BuyingGroup) WHERE b.status = "active"'
        ' RETURN p.name SET p.name = "x"'
    )
    error = _error(text)
    assert error.category == "unsupported"
    assert error.message == "SET is not supported"
    assert error.offset == text.index("SET")


REFUSALS = [
    ("CREATE (b:BuyingGroup)", "CREATE", "CREATE", ""),
    (
        "MATCH (p:Person) CREATE (b:BuyingGroup) RETURN p.name",
        "CREATE",
        "CREATE",
        "MATCH (p:Person) ",
    ),
    (
        "MATCH (p:Person) MERGE (b:BuyingGroup) RETURN p.name",
        "MERGE",
        "MERGE",
        "MATCH (p:Person) ",
    ),
    ("MATCH (p:Person) DELETE p RETURN p.name", "DELETE", "DELETE", "MATCH (p:Person) "),
    (
        "MATCH (p:Person) DETACH DELETE p RETURN p.name",
        "DETACH DELETE",
        "DETACH DELETE",
        "MATCH (p:Person) ",
    ),
    ('MATCH (p:Person) SET p.name = "x" RETURN p.name', "SET", "SET", "MATCH (p:Person) "),
    (
        "MATCH (p:Person) REMOVE p.name RETURN p.name",
        "REMOVE",
        "REMOVE",
        "MATCH (p:Person) ",
    ),
    ("DROP INDEX ontology", "DROP", "DROP", ""),
    (
        "MATCH (p:Person) CALL db.labels() RETURN p.name",
        "CALL",
        "CALL",
        "MATCH (p:Person) ",
    ),
    (
        'MATCH (p:Person) LOAD CSV FROM "f.csv" AS row RETURN p.name',
        "LOAD CSV",
        "LOAD CSV",
        "MATCH (p:Person) ",
    ),
    (
        "MATCH (p:Person) FOREACH (x IN [1] | SET p.name = x) RETURN p.name",
        "FOREACH",
        "FOREACH",
        "MATCH (p:Person) ",
    ),
    ("MATCH (p:Person) WITH p RETURN p.name", "WITH", "WITH", "MATCH (p:Person) "),
    (
        "MATCH (p:Person) UNWIND [1] AS x RETURN p.name",
        "UNWIND",
        "UNWIND",
        "MATCH (p:Person) ",
    ),
    (
        "MATCH (p:Person) RETURN p.name UNION MATCH (b:BuyingGroup) RETURN b.name",
        "UNION",
        "UNION",
        "MATCH (p:Person) RETURN p.name ",
    ),
    (
        "MATCH (p:Person) MATCH (b:BuyingGroup) RETURN p.name",
        "MATCH",
        "second MATCH",
        "MATCH (p:Person) ",
    ),
    (
        "MATCH (p:Person), (b:BuyingGroup) RETURN p.name",
        ",",
        "comma-separated patterns",
        "MATCH (p:Person)",
    ),
    (
        "MATCH (p:Person)-[:MEMBER_OF*]->(b:BuyingGroup) RETURN p.name",
        "*",
        "variable-length",
        "MEMBER_OF",
    ),
    (
        "MATCH (p:Person)-[:MEMBER_OF*1..2]->(b:BuyingGroup) RETURN p.name",
        "*",
        "variable-length",
        "MEMBER_OF",
    ),
    (
        "MATCH (p:Person {age: $age}) RETURN p.name",
        "$",
        "parameters",
        "age: ",
    ),
    (
        "MATCH (p:Person) WHERE p.age > $min RETURN p.name",
        "$",
        "parameters",
        "> ",
    ),
    (
        "MATCH (p:Person) RETURN p.name LIMIT $n",
        "$",
        "parameters",
        "LIMIT ",
    ),
    (
        "MATCH (p:Person) WHERE (p)-[:MEMBER_OF]->(b:BuyingGroup) RETURN p.name",
        "(",
        "pattern predicates",
        "WHERE ",
    ),
    (
        "MATCH (p:Person) WHERE NOT (p)-[:MEMBER_OF]->(b:BuyingGroup) RETURN p.name",
        "(",
        "pattern predicates",
        "WHERE NOT ",
    ),
    (
        "MATCH (p:Person) WHERE EXISTS { MATCH (x:Person) RETURN x } RETURN p.name",
        "EXISTS",
        "subqueries",
        "WHERE ",
    ),
    (
        "MATCH (p:Person) RETURN p.name DISTINCT",
        "DISTINCT",
        "DISTINCT is only supported directly after RETURN",
        "RETURN p.name ",
    ),
    ("OPTIONAL MATCH (p:Person) RETURN p.name", "OPTIONAL", "OPTIONAL", ""),
    (
        "MATCH (p:Person) RETURN p.name GROUP BY p.name",
        "GROUP",
        "GROUP BY",
        "RETURN p.name ",
    ),
    (
        "MATCH (p:Person) RETURN p.name FOO",
        "FOO",
        "unknown keyword",
        "RETURN p.name ",
    ),
    (
        "MATCH (p:Person)->(b:BuyingGroup) RETURN p.name",
        "->",
        "relationship type is required",
        "MATCH (p:Person)",
    ),
    (
        "MATCH (p:Person)-[]->(b:BuyingGroup) RETURN p.name",
        "-[",
        "relationship type is required",
        "MATCH (p:Person)",
    ),
    (
        "MATCH (p:Person)-[r:MEMBER_OF]->(b:BuyingGroup) RETURN p.name",
        "r",
        "relationship variables",
        "MATCH (p:Person)-[",
    ),
    (
        "MATCH (p:Person)-[:MEMBER_OF {since: 1}]-(b:BuyingGroup) RETURN p.name",
        "{",
        "relationship properties",
        "MEMBER_OF ",
    ),
]


@pytest.mark.parametrize(("text", "marker", "construct", "prefix"), REFUSALS)
def test_refused_constructs_are_unsupported_with_offsets(
    text: str, marker: str, construct: str, prefix: str
) -> None:
    error = _error(text)
    assert error.category == "unsupported"
    assert construct in error.message
    assert error.offset == _offset_after(text, marker, prefix)


# -- pattern shapes --------------------------------------------------------


def test_single_node_pattern_is_allowed() -> None:
    plan = _compile("MATCH (b:BuyingGroup) RETURN b.name")
    assert len(plan.nodes) == 1
    assert plan.rels == ()


def test_two_three_and_four_node_chains_compile() -> None:
    for length in (2, 3, 4):
        pattern = "(n0:Person)"
        for index in range(1, length):
            label = "BuyingGroup" if index % 2 else "Person"
            pattern += f"-[:MEMBER_OF]->(n{index}:{label})"
        text = f"MATCH {pattern} RETURN n0.name"
        plan = _compile(text)
        assert len(plan.nodes) == length
        assert len(plan.rels) == length - 1
        assert [rel.direction for rel in plan.rels] == ["out"] * (length - 1)


def test_chain_longer_than_three_relationships_is_refused() -> None:
    text = (
        "MATCH (a:Person)-[:MEMBER_OF]->(b:BuyingGroup)-[:MEMBER_OF]->(c:Person)"
        "-[:MEMBER_OF]->(d:BuyingGroup)-[:MEMBER_OF]->(e:Person) RETURN a.name"
    )
    offset = -1
    for _ in range(4):
        offset = text.index("-[:MEMBER_OF]", offset + 1)
    error = _error(text)
    assert error.category == "unsupported"
    assert "longer than 3 relationships" in error.message
    assert error.offset == offset


def test_undirected_relationship_is_both_directions() -> None:
    plan = _compile("MATCH (b:BuyingGroup)-[:MEMBER_OF]-(p:Person) RETURN b.name")
    assert plan.rels[0].direction == "both"


def test_relationship_directions() -> None:
    outgoing = _compile("MATCH (p:Person)-[:MEMBER_OF]->(b:BuyingGroup) RETURN p.name")
    incoming = _compile("MATCH (b:BuyingGroup)<-[:MEMBER_OF]-(p:Person) RETURN b.name")
    assert outgoing.rels[0].direction == "out"
    assert incoming.rels[0].direction == "in"


def test_pattern_node_properties_keep_literal_types() -> None:
    plan = _compile('MATCH (p:Person {age: 30, status: "active"}) RETURN p.name')
    assert plan.nodes[0].props == (("age", 30), ("status", "active"))


def test_negative_and_boolean_and_null_literals() -> None:
    plan = _compile("MATCH (p:Person {age: -1, status: true}) RETURN p.name")
    assert plan.nodes[0].props == (("age", -1), ("status", True))
    plan = _compile("MATCH (p:Person {status: NULL}) RETURN p.name")
    assert plan.nodes[0].props == (("status", None),)


def test_second_label_is_a_syntax_error() -> None:
    text = "MATCH (p:Person:BuyingGroup) RETURN p.name"
    error = _error(text)
    assert error.category == "syntax"
    assert error.offset == text.index(":", len("MATCH (p:Person"))


def test_keywords_are_case_insensitive() -> None:
    text = (
        'match (b:buyinggroup) where b.STATUS = "active"'
        " return b.name order by b.name desc limit 5 skip 2"
    )
    plan = _compile(text)
    assert plan.nodes[0].type == "BuyingGroup"
    assert plan.limit == 5
    assert plan.skip == 2
    assert plan.order[0].desc is True
    assert plan.projection[0].prop == "name"


def test_labels_and_properties_resolve_case_insensitively() -> None:
    plan = _compile('MATCH (b:BUYINGGROUP {NAME: "x"}) RETURN b.Status')
    assert plan.nodes[0].type == "BuyingGroup"
    assert plan.nodes[0].props == (("name", "x"),)
    assert plan.projection[0].prop == "status"


# -- WHERE -----------------------------------------------------------------


@pytest.mark.parametrize("operator", ["=", "<>", "<", "<=", ">", ">="])
def test_comparison_operators(operator: str) -> None:
    plan = _compile(f"MATCH (p:Person) WHERE p.age {operator} 20 RETURN p.name")
    where = plan.where
    assert isinstance(where, WhereCompare)
    assert where.op == operator
    assert (where.left.kind, where.left.prop) == ("prop", "age")
    assert where.right.value == 20


@pytest.mark.parametrize("expression", ["CONTAINS", "STARTS WITH", "ENDS WITH"])
def test_string_operators(expression: str) -> None:
    plan = _compile(f'MATCH (p:Person) WHERE p.name {expression} "a" RETURN p.name')
    assert isinstance(plan.where, WhereCompare)
    assert plan.where.op == expression


def test_in_list_operator() -> None:
    plan = _compile('MATCH (p:Person) WHERE p.status IN ["active", "paused"] RETURN p.name')
    assert isinstance(plan.where, WhereCompare)
    assert plan.where.op == "IN"
    assert plan.where.right.kind == "list"
    assert plan.where.right.value == ("active", "paused")


def test_is_null_and_is_not_null() -> None:
    plan = _compile("MATCH (p:Person) WHERE p.age IS NULL RETURN p.name")
    assert isinstance(plan.where, WhereIsNull)
    assert plan.where.negated is False
    assert plan.where.operand.kind == "prop"
    plan = _compile("MATCH (p:Person) WHERE p IS NOT NULL RETURN p.name")
    assert isinstance(plan.where, WhereIsNull)
    assert plan.where.negated is True
    assert plan.where.operand.kind == "var"


def test_and_binds_tighter_than_or() -> None:
    plan = _compile(
        'MATCH (p:Person) WHERE p.age > 20 AND p.age < 30 OR p.name = "x" RETURN p.name'
    )
    assert isinstance(plan.where, WhereOr)
    assert len(plan.where.terms) == 2
    first, second = plan.where.terms
    assert isinstance(first, WhereAnd)
    assert len(first.terms) == 2
    assert isinstance(second, WhereCompare)


def test_parentheses_override_precedence() -> None:
    plan = _compile(
        'MATCH (p:Person) WHERE (p.age > 20 OR p.name = "x") AND p.status = "active" RETURN p.name'
    )
    assert isinstance(plan.where, WhereAnd)
    assert isinstance(plan.where.terms[0], WhereOr)
    assert isinstance(plan.where.terms[1], WhereCompare)


def test_not_wraps_the_following_term() -> None:
    plan = _compile('MATCH (p:Person) WHERE NOT p.status = "active" AND p.age > 1 RETURN p.name')
    assert isinstance(plan.where, WhereAnd)
    assert isinstance(plan.where.terms[0], WhereNot)
    assert isinstance(plan.where.terms[0].term, WhereCompare)


def test_property_compared_with_property() -> None:
    plan = _compile("MATCH (p:Person) WHERE p.name = p.country RETURN p.name")
    assert isinstance(plan.where, WhereCompare)
    assert (plan.where.left.kind, plan.where.left.prop) == ("prop", "name")
    assert (plan.where.right.kind, plan.where.right.prop) == ("prop", "country")


# -- projection, order, limit, skip ---------------------------------------


def test_return_star_is_a_single_projection_item() -> None:
    plan = _compile("MATCH (p:Person)-[:MEMBER_OF]->(b:BuyingGroup) RETURN *")
    assert [(item.kind, item.var) for item in plan.projection] == [("star", None)]


def test_return_star_requires_a_named_variable() -> None:
    text = "MATCH (:Person) RETURN *"
    error = _error(text)
    assert error.category == "syntax"
    assert error.offset == text.index("*")


def test_return_variable_and_alias() -> None:
    plan = _compile("MATCH (b:BuyingGroup) RETURN b AS group")
    assert (plan.projection[0].kind, plan.projection[0].var) == ("var", "b")
    assert plan.projection[0].alias == "group"


def test_return_distinct_sets_the_plan_flag() -> None:
    plan = _compile("MATCH (p:Person) RETURN DISTINCT p.name")
    assert plan.distinct is True
    assert [(item.kind, item.var, item.prop) for item in plan.projection] == [
        ("prop", "p", "name")
    ]


def test_return_without_distinct_leaves_the_flag_off() -> None:
    plan = _compile("MATCH (p:Person) RETURN p.name")
    assert plan.distinct is False


def test_return_distinct_is_case_insensitive_and_keeps_aliases() -> None:
    plan = _compile("MATCH (p:Person) RETURN distinct p.name AS name, p.age")
    assert plan.distinct is True
    assert [(item.alias, item.prop) for item in plan.projection] == [
        ("name", "name"),
        (None, "age"),
    ]


def test_return_distinct_requires_a_projection() -> None:
    text = "MATCH (p:Person) RETURN DISTINCT"
    error = _error(text)
    assert error.category == "syntax"
    assert error.message == "RETURN requires a projection"
    assert error.offset == len(text)


def test_count_star_default_and_alias() -> None:
    plan = _compile("MATCH (b:BuyingGroup)-[:MEMBER_OF]-(p:Person) RETURN COUNT(*)")
    assert (plan.projection[0].kind, plan.projection[0].alias) == ("count", None)
    plan = _compile("MATCH (b:BuyingGroup)-[:MEMBER_OF]-(p:Person) RETURN COUNT(*) AS people")
    assert plan.projection[0].alias == "people"


def test_mixed_aggregation_keeps_non_aggregate_items() -> None:
    plan = _compile("MATCH (b:BuyingGroup)-[:MEMBER_OF]-(p:Person) RETURN COUNT(*) AS c, b.status")
    assert [(item.kind, item.alias) for item in plan.projection] == [
        ("count", "c"),
        ("prop", None),
    ]
    assert plan.projection[1].var == "b"
    assert plan.projection[1].prop == "status"


def test_count_of_expression_is_refused() -> None:
    text = "MATCH (p:Person) RETURN COUNT(p.name)"
    error = _error(text)
    assert error.category == "unsupported"
    assert "only COUNT(*)" in error.message
    assert error.offset == text.index("p.name")


def test_count_distinct_variable_parses() -> None:
    plan = _compile("MATCH (p:Person) RETURN COUNT(DISTINCT p)")
    item = plan.projection[0]
    assert (item.kind, item.var, item.prop, item.distinct) == ("count", "p", None, True)


def test_count_distinct_property_is_case_insensitive_and_keeps_the_alias() -> None:
    plan = _compile("MATCH (b:BuyingGroup) RETURN count(distinct b.region) AS regions")
    item = plan.projection[0]
    assert (item.kind, item.var, item.prop, item.alias, item.distinct) == (
        "count",
        "b",
        "region",
        "regions",
        True,
    )
    assert explain(plan) == (
        "MATCH (b:BuyingGroup) RETURN COUNT(DISTINCT b.region) AS regions LIMIT 50"
    )


def test_count_distinct_mixes_with_grouping_and_return_distinct() -> None:
    plan = _compile(
        "MATCH (p:Person) RETURN DISTINCT p.country, COUNT(DISTINCT p.status) AS statuses"
        " ORDER BY p.country"
    )
    assert plan.distinct is True
    assert [(item.kind, item.var, item.prop) for item in plan.projection] == [
        ("prop", "p", "country"),
        ("count", "p", "status"),
    ]
    assert explain(plan) == (
        "MATCH (p:Person) RETURN DISTINCT p.country, COUNT(DISTINCT p.status) AS statuses"
        " ORDER BY p.country LIMIT 50"
    )


def test_count_distinct_star_is_a_syntax_error() -> None:
    text = "MATCH (p:Person) RETURN COUNT(DISTINCT *)"
    error = _error(text)
    assert error.category == "syntax"
    assert "COUNT(DISTINCT *)" in error.message
    assert error.offset == text.index("*")


def test_count_distinct_validates_the_variable() -> None:
    text = "MATCH (p:Person) RETURN COUNT(DISTINCT q)"
    error = _error(text)
    assert error.category == "syntax"
    assert error.message == "unknown variable 'q'"


def test_count_distinct_validates_the_property() -> None:
    text = "MATCH (p:Person) RETURN COUNT(DISTINCT p.missing)"
    error = _error(text)
    assert error.category == "unknown property"
    assert error.message == "unknown property 'missing' on type 'Person'"


def test_unknown_aggregate_is_refused() -> None:
    text = "MATCH (p:Person) RETURN SUM(p.age)"
    error = _error(text)
    assert error.category == "unsupported"
    assert "aggregate function 'SUM'" in error.message
    assert error.offset == text.index("SUM")


def test_default_limit_is_fifty_and_skip_zero() -> None:
    plan = _compile("MATCH (p:Person) RETURN p.name")
    assert (plan.limit, plan.skip) == (DEFAULT_LIMIT, 0)


def test_explicit_limit_is_used() -> None:
    assert _compile("MATCH (p:Person) RETURN p.name LIMIT 10").limit == 10


def test_explicit_limit_is_clamped_to_500() -> None:
    assert _compile("MATCH (p:Person) RETURN p.name LIMIT 999").limit == MAX_LIMIT


def test_skip_follows_limit() -> None:
    plan = _compile("MATCH (p:Person) RETURN p.name LIMIT 3 SKIP 2")
    assert (plan.limit, plan.skip) == (3, 2)


def test_limit_zero_is_allowed() -> None:
    assert _compile("MATCH (p:Person) RETURN p.name LIMIT 0").limit == 0


def test_limit_before_skip_is_required() -> None:
    text = "MATCH (p:Person) RETURN p.name SKIP 2 LIMIT 5"
    error = _error(text)
    assert error.category == "syntax"
    assert "LIMIT must come before SKIP" in error.message
    assert error.offset == text.index("LIMIT")


def test_order_after_limit_is_syntax() -> None:
    text = "MATCH (p:Person) RETURN p.name LIMIT 5 ORDER BY p.name"
    error = _error(text)
    assert error.category == "syntax"
    assert "ORDER BY must come before LIMIT" in error.message
    assert error.offset == text.index("ORDER")


@pytest.mark.parametrize("clause", ["LIMIT -1", "LIMIT 1.5", 'LIMIT "x"', "SKIP x"])
def test_invalid_limit_or_skip_is_syntax(clause: str) -> None:
    error = _error(f"MATCH (p:Person) RETURN p.name {clause}")
    assert error.category == "syntax"
    recorded = clause.split()[0]
    assert error.offset >= len(f"MATCH (p:Person) RETURN p.name {recorded} ")


def test_order_by_multiple_expressions() -> None:
    plan = _compile("MATCH (p:Person) RETURN p.age, p.name ORDER BY p.age DESC, p.name")
    assert [(item.kind, item.prop, item.desc) for item in plan.order] == [
        ("prop", "age", True),
        ("prop", "name", False),
    ]


def test_order_by_alias_resolves_to_projection() -> None:
    plan = _compile("MATCH (p:Person) RETURN p.name AS n ORDER BY n")
    assert (plan.order[0].kind, plan.order[0].alias) == ("alias", "n")


def test_order_by_unknown_alias_is_syntax() -> None:
    text = "MATCH (p:Person) RETURN p.name AS n ORDER BY missing"
    error = _error(text)
    assert error.category == "syntax"
    assert "unknown variable or alias 'missing'" in error.message
    assert error.offset == text.index("missing")


def test_order_by_unknown_property_is_unknown_property() -> None:
    text = "MATCH (p:Person) RETURN p.name ORDER BY p.nope"
    error = _error(text)
    assert error.category == "unknown property"
    assert error.offset == text.index("nope")


def test_order_by_under_aggregation_must_be_projected() -> None:
    text = (
        "MATCH (b:BuyingGroup)-[:MEMBER_OF]-(p:Person) RETURN b.name, COUNT(*) AS c ORDER BY p.age"
    )
    error = _error(text)
    assert error.category == "syntax"
    assert "projected expression" in error.message
    assert error.offset == text.index("p.age")


def test_order_by_projected_property_under_aggregation_is_allowed() -> None:
    plan = _compile(
        "MATCH (b:BuyingGroup)-[:MEMBER_OF]-(p:Person)"
        " RETURN b.name, COUNT(*) AS c ORDER BY b.name DESC"
    )
    assert plan.order[0].desc is True
    assert plan.order[0].prop == "name"


# -- explain ---------------------------------------------------------------


def test_explain_renders_the_contract_example() -> None:
    plan = _compile("MATCH (b:BuyingGroup) RETURN b.name, b.status LIMIT 10")
    assert explain(plan) == "MATCH (b:BuyingGroup) RETURN b.name, b.status LIMIT 10"


def test_explain_renders_pattern_where_and_order() -> None:
    plan = _compile(
        'MATCH (p:Person {country: "CN"})-[:MEMBER_OF]->(b:BuyingGroup)'
        ' WHERE b.status = "active" RETURN p.name, b.name ORDER BY p.name'
    )
    assert explain(plan) == (
        'MATCH (p:Person {country: "CN"})-[:MEMBER_OF]->(b:BuyingGroup)'
        ' WHERE b.status = "active" RETURN p.name, b.name ORDER BY p.name LIMIT 50'
    )


def test_explain_renders_count_and_alias() -> None:
    plan = _compile(
        "MATCH (b:BuyingGroup)<-[:MEMBER_OF]-(p:Person) RETURN b.name, count(*) AS people"
    )
    assert explain(plan) == (
        "MATCH (b:BuyingGroup)<-[:MEMBER_OF]-(p:Person) RETURN b.name, COUNT(*) AS people LIMIT 50"
    )


def test_explain_renders_skip_and_booleans() -> None:
    plan = _compile(
        'MATCH (p:Person) WHERE p.status = "active" AND p.age > 2'
        " RETURN p.name, p.age ORDER BY p.age LIMIT 5 SKIP 1"
    )
    assert explain(plan) == (
        'MATCH (p:Person) WHERE (p.status = "active" AND p.age > 2)'
        " RETURN p.name, p.age ORDER BY p.age LIMIT 5 SKIP 1"
    )


def test_explain_renders_return_distinct() -> None:
    plan = _compile("MATCH (p:Person) RETURN DISTINCT p.country ORDER BY p.country")
    assert explain(plan) == (
        "MATCH (p:Person) RETURN DISTINCT p.country ORDER BY p.country LIMIT 50"
    )


# -- plan shape and vocabulary shapes -------------------------------------


def test_plan_is_a_frozen_dataclass_with_the_documented_fields() -> None:
    plan = _compile("MATCH (p:Person) RETURN p.name")
    assert [field.name for field in dataclasses.fields(Plan)] == [
        "nodes",
        "rels",
        "where",
        "projection",
        "order",
        "limit",
        "skip",
        "distinct",
    ]
    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.limit = 1  # type: ignore[misc]


def test_compile_rejects_non_text() -> None:
    with pytest.raises(TypeError):
        compile_query(b"MATCH (p:Person) RETURN p.name", vocabulary=VOCAB)


def test_store_like_vocabulary_object_is_accepted() -> None:
    store_vocabulary = SimpleNamespace(
        types=[
            SimpleNamespace(
                api_name="Person",
                properties=[
                    SimpleNamespace(name="name", position=0, is_key=True),
                    SimpleNamespace(name="age", position=1, is_key=False),
                ],
            ),
            SimpleNamespace(
                api_name="BuyingGroup",
                properties=[SimpleNamespace(name="name", position=0, is_key=True)],
            ),
        ],
        link_types=[
            SimpleNamespace(
                api_name="MEMBER_OF",
                source_api_name="Person",
                target_api_name="BuyingGroup",
            )
        ],
    )
    plan = _compile(
        "MATCH (p:Person {age: 3})-[:MEMBER_OF]->(b:BuyingGroup) RETURN p.name",
        vocabulary=store_vocabulary,
    )
    assert plan.nodes[0].props == (("age", 3),)
    error = _error(
        "MATCH (p:Person)-[:WORKS_AT]->(b:BuyingGroup) RETURN p.name",
        vocabulary=store_vocabulary,
    )
    assert error.category == "unknown type"


def test_mapping_shorthand_vocabulary() -> None:
    vocabulary = {"Person": ["name", "age"]}
    plan = _compile("MATCH (p:person) RETURN p.name", vocabulary=vocabulary)
    assert plan.nodes[0].type == "Person"
    error = _error("MATCH (p:Person) RETURN p.status", vocabulary=vocabulary)
    assert error.category == "unknown property"


def test_vocabulary_without_link_types_skips_relationship_validation() -> None:
    vocabulary = [
        {"api_name": "Person", "properties": {"name": {}}},
        {"api_name": "BuyingGroup", "properties": {"name": {}}},
    ]
    plan = _compile(
        "MATCH (p:Person)-[:ANYTHING]->(b:BuyingGroup) RETURN p.name",
        vocabulary=vocabulary,
    )
    assert plan.rels[0].type == "ANYTHING"


def test_execution_entry_points_exist() -> None:
    assert execute_plan is execute
    with pytest.raises(TypeError):
        execute(None, "not a plan")  # type: ignore[arg-type]
