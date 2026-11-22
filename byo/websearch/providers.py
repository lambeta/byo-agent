"""Provider protocol and shared types for web search.

Mechanism: a SearchProvider protocol with a single search() method returning a
ProviderResult on success or raising ProviderFailure. TavilyProvider and
DeepSeekProvider implement the protocol; the service depends only on the
protocol, so a source can be replaced without changing the model-facing tool.

Rejected alternative: two independent tools (search_tavily / search_deepseek).
That would expose billing policy to the model and violate FR-008's single
contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol, runtime_checkable

from byo.websearch.client import (
    HttpJsonClient,
    MalformedJson,
    StatusFailure,
)


class TavilyProvider:
    """Free primary search source (https://api.tavily.com/search)."""

    name = "Tavily"

    def __init__(self, api_key: str, client: HttpJsonClient | None = None) -> None:
        self._api_key = api_key
        self._client = client or HttpJsonClient()

    def search(
        self,
        query: str,
        limit: int,
        window: Window,
        deadline_seconds: float | None = None,
    ) -> ProviderResult:
        payload: dict = {
            "query": query,
            "search_depth": "basic",
            "max_results": limit,
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
        }
        if window != "any":
            payload["time_range"] = window
        try:
            body = self._client.post_json(
                "https://api.tavily.com/search",
                {"Authorization": f"Bearer {self._api_key}"},
                payload,
                deadline_seconds=deadline_seconds,
            )
        except StatusFailure as exc:
            self._raise_for_status(exc.code, exc.body_preview)
        except MalformedJson:
            self._raise_malformed()
        return self._parse_body(body, query, limit)

    def _parse_body(self, body: dict, query: str, limit: int) -> ProviderResult:
        raw = body.get("results")
        if not isinstance(raw, list):
            raise ProviderFailure(
                "results_unavailable", "Tavily response missing results list"
            )
        results = normalize_results(raw, source=self.name)
        return ProviderResult(query_sent=query, source=self.name, results=results)

    def _raise_for_status(self, code: int, body_preview: str) -> None:
        mapping: dict[int, tuple[str, bool]] = {
            401: ("configuration_missing", False),
            403: ("service_unavailable", False),
            429: ("rate_limited", False),
            432: ("rate_limited", True),
            433: ("rate_limited", False),
            434: ("service_unavailable", False),
        }
        if code in mapping:
            category, quota = mapping[code]
            raise ProviderFailure(
                category,
                f"Tavily HTTP {code}: {body_preview}" if body_preview else f"Tavily HTTP {code}",
                quota_exhausted=quota,
            )
        if code >= 500:
            raise ProviderFailure(
                "service_unavailable",
                f"Tavily HTTP {code}: {body_preview}" if body_preview else f"Tavily HTTP {code}",
            )
        raise ProviderFailure(
            "results_unavailable",
            f"Tavily HTTP {code}: {body_preview}" if body_preview else f"Tavily HTTP {code}",
        )

    def _raise_malformed(self) -> None:
        raise ProviderFailure("results_unavailable", "Tavily returned malformed JSON")


class DeepSeekProvider:
    """Paid fallback search source (https://api.deepseek.com/v1/tools/search)."""

    name = "DeepSeek"

    def __init__(self, api_key: str, client: HttpJsonClient | None = None) -> None:
        self._api_key = api_key
        self._client = client or HttpJsonClient()

    def search(
        self,
        query: str,
        limit: int,
        window: Window,
        deadline_seconds: float | None = None,
    ) -> ProviderResult:
        sent = self._apply_window(query, window)
        payload: dict = {
            "query": sent,
            "count": limit,
            "need_content": False,
        }
        try:
            body = self._client.post_json(
                "https://api.deepseek.com/v1/tools/search",
                {"Authorization": f"Bearer {self._api_key}"},
                payload,
                deadline_seconds=deadline_seconds,
            )
        except StatusFailure as exc:
            self._raise_for_status(exc.code, exc.body_preview)
        except MalformedJson:
            self._raise_malformed()
        return self._parse_body(body, sent, limit)

    def _apply_window(self, query: str, window: Window) -> str:
        if window == "any":
            return query
        today = date.today()
        offsets = {"day": 1, "week": 7, "month": 30, "year": 365}
        after = today.fromordinal(today.toordinal() - offsets[window])
        return f"{query} after:{after.isoformat()}"

    def _parse_body(self, body: dict, query: str, limit: int) -> ProviderResult:
        raw = body.get("results")
        if not isinstance(raw, list):
            raise ProviderFailure(
                "results_unavailable", "DeepSeek response missing results list"
            )
        results = normalize_results(
            raw,
            source=self.name,
            snippet_field="snippet",
            date_field="date",
            snippet_fallback_field="summary",
        )
        return ProviderResult(query_sent=query, source=self.name, results=results)

    def _raise_for_status(self, code: int, body_preview: str) -> None:
        if body_preview:
            detail = f"DeepSeek HTTP {code}: {body_preview}"
        else:
            detail = f"DeepSeek HTTP {code}"
        if code in (401, 402):
            raise ProviderFailure("configuration_missing", detail)
        if code == 429:
            raise ProviderFailure("rate_limited", detail)
        if code == 403 or code >= 500:
            raise ProviderFailure("service_unavailable", detail)
        raise ProviderFailure("results_unavailable", detail)

    def _raise_malformed(self) -> None:
        raise ProviderFailure("results_unavailable", "DeepSeek returned malformed JSON")


TITLE_MAX = 200
SNIPPET_MAX = 300
URL_MAX = 2048

TRACKING_PARAMS = frozenset(
    {"gclid", "fbclid", "msclkid", "mc_cid", "mc_eid"}
    | {f"utm_{name}" for name in ("source", "medium", "campaign", "term", "content")}
)

Window = Literal["any", "day", "week", "month", "year"]


@dataclass(frozen=True)
class SearchResult:
    """One normalized hit; provider-specific fields are dropped."""

    rank: int
    title: str
    url: str
    snippet: str
    published: date | None = None
    source: str = ""


@dataclass(frozen=True)
class ProviderResult:
    """What a provider returns before the service decides the outcome."""

    query_sent: str
    source: str
    results: tuple[SearchResult, ...]


@dataclass(frozen=True)
class ProviderFailure(Exception):
    """A typed provider-level error. The tool converts it to text."""

    category: Literal[
        "rate_limited", "service_unavailable", "results_unavailable", "configuration_missing"
    ]
    message: str
    retryable: bool = False
    quota_exhausted: bool = False

    def __str__(self) -> str:
        return self.message


@runtime_checkable
class SearchProvider(Protocol):
    """The contract every search backend implements."""

    name: str

    def search(
        self, query: str, limit: int, window: Window, deadline_seconds: float | None
    ) -> ProviderResult: ...


def collapse_controls(text: str) -> str:
    """Replace control characters with spaces so provider text is inert."""
    return " ".join(text.split())


def truncate(text: str, max_chars: int) -> str:
    """Cut text to max_chars and append … when truncated."""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "…"


def url_key(url: str) -> str:
    """Comparison key for dedupe: lowercase scheme/host, ignore fragment,
    remove tracking params, sort query params, strip trailing slash."""
    from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in TRACKING_PARAMS
    ]
    query_pairs.sort()
    query = urlencode(query_pairs)
    return urlunparse((scheme, netloc, path, "", query, ""))


def is_valid_url(url: str) -> bool:
    """True when url is an absolute http/https URL with a host, ≤2,048 chars."""
    from urllib.parse import urlparse

    if not url or len(url) > URL_MAX or any(ord(c) < 32 for c in url):
        return False
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def normalize_results(
    raw_results: list[dict],
    source: str,
    title_field: str = "title",
    url_field: str = "url",
    snippet_field: str = "content",
    date_field: str = "published_date",
    snippet_fallback_field: str | None = None,
) -> tuple[SearchResult, ...]:
    """Normalize a provider results list to deduped, capped SearchResults.

    Drops entries with empty title/snippet or an invalid URL. Assigns contiguous
    1-based ranks after dedupe.
    """
    seen: set[str] = set()
    out: list[SearchResult] = []
    for item in raw_results:
        title = collapse_controls(str(item.get(title_field) or "")).strip()
        url = str(item.get(url_field) or "").strip()
        snippet = collapse_controls(str(item.get(snippet_field) or "")).strip()
        if not snippet and snippet_fallback_field:
            snippet = collapse_controls(str(item.get(snippet_fallback_field) or "")).strip()
        if not title or not snippet or not is_valid_url(url):
            continue
        key = url_key(url)
        if key in seen:
            continue
        seen.add(key)
        published = _parse_date(item.get(date_field))
        out.append(
            SearchResult(
                rank=len(out) + 1,
                title=truncate(title, TITLE_MAX),
                url=url,
                snippet=truncate(snippet, SNIPPET_MAX),
                published=published,
                source=source,
            )
        )
    return tuple(out)


def _parse_date(raw: object) -> date | None:
    """Parse a provider date string (RFC 3339 or ISO date); None when unparseable."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None
