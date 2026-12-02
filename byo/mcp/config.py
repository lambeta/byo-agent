"""MCP server configuration — one JSON list in BYO_MCP_SERVERS, parsed once.

Mechanism: load_settings() hands the raw JSON value here; parse_servers() turns it
into frozen ServerConfig entries or raises ConfigError with the fix in the message.
When the variable is unset, default_servers() supplies the built-in MinerU entry, so
parsing documents works with zero configuration; "[]" disables MCP entirely.

Rejected alternative: per-server environment variables (BYO_MCP_MINERU_COMMAND, ...).
The count of servers is open-ended, and numbered variables would need their own
ordering and deletion rules; one JSON list has neither problem.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

MINERU_SERVER_NAME = "mineru"
MINERU_COMMAND = "uvx"
MINERU_PACKAGE = "mineru-open-mcp"

TRANSPORTS = ("stdio", "http")

# MinerU's documented per-file ceilings, read from the server's own source:
# without a token the Flash path accepts 20 pages / 10 MB (Markdown only); with
# MINERU_API_TOKEN the precision path accepts 200 pages / 200 MB.
MINERU_FLASH_MAX_BYTES = 10 * 1024 * 1024
MINERU_PRECISION_MAX_BYTES = 200 * 1024 * 1024


class McpConfigError(RuntimeError):
    """An MCP configuration problem a person can fix, with the fix in the message."""


@dataclass(frozen=True)
class ServerConfig:
    name: str
    transport: str  # "stdio" launches a local process; "http" reaches an endpoint
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    timeout_seconds: int = 120
    startup_timeout_seconds: int = 30

    def launch_line(self) -> str:
        """A secret-free description for diagnostics: never env values or URL query."""
        if self.transport == "stdio":
            return " ".join([self.command, *self.args])
        return redact_url(self.url)


def redact_url(url: str) -> str:
    """Drop the query and fragment: secrets ride there, and diagnostics keep none."""
    for mark in ("?", "#"):
        if mark in url:
            url = url.split(mark, 1)[0]
    return url


def mineru_mode(env: dict[str, str]) -> str:
    """The path the server will take, decided by the token's presence alone."""
    return "precision" if (env.get("MINERU_API_TOKEN") or "").strip() else "flash"


def default_servers(env: dict[str, str]) -> list[ServerConfig]:
    """The built-in MinerU entry: the official server via uvx over stdio.

    MINERU_API_TOKEN is copied from the person's environment when present, because
    the launched child only inherits a safe allowlist, never the full environment.
    """
    child_env: dict[str, str] = {}
    token = (env.get("MINERU_API_TOKEN") or "").strip()
    if token:
        child_env["MINERU_API_TOKEN"] = token
    return [
        ServerConfig(
            name=MINERU_SERVER_NAME,
            transport="stdio",
            command=MINERU_COMMAND,
            args=(MINERU_PACKAGE,),
            env=child_env,
            timeout_seconds=600,
            # The first uvx launch downloads the server and its dependencies.
            startup_timeout_seconds=120,
        )
    ]


def parse_servers(raw: str, env: dict[str, str]) -> list[ServerConfig]:
    """Parse BYO_MCP_SERVERS: unset/empty means the default MinerU entry, "[]" none."""
    text = (raw or "").strip()
    if not text:
        return default_servers(env)
    try:
        entries = json.loads(text)
    except ValueError as exc:
        raise McpConfigError(
            f"BYO_MCP_SERVERS is not valid JSON ({exc}). "
            'Expected a list like [{{"name": "mineru", "command": "uvx", '
            '"args": ["mineru-open-mcp"]}}], or "[]" to disable MCP.'
        ) from exc
    if not isinstance(entries, list):
        raise McpConfigError("BYO_MCP_SERVERS must be a JSON list of server entries.")
    servers = [_parse_entry(index, entry) for index, entry in enumerate(entries)]
    seen: set[str] = set()
    for server in servers:
        if server.name in seen:
            raise McpConfigError(
                f"BYO_MCP_SERVERS names server {server.name!r} twice; "
                "each entry needs a unique name."
            )
        seen.add(server.name)
    return servers


def _parse_entry(index: int, entry: Any) -> ServerConfig:
    where = f"BYO_MCP_SERVERS entry {index + 1}"
    if not isinstance(entry, dict):
        raise McpConfigError(f"{where} must be a JSON object, got {type(entry).__name__}.")
    name = str(entry.get("name") or "").strip()
    if not name:
        raise McpConfigError(f"{where} needs a non-empty \"name\".")
    if not name.replace("_", "").replace("-", "").isalnum():
        raise McpConfigError(
            f"{where} name {name!r} may only use letters, digits, '-' and '_': "
            "it becomes part of the tool names the model sees."
        )
    command = str(entry.get("command") or "").strip()
    url = str(entry.get("url") or "").strip()
    transport = str(entry.get("transport") or ("http" if url else "stdio")).strip().lower()
    if transport not in TRANSPORTS:
        raise McpConfigError(
            f"{where} transport is {transport!r}; expected 'stdio' or 'http'."
        )
    if transport == "stdio" and not command:
        raise McpConfigError(
            f"{where} ({name}) needs a \"command\" to launch, e.g. \"uvx\"."
        )
    if transport == "http" and not url:
        raise McpConfigError(f"{where} ({name}) needs a \"url\" to reach.")
    args = entry.get("args") or []
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise McpConfigError(f"{where} ({name}) \"args\" must be a list of strings.")
    child_env = _string_map(entry.get("env"), f"{where} ({name}) \"env\"")
    headers = _string_map(entry.get("headers"), f"{where} ({name}) \"headers\"")
    enabled = entry.get("enabled", True)
    if not isinstance(enabled, bool):
        raise McpConfigError(f"{where} ({name}) \"enabled\" must be true or false.")
    return ServerConfig(
        name=name,
        transport=transport,
        command=command,
        args=tuple(args),
        env=child_env,
        url=url,
        headers=headers,
        enabled=enabled,
        timeout_seconds=_positive_int(entry, "timeout_seconds", 120, where, name),
        startup_timeout_seconds=_positive_int(
            entry, "startup_timeout_seconds", 30, where, name
        ),
    )


def _string_map(value: Any, where: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise McpConfigError(f"{where} must be an object of string keys and values.")
    return dict(value)


def _positive_int(entry: dict, key: str, default: int, where: str, name: str) -> int:
    value = entry.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise McpConfigError(f"{where} ({name}) \"{key}\" must be a positive whole number.")
    return value
