"""Web-search transport: a stdlib JSON POST client with a shared deadline.

Mechanism: urllib.request POST with a JSON body, a 256 KB response cap, and one
retry after 0.4 s only for a transient transport failure (URLError/timeout).
HTTP 5xx, 4xx, 429, 432, 402 and malformed bodies are returned once and never
retried. The service computes one deadline and passes the remaining budget to
every provider attempt; the client gives up when the budget is spent.

Rejected alternative: reuse byo.weather.client.HttpJsonClient. That is a GET
client that hides the status code the fallback trigger needs and maps statuses
to weather categories; extending it would entangle two features.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

MAX_BYTES = 256 * 1024
_USER_AGENT = "byo-agent web search tool"


@dataclass
class TransportFailure(Exception):
    """A transport-level problem (DNS, TCP, timeout) worth retrying once."""

    message: str
    retryable: bool = True

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message


@dataclass
class StatusFailure(Exception):
    """A non-200 HTTP response. `code` carries the status for provider mapping."""

    code: int
    body_preview: str
    retryable: bool = False

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"HTTP {self.code}: {self.body_preview}"


@dataclass
class MalformedJson(Exception):
    """A body that is not a JSON object, or exceeds the size cap."""

    message: str
    retryable: bool = False

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message


def default_sleep(seconds: float) -> None:
    time.sleep(seconds)


class HttpJsonClient:
    """POSTs JSON and returns the decoded dict. Retries transport once."""

    def __init__(
        self,
        timeout: float = 5.0,
        open_url=None,
        attempts: int = 2,
        delay: float = 0.4,
        sleep=None,
    ) -> None:
        self._timeout = timeout
        self._open = open_url or urllib.request.urlopen
        self._attempts = max(1, attempts)
        self._delay = delay
        self._sleep = sleep or default_sleep

    def post_json(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict,
        deadline_seconds: float | None = None,
    ) -> dict:
        """POST a JSON payload; return the decoded object.

        `deadline_seconds` is the remaining budget for this call. When None the
        client uses its own `timeout`. A single stalled handshake is retried
        once; any other failure is raised immediately.
        """
        body = json.dumps(payload).encode("utf-8")
        request_headers = {
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
            **headers,
        }
        budget = deadline_seconds if deadline_seconds is not None else self._timeout
        if budget <= 0:
            raise TransportFailure("deadline already spent")
        per_attempt = max(0.1, budget / self._attempts)

        last_exc: Exception | None = None
        for attempt in range(1, self._attempts + 1):
            request = urllib.request.Request(
                url, data=body, headers=request_headers, method="POST"
            )
            try:
                with self._open(request, timeout=per_attempt) as response:
                    raw = response.read(MAX_BYTES + 1)
                return self._parse_body(raw)
            except urllib.error.HTTPError as exc:
                raise StatusFailure(exc.code, self._body_preview(exc)) from exc
            except urllib.error.URLError as exc:
                last_exc = TransportFailure(str(exc.reason))
            except (TimeoutError, OSError) as exc:
                last_exc = TransportFailure(str(exc))
            except MalformedJson:
                raise
            except Exception as exc:  # urllib sometimes raises plain OSError subclasses
                last_exc = TransportFailure(str(exc))
            if attempt < self._attempts and last_exc is not None and last_exc.retryable:
                self._sleep(self._delay)
                last_exc = None
        if last_exc is not None:
            raise last_exc
        raise TransportFailure("no attempt made")  # pragma: no cover

    @staticmethod
    def _parse_body(raw: bytes) -> dict:
        if len(raw) > MAX_BYTES:
            raise MalformedJson(f"response body over {MAX_BYTES} bytes")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise MalformedJson(f"response is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise MalformedJson("response root is not a JSON object")
        return data

    @staticmethod
    def _body_preview(exc: urllib.error.HTTPError) -> str:
        try:
            raw = exc.read(200)
            return raw.decode("utf-8", errors="replace")[:200]
        except Exception:  # pragma: no cover - best effort
            return ""
