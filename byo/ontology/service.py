"""Ontology service — the local pipeline: vocabulary, writer, executor, answer.

Mechanism: ``ask`` renders the store's vocabulary, asks the injected model adapter
for one Cypher query, compiles it against the same vocabulary, executes the plan
read-only over the ontology tables, and asks the adapter for a prose answer. Each
stage is one ``ReasoningStep`` timed with the injected clock, and each stage is
handed to the optional step sink as an ``ontology_step`` record: a start/end pair
per phase plus one ``cypher`` record carrying the text that ran. ``terms`` reads
the same vocabulary — the local store is the schema.

The writer prompt is static and carries the vocabulary; the summariser is told to
name only stored facts. A missing or failing adapter is reported as ``agent
failed`` rather than crashing the turn, and the summariser falls back to a
deterministic table so an answer still has evidence without prose.

Rejected alternative: translating the question to SQL directly. The approved
contract (contracts/query-language.md) defines a small read-only Cypher subset,
and the executor keeps every lookup indexed over the ontology tables.

Rejected alternative: asking the adapter for the answer and the query in one
reply. Keeping the two calls separate makes the Cypher a first-class part of the
result the person can check against the graph, and lets the summary fail without
losing the rows.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from byo.loop.types import Message, Request
from byo.ontology.query import QueryError, compile_query, execute

MAX_TEXT_CHARS = 4000  # one thought or answer, like the llm record's text
MAX_PROMPT_CHARS = 4000  # the vocabulary prompt is static and bounded
MAX_VISIBLE_COLUMNS = 8
MAX_VISIBLE_ROWS = 10
MAX_CELL_CHARS = 40
SAMPLE_PROPERTIES = 3
MAX_WRITER_CALLS = 2  # one attempt plus at most one repair of a refused, empty or truncated reply
# A reasoning model spends output tokens on thinking before it writes, and the
# reasoning and the query share this one budget: 2048 was consumed by the
# reasoning alone, leaving a fence with no query. The writer therefore gets a
# much larger budget than the prose summariser.
MAX_WRITER_TOKENS = 8192
MAX_SUMMARISER_TOKENS = 512

PHASE_CYPHER = "cypher"
PHASE_EXPLORE = "explore"
PHASE_ANSWER = "answer"
LABEL_CYPHER = "Writing Cypher"
LABEL_EXPLORE = "Exploring the graph"
LABEL_ANSWER = "Summarising the answer"

WRITER_SYSTEM = (
    "You translate one question into a single read-only Cypher query for the "
    "local ontology described in the message. Object types are listed as "
    '`api_name: X — label: "Y"`: use the unquoted api_name exactly, never the '
    "quoted display label (a type shown as `api_name: Rooms` is written "
    "`MATCH (r:Rooms)`). Write exactly one MATCH clause with one connected path; "
    "do not add a second MATCH, OPTIONAL MATCH, WITH or UNWIND, and do not use "
    "relationship variables. The supported subset is MATCH ... [WHERE] RETURN ... "
    "[ORDER BY] [LIMIT] [SKIP]. RETURN accepts *, var, var.prop, COUNT(*), "
    "COUNT(DISTINCT var), COUNT(DISTINCT var.prop), DISTINCT and AS; for a count "
    "of distinct nodes use COUNT(DISTINCT var). Never write CREATE, MERGE, DELETE, "
    "SET, REMOVE or any other mutation. When the question names an id, a label or "
    "any properties, RETURN those properties (for example "
    "`RETURN e.EquipmentId, e.EquipmentType`), not only the node; return a whole "
    "node only when the question asks for the object itself. Reply with the query "
    "only, optionally inside one ```cypher fence: no explanation and no preamble."
)

SUMMARISER_SYSTEM = (
    "You answer one question from the graph rows in the message. Name only stored "
    "facts that are present in those rows: do not invent values, counts, names or "
    "relationships. Answer in at most three sentences, in the person's language. "
    "If the rows are empty, say that the query returned no rows."
)


@dataclass
class OntologyFailure(Exception):
    category: str
    message: str
    # The query text that was refused, when the failure came from compiling one.
    # The tool's error text ignores it; the step event carries it so a person can
    # see what the model actually sent.
    query: str = ""

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.category}: {self.message}"


@dataclass
class ReasoningStep:
    node: str
    label: str
    thought: str = ""
    duration_ms: int | None = None


@dataclass
class OntologyAnswer:
    question: str
    answer: str
    cypher: str
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    steps: list[ReasoningStep] = field(default_factory=list)


@dataclass
class SchemaEntry:
    name: str
    label: str = ""
    description: str = ""
    count: int | None = None


@dataclass
class TermsReport:
    query: str
    object_types: list[SchemaEntry]
    link_types: list[SchemaEntry]
    objects_total: int
    links_total: int


def _clip(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


FENCE = "```"
BOM = "\ufeff"


def _find_match(text: str) -> int | None:
    """The offset of the first ``MATCH (`` token, or None.

    A token boundary keeps prose words such as "matching" from matching; the
    ``(`` requirement keeps a preamble like "the MATCH keyword" from being cut.
    Everything after the match is kept verbatim, so string literals inside the
    query are never touched.
    """
    lowered = text.casefold()
    start = 0
    while True:
        index = lowered.find("match", start)
        if index == -1:
            return None
        end = index + len("match")
        before = text[index - 1] if index else ""
        after = text[end] if end < len(text) else ""
        if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
            cursor = end
            while cursor < len(text) and text[cursor] in " \t\r\n":
                cursor += 1
            if cursor < len(text) and text[cursor] == "(":
                return index
        start = index + 1


def _drop_language_tag(block: str) -> str:
    """Drop an optional fence info string ("```cypher") from the block body."""
    text = block.lstrip(" \t\r\n")
    if not text:
        return text
    newline = text.find("\n")
    first_line = text if newline == -1 else text[:newline]
    rest = "" if newline == -1 else text[newline + 1 :]
    tag = first_line.strip()
    if tag and " " not in tag and "\t" not in tag:
        # The tag owns the opening line: "```cypher\nMATCH ...".
        if tag.casefold() == "match":
            return text
        return rest.lstrip("\r\n") if rest else ""
    # A one-line fence: "```cypher MATCH ...". Drop a leading word only when the
    # remainder actually starts a query, so a bare "MATCH" is never eaten.
    parts = first_line.split(None, 1)
    if len(parts) == 2 and parts[0].isalpha() and parts[0].casefold() != "match":
        candidate = parts[1]
        if newline != -1:
            candidate += "\n" + rest
        if _find_match(candidate) is not None:
            return candidate
    return text


def _extract_query(text: str) -> str:
    """The Cypher query in a model reply, keeping the query text verbatim.

    Accepts a single-line or multi-line ``` fence (the language tag is optional
    and case-insensitive), a ``Cypher:`` prefix, and English or Chinese preamble.
    When only a preamble precedes the query, the text is cut at the first
    ``MATCH (`` token instead of being rebuilt, so literals survive untouched.
    """
    body = (text or "").lstrip(BOM).strip()
    if not body:
        return ""
    start = body.find(FENCE)
    if start != -1:
        rest = body[start + len(FENCE) :]
        end = rest.find(FENCE)
        body = _drop_language_tag(rest if end == -1 else rest[:end]).strip()
    head = body[: len("cypher")].casefold()
    if head == "cypher":
        after = body[len("cypher") :].lstrip()
        if after.startswith(":"):
            body = after[1:].lstrip()
    match = _find_match(body)
    if match is not None:
        body = body[match:]
    return body.strip()


def _connection(store: Any) -> Any:
    # The store owns the connection; a public accessor does not exist yet, so the
    # executor borrows the private one rather than opening a second connection and
    # losing the store's transaction and schema assumptions.
    conn = getattr(store, "conn", None)
    if conn is None:
        conn = getattr(store, "_conn", None)
    return conn


def _property_names(type_entry: Any) -> list[str]:
    return [str(spec.name) for spec in getattr(type_entry, "properties", ())]


def build_prompt(store: Any) -> str:
    """Render the store's vocabulary for the query writer, capped at 4000 chars."""
    vocabulary = store.vocabulary()
    types = list(getattr(vocabulary, "types", ()))
    links = list(getattr(vocabulary, "link_types", ()))
    lines = ["Ontology vocabulary (use these api_names exactly):", "Object types:"]
    if not types:
        lines.append("- (none declared)")
    for type_entry in types:
        # Name api_name and display label as separate fields: a model that copies
        # the quoted label ("Room") writes a type that does not exist. The label
        # stays visible for prose, but it can never be mistaken for the api_name.
        line = f"- api_name: {type_entry.api_name}"
        display = str(getattr(type_entry, "display_name", "") or "")
        if display:
            line += f' — label: "{display}"'
        count = getattr(type_entry, "object_count", None)
        if isinstance(count, int) and not isinstance(count, bool):
            line += f" — {count} object(s)"
        properties = list(getattr(type_entry, "properties", ()))
        keys = [spec for spec in properties if getattr(spec, "is_key", False)]
        rest = [spec for spec in properties if not getattr(spec, "is_key", False)]
        chosen = (keys + rest)[:SAMPLE_PROPERTIES]
        if chosen:
            rendered = []
            for spec in chosen:
                name = str(spec.name)
                if getattr(spec, "is_key", False):
                    name += " (key)"
                elif getattr(spec, "required", False):
                    name += " (required)"
                rendered.append(name)
            line += "; properties: " + ", ".join(rendered)
            hidden = len(properties) - len(chosen)
            if hidden > 0:
                line += f", +{hidden} more"
        lines.append(line)
    lines.append("Link types (source -[api_name]-> target):")
    if not links:
        lines.append("- (none declared)")
    for link in links:
        source = str(getattr(link, "source_api_name", "") or "?")
        target = str(getattr(link, "target_api_name", "") or "?")
        line = f"- {link.api_name}: {source} -[{link.api_name}]-> {target}"
        cardinality = str(getattr(link, "cardinality", "") or "")
        if cardinality:
            line += f" ({cardinality})"
        lines.append(line)
    text = "\n".join(lines)
    if len(text) > MAX_PROMPT_CHARS:
        text = text[: MAX_PROMPT_CHARS - 1] + "…"
    return text


def _error_summary(exc: QueryError) -> str:
    summary = f"{exc.category}: {exc.message}"
    if exc.offset is not None:
        summary += f" at offset {exc.offset}"
    return summary


EMPTY_REPLY_ERROR = "the model returned no query"
# A reasoning model can spend the whole output budget thinking and stop on the
# provider's length limit before it writes the query. That is not an empty reply:
# the bytes that did arrive are a fragment, so it must be retried with a smaller
# ask rather than compiled or reported as "no query".
TRUNCATION_ERROR = "the model ran out of output tokens before it finished the query"
TRUNCATION_HINT = (
    "You ran out of output tokens while thinking. Output the query immediately, "
    "with no explanation, no preamble, no reasoning and no alternative queries."
)
TRUNCATION_STOP_REASONS = frozenset({"max_tokens", "length"})

_UNKNOWN_TYPE = re.compile(r"unknown type '([^']*)'")


def _closest_type_name(name: str, candidates: list[str]) -> str | None:
    """The declared api_name that a refused label most likely meant.

    The writer often copies a display label ("Room" for api_name "Rooms"), so
    exact, punctuation-insensitive, singular/plural and prefix matches are tried
    before a fuzzy match. ``None`` means no declared type is close enough.
    """
    if not candidates:
        return None
    key = name.strip().casefold()
    compact = re.sub(r"[^a-z0-9]", "", key)
    if not key:
        return None
    folded = {candidate.casefold(): candidate for candidate in candidates}
    if key in folded:
        return folded[key]
    compacted = {
        re.sub(r"[^a-z0-9]", "", candidate.casefold()): candidate
        for candidate in candidates
    }
    if compact and compact in compacted:
        return compacted[compact]
    for form in (key + "s", key + "es", compact + "s", compact + "es"):
        if form in folded:
            return folded[form]
        if form in compacted:
            return compacted[form]
    if key.endswith("s") and key[:-1] in folded:
        return folded[key[:-1]]
    prefixed = [
        candidate
        for candidate in candidates
        if candidate.casefold().startswith(key)
        or (compact and candidate.casefold().startswith(compact))
    ]
    if prefixed:
        return min(prefixed, key=len)
    matches = difflib.get_close_matches(name, candidates, n=1, cutoff=0.6)
    return matches[0] if matches else None


def _repair_hint(exc: QueryError, vocabulary: Any) -> str | None:
    """A concrete rewrite hint for the refused query, derived from its error.

    The raw category/message/offset is still what the failure and the step event
    carry; this text only helps the second writer request fix the mistake.
    """
    message = exc.message
    if exc.category == "unknown type":
        matched = _UNKNOWN_TYPE.search(message)
        label = matched.group(1) if matched else ""
        declared = [
            str(getattr(entry, "api_name", "") or "")
            for entry in getattr(vocabulary, "types", ()) or ()
        ]
        declared = [api_name for api_name in declared if api_name]
        closest = _closest_type_name(label, declared)
        if closest:
            return (
                f"Did you mean the declared api_name '{closest}'? '{label}' is a "
                "display label, not an api_name; write the unquoted api_name in "
                f"the type position, for example MATCH (n:{closest})."
            )
        return (
            "Type names must be the unquoted api_names declared in the vocabulary, "
            "never display labels or quoted text."
        )
    if "second MATCH" in message:
        return (
            "Rewrite the pattern as exactly one MATCH clause with one connected "
            "path; fold the extra pattern into that path instead of adding a "
            "second MATCH."
        )
    if message == "DISTINCT is only supported directly after RETURN":
        return (
            "Place DISTINCT immediately after RETURN: RETURN DISTINCT p, not "
            "RETURN p DISTINCT."
        )
    if "COUNT(DISTINCT *)" in message:
        return (
            "COUNT(DISTINCT ...) needs a variable or property: use "
            "COUNT(DISTINCT p) or COUNT(DISTINCT p.name)."
        )
    if "only COUNT(*)" in message or "aggregate function" in message:
        return (
            "Use COUNT(*) for rows, or COUNT(DISTINCT var) / "
            "COUNT(DISTINCT var.prop) for distinct values."
        )
    return None


def _writer_message(
    question: str,
    prompt: str,
    previous: str | None = None,
    error: str | None = None,
    hint: str | None = None,
) -> str:
    message = f"{prompt}\n\nQuestion: {question}"
    if error is None:
        return message
    if previous:
        message += (
            "\n\nPrevious reply:\n"
            f"{previous}\n\n"
            f"That reply was refused: {error}.\n"
        )
        if hint:
            message += f"Hint: {hint}\n"
        message += (
            "Return only the corrected Cypher query, optionally inside one "
            "```cypher fence, with no explanation and no preamble."
        )
        return message
    # An empty reply has nothing to quote: name the problem instead of leaving
    # an empty "Previous reply:" block that reads like a malformed prompt.
    message += (
        f"\n\nYour previous reply contained no Cypher query ({error}).\n"
    )
    if hint:
        message += f"Hint: {hint}\n"
    message += (
        "Return only the Cypher query itself, optionally inside one "
        "```cypher fence, with no explanation and no preamble."
    )
    return message


def _repair_failure(
    errors: list[str],
    parse_failure: OntologyFailure | None,
    query: str,
    truncated: bool = False,
) -> OntologyFailure:
    """The failure after the single repair, naming both attempts.

    A parser refusal keeps its category when the other attempt was empty, and
    two empty replies stay ``agent failed`` because there was nothing to compile.
    A run that hit the output-token ceiling says so instead of claiming the model
    returned no query: the model did reply, it just never finished.
    """
    if parse_failure is not None:
        failure = parse_failure
    elif truncated:
        hit_both = bool(errors) and all(error == TRUNCATION_ERROR for error in errors)
        where = "both attempts" if hit_both else "at least one attempt"
        failure = OntologyFailure("agent failed", f"{TRUNCATION_ERROR} on {where}")
    else:
        failure = OntologyFailure("agent failed", f"{EMPTY_REPLY_ERROR} on both attempts")
    failure.message = (
        f"after one repair attempt (first: {errors[0]}; retry: {errors[1]}); "
        f"{failure.message}"
    )
    failure.query = query
    return failure


def _write_query(
    question: str,
    prompt: str,
    adapter: Any,
    model: str | None,
    vocabulary: Any,
) -> tuple[str, Any]:
    """Ask for one query and compile it; repair a refusal exactly once.

    An empty reply, a truncated reply and a ``QueryError`` are all repairable: the
    original question plus the refused text and error category/message/offset (or
    the fact that the reply was empty / ran out of output tokens) are fed back,
    and the second reply is compiled too. A truncated reply is never compiled —
    the text is a fragment — so the retry is told to answer at once. A second
    refusal keeps the parser's category (an unknown type stays an unknown type)
    and names both errors; the refused text rides on the failure so the step
    event can show what was attempted.
    """
    if adapter is None:
        raise OntologyFailure(
            "agent failed",
            "no model adapter is configured, so the ontology cannot write a query",
        )
    previous: str | None = None
    errors: list[str] = []
    hint: str | None = None
    parse_failure: OntologyFailure | None = None
    truncated = False
    for attempt in range(MAX_WRITER_CALLS):
        request = Request(
            model=model or "",
            system=WRITER_SYSTEM,
            messages=(
                Message.user(
                    _writer_message(
                        question,
                        prompt,
                        previous,
                        errors[-1] if errors else None,
                        hint,
                    )
                ),
            ),
            max_tokens=MAX_WRITER_TOKENS,
        )
        try:
            response = adapter.complete(request)
        except Exception as exc:  # the adapter boundary: any model failure is one category
            raise OntologyFailure("agent failed", f"the model call failed: {exc}") from exc
        previous = _extract_query(response.text())
        stop_reason = str(getattr(response, "stop_reason", "") or "")
        if stop_reason in TRUNCATION_STOP_REASONS:
            hint = TRUNCATION_HINT
            errors.append(TRUNCATION_ERROR)
            truncated = True
            if attempt + 1 >= MAX_WRITER_CALLS:
                raise _repair_failure(
                    errors, parse_failure, previous, truncated=truncated
                )
            continue
        if not previous:
            hint = None
            errors.append(EMPTY_REPLY_ERROR)
            if attempt + 1 >= MAX_WRITER_CALLS:
                raise _repair_failure(
                    errors, parse_failure, previous, truncated=truncated
                )
            continue
        try:
            plan = compile_query(previous, vocabulary=vocabulary)
        except QueryError as exc:
            hint = _repair_hint(exc, vocabulary)
            errors.append(_error_summary(exc))
            if attempt + 1 >= MAX_WRITER_CALLS:
                raise _repair_failure(
                    errors, _query_failure(exc), previous, truncated=truncated
                ) from exc
            parse_failure = _query_failure(exc)
            continue
        return previous, plan
    raise AssertionError("unreachable")  # pragma: no cover


def _fallback_answer(columns: list[str], rows: list[dict[str, Any]], row_count: int) -> str:
    """Deterministic answer when the summariser is absent or fails: rows as evidence."""
    lines = [f"Returned {row_count} row(s)."]
    table = markdown_table(columns, rows)
    if table:
        lines.extend(["", table])
    return "\n".join(lines)


def _summarise(
    question: str,
    cypher: str,
    rows: list[dict[str, Any]],
    adapter: Any,
    model: str | None,
) -> str:
    """One adapter call: bounded rows to prose, or the deterministic table."""
    columns = list(rows[0]) if rows else []
    fallback = _fallback_answer(columns, rows, len(rows))
    if adapter is None:
        return fallback
    payload = json.dumps(
        {
            "question": question,
            "cypher": cypher,
            "columns": columns[:MAX_VISIBLE_COLUMNS],
            "rows": [
                [row.get(name) for name in columns[:MAX_VISIBLE_COLUMNS]]
                for row in rows[:MAX_VISIBLE_ROWS]
            ],
            "row_count": len(rows),
        },
        ensure_ascii=False,
        default=str,
    )
    request = Request(
        model=model or "",
        system=SUMMARISER_SYSTEM,
        messages=(Message.user(payload),),
        max_tokens=MAX_SUMMARISER_TOKENS,
    )
    try:
        response = adapter.complete(request)
    except Exception:
        return fallback
    return _clip(response.text().strip()) or fallback


# The parser distinguishes five refusal categories; the tool surface keeps four
# of them and folds the two grammar refusals into one reader-facing label.
_QUERY_FAILURE_CATEGORIES = {
    "syntax": "unsupported query",
    "unsupported": "unsupported query",
    "unknown type": "unknown type",
    "unknown property": "unknown property",
    "too broad": "too broad",
}


def _query_failure(exc: QueryError) -> OntologyFailure:
    """Keep the parser's category as the failure category, with its offset."""
    category = _QUERY_FAILURE_CATEGORIES.get(exc.category, "unsupported query")
    message = f"{exc.category}: {exc.message}"
    if exc.offset is not None:
        message += f" at offset {exc.offset}"
    return OntologyFailure(category, message)


def _cell(value: Any) -> str:
    text = " ".join(str(value).split()).replace("|", "\\|")
    return text if len(text) <= MAX_CELL_CHARS else text[: MAX_CELL_CHARS - 1] + "…"


def markdown_table(columns: list[str], rows: list[dict[str, Any]]) -> str:
    """The first cells of the first rows as a markdown table; empty without rows."""
    if not rows:
        return ""
    headers = [str(name) for name in columns][:MAX_VISIBLE_COLUMNS]
    if not headers:
        headers = [str(name) for name in rows[0]][:MAX_VISIBLE_COLUMNS]
    if not headers:
        return ""
    lines = [
        "| " + " | ".join(_cell(name) for name in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows[:MAX_VISIBLE_ROWS]:
        lines.append("| " + " | ".join(_cell(row.get(name, "")) for name in headers) + " |")
    return "\n".join(lines)


def _matches(entry: SchemaEntry, extra: list[str], needle: str) -> bool:
    return any(
        needle in text.casefold() for text in (entry.name, entry.label, entry.description, *extra)
    )


class OntologyService:
    def __init__(
        self,
        store: Any,
        adapter: Any = None,
        model: str | None = None,
        step_sink: Callable[[dict[str, Any]], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._store = store
        self._adapter = adapter
        self._model = model
        # step_sink receives one ontology_step dict per pipeline event; the Agent
        # wires it to the trajectory. A failing sink must never lose the answer,
        # so every emit is guarded.
        self._step_sink = step_sink
        self._clock = clock or time.perf_counter

    def reconfigure(self, adapter: Any, model: str | None) -> None:
        """Point the ask path at the adapter and model the settings now resolve."""
        self._adapter = adapter
        self._model = model

    def set_step_sink(self, sink: Callable[[dict[str, Any]], None] | None) -> None:
        self._step_sink = sink

    @property
    def store(self) -> Any:
        """The store the management tools read and write; the ask path owns reads."""
        return self._store

    def emit_step(self, event: dict[str, Any]) -> None:
        """Hand one write record to the same guarded sink the ask phases use."""
        self._emit(event)

    def _emit(self, event: dict[str, Any]) -> None:
        if self._step_sink is None:
            return
        with contextlib.suppress(Exception):
            self._step_sink(event)

    def _begin(self, steps: list[ReasoningStep], node: str, label: str, question: str):
        step = ReasoningStep(node=node, label=label)
        steps.append(step)
        self._emit({"phase": "start", "node": node, "label": label, "question": question})
        return step, self._clock()

    def _end(
        self,
        step: ReasoningStep,
        started: float,
        question: str,
    ) -> None:
        step.duration_ms = max(0, int((self._clock() - started) * 1000))
        self._emit(
            {
                "phase": "end",
                "node": step.node,
                "label": step.label,
                "thought": step.thought,
                "duration_ms": step.duration_ms,
                "question": question,
            }
        )

    def ask(self, question: str) -> OntologyAnswer:
        question = (question or "").strip()
        if not question:
            raise OntologyFailure("empty query", "Provide a non-empty question.")
        steps: list[ReasoningStep] = []

        cypher_step, started = self._begin(steps, PHASE_CYPHER, LABEL_CYPHER, question)
        prompt = build_prompt(self._store)
        try:
            cypher, plan = _write_query(
                question,
                prompt,
                self._adapter,
                self._model,
                self._store.vocabulary(),
            )
        except OntologyFailure as failure:
            # The end record is emitted before the failure record, so the step
            # keeps its duration and its thought says the query never ran.
            cypher_step.thought = f"Query refused: {failure.message}"
            self._end(cypher_step, started, question)
            self._emit(
                {
                    "phase": "cypher",
                    "node": PHASE_CYPHER,
                    "ok": False,
                    "cypher": _clip(failure.query),
                    "error": {"category": failure.category, "message": failure.message},
                    "question": question,
                }
            )
            raise
        cypher_step.thought = "Wrote a read-only query against the local vocabulary."
        self._end(cypher_step, started, question)
        self._emit(
            {
                "phase": "cypher",
                "node": PHASE_CYPHER,
                "cypher": _clip(cypher),
                "question": question,
            }
        )

        explore_step, started = self._begin(steps, PHASE_EXPLORE, LABEL_EXPLORE, question)
        conn = _connection(self._store)
        if conn is None:
            raise OntologyFailure(
                "invalid response", "the ontology store has no database connection"
            )
        try:
            result = execute(conn, plan)
        except QueryError as exc:
            raise _query_failure(exc) from exc
        except Exception as exc:
            raise OntologyFailure(
                "invalid response", f"the graph could not be read: {exc}"
            ) from exc
        columns = [str(name) for name in result.columns]
        all_rows = [{name: row[index] for index, name in enumerate(columns)} for row in result.rows]
        explore_step.thought = f"{len(all_rows)} row(s) across {len(columns)} column(s)"
        self._end(explore_step, started, question)

        visible_columns = columns[:MAX_VISIBLE_COLUMNS]
        visible_rows = [
            {name: row.get(name) for name in visible_columns} for row in all_rows[:MAX_VISIBLE_ROWS]
        ]

        answer_step, started = self._begin(steps, PHASE_ANSWER, LABEL_ANSWER, question)
        answer = _summarise(question, cypher, all_rows, self._adapter, self._model)
        answer_step.thought = ""
        self._end(answer_step, started, question)

        return OntologyAnswer(
            question=question,
            answer=_clip(answer),
            cypher=cypher,
            columns=visible_columns,
            rows=visible_rows,
            row_count=len(all_rows),
            truncated=result.truncated,
            steps=steps,
        )

    def terms(self, query: str, limit: int = 10) -> TermsReport:
        query = (query or "").strip()
        if not query:
            raise OntologyFailure("empty query", "Provide a non-empty term query.")
        vocabulary = self._store.vocabulary()
        types = list(getattr(vocabulary, "types", ()))
        links = list(getattr(vocabulary, "link_types", ()))
        needle = query.casefold()
        object_matches: list[SchemaEntry] = []
        for type_entry in types:
            entry = SchemaEntry(
                name=str(type_entry.api_name),
                label=str(getattr(type_entry, "display_name", "") or type_entry.api_name),
                description=str(getattr(type_entry, "description", "") or ""),
                count=getattr(type_entry, "object_count", None),
            )
            if _matches(entry, _property_names(type_entry), needle):
                object_matches.append(entry)
        link_matches: list[SchemaEntry] = []
        for link in links:
            entry = SchemaEntry(
                name=str(link.api_name),
                label=str(getattr(link, "display_name", "") or link.api_name),
                description=str(getattr(link, "description", "") or ""),
                count=getattr(link, "link_count", None),
            )
            if _matches(entry, [], needle):
                link_matches.append(entry)
        return TermsReport(
            query=query,
            object_types=object_matches[:limit],
            link_types=link_matches[:limit],
            objects_total=len(types),
            links_total=len(links),
        )
