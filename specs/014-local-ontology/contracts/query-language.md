# Contract: Ontology Query Language (read-only Cypher subset)

Module: `byo/ontology/query/`. Version 1. The model writes this language; users read it as the evidence behind an answer; the executor turns it into SQL over the ontology tables. Anything outside the grammar is refused before execution with a message naming the construct and the character offset.

## Grammar

```
query      := MATCH pattern [WHERE expr] RETURN [DISTINCT] projection [ORDER BY order (',' order)*] [LIMIT int] [SKIP int]
pattern    := node (rel node)+            # one path, 2..4 nodes
node       := '(' [ident] [':' label] ['{' prop_map '}'] ')'
rel        := '-' ['[' ':' reltype ']'] '->'
            | '<-' ['[' ':' reltype ']'] '-'
            | '-' ['[' ':' reltype ']'] '-'        # undirected, matched both ways
prop_map   := prop (',' prop)*
prop       := ident ':' literal
literal    := string | number | TRUE | FALSE | NULL
expr       := or_expr
or_expr    := and_expr (OR and_expr)*
and_expr   := not_expr (AND not_expr)*
not_expr   := [NOT] atom
atom       := '(' expr ')' | comparison | 'var' 'IS' ['NOT'] 'NULL'
comparison := operand cmp operand
cmp        := '=' | '<>' | '<' | '<=' | '>' | '>=' | CONTAINS | STARTS WITH | ENDS WITH | IN list
operand    := ident ['.' ident] | literal
list       := '[' literal (',' literal)* ']'
projection := proj (',' proj)*
proj       := '*' | ident | ident '.' ident | proj AS ident
            | COUNT '(' '*' ')'
            | COUNT '(' DISTINCT ident ['.' ident] ')'
order      := (ident | ident '.' ident | proj_alias) [ASC | DESC]
```

Keywords are case-insensitive. Identifiers match `[A-Za-z][A-Za-z0-9_]*`. String literals use single or double quotes; numbers are integers or decimals; `TRUE`/`FALSE`/`NULL` are the only bare literals.

## Semantics

- A label resolves against `ontology_object_types.api_name` case-insensitively; an unknown label is `QueryError("unknown type", "unknown type 'X'", offset)`. A property in a map, `WHERE` or projection must be declared on every referenced type, otherwise `unknown property`.
- `{prop: literal}` on a node is an equality filter on that object's properties. `WHERE` supports the comparison operators above over node variables and their scalar properties, plus `IS NULL` / `IS NOT NULL`.
- Relationship patterns are single-hop only. `[:TYPE]` is required; a missing type is `unsupported`. `-->`/`<--` respect direction; bare `-` matches both directions once (a link is not returned twice).
- Projection: a bare variable yields one column named after the variable whose value is the object's key label; `var.prop` yields the property; `*` yields the first key property of each variable; `COUNT(*)` counts matching rows; when it appears beside non-aggregate items the executor groups by those items and emits one row per group. `COUNT(DISTINCT var)` counts the distinct non-null values of the variable in each group, and `COUNT(DISTINCT var.prop)` the distinct non-null property values; both may be mixed with non-aggregate items and with `RETURN DISTINCT` (the aggregate rows are already unique). `COUNT(DISTINCT *)` is a syntax error.
- `AS` renames a column; `ORDER BY` may reference a projection alias or an expression already projected; without `ORDER BY` the row order is unspecified and the tool presents rows as returned.
- `RETURN DISTINCT` drops returned rows whose projected values repeat, keeping the first occurrence in match order. It is a modifier of the returned rows only: pattern matching, grouping and `COUNT(*)` are unchanged, and dedupe happens before `ORDER BY`, `SKIP` and `LIMIT`.
- `LIMIT` defaults to 50 and is clamped to 500; `SKIP` defaults to 0. The executor also stops at 500 rows and sets `truncated = true` when it did.

## Limits

- Query text: 2000 characters maximum.
- Path: one `MATCH` pattern, 2 to 4 nodes, at most 3 relationships.
- Candidate rows per plan: 20000; exceeding it is `QueryError("too broad", ...)` telling the model to add filters or a LIMIT.
- Result rows: 500.

## Refusals (FR-010)

The parser recognises and rejects, with `QueryError("unsupported", ...)` and the offset: `CREATE`, `MERGE`, `DELETE`, `DETACH`, `SET`, `REMOVE`, `DROP`, `CALL`, `LOAD CSV`, `FOREACH`, `WITH`, `UNWIND`, `UNION`, subqueries, `DISTINCT` anywhere except directly after `RETURN` or inside `COUNT(DISTINCT ...)`, `MATCH` with multiple comma-separated patterns, variable-length relationships (`*`, `*1..2`), parameters (`$name`), pattern predicates, and any keyword not listed in the grammar. `COUNT(DISTINCT *)` is `QueryError("syntax", ...)`. The executor contains no write path; there is no code that issues `INSERT`, `UPDATE` or `DELETE` on behalf of a query.

## Error contract

```python
class QueryError(Exception):
    category: str   # "syntax" | "unsupported" | "unknown type" | "unknown property" | "too broad"
    message: str
    offset: int | None
```

`service.ask()` maps it to `OntologyFailure("unsupported query", "<category>: <message> at offset <n>")`, which is what the tool returns and what the dashboard shows.

## Examples

Accepted:

```cypher
MATCH (b:BuyingGroup) RETURN b.name, b.status LIMIT 10
MATCH (p:Person {country: "CN"})-[:MEMBER_OF]->(b:BuyingGroup) WHERE b.status = "active" RETURN p.name, b.name ORDER BY p.name
MATCH (b:BuyingGroup)<-[:MEMBER_OF]-(p:Person) RETURN b.name, count(*) AS people
MATCH (b:BuyingGroup)<-[:MEMBER_OF]-(p:Person) RETURN b.name, COUNT(DISTINCT p) AS people
MATCH (p:Person) RETURN COUNT(DISTINCT p.country) AS countries
MATCH (p:Person)-[:MEMBER_OF]->(b:BuyingGroup) RETURN DISTINCT p.name
```

Refused:

```cypher
MATCH (b:BuyingGroup) SET b.status = "active"          // unsupported: SET at offset 28
MATCH (b:BuyingGroup)-[:MEMBER_OF*1..2]->(x) RETURN x  // unsupported: variable-length relationship
MATCH (b:BuyingGroup) MATCH (p:Person) RETURN b, p      // unsupported: second MATCH
CREATE (b:BuyingGroup {name: "X"})                     // unsupported: CREATE
```

## Plan shape (internal, for tests)

The planner exposes `compile_query(text) -> Plan` where `Plan` is a frozen dataclass (`nodes`, `rels`, `where`, `projection`, `order`, `limit`, `skip`, `distinct`). `Plan` is testable without a database; the executor takes `Plan` plus a connection.
