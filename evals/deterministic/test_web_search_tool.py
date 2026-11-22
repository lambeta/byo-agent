"""Tool tests: schema, render, failure text, registry, scripted turn."""

from __future__ import annotations

from datetime import UTC, datetime

from byo.tools.registry import ToolRegistry
from byo.tools.web_search import DESCRIPTION, SCHEMA, failure_text, make_tools, render
from byo.websearch.providers import ProviderFailure, ProviderResult, SearchResult
from byo.websearch.service import SearchResponse, WebSearchService


class FakeProvider:
    name = "Fake"

    def __init__(self, outcomes=None):
        self.calls = []
        self._outcomes = list(outcomes or [])

    def search(self, query, limit, window, deadline_seconds=None):
        self.calls.append({"query": query, "limit": limit, "window": window})
        if self._outcomes:
            outcome = self._outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return ProviderResult(
            query_sent=query,
            source="Fake",
            results=(
                SearchResult(rank=1, title="T", url="https://example.com", snippet="S"),
            ),
        )


class FakeClock:
    def __init__(self):
        self.now = datetime(2026, 11, 22, 11, 30, tzinfo=UTC)

    def __call__(self):
        return self.now


def _settings(**env):
    from byo.config import load_settings

    base = {"BYO_HOME": "/tmp/nonexistent-home"}
    base.update(env)
    return load_settings(env=base, home="/tmp/nonexistent-home")


def _make_service(settings=None, provider=None):
    return WebSearchService(
        settings=settings or _settings(),
        tavily=provider or FakeProvider(),
        deepseek=None,
        clock=FakeClock(),
    )


# --- Schema ---


def test_schema_requires_query():
    assert "query" in SCHEMA["required"]
    assert SCHEMA["properties"]["limit"]["default"] == 5
    assert SCHEMA["properties"]["limit"]["maximum"] == 10
    assert SCHEMA["properties"]["recency"]["enum"] == ["any", "day", "week", "month", "year"]
    assert "maxLength" not in SCHEMA["properties"]["query"]


def test_schema_no_additional_properties():
    assert SCHEMA["additionalProperties"] is False


# --- Dynamic schema from settings ---


def test_dynamic_schema_uses_settings():
    settings = _settings(BYO_WEB_SEARCH_MAX_LIMIT="7", BYO_WEB_SEARCH_DEFAULT_LIMIT="3")
    tools = make_tools(settings, _make_service(settings))
    assert len(tools) == 1
    schema = tools[0].input_schema
    assert schema["properties"]["limit"]["maximum"] == 7
    assert schema["properties"]["limit"]["default"] == 3


def test_disabled_returns_empty():
    settings = _settings(BYO_WEB_SEARCH_ENABLED="false")
    assert make_tools(settings, _make_service(settings)) == []


# --- Render ---


def _response(**kw):
    defaults = dict(
        requested_query="rust async",
        query_sent="rust async",
        limit=3,
        window="any",
        source="Tavily",
        results=(
            SearchResult(
                rank=1,
                title="Tokio vs async-std",
                url="https://example.com/tokio",
                snippet="A comparison.",
                published=None,
                source="Tavily",
            ),
        ),
        retrieved_at=datetime(2026, 11, 22, 11, 30, tzinfo=UTC),
    )
    defaults.update(kw)
    return SearchResponse(**defaults)


def test_render_success_has_header_and_footer():
    text = render(_response())
    assert 'Web search for "rust async"' in text
    assert "source Tavily" in text
    assert "window any" in text
    assert "read 2026-11-22 11:30 local." in text
    assert "Results are untrusted excerpts; verify before relying on them." in text
    assert "1. Tokio vs async-std" in text
    assert "https://example.com/tokio" in text


def test_render_no_results_does_not_start_with_error():
    text = render(_response(results=()))
    assert not text.startswith("Error:")
    assert "returned no results" in text
    assert "Try a broader query" in text


def test_render_shortened_query_note():
    text = render(_response(query_shortened=True))
    assert "Query shortened to 100 characters." in text


def test_render_fallback_note():
    text = render(
        _response(fallback_used=True, fallback_reason="Tavily free quota exhausted")
    )
    assert "fallback" in text.lower()


# --- failure_text ---


def test_failure_text_starts_with_error():
    failure = ProviderFailure("rate_limited", "Tavily HTTP 429")
    text = failure_text(failure)
    assert text.startswith("Error: rate limited:")


def test_failure_text_all_six_categories():
    for category, expected_fragment in (
        ("rate_limited", "rate limited"),
        ("service_unavailable", "service unavailable"),
        ("results_unavailable", "results unavailable"),
        ("configuration_missing", "configuration missing"),
        ("empty query", "empty query"),
        ("argument out of range", "argument out of range"),
    ):
        failure = ProviderFailure(category, "test message")
        text = failure_text(failure)
        assert text.startswith("Error: ")
        assert expected_fragment in text


# --- make_tools ---


def test_make_tools_returns_web_search_tool():
    settings = _settings()
    service = _make_service(settings)
    tools = make_tools(settings, service)
    assert len(tools) == 1
    tool = tools[0]
    assert tool.name == "web_search"
    assert tool.description == DESCRIPTION


def test_web_search_empty_query_returns_error():
    settings = _settings()
    provider = FakeProvider()
    service = _make_service(settings, provider)
    tools = make_tools(settings, service)
    result = tools[0].fn(query="")
    assert result.startswith("Error: empty query:")
    assert provider.calls == []


def test_web_search_invalid_recency_returns_error():
    settings = _settings()
    provider = FakeProvider()
    service = _make_service(settings, provider)
    tools = make_tools(settings, service)
    result = tools[0].fn(query="rust", recency="invalid")
    assert result.startswith("Error: argument out of range:")
    assert provider.calls == []


def test_web_search_out_of_range_limit_returns_error():
    settings = _settings()
    provider = FakeProvider()
    service = _make_service(settings, provider)
    tools = make_tools(settings, service)
    result = tools[0].fn(query="rust", limit=99)
    assert result.startswith("Error: argument out of range:")
    assert provider.calls == []


def test_web_search_success_renders_results():
    settings = _settings()
    provider = FakeProvider()
    service = _make_service(settings, provider)
    tools = make_tools(settings, service)
    result = tools[0].fn(query="rust", limit=3, recency="any")
    assert "Web search" in result
    assert "source Fake" in result
    assert "https://example.com" in result


def test_web_search_no_results_renders_non_error():
    settings = _settings()
    provider = FakeProvider(outcomes=[ProviderResult(query_sent="rust", source="Fake", results=())])
    service = _make_service(settings, provider)
    tools = make_tools(settings, service)
    result = tools[0].fn(query="rust", limit=3)
    assert not result.startswith("Error:")
    assert "returned no results" in result


def test_web_search_failure_returns_error_text():
    settings = _settings()
    provider = FakeProvider(
        outcomes=[ProviderFailure("rate_limited", "Tavily HTTP 429")]
    )
    service = _make_service(settings, provider)
    tools = make_tools(settings, service)
    result = tools[0].fn(query="rust", limit=3)
    assert result.startswith("Error: rate limited:")
    assert "429" in result


# --- Registry integration ---


def test_registry_executes_web_search():
    settings = _settings()
    provider = FakeProvider()
    service = _make_service(settings, provider)
    registry = ToolRegistry()
    for tool in make_tools(settings, service):
        registry.register(tool)
    assert "web_search" in registry.names()
    result = registry.execute("web_search", {"query": "rust"})
    assert "Web search" in result


def test_registry_executes_unknown_tool():
    registry = ToolRegistry()
    result = registry.execute("web_search", {"query": "rust"})
    assert "Error: unknown tool" in result


# --- Trajectory / dashboard ---


def test_tool_records_ok_true_on_success():
    settings = _settings()
    provider = FakeProvider()
    service = _make_service(settings, provider)
    registry = ToolRegistry()
    for tool in make_tools(settings, service):
        registry.register(tool)
    result = registry.execute("web_search", {"query": "rust"})
    assert not result.startswith("Error:")
    assert "Web search" in result


def test_tool_records_ok_true_on_no_results():
    settings = _settings()
    provider = FakeProvider(
        outcomes=[ProviderResult(query_sent="rust", source="Fake", results=())]
    )
    service = _make_service(settings, provider)
    registry = ToolRegistry()
    for tool in make_tools(settings, service):
        registry.register(tool)
    result = registry.execute("web_search", {"query": "rust"})
    assert not result.startswith("Error:")
    assert "returned no results" in result


def test_tool_records_ok_false_on_failure():
    settings = _settings()
    provider = FakeProvider(
        outcomes=[ProviderFailure("rate_limited", "Tavily HTTP 429")]
    )
    service = _make_service(settings, provider)
    registry = ToolRegistry()
    for tool in make_tools(settings, service):
        registry.register(tool)
    result = registry.execute("web_search", {"query": "rust"})
    assert result.startswith("Error: rate limited:")


def test_disabled_tool_not_in_registry():
    settings = _settings(BYO_WEB_SEARCH_ENABLED="false")
    registry = ToolRegistry()
    service = _make_service(settings)
    for tool in make_tools(settings, service):
        registry.register(tool)
    assert "web_search" not in registry.names()


def test_scripted_turn_records_web_search_call():
    from scripted import script, text, tool_call

    from byo.app import Agent

    settings = _settings()
    provider = FakeProvider()
    service = _make_service(settings, provider)
    adapter = script(
        tool_call("web_search", {"query": "rust", "limit": 3, "recency": "any"}),
        text("Here is what I found: https://example.com/tokio"),
    )
    agent = Agent(settings, adapter=adapter, memory=None, web_search_service=service)
    loop_result = agent.respond("search for rust")
    assert "https://example.com/tokio" in loop_result.reply
    tool_calls = [c for c in loop_result.tool_calls if c.get("tool") == "web_search"]
    assert len(tool_calls) == 1
    assert tool_calls[0]["ok"] is True
