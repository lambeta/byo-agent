"""MCP client — handshake, discovery, calls and teardown for configured servers.

Mechanism: one background asyncio loop owns every server connection. Each server
gets a single worker task that enters its transport, performs the handshake and
tool discovery within a bounded startup budget, then serves calls from a queue;
owning the whole connection in one task keeps the SDK's cancel scopes balanced.
The synchronous agent calls in through call_tool() and always gets an outcome —
a result, a timeout, or a named failure — never a hang. close() ends every worker,
which terminates launched child processes and HTTP sessions.

Rejected alternative: opening a fresh connection per call. A MinerU parse already
takes minutes; paying process launch and handshake on every call would multiply
that, and per-call processes are the ones that outlive a crashed session.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import os
import tempfile
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from byo.mcp.config import ServerConfig, redact_url

# A failure reason is one line of diagnostic text, never a dump.
REASON_LIMIT = 200


class McpUnavailable(RuntimeError):
    """The server is not connected; the message says why and is safe to show."""


class McpTimeout(RuntimeError):
    """A call exceeded its wait budget; the connection is torn down."""


class _ConnectionBroken(RuntimeError):
    """Internal: ends the worker after a timeout so the transport is torn down."""


@dataclass
class RemoteTool:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ServerState:
    config: ServerConfig
    status: str = "pending"  # "connected" | "unavailable" | "disabled"
    reason: str = ""
    tools: list[RemoteTool] = field(default_factory=list)
    instructions: str = ""


@dataclass
class _Call:
    tool: str
    args: dict[str, Any]
    timeout: float
    future: concurrent.futures.Future


class McpManager:
    """Owns every configured server's connection for the life of one Agent."""

    def __init__(self, servers: list[ServerConfig]) -> None:
        self._states = {
            server.name: ServerState(config=server)
            for server in servers
            if server.enabled
        }
        self._queues: dict[str, asyncio.Queue] = {}
        self._workers: dict[str, concurrent.futures.Future] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._connected = False

    # -- lifecycle -----------------------------------------------------------

    def connect_all(self) -> list[ServerState]:
        """Connect every enabled server within its startup budget; never raises."""
        if self._connected:
            return self.states()
        self._connected = True
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._loop.run_forever, name="byo-mcp", daemon=True
        )
        self._thread.start()
        pending = []
        for name, state in self._states.items():
            queue: asyncio.Queue = asyncio.Queue()
            self._queues[name] = queue
            ready: concurrent.futures.Future = concurrent.futures.Future()
            budget = state.config.startup_timeout_seconds
            future = asyncio.run_coroutine_threadsafe(
                self._serve(state, queue, ready), self._loop
            )
            self._workers[name] = future
            pending.append((state, ready, budget))
        # Each worker signals readiness after its bounded handshake; this wait only
        # guards the guard, so a wedged worker cannot hang startup.
        for state, ready, budget in pending:
            try:
                ready.result(timeout=budget + 30)
            except Exception:  # noqa: BLE001 - a broken worker is a diagnostic
                if state.status == "pending":
                    state.status = "unavailable"
                    state.reason = "startup did not finish within its budget"
        return self.states()

    def states(self) -> list[ServerState]:
        return list(self._states.values())

    def state(self, name: str) -> ServerState | None:
        return self._states.get(name)

    def close(self) -> None:
        """End every worker task, then the loop; launched children die with them."""
        if self._loop is None:
            return
        loop = self._loop
        for queue in self._queues.values():
            loop.call_soon_threadsafe(queue.put_nowait, None)
        # Each worker exits its transport on the sentinel, which terminates the
        # launched child; wait for that before the loop stops, bounded per worker.
        for name, future in self._workers.items():
            budget = self._states[name].config.startup_timeout_seconds
            with contextlib.suppress(Exception):  # teardown is best-effort, never fatal
                future.result(timeout=min(budget, 10))
        self._loop = None
        if self._thread is not None:
            loop.call_soon_threadsafe(loop.stop)
            self._thread.join(timeout=10)
            self._thread = None

    # -- calls ---------------------------------------------------------------

    def call_tool(
        self, server_name: str, tool: str, args: dict[str, Any], timeout: float
    ) -> Any:
        """One tool call, bounded by timeout; raises McpUnavailable or McpTimeout."""
        state = self._states.get(server_name)
        if state is None:
            raise McpUnavailable(f"server '{server_name}' is not configured or is disabled")
        if state.status != "connected":
            raise McpUnavailable(
                f"server '{server_name}' is not connected: {state.reason or 'unknown reason'}"
            )
        if self._loop is None:
            raise McpUnavailable(f"server '{server_name}' connection is closed")
        call = _Call(tool=tool, args=args, timeout=timeout, future=concurrent.futures.Future())
        self._loop.call_soon_threadsafe(self._queues[server_name].put_nowait, call)
        try:
            return call.future.result(timeout=timeout + 10)
        except concurrent.futures.TimeoutError as exc:
            raise McpTimeout(
                f"'{tool}' on server '{server_name}' did not answer within "
                f"{int(timeout)}s"
            ) from exc

    # -- the per-server worker (runs on the loop thread) ----------------------

    async def _serve(
        self, state: ServerState, queue: asyncio.Queue, ready: concurrent.futures.Future
    ) -> None:
        config = state.config
        # The child's stderr goes to a file, not the parent's stream: the SDK's
        # default needs a real file descriptor (pytest's captured stderr has none),
        # and the tail becomes the diagnostic excerpt when the handshake fails.
        errlog = tempfile.NamedTemporaryFile(  # noqa: SIM115 - closed in finally below
            mode="w+", prefix=f"byo-mcp-{config.name}-", suffix=".log", delete=False
        )
        try:
            async with _transport(config, errlog) as (read, write):
                from mcp import ClientSession

                async with ClientSession(read, write) as session:

                    init = await asyncio.wait_for(
                        session.initialize(), timeout=config.startup_timeout_seconds
                    )
                    listed = await asyncio.wait_for(
                        session.list_tools(), timeout=config.startup_timeout_seconds
                    )
                    state.tools = [
                        RemoteTool(
                            name=t.name,
                            description=t.description or "",
                            input_schema=_schema_of(t),
                        )
                        for t in listed.tools
                    ]
                    state.instructions = _bounded(getattr(init, "instructions", "") or "")
                    state.status = "connected"
                    ready.set_result(None)
                    await self._serve_calls(state, session, queue)
        except Exception as exc:  # noqa: BLE001 - every failure becomes a named reason
            state.status = "unavailable"
            if isinstance(exc, _ConnectionBroken):
                state.reason = _bounded(str(exc))
            elif state.tools:
                # The connection died between calls: say so once, then stay down.
                state.reason = _bounded(f"connection lost: {type(exc).__name__}: {exc}")
            else:
                state.reason = _connect_reason(config, exc, errlog.name)
        finally:
            state.tools = state.tools if state.status == "connected" else []
            if not ready.done():
                ready.set_result(None)
            self._fail_pending(queue, state)
            with contextlib.suppress(OSError):
                errlog.close()
                os.unlink(errlog.name)

    async def _serve_calls(self, state: ServerState, session, queue: asyncio.Queue) -> None:
        while True:
            item = await queue.get()
            if item is None:
                return
            if not isinstance(item, _Call):
                continue
            try:
                result = await asyncio.wait_for(
                    session.call_tool(item.tool, item.args), timeout=item.timeout
                )
            except TimeoutError:
                item.future.set_exception(McpTimeout(
                    f"'{item.tool}' on server '{state.config.name}' did not answer "
                    f"within {int(item.timeout)}s"
                ))
                # A cancelled request leaves the session's state unknown; tear the
                # connection down rather than trust it, and say so on the next call.
                raise _ConnectionBroken(
                    f"a call timed out after {int(item.timeout)}s and the "
                    "connection was closed; it will reconnect on the next agent run"
                ) from None
            except Exception as exc:  # noqa: BLE001 - delivered to the caller as text
                item.future.set_exception(exc)
            else:
                item.future.set_result(result)

    def _fail_pending(self, queue: asyncio.Queue, state: ServerState) -> None:
        while True:
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            if isinstance(item, _Call) and not item.future.done():
                item.future.set_exception(
                    McpUnavailable(
                        f"server '{state.config.name}' is not connected: "
                        f"{state.reason or 'connection closed'}"
                    )
                )


@asynccontextmanager
async def _transport(config: ServerConfig, errlog):
    """Open one transport and yield its streams; the SDK cleans up on exit."""
    if config.transport == "http":
        from mcp.client.streamable_http import streamable_http_client

        client = None
        if config.headers:
            import httpx2

            client = httpx2.AsyncClient(headers=dict(config.headers))
        try:
            async with streamable_http_client(config.url, http_client=client) as streams:
                yield streams[0], streams[1]
        finally:
            if client is not None:
                await client.aclose()
        return
    from mcp.client.stdio import StdioServerParameters, get_default_environment, stdio_client

    params = StdioServerParameters(
        command=config.command,
        args=list(config.args),
        # The child gets the SDK's safe allowlist plus exactly the configured env;
        # the full parent environment (and its secrets) never crosses.
        env={**get_default_environment(), **config.env},
    )
    async with stdio_client(params, errlog=errlog) as (read, write):
        yield read, write


def _schema_of(tool) -> dict[str, Any]:
    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None)
    if isinstance(schema, dict) and schema:
        return schema
    return {"type": "object", "properties": {}}


def _connect_reason(config: ServerConfig, exc: Exception, errlog_path: str = "") -> str:
    """Map a connect failure to one named, actionable line, free of secrets."""
    # anyio transports wrap failures in ExceptionGroup; judge the first leaf.
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    name = type(exc).__name__
    text = str(exc)
    if isinstance(exc, FileNotFoundError) or "No such file" in text:
        return _bounded(
            f"launch failed: command '{config.command}' was not found; "
            "install it or point BYO_MCP_SERVERS at another command or URL"
        )
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return _bounded(
            f"handshake timed out after {config.startup_timeout_seconds}s"
        )
    if name in ("ConnectError", "ConnectTimeout"):
        return _bounded(f"endpoint unreachable: {redact_url(config.url)} ({text})")
    excerpt = _stderr_excerpt(errlog_path)
    if excerpt:
        return _bounded(f"{name}: {text} — server stderr: {excerpt}")
    if name == "MCPError" and config.transport == "http":
        # The SDK folds non-200 responses into one error without the status, so
        # the honest reason is the rejection itself, not a guessed cause.
        return _bounded(
            f"endpoint rejected the handshake: {text} at {redact_url(config.url)}"
        )
    if "401" in text or "403" in text:
        return _bounded(
            f"endpoint refused the credential (HTTP auth error) at "
            f"{redact_url(config.url)}"
        )
    return _bounded(f"{name}: {text}")


def _stderr_excerpt(path: str) -> str:
    """The last line the child wrote to stderr, for the failure diagnostic."""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = [line.strip() for line in handle if line.strip()]
    except OSError:
        return ""
    return lines[-1] if lines else ""


def _bounded(text: str) -> str:
    text = " ".join(str(text).split())
    return text[: REASON_LIMIT - 1] + "…" if len(text) > REASON_LIMIT else text
