"""Service tests: validation, truncation, turn memo, cross-turn cache, deadline."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from byo.websearch.providers import ProviderFailure, ProviderResult, SearchResult
from byo.websearch.service import (
    SearchQuery,
    WebSearchService,
)


class FakeProvider:
    """A scripted provider for offline tests."""

    name = "Fake"

    def __init__(self, outcomes=None, error=None):
        self.calls = []
        self._outcomes = list(outcomes or [])
        self._error = error

    def search(self, query, limit, window, deadline_seconds=None):
        self.calls.append({"query": query, "limit": limit, "window": window})
        if self._error:
            raise self._error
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


def make_service(provider=None, settings=None):
    from byo.config import load_settings

    settings = settings or load_settings(env={}, home="/tmp/nonexistent-home")
    return WebSearchService(
        settings=settings,
        tavily=provider or FakeProvider(),
        deepseek=None,
        clock=lambda: datetime.now(UTC),
    )


def test_empty_query_rejected_without_network():
    provider = FakeProvider()
    service = make_service(provider=provider)
    with pytest.raises(ProviderFailure) as caught:
        service.search(SearchQuery(text="", limit=5, window="any"))
    assert caught.value.category == "results_unavailable"
    assert "empty query" in caught.value.message
    assert provider.calls == []


def test_whitespace_query_rejected():
    provider = FakeProvider()
    service = make_service(provider=provider)
    with pytest.raises(ProviderFailure) as caught:
        service.search(SearchQuery(text="   ", limit=5, window="any"))
    assert "empty query" in caught.value.message
    assert provider.calls == []


def test_long_query_truncated_to_100():
    provider = FakeProvider()
    service = make_service(provider=provider)
    response = service.search(SearchQuery(text="x" * 120, limit=5, window="any"))
    assert response.query_shortened is True
    assert len(response.query_sent) == 100
    assert response.requested_query == "x" * 120
    assert provider.calls[0]["query"] == "x" * 100


def test_default_limit_is_5():
    provider = FakeProvider()
    service = make_service(provider=provider)
    response = service.search(SearchQuery(text="rust", limit=0, window="any"))
    assert response.limit == 5


def test_success_response_has_aware_retrieved_at():
    provider = FakeProvider()
    service = make_service(provider=provider)
    response = service.search(SearchQuery(text="rust", limit=5, window="any"))
    assert response.retrieved_at.tzinfo is not None
    assert len(response.results) == 1


def test_no_results_is_normal_success():
    provider = FakeProvider(
        outcomes=[ProviderResult(query_sent="rust", source="Fake", results=())]
    )
    service = make_service(provider=provider)
    response = service.search(SearchQuery(text="rust", limit=5, window="any"))
    assert response.results == ()
    assert response.truncated is False


def test_turn_memo_reuses_outcome_even_after_60s():
    provider = FakeProvider()
    service = make_service(provider=provider)
    first = service.search(SearchQuery(text="rust", limit=5, window="any"))
    # Simulate the turn lasting 90 seconds
    original_now = service._clock
    service._clock = lambda: original_now() + timedelta(seconds=90)
    second = service.search(SearchQuery(text="rust", limit=5, window="any"))
    assert first.retrieved_at == second.retrieved_at
    assert len(provider.calls) == 1


def test_cross_turn_cache_reuses_success_within_60s():
    """After begin_turn(), a repeated query within 60 s reuses the cached response.

    The cross-turn cache is consulted only after begin_turn() signals a new turn.
    """
    provider = FakeProvider()
    service = make_service(provider=provider)
    first = service.search(SearchQuery(text="rust", limit=5, window="any"))
    service.begin_turn()
    second = service.search(SearchQuery(text="rust", limit=5, window="any"))
    assert first.retrieved_at == second.retrieved_at
    assert len(provider.calls) == 1


def test_cross_turn_cache_misses_after_60s():
    provider = FakeProvider()
    service = make_service(provider=provider)
    service.search(SearchQuery(text="rust", limit=5, window="any"))
    service.begin_turn()
    original_now = service._clock
    service._clock = lambda: original_now() + timedelta(seconds=61)
    service.search(SearchQuery(text="rust", limit=5, window="any"))
    assert len(provider.calls) == 2


def test_no_results_not_cached_across_turns():
    provider = FakeProvider(
        outcomes=[
            ProviderResult(query_sent="rust", source="Fake", results=()),
            ProviderResult(query_sent="rust", source="Fake", results=()),
        ]
    )
    service = make_service(provider=provider)
    service.search(SearchQuery(text="rust", limit=5, window="any"))
    service.begin_turn()
    service.search(SearchQuery(text="rust", limit=5, window="any"))
    assert len(provider.calls) == 2


def test_begin_turn_clears_memo():
    """After begin_turn(), the turn memo is cleared and the cross-turn cache is consulted."""
    provider = FakeProvider()
    service = make_service(provider=provider)
    first = service.search(SearchQuery(text="rust", limit=5, window="any"))
    service.begin_turn()
    second = service.search(SearchQuery(text="rust", limit=5, window="any"))
    # Cross-turn cache hit: same retrieved_at, only one provider call.
    assert first.retrieved_at == second.retrieved_at
    assert len(provider.calls) == 1
