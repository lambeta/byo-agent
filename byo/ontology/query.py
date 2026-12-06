"""Read-only Cypher subset for the local ontology: tokenizer, planner, executor.

Mechanism: ``compile_query`` turns the text into a ``Plan`` (pattern nodes and
relationships, a boolean ``WHERE`` tree, a projection, an order list, a limit and
a skip). ``execute`` walks the plan with nested loops: each node is a lookup over
``ontology_objects`` (indexed by ``type_id``), each relationship a lookup over
``ontology_links`` (indexed by ``(link_type_id, from_object_id)`` forward and
``(to_object_id, link_type_id)`` backward). ``WHERE`` is evaluated in Python over
the bound objects, so the SQL stays a set of plain indexed reads and there is no
write path in this module.

Rejected alternative: translating the whole plan into one SQL statement. The
subset is small, but a generated JOIN with JSON property filters would be harder
to bound and to explain, and the candidate cap is easier to enforce in the loop.

Rejected alternative: resolving the vocabulary through ``OntologyStore``. The
compiler accepts duck-typed vocabulary entries instead, so grammar tests run
without a database and the store stays the only writer.

Grammar corners made explicit here:

* offsets are 0-based character offsets (the tokenizer also records the UTF-8
  byte offset of each token);
* a single-node pattern is legal (``MATCH (b:BuyingGroup) RETURN b.name``);
  paths longer than four nodes / three relationships are refused;
* labels, relationship types and properties resolve case-insensitively and the
  plan carries the declared spelling;
* ``IS [NOT] NULL`` is accepted on ``var.prop`` as well as on a bare ``var``;
* ``RETURN DISTINCT`` dedupes the projected rows and is a top-level modifier
  only: it does not change which rows match, and ``COUNT(*)`` grouping is
  unaffected;
* ``COUNT(DISTINCT var)`` and ``COUNT(DISTINCT var.prop)`` count distinct
  non-null values inside each aggregation group; ``COUNT(*)`` is unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MAX_QUERY_CHARS = 2000
MAX_NODES = 4
MAX_RELS = 3
MAX_CANDIDATES = 20000
MAX_ROWS = 500
MAX_LIMIT = 500
DEFAULT_LIMIT = 50
DEFAULT_SKIP = 0

_CLAUSE_STOPS = frozenset({"ORDER", "LIMIT", "SKIP", "WHERE", "RETURN"})
_CLAUSE_WORDS = frozenset({"RETURN", "ORDER", "LIMIT", "SKIP", "WHERE", "MATCH", "AS", "BY"})
_AGGREGATES = frozenset(
    {"SUM", "AVG", "MIN", "MAX", "COLLECT", "STDEV", "STDEVP", "PERCENTILECONT", "PERCENTILEDISC"}
)
# Clause-level constructs outside the subset. The value names the construct in
# the refusal message; the parser raises "unsupported" when it meets one where a
# keyword, operand or clause boundary is expected.
_REFUSED = {
    "CREATE": "CREATE",
    "MERGE": "MERGE",
    "DELETE": "DELETE",
    "DETACH": "DETACH",
    "SET": "SET",
    "REMOVE": "REMOVE",
    "DROP": "DROP",
    "CALL": "CALL",
    "FOREACH": "FOREACH",
    "WITH": "WITH",
    "UNWIND": "UNWIND",
    "UNION": "UNION",
    "LOAD": "LOAD",
    "OPTIONAL": "OPTIONAL",
    "EXISTS": "subqueries",
    "HAVING": "HAVING",
    "EXPLAIN": "EXPLAIN",
    "PROFILE": "PROFILE",
    "YIELD": "YIELD",
    "USING": "USING",
    "CASE": "CASE",
    "WHEN": "WHEN",
    "THEN": "THEN",
    "ELSE": "ELSE",
    "END": "END",
    "SHOW": "SHOW",
    "USE": "USE",
    "GROUP": "GROUP BY",
    "OFFSET": "OFFSET",
    "ALTER": "ALTER",
    "RENAME": "RENAME",
    "GRANT": "GRANT",
    "DENY": "DENY",
    "REVOKE": "REVOKE",
}

_TWO_CHAR_PUNCT = ("->", "<-", "<>", "<=", ">=", "..")
_ONE_CHAR_PUNCT = frozenset("(){}[]:,.$*=<>-")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"', "0": "\0"}
_MISSING = object()


class QueryError(Exception):
    """A refused query: what kind of error, the message and where it happened."""

    def __init__(self, category: str, message: str, offset: int | None = None) -> None:
        self.category = category
        self.message = message
        self.offset = offset
        if offset is None:
            rendered = f"{category}: {message}"
        else:
            rendered = f"{category}: {message} at offset {offset}"
        super().__init__(rendered)


@dataclass(frozen=True)
class Token:
    kind: str  # "ident" | "string" | "number" | "punct" | "eof"
    text: str
    value: Any
    offset: int
    end: int
    byte_offset: int


def tokenize(text: str) -> list[Token]:
    """Split query text into tokens, ending with one ``eof`` token.

    ``offset`` is a 0-based character offset (what ``QueryError`` carries);
    ``byte_offset`` is the same position in the UTF-8 encoding of the text.
    """
    if len(text) > MAX_QUERY_CHARS:
        raise QueryError(
            "syntax",
            f"query text is too long ({len(text)} > {MAX_QUERY_CHARS} characters)",
            MAX_QUERY_CHARS,
        )
    byte_offsets = [0] * (len(text) + 1)
    for index, char in enumerate(text):
        byte_offsets[index + 1] = byte_offsets[index] + len(char.encode("utf-8"))

    tokens: list[Token] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char in " \t\r\n":
            index += 1
            continue
        if text.startswith("//", index):
            newline = text.find("\n", index)
            index = length if newline == -1 else newline + 1
            continue
        start = index
        if char.isascii() and char.isalpha():
            index += 1
            while (
                index < length
                and text[index].isascii()
                and (text[index].isalnum() or text[index] == "_")
            ):
                index += 1
            tokens.append(
                Token(
                    "ident",
                    text[start:index],
                    text[start:index],
                    start,
                    index,
                    byte_offsets[start],
                )
            )
            continue
        if char.isdigit():
            index += 1
            while index < length and text[index].isdigit():
                index += 1
            is_float = False
            if index + 1 < length and text[index] == "." and text[index + 1].isdigit():
                is_float = True
                index += 1
                while index < length and text[index].isdigit():
                    index += 1
            raw = text[start:index]
            value: Any = float(raw) if is_float else int(raw)
            tokens.append(Token("number", raw, value, start, index, byte_offsets[start]))
            continue
        if char in "'\"":
            quote = char
            index += 1
            buffer: list[str] = []
            while index < length:
                current = text[index]
                if current == "\\" and index + 1 < length:
                    buffer.append(_ESCAPES.get(text[index + 1], text[index + 1]))
                    index += 2
                    continue
                if current == quote:
                    index += 1
                    break
                buffer.append(current)
                index += 1
            else:
                raise QueryError("syntax", "unterminated string literal", start)
            tokens.append(
                Token(
                    "string",
                    text[start:index],
                    "".join(buffer),
                    start,
                    index,
                    byte_offsets[start],
                )
            )
            continue
        matched = None
        for punct in _TWO_CHAR_PUNCT:
            if text.startswith(punct, index):
                matched = punct
                break
        if matched is not None:
            index += 2
            tokens.append(Token("punct", matched, matched, start, index, byte_offsets[start]))
            continue
        if char in _ONE_CHAR_PUNCT:
            index += 1
            tokens.append(Token("punct", char, char, start, index, byte_offsets[start]))
            continue
        # Characters outside the subset are tokenized, not rejected: the parser
        # knows which construct they belong to and reports a better error than
        # the tokenizer could (for example FOREACH's '|').
        index += 1
        tokens.append(Token("other", char, char, start, index, byte_offsets[start]))
    tokens.append(Token("eof", "", None, length, length, byte_offsets[length]))
    return tokens


@dataclass(frozen=True)
class Node:
    var: str | None
    type: str | None
    props: tuple[tuple[str, Any], ...]
    offset: int


@dataclass(frozen=True)
class Rel:
    type: str
    direction: str  # "out" | "in" | "both"
    start: int  # index of the node the pattern starts from
    end: int  # index of the node the pattern reaches
    offset: int


@dataclass(frozen=True)
class Projection:
    kind: str  # "star" | "var" | "prop" | "count"
    var: str | None = None
    prop: str | None = None
    alias: str | None = None
    offset: int = 0
    prop_offset: int | None = None
    distinct: bool = False  # only meaningful for kind == "count"


@dataclass(frozen=True)
class OrderItem:
    kind: str  # "alias" | "var" | "prop" (a raw "name" is resolved at compile time)
    var: str | None = None
    prop: str | None = None
    alias: str | None = None
    desc: bool = False
    offset: int = 0
    prop_offset: int | None = None


@dataclass(frozen=True)
class Operand:
    kind: str  # "var" | "prop" | "literal" | "list"
    var: str | None = None
    prop: str | None = None
    value: Any = None
    offset: int = 0


@dataclass(frozen=True)
class WhereAnd:
    terms: tuple[Any, ...]


@dataclass(frozen=True)
class WhereOr:
    terms: tuple[Any, ...]


@dataclass(frozen=True)
class WhereNot:
    term: Any


@dataclass(frozen=True)
class WhereCompare:
    left: Operand
    op: str
    right: Operand


@dataclass(frozen=True)
class WhereIsNull:
    operand: Operand
    negated: bool


Where = WhereAnd | WhereOr | WhereNot | WhereCompare | WhereIsNull


@dataclass(frozen=True)
class Plan:
    nodes: tuple[Node, ...]
    rels: tuple[Rel, ...]
    where: Where | None
    projection: tuple[Projection, ...]
    order: tuple[OrderItem, ...]
    limit: int = DEFAULT_LIMIT
    skip: int = DEFAULT_SKIP
    distinct: bool = False


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool = False


@dataclass(frozen=True)
class _TypeInfo:
    api_name: str
    properties: dict[str, str]
    key_props: tuple[str, ...]


@dataclass(frozen=True)
class _LinkInfo:
    api_name: str
    source: str | None = None
    target: str | None = None


@dataclass(frozen=True)
class _Vocab:
    types: dict[str, _TypeInfo]
    links: dict[str, _LinkInfo] | None


def _property_table(raw: Any) -> tuple[dict[str, str], tuple[str, ...]]:
    specs: list[tuple[str, bool, int]] = []
    if isinstance(raw, Mapping):
        for position, (name, spec) in enumerate(raw.items()):
            is_key = False
            place = position
            if isinstance(spec, Mapping):
                is_key = bool(spec.get("is_key"))
                place = int(spec.get("position", position))
            elif isinstance(spec, bool):
                is_key = spec
            specs.append((str(name), is_key, place))
    elif raw is not None:
        for position, entry in enumerate(raw):
            if isinstance(entry, str):
                specs.append((entry, False, position))
                continue
            if isinstance(entry, Mapping):
                name = entry.get("name")
                if not isinstance(name, str):
                    continue
                specs.append(
                    (name, bool(entry.get("is_key")), int(entry.get("position", position)))
                )
                continue
            name = getattr(entry, "name", None)
            if not isinstance(name, str):
                continue
            specs.append(
                (
                    name,
                    bool(getattr(entry, "is_key", False)),
                    int(getattr(entry, "position", position)),
                )
            )
    properties: dict[str, str] = {}
    keys: list[tuple[int, str]] = []
    for name, is_key, position in specs:
        properties.setdefault(name.casefold(), name)
        if is_key:
            keys.append((position, name))
    keys.sort()
    return properties, tuple(name for _, name in keys)


def _parse_type_entry(entry: Any, index: int) -> _TypeInfo | None:
    del index
    if isinstance(entry, str):
        return _TypeInfo(entry, {}, ())
    if isinstance(entry, Mapping):
        api_name = entry.get("api_name") or entry.get("name")
        if not isinstance(api_name, str) or not api_name:
            return None
        raw = entry.get("properties")
        if raw is None:
            raw = entry.get("props")
    else:
        api_name = getattr(entry, "api_name", None) or getattr(entry, "name", None)
        if not isinstance(api_name, str) or not api_name:
            return None
        raw = getattr(entry, "properties", None)
        if raw is None:
            raw = getattr(entry, "props", None)
    properties, key_props = _property_table(raw)
    return _TypeInfo(api_name, properties, key_props)


def _parse_link_entry(entry: Any) -> _LinkInfo | None:
    if isinstance(entry, Mapping):
        api_name = entry.get("api_name") or entry.get("name")
        source = entry.get("source") or entry.get("source_api_name") or entry.get("source_type")
        target = entry.get("target") or entry.get("target_api_name") or entry.get("target_type")
    else:
        api_name = getattr(entry, "api_name", None) or getattr(entry, "name", None)
        source = getattr(entry, "source_api_name", None) or getattr(entry, "source", None)
        target = getattr(entry, "target_api_name", None) or getattr(entry, "target", None)
    if not isinstance(api_name, str) or not api_name:
        return None
    return _LinkInfo(
        api_name,
        source if isinstance(source, str) else None,
        target if isinstance(target, str) else None,
    )


def _normalize_vocabulary(vocabulary: Any) -> _Vocab:
    if vocabulary is None:
        return _Vocab(types={}, links=None)
    link_raw: Any = _MISSING
    if isinstance(vocabulary, Mapping):
        if "types" in vocabulary or "link_types" in vocabulary:
            type_raw = vocabulary.get("types") or ()
            link_raw = vocabulary.get("link_types", _MISSING)
        else:
            type_raw = [
                {"api_name": name, "properties": properties}
                for name, properties in vocabulary.items()
            ]
    elif hasattr(vocabulary, "types"):
        type_raw = vocabulary.types
        link_raw = getattr(vocabulary, "link_types", _MISSING)
    else:
        type_raw = vocabulary
    types: dict[str, _TypeInfo] = {}
    for entry in type_raw or ():
        parsed = _parse_type_entry(entry, 0)
        if parsed is not None:
            types[parsed.api_name.casefold()] = parsed
    links: dict[str, _LinkInfo] | None = None
    if link_raw is not _MISSING and link_raw is not None:
        links = {}
        for entry in link_raw:
            parsed_link = _parse_link_entry(entry)
            if parsed_link is not None:
                links[parsed_link.api_name.casefold()] = parsed_link
    return _Vocab(types=types, links=links)


class _Parser:
    def __init__(self, tokens: list[Token], vocab: _Vocab) -> None:
        self._tokens = tokens
        self._vocab = vocab
        self._pos = 0

    # -- token helpers -----------------------------------------------------

    def _peek(self, ahead: int = 0) -> Token:
        index = self._pos + ahead
        if index >= len(self._tokens):
            return self._tokens[-1]
        return self._tokens[index]

    def _next(self) -> Token:
        token = self._peek()
        if token.kind != "eof":
            self._pos += 1
        return token

    def _at_word(self, word: str) -> bool:
        token = self._peek()
        return token.kind == "ident" and token.text.upper() == word

    def _at_punct(self, text: str) -> bool:
        token = self._peek()
        return token.kind == "punct" and token.text == text

    def _refuse(self, token: Token) -> bool:
        if token.kind != "ident":
            return False
        word = token.text.upper()
        if word == "DISTINCT":
            raise QueryError(
                "unsupported",
                "DISTINCT is only supported directly after RETURN",
                token.offset,
            )
        construct = _REFUSED.get(word)
        if construct is None:
            return False
        following = self._peek(1)
        if word == "LOAD":
            construct = (
                "LOAD CSV"
                if following.kind == "ident" and following.text.upper() == "CSV"
                else "LOAD"
            )
        elif word == "DETACH":
            construct = (
                "DETACH DELETE"
                if following.kind == "ident" and following.text.upper() == "DELETE"
                else "DETACH"
            )
        elif word == "MATCH":
            construct = "second MATCH"
        raise QueryError("unsupported", f"{construct} is not supported", token.offset)

    def _unexpected(self, token: Token, expected: str) -> None:
        if self._refuse(token):
            return
        if token.kind == "eof":
            raise QueryError("syntax", f"expected {expected}, found end of query", token.offset)
        if token.kind == "other":
            raise QueryError("syntax", f"unexpected character {token.text!r}", token.offset)
        raise QueryError("syntax", f"expected {expected}, found '{token.text}'", token.offset)

    def _expect_punct(self, text: str) -> Token:
        token = self._peek()
        if token.kind != "punct" or token.text != text:
            self._unexpected(token, f"'{text}'")
        return self._next()

    def _expect_ident(self, what: str) -> Token:
        token = self._peek()
        if token.kind != "ident":
            self._unexpected(token, what)
        return self._next()

    # -- query -------------------------------------------------------------

    def parse(self) -> Plan:
        first = self._peek()
        if first.kind == "eof":
            raise QueryError("syntax", "query is empty", 0)
        if not self._at_word("MATCH") and not self._refuse(first):
            raise QueryError("syntax", "MATCH is required", first.offset)
        self._next()
        nodes, rels = self._parse_pattern()
        where: Where | None = None
        if self._at_word("WHERE"):
            self._next()
            where = self._parse_expr()
        if self._at_word("MATCH"):
            raise QueryError("unsupported", "second MATCH is not supported", self._peek().offset)
        if not self._at_word("RETURN"):
            tail = self._peek()
            if not self._refuse(tail):
                raise QueryError("syntax", "RETURN is required", tail.offset)
        self._next()
        distinct = False
        if self._at_word("DISTINCT"):
            self._next()
            distinct = True
        projection = self._parse_projection()
        order: tuple[OrderItem, ...] = ()
        if self._at_word("ORDER"):
            order = self._parse_order()
        limit = DEFAULT_LIMIT
        if self._at_word("LIMIT"):
            limit = min(self._parse_count("LIMIT"), MAX_LIMIT)
            if self._at_word("ORDER"):
                raise QueryError(
                    "syntax",
                    "ORDER BY must come before LIMIT",
                    self._peek().offset,
                )
        skip = DEFAULT_SKIP
        if self._at_word("SKIP"):
            skip = self._parse_count("SKIP")
            if self._at_word("ORDER"):
                raise QueryError(
                    "syntax",
                    "ORDER BY must come before LIMIT",
                    self._peek().offset,
                )
            if self._at_word("LIMIT"):
                raise QueryError("syntax", "LIMIT must come before SKIP", self._peek().offset)
        tail = self._peek()
        if tail.kind != "eof":
            self._refuse(tail)
            if tail.kind == "other":
                raise QueryError("syntax", f"unexpected character {tail.text!r}", tail.offset)
            if tail.kind == "ident":
                raise QueryError("unsupported", f"unknown keyword '{tail.text}'", tail.offset)
            raise QueryError("syntax", f"unexpected '{tail.text}'", tail.offset)

        vars_by_name: dict[str, Node] = {}
        for node in nodes:
            if node.var is not None and node.var not in vars_by_name:
                vars_by_name[node.var] = node
        if where is not None:
            where = self._validate_expr(where, vars_by_name)
        projection = self._validate_projection(projection, vars_by_name)
        has_count = any(item.kind == "count" for item in projection)
        order = self._resolve_order(order, projection, vars_by_name, has_count)
        return Plan(
            nodes=nodes,
            rels=rels,
            where=where,
            projection=projection,
            order=order,
            limit=limit,
            skip=skip,
            distinct=distinct,
        )

    def _parse_count(self, keyword: str) -> int:
        self._next()
        token = self._peek()
        if token.kind == "punct" and token.text == "$":
            raise QueryError("unsupported", "parameters are not supported", token.offset)
        if token.kind == "punct" and token.text == "-":
            raise QueryError("syntax", f"{keyword} must be a non-negative integer", token.offset)
        if token.kind != "number" or not isinstance(token.value, int):
            raise QueryError("syntax", f"{keyword} must be a non-negative integer", token.offset)
        self._next()
        return int(token.value)

    # -- pattern -----------------------------------------------------------

    def _parse_pattern(self) -> tuple[tuple[Node, ...], tuple[Rel, ...]]:
        nodes = [self._parse_node()]
        rels: list[Rel] = []
        while True:
            token = self._peek()
            if token.kind == "punct" and token.text in ("-", "<-", "->"):
                if len(rels) >= MAX_RELS:
                    raise QueryError(
                        "unsupported",
                        f"paths longer than {MAX_RELS} relationships are not supported",
                        token.offset,
                    )
                relation, direction = self._parse_rel()
                node = self._parse_node()
                nodes.append(node)
                if len(nodes) > MAX_NODES:
                    raise QueryError(
                        "unsupported",
                        f"paths longer than {MAX_NODES} nodes are not supported",
                        node.offset,
                    )
                rels.append(
                    Rel(
                        type=relation,
                        direction=direction,
                        start=len(nodes) - 2,
                        end=len(nodes) - 1,
                        offset=token.offset,
                    )
                )
            elif token.kind == "punct" and token.text == ",":
                raise QueryError(
                    "unsupported", "comma-separated patterns are not supported", token.offset
                )
            else:
                break
        return tuple(nodes), tuple(rels)

    def _parse_node(self) -> Node:
        open_token = self._peek()
        if open_token.kind != "punct" or open_token.text != "(":
            self._unexpected(open_token, "'('")
        self._next()
        var: str | None = None
        if self._peek().kind == "ident":
            var = self._next().text
        label: str | None = None
        label_token: Token | None = None
        if self._at_punct(":"):
            self._next()
            label_token = self._peek()
            if label_token.kind != "ident":
                self._unexpected(label_token, "a label after ':'")
            label = self._next().text
        raw_props: tuple[tuple[Token, Any], ...] = ()
        if self._at_punct("{"):
            raw_props = self._parse_prop_map()
        close = self._peek()
        if close.kind != "punct" or close.text != ")":
            self._unexpected(close, "')'")
        self._next()

        info: _TypeInfo | None = None
        canonical_type: str | None = None
        if label_token is not None and label is not None:
            info = self._vocab.types.get(label.casefold())
            if info is None:
                raise QueryError("unknown type", f"unknown type '{label}'", label_token.offset)
            canonical_type = info.api_name
        props: list[tuple[str, Any]] = []
        for key_token, value in raw_props:
            if info is None:
                raise QueryError(
                    "unknown property", f"unknown property '{key_token.text}'", key_token.offset
                )
            canonical_prop = info.properties.get(key_token.text.casefold())
            if canonical_prop is None:
                raise QueryError(
                    "unknown property",
                    f"unknown property '{key_token.text}' on type '{info.api_name}'",
                    key_token.offset,
                )
            props.append((canonical_prop, value))
        return Node(var=var, type=canonical_type, props=tuple(props), offset=open_token.offset)

    def _parse_prop_map(self) -> tuple[tuple[Token, Any], ...]:
        self._next()  # "{"
        items: list[tuple[Token, Any]] = []
        while True:
            token = self._peek()
            if token.kind != "ident":
                self._unexpected(token, "a property name")
            name_token = self._next()
            colon = self._peek()
            if colon.kind != "punct" or colon.text != ":":
                self._unexpected(colon, "':'")
            self._next()
            items.append((name_token, self._parse_literal()))
            token = self._peek()
            if token.kind == "punct" and token.text == ",":
                self._next()
                continue
            if token.kind == "punct" and token.text == "}":
                self._next()
                break
            self._unexpected(token, "'}'")
        return tuple(items)

    def _parse_rel(self) -> tuple[str, str]:
        start_token = self._peek()
        leading = self._next()
        if leading.kind == "punct" and leading.text == "->":
            raise QueryError("unsupported", "relationship type is required", start_token.offset)
        leftwards = leading.text == "<-"
        if not self._at_punct("["):
            raise QueryError("unsupported", "relationship type is required", start_token.offset)
        self._next()
        first = self._peek()
        if first.kind != "punct" or first.text != ":":
            if first.kind == "ident":
                raise QueryError(
                    "unsupported", "relationship variables are not supported", first.offset
                )
            raise QueryError("unsupported", "relationship type is required", start_token.offset)
        self._next()
        type_token = self._peek()
        if type_token.kind != "ident":
            raise QueryError("unsupported", "relationship type is required", start_token.offset)
        self._next()
        rel_type = type_token.text
        star = self._peek()
        if star.kind == "punct" and star.text == "*":
            raise QueryError(
                "unsupported", "variable-length relationships are not supported", star.offset
            )
        if self._at_punct("{"):
            raise QueryError(
                "unsupported",
                "relationship properties are not supported",
                self._peek().offset,
            )
        close = self._peek()
        if close.kind != "punct" or close.text != "]":
            self._unexpected(close, "']'")
        self._next()
        tail = self._peek()
        if tail.kind == "punct" and tail.text == "->":
            self._next()
            if leftwards:
                raise QueryError("syntax", "a relationship cannot point both ways", tail.offset)
            direction = "out"
        elif tail.kind == "punct" and tail.text == "-":
            self._next()
            direction = "in" if leftwards else "both"
        else:
            self._unexpected(tail, "'-' or '->'")
        if self._vocab.links is not None:
            link_info = self._vocab.links.get(rel_type.casefold())
            if link_info is None:
                raise QueryError("unknown type", f"unknown type '{rel_type}'", type_token.offset)
            rel_type = link_info.api_name
        return rel_type, direction

    # -- literals and expressions -----------------------------------------

    def _parse_literal(self) -> Any:
        token = self._peek()
        if token.kind in ("string", "number"):
            self._next()
            return token.value
        if token.kind == "punct" and token.text == "-":
            self._next()
            number = self._peek()
            if number.kind != "number":
                raise QueryError("syntax", "expected a number after '-'", number.offset)
            self._next()
            return -number.value
        if token.kind == "ident":
            word = token.text.upper()
            if word in ("TRUE", "FALSE", "NULL"):
                self._next()
                return {"TRUE": True, "FALSE": False, "NULL": None}[word]
            self._refuse(token)
            raise QueryError("syntax", f"expected a literal, found '{token.text}'", token.offset)
        if token.kind == "punct" and token.text == "$":
            raise QueryError("unsupported", "parameters are not supported", token.offset)
        self._unexpected(token, "a literal")
        raise AssertionError("unreachable")

    def _parse_expr(self) -> Where:
        return self._parse_or()

    def _parse_or(self) -> Where:
        terms = [self._parse_and()]
        while self._at_word("OR"):
            self._next()
            terms.append(self._parse_and())
        if len(terms) == 1:
            return terms[0]
        return WhereOr(tuple(terms))

    def _parse_and(self) -> Where:
        terms = [self._parse_not()]
        while self._at_word("AND"):
            self._next()
            terms.append(self._parse_not())
        if len(terms) == 1:
            return terms[0]
        return WhereAnd(tuple(terms))

    def _parse_not(self) -> Where:
        if self._at_word("NOT"):
            self._next()
            return WhereNot(self._parse_not())
        return self._parse_atom()

    def _parse_atom(self) -> Where:
        token = self._peek()
        if token.kind == "punct" and token.text == "$":
            raise QueryError("unsupported", "parameters are not supported", token.offset)
        if token.kind == "punct" and token.text == "{":
            raise QueryError("unsupported", "subqueries are not supported", token.offset)
        if token.kind == "punct" and token.text == "[":
            raise QueryError("syntax", "a list is only allowed after IN", token.offset)
        if token.kind == "punct" and token.text == "(":
            if self._looks_like_pattern_predicate():
                raise QueryError(
                    "unsupported", "pattern predicates are not supported", token.offset
                )
            self._next()
            inner = self._parse_expr()
            close = self._peek()
            if close.kind != "punct" or close.text != ")":
                self._unexpected(close, "')'")
            self._next()
            following = self._peek()
            if following.kind == "punct" and following.text in ("-", "<-", "->"):
                raise QueryError(
                    "unsupported", "pattern predicates are not supported", token.offset
                )
            return inner
        if token.kind == "ident" and token.text.upper() in _CLAUSE_WORDS:
            raise QueryError(
                "syntax", f"expected an expression, found '{token.text}'", token.offset
            )
        left = self._parse_operand()
        if self._at_word("IS"):
            self._next()
            negated = False
            if self._at_word("NOT"):
                self._next()
                negated = True
            if not self._at_word("NULL"):
                self._unexpected(self._peek(), "NULL")
            self._next()
            return WhereIsNull(left, negated)
        operator = self._parse_comparison_op()
        if operator is None:
            self._unexpected(self._peek(), "a comparison operator")
        right = self._parse_list() if operator == "IN" else self._parse_operand()
        return WhereCompare(left, operator, right)

    def _parse_operand(self) -> Operand:
        token = self._peek()
        if token.kind == "punct" and token.text == "$":
            raise QueryError("unsupported", "parameters are not supported", token.offset)
        if token.kind in ("string", "number"):
            self._next()
            return Operand("literal", value=token.value, offset=token.offset)
        if token.kind == "punct" and token.text == "-":
            return Operand("literal", value=self._parse_literal(), offset=token.offset)
        if token.kind == "ident":
            word = token.text.upper()
            if word in ("TRUE", "FALSE", "NULL"):
                return Operand("literal", value=self._parse_literal(), offset=token.offset)
            self._refuse(token)
            name = self._next().text
            if self._at_punct("."):
                self._next()
                prop_token = self._expect_ident("a property name")
                return Operand("prop", var=name, prop=prop_token.text, offset=prop_token.offset)
            return Operand("var", var=name, offset=token.offset)
        if token.kind == "punct" and token.text == "{":
            raise QueryError("unsupported", "subqueries are not supported", token.offset)
        self._unexpected(token, "an expression")
        raise AssertionError("unreachable")

    def _parse_comparison_op(self) -> str | None:
        token = self._peek()
        if token.kind == "punct" and token.text in ("=", "<>", "<", "<=", ">", ">="):
            self._next()
            return token.text
        if token.kind != "ident":
            return None
        word = token.text.upper()
        if word == "CONTAINS":
            self._next()
            return "CONTAINS"
        if word in ("STARTS", "ENDS"):
            self._next()
            if not self._at_word("WITH"):
                self._unexpected(self._peek(), "WITH")
            self._next()
            return "STARTS WITH" if word == "STARTS" else "ENDS WITH"
        if word == "IN":
            self._next()
            return "IN"
        return None

    def _parse_list(self) -> Operand:
        open_token = self._peek()
        if open_token.kind != "punct" or open_token.text != "[":
            self._unexpected(open_token, "'[' after IN")
        self._next()
        values: list[Any] = []
        if self._at_punct("]"):
            self._next()
            return Operand("list", value=(), offset=open_token.offset)
        while True:
            values.append(self._parse_literal())
            token = self._peek()
            if token.kind == "punct" and token.text == ",":
                self._next()
                continue
            if token.kind == "punct" and token.text == "]":
                self._next()
                break
            self._unexpected(token, "']'")
        return Operand("list", value=tuple(values), offset=open_token.offset)

    def _looks_like_pattern_predicate(self) -> bool:
        following = self._peek(1)
        if following.kind == "punct" and following.text == ":":
            return True
        if following.kind == "ident":
            after = self._peek(2)
            if after.kind == "punct" and after.text in (":", "{"):
                return True
        depth = 0
        index = self._pos
        while index < len(self._tokens):
            token = self._tokens[index]
            if token.kind == "eof":
                return False
            if token.kind == "punct" and token.text == "(":
                depth += 1
            elif token.kind == "punct" and token.text == ")":
                depth -= 1
                if depth == 0:
                    after = (
                        self._tokens[index + 1]
                        if index + 1 < len(self._tokens)
                        else self._tokens[-1]
                    )
                    return after.kind == "punct" and after.text in ("-", "<-", "->")
            index += 1
        return False

    # -- projection and ordering ------------------------------------------

    def _parse_projection(self) -> tuple[Projection, ...]:
        items: list[Projection] = []
        while True:
            token = self._peek()
            if token.kind == "ident":
                self._refuse(token)
            if token.kind == "eof" or (
                token.kind == "ident" and token.text.upper() in _CLAUSE_STOPS
            ):
                raise QueryError("syntax", "RETURN requires a projection", token.offset)
            items.append(self._parse_projection_item())
            if self._at_punct(","):
                self._next()
                following = self._peek()
                if following.kind == "eof" or (
                    following.kind == "ident" and following.text.upper() in _CLAUSE_STOPS
                ):
                    raise QueryError(
                        "syntax", "expected a projection item after ','", following.offset
                    )
                continue
            break
        return tuple(items)

    def _parse_projection_item(self) -> Projection:
        token = self._peek()
        if token.kind == "punct" and token.text == "*":
            self._next()
            return Projection(kind="star", offset=token.offset)
        if token.kind != "ident":
            self._unexpected(token, "a projection item")
        name_token = self._next()
        upper = name_token.text.upper()
        if upper == "COUNT" and self._at_punct("("):
            self._next()
            inner = self._peek()
            if inner.kind == "ident" and inner.text.upper() == "DISTINCT":
                self._next()
                value = self._peek()
                if value.kind == "punct" and value.text == "*":
                    raise QueryError(
                        "syntax",
                        "COUNT(DISTINCT *) is not supported; name a variable or property",
                        value.offset,
                    )
                if value.kind != "ident":
                    self._unexpected(value, "a variable after COUNT(DISTINCT")
                var_token = self._next()
                prop: str | None = None
                prop_offset: int | None = None
                if self._at_punct("."):
                    self._next()
                    prop_token = self._expect_ident("a property name")
                    prop = prop_token.text
                    prop_offset = prop_token.offset
                close = self._peek()
                if close.kind != "punct" or close.text != ")":
                    self._unexpected(close, "')'")
                self._next()
                return Projection(
                    kind="count",
                    var=var_token.text,
                    prop=prop,
                    alias=self._parse_alias(),
                    offset=name_token.offset,
                    prop_offset=prop_offset,
                    distinct=True,
                )
            if inner.kind != "punct" or inner.text != "*":
                raise QueryError(
                    "unsupported",
                    "only COUNT(*) or COUNT(DISTINCT <variable>) is supported",
                    inner.offset,
                )
            self._next()
            close = self._peek()
            if close.kind != "punct" or close.text != ")":
                self._unexpected(close, "')'")
            self._next()
            return Projection(
                kind="count",
                alias=self._parse_alias(),
                offset=name_token.offset,
            )
        if upper in _AGGREGATES and self._at_punct("("):
            raise QueryError(
                "unsupported",
                f"aggregate function '{upper}' is not supported",
                name_token.offset,
            )
        prop: str | None = None
        prop_offset: int | None = None
        if self._at_punct("."):
            self._next()
            prop_token = self._expect_ident("a property name")
            prop = prop_token.text
            prop_offset = prop_token.offset
        return Projection(
            kind="prop" if prop is not None else "var",
            var=name_token.text,
            prop=prop,
            alias=self._parse_alias(),
            offset=name_token.offset,
            prop_offset=prop_offset,
        )

    def _parse_alias(self) -> str | None:
        if not self._at_word("AS"):
            return None
        self._next()
        token = self._peek()
        if token.kind != "ident":
            self._unexpected(token, "an alias after AS")
        return self._next().text

    def _parse_order(self) -> tuple[OrderItem, ...]:
        self._next()  # ORDER
        if not self._at_word("BY"):
            self._unexpected(self._peek(), "BY")
        self._next()
        items: list[OrderItem] = []
        while True:
            token = self._peek()
            if token.kind != "ident":
                self._unexpected(token, "an expression to order by")
            name = self._next().text
            prop: str | None = None
            prop_offset: int | None = None
            if self._at_punct("."):
                self._next()
                prop_token = self._expect_ident("a property name")
                prop = prop_token.text
                prop_offset = prop_token.offset
            desc = False
            if self._at_word("ASC"):
                self._next()
            elif self._at_word("DESC"):
                self._next()
                desc = True
            items.append(
                OrderItem(
                    kind="prop" if prop is not None else "name",
                    var=name,
                    prop=prop,
                    desc=desc,
                    offset=token.offset,
                    prop_offset=prop_offset,
                )
            )
            if self._at_punct(","):
                self._next()
                continue
            break
        return tuple(items)

    # -- validation --------------------------------------------------------

    def _canonical_property(self, node: Node, name: str, offset: int) -> str:
        if node.type is None:
            raise QueryError("unknown property", f"unknown property '{name}'", offset)
        info = self._vocab.types.get(node.type.casefold())
        canonical = info.properties.get(name.casefold()) if info is not None else None
        if canonical is None:
            raise QueryError(
                "unknown property",
                f"unknown property '{name}' on type '{node.type}'",
                offset,
            )
        return canonical

    def _validate_operand(self, operand: Operand, vars_by_name: dict[str, Node]) -> Operand:
        if operand.kind in ("literal", "list"):
            return operand
        if operand.var is None or operand.var not in vars_by_name:
            raise QueryError("syntax", f"unknown variable '{operand.var}'", operand.offset)
        if operand.kind == "var":
            return operand
        canonical = self._canonical_property(
            vars_by_name[operand.var], operand.prop or "", operand.offset
        )
        return Operand("prop", var=operand.var, prop=canonical, offset=operand.offset)

    def _validate_expr(self, expr: Any, vars_by_name: dict[str, Node]) -> Where:
        if isinstance(expr, WhereAnd):
            return WhereAnd(tuple(self._validate_expr(term, vars_by_name) for term in expr.terms))
        if isinstance(expr, WhereOr):
            return WhereOr(tuple(self._validate_expr(term, vars_by_name) for term in expr.terms))
        if isinstance(expr, WhereNot):
            return WhereNot(self._validate_expr(expr.term, vars_by_name))
        if isinstance(expr, WhereIsNull):
            return WhereIsNull(self._validate_operand(expr.operand, vars_by_name), expr.negated)
        if isinstance(expr, WhereCompare):
            return WhereCompare(
                self._validate_operand(expr.left, vars_by_name),
                expr.op,
                self._validate_operand(expr.right, vars_by_name),
            )
        raise TypeError(f"unknown WHERE node {type(expr)!r}")

    def _validate_projection(
        self, projection: tuple[Projection, ...], vars_by_name: dict[str, Node]
    ) -> tuple[Projection, ...]:
        validated: list[Projection] = []
        for item in projection:
            if item.kind == "star":
                if not vars_by_name:
                    raise QueryError("syntax", "RETURN * requires a named variable", item.offset)
                validated.append(item)
            elif item.kind == "var":
                if item.var is None or item.var not in vars_by_name:
                    raise QueryError("syntax", f"unknown variable '{item.var}'", item.offset)
                validated.append(item)
            elif item.kind == "prop":
                if item.var is None or item.var not in vars_by_name:
                    raise QueryError("syntax", f"unknown variable '{item.var}'", item.offset)
                canonical = self._canonical_property(
                    vars_by_name[item.var],
                    item.prop or "",
                    item.prop_offset if item.prop_offset is not None else item.offset,
                )
                validated.append(
                    Projection(
                        kind="prop",
                        var=item.var,
                        prop=canonical,
                        alias=item.alias,
                        offset=item.offset,
                        prop_offset=item.prop_offset,
                    )
                )
            elif item.kind == "count":
                if item.var is None:
                    validated.append(item)
                    continue
                if item.var not in vars_by_name:
                    raise QueryError("syntax", f"unknown variable '{item.var}'", item.offset)
                canonical = None
                if item.prop is not None:
                    canonical = self._canonical_property(
                        vars_by_name[item.var],
                        item.prop,
                        item.prop_offset if item.prop_offset is not None else item.offset,
                    )
                validated.append(
                    Projection(
                        kind="count",
                        var=item.var,
                        prop=canonical,
                        alias=item.alias,
                        offset=item.offset,
                        prop_offset=item.prop_offset,
                        distinct=item.distinct,
                    )
                )
            else:
                validated.append(item)
        return tuple(validated)

    def _resolve_order(
        self,
        order: tuple[OrderItem, ...],
        projection: tuple[Projection, ...],
        vars_by_name: dict[str, Node],
        has_count: bool,
    ) -> tuple[OrderItem, ...]:
        aliases: dict[str, str] = {}
        for item in projection:
            if item.alias is not None:
                aliases.setdefault(item.alias.casefold(), item.alias)
        resolved: list[OrderItem] = []
        for item in order:
            if item.kind == "name":
                alias = aliases.get((item.var or "").casefold())
                if alias is not None:
                    resolved.append(
                        OrderItem(
                            kind="alias",
                            alias=alias,
                            desc=item.desc,
                            offset=item.offset,
                        )
                    )
                    continue
                if item.var is None or item.var not in vars_by_name:
                    raise QueryError(
                        "syntax",
                        f"unknown variable or alias '{item.var}'",
                        item.offset,
                    )
                if has_count and not _projection_has_var(projection, item.var):
                    raise QueryError(
                        "syntax",
                        f"ORDER BY '{item.var}' must reference a projected expression",
                        item.offset,
                    )
                resolved.append(
                    OrderItem(kind="var", var=item.var, desc=item.desc, offset=item.offset)
                )
                continue
            if item.var is None or item.var not in vars_by_name:
                raise QueryError("syntax", f"unknown variable '{item.var}'", item.offset)
            canonical = self._canonical_property(
                vars_by_name[item.var],
                item.prop or "",
                item.prop_offset if item.prop_offset is not None else item.offset,
            )
            if has_count and not _projection_has_prop(projection, item.var, canonical):
                raise QueryError(
                    "syntax",
                    f"ORDER BY '{item.var}.{item.prop}' must reference a projected expression",
                    item.offset,
                )
            resolved.append(
                OrderItem(
                    kind="prop",
                    var=item.var,
                    prop=canonical,
                    desc=item.desc,
                    offset=item.offset,
                    prop_offset=item.prop_offset,
                )
            )
        return tuple(resolved)


def _projection_has_var(projection: tuple[Projection, ...], name: str) -> bool:
    return any(
        (item.kind == "star" and item.var == name) or (item.kind == "var" and item.var == name)
        for item in projection
    )


def _projection_has_prop(projection: tuple[Projection, ...], name: str, prop: str) -> bool:
    folded = prop.casefold()
    return any(
        item.kind == "prop"
        and item.var == name
        and item.prop is not None
        and item.prop.casefold() == folded
        for item in projection
    )


def compile_query(text: str, *, vocabulary: Any) -> Plan:
    """Compile query text into a read-only plan, or raise ``QueryError``."""
    if not isinstance(text, str):
        raise TypeError("query text must be a string")
    tokens = tokenize(text)
    parser = _Parser(tokens, _normalize_vocabulary(vocabulary))
    return parser.parse()


# -- execution -------------------------------------------------------------


@dataclass(frozen=True)
class _ObjectRow:
    id: int
    type_id: int
    props: dict[str, Any]


def _decode_props(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    value = json.loads(raw)
    return value if isinstance(value, dict) else {}


def _equals(left: Any, right: Any) -> bool:
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return bool(left == right)


def _lookup_prop(props: dict[str, Any], name: str) -> Any:
    if name in props:
        return props[name]
    folded = name.casefold()
    for key, value in props.items():
        if key.casefold() == folded:
            return value
    return None


def _props_match(props: dict[str, Any], filters: tuple[tuple[str, Any], ...]) -> bool:
    for name, expected in filters:
        value = _lookup_prop(props, name)
        if expected is None:
            if value is not None:
                return False
        elif not _equals(value, expected):
            return False
    return True


class _Executor:
    def __init__(self, conn: Any, plan: Plan) -> None:
        self._conn = conn
        self._plan = plan
        self._type_ids: dict[str, int] = {}
        self._link_type_ids: dict[str, int] = {}
        self._objects: dict[str | None, list[_ObjectRow]] = {}
        self._key_names: dict[int, str | None] = {}
        self._candidates: list[list[_ObjectRow]] = []
        self._link_type_ids_by_rel: list[int] = []

    # -- lookups -----------------------------------------------------------

    def _type_id(self, api_name: str, offset: int | None) -> int:
        if api_name not in self._type_ids:
            row = self._conn.execute(
                "SELECT id FROM ontology_object_types WHERE api_name = ?", (api_name,)
            ).fetchone()
            if row is None:
                raise QueryError("unknown type", f"unknown type '{api_name}'", offset)
            self._type_ids[api_name] = int(row[0])
        return self._type_ids[api_name]

    def _link_type_id(self, api_name: str, offset: int | None) -> int:
        if api_name not in self._link_type_ids:
            row = self._conn.execute(
                "SELECT id FROM ontology_link_types WHERE api_name = ?", (api_name,)
            ).fetchone()
            if row is None:
                raise QueryError("unknown type", f"unknown type '{api_name}'", offset)
            self._link_type_ids[api_name] = int(row[0])
        return self._link_type_ids[api_name]

    def _objects_of(self, node: Node) -> list[_ObjectRow]:
        key = node.type
        if key not in self._objects:
            if key is None:
                rows = self._conn.execute(
                    "SELECT id, type_id, props FROM ontology_objects ORDER BY id"
                ).fetchall()
            else:
                type_id = self._type_id(key, node.offset)
                rows = self._conn.execute(
                    "SELECT id, type_id, props FROM ontology_objects WHERE type_id = ? ORDER BY id",
                    (type_id,),
                ).fetchall()
            self._objects[key] = [
                _ObjectRow(int(row[0]), int(row[1]), _decode_props(row[2])) for row in rows
            ]
        return [obj for obj in self._objects[key] if _props_match(obj.props, node.props)]

    def _key_name(self, type_id: int) -> str | None:
        if type_id not in self._key_names:
            row = self._conn.execute(
                "SELECT name FROM ontology_properties WHERE type_id = ?"
                " ORDER BY is_key DESC, position, name LIMIT 1",
                (type_id,),
            ).fetchone()
            self._key_names[type_id] = row[0] if row is not None else None
        return self._key_names[type_id]

    def _label(self, obj: _ObjectRow) -> Any:
        name = self._key_name(obj.type_id)
        if name is None:
            return obj.id
        return _lookup_prop(obj.props, name)

    def _neighbors(self, rel: Rel, link_type_id: int, object_id: int) -> set[int]:
        neighbors: set[int] = set()
        if rel.direction in ("out", "both"):
            rows = self._conn.execute(
                "SELECT to_object_id FROM ontology_links"
                " WHERE link_type_id = ? AND from_object_id = ?",
                (link_type_id, object_id),
            ).fetchall()
            neighbors.update(int(row[0]) for row in rows)
        if rel.direction in ("in", "both"):
            rows = self._conn.execute(
                "SELECT from_object_id FROM ontology_links"
                " WHERE to_object_id = ? AND link_type_id = ?",
                (object_id, link_type_id),
            ).fetchall()
            neighbors.update(int(row[0]) for row in rows)
        return neighbors

    def _matches_node(self, node: Node, obj: _ObjectRow) -> bool:
        if node.type is not None and obj.type_id != self._type_id(node.type, node.offset):
            return False
        return _props_match(obj.props, node.props)

    # -- where -------------------------------------------------------------

    def _operand(self, operand: Operand, bound: dict[str, _ObjectRow]) -> Any:
        if operand.kind == "literal":
            return operand.value
        if operand.kind == "list":
            return operand.value
        obj = bound[operand.var or ""]
        if operand.kind == "var":
            return self._label(obj)
        return _lookup_prop(obj.props, operand.prop or "")

    def _where(self, expr: Any, bound: dict[str, _ObjectRow]) -> bool:
        if isinstance(expr, WhereAnd):
            return all(self._where(term, bound) for term in expr.terms)
        if isinstance(expr, WhereOr):
            return any(self._where(term, bound) for term in expr.terms)
        if isinstance(expr, WhereNot):
            return not self._where(expr.term, bound)
        if isinstance(expr, WhereIsNull):
            value = self._operand(expr.operand, bound)
            return (value is None) != expr.negated
        if isinstance(expr, WhereCompare):
            left = self._operand(expr.left, bound)
            right = self._operand(expr.right, bound)
            return self._compare(left, expr.op, right)
        raise TypeError(f"unknown WHERE node {type(expr)!r}")

    @staticmethod
    def _compare(left: Any, operator: str, right: Any) -> bool:
        if operator == "IN":
            if left is None:
                return False
            return any(_equals(left, value) for value in right or ())
        if operator == "=":
            return left is not None and right is not None and _equals(left, right)
        if operator == "<>":
            if left is None or right is None:
                return False
            return not _equals(left, right)
        if left is None or right is None:
            return False
        if operator in ("<", "<=", ">", ">="):
            if not _comparable(left, right):
                return False
            if operator == "<":
                return left < right
            if operator == "<=":
                return left <= right
            if operator == ">":
                return left > right
            return left >= right
        if not isinstance(left, str) or not isinstance(right, str):
            return False
        if operator == "CONTAINS":
            return right in left
        if operator == "STARTS WITH":
            return left.startswith(right)
        if operator == "ENDS WITH":
            return left.endswith(right)
        return False

    # -- pattern walking ---------------------------------------------------

    def _walk(self, index: int, chosen: list[_ObjectRow], bound: dict[str, _ObjectRow]) -> Any:
        if index == len(self._plan.nodes):
            if self._plan.where is None or self._where(self._plan.where, bound):
                yield dict(bound)
            return
        node = self._plan.nodes[index]
        allowed: set[int] | None = None
        if index > 0:
            rel = self._plan.rels[index - 1]
            allowed = self._neighbors(rel, self._link_type_ids_by_rel[index - 1], chosen[-1].id)
            if not allowed:
                return
        repeated = node.var is not None and node.var in bound
        if repeated:
            candidate = bound[node.var]  # type: ignore[index]
            candidates = [candidate] if self._matches_node(node, candidate) else []
        else:
            candidates = self._candidates[index]
        for obj in candidates:
            if allowed is not None and obj.id not in allowed:
                continue
            if node.var is not None and not repeated:
                bound[node.var] = obj
            chosen.append(obj)
            yield from self._walk(index + 1, chosen, bound)
            chosen.pop()
            if node.var is not None and not repeated:
                del bound[node.var]

    # -- projection --------------------------------------------------------

    def _expanded_projection(self) -> list[Projection]:
        expanded: list[Projection] = []
        named: list[str] = []
        for node in self._plan.nodes:
            if node.var is not None and node.var not in named:
                named.append(node.var)
        for item in self._plan.projection:
            if item.kind == "star":
                for name in named:
                    expanded.append(Projection(kind="star", var=name, offset=item.offset))
            else:
                expanded.append(item)
        return expanded

    def _project_value(self, item: Projection, bound: dict[str, _ObjectRow]) -> Any:
        if item.kind in ("star", "var"):
            return self._label(bound[item.var or ""])
        if item.kind == "prop":
            return _lookup_prop(bound[item.var or ""].props, item.prop or "")
        if item.kind == "count" and item.distinct and item.var is not None:
            # The per-row value COUNT(DISTINCT x) accumulates before counting it.
            if item.prop is not None:
                return _lookup_prop(bound[item.var].props, item.prop)
            return self._label(bound[item.var])
        raise TypeError("COUNT(*) has no per-row value")

    def _order_index(self, item: OrderItem, expanded: list[Projection]) -> int | None:
        if item.kind == "alias":
            for index, projection in enumerate(expanded):
                if projection.alias is not None and _same_alias(projection.alias, item.alias or ""):
                    return index
            return None
        if item.kind == "var":
            for index, projection in enumerate(expanded):
                if projection.kind in ("star", "var") and projection.var == item.var:
                    return index
            return None
        if item.kind == "prop":
            for index, projection in enumerate(expanded):
                if (
                    projection.kind == "prop"
                    and projection.var == item.var
                    and projection.prop is not None
                    and projection.prop.casefold() == (item.prop or "").casefold()
                ):
                    return index
        return None

    def _order_expression(self, item: OrderItem, bound: dict[str, _ObjectRow]) -> Any:
        obj = bound[item.var or ""]
        if item.kind == "var":
            return self._label(obj)
        return _lookup_prop(obj.props, item.prop or "")

    def run(self) -> QueryResult:
        plan = self._plan
        self._candidates = [self._objects_of(node) for node in plan.nodes]
        self._link_type_ids_by_rel = [self._link_type_id(rel.type, rel.offset) for rel in plan.rels]
        expanded = self._expanded_projection()
        columns = tuple(_header(item) for item in expanded)
        has_count = any(item.kind == "count" for item in plan.projection)
        # DISTINCT needs every matching row: stopping at the window size would
        # count duplicates against the window and could drop later unique rows.
        needs_all = bool(plan.order) or has_count or plan.distinct
        target = plan.skip + plan.limit
        if plan.limit == MAX_ROWS:
            target += 1
        matched: list[dict[str, _ObjectRow]] = []
        for binding in self._walk(0, [], {}):
            matched.append(binding)
            if len(matched) > MAX_CANDIDATES:
                raise QueryError(
                    "too broad",
                    f"too many candidates ({len(matched)} > {MAX_CANDIDATES})",
                    None,
                )
            if not needs_all and len(matched) >= target:
                break

        if has_count:
            rows = self._aggregate(expanded, matched)
        else:
            rows = [
                (
                    tuple(self._project_value(item, binding) for item in expanded),
                    binding,
                )
                for binding in matched
            ]
        if plan.distinct:
            rows = _dedupe_rows(rows)
        if plan.order:
            self._sort(rows, expanded, has_count)
        total = len(rows)
        window = rows[plan.skip : plan.skip + plan.limit]
        truncated = plan.limit == MAX_ROWS and total > plan.skip + MAX_ROWS
        return QueryResult(
            columns=columns,
            rows=tuple(values for values, _ in window),
            truncated=truncated,
        )

    def _aggregate(
        self, expanded: list[Projection], matched: list[dict[str, _ObjectRow]]
    ) -> list[tuple[tuple[Any, ...], Any]]:
        positions = [index for index, item in enumerate(expanded) if item.kind != "count"]
        distinct_indexes = [
            index
            for index, item in enumerate(expanded)
            if item.kind == "count" and item.distinct
        ]
        groups: dict[tuple[Any, ...], int] = {}
        # Per-group values for each COUNT(DISTINCT ...) item; kept only when the
        # projection asks for one, so COUNT(*) grouping keeps its old fast path.
        distinct_values: dict[tuple[Any, ...], dict[int, list[Any]]] = {}
        for binding in matched:
            key = tuple(self._project_value(expanded[index], binding) for index in positions)
            groups[key] = groups.get(key, 0) + 1
            if distinct_indexes:
                bucket = distinct_values.setdefault(
                    key, {index: [] for index in distinct_indexes}
                )
                for index in distinct_indexes:
                    bucket[index].append(self._project_value(expanded[index], binding))
        if not positions:
            groups.setdefault((), 0)
        rows: list[tuple[tuple[Any, ...], Any]] = []
        for key, count in groups.items():
            bucket = distinct_values.get(key, {})
            values: list[Any] = []
            position = 0
            for index, item in enumerate(expanded):
                if item.kind == "count":
                    if item.distinct:
                        values.append(_distinct_count(bucket.get(index, [])))
                    else:
                        values.append(count)
                else:
                    values.append(key[position])
                    position += 1
            rows.append((tuple(values), None))
        return rows

    def _sort(
        self,
        rows: list[tuple[tuple[Any, ...], Any]],
        expanded: list[Projection],
        has_count: bool,
    ) -> None:
        for item in reversed(self._plan.order):
            index = self._order_index(item, expanded)
            if index is not None:
                rows.sort(
                    key=lambda row, position=index: _sort_key(row[0][position]),
                    reverse=item.desc,
                )
                continue
            if has_count:
                raise QueryError(
                    "syntax",
                    "ORDER BY must reference a projected expression when COUNT(*) is used",
                    item.offset,
                )
            rows.sort(
                key=lambda row, order_item=item: _sort_key(
                    self._order_expression(order_item, row[1])
                ),
                reverse=item.desc,
            )


def _comparable(left: Any, right: Any) -> bool:
    numbers = (int, float)
    left_number = isinstance(left, numbers) and not isinstance(left, bool)
    right_number = isinstance(right, numbers) and not isinstance(right, bool)
    if left_number and right_number:
        return True
    return isinstance(left, str) and isinstance(right, str)


def _distinct_count(values: list[Any]) -> int:
    """The number of distinct non-null values in one aggregation group.

    Cypher's ``COUNT(DISTINCT x)`` ignores nulls, so a missing property or an
    explicit null contributes nothing. Property values may be unhashable JSON
    values (a list or map), so the set fast path falls back to equality.
    """
    try:
        return len({value for value in values if value is not None})
    except TypeError:
        unique: list[Any] = []
        for value in values:
            if value is not None and value not in unique:
                unique.append(value)
        return len(unique)


def _dedupe_rows(
    rows: list[tuple[tuple[Any, ...], Any]],
) -> list[tuple[tuple[Any, ...], Any]]:
    """Drop rows whose projected values repeat, keeping the first occurrence.

    ``RETURN DISTINCT`` is a top-level modifier: only the returned values decide
    uniqueness, so the pattern bindings and the ``COUNT(*)`` grouping are left
    alone.
    """
    unique: list[tuple[tuple[Any, ...], Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for row in rows:
        values = row[0]
        try:
            repeated = values in seen
            if not repeated:
                seen.add(values)
        except TypeError:
            # A property value may be an unhashable JSON value (a list or map).
            repeated = any(values == existing[0] for existing in unique)
        if not repeated:
            unique.append(row)
    return unique


def _sort_key(value: Any) -> tuple[int, int, Any]:
    if value is None:
        return (1, 0, "")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (0, 0, value)
    if isinstance(value, str):
        return (0, 1, value)
    return (0, 2, str(value))


def _same_alias(left: str, right: str) -> bool:
    return left.casefold() == right.casefold()


def _header(item: Projection) -> str:
    if item.alias is not None:
        return item.alias
    if item.kind in ("star", "var"):
        return item.var or ""
    if item.kind == "prop":
        return f"{item.var}.{item.prop}"
    if item.distinct:
        target = item.var or ""
        if item.prop is not None:
            target += f".{item.prop}"
        return f"count(distinct {target})"
    return "count(*)"


def execute(conn: Any, plan: Plan) -> QueryResult:
    """Run a compiled plan over the ontology tables; read-only by construction."""
    if not isinstance(plan, Plan):
        raise TypeError("execute() expects a Plan from compile_query()")
    return _Executor(conn, plan).run()


# T013 name kept alongside the shorter entry point the service calls.
execute_plan = execute


# -- explanation -----------------------------------------------------------


def explain(plan: Plan) -> str:
    """Render a plan as a normalised query string for the cypher step."""
    parts = ["MATCH " + _render_pattern(plan)]
    if plan.where is not None:
        parts.append("WHERE " + _render_where(plan.where))
    modifier = "DISTINCT " if plan.distinct else ""
    projected = ", ".join(_render_projection(item) for item in plan.projection)
    parts.append("RETURN " + modifier + projected)
    if plan.order:
        parts.append("ORDER BY " + ", ".join(_render_order(item) for item in plan.order))
    parts.append(f"LIMIT {plan.limit}")
    if plan.skip:
        parts.append(f"SKIP {plan.skip}")
    return " ".join(parts)


def _render_pattern(plan: Plan) -> str:
    rendered = [_render_node(plan.nodes[0])]
    for index, rel in enumerate(plan.rels):
        rendered.append(_render_rel(rel))
        rendered.append(_render_node(plan.nodes[index + 1]))
    return "".join(rendered)


def _render_node(node: Node) -> str:
    inner = node.var or ""
    if node.type is not None:
        inner += ":" + node.type
    if node.props:
        inner += (
            " {"
            + ", ".join(f"{name}: {_render_literal(value)}" for name, value in node.props)
            + "}"
        )
    return f"({inner})"


def _render_rel(rel: Rel) -> str:
    if rel.direction == "out":
        return f"-[:{rel.type}]->"
    if rel.direction == "in":
        return f"<-[:{rel.type}]-"
    return f"-[:{rel.type}]-"


def _render_projection(item: Projection) -> str:
    if item.kind == "star":
        rendered = "*"
    elif item.kind == "var":
        rendered = item.var or ""
    elif item.kind == "prop":
        rendered = f"{item.var}.{item.prop}"
    elif item.distinct:
        target = item.var or ""
        if item.prop is not None:
            target += f".{item.prop}"
        rendered = f"COUNT(DISTINCT {target})"
    else:
        rendered = "COUNT(*)"
    if item.alias is not None:
        rendered += f" AS {item.alias}"
    return rendered


def _render_order(item: OrderItem) -> str:
    if item.kind == "alias":
        rendered = item.alias or ""
    elif item.kind == "var":
        rendered = item.var or ""
    else:
        rendered = f"{item.var}.{item.prop}"
    if item.desc:
        rendered += " DESC"
    return rendered


def _render_where(expr: Any) -> str:
    if isinstance(expr, WhereAnd):
        return "(" + " AND ".join(_render_where(term) for term in expr.terms) + ")"
    if isinstance(expr, WhereOr):
        return "(" + " OR ".join(_render_where(term) for term in expr.terms) + ")"
    if isinstance(expr, WhereNot):
        return "NOT " + _render_where(expr.term)
    if isinstance(expr, WhereIsNull):
        suffix = "IS NOT NULL" if expr.negated else "IS NULL"
        return f"{_render_operand(expr.operand)} {suffix}"
    if isinstance(expr, WhereCompare):
        return f"{_render_operand(expr.left)} {expr.op} {_render_operand(expr.right)}"
    raise TypeError(f"unknown WHERE node {type(expr)!r}")


def _render_operand(operand: Operand) -> str:
    if operand.kind == "var":
        return operand.var or ""
    if operand.kind == "prop":
        return f"{operand.var}.{operand.prop}"
    if operand.kind == "list":
        return "[" + ", ".join(_render_literal(value) for value in operand.value) + "]"
    return _render_literal(operand.value)


def _render_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, str):
        return json.dumps(value)
    return repr(value)
