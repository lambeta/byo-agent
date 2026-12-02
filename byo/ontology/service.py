"""Ontology service — turn Auto Ontology responses into typed results or failures.

Mechanism: OntologyService.ask() posts one question to /api/chat/completions and
collects the SSE stream: step events (the reasoning pipeline's nodes, start/end
with the node's thought), sql events (the query the agent submitted) and one
result event (the answer, the final SQL and the rows). Each pipeline event is also
handed to the optional step_sink as an ontology_step record, so the trajectory can
project the run without re-parsing the tool's text. terms() reads /api/terms
and /api/search/global-search for concepts, columns and tables. Every expected
failure raises OntologyFailure with one category the tool maps to text; nothing
is invented when the service is down.

Rejected alternative: returning the raw SSE events to the tool. The tool would
then own transport shapes, and the same parsing would drift between the two
tools that need it.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from byo.ontology.client import (
    OntologyBadData,
    OntologyClient,
    OntologyHttpError,
    OntologyUnavailable,
)

MAX_ROWS = 100  # rows kept from the answer; the render shows fewer
MAX_EVENT_CHARS = 4000  # one thought or SQL in a step event, like the llm record's text


def _clip(text: str) -> str:
    return text if len(text) <= MAX_EVENT_CHARS else text[:MAX_EVENT_CHARS] + "…"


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


@dataclass
class OntologyAnswer:
    question: str
    answer: str
    sql: str
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    steps: list[ReasoningStep] = field(default_factory=list)


@dataclass
class TermEntry:
    name: str
    kind: str  # "term" for /api/terms entries, else the global-search type
    description: str
    path: str = ""  # breadcrumb path for columns/tables, e.g. db > schema > table
    schemas: str = ""  # schema names for ontology terms


@dataclass
class TermsReport:
    query: str
    terms: list[TermEntry]
    terms_total: int
    related: list[TermEntry]


def _parse_rows(raw: Any) -> list[dict[str, Any]]:
    """Normalise the result payload: the backend sends either a one-item list
    holding a JSON-records string or the records themselves."""
    if raw is None:
        return []
    if isinstance(raw, list) and len(raw) == 1 and isinstance(raw[0], str):
        try:
            raw = json.loads(raw[0])
        except json.JSONDecodeError:
            return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]


def _breadcrumb_path(hit: dict[str, Any]) -> str:
    names = [
        str(crumb.get("name"))
        for crumb in hit.get("breadcrumbs") or []
        if isinstance(crumb, dict) and crumb.get("name")
    ]
    return " > ".join(names)


class OntologyService:
    def __init__(
        self,
        client: OntologyClient,
        step_sink: Callable[[dict[str, Any]], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._client = client
        # step_sink receives one ontology_step dict per pipeline event; the Agent
        # wires it to the trajectory. A failing sink must never lose the answer,
        # so every emit is guarded.
        self._step_sink = step_sink
        self._clock = clock or time.perf_counter

    def set_step_sink(self, sink: Callable[[dict[str, Any]], None] | None) -> None:
        self._step_sink = sink

    def _emit(self, event: dict[str, Any]) -> None:
        if self._step_sink is None:
            return
        with contextlib.suppress(Exception):
            self._step_sink(event)

    def ask(self, question: str) -> OntologyAnswer:
        question = (question or "").strip()
        if not question:
            raise OntologyFailure("empty query", "Provide a non-empty question.")
        steps: list[ReasoningStep] = []
        open_step: ReasoningStep | None = None
        open_since = 0.0
        submitted_sql = ""
        answer_payload: dict[str, Any] | None = None
        try:
            for event in self._client.stream_chat({"question": question}):
                kind = event.get("type")
                if kind == "step":
                    node = str(event.get("node") or "unknown")
                    label = str(event.get("label") or node)
                    if event.get("phase") == "end" and open_step is not None:
                        thought = str(event.get("thought") or "")
                        open_step.thought = thought
                        open_step = None
                        self._emit(
                            {
                                "phase": "end",
                                "node": node,
                                "label": label,
                                "thought": _clip(thought),
                                "duration_ms": max(
                                    0, int((self._clock() - open_since) * 1000)
                                ),
                                "question": question,
                            }
                        )
                    elif event.get("phase") == "start":
                        open_step = ReasoningStep(node=node, label=label)
                        steps.append(open_step)
                        open_since = self._clock()
                        self._emit(
                            {
                                "phase": "start",
                                "node": node,
                                "label": label,
                                "question": question,
                            }
                        )
                elif kind == "sql":
                    submitted_sql = str(event.get("sql") or submitted_sql)
                    self._emit(
                        {
                            "phase": "sql",
                            "node": str(event.get("node") or "unknown"),
                            "sql": _clip(submitted_sql),
                            "question": question,
                        }
                    )
                elif kind == "result":
                    payload = event.get("answer")
                    answer_payload = payload if isinstance(payload, dict) else {}
                elif kind == "error":
                    raise OntologyFailure(
                        "agent failed",
                        str(event.get("message") or "the ontology agent reported an error"),
                    )
        except OntologyUnavailable as exc:
            raise OntologyFailure("service unavailable", str(exc)) from exc
        except OntologyHttpError as exc:
            raise OntologyFailure("http error", str(exc)) from exc
        except OntologyBadData as exc:
            raise OntologyFailure("invalid response", str(exc)) from exc
        if answer_payload is None:
            raise OntologyFailure(
                "no answer",
                "the stream ended without a result; the run may have been "
                "cancelled or the question may not map to the data",
            )
        rows = _parse_rows(
            answer_payload.get("sql_response_from_db") or answer_payload.get("result")
        )
        return OntologyAnswer(
            question=question,
            answer=str(answer_payload.get("response") or ""),
            sql=str(answer_payload.get("sql_code") or submitted_sql or ""),
            rows=rows[:MAX_ROWS],
            row_count=len(rows),
            truncated=len(rows) > MAX_ROWS,
            steps=steps,
        )

    def terms(self, query: str, limit: int = 10) -> TermsReport:
        query = (query or "").strip()
        if not query:
            raise OntologyFailure("empty query", "Provide a non-empty term query.")
        try:
            page = self._client.get_json("/api/terms", {"query": query, "limit": limit})
            search = self._client.post_json(
                "/api/search/global-search", {"search_term": query}
            )
        except OntologyUnavailable as exc:
            raise OntologyFailure("service unavailable", str(exc)) from exc
        except OntologyHttpError as exc:
            raise OntologyFailure("http error", str(exc)) from exc
        except OntologyBadData as exc:
            raise OntologyFailure("invalid response", str(exc)) from exc
        terms = [
            TermEntry(
                name=str(item.get("name") or ""),
                kind="term",
                description=str(item.get("description") or ""),
                schemas=", ".join(
                    str(name) for name in item.get("schema_names") or []
                ),
            )
            for item in page.get("terms") or []
            if isinstance(item, dict)
        ]
        related = [
            TermEntry(
                name=str(hit.get("name") or ""),
                kind=str(hit.get("type") or "object"),
                description=str(hit.get("description") or ""),
                path=_breadcrumb_path(hit),
            )
            for hit in (search.get("data") or [])[:limit]
            if isinstance(hit, dict) and hit.get("type") != "Term"
        ]
        try:
            total = int(page.get("total") or len(terms))
        except (TypeError, ValueError):
            total = len(terms)
        return TermsReport(query=query, terms=terms, terms_total=total, related=related)
