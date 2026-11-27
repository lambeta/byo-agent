"""The bash tool: argument gate, OS-enforced write confinement, and a bounded run.

Mechanism: the declaration mirrors the model-facing contract, the argument gate
repeats its bounds at runtime, the destructive policy runs before anything is
started, and a platform backend is probed before the command is spawned. The
child runs non-interactively in the canonical workspace, in its own session, so
a timeout can kill the whole process group. Output is drained continuously into
a bounded tail while every byte is counted, because a full pipe would otherwise
block the child.

Rejected alternative: a bare ``subprocess.run(shell=True)``. It offers no write
confinement, no group cleanup, and no bounded output, and it would let a
destructive command reach the host before the policy sees it.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from byo.tools.registry import Tool
from byo.tools.shell_policy import refusal_text, rule_for
from byo.tools.workspace import WorkspaceRoot

DEFAULT_TIMEOUT = 30
MAX_TIMEOUT = 120
MAX_COMMAND_CHARS = 16000
OUTPUT_TAIL_BYTES = 64 * 1024
BASH_PATH = "/bin/bash"
SEATBELT_PATH = "/usr/bin/sandbox-exec"
BWRAP_PATHS = ("/usr/bin/bwrap", "/bin/bwrap")
DEVICE_SINKS = ('"/dev/null"', '"/dev/stdout"', '"/dev/stderr"')

BASH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "command": {"type": "string", "minLength": 1, "maxLength": 16000},
        "timeout": {
            "type": "integer",
            "minimum": 1,
            "maximum": 120,
            "default": 30,
            "description": (
                "Whole-command timeout in seconds; the process group is killed and "
                "reaped on expiry."
            ),
        },
    },
    "required": ["command"],
}


@dataclass(frozen=True)
class ShellRequest:
    command: str
    timeout: int


@dataclass(frozen=True)
class ShellBackend:
    name: str
    argv: tuple[str, ...]
    probe_argv: tuple[str, ...]


@dataclass(frozen=True)
class ShellOutcome:
    status: str  # succeeded | failed | timed_out | refused | unavailable
    exit_code: int | None
    output_tail: str
    total_output_bytes: int
    truncated: bool
    rule_or_backend: str | None
    duration_ms: int


def validate_arguments(args: dict) -> str | None:
    unexpected = sorted(set(args) - {"command", "timeout"})
    if unexpected:
        names = ", ".join(unexpected)
        return f"Error: bash: unexpected argument(s) {names}; bash accepts command and timeout"
    if "command" not in args:
        return "Error: bash: command is required"
    command = args["command"]
    if not isinstance(command, str):
        return "Error: bash: command must be a string"
    if not command.strip():
        return "Error: bash: command must not be empty"
    if len(command) > MAX_COMMAND_CHARS:
        return (
            f"Error: bash: command is {len(command)} characters; "
            f"the limit is {MAX_COMMAND_CHARS}"
        )
    timeout = args.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        return f"Error: bash: timeout must be an integer between 1 and {MAX_TIMEOUT}"
    if not 1 <= timeout <= MAX_TIMEOUT:
        return f"Error: bash: timeout must be between 1 and {MAX_TIMEOUT} seconds"
    return None


def parse_arguments(args: dict) -> tuple[ShellRequest | None, str | None]:
    error = validate_arguments(args)
    if error is not None:
        return None, error
    return ShellRequest(command=args["command"], timeout=args.get("timeout", DEFAULT_TIMEOUT)), None


def _workspace_path(root: Path | WorkspaceRoot) -> Path:
    return root.canonical if isinstance(root, WorkspaceRoot) else Path(root)


def seatbelt_profile(workspace: Path) -> str:
    """A deny-default-else profile: same-user reads, writes only in the workspace."""
    sinks = " ".join(f"(literal {sink})" for sink in DEVICE_SINKS)
    return "\n".join(
        (
            "(version 1)",
            "(allow default)",
            "(deny file-write*)",
            f'(allow file-write* (subpath "{workspace}"))',
            f"(allow file-write-data {sinks})",
        )
    )


def seatbelt_argv(workspace: Path) -> tuple[str, ...]:
    return (SEATBELT_PATH, "-p", seatbelt_profile(workspace))


def bwrap_argv(workspace: Path) -> tuple[str, ...]:
    return (
        BWRAP_PATHS[0],
        "--die-with-parent",
        "--ro-bind",
        "/",
        "/",
        "--bind",
        str(workspace),
        str(workspace),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--chdir",
        str(workspace),
        "--",
    )


def backend_for(
    root: Path | WorkspaceRoot,
    *,
    platform: str | None = None,
    exists=os.path.exists,
) -> ShellBackend | None:
    workspace = _workspace_path(root)
    system = platform if platform is not None else sys.platform
    if system == "darwin":
        if not exists(SEATBELT_PATH):
            return None
        return ShellBackend(
            name="seatbelt",
            argv=seatbelt_argv(workspace),
            probe_argv=(SEATBELT_PATH, "-p", "(version 1)\n(allow default)", "/usr/bin/true"),
        )
    if system.startswith("linux"):
        for path in BWRAP_PATHS:
            if exists(path):
                argv = (path,) + bwrap_argv(workspace)[1:]
                return ShellBackend(
                    name="bubblewrap",
                    argv=argv,
                    probe_argv=argv + ("/usr/bin/true",),
                )
        return None
    return None


def _real_probe(argv: tuple[str, ...]) -> tuple[int, bytes]:
    try:
        completed = subprocess.run(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc).encode("utf-8", errors="replace")
    return completed.returncode, completed.stdout


class _TailSink:
    """Count every output byte while retaining only the last 64 KiB."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self.total = 0

    def feed(self, chunk: bytes) -> None:
        self.total += len(chunk)
        self._buffer += chunk
        if len(self._buffer) > OUTPUT_TAIL_BYTES:
            del self._buffer[: len(self._buffer) - OUTPUT_TAIL_BYTES]

    @property
    def truncated(self) -> bool:
        return self.total > OUTPUT_TAIL_BYTES

    def text(self) -> str:
        return bytes(self._buffer).decode("utf-8", errors="replace")


def _drain(stream, sink: _TailSink) -> None:
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                return
            sink.feed(chunk)
    finally:
        with contextlib.suppress(OSError, AttributeError):
            stream.close()


def _terminate(process, killpg) -> None:
    pid = getattr(process, "pid", None)
    if pid:
        with contextlib.suppress(OSError):
            killpg(pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        process.kill()


def execute(
    root: Path | WorkspaceRoot,
    request: ShellRequest,
    *,
    platform: str | None = None,
    exists=os.path.exists,
    spawn=subprocess.Popen,
    probe=_real_probe,
    clock=time.monotonic,
    killpg=os.killpg,
) -> ShellOutcome:
    """Run one request through the full gate; every failure is a typed outcome."""
    started = clock()
    workspace = _workspace_path(root)

    def outcome(status, *, exit_code=None, tail="", total=0, truncated=False, rule=None):
        return ShellOutcome(
            status=status,
            exit_code=exit_code,
            output_tail=tail,
            total_output_bytes=total,
            truncated=truncated,
            rule_or_backend=rule,
            duration_ms=max(0, int((clock() - started) * 1000)),
        )

    rule = rule_for(request.command)
    if rule is not None:
        return outcome("refused", rule=rule)
    if not (workspace.is_dir() and workspace.parent != workspace):
        return outcome(
            "unavailable",
            rule=f"the session workspace cannot host a shell: {workspace}",
        )
    backend = backend_for(workspace, platform=platform, exists=exists)
    if backend is None:
        system = platform if platform is not None else sys.platform
        return outcome(
            "unavailable",
            rule=f"no supported sandbox backend is available on {system}",
        )
    code, reason = probe(backend.probe_argv)
    if code != 0:
        detail = reason.decode("utf-8", errors="replace").strip() or f"exit {code}"
        return outcome("unavailable", rule=f"backend '{backend.name}' unavailable: {detail}")

    argv = backend.argv + (BASH_PATH, "--noprofile", "--norc", "-c", request.command)
    try:
        process = spawn(
            list(argv),
            cwd=str(workspace),
            env=os.environ.copy(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        return outcome("unavailable", rule=f"backend '{backend.name}' failed to start: {exc}")

    sink = _TailSink()
    reader = threading.Thread(target=_drain, args=(process.stdout, sink), daemon=True)
    reader.start()
    timed_out = False
    try:
        exit_code = process.wait(timeout=request.timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate(process, killpg)
        with contextlib.suppress(Exception):
            exit_code = process.wait()
    reader.join(5)
    tail = sink.text()
    if timed_out:
        return outcome(
            "timed_out",
            tail=tail,
            total=sink.total,
            truncated=sink.truncated,
            rule=backend.name,
        )
    status = "succeeded" if exit_code == 0 else "failed"
    return outcome(
        status,
        exit_code=exit_code,
        tail=tail,
        total=sink.total,
        truncated=sink.truncated,
        rule=backend.name,
    )


def render(outcome: ShellOutcome, request: ShellRequest, root: Path | WorkspaceRoot) -> str:
    workspace = _workspace_path(root)
    if outcome.status == "refused":
        return refusal_text(outcome.rule_or_backend or "")
    if outcome.status == "unavailable":
        return f"Error: bash: shell confinement unavailable: {outcome.rule_or_backend}"
    notice = ""
    if outcome.truncated:
        notice = (
            f"\n... output truncated: {outcome.total_output_bytes} bytes total; "
            f"showing the last {OUTPUT_TAIL_BYTES // 1024} KiB"
        )
    body = outcome.output_tail + notice
    if outcome.status == "timed_out":
        header = f"Error: bash timed out after {request.timeout} seconds"
    elif outcome.status == "failed":
        header = f"Error: bash exited with code {outcome.exit_code}"
    else:
        return body
    boundary = f"writes are confined to the session workspace {workspace}"
    return f"{header}\n{boundary}\n{body}"


def run_bash(root: WorkspaceRoot, args: dict) -> str:
    request, error = parse_arguments(args)
    if error is not None:
        return error
    # The policy gate runs here, before any runner is consulted: a refused
    # command must never reach a backend, not even an injected test double.
    rule = rule_for(request.command)
    if rule is not None:
        return refusal_text(rule)
    return render(execute(root, request), request, root)


def make_tools(root: WorkspaceRoot, settings) -> list[Tool]:
    if not getattr(settings, "bash_enabled", True):
        return []
    return [
        Tool(
            name="bash",
            description=(
                "Execute one non-interactive shell command in the session workspace "
                "with a finite timeout, combined bounded output, and OS-enforced "
                "workspace write confinement."
            ),
            input_schema=BASH_SCHEMA,
            fn=lambda **kwargs: run_bash(root, kwargs),
        )
    ]
