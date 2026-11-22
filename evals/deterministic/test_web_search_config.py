"""Configuration tests for the seven new web-search keys."""

from __future__ import annotations

import pytest

from byo.config import ConfigError, load_settings


def test_web_search_defaults(home):
    settings = load_settings(env={}, home=home)
    assert settings.web_search_enabled is True
    assert settings.web_search_timeout_seconds == 5
    assert settings.web_search_default_limit == 5
    assert settings.web_search_max_limit == 10
    assert settings.web_search_fallback == "deepseek"
    assert settings.web_search_tavily_api_key == ""
    assert settings.web_search_deepseek_api_key == ""


@pytest.mark.parametrize("value", ["true", "1", "yes", "TRUE", "Yes"])
def test_web_search_enabled_truthy(value, home):
    settings = load_settings(env={"BYO_WEB_SEARCH_ENABLED": value}, home=home)
    assert settings.web_search_enabled is True


@pytest.mark.parametrize("value", ["false", "0", "no", "FALSE", "No"])
def test_web_search_enabled_falsy(value, home):
    settings = load_settings(env={"BYO_WEB_SEARCH_ENABLED": value}, home=home)
    assert settings.web_search_enabled is False


def test_web_search_enabled_typo_is_a_config_error(home):
    with pytest.raises(ConfigError):
        load_settings(env={"BYO_WEB_SEARCH_ENABLED": "maybe"}, home=home)


def test_web_search_timeout_clamped(home):
    settings = load_settings(env={"BYO_WEB_SEARCH_TIMEOUT_SECONDS": "0"}, home=home)
    assert settings.web_search_timeout_seconds == 1
    settings = load_settings(env={"BYO_WEB_SEARCH_TIMEOUT_SECONDS": "99"}, home=home)
    assert settings.web_search_timeout_seconds == 15


def test_web_search_default_limit_clamped(home):
    settings = load_settings(env={"BYO_WEB_SEARCH_DEFAULT_LIMIT": "0"}, home=home)
    assert settings.web_search_default_limit == 1


def test_web_search_max_limit_clamped(home):
    settings = load_settings(env={"BYO_WEB_SEARCH_MAX_LIMIT": "0"}, home=home)
    assert settings.web_search_max_limit == 1
    settings = load_settings(env={"BYO_WEB_SEARCH_MAX_LIMIT": "99"}, home=home)
    assert settings.web_search_max_limit == 10


def test_web_search_fallback_enum(home):
    settings = load_settings(env={"BYO_WEB_SEARCH_FALLBACK": "none"}, home=home)
    assert settings.web_search_fallback == "none"
    settings = load_settings(env={"BYO_WEB_SEARCH_FALLBACK": "deepseek"}, home=home)
    assert settings.web_search_fallback == "deepseek"
    with pytest.raises(ConfigError):
        load_settings(env={"BYO_WEB_SEARCH_FALLBACK": "brave"}, home=home)


def test_web_search_keys_read(home):
    settings = load_settings(
        env={
            "BYO_WEB_SEARCH_TAVILY_API_KEY": "tvly-test-123",
            "BYO_WEB_SEARCH_DEEPSEEK_API_KEY": "sk-test-456",
        },
        home=home,
    )
    assert settings.web_search_tavily_api_key == "tvly-test-123"
    assert settings.web_search_deepseek_api_key == "sk-test-456"
