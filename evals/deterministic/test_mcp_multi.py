"""Multi-server proof: a second server joins by configuration alone, two transports.

The notes fake (evals/mcp_notes_fake.py) is a different tool surface than the
MinerU fake, served over real stdio and real streamable HTTP; these tests wire it
through BYO_MCP_SERVERS JSON, the manager and the registry with no code change —
the "config is the integration" story (P2 of the plan). They also cover the HTTP
transport's named failures and the deterministic tool-name conflict rules, all
offline with no token.

Every test here exercises an intent from the plan: the second server joins by
configuration (SC), both transports work, failures are named and isolated, and
conflicts resolve deterministically and visibly at startup.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from byo.mcp.client import McpManager, RemoteTool, ServerState
from byo.mcp.config import ServerConfig, parse_servers
from byo.mcp.tools import find_conflicts, make_tools, startup_diagnostics

FAKES_DIR = Path(__file__).resolve().parents[1]
MINERU_FAKE = str(FAKES_DIR / "mcp_fakes.py")
NOTES_FAKE = str(FAKES_DIR / "mcp_notes_fake.py")


def mineru_stdio(name: str = "mineru", behavior: str = "ok", **overrides) -> ServerConfig:
    fields = {
        "name": name,
        "transport": "stdio",
        "command": sys.executable,
        "args": (MINERU_FAKE,),
        "env": {"FAKE_MCP_BEHAVIOR": behavior},
        "timeout_seconds": 15,
        "startup_timeout_seconds": 20,
    }
    fields.update(overrides)
    return ServerConfig(**fields)


def notes_stdio(name: str = "notes", behavior: str = "ok", **overrides) -> ServerConfig:
    fields = {
        "name": name,
        "transport": "stdio",
        "command": sys.executable,
        "args": (NOTES_FAKE,),
        "env": {"FAKE_NOTES_BEHAVIOR": behavior},
        "timeout_seconds": 15,
        "startup_timeout_seconds": 20,
    }
    fields.update(overrides)
    return ServerConfig(**fields)


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_for_port(port: int, seconds: float = 15) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            conn = socket.create_connection(("127.0.0.1", port), timeout=1)
            conn.close()
            return
        except OSError:
            time.sleep(0.1)
    raise AssertionError(f"the fake server never opened port {port}")


@pytest.fixture
def notes_http():
    servers = []

    def launch(require_auth: str = "") -> ServerConfig:
        port = free_port()
        env = {
            "FAKE_NOTES_PORT": str(port),
            "PATH": __import__("os").environ.get("PATH", ""),
        }
        if require_auth:
            env["FAKE_NOTES_REQUIRE_AUTH"] = require_auth
        proc = subprocess.Popen(  # noqa: S603 - the fake is our own test fixture
            [sys.executable, NOTES_FAKE, "--http"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        servers.append(proc)
        wait_for_port(port)
        return ServerConfig(
            name="notes",
            transport="http",
            url=f"http://127.0.0.1:{port}/mcp",
            timeout_seconds=15,
            startup_timeout_seconds=20,
        )

    yield launch
    for proc in servers:
        proc.terminate()
    for proc in servers:
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@pytest.fixture
def manager_factory():
    managers = []

    def build(*servers: ServerConfig) -> McpManager:
        manager = McpManager(list(servers))
        manager.connect_all()
        managers.append(manager)
        return manager

    yield build
    for manager in managers:
        manager.close()


def tool_map(settings, manager) -> dict:
    return {tool.name: tool for tool in make_tools(settings, manager)}


# -- config is the integration -------------------------------------------------


def test_config_json_alone_adds_a_second_server_with_no_code_change(
    settings, manager_factory, tmp_path
):
    mineru_log = tmp_path / "mineru.jsonl"
    notes_log = tmp_path / "notes.jsonl"
    raw = json.dumps(
        [
            {
                "name": "mineru",
                "transport": "stdio",
                "command": sys.executable,
                "args": [MINERU_FAKE],
                "env": {
                    "FAKE_MCP_BEHAVIOR": "ok",
                    "FAKE_MCP_ARGS_LOG": str(mineru_log),
                },
            },
            {
                "name": "notes",
                "transport": "stdio",
                "command": sys.executable,
                "args": [NOTES_FAKE],
                "env": {"FAKE_NOTES_ARGS_LOG": str(notes_log)},
            },
        ]
    )
    servers = parse_servers(raw, {})
    manager = manager_factory(*servers)
    tools = tool_map(settings, manager)
    assert set(tools) == {
        "mineru__parse_documents",
        "mineru__get_ocr_languages",
        "notes__search_notes",
        "notes__add_note",
    }
    # A call reaches the intended server: each fake logs what crossed its wire.
    output = tools["notes__search_notes"].fn(query="reading")
    assert "Reading list" in output
    sent = [json.loads(line) for line in notes_log.read_text().splitlines()]
    assert sent == [{"tool": "search_notes", "arguments": {"query": "reading"}}]
    assert not mineru_log.exists()
    output = tools["mineru__parse_documents"].fn(file_sources=["paper.pdf"])
    assert "--- paper.pdf ---" in output
    assert mineru_log.exists()


def test_the_same_server_over_streamable_http_discovers_and_calls(
    settings, manager_factory, notes_http
):
    manager = manager_factory(notes_http())
    state = manager.state("notes")
    assert state.status == "connected"
    assert state.config.transport == "http"
    tools = tool_map(settings, manager)
    assert set(tools) == {"notes__search_notes", "notes__add_note"}
    output = tools["notes__search_notes"].fn(query="mineru")
    assert "MinerU integration plan" in output
    added = tools["notes__add_note"].fn(title="t", body="b")
    assert "4 notes total" in added


def test_both_transports_of_one_definition_can_run_side_by_side(
    settings, manager_factory, notes_http
):
    manager = manager_factory(
        notes_stdio(name="notes-local"),
        notes_http(),
    )
    tools = tool_map(settings, manager)
    assert "notes-local__search_notes" in tools
    assert "notes__search_notes" in tools
    assert "Reading list" in tools["notes__search_notes"].fn(query="reading")
    diagnostics = startup_diagnostics(manager)
    transports = {entry["server"]: entry["transport"] for entry in diagnostics}
    assert transports == {"notes-local": "stdio", "notes": "http"}


def test_a_second_server_failing_leaves_the_first_usable_and_reports_both(
    settings, manager_factory
):
    manager = manager_factory(
        mineru_stdio(),
        notes_stdio(behavior="fail_handshake"),
    )
    diagnostics = {entry["server"]: entry for entry in startup_diagnostics(manager)}
    assert diagnostics["notes"]["status"] == "unavailable"
    assert diagnostics["notes"]["reason"]
    assert diagnostics["mineru"]["status"] == "connected"
    tools = tool_map(settings, manager)
    assert "notes__search_notes" not in tools
    assert "--- a.pdf ---" in tools["mineru__parse_documents"].fn(file_sources=["a.pdf"])


# -- HTTP named failures -------------------------------------------------------


def test_an_unreachable_http_endpoint_is_a_named_reason(settings, manager_factory):
    port = free_port()  # closed again at once: nothing listens here
    manager = manager_factory(
        ServerConfig(
            name="notes",
            transport="http",
            url=f"http://127.0.0.1:{port}/mcp",
            timeout_seconds=10,
            startup_timeout_seconds=15,
        )
    )
    state = manager.state("notes")
    assert state.status == "unavailable"
    assert "endpoint unreachable" in state.reason


def test_an_endpoint_refusing_the_credential_is_named_and_headers_reach_it(
    settings, manager_factory, notes_http
):
    config = notes_http(require_auth="secret-token")
    manager = manager_factory(config)
    state = manager.state("notes")
    assert state.status == "unavailable"
    assert "rejected the handshake" in state.reason

    authed = ServerConfig(
        name=config.name,
        transport=config.transport,
        url=config.url,
        headers={"Authorization": "Bearer secret-token"},
        timeout_seconds=config.timeout_seconds,
        startup_timeout_seconds=config.startup_timeout_seconds,
    )
    manager = manager_factory(authed)
    state = manager.state("notes")
    assert state.status == "connected"
    output = tool_map(settings, manager)["notes__search_notes"].fn(query="shopping")
    assert "Shopping" in output
    # The credential never leaks into the diagnostics.
    text = json.dumps(startup_diagnostics(manager))
    assert "secret-token" not in text


def test_a_url_query_never_reaches_the_diagnostics(settings, manager_factory):
    manager = manager_factory(
        ServerConfig(
            name="notes",
            transport="http",
            url="http://127.0.0.1:1/mcp?token=super-secret",
            timeout_seconds=5,
            startup_timeout_seconds=10,
        )
    )
    text = json.dumps(startup_diagnostics(manager))
    assert "super-secret" not in text
    assert "http://127.0.0.1:1/mcp" in text


# -- deterministic conflict rules ----------------------------------------------


def test_tools_the_model_cannot_name_are_dropped_and_reported(
    settings, manager_factory
):
    manager = manager_factory(notes_stdio(behavior="conflict"))
    tools = tool_map(settings, manager)
    assert set(tools) == {"notes__search_notes", "notes__add_note"}
    conflicts = find_conflicts(manager)
    assert len(conflicts) == 2
    for conflict in conflicts:
        assert conflict["server"] == "notes"
        assert conflict["reason"] == "not a valid tool name for the model"
    names = {conflict["tool"] for conflict in conflicts}
    assert names == {"bad name!", "a" * 80}
    diagnostics = startup_diagnostics(manager)
    assert len(diagnostics[0]["conflicts"]) == 2


def test_a_duplicate_mirrored_name_keeps_the_first_declaration(settings):
    state = ServerState(
        config=ServerConfig(name="notes", transport="stdio", command="x"),
        status="connected",
        tools=[
            RemoteTool(name="search_notes", description="first", input_schema={}),
            RemoteTool(name="search_notes", description="second", input_schema={}),
        ],
    )

    class Stub:
        def states(self):
            return [state]

    tools = make_tools(settings, Stub())
    assert len(tools) == 1
    assert tools[0].description == "first"
    conflicts = find_conflicts(Stub())
    assert conflicts == [
        {
            "server": "notes",
            "tool": "search_notes",
            "name": "notes__search_notes",
            "reason": "declared earlier by another server tool",
        }
    ]


def test_a_built_in_name_is_never_shadowed(settings):
    state = ServerState(
        config=ServerConfig(name="notes", transport="stdio", command="x"),
        status="connected",
        tools=[RemoteTool(name="search_notes", description="d", input_schema={})],
    )

    class Stub:
        def states(self):
            return [state]

    tools = make_tools(settings, Stub(), reserved=["notes__search_notes"])
    assert tools == []
    conflicts = find_conflicts(Stub(), reserved=["notes__search_notes"])
    assert conflicts[0]["reason"] == "shadows the built-in tool 'notes__search_notes'"
