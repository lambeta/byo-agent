"""Live settings: every read re-reads .env, and a save drives the next turn.

The dashboard keeps one Settings object, so these tests exercise the update path
end to end: a hand-edited file, a POST, the next chat, and the two refusals.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest
from scripted import script, text

from byo.app import Agent
from byo.ops.dashboard import make_server


@pytest.fixture
def adapter():
    return script(text("ok"))


@pytest.fixture
def server(settings, adapter):
    agent = Agent(settings, adapter=adapter, memory=None)
    srv = make_server(settings, agent=agent, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def call(server, path, payload=None):
    host, port = server.server_address
    url = f"http://{host}:{port}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if data else "GET",
    )
    with urllib.request.urlopen(request) as response:
        return response.read()


def status_call(server, path, payload=None):
    """Return (status, parsed body) for a call that may legitimately fail."""
    try:
        return 200, json.loads(call(server, path, payload))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def env_lines(settings):
    path = settings.dotenv_path
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_settings_get_reflects_a_hand_edited_env_file(server, settings):
    settings.dotenv_path.write_text("BYO_MODEL=glm-5.1\n", encoding="utf-8")

    payload = json.loads(call(server, "/api/settings"))

    assert payload["model"] == "glm-5.1"
    assert payload["reload_error"] is None
    assert payload["dotenv_path"] == str(settings.dotenv_path)


def test_settings_post_persists_and_reports_the_new_model(server, settings):
    status, payload = status_call(server, "/api/settings", {"model": "glm-test-9"})

    assert status == 200
    assert payload["settings"]["model"] == "glm-test-9"
    assert json.loads(call(server, "/api/settings"))["model"] == "glm-test-9"
    assert "BYO_MODEL=glm-test-9" in env_lines(settings)


def test_the_next_chat_uses_the_saved_model(server, adapter):
    status, _ = status_call(server, "/api/settings", {"model": "glm-test-9"})
    assert status == 200

    status, payload = status_call(server, "/api/chat", {"message": "hello"})

    assert status == 200
    assert payload["reply"] == "ok"
    assert adapter.calls[-1].model == "glm-test-9"


def test_an_unknown_provider_is_400_and_does_not_touch_the_env(server, settings):
    status, payload = status_call(server, "/api/settings", {"provider": "nonsense"})

    assert status == 400
    assert payload["error"]["code"] == "bad_request"
    assert env_lines(settings) == []


def test_a_provider_change_keeps_an_injected_adapter(server):
    agent = server.dashboard.agent
    injected = agent.adapter
    assert agent.adapter_is_default is False

    status, payload = status_call(server, "/api/settings", {"provider": "openai"})

    assert status == 200
    assert payload["settings"]["provider"] == "openai"
    assert agent.adapter is injected
