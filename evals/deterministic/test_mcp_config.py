"""BYO_MCP_SERVERS parsing: defaults, validation and secret-free diagnostics."""

from __future__ import annotations

import pytest

from byo.config import ConfigError, load_settings
from byo.mcp.config import (
    MINERU_FLASH_MAX_BYTES,
    MINERU_PRECISION_MAX_BYTES,
    McpConfigError,
    mineru_mode,
    parse_servers,
    redact_url,
)


def test_unset_variable_supplies_the_builtin_mineru_entry():
    servers = parse_servers("", env={})
    assert len(servers) == 1
    server = servers[0]
    assert server.name == "mineru"
    assert server.transport == "stdio"
    assert server.command == "uvx"
    assert server.args == ("mineru-open-mcp",)
    assert server.enabled is True
    # Without a token the quick path applies, and no secret is invented.
    assert server.env == {}
    assert mineru_mode(server.env) == "flash"


def test_a_configured_token_switches_the_mode_and_reaches_the_child():
    servers = parse_servers("", env={"MINERU_API_TOKEN": "tok-123"})
    server = servers[0]
    assert mineru_mode(server.env) == "precision"
    assert server.env["MINERU_API_TOKEN"] == "tok-123"
    # The launch line is what diagnostics show; it never carries the secret.
    assert "tok-123" not in server.launch_line()


def test_an_empty_list_disables_mcp():
    assert parse_servers("[]", env={}) == []


def test_invalid_json_is_a_config_error_with_the_fix():
    with pytest.raises(McpConfigError, match="not valid JSON"):
        parse_servers("{nope", env={})


@pytest.mark.parametrize(
    "raw, complaint",
    [
        ('{"name": "x"}', "must be a JSON list"),
        ('[{"command": "uvx"}]', 'needs a non-empty "name"'),
        ('[{"name": "a b", "command": "uvx"}]', "letters, digits"),
        ('[{"name": "x"}]', 'needs a "command"'),
        ('[{"name": "x", "url": ""}]', 'needs a "command"'),
        (
            '[{"name": "x", "transport": "carrier-pigeon", "command": "c"}]',
            "expected 'stdio' or 'http'",
        ),
        ('[{"name": "x", "transport": "http"}]', 'needs a "url"'),
        ('[{"name": "x", "command": "c", "args": "not-a-list"}]', "list of strings"),
        ('[{"name": "x", "command": "c", "env": {"K": 1}}]', "string keys and values"),
        ('[{"name": "x", "command": "c", "enabled": "yes"}]', "true or false"),
        ('[{"name": "x", "command": "c", "timeout_seconds": 0}]', "positive whole number"),
        ('[{"name": "x", "command": "c"}, {"name": "x", "command": "d"}]', "twice"),
    ],
)
def test_bad_entries_name_the_problem(raw, complaint):
    with pytest.raises(McpConfigError, match=complaint):
        parse_servers(raw, env={})


def test_a_valid_two_server_list_parses_both_transports():
    raw = (
        '[{"name": "mineru", "command": "uvx", "args": ["mineru-open-mcp"],'
        ' "env": {"MINERU_API_TOKEN": "t"}, "timeout_seconds": 600},'
        ' {"name": "notes", "url": "http://127.0.0.1:9000/mcp",'
        ' "headers": {"Authorization": "Bearer x"}, "enabled": false}]'
    )
    mineru, notes = parse_servers(raw, env={})
    assert mineru.transport == "stdio"
    assert mineru.timeout_seconds == 600
    assert notes.transport == "http"
    assert notes.enabled is False
    assert notes.headers["Authorization"] == "Bearer x"


def test_load_settings_surfaces_mcp_errors_as_config_errors(home):
    with pytest.raises(ConfigError, match="BYO_MCP_SERVERS"):
        load_settings(env={"BYO_HOME": str(home), "BYO_MCP_SERVERS": "{nope"}, home=home)


def test_load_settings_defaults_to_mineru_and_honors_the_disable(home):
    default = load_settings(env={"BYO_HOME": str(home)}, home=home)
    assert [s.name for s in default.mcp_servers] == ["mineru"]
    off = load_settings(
        env={"BYO_HOME": str(home), "BYO_MCP_SERVERS": "[]"}, home=home
    )
    assert off.mcp_servers == ()


def test_redact_url_drops_query_and_fragment():
    assert redact_url("https://h/mcp?token=secret#f") == "https://h/mcp"
    assert redact_url("https://h/mcp") == "https://h/mcp"


def test_the_documented_ceilings_match_the_server_contract():
    assert MINERU_FLASH_MAX_BYTES == 10 * 1024 * 1024
    assert MINERU_PRECISION_MAX_BYTES == 200 * 1024 * 1024
