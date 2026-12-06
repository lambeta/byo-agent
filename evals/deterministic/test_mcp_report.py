"""The `byo mcp` diagnostic command and the terminal startup report.

The command connects exactly the servers BYO_MCP_SERVERS configures and prints
the same report the chat's startup lines and the dashboard's Connections view
show, exiting 0 when everything is connected, 1 when a server is unavailable and
2 when the configuration itself is broken — so a person (or a script) can check
a configuration change without opening a chat. Offline: every server here is a
fake, no network, no token.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from byo.__main__ import main as entry
from byo.config import load_settings
from byo.ops.mcp_report import report_lines

FAKES_DIR = Path(__file__).resolve().parents[1]
MINERU_FAKE = str(FAKES_DIR / "mcp_fakes.py")
NOTES_FAKE = str(FAKES_DIR / "mcp_notes_fake.py")


def servers_json(*extra_env_per_server) -> str:
    mineru_env, notes_env = extra_env_per_server
    return json.dumps(
        [
            {
                "name": "mineru",
                "transport": "stdio",
                "command": sys.executable,
                "args": [MINERU_FAKE],
                "env": mineru_env,
                "startup_timeout_seconds": 20,
            },
            {
                "name": "notes",
                "transport": "stdio",
                "command": sys.executable,
                "args": [NOTES_FAKE],
                "env": notes_env,
                "startup_timeout_seconds": 20,
            },
        ]
    )


def set_env(monkeypatch, tmp_path, servers_raw: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("BYO_HOME", str(home))
    monkeypatch.setenv("BYO_MCP_SERVERS", servers_raw)
    monkeypatch.setenv("BYO_API_KEY", "test-key")


def test_mcp_command_reports_both_servers_and_exits_zero(monkeypatch, tmp_path, capsys):
    set_env(
        monkeypatch,
        tmp_path,
        servers_json({"FAKE_MCP_BEHAVIOR": "ok"}, {"FAKE_NOTES_BEHAVIOR": "ok"}),
    )
    assert entry(["mcp"]) == 0
    out = capsys.readouterr().out
    assert "mcp · mineru (stdio" in out and "connected" in out
    assert "mcp · notes (stdio" in out
    assert "notes__search_notes" in out
    assert "All configured servers are connected." in out


def test_mcp_command_names_the_failing_server_and_exits_one(
    monkeypatch, tmp_path, capsys
):
    set_env(
        monkeypatch,
        tmp_path,
        servers_json({"FAKE_MCP_BEHAVIOR": "ok"}, {"FAKE_NOTES_BEHAVIOR": "fail_handshake"}),
    )
    assert entry(["mcp"]) == 1
    out = capsys.readouterr().out
    assert "mcp · notes" in out and "unavailable" in out
    assert "database file locked" in out
    assert "mcp · mineru" in out and "connected" in out


def test_mcp_command_reports_a_broken_configuration(monkeypatch, tmp_path, capsys):
    set_env(monkeypatch, tmp_path, "{not json")
    assert entry(["mcp"]) == 2
    assert "BYO_MCP_SERVERS" in capsys.readouterr().out


def test_mcp_command_says_when_mcp_is_off(monkeypatch, tmp_path, capsys):
    set_env(monkeypatch, tmp_path, "[]")
    assert entry(["mcp"]) == 0
    assert "MCP is off" in capsys.readouterr().out


def test_mcp_command_never_prints_configured_secrets(monkeypatch, tmp_path, capsys):
    set_env(
        monkeypatch,
        tmp_path,
        servers_json(
            {"FAKE_MCP_BEHAVIOR": "ok", "MINERU_API_TOKEN": "tok-secret"},
            {"FAKE_NOTES_BEHAVIOR": "ok"},
        ),
    )
    assert entry(["mcp"]) == 0
    assert "tok-secret" not in capsys.readouterr().out


def test_report_lines_carry_status_and_conflicts():
    diagnostics = [
        {
            "server": "notes",
            "transport": "http",
            "launch": "http://127.0.0.1:8765/mcp",
            "status": "connected",
            "reason": "",
            "tools": ["search_notes"],
            "conflicts": [
                {
                    "server": "notes",
                    "tool": "bad name!",
                    "name": "notes__bad name!",
                    "reason": "not a valid tool name for the model",
                }
            ],
        },
        {
            "server": "mineru",
            "transport": "stdio",
            "launch": "uvx mineru-open-mcp",
            "status": "unavailable",
            "reason": "launch failed: command 'uvx' was not found",
            "tools": [],
            "conflicts": [],
        },
    ]
    lines = report_lines(diagnostics)
    assert lines[0] == (
        "mcp · notes (http · http://127.0.0.1:8765/mcp) — connected · tools: search_notes"
    )
    assert lines[1] == (
        "mcp · notes — dropped tool 'bad name!' (notes__bad name!): "
        "not a valid tool name for the model"
    )
    assert lines[2] == (
        "mcp · mineru (stdio · uvx mineru-open-mcp) — unavailable · "
        "launch failed: command 'uvx' was not found"
    )


def test_chat_startup_prints_the_report(monkeypatch, tmp_path, capsys):
    """The terminal chat prints the same lines when the session opens."""
    from scripted import script, text

    from byo.app import Agent
    from byo.gateway.cli import main as chat

    set_env(
        monkeypatch,
        tmp_path,
        servers_json({"FAKE_MCP_BEHAVIOR": "ok"}, {"FAKE_NOTES_BEHAVIOR": "fail_handshake"}),
    )
    settings = load_settings()
    agent = Agent(settings, memory=None, adapter=script(text("hi")))
    try:
        assert chat(settings=settings, agent=agent, reader=lambda prompt: "/quit") == 0
    finally:
        agent.close()
    out = capsys.readouterr().out
    # Rich wraps the report to the terminal width; unwrap before matching so the
    # assertion does not depend on the width of the pytest capture terminal.
    flat = " ".join(out.split())
    assert "mcp · mineru" in flat and "— connected" in flat
    assert "mcp · notes" in flat and "— unavailable" in flat
    assert "database file locked" in flat
