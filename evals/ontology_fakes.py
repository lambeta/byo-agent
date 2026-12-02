"""Stand-ins for the Auto Ontology service: replay recorded API responses, no network.

The fixtures under evals/fixtures/ontology/ are real responses captured from the
local Auto Ontology deployment: an SSE event list for one chat question, a
/api/terms page and a /api/search/global-search result.
"""

from __future__ import annotations

import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ontology"


def load_fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeOntologyClient:
    """Replays a scripted chat event list and canned JSON responses.

    `chat` is a list of SSE event dicts, or an exception to raise from
    stream_chat; `terms` and `search` are the two JSON responses.
    """

    def __init__(self, chat=None, terms=None, search=None):
        self.chat = chat if chat is not None else []
        self.terms = terms if terms is not None else {"terms": [], "total": 0}
        self.search = search if search is not None else {"data": []}
        self.chat_bodies: list[dict] = []
        self.term_params: list[dict] = []

    def stream_chat(self, body):
        self.chat_bodies.append(body)
        if isinstance(self.chat, Exception):
            raise self.chat
        yield from self.chat

    def get_json(self, path, params=None):
        assert path == "/api/terms", path
        self.term_params.append(params or {})
        if isinstance(self.terms, Exception):
            raise self.terms
        return self.terms

    def post_json(self, path, body):
        assert path == "/api/search/global-search", path
        if isinstance(self.search, Exception):
            raise self.search
        return self.search
