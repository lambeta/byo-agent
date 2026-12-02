"""The MCP startup report and the `byo mcp` diagnostic command.

Mechanism: report_lines() renders the manager's startup diagnostics — one line per
configured server with its status, launch line and tools or its failure reason,
plus one line per tool the naming rules dropped — so the same words appear at
chat startup, in `byo mcp` and in the dashboard's Connections view. main()
rebuilds exactly what an agent would build (settings, manager, registry), prints
the report and exits 0 when every enabled server is connected, 1 when one is
unavailable and 2 when the configuration itself is broken, so scripts can gate
on the result.

Rejected alternative: a flags-laden command with --json and --watch modes. The
report's job is answering one question — what did my configuration connect, and
why not — and extra modes would answer questions nobody asked yet.
"""

from __future__ import annotations

from byo.mcp.client import McpManager
from byo.mcp.tools import make_tools, startup_diagnostics


def report_lines(diagnostics: list[dict]) -> list[str]:
    """Render the startup diagnostics as one readable line per fact."""
    lines: list[str] = []
    for entry in diagnostics:
        server = entry["server"]
        launch = f"{entry['transport']} · {entry['launch']}"
        if entry["status"] == "connected":
            tools = ", ".join(entry["tools"]) or "none"
            lines.append(f"mcp · {server} ({launch}) — connected · tools: {tools}")
        else:
            reason = entry["reason"] or "no reason recorded"
            lines.append(f"mcp · {server} ({launch}) — unavailable · {reason}")
        for conflict in entry.get("conflicts") or []:
            lines.append(
                f"mcp · {server} — dropped tool {conflict['tool']!r} "
                f"({conflict['name']}): {conflict['reason']}"
            )
    return lines


def diagnose(settings) -> tuple[list[str], bool]:
    """Connect every configured server and report; (lines, all_connected)."""
    manager = McpManager(list(settings.mcp_servers))
    try:
        manager.connect_all()
        # The report answers the question an agent would: which mirrored tools
        # survive the naming rules against the real built-in registry. Building
        # the registry offline is safe — no service is contacted here.
        from byo.db import connect
        from byo.tools import build_registry

        conn = connect(settings.home)
        try:
            registry = build_registry(conn, settings, memory=None, mcp_manager=None)
        finally:
            conn.close()
        reserved = registry.builtin_names
        diagnostics = startup_diagnostics(manager, reserved=reserved)
        mirrored = make_tools(settings, manager, reserved=reserved)
        lines = report_lines(diagnostics)
        lines.append(
            f"mcp · mirrored tools the agent sees: "
            f"{', '.join(tool.name for tool in mirrored) or 'none'}"
        )
        unhealthy = any(
            entry["status"] != "connected" for entry in diagnostics
        )
        return lines, not unhealthy
    finally:
        manager.close()


def main() -> int:
    from byo.config import ConfigError, load_settings

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration problem: {exc}")
        return 2
    if not settings.mcp_servers:
        print("MCP is off: BYO_MCP_SERVERS=[] configures no servers.")
        return 0
    settings.ensure_home()
    lines, healthy = diagnose(settings)
    for line in lines:
        print(line)
    if healthy:
        print("All configured servers are connected.")
    else:
        print(
            "Some servers are unavailable; the reasons above name the fix. "
            "Launch lines are secret-free: env values and URL queries never appear."
        )
    return 0 if healthy else 1


if __name__ == "__main__":
    raise SystemExit(main())
