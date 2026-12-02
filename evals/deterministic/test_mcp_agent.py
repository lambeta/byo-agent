"""End to end, offline: a scripted turn parses a document through the MCP path.

The Agent is wired exactly as in production — settings carry a BYO_MCP_SERVERS
entry, the manager connects at startup, the mirrored tool runs through the
ordinary registry and is recorded as one ordinary tool event (FR-012) — but the
server is the offline fake, so the whole story runs with no network and no token
(SC-001's mechanism, SC-008).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripted import script, text, tool_call

from byo.app import Agent
from byo.mcp.client import McpManager
from byo.mcp.config import ServerConfig

FAKE = str(Path(__file__).resolve().parents[1] / "mcp_fakes.py")


def fake_settings(settings, behavior: str = "ok"):
    entry = ServerConfig(
        name="mineru",
        transport="stdio",
        command=sys.executable,
        args=(FAKE,),
        env={"FAKE_MCP_BEHAVIOR": behavior},
        timeout_seconds=15,
        startup_timeout_seconds=20,
    )
    settings.mcp_servers = (entry,)
    return settings


def make_agent(settings, behavior: str = "ok", **agent_kwargs) -> Agent:
    settings = fake_settings(settings, behavior)
    manager = McpManager(list(settings.mcp_servers))
    return Agent(settings, memory=None, mcp_manager=manager, **agent_kwargs)


def test_a_scripted_turn_parses_a_pdf_and_records_one_ordinary_tool_event(settings):
    agent = make_agent(
        settings,
        adapter=script(
            tool_call("mineru__parse_documents", {"file_sources": ["paper.pdf"]}),
            text("The paper's first page introduces alpha (page 1)."),
        ),
    )
    result = agent.respond("summarize paper.pdf")
    assert "alpha" in result.reply
    tool_events = [e for e in agent.trajectory.events if e["type"] == "tool"]
    assert len(tool_events) == 1
    event = tool_events[0]
    assert event["tool"] == "mineru__parse_documents"
    assert event["ok"] is True
    assert "--- paper.pdf ---" in event["output"]
    startup = [e for e in agent.trajectory.events if e["type"] == "mcp_server"]
    assert len(startup) == 1
    assert startup[0]["server"] == "mineru"
    assert startup[0]["status"] == "connected"
    agent.close()


def test_a_failed_parse_gives_the_model_a_named_reason_not_a_guess(settings, tmp_path):
    log = tmp_path / "args.jsonl"
    settings = fake_settings(settings, behavior="partial")
    settings.mcp_servers[0].env["FAKE_MCP_ARGS_LOG"] = str(log)
    manager = McpManager(list(settings.mcp_servers))
    agent = Agent(
        settings,
        memory=None,
        mcp_manager=manager,
        adapter=script(
            tool_call("mineru__parse_documents", {"file_sources": ["ok.pdf", "locked.pdf"]}),
            text("ok.pdf parsed; locked.pdf failed because it is encrypted."),
        ),
    )
    result = agent.respond("read these two files")
    assert "encrypted" in result.reply
    event = [e for e in agent.trajectory.events if e["type"] == "tool"][0]
    assert "locked.pdf: error — file is encrypted" in event["output"]
    agent.close()


def test_agent_startup_with_a_broken_server_records_a_diagnostic_and_still_answers(
    settings,
):
    settings = fake_settings(settings, behavior="fail_handshake")
    manager = McpManager(list(settings.mcp_servers))
    agent = Agent(
        settings,
        memory=None,
        mcp_manager=manager,
        adapter=script(text("I cannot read documents right now.")),
    )
    assert "mineru__parse_documents" not in agent.tools.names()
    startup = [e for e in agent.trajectory.events if e["type"] == "mcp_server"]
    assert startup and startup[0]["status"] == "unavailable"
    assert startup[0]["reason"]
    result = agent.respond("summarize paper.pdf")
    assert result.reply
    agent.close()


def test_the_default_agent_without_servers_has_no_mcp_tools(settings):
    agent = Agent(settings, memory=None, adapter=script(text("hi")))
    assert not any("__" in name for name in agent.tools.names())
    agent.close()


def test_agent_close_terminates_the_server_subprocess(settings):
    import subprocess
    import time

    before = set(
        subprocess.run(["pgrep", "-f", "mcp_fakes.py"], capture_output=True, text=True)
        .stdout.split()
    )
    agent = make_agent(settings, adapter=script(text("hi")))
    after = set(
        subprocess.run(["pgrep", "-f", "mcp_fakes.py"], capture_output=True, text=True)
        .stdout.split()
    )
    children = after - before
    assert children
    agent.close()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        alive = [
            pid
            for pid in children
            if subprocess.run(["kill", "-0", pid], capture_output=True).returncode == 0
        ]
        if not alive:
            return
        time.sleep(0.1)
    raise AssertionError("the MCP server subprocess outlived Agent.close()")


def test_the_token_never_reaches_the_trajectory(settings):
    settings = fake_settings(settings)
    entry = settings.mcp_servers[0]
    settings.mcp_servers = (
        ServerConfig(
            name=entry.name,
            transport=entry.transport,
            command=entry.command,
            args=entry.args,
            env={**entry.env, "MINERU_API_TOKEN": "tok-super-secret"},
            timeout_seconds=entry.timeout_seconds,
            startup_timeout_seconds=entry.startup_timeout_seconds,
        ),
    )
    manager = McpManager(list(settings.mcp_servers))
    agent = Agent(
        settings,
        memory=None,
        mcp_manager=manager,
        adapter=script(
            tool_call("mineru__parse_documents", {"file_sources": ["a.pdf"]}),
            text("done"),
        ),
    )
    agent.respond("parse a.pdf")
    for event in agent.trajectory.events:
        assert "tok-super-secret" not in json.dumps(event)
    agent.close()
