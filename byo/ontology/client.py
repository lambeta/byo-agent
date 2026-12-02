"""Ontology transport — plain JSON calls plus one server-sent event stream.

Mechanism: HttpOntologyClient speaks to one Auto Ontology base URL over stdlib
urllib. JSON endpoints get a bounded read; POST /api/chat/completions is read
line by line as an SSE stream (heartbeats arrive as `: ping` comments and are
skipped) and each `data:` line is yielded as a decoded event dict. Failures are
typed: OntologyUnavailable (network, timeout, 5xx), OntologyHttpError (other
non-200, carrying the status and the body's detail) and OntologyBadData (a body
or event that is not the JSON we need). The service maps them onto the
person-facing categories; the transport never renders text.

Rejected alternative: adding an HTTP library with native SSE support. The
dependency budget is four and framework-free; the stream is `data:`-prefixed
JSON lines, which urllib already reads.

Rejected alternative: retrying a failed chat call. One question is many model
calls and tens of seconds; a blind retry doubles that cost and can collide with
the still-running first attempt on the server.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any, Protocol

USER_AGENT = "byo-agent ontology tool"
MAX_JSON_BYTES = 1_000_000
_SSE_DATA_PREFIX = "data:"
_SSE_DONE = "[DONE]"


class OntologyUpstreamError(Exception):
    """Base for the transport failures the service maps."""


class OntologyUnavailable(OntologyUpstreamError):
    """The service gave no usable answer: network, timeout or 5xx."""


class OntologyHttpError(OntologyUpstreamError):
    """A non-200 HTTP response other than 5xx, with the server's detail."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class OntologyBadData(OntologyUpstreamError):
    """The service answered, but not with the JSON shape we need."""


class OntologyClient(Protocol):
    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        ...

    def post_json(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        ...

    def stream_chat(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        ...


def _detail_from(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8"))
        if isinstance(payload, dict):
            detail = payload.get("detail") or payload.get("error")
            if detail:
                return str(detail)[:300]
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass
    return body.decode("utf-8", "replace").strip()[:300] or "no detail"


class HttpOntologyClient:
    def __init__(
        self,
        base_url: str = "http://localhost:3001",
        timeout: float = 300.0,
        open_url: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._open = open_url or urllib.request.urlopen

    def _request(self, path: str, data: bytes | None, params: dict[str, Any] | None) -> Any:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(
                {k: v for k, v in params.items() if v is not None}
            )
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        return urllib.request.Request(url, data=data, headers=headers)

    def _decode_json(self, body: bytes) -> dict[str, Any]:
        if len(body) > MAX_JSON_BYTES:
            raise OntologyBadData("the ontology service response exceeded 1 MB")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OntologyBadData("the ontology service response was not JSON") from exc
        if not isinstance(payload, dict):
            raise OntologyBadData("the ontology service response was not a JSON object")
        return payload

    def _open_checked(self, request: Any) -> Any:
        try:
            return self._open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            body = exc.read() if hasattr(exc, "read") else b""
            if 500 <= exc.code < 600:
                raise OntologyUnavailable(f"HTTP {exc.code}: {_detail_from(body)}") from exc
            raise OntologyHttpError(exc.code, _detail_from(body)) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OntologyUnavailable(str(exc)) from exc

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._open_checked(self._request(path, None, params)) as response:
            return self._decode_json(response.read(MAX_JSON_BYTES + 1))

    def post_json(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8")
        with self._open_checked(self._request(path, data, None)) as response:
            return self._decode_json(response.read(MAX_JSON_BYTES + 1))

    def stream_chat(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        data = json.dumps(body).encode("utf-8")
        request = self._request("/api/chat/completions", data, None)
        request.add_header("Accept", "text/event-stream")
        with self._open_checked(request) as response:
            try:
                yield from self._events(response)
            except (TimeoutError, OSError) as exc:
                raise OntologyUnavailable(str(exc)) from exc

    @staticmethod
    def _events(response: Any) -> Iterator[dict[str, Any]]:
        for raw in response:
                try:
                    line = raw.decode("utf-8").strip()
                except UnicodeDecodeError:
                    continue
                if not line.startswith(_SSE_DATA_PREFIX):
                    continue
                payload = line[len(_SSE_DATA_PREFIX) :].strip()
                if not payload or payload == _SSE_DONE:
                    continue
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError:
                    continue  # one malformed progress line must not lose the answer
                if isinstance(event, dict):
                    yield event
