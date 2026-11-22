"""Service-side types for the web-search tool.

Mechanism: frozen dataclasses carry the validated request, the normalized
response, the turn-scoped memo, the cross-turn cache entry and the quota state.
No persistence: the database schema, memory stores and trajectory event types
do not change.

Rejected alternative: persisting search history to SQLite. The spec keeps
results read-only and short-lived (turn memo + 60 s cache); a database would
add a schema migration and retention policy for no product value.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from byo.websearch.providers import ProviderFailure, SearchResult

MAX_QUERY_CHARS = 100
RENDER_MAX = 6_000
CACHE_TTL_SECONDS = 60
CACHE_MAX = 128
QUOTA_COOLDOWN_SECONDS = 3_600
MAX_RESULTS_HARD = 10


@dataclass(frozen=True)
class SearchQuery:
    """The validated request. Only valid queries reach the network."""

    text: str
    limit: int
    window: str  # "any" | "day" | "week" | "month" | "year"
    shortened: bool = False

    @property
    def cache_key(self) -> tuple[str, int, str]:
        return (self.text, self.limit, self.window)


@dataclass(frozen=True)
class SearchResponse:
    """The service's rendered outcome."""

    requested_query: str
    query_sent: str
    limit: int
    window: str
    source: str
    results: tuple[SearchResult, ...]
    retrieved_at: datetime
    fallback_used: bool = False
    fallback_reason: str | None = None
    truncated: bool = False
    query_shortened: bool = False


@dataclass(frozen=True)
class TurnOutcome:
    """The turn-scoped memo entry, cleared by begin_turn()."""

    response: SearchResponse | None = None
    failure: object | None = None  # ProviderFailure | None
    outcome: Literal["ok", "no_results", "failure"] = "ok"
    rendered: str = ""


@dataclass(frozen=True)
class CachedSearch:
    """A cross-turn cache entry for a successful result set."""

    response: SearchResponse
    stored_at: datetime
    turn: int = 0


@dataclass
class QuotaState:
    """Process-local quota cooldown state."""

    primary_exhausted_until: datetime | None = None


class WebSearchService:
    """Owns validation, the turn memo, cross-turn cache, quota and fallback.

    The service is process-local and short-lived: the turn memo is cleared by
    begin_turn(), and the cross-turn cache holds at most 128 successful
    responses for 60 seconds each.
    """

    def __init__(
        self,
        settings,
        tavily,
        deepseek=None,
        clock=None,
    ) -> None:
        self._settings = settings
        self._tavily = tavily
        self._deepseek = deepseek
        self._clock = clock or (lambda: datetime.now(UTC))
        self._memo: dict[tuple[str, int, str], TurnOutcome] = {}
        self._cache: dict[tuple[str, int, str], CachedSearch] = {}
        self._quota = QuotaState()
        self._turn_count = 0
        self._last_search_turn = -1

    def _fallback_allowed(self) -> bool:
        return (
            self._deepseek is not None
            and self._settings.web_search_fallback == "deepseek"
        )

    def _quota_cooldown_active(self, now: datetime) -> bool:
        if self._quota.primary_exhausted_until is None:
            return False
        return now < self._quota.primary_exhausted_until

    def _attempt_with_fallback(
        self, text: str, effective_limit: int, window: str, deadline: float, now: datetime
    ):
        """Run Tavily, fall back to DeepSeek only on quota-exhausted 432."""
        try:
            return self._tavily.search(
                text, effective_limit, window, deadline_seconds=deadline
            ), False, None
        except ProviderFailure as failure:
            if failure.quota_exhausted and self._fallback_allowed():
                self._quota.primary_exhausted_until = now + timedelta(
                    seconds=QUOTA_COOLDOWN_SECONDS
                )
                remaining = max(0.1, deadline - (self._clock() - now).total_seconds())
                result = self._deepseek.search(
                    text, effective_limit, window, deadline_seconds=remaining
                )
                return result, True, "Tavily free quota exhausted"
            raise

    def begin_turn(self) -> None:
        """Clear the turn-scoped memo. Called by Agent.respond() at turn start."""
        self._memo.clear()
        self._turn_count += 1

    def search(self, query: SearchQuery) -> SearchResponse:
        """Execute a validated search; raise ProviderFailure on failure."""
        text = query.text.strip()
        if not text:
            raise ProviderFailure("results_unavailable", "empty query")
        shortened = len(text) > MAX_QUERY_CHARS
        if shortened:
            text = text[:MAX_QUERY_CHARS]
        effective_limit = query.limit or self._settings.web_search_default_limit
        effective_limit = min(effective_limit, self._settings.web_search_max_limit)
        key = (text, effective_limit, query.window)

        # Turn memo
        if key in self._memo:
            memo = self._memo[key]
            if memo.outcome == "failure" and memo.failure is not None:
                raise memo.failure
            if memo.response is not None:
                return memo.response

        # Cross-turn cache (success only; consulted only when begin_turn() was
        # called after the last search for this key)
        cached = self._cache.get(key)
        cache_fresh = (
            cached is not None
            and self._turn_count > 0
            and self._last_search_turn < self._turn_count
        )
        if cache_fresh:
            age = (self._clock() - cached.stored_at).total_seconds()
            if age <= CACHE_TTL_SECONDS:
                self._memo[key] = TurnOutcome(
                    response=cached.response,
                    outcome="ok" if cached.response.results else "no_results",
                    rendered="",
                )
                return cached.response
            del self._cache[key]

        deadline = self._settings.web_search_timeout_seconds
        now = self._clock()
        result, fallback_used, fallback_reason = self._attempt_with_fallback(
            text, effective_limit, query.window, deadline, now
        )
        response = SearchResponse(
            requested_query=query.text,
            query_sent=result.query_sent,
            limit=effective_limit,
            window=query.window,
            source=result.source,
            results=result.results,
            retrieved_at=now,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
            query_shortened=shortened,
        )
        self._memo[key] = TurnOutcome(
            response=response,
            outcome="ok" if response.results else "no_results",
            rendered="",
        )
        if response.results:
            self._cache[key] = CachedSearch(response=response, stored_at=now, turn=self._turn_count)
        self._last_search_turn = self._turn_count
        return response
