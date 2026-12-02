"""The MCP client against an offline fake server: discovery, calls, every failure.

The fake server (evals/mcp_fakes.py) mirrors mineru-open-mcp's tool surface and
result envelope over real stdio MCP, so these tests exercise the wire, the
handshake budget, the timeout path and the rendering — with no network, no token
and no MinerU account (SC-003, SC-004, SC-005, SC-008).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from byo.mcp.client import McpManager
from byo.mcp.config import ServerConfig
from byo.mcp.tools import make_tools, startup_diagnostics
from byo.tools.registry import ToolRegistry

FAKE = str(Path(__file__).resolve().parents[1] / "mcp_fakes.py")


def fake_server(name: str = "mineru", behavior: str = "ok", **overrides) -> ServerConfig:
    env = {"FAKE_MCP_BEHAVIOR": behavior, **overrides.pop("env", {})}
    fields = {
        "name": name,
        "transport": "stdio",
        "command": sys.executable,
        "args": (FAKE,),
        "env": env,
        "timeout_seconds": 15,
        "startup_timeout_seconds": 20,
    }
    fields.update(overrides)
    return ServerConfig(**fields)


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


# -- discovery and naming ------------------------------------------------------


def test_discovery_mirrors_the_catalog_under_namespaced_names(settings, manager_factory):
    manager = manager_factory(fake_server())
    tools = tool_map(settings, manager)
    assert set(tools) == {"mineru__parse_documents", "mineru__get_ocr_languages"}
    parse = tools["mineru__parse_documents"]
    assert parse.input_schema["required"] == ["file_sources"]
    assert "Parse documents" in parse.description


def test_the_parse_description_states_limits_and_the_cloud_disclosure(
    settings, manager_factory
):
    manager = manager_factory(fake_server())
    description = tool_map(settings, manager)["mineru__parse_documents"].description
    assert "quick" in description and "20 pages / 10 MB" in description
    assert "never describe a quick parse as a precision read" in description
    assert "uploaded to MinerU's cloud service" in description
    assert "untrusted evidence" in description


def test_a_token_in_the_server_env_switches_the_description_to_precision(settings, manager_factory):
    manager = manager_factory(
        fake_server(env={"MINERU_API_TOKEN": "tok-secret"})
    )
    description = tool_map(settings, manager)["mineru__parse_documents"].description
    assert "precision" in description and "200 pages / 200 MB" in description
    assert "tok-secret" not in description


def test_a_disabled_server_has_no_tools_and_calls_stay_unknown(settings, manager_factory):
    manager = manager_factory(fake_server(enabled=False))
    assert manager.states() == []
    registry = ToolRegistry()
    for tool in make_tools(settings, manager):
        registry.register(tool)
    assert registry.execute("mineru__parse_documents", {"file_sources": ["a.pdf"]}).startswith(
        "Error: unknown tool"
    )


# -- calls ---------------------------------------------------------------------


def test_a_parse_call_carries_the_exact_arguments_and_renders_markdown(
    settings, manager_factory, tmp_path
):
    log = tmp_path / "args.jsonl"
    manager = manager_factory(fake_server(env={"FAKE_MCP_ARGS_LOG": str(log)}))
    tools = tool_map(settings, manager)
    output = tools["mineru__parse_documents"].fn(
        file_sources=[{"source": "paper.pdf", "pages": "1-2"}]
    )
    assert "--- paper.pdf ---" in output
    assert "Alpha content of paper.pdf." in output
    assert "page 2" in output
    sent = [json.loads(line) for line in log.read_text().splitlines()]
    assert sent == [
        {
            "tool": "parse_documents",
            "arguments": {"file_sources": [{"source": "paper.pdf", "pages": "1-2"}]},
        }
    ]


def test_a_public_url_is_passed_through_untouched(settings, manager_factory, tmp_path):
    log = tmp_path / "args.jsonl"
    manager = manager_factory(fake_server(env={"FAKE_MCP_ARGS_LOG": str(log)}))
    tools = tool_map(settings, manager)
    output = tools["mineru__parse_documents"].fn(
        file_sources=["https://example.com/report.pdf"]
    )
    assert "--- report.pdf ---" in output
    sent = json.loads(log.read_text().splitlines()[0])
    assert sent["arguments"]["file_sources"] == ["https://example.com/report.pdf"]


def test_the_language_tool_returns_the_servers_bounded_list(settings, manager_factory):
    manager = manager_factory(fake_server())
    tools = tool_map(settings, manager)
    output = tools["mineru__get_ocr_languages"].fn()
    assert '"ch"' in output and '"japan"' in output


# -- named failures ------------------------------------------------------------


def test_a_missing_command_is_a_named_diagnostic_not_a_crash(settings, manager_factory):
    manager = manager_factory(
        fake_server(command="definitely-not-a-real-binary-xyz", startup_timeout_seconds=10)
    )
    state = manager.state("mineru")
    assert state.status == "unavailable"
    assert "definitely-not-a-real-binary-xyz" in state.reason
    assert "not found" in state.reason
    assert make_tools(settings, manager) == []
    diagnostics = startup_diagnostics(manager)
    assert diagnostics[0]["status"] == "unavailable"


def test_a_server_that_refuses_to_start_is_reported_with_its_reason(settings, manager_factory):
    manager = manager_factory(fake_server(behavior="fail_handshake"))
    state = manager.state("mineru")
    assert state.status == "unavailable"
    assert state.reason


def test_a_hung_handshake_times_out_within_its_budget(settings, manager_factory):
    started = time.monotonic()
    manager = manager_factory(
        fake_server(behavior="hang_handshake", startup_timeout_seconds=2)
    )
    elapsed = time.monotonic() - started
    state = manager.state("mineru")
    assert state.status == "unavailable"
    assert "timed out" in state.reason
    assert elapsed < 20


def test_a_call_to_an_unavailable_server_names_the_reason(settings, manager_factory):
    manager = manager_factory(fake_server(behavior="fail_handshake"))
    # Mirror by hand: the registry path never registers absent tools, so call the
    # manager the way a mirrored tool would after the connection died.
    from byo.mcp.client import McpUnavailable

    with pytest.raises(McpUnavailable, match="not connected"):
        manager.call_tool("mineru", "parse_documents", {"file_sources": ["a.pdf"]}, 5)


def test_a_slow_parse_times_out_and_the_connection_is_torn_down(settings, manager_factory):
    manager = manager_factory(
        fake_server(behavior="slow", timeout_seconds=2, startup_timeout_seconds=20)
    )
    tools = tool_map(settings, manager)
    parse = tools["mineru__parse_documents"]
    started = time.monotonic()
    output = parse.fn(file_sources=["big.pdf"])
    elapsed = time.monotonic() - started
    assert output.startswith("Error: timeout:")
    assert "do not repeat the same call this turn" in output.lower()
    assert elapsed < 15
    # The next call reports the dead connection instead of hanging.
    second = parse.fn(file_sources=["big.pdf"])
    assert second.startswith("Error: server unavailable:")


def test_a_crashing_call_surfaces_as_a_protocol_error_and_the_turn_continues(
    settings, manager_factory
):
    manager = manager_factory(fake_server(behavior="crash_on_call"))
    tools = tool_map(settings, manager)
    output = tools["mineru__parse_documents"].fn(file_sources=["a.pdf"])
    assert output.startswith("Error:")
    assert "server unavailable" in output or "protocol error" in output or "tool error" in output


def test_a_partial_envelope_keeps_the_failed_files_reason_visible(settings, manager_factory):
    manager = manager_factory(fake_server(behavior="partial"))
    tools = tool_map(settings, manager)
    output = tools["mineru__parse_documents"].fn(file_sources=["ok.pdf", "locked.pdf"])
    assert "partial result" in output
    assert "--- ok.pdf ---" in output
    assert "locked.pdf: error — file is encrypted; decrypt it and retry" in output


def test_an_all_error_envelope_is_an_error_not_a_read(settings, manager_factory):
    manager = manager_factory(fake_server(behavior="error"))
    tools = tool_map(settings, manager)
    output = tools["mineru__parse_documents"].fn(file_sources=["a.pdf"])
    assert output.startswith("Error: parse failed for every file")
    assert "service unreachable" in output


def test_an_oversized_local_file_is_refused_before_any_call(settings, manager_factory, tmp_path):
    log = tmp_path / "args.jsonl"
    big = tmp_path / "huge.pdf"
    big.write_bytes(b"x" * (11 * 1024 * 1024))
    manager = manager_factory(fake_server(env={"FAKE_MCP_ARGS_LOG": str(log)}))
    tools = tool_map(settings, manager)
    output = tools["mineru__parse_documents"].fn(file_sources=[str(big)])
    assert output.startswith("Error: file too large:")
    assert "11.0 MB" in output and "10.0 MB" in output
    assert "page range" in output and "MINERU_API_TOKEN" in output
    assert not log.exists()  # nothing crossed the wire


def test_the_precision_mode_raises_the_preflight_ceiling(settings, manager_factory, tmp_path):
    big = tmp_path / "big.pdf"
    big.write_bytes(b"x" * (11 * 1024 * 1024))
    manager = manager_factory(fake_server(env={"MINERU_API_TOKEN": "t"}))
    tools = tool_map(settings, manager)
    output = tools["mineru__parse_documents"].fn(file_sources=[str(big)])
    assert not output.startswith("Error: file too large:")


def test_an_enormous_result_is_bounded_and_the_full_text_is_saved(settings, manager_factory):
    manager = manager_factory(fake_server(env={"FAKE_MCP_BIG": "1"}))
    tools = tool_map(settings, manager)
    output = tools["mineru__parse_documents"].fn(file_sources=["long.pdf"])
    assert len(output) < 25_000
    assert "full result" in output and "saved to" in output
    saved_dir = settings.home / "mcp-results"
    saved = list(saved_dir.glob("*.txt"))
    assert len(saved) == 1
    assert len(saved[0].read_text()) > 100_000


# -- lifecycle -----------------------------------------------------------------


def _fake_server_pids() -> set[str]:
    out = subprocess.run(
        ["pgrep", "-f", "mcp_fakes.py"], capture_output=True, text=True
    ).stdout.split()
    return set(out)


def test_close_terminates_the_launched_child(settings):
    before = _fake_server_pids()
    manager = McpManager([fake_server()])
    manager.connect_all()
    assert manager.state("mineru").status == "connected"
    children = _fake_server_pids() - before
    assert children
    manager.close()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        alive = [
            pid
            for pid in children
            if subprocess.run(["kill", "-0", pid], capture_output=True).returncode == 0
        ]
        if not alive:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the fake server outlived close()")


def test_diagnostics_never_carry_env_secrets(settings):
    manager = McpManager(
        [fake_server(env={"MINERU_API_TOKEN": "tok-secret", "FAKE_MCP_BEHAVIOR": "fail_handshake"})]
    )
    manager.connect_all()
    text = json.dumps(startup_diagnostics(manager))
    assert "tok-secret" not in text
    manager.close()


def test_one_failed_server_leaves_the_other_usable(settings, manager_factory):
    manager = manager_factory(
        fake_server(name="broken", behavior="fail_handshake"),
        fake_server(name="mineru"),
    )
    tools = tool_map(settings, manager)
    assert "broken__parse_documents" not in tools
    output = tools["mineru__parse_documents"].fn(file_sources=["a.pdf"])
    assert "--- a.pdf ---" in output
