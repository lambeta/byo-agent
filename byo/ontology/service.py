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
import json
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

PHASE_CYPHER = "cypher"
PHASE_EXPLORE = "explore"
PHASE_ANSWER = "answer"
LABEL_CYPHER = "Writing Cypher"
LABEL_EXPLORE = "Exploring the graph"
LABEL_ANSWER = "Summarising the answer"

WRITER_SYSTEM = (
    "You translate one question into a single read-only Cypher query for the "
    "local ontology described in the message. Use only the declared type, link "
    "and property api_names. The supported subset is MATCH ... [WHERE] RETURN ... "
    "[ORDER BY] [LIMIT] [SKIP]; never write CREATE, MERGE, DELETE, SET REMOVE or "
    "any other mutation. Reply with the query only, optionally inside one "
    "```cypher fence: no explanation and no preamble."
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


def _strip_fence(text: str) -> str:
    """The query in a model reply: the fenced block when there is one."""
    body = text.strip()
    if "```" not in body:
        return body
    rest = body[body.find("```") + 3 :]
    newline = rest.find("\n")
    if newline != -1:
        rest = rest[newline + 1 :]
    end = rest.rfind("```")
    if end != -1:
        rest = rest[:end]
    return rest.strip()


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
        line = f"- {type_entry.api_name}"
        display = str(getattr(type_entry, "display_name", "") or "")
        if display and display != type_entry.api_name:
            line += f' ("{display}")'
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


def _write_query(question: str, prompt: str, adapter: Any, model: str | None) -> str:
    """One adapter call: the question and the static vocabulary prompt to Cypher."""
    if adapter is None:
        raise OntologyFailure(
            "agent failed",
            "no model adapter is configured, so the ontology cannot write a query",
        )
    request = Request(
        model=model or "",
        system=WRITER_SYSTEM,
        messages=(Message.user(f"{prompt}\n\nQuestion: {question}"),),
        max_tokens=512,
    )
    try:
        response = adapter.complete(request)
    except Exception as exc:  # the adapter boundary: any model failure is one category
        raise OntologyFailure("agent failed", f"the model call failed: {exc}") from exc
    text = _strip_fence(response.text())
    if not text:
        raise OntologyFailure("agent failed", "the model returned no query")
    return text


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
        max_tokens=512,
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
        cypher = _write_query(question, prompt, self._adapter, self._model)
        cypher_step.thought = "Wrote a read-only query against the local vocabulary."
        self._end(cypher_step, started, question)
        try:
            plan = compile_query(cypher, vocabulary=self._store.vocabulary())
        except QueryError as exc:
            raise _query_failure(exc) from exc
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
