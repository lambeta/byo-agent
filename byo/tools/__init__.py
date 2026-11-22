"""The tool set is closed: calendar, notes, messages, weather, web search, and memory admin."""

from __future__ import annotations

from byo.tools import calendar, memory_admin, messages, notes, weather, web_search
from byo.tools.registry import ToolRegistry


def build_registry(
    conn,
    settings,
    memory=None,
    weather_client=None,
    weather_clock=None,
    web_search_service=None,
) -> ToolRegistry:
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
    return registry
