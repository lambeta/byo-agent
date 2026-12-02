"""The closed tool set: domain tools plus the enabled local file and search tools."""

from __future__ import annotations

from byo.tools import (
    calendar,
    file_tools,
    memory_admin,
    messages,
    notes,
    ontology,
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
    ontology_service=None,
    workspace=None,
    mcp_manager=None,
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
    if getattr(settings, "ontology_enabled", True):
        service = ontology_service or default_ontology_service(settings)
        for tool in ontology.make_tools(settings, service):
            registry.register(tool)
    if memory is not None:
        for tool in memory_admin.make_tools(conn, settings, memory):
            registry.register(tool)
    _register_local_tools(registry, settings, root)
    # MCP tools land last: their <server>__<tool> names cannot shadow a built-in,
    # and registering after the closed set keeps that guarantee visible. The
    # built-in names are the reserved set for the deterministic conflict rules:
    # a mirrored name colliding with one is dropped and reported at startup.
    from byo.mcp.tools import make_tools as make_mcp_tools

    registry.builtin_names = registry.names()
    for tool in make_mcp_tools(settings, mcp_manager, reserved=registry.builtin_names):
        registry.register(tool)
    return registry


def default_ontology_service(settings):
    from byo.ontology.client import HttpOntologyClient
    from byo.ontology.service import OntologyService

    return OntologyService(
        HttpOntologyClient(
            base_url=settings.ontology_base_url,
            timeout=settings.ontology_timeout_seconds,
        )
    )


def _register_local_tools(registry, settings, root) -> None:
    """Register the enabled local tools against the captured workspace root.

    Each flag controls exactly one declaration, so disabling one tool never
    changes another and a direct call to a disabled name stays equivalent to an
    unknown tool. The shell tool lands in a later phase (T025).
    """
    for module in (file_tools, search_tools, shell_tool):
        for tool in module.make_tools(root, settings):
            registry.register(tool)
