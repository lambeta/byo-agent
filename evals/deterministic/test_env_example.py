"""The example environment file must describe exactly the knobs the code reads."""

from __future__ import annotations

import tomllib
from pathlib import Path

from byo.config import load_settings

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {
    "BYO_HOME",
    "BYO_PROVIDER",
    "BYO_API_KEY",
    "BYO_BASE_URL",
    "BYO_MODEL",
    "BYO_SMALL_MODEL",
    "BYO_MAX_ITERATIONS",
    "BYO_MAX_TOKENS",
    "BYO_HISTORY_TURNS",
    "BYO_CONSOLIDATE_EVERY",
    "BYO_RETRIEVAL_TOP_K",
    "BYO_PORT",
    "BYO_WEATHER_ENABLED",
    "BYO_WEATHER_TIMEOUT_SECONDS",
    "BYO_WEATHER_DEFAULT_PLACE",
    "BYO_WEB_SEARCH_ENABLED",
    "BYO_WEB_SEARCH_TIMEOUT_SECONDS",
    "BYO_WEB_SEARCH_DEFAULT_LIMIT",
    "BYO_WEB_SEARCH_MAX_LIMIT",
    "BYO_WEB_SEARCH_FALLBACK",
    "BYO_WEB_SEARCH_TAVILY_API_KEY",
    "BYO_WEB_SEARCH_DEEPSEEK_API_KEY",
    "BYO_ONTOLOGY_ENABLED",
    "BYO_ONTOLOGY_BASE_URL",
    "BYO_ONTOLOGY_TIMEOUT_S",
    "BYO_READ_ENABLED",
    "BYO_BASH_ENABLED",
    "BYO_EDIT_ENABLED",
    "BYO_WRITE_ENABLED",
    "BYO_LS_ENABLED",
    "BYO_GREP_ENABLED",
    "BYO_FIND_ENABLED",
    "BYO_MCP_SERVERS",
}


def example() -> dict[str, str]:
    values = {}
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def test_every_knob_is_documented():
    assert set(example()) == EXPECTED


def test_documented_numeric_defaults_match_the_code(settings):
    values = example()
    loaded = load_settings(env={}, home=settings.home)
    assert int(values["BYO_MAX_ITERATIONS"]) == loaded.max_iterations
    assert int(values["BYO_MAX_TOKENS"]) == loaded.max_tokens
    assert int(values["BYO_HISTORY_TURNS"]) == loaded.history_turns
    assert int(values["BYO_CONSOLIDATE_EVERY"]) == loaded.consolidate_every
    assert int(values["BYO_RETRIEVAL_TOP_K"]) == loaded.retrieval_top_k
    assert int(values["BYO_PORT"]) == loaded.port
    assert values["BYO_PROVIDER"] == loaded.provider
    assert int(values["BYO_WEATHER_TIMEOUT_SECONDS"]) == loaded.weather_timeout_seconds
    assert loaded.weather_enabled is True
    assert int(values["BYO_WEB_SEARCH_TIMEOUT_SECONDS"]) == loaded.web_search_timeout_seconds
    assert int(values["BYO_WEB_SEARCH_DEFAULT_LIMIT"]) == loaded.web_search_default_limit
    assert int(values["BYO_WEB_SEARCH_MAX_LIMIT"]) == loaded.web_search_max_limit
    assert values["BYO_WEB_SEARCH_FALLBACK"] == loaded.web_search_fallback
    assert loaded.web_search_enabled is True
    for name in ("read", "bash", "edit", "write", "ls", "grep", "find"):
        assert values[f"BYO_{name.upper()}_ENABLED"] == "true"
        assert getattr(loaded, f"{name}_enabled") is True


def test_runtime_dependency_budget():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    # Five: the four original runtime dependencies plus the official mcp SDK,
    # admitted strictly as transport plumbing for the MCP client layer (FR-021).
    assert len(data["project"]["dependencies"]) == 5
