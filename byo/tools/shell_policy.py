"""Pre-execution refusal for recognizably destructive shell commands.

Mechanism: a small, documented matcher over shell *text*, not a shell parser.
It strips quoted literals (``echo 'rm -rf /'`` is data, not a command), splits
the remainder into command segments, peels the common wrappers (``sudo``,
``command``, ``env``, ``nohup``, ``time``, ``exec``, ``nice``), and matches both
program names and their operands. Every rule has a stable name so the refusal
text and the trajectory record agree.

Rejected alternatives: (1) a denylist of literal command strings — trivially
bypassed by flag order or case; (2) relying on the sandbox to stop everything —
a sandbox confines writes, not ``shutdown`` or a fork bomb. This is deliberately
not a complete parser: it refuses the named families and leaves the rest to the
confinement backend, and it must never rewrite or partially execute a command.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

DESTRUCTIVE_RULES = (
    "root-filesystem-recursive-delete",
    "home-filesystem-recursive-delete",
    "filesystem-format",
    "raw-device-overwrite",
    "partition-table-operation",
    "system-power-control",
    "fork-bomb",
    "recursive-permission-or-owner-reset",
)

_QUOTED = re.compile(r"'(?:[^']*)'|\"(?:[^\"\\]|\\.)*\"")
_SEGMENT = re.compile(r"&&|\|\||[;&|\n]")
_FORK_BOMB = re.compile(r"(\w+|:)\s*\(\s*\)\s*\{[^}]*\1\s*\|\s*\1", re.IGNORECASE)

_ROOT_TARGETS = frozenset({"/", "/*", "//", "/*/*"})
_HOME_TARGETS = frozenset({"~", "~/", "$home", "$home/", "${home}", "${home}/"})
_HOME_PATH = re.compile(r"^/(?:users|home)/[^/\s]+/?\*?$", re.IGNORECASE)

_POWER = frozenset({"shutdown", "poweroff", "halt", "reboot"})
_PARTITION = frozenset({"fdisk", "gdisk", "sfdisk", "parted", "gpt"})
_WRAPPERS = frozenset({"sudo", "command", "env", "nohup", "time", "exec", "nice"})
_DEVICE = re.compile(r"^/dev/(?:sd[a-z]|disk\d+|rdisk\d+|nvme\d+|hd[a-z]|vd[a-z]|mmcblk\d+)")


def refusal_text(rule: str) -> str:
    return f"Error: bash: refused by destructive-command rule '{rule}'"


def rule_for(command: str) -> str | None:
    """Return the first matching stable rule name, or None for an allowed call."""
    text = _QUOTED.sub(" ", command)
    if _FORK_BOMB.search(text):
        return "fork-bomb"
    for segment in _SEGMENT.split(text):
        tokens = _peel(segment.split())
        if not tokens:
            continue
        rule = _rule_for_tokens(tokens)
        if rule is not None:
            return rule
    return None


def _peel(tokens: list[str]) -> list[str]:
    index = 0
    while index < len(tokens) and PurePosixPath(tokens[index]).name.lower() in _WRAPPERS:
        name = PurePosixPath(tokens[index]).name.lower()
        index += 1
        if name == "nice":
            while index < len(tokens) and tokens[index] in {"-n", "-"}:
                index += 2
        elif name == "sudo":
            while index < len(tokens) and tokens[index].startswith("-"):
                index += 2 if tokens[index] in {"-u", "-g", "-p", "-C"} else 1
        elif name == "env":
            while index < len(tokens) and ("=" in tokens[index] or tokens[index].startswith("-")):
                index += 1
        else:
            while index < len(tokens) and tokens[index].startswith("-"):
                index += 1
    return tokens[index:]


def _rule_for_tokens(tokens: list[str]) -> str | None:
    program = PurePosixPath(tokens[0]).name.lower()
    arguments = tokens[1:]
    if program == "rm":
        return _delete_rule(arguments)
    if program == "mkfs" or program.startswith("mkfs."):
        return "filesystem-format"
    if program == "dd":
        return _dd_rule(arguments)
    if program in _PARTITION:
        return "partition-table-operation"
    if program == "diskutil" and any(arg.lower().startswith("erase") for arg in arguments):
        return "partition-table-operation"
    if program in _POWER:
        return "system-power-control"
    if program in {"chmod", "chown"}:
        return _recursive_reset_rule(arguments)
    return None


def _delete_rule(arguments: list[str]) -> str | None:
    if not any(_is_recursive(arg) for arg in arguments):
        # the named hazard is a *recursive* delete of the root or the home tree
        return None
    for target in (arg for arg in arguments if not arg.startswith("-")):
        normalized = target.rstrip("/") or "/"
        if target in _ROOT_TARGETS or normalized == "/":
            return "root-filesystem-recursive-delete"
        if target.lower() in _HOME_TARGETS or _HOME_PATH.match(target):
            return "home-filesystem-recursive-delete"
    return None


def _is_recursive(argument: str) -> bool:
    if argument in {"--recursive", "-R"}:
        return True
    return argument.startswith("-") and not argument.startswith("--") and (
        "r" in argument or "R" in argument
    )


def _dd_rule(arguments: list[str]) -> str | None:
    for argument in arguments:
        if argument.startswith("of=") and _DEVICE.match(argument[3:]):
            return "raw-device-overwrite"
    return None


def _recursive_reset_rule(arguments: list[str]) -> str | None:
    if not any(_is_recursive(argument) for argument in arguments):
        return None
    for target in (argument for argument in arguments if not argument.startswith("-")):
        normalized = target.rstrip("/") or "/"
        if target in _ROOT_TARGETS or normalized == "/":
            return "recursive-permission-or-owner-reset"
        if target.lower() in _HOME_TARGETS or _HOME_PATH.match(target):
            return "recursive-permission-or-owner-reset"
    return None
