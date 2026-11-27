"""The closed tool set: domain tools plus the enabled local file and search tools."""

from __future__ import annotations

from byo.tools import (
    calendar,
    file_tools,
    memory_admin,
    messages,
    notes,
    search_tools,
    shell_tool,
    weather,
    web_search,
)
from byo.tools.registry import ToolRegistry
from byo.tools.workspace import resolve_workspace


def build_registry(
    conn,
    settings,
    memory=None,
    weather_client=None,
    weather_clock=None,
    web_search_service=None,
    workspace=None,
) -> ToolRegistry:
    root = resolve_workspace(workspace)
    registry = ToolRegistry()
    for tool in calendar.make_tools(conn, settings):
        registry.register(tool)
    for tool in notes.make_tools(conn, settings, memory=memory):
        registry.register(tool)
    for tool in messages.make_tools(conn, settings):
        registry.register(tool)
    for tool in weather.make_tools(conn, settings, client=weather_client, clock=weather_clock):
        registry.register(tool)
    if web_search_service is not None:
        for tool in web_search.make_tools(settings, web_search_service):
            registry.register(tool)
    if memory is not None:
        for tool in memory_admin.make_tools(conn, settings, memory):
            registry.register(tool)
    _register_local_tools(registry, settings, root)
    return registry


def _register_local_tools(registry, settings, root) -> None:
    """Register the enabled local tools against the captured workspace root.

    Each flag controls exactly one declaration, so disabling one tool never
    changes another and a direct call to a disabled name stays equivalent to an
    unknown tool. The shell tool lands in a later phase (T025).
    """
    for module in (file_tools, search_tools, shell_tool):
        for tool in module.make_tools(root, settings):
            registry.register(tool)
