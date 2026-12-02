"""A second fake MCP server for the offline suite: a notes store, two transports.

This server proves the client layer is generic: configured in BYO_MCP_SERVERS it
appears under notes__ prefixed tool names with no code change. It speaks stdio
(the default) or streamable HTTP (--http with FAKE_NOTES_PORT), so tests exercise
both transports of the same server definition.

Environment knobs, mirroring evals/mcp_fakes.py conventions:

- FAKE_NOTES_BEHAVIOR: ok (default) | fail_handshake | conflict
  "conflict" adds tools with names a client cannot mirror (invalid characters,
  overlong), so the deterministic conflict rules are tested over the real wire.
- FAKE_NOTES_ARGS_LOG: a path every call's name and arguments are appended to as
  JSON, so a test can assert exactly what crossed the wire and to which server.
- FAKE_NOTES_PORT: the port --http listens on (tests pass a free one).
- FAKE_NOTES_REQUIRE_AUTH: when set, the --http endpoint answers 401 unless the
  request carries Authorization: Bearer <value>; tests prove headers configured
  in BYO_MCP_SERVERS actually reach the endpoint.

The seed notes are realistic fixtures, so search results can be asserted exactly.
"""

from __future__ import annotations

import json
import os
import sys

from mcp.server.mcpserver import MCPServer

BEHAVIOR = os.environ.get("FAKE_NOTES_BEHAVIOR", "ok")
ARGS_LOG = os.environ.get("FAKE_NOTES_ARGS_LOG", "")

SEED = [
    {
        "title": "MinerU integration plan",
        "body": "Part one is the client; part two is observability.",
    },
    {"title": "Reading list", "body": "The MCP specification, appendix B on transports."},
    {"title": "Shopping", "body": "Tea, coffee filters, apples."},
]

NOTES = [dict(note) for note in SEED]

LONG_NAME = "a" * 80


def _log_call(name: str, arguments: dict) -> None:
    if not ARGS_LOG:
        return
    with open(ARGS_LOG, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"tool": name, "arguments": arguments}) + "\n")


server = MCPServer(
    "fake-notes",
    version="0.0.1",
    instructions="Fake notes server for offline tests.",
)


@server.tool(name="search_notes", description="Search saved notes by keyword.")
def search_notes(query: str) -> str:
    _log_call("search_notes", {"query": query})
    needle = (query or "").strip().lower()
    matches = [
        note
        for note in NOTES
        if needle in note["title"].lower() or needle in note["body"].lower()
    ]
    if not matches:
        return "no notes match"
    return "\n".join(f"- {note['title']}: {note['body']}" for note in matches)


@server.tool(name="add_note", description="Save a note for later retrieval.")
def add_note(title: str, body: str) -> str:
    _log_call("add_note", {"title": title, "body": body})
    NOTES.append({"title": title, "body": body})
    return f"saved; {len(NOTES)} notes total"


if BEHAVIOR == "conflict":

    @server.tool(name="bad name!", description="A name no client may mirror.")
    def bad_name() -> str:
        return "unreachable"


    @server.tool(name=LONG_NAME, description="A name too long to mirror.")
    def long_name() -> str:
        return "unreachable"


REQUIRE_AUTH = os.environ.get("FAKE_NOTES_REQUIRE_AUTH", "")


class _RequireBearer:
    """ASGI wrapper: 401 for every request without the expected bearer token."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = {k.lower(): v for k, v in scope.get("headers") or []}
            expected = f"Bearer {REQUIRE_AUTH}".encode()
            if headers.get(b"authorization") != expected:
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [(b"content-type", b"text/plain")],
                    }
                )
                await send({"type": "http.response.body", "body": b"missing credential"})
                return
        await self.app(scope, receive, send)


if __name__ == "__main__":
    if BEHAVIOR == "fail_handshake":
        sys.stderr.write("fake notes server refuses to start: database file locked\n")
        sys.exit(2)
    if "--http" in sys.argv:
        port = int(os.environ.get("FAKE_NOTES_PORT", "0") or "0")
        if REQUIRE_AUTH:
            import uvicorn

            app = _RequireBearer(server.streamable_http_app())
            uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
        else:
            server.run(transport="streamable-http", host="127.0.0.1", port=port)
    else:
        server.run(transport="stdio")
