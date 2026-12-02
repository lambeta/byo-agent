"""The dashboard's Connections directory: the startup report, served over HTTP.

/api/mcp projects the same startup diagnostics `byo mcp` prints — every
configured server with its transport, launch line, status, tools or failure
reason, and the naming conflicts the deterministic rules dropped — so the web
and terminal surfaces always agree. Offline: the servers are fakes, no network,
no token, and the payload carries no secrets.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

from scripted import script, text

from byo.app import Agent
from byo.mcp.config import ServerConfig
from byo.ops.dashboard import make_server

FAKES_DIR = Path(__file__).resolve().parents[1]
MINERU_FAKE = str(FAKES_DIR / "mcp_fakes.py")
NOTES_FAKE = str(FAKES_DIR / "mcp_notes_fake.py")


def fake_servers() -> tuple:
    return (
        ServerConfig(
            name="mineru",
            transport="stdio",
            command=sys.executable,
            args=(MINERU_FAKE,),
            env={"FAKE_MCP_BEHAVIOR": "ok", "MINERU_API_TOKEN": "tok-secret"},
            timeout_seconds=15,
            startup_timeout_seconds=20,
        ),
        ServerConfig(
            name="notes",
            transport="stdio",
            command=sys.executable,
            args=(NOTES_FAKE,),
            env={"FAKE_NOTES_BEHAVIOR": "conflict"},
            timeout_seconds=15,
            startup_timeout_seconds=20,
        ),
    )


def make_mcp_server(settings, servers):
    settings.mcp_servers = servers
    agent = Agent(settings, memory=None, adapter=script(text("hi")))
    srv = make_server(settings, agent=agent, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def call(server, path):
    import urllib.request

    host, port = server.server_address
    with urllib.request.urlopen(f"http://{host}:{port}{path}") as response:
        return response.read()


def test_mcp_api_reports_every_configured_server(settings):
    srv = make_mcp_server(settings, fake_servers())
    try:
        payload = json.loads(call(srv, "/api/mcp"))
    finally:
        srv.shutdown()
        srv.server_close()
    assert payload["configured"] is True
    by_name = {entry["server"]: entry for entry in payload["servers"]}
    assert set(by_name) == {"mineru", "notes"}
    mineru = by_name["mineru"]
    assert mineru["status"] == "connected"
    assert mineru["transport"] == "stdio"
    assert mineru["launch"] == f"{sys.executable} {MINERU_FAKE}"
    assert set(mineru["tools"]) == {"parse_documents", "get_ocr_languages"}
    assert set(mineru["mirrored"]) == {
        "mineru__parse_documents",
        "mineru__get_ocr_languages",
    }
    notes = by_name["notes"]
    assert notes["status"] == "connected"
    # The conflict variant's unnamable tools were dropped: the agent sees two.
    assert set(notes["mirrored"]) == {"notes__search_notes", "notes__add_note"}
    assert len(notes["conflicts"]) == 2
    assert payload["conflicts"] == notes["conflicts"]


def test_mcp_api_never_carries_configured_secrets(settings):
    srv = make_mcp_server(settings, fake_servers())
    try:
        payload = call(srv, "/api/mcp")
    finally:
        srv.shutdown()
        srv.server_close()
    assert b"tok-secret" not in payload


def test_mcp_api_says_when_mcp_is_off(settings):
    agent = Agent(settings, memory=None, adapter=script(text("hi")))
    srv = make_server(settings, agent=agent, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        payload = json.loads(call(srv, "/api/mcp"))
    finally:
        srv.shutdown()
        srv.server_close()
    assert payload == {"configured": False, "servers": [], "conflicts": []}


def test_mcp_api_names_a_failed_servers_reason(settings):
    servers = (
        ServerConfig(
            name="notes",
            transport="stdio",
            command=sys.executable,
            args=(NOTES_FAKE,),
            env={"FAKE_NOTES_BEHAVIOR": "fail_handshake"},
            timeout_seconds=15,
            startup_timeout_seconds=20,
        ),
    )
    srv = make_mcp_server(settings, servers)
    try:
        payload = json.loads(call(srv, "/api/mcp"))
    finally:
        srv.shutdown()
        srv.server_close()
    entry = payload["servers"][0]
    assert entry["status"] == "unavailable"
    assert "database file locked" in entry["reason"]
    assert entry["tools"] == []
