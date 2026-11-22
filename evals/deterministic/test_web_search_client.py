"""Transport tests for the web-search JSON POST client.

Covers: request URL/headers/body, 256 KB cap, retry only for transient transport
errors, never for 4xx/5xx/429/432/402 or malformed JSON, shared deadline, and the
typed failure hierarchy.
"""

from __future__ import annotations

import urllib.error

import pytest

from byo.websearch.client import (
    HttpJsonClient,
    MalformedJson,
    StatusFailure,
    TransportFailure,
)


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self, size: int = -1) -> bytes:
        return self.body if size < 0 else self.body[:size]

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc) -> bool:
        return False


def make_client(outcomes, timeout: float = 5.0, **kwargs):
    seen: dict = {"calls": [], "sleeps": []}
    queue = list(outcomes) if isinstance(outcomes, list) else [outcomes]

    def opener(request, timeout=None):
        seen["calls"].append((request, timeout))
        if not queue:
            raise AssertionError("opener called more times than scripted")
        outcome = queue.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return FakeResponse(outcome)

    kwargs.setdefault("sleep", lambda seconds: seen["sleeps"].append(seconds))
    return HttpJsonClient(timeout=timeout, open_url=opener, **kwargs), seen


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.test/x", code, "error", {}, None)


def test_posts_json_and_returns_the_decoded_object():
    client, seen = make_client(b'{"ok": true}', timeout=2.0)
    result = client.post_json("https://api.test/x", {"X-Test": "1"}, {"q": "hello"})
    assert result == {"ok": True}
    request, timeout = seen["calls"][-1]
    assert request.full_url == "https://api.test/x"
    assert request.get_header("X-test") == "1"
    assert request.get_header("User-agent") == "byo-agent web search tool"
    assert request.get_header("Content-type") == "application/json"
    assert timeout == 1.0


def test_a_stalled_handshake_is_retried_once():
    client, seen = make_client([TimeoutError("handshake"), b'{"ok": true}'])
    result = client.post_json("https://api.test/x", {}, {})
    assert result == {"ok": True}
    assert len(seen["calls"]) == 2
    assert seen["sleeps"] == [0.4]


def test_a_url_error_is_retried_once():
    client, seen = make_client(
        [urllib.error.URLError("no route"), b'{"ok": true}']
    )
    result = client.post_json("https://api.test/x", {}, {})
    assert result == {"ok": True}
    assert len(seen["calls"]) == 2


def test_a_5xx_is_not_retried():
    client, seen = make_client([http_error(503), b'{"ok": true}'])
    with pytest.raises(StatusFailure) as caught:
        client.post_json("https://api.test/x", {}, {})
    assert caught.value.code == 503
    assert len(seen["calls"]) == 1
    assert seen["sleeps"] == []


def test_a_429_is_not_retried():
    client, seen = make_client([http_error(429), b'{"ok": true}'])
    with pytest.raises(StatusFailure):
        client.post_json("https://api.test/x", {}, {})
    assert len(seen["calls"]) == 1


def test_a_432_is_not_retried():
    client, seen = make_client([http_error(432), b'{"ok": true}'])
    with pytest.raises(StatusFailure):
        client.post_json("https://api.test/x", {}, {})
    assert len(seen["calls"]) == 1


def test_a_402_is_not_retried():
    client, seen = make_client([http_error(402), b'{"ok": true}'])
    with pytest.raises(StatusFailure):
        client.post_json("https://api.test/x", {}, {})
    assert len(seen["calls"]) == 1


def test_a_404_is_not_retried():
    client, seen = make_client([http_error(404), b'{"ok": true}'])
    with pytest.raises(StatusFailure):
        client.post_json("https://api.test/x", {}, {})
    assert len(seen["calls"]) == 1


def test_exhausted_transport_attempts_report_the_count():
    client, seen = make_client([TimeoutError("t"), TimeoutError("t")])
    with pytest.raises(TransportFailure):
        client.post_json("https://api.test/x", {}, {})
    assert len(seen["calls"]) == 2
    assert seen["sleeps"] == [0.4]


def test_attempts_one_disables_the_retry():
    client, seen = make_client([TimeoutError("t"), b'{"ok": true}'], attempts=1)
    with pytest.raises(TransportFailure):
        client.post_json("https://api.test/x", {}, {})
    assert len(seen["calls"]) == 1
    assert seen["sleeps"] == []


def test_non_json_is_malformed_and_not_retried():
    client, seen = make_client(b"<html>nope</html>")
    with pytest.raises(MalformedJson):
        client.post_json("https://api.test/x", {}, {})
    assert len(seen["calls"]) == 1


def test_a_json_array_root_is_malformed():
    client, _ = make_client(b"[1, 2, 3]")
    with pytest.raises(MalformedJson):
        client.post_json("https://api.test/x", {}, {})


def test_body_over_the_cap_is_malformed():
    body = b'{"a": "' + b"x" * (256 * 1024 + 1) + b'"}'
    client, _ = make_client(body)
    with pytest.raises(MalformedJson):
        client.post_json("https://api.test/x", {}, {})


def test_shared_deadline_splits_the_budget():
    client, seen = make_client([TimeoutError("t"), b'{"ok": true}'], timeout=6.0)
    client.post_json("https://api.test/x", {}, {}, deadline_seconds=4.0)
    assert seen["calls"][0][1] == pytest.approx(2.0)


def test_zero_deadline_raises_without_a_call():
    client, seen = make_client(b'{"ok": true}')
    with pytest.raises(TransportFailure):
        client.post_json("https://api.test/x", {}, {}, deadline_seconds=0.0)
    assert seen["calls"] == []
