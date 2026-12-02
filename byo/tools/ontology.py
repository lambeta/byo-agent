"""ontology_ask and ontology_terms — the model-facing Auto Ontology capability.

Mechanism: the tools declare their schemas, map expected failures to text and
render a bounded report from the service. They return strings; they never raise
for an expected failure, so the registry's ok flag and the trajectory stay
honest. ontology_ask runs one text-to-SQL question against the local Auto
Ontology deployment and summarizes the reasoning steps, the SQL and the rows;
ontology_terms looks up governed terms, columns and tables by name.

Rejected alternative: letting the model call the ontology API through a generic
HTTP tool. The person would then depend on the model choosing endpoints, and
the SSE stream would leak transport detail into the conversation.
"""

from __future__ import annotations

from byo.ontology.service import (
    OntologyAnswer,
    OntologyFailure,
    OntologyService,
    TermsReport,
)
from byo.tools.registry import Tool

ASK_DESCRIPTION = (
    "Ask the local Auto Ontology deployment a natural-language question about the "
    "connected business data. It resolves the question against its semantic layer, "
    "writes and runs SQL, and returns the answer with the SQL it used and a summary "
    "of its reasoning steps. One question routinely takes tens of seconds; prefer "
    "one well-formed question over several narrow ones."
)

ASK_SCHEMA = {
    "type": "object",
    "properties": {
        "question": {
            "type": "string",
            "description": "The question, in plain language, in the person's language.",
        },
    },
    "required": ["question"],
    "additionalProperties": False,
}

TERMS_DESCRIPTION = (
    "Look up concepts in the local Auto Ontology semantic layer by name: governed "
    "terms with their descriptions and schemas, plus matching columns and tables "
    "with their database path. Use it to see what data exists before asking a "
    "question with ontology_ask."
)

TERMS_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "Name or part of a name to match, case-insensitively.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 25,
            "default": 10,
            "description": "How many entries to return per section.",
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}

MAX_STEPS_SHOWN = 12
MAX_ROWS_SHOWN = 5
MAX_THOUGHT_CHARS = 240
MAX_DESCRIPTION_CHARS = 200
MAX_ANSWER_CHARS = 4000


_FAILURE_ADVICE: dict[str, str] = {
    "empty query": "Provide a non-empty question or term query.",
    "argument out of range": "Check the limit argument.",
    "service unavailable": (
        "Do not call this tool again this turn; tell the person the ontology "
        "service is unavailable (it may not be running at the configured "
        "address) and they can ask again once it is back."
    ),
    "invalid response": (
        "Do not call this tool again this turn; tell the person the ontology "
        "service answered with something unreadable."
    ),
    "agent failed": (
        "Tell the person the ontology agent could not answer this question; "
        "a narrower or differently worded question may work."
    ),
    "no answer": (
        "Tell the person the ontology run ended without an answer; a narrower "
        "or differently worded question may work."
    ),
    "http error": (
        "Tell the person the ontology service refused the request, with the "
        "detail quoted."
    ),
}


def failure_text(failure: OntologyFailure) -> str:
    advice = _FAILURE_ADVICE.get(failure.category, "")
    text = f"Error: {failure.category}: {failure.message}"
    if advice:
        text += f" {advice}"
    return text


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def render_answer(result: OntologyAnswer) -> str:
    lines = [
        f'Ontology answer for "{result.question}" — '
        f"{len(result.steps)} reasoning step(s)."
    ]
    for index, step in enumerate(result.steps[:MAX_STEPS_SHOWN], start=1):
        line = f"{index}. {step.label}"
        if step.thought:
            line += f" — {_clip(step.thought, MAX_THOUGHT_CHARS)}"
        lines.append(line)
    if len(result.steps) > MAX_STEPS_SHOWN:
        lines.append(f"… and {len(result.steps) - MAX_STEPS_SHOWN} more step(s).")
    if result.sql:
        lines.append("SQL:")
        lines.append(result.sql.strip())
    if result.answer:
        lines.append(f"Answer: {_clip(result.answer, MAX_ANSWER_CHARS)}")
    if result.row_count:
        lines.append(f"Rows: {result.row_count} returned.")
        for row in result.rows[:MAX_ROWS_SHOWN]:
            lines.append(f"- {row}")
        if result.row_count > MAX_ROWS_SHOWN:
            lines.append(f"… showing the first {MAX_ROWS_SHOWN} row(s).")
    if not result.answer and not result.row_count:
        lines.append("The ontology returned neither an answer nor rows.")
    return "\n".join(lines)


def render_terms(report: TermsReport) -> str:
    lines = [
        f'Ontology terms matching "{report.query}" — '
        f"{len(report.terms)} shown of {report.terms_total} term(s)."
    ]
    for index, term in enumerate(report.terms, start=1):
        line = f"{index}. {term.name}"
        if term.schemas:
            line += f" (schema: {term.schemas})"
        if term.description:
            line += f" — {_clip(term.description, MAX_DESCRIPTION_CHARS)}"
        lines.append(line)
    if report.related:
        lines.append("Related columns and tables:")
        for index, hit in enumerate(report.related, start=1):
            line = f"{index}. [{hit.kind}] {hit.name}"
            if hit.path:
                line += f" — {hit.path}"
            if hit.description:
                line += f" — {_clip(hit.description, MAX_DESCRIPTION_CHARS)}"
            lines.append(line)
    if not report.terms and not report.related:
        lines.append("Nothing matched; try a broader or different name.")
    return "\n".join(lines)


def make_tools(settings, service: OntologyService) -> list[Tool]:
    """Build the ontology tools, or [] when disabled."""
    if not getattr(settings, "ontology_enabled", True):
        return []

    def ontology_ask(question: str = "") -> str:
        try:
            return render_answer(service.ask(question))
        except OntologyFailure as failure:
            return failure_text(failure)

    def ontology_terms(query: str = "", limit: int = 10) -> str:
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or limit < 1
            or limit > 25
        ):
            return (
                "Error: argument out of range: limit must be an integer "
                f"between 1 and 25, got {limit!r}."
            )
        try:
            return render_terms(service.terms(query, limit=limit))
        except OntologyFailure as failure:
            return failure_text(failure)

    return [
        Tool("ontology_ask", ASK_DESCRIPTION, ASK_SCHEMA, ontology_ask),
        Tool("ontology_terms", TERMS_DESCRIPTION, TERMS_SCHEMA, ontology_terms),
    ]
