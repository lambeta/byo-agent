"""Tavily + DeepSeek provider tests: request mapping, normalization, status mapping."""

from __future__ import annotations

import pytest

from byo.websearch.providers import (
    DeepSeekProvider,
    ProviderFailure,
    SearchProvider,
    TavilyProvider,
    is_valid_url,
    normalize_results,
    truncate,
    url_key,
)
from byo.websearch.service import (
    MAX_QUERY_CHARS,
    MAX_RESULTS_HARD,
    RENDER_MAX,
    SearchQuery,
    TurnOutcome,
)

# --- Tavily request mapping ---


def test_tavily_request_mapping():
    provider = TavilyProvider(api_key="tvly-test-123")
    assert provider.name == "Tavily"
    assert isinstance(provider, SearchProvider)


def test_tavily_success_parses_results():
    provider = TavilyProvider(api_key="tvly-test-123")
    body = {
        "results": [
            {
                "title": "Tokio vs async-std",
                "url": "https://example.com/tokio",
                "content": "A comparison of runtimes.",
                "published_date": "2026-10-14",
                "score": 0.95,
                "favicon": "https://example.com/favicon.ico",
            },
            {
                "title": "Async Rust",
                "url": "https://example.com/async",
                "content": "Async patterns in Rust.",
                "published_date": None,
            },
        ]
    }
    result = provider._parse_body(body, "rust async", 5)
    assert result.query_sent == "rust async"
    assert result.source == "Tavily"
    assert len(result.results) == 2
    assert result.results[0].rank == 1
    assert result.results[0].title == "Tokio vs async-std"
    assert result.results[0].url == "https://example.com/tokio"
    assert result.results[0].snippet == "A comparison of runtimes."
    assert result.results[0].published is not None


def test_tavily_empty_results_is_no_results():
    provider = TavilyProvider(api_key="tvly-test-123")
    result = provider._parse_body({"results": []}, "rust async", 5)
    assert result.results == ()


# --- Status mapping ---


def test_tavily_401_is_configuration_missing():
    provider = TavilyProvider(api_key="tvly-test-123")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(401, "")
    assert caught.value.category == "configuration_missing"


def test_tavily_403_is_service_unavailable():
    provider = TavilyProvider(api_key="tvly-test-123")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(403, "")
    assert caught.value.category == "service_unavailable"


def test_tavily_429_is_rate_limited():
    provider = TavilyProvider(api_key="tvly-test-123")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(429, "")
    assert caught.value.category == "rate_limited"
    assert caught.value.quota_exhausted is False


def test_tavily_432_is_rate_limited_with_quota_exhausted():
    provider = TavilyProvider(api_key="tvly-test-123")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(432, "")
    assert caught.value.category == "rate_limited"
    assert caught.value.quota_exhausted is True


def test_tavily_433_is_rate_limited_no_quota():
    provider = TavilyProvider(api_key="tvly-test-123")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(433, "")
    assert caught.value.category == "rate_limited"
    assert caught.value.quota_exhausted is False


def test_tavily_434_is_service_unavailable_no_quota():
    provider = TavilyProvider(api_key="tvly-test-123")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(434, "")
    assert caught.value.category == "service_unavailable"
    assert caught.value.quota_exhausted is False


def test_tavily_5xx_is_service_unavailable():
    provider = TavilyProvider(api_key="tvly-test-123")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(503, "")
    assert caught.value.category == "service_unavailable"


def test_tavily_malformed_is_results_unavailable():
    provider = TavilyProvider(api_key="tvly-test-123")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_malformed()
    assert caught.value.category == "results_unavailable"


# --- Normalization helpers ---


def test_url_key_strips_tracking_params():
    url1 = "https://Example.com/path?utm_source=x&gclid=abc"
    url2 = "https://example.com/path"
    assert url_key(url1) == url_key(url2)


def test_url_key_ignores_fragment():
    assert url_key("https://example.com/p#frag") == url_key("https://example.com/p")


def test_url_key_strips_trailing_slash():
    assert url_key("https://example.com/path/") == url_key("https://example.com/path")


def test_is_valid_url_rejects_long_urls():
    long_url = "https://example.com/" + "x" * 2100
    assert is_valid_url(long_url) is False


def test_truncate_adds_ellipsis():
    assert truncate("hello", 10) == "hello"
    assert truncate("hello world", 5) == "hello…"


def test_normalize_results_drops_empty_snippets():
    results = normalize_results(
        [
            {"title": "A", "url": "https://example.com/a", "content": ""},
            {"title": "B", "url": "https://example.com/b", "content": "text"},
        ],
        source="Tavily",
    )
    assert len(results) == 1
    assert results[0].title == "B"


def test_normalize_results_dedupes_tracking_variants():
    results = normalize_results(
        [
            {"title": "A", "url": "https://example.com/p?utm_source=x", "content": "text"},
            {"title": "B", "url": "https://example.com/p", "content": "text"},
        ],
        source="Tavily",
    )
    assert len(results) == 1
    assert results[0].title == "A"


def test_normalize_results_drops_invalid_urls():
    results = normalize_results(
        [
            {"title": "A", "url": "ftp://example.com/a", "content": "text"},
            {"title": "B", "url": "not-a-url", "content": "text"},
            {"title": "C", "url": "https://example.com/c", "content": "text"},
        ],
        source="Tavily",
    )
    assert len(results) == 1
    assert results[0].title == "C"


# --- DeepSeek request mapping ---


def test_deepseek_request_mapping():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    assert provider.name == "DeepSeek"
    assert isinstance(provider, SearchProvider)


def test_deepseek_success_parses_results():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    body = {
        "results": [
            {
                "rerank_score": 2.5,
                "title": "Rust async patterns",
                "url": "https://blog.rust-lang.org/async-patterns",
                "snippet": "Common patterns for async Rust.",
                "summary": "A deep dive into async Rust.",
                "site_name": "Rust Blog",
                "site_icon": "https://blog.rust-lang.org/favicon.ico",
                "date": "2026-11-20T08:00:00Z",
                "authority": 3,
            },
            {
                "rerank_score": 1.8,
                "title": "Tokio tutorial",
                "url": "https://tokio.rs/tokio/tutorial",
                "snippet": "Learn Tokio step by step.",
                "summary": "The official Tokio tutorial.",
                "date": "2026-11-15T10:30:00Z",
            },
        ]
    }
    result = provider._parse_body(body, "rust async", 5)
    assert result.query_sent == "rust async"
    assert result.source == "DeepSeek"
    assert len(result.results) == 2
    assert result.results[0].rank == 1
    assert result.results[0].title == "Rust async patterns"
    assert result.results[0].url == "https://blog.rust-lang.org/async-patterns"
    assert result.results[0].snippet == "Common patterns for async Rust."
    assert result.results[0].published is not None


def test_deepseek_snippet_falls_back_to_summary():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    body = {
        "results": [
            {
                "title": "Fallback",
                "url": "https://example.com/fb",
                "snippet": "",
                "summary": "Summary text here.",
                "date": "2026-11-20T00:00:00Z",
            },
        ]
    }
    result = provider._parse_body(body, "fallback", 5)
    assert len(result.results) == 1
    assert result.results[0].snippet == "Summary text here."


def test_deepseek_empty_results_is_no_results():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    result = provider._parse_body({"results": []}, "rust async", 5)
    assert result.results == ()


def test_deepseek_after_operator_day():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    sent = provider._apply_window("rust async", "day")
    assert "rust async after:" in sent
    from datetime import date, timedelta

    expected = (date.today() - timedelta(days=1)).isoformat()
    assert sent == f"rust async after:{expected}"


def test_deepseek_after_operator_week():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    sent = provider._apply_window("rust async", "week")
    from datetime import date, timedelta

    expected = (date.today() - timedelta(days=7)).isoformat()
    assert sent == f"rust async after:{expected}"


def test_deepseek_after_operator_month():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    sent = provider._apply_window("rust async", "month")
    from datetime import date, timedelta

    expected = (date.today() - timedelta(days=30)).isoformat()
    assert sent == f"rust async after:{expected}"


def test_deepseek_after_operator_year():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    sent = provider._apply_window("rust async", "year")
    from datetime import date, timedelta

    expected = (date.today() - timedelta(days=365)).isoformat()
    assert sent == f"rust async after:{expected}"


def test_deepseek_no_after_for_any():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    sent = provider._apply_window("rust async", "any")
    assert sent == "rust async"


# --- DeepSeek status mapping ---


def test_deepseek_401_is_configuration_missing():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(401, "")
    assert caught.value.category == "configuration_missing"


def test_deepseek_402_is_configuration_missing():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(402, "")
    assert caught.value.category == "configuration_missing"


def test_deepseek_403_is_service_unavailable():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(403, "")
    assert caught.value.category == "service_unavailable"


def test_deepseek_429_is_rate_limited():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(429, "")
    assert caught.value.category == "rate_limited"


def test_deepseek_5xx_is_service_unavailable():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_for_status(503, "")
    assert caught.value.category == "service_unavailable"


def test_deepseek_malformed_is_results_unavailable():
    provider = DeepSeekProvider(api_key="sk-deepseek-test")
    with pytest.raises(ProviderFailure) as caught:
        provider._raise_malformed()
    assert caught.value.category == "results_unavailable"


# --- Service types ---


def test_search_query_cache_key():
    q = SearchQuery(text="rust", limit=5, window="any")
    assert q.cache_key == ("rust", 5, "any")


def test_turn_outcome_defaults():
    outcome = TurnOutcome()
    assert outcome.outcome == "ok"


def test_constants():
    assert MAX_QUERY_CHARS == 100
    assert MAX_RESULTS_HARD == 10
    assert RENDER_MAX == 6000
