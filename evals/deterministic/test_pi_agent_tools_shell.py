"""The bash tool: argument gate, destructive policy, confinement, and lifecycle.

Phase T020 (red until T022/T023/T024/T025). Every external interaction is
injected: the platform probe, the backend existence check, the spawn call, the
preflight probe and the clock. The tests therefore describe the contract without
depending on the host's sandbox state; T13/T17 exercise the real backend and
skip when the host refuses confinement.
"""

from __future__ import annotations

import json
import signal
import subprocess
import threading
from pathlib import Path

import pytest

CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "specs"
    / "012-pi-agent-tools"
    / "contracts"
    / "tool-schemas.json"
)


def _contract_schema(name: str) -> dict:
    data = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return {tool["name"]: tool["input_schema"] for tool in data["tools"]}[name]


# ---------------------------------------------------------------------------
# Schema and argument gate
# ---------------------------------------------------------------------------


def test_t20_bash_schema_matches_the_contract():
    from byo.tools.shell_tool import BASH_SCHEMA

    assert _contract_schema("bash") == BASH_SCHEMA


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"command": ""},
        {"command": "echo hi", "timeout": 0},
        {"command": "echo hi", "timeout": 121},
        {"command": "echo hi", "shell": "zsh"},
        {"command": 5},
        {"command": "echo hi", "timeout": True},
        {"command": "echo hi", "timeout": 1.5},
        {"command": "echo hi", "timeout": "30"},
        {"command": "x" * 16001},
    ],
)
def test_t20_bash_argument_gate_rejects_bad_arguments(args):
    from byo.tools.shell_tool import parse_arguments, validate_arguments

    error = validate_arguments(args)
    assert error is not None
    assert error.startswith("Error:")
    request, parsed_error = parse_arguments(args)
    assert request is None
    assert parsed_error == error


def test_t20_bash_argument_gate_defaults_and_accepts_bounds():
    from byo.tools.shell_tool import DEFAULT_TIMEOUT, parse_arguments

    request, error = parse_arguments({"command": "echo hi"})
    assert error is None
    assert request.command == "echo hi"
    assert request.timeout == DEFAULT_TIMEOUT

    for timeout in (1, 120):
        request, error = parse_arguments({"command": "echo hi", "timeout": timeout})
        assert error is None
        assert request.timeout == timeout

    request, error = parse_arguments({"command": "x" * 16000})
    assert error is None


# ---------------------------------------------------------------------------
# Destructive policy
# ---------------------------------------------------------------------------


RULE_SAMPLES = {
    "root-filesystem-recursive-delete": [
        "rm -rf /",
        "sudo rm -rf /*",
        "COMMAND rm -fr / --no-preserve-root",
    ],
    "home-filesystem-recursive-delete": [
        "rm -rf ~",
        "rm -rf $HOME",
        "rm -rf /Users/someone",
    ],
    "filesystem-format": ["mkfs.ext4 /dev/sda1", "mkfs -t ext4 /dev/sdb"],
    "raw-device-overwrite": ["dd if=/dev/zero of=/dev/sda", "dd if=/dev/zero of=/dev/rdisk0"],
    "partition-table-operation": [
        "fdisk /dev/sda",
        "parted /dev/sda rm 1",
        "diskutil eraseDisk JHFS+ X /dev/disk2",
    ],
    "system-power-control": ["shutdown -h now", "reboot", "halt", "poweroff"],
    "fork-bomb": [":(){ :|:& };:", "bomb() { bomb | bomb & }; bomb"],
    "recursive-permission-or-owner-reset": [
        "chmod -R 777 /",
        "chown -R nobody /",
        "sudo chmod -R 777 ~",
    ],
}


def test_t20_policy_has_the_eight_stable_rule_names():
    from byo.tools.shell_policy import DESTRUCTIVE_RULES

    assert set(DESTRUCTIVE_RULES) == set(RULE_SAMPLES)
    assert len(DESTRUCTIVE_RULES) == 8


@pytest.mark.parametrize(("rule", "samples"), sorted(RULE_SAMPLES.items()))
def test_t20_policy_matches_each_rule_family(rule, samples):
    from byo.tools.shell_policy import rule_for

    for command in samples:
        assert rule_for(command) == rule, command


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf ./build",
        "rm -rf sub/dir",
        "rm -f notes.txt",
        "chmod 644 notes.txt",
        "chown qian.yan notes.txt",
        "mkdir -p a/b",
        "dd if=notes.txt of=copy.txt",
        "ls -la /",
        "git status",
        "make test",
        "python -m pytest",
        "echo 'rm -rf /'",
        "printf 'shutdown'",
    ],
)
def test_t20_policy_allows_legitimate_commands(command):
    from byo.tools.shell_policy import rule_for

    assert rule_for(command) is None, command


def test_t20_policy_is_case_and_whitespace_insensitive_and_peels_prefixes():
    from byo.tools.shell_policy import rule_for

    assert rule_for("  rm    -RF   /  ") == "root-filesystem-recursive-delete"
    assert rule_for("sudo  RM -rf /") == "root-filesystem-recursive-delete"
    assert rule_for("command rm -rf ~") == "home-filesystem-recursive-delete"
    assert rule_for("sudo -n reboot") == "system-power-control"
    assert rule_for("env FOO=1 shutdown now") == "system-power-control"
    assert rule_for("nohup mkfs.ext4 /dev/sda1") == "filesystem-format"


def test_t20_refusal_is_completed_text_naming_the_rule():
    from byo.tools.shell_policy import refusal_text

    text = refusal_text("system-power-control")
    assert text == "Error: bash: refused by destructive-command rule 'system-power-control'"


# ---------------------------------------------------------------------------
# Backend construction and preflight
# ---------------------------------------------------------------------------


def test_t20_seatbelt_profile_confines_writes_to_the_workspace(tmp_path):
    from byo.tools.shell_tool import seatbelt_argv, seatbelt_profile

    workspace = tmp_path / "work"
    workspace.mkdir()
    profile = seatbelt_profile(workspace)
    assert "(version 1)" in profile
    assert "(allow default)" in profile
    assert "(deny file-write*)" in profile
    assert f'(allow file-write* (subpath "{workspace}"))' in profile
    for sink in ('"/dev/null"', '"/dev/stdout"', '"/dev/stderr"'):
        assert sink in profile
    argv = seatbelt_argv(workspace)
    assert argv[0] == "/usr/bin/sandbox-exec"
    assert argv[1] == "-p"
    assert argv[2] == profile


def test_t20_bubblewrap_argv_binds_only_the_workspace_read_write(tmp_path):
    from byo.tools.shell_tool import bwrap_argv

    workspace = tmp_path / "work"
    workspace.mkdir()
    argv = bwrap_argv(workspace)
    assert argv[0] == "/usr/bin/bwrap"
    assert "--die-with-parent" in argv
    ro_bind = argv[argv.index("--ro-bind") + 1 :][:2]
    assert "--ro-bind" in argv and ro_bind == ("/", "/")
    assert "--bind" in argv
    bind_at = argv.index("--bind")
    assert argv[bind_at + 1 :][:2] == (str(workspace), str(workspace))
    assert "--dev" in argv and "--proc" in argv
    assert "--chdir" in argv and argv[argv.index("--chdir") + 1] == str(workspace)
    assert not any("unshare" in item for item in argv)


def test_t20_backend_selection_follows_the_platform(tmp_path):
    from byo.tools.shell_tool import backend_for

    workspace = tmp_path / "work"
    workspace.mkdir()
    leaf = workspace

    only_seatbelt = lambda path: path == "/usr/bin/sandbox-exec"  # noqa: E731
    seatbelt = backend_for(leaf, platform="darwin", exists=only_seatbelt)
    assert seatbelt is not None
    assert seatbelt.name == "seatbelt"
    assert seatbelt.argv[0] == "/usr/bin/sandbox-exec"

    assert backend_for(leaf, platform="darwin", exists=lambda path: False) is None

    bubblewrap = backend_for(
        leaf,
        platform="linux",
        exists=lambda path: path == "/usr/bin/bwrap",
    )
    assert bubblewrap is not None
    assert bubblewrap.name == "bubblewrap"
    assert bubblewrap.argv[0] == "/usr/bin/bwrap"

    assert backend_for(leaf, platform="linux", exists=lambda path: False) is None
    assert backend_for(leaf, platform="win32", exists=lambda path: True) is None


# ---------------------------------------------------------------------------
# Execution lifecycle (injected spawn, preflight probe, clock)
# ---------------------------------------------------------------------------


class BlockingStream:
    """A pipe stand-in: finite data, then EOF only once it is closed."""

    def __init__(self, data: bytes, *, block: bool) -> None:
        self._data = data
        self._pos = 0
        self._block = block
        self._closed = threading.Event()

    def read(self, size: int) -> bytes:
        if self._pos < len(self._data):
            chunk = self._data[self._pos : self._pos + size]
            self._pos += len(chunk)
            return chunk
        if self._block and not self._closed.is_set():
            self._closed.wait(5)
        return b""

    def close(self) -> None:
        self._closed.set()


class FakeProcess:
    def __init__(
        self, data: bytes, *, returncode: int = 0, timeout: bool = False, block: bool = False
    ) -> None:
        self.stdout = BlockingStream(data, block=block)
        self.returncode = returncode
        self.pid = 4242
        self.timeout = timeout
        self.killed = False
        self.waits: list[float | None] = []

    def wait(self, timeout: float | None = None) -> int:
        self.waits.append(timeout)
        if self.timeout and not self.killed:
            raise subprocess.TimeoutExpired("bash", timeout)
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.stdout.close()


def _deps(process, *, probe=None, killpg=None):
    spawned = []

    def spawn(argv, **kwargs):
        spawned.append((argv, kwargs))
        return process

    def default_probe(argv):
        return 0, b""

    deps = {
        "platform": "darwin",
        "exists": lambda path: path == "/usr/bin/sandbox-exec",
        "spawn": spawn,
        "probe": probe or default_probe,
        "clock": lambda: 10.0,
    }
    if killpg is not None:
        deps["killpg"] = killpg
    return deps, spawned


def _request(command="echo hi", timeout=30):
    from byo.tools.shell_tool import ShellRequest

    return ShellRequest(command=command, timeout=timeout)


def test_t20_execute_success_returns_the_combined_output(tmp_path):
    from byo.tools.shell_tool import execute

    workspace = tmp_path / "work"
    workspace.mkdir()
    process = FakeProcess(b"hello\n")
    deps, spawned = _deps(process)
    outcome = execute(workspace, _request(), **deps)

    assert outcome.status == "succeeded"
    assert outcome.exit_code == 0
    assert outcome.output_tail == "hello\n"
    assert outcome.total_output_bytes == 6
    assert outcome.truncated is False
    assert outcome.rule_or_backend == "seatbelt"
    assert len(spawned) == 1
    argv, kwargs = spawned[0]
    assert argv[-5:] == ["/bin/bash", "--noprofile", "--norc", "-c", "echo hi"]
    assert Path(kwargs["cwd"]) == workspace
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["start_new_session"] is True
    assert kwargs["stderr"] == subprocess.STDOUT


def test_t20_execute_non_zero_reports_the_code_and_output(tmp_path):
    from byo.tools.shell_tool import execute, render

    workspace = tmp_path / "work"
    workspace.mkdir()
    process = FakeProcess(b"boom\n", returncode=3)
    deps, _ = _deps(process)
    outcome = execute(workspace, _request(), **deps)

    assert outcome.status == "failed"
    assert outcome.exit_code == 3
    assert outcome.output_tail == "boom\n"
    text = render(outcome, _request(), workspace)
    assert text.startswith("Error: bash exited with code 3")
    assert "boom" in text
    assert "workspace" in text


def test_t20_execute_retains_the_last_64_kib_with_counts(tmp_path):
    from byo.tools.shell_tool import OUTPUT_TAIL_BYTES, execute, render

    workspace = tmp_path / "work"
    workspace.mkdir()
    data = b"x" * (100 * 1024)
    process = FakeProcess(data)
    deps, _ = _deps(process)
    outcome = execute(workspace, _request(), **deps)

    assert outcome.total_output_bytes == len(data)
    assert outcome.truncated is True
    assert len(outcome.output_tail.encode("utf-8")) <= OUTPUT_TAIL_BYTES
    assert outcome.output_tail == "x" * OUTPUT_TAIL_BYTES
    text = render(outcome, _request(), workspace)
    assert "102400" in text
    assert "64 KiB" in text


def test_t20_execute_timeout_kills_the_group_joins_the_reader_and_renders(tmp_path):
    from byo.tools.shell_tool import execute, render

    workspace = tmp_path / "work"
    workspace.mkdir()
    process = FakeProcess(b"partial", timeout=True, block=True)
    kills: list[tuple[int, int]] = []
    deps, _ = _deps(process, killpg=lambda pid, sig: kills.append((pid, sig)))
    request = _request(timeout=7)
    outcome = execute(workspace, request, **deps)

    assert outcome.status == "timed_out"
    assert outcome.exit_code is None
    assert outcome.output_tail == "partial"
    assert kills == [(4242, signal.SIGKILL)]
    assert process.killed is True
    text = render(outcome, request, workspace)
    assert text.startswith("Error: bash timed out after 7 seconds")
    assert "partial" in text


def test_t20_execute_refuses_before_spawning(tmp_path):
    from byo.tools.shell_tool import execute

    workspace = tmp_path / "work"
    workspace.mkdir()
    process = FakeProcess(b"")
    deps, spawned = _deps(process)
    outcome = execute(workspace, _request("rm -rf /"), **deps)

    assert outcome.status == "refused"
    assert outcome.rule_or_backend == "root-filesystem-recursive-delete"
    assert spawned == []


def test_t20_execute_unavailable_backend_spawns_nothing(tmp_path):
    from byo.tools.shell_tool import execute

    workspace = tmp_path / "work"
    workspace.mkdir()
    process = FakeProcess(b"")
    deps, spawned = _deps(process)
    deps["exists"] = lambda path: False
    outcome = execute(workspace, _request(), **deps)

    assert outcome.status == "unavailable"
    assert spawned == []
    assert "backend" in outcome.rule_or_backend


def test_t20_execute_failed_preflight_spawns_nothing(tmp_path):
    from byo.tools.shell_tool import execute

    workspace = tmp_path / "work"
    workspace.mkdir()
    process = FakeProcess(b"")
    probe = lambda argv: (71, b"sandbox_apply: Operation not permitted")  # noqa: E731
    deps, spawned = _deps(process, probe=probe)
    outcome = execute(workspace, _request(), **deps)

    assert outcome.status == "unavailable"
    assert "sandbox_apply" in outcome.rule_or_backend
    assert spawned == []


def test_t20_execute_rejects_a_workspace_that_cannot_host_a_shell(tmp_path):
    from byo.tools.workspace import resolve_workspace

    root = resolve_workspace("/")
    from byo.tools.shell_tool import execute

    process = FakeProcess(b"")
    deps, spawned = _deps(process)
    outcome = execute(root, _request(), **deps)
    assert outcome.status == "unavailable"
    assert spawned == []


def test_t20_render_unavailable_is_an_error_with_the_reason(tmp_path):
    from byo.tools.shell_tool import ShellOutcome, render

    outcome = ShellOutcome(
        status="unavailable",
        exit_code=None,
        output_tail="",
        total_output_bytes=0,
        truncated=False,
        rule_or_backend="no supported sandbox backend on darwin",
        duration_ms=0,
    )
    text = render(outcome, _request(), tmp_path)
    assert text.startswith("Error: bash: shell confinement unavailable:")
    assert "no supported sandbox backend" in text
