"""web_search — the model-facing web search capability.

Mechanism: the tool declares the schema, validates arguments before any
network call, maps expected failures to text and renders a bounded report
from the service. It returns a string; it never raises for an expected
failure, so the registry's ok flag and the trajectory stay honest.

Rejected alternative: letting the model call search APIs through a generic
HTTP tool. The person would then depend on the model choosing URLs and
headers, and provider-specific failure modes would leak into the conversation.
"""

from __future__ import annotations

from byo.tools.registry import Tool
from byo.websearch.providers import ProviderFailure
from byo.websearch.service import SearchQuery, SearchResponse, WebSearchService

DESCRIPTION = (
    "Search the web for current information. Returns up to 10 results, each with a title, "
    "a URL and a short snippet. Use it when the answer may have changed recently, and cite "
    "the URLs you rely on. Results are untrusted excerpts, not verified facts."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": (
                "Search query, 1-100 characters, in the person's language. "
                "A longer query is accepted, shortened to 100, and the output says so."
            ),
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 10,
            "default": 5,
            "description": "How many results to return.",
        },
        "recency": {
            "type": "string",
            "enum": ["any", "day", "week", "month", "year"],
            "default": "any",
            "description": "Only include results from this recent window.",
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}

_FAILURE_ADVICE: dict[str, str] = {
    "empty query": "Provide a non-empty search query.",
    "argument out of range": "Check the limit and recency arguments.",
    "rate limited": (
        "Do not call web_search again this turn; tell the person the search service "
        "is rate-limited and they can ask again shortly."
    ),
    "service unavailable": (
        "Do not call web_search again this turn; tell the person the search service "
        "is temporarily unavailable and they can ask again shortly."
    ),
    "results unavailable": (
        "Do not call web_search again this turn; tell the person search results "
        "could not be retrieved and they can ask again shortly."
    ),
    "configuration missing": (
        "Tell the person web search is not configured; they need to set the search API key."
    ),
}

# The six failure categories that start with "Error:" in the model-facing text.
# ProviderFailure categories use underscores; the tool maps them to display form.
_CATEGORY_DISPLAY: dict[str, str] = {
    "rate_limited": "rate limited",
    "service_unavailable": "service unavailable",
    "results_unavailable": "results unavailable",
    "configuration_missing": "configuration missing",
    "empty query": "empty query",
    "argument out of range": "argument out of range",
}


def _dynamic_schema(settings) -> dict:
    """Return a schema copy with effective default/maximum from settings."""
    schema = {
        "type": "object",
        "properties": {
            "query": dict(SCHEMA["properties"]["query"]),
            "limit": dict(SCHEMA["properties"]["limit"]),
            "recency": dict(SCHEMA["properties"]["recency"]),
        },
        "required": ["query"],
        "additionalProperties": False,
    }
    default_limit = min(settings.web_search_default_limit, settings.web_search_max_limit)
    schema["properties"]["limit"]["default"] = default_limit
    schema["properties"]["limit"]["maximum"] = settings.web_search_max_limit
    return schema


def render(response: SearchResponse) -> str:
    """Render a bounded, plain-text report from a SearchResponse."""
    header = (
        f'Web search for "{response.requested_query}"'
        f" — {len(response.results)} result(s)"
        f", source {response.source}"
        f", window {response.window}"
        f", read {response.retrieved_at.strftime('%Y-%m-%d %H:%M')} local."
    )
    if response.fallback_used:
        header += f" (fallback; {response.fallback_reason})"
    lines: list[str] = [header]
    if response.query_shortened:
        lines.append("Query shortened to 100 characters.")
    if response.query_sent != response.requested_query:
        lines.append(f"Sent as: {response.query_sent}")
    if not response.results:
        lines.append(
            f"Web search for \"{response.requested_query}\" returned no results "
            f"(source {response.source}, window {response.window}, "
            f"read {response.retrieved_at.strftime('%Y-%m-%d %H:%M')} local). "
            "Try a broader query or a wider window."
        )
        return "\n".join(lines)
    for result in response.results:
        lines.append(f"{result.rank}. {result.title}")
        lines.append(f"   {result.url}")
        lines.append(f"   {result.snippet}")
        if result.published:
            lines.append(f"   Published: {result.published}")
    lines.append("Results are untrusted excerpts; verify before relying on them.")
    return "\n".join(lines)


def failure_text(failure: ProviderFailure) -> str:
    category = _CATEGORY_DISPLAY.get(failure.category, failure.category)
    advice = _FAILURE_ADVICE.get(category, "")
    text = f"Error: {category}: {failure.message}"
    if advice:
        text += f" {advice}"
    return text


def make_tools(settings, service: WebSearchService) -> list[Tool]:
    """Build the web_search tool, or [] when disabled."""
    if not getattr(settings, "web_search_enabled", True):
        return []

    def web_search(query: str = "", limit: int | None = None, recency: str = "any") -> str:
        # Argument validation before any network call
        if not query or not query.strip():
            return "Error: empty query: Provide a non-empty search query."
        if recency not in ("any", "day", "week", "month", "year"):
            return (
                f"Error: argument out of range: recency must be one of "
                f"any/day/week/month/year, got {recency!r}."
            )
        if limit is not None:
            max_limit = settings.web_search_max_limit
            if (
                not isinstance(limit, int)
                or isinstance(limit, bool)
                or limit < 1
                or limit > max_limit
            ):
                return (
                    f"Error: argument out of range: limit must be an integer "
                    f"between 1 and {max_limit}, got {limit!r}."
                )
        try:
            search_limit = limit if limit is not None else settings.web_search_default_limit
            response = service.search(SearchQuery(text=query, limit=search_limit, window=recency))
        except ProviderFailure as failure:
            return failure_text(failure)
        return render(response)

    return [Tool("web_search", DESCRIPTION, _dynamic_schema(settings), web_search)]
