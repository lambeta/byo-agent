"""The web-search package: provider protocol, transport, service and tool wiring.

Mechanism: a stdlib urllib JSON POST client talks to Tavily (free primary) and
DeepSeek Search API (paid fallback on Tavily HTTP 432 only). Both providers sit
behind the SearchProvider protocol in providers.py; service.py owns validation,
the turn memo, cross-turn cache, quota cooldown and the fallback policy.

Rejected alternative: two independent tools (search_tavily / search_deepseek).
That would leak billing policy into the prompt and violate the single contract
(FR-008).
"""

from byo.websearch.providers import (
    DeepSeekProvider,
    ProviderFailure,
    ProviderResult,
    SearchProvider,
    SearchResult,
    TavilyProvider,
)
from byo.websearch.service import SearchQuery, SearchResponse, WebSearchService

__all__ = [
    "DeepSeekProvider",
    "ProviderFailure",
    "ProviderResult",
    "SearchProvider",
    "SearchQuery",
    "SearchResponse",
    "SearchResult",
    "TavilyProvider",
    "WebSearchService",
]
