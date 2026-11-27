"""Local search tools: bounded grep and find over the workspace and permitted roots.

Mechanism: one deterministic walker feeds both tools. It sorts entries by UTF-8
name bytes, includes dotfiles, prunes the documented generated directories, never
follows a directory symlink, and stops at a visit budget so a no-match search
still terminates. grep compiles the pattern once, coalesces overlapping context
ranges, and stops on a match, scan or output-byte budget; find collects, sorts and
then truncates. Every cut names what was omitted and how to narrow the next call.

Rejected alternative: shelling out to ripgrep/find. That adds a host dependency,
makes argument and error text platform-specific, and breaks the offline eval
matrix; the stdlib walker is enough for the bounded results the contract asks for.
"""

from __future__ import annotations

import fnmatch
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from byo.tools.registry import Tool
from byo.tools.workspace import WorkspaceRoot, resolve_path

EXCLUDED_DIRS = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__", ".byo"})

BODY_BUDGET_BYTES = 64 * 1024
FILE_SIZE_LIMIT_BYTES = 1024 * 1024
SCAN_BUDGET_BYTES = 16 * 1024 * 1024
VISIT_BUDGET = 50_000

GREP_DEFAULT_LIMIT = 100
GREP_MAX_LIMIT = 500
GREP_DEFAULT_CONTEXT = 0
GREP_MAX_CONTEXT = 5
FIND_DEFAULT_LIMIT = 1000
FIND_MAX_LIMIT = 1000

GREP_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "pattern": {
            "type": "string",
            "minLength": 1,
            "maxLength": 1024,
            "description": "Python regular expression, or literal text when literal is true.",
        },
        "path": {
            "type": "string",
            "minLength": 1,
            "maxLength": 4096,
            "description": "Absolute path, or a path relative to the session working directory.",
            "default": ".",
        },
        "glob": {
            "type": "string",
            "minLength": 1,
            "maxLength": 256,
            "description": "Optional fnmatch filter against each relative path.",
        },
        "ignoreCase": {"type": "boolean", "default": False},
        "literal": {
            "type": "boolean",
            "default": False,
            "description": "Escape pattern before compiling it.",
        },
        "context": {
            "type": "integer",
            "minimum": 0,
            "maximum": 5,
            "default": 0,
            "description": "Matching lines of context on each side.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 500,
            "default": 100,
            "description": "Maximum primary matches, not counting context.",
        },
    },
    "required": ["pattern"],
}

FIND_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "pattern": {
            "type": "string",
            "minLength": 1,
            "maxLength": 256,
            "description": (
                "Fnmatch glob matched against relative paths and basenames for "
                "slashless patterns; ** may span directories."
            ),
        },
        "path": {
            "type": "string",
            "minLength": 1,
            "maxLength": 4096,
            "description": "Absolute path, or a path relative to the session working directory.",
            "default": ".",
        },
        "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 1000},
    },
    "required": ["pattern"],
}


@dataclass
class _WalkState:
    visited: int = 0
    visit_truncated: bool = False


def _unexpected(tool: str, extra: dict) -> str | None:
    if not extra:
        return None
    names = ", ".join(sorted(extra))
    return f"Error: {tool}: unexpected argument(s): {names}"


def _string_arg(tool: str, name: str, value, maximum: int = 4096) -> str | None:
    if not isinstance(value, str) or not value:
        return f"Error: {tool}: {name} must be a non-empty string"
    if len(value) > maximum:
        return f"Error: {tool}: {name} is longer than {maximum} characters"
    return None


def _bounded_int(
    tool: str,
    name: str,
    value,
    default: int,
    minimum: int,
    maximum: int,
) -> tuple[int | None, str | None]:
    if value is None:
        return default, None
    if isinstance(value, bool) or not isinstance(value, int):
        return None, f"Error: {tool}: {name} must be an integer, not {value!r}"
    if value < minimum or value > maximum:
        return None, (
            f"Error: {tool}: {name} must be between {minimum} and {maximum}, got {value}"
        )
    return value, None


def _bool_arg(tool: str, name: str, value, default: bool) -> tuple[bool | None, str | None]:
    if value is None:
        return default, None
    if not isinstance(value, bool):
        return None, f"Error: {tool}: {name} must be a boolean, not {value!r}"
    return value, None


def _prefix(root: WorkspaceRoot, target: Path) -> str | None:
    """The relative display prefix for an in-workspace search root, else None."""
    if not target.is_relative_to(root.canonical):
        return None
    relative = target.relative_to(root.canonical).as_posix()
    return "" if relative == "." else relative


def _walk(
    target: Path,
    prefix: str | None,
    state: _WalkState,
):
    """Yield (display, absolute, is_dir) deterministically, never following symlinks."""
    if target.is_file():
        yield (prefix or str(target)), target, False
        return
    stack: list[tuple[Path, str]] = [(target, prefix or "")]
    while stack:
        directory, relative_dir = stack.pop()
        try:
            children = sorted(directory.iterdir(), key=lambda entry: os.fsencode(entry.name))
        except OSError:
            continue
        descend: list[tuple[Path, str]] = []
        for child in children:
            state.visited += 1
            if state.visited > VISIT_BUDGET:
                state.visit_truncated = True
                return
            name = child.name
            relative = f"{relative_dir}/{name}" if relative_dir else name
            display = str(child) if prefix is None else relative
            try:
                is_symlink = child.is_symlink()
                is_dir = child.is_dir()
            except OSError:
                continue
            if is_dir:
                if is_symlink:
                    continue  # never list or follow a directory symlink
                if name in EXCLUDED_DIRS:
                    continue
                yield display, child, True
                descend.append((child, relative))
                continue
            if is_symlink:
                continue
            try:
                info = child.stat()
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            yield display, child, False
        stack.extend(reversed(descend))


def _glob_matches(pattern: str, relative: str) -> bool:
    if "/" in pattern:
        return fnmatch.fnmatch(relative, pattern)
    return fnmatch.fnmatch(relative.rsplit("/", 1)[-1], pattern)


def _grep(root: WorkspaceRoot, args: dict) -> str:
    unexpected = {key: value for key, value in args.items() if key not in _GREP_KEYS}
    bad = _unexpected("grep", unexpected)
    if bad:
        return bad
    pattern = args.get("pattern")
    bad = _string_arg("grep", "pattern", pattern, 1024)
    if bad:
        return bad
    path = args.get("path") or "."
    bad = _string_arg("grep", "path", path)
    if bad:
        return bad
    glob = args.get("glob")
    if glob is not None:
        bad = _string_arg("grep", "glob", glob, 256)
        if bad:
            return bad
    ignore_case, bad = _bool_arg("grep", "ignoreCase", args.get("ignoreCase"), False)
    if bad:
        return bad
    literal, bad = _bool_arg("grep", "literal", args.get("literal"), False)
    if bad:
        return bad
    context, bad = _bounded_int(
        "grep", "context", args.get("context"), GREP_DEFAULT_CONTEXT, 0, GREP_MAX_CONTEXT
    )
    if bad:
        return bad
    limit, bad = _bounded_int(
        "grep", "limit", args.get("limit"), GREP_DEFAULT_LIMIT, 1, GREP_MAX_LIMIT
    )
    if bad:
        return bad

    try:
        expression = re.escape(pattern) if literal else pattern
        regex = re.compile(expression, re.IGNORECASE if ignore_case else 0)
    except re.error as exc:
        return f"Error: grep: invalid regular expression {pattern!r}: {exc}"

    try:
        resolved = resolve_path(root, path, purpose="read")
    except ValueError as exc:
        return f"Error: grep {path}: {exc}"
    target = resolved.canonical
    if not target.exists():
        return f"Error: grep {path}: no such file or directory"

    prefix = _prefix(root, target)
    state = _WalkState()
    lines: list[str] = []
    used = 0
    primaries = 0
    cut: str | None = None
    skipped_large = 0
    skipped_binary = 0
    scanned = 0

    for display, absolute, is_dir in _walk(target, prefix, state):
        if is_dir:
            continue
        if glob is not None and not _glob_matches(glob, display):
            continue
        try:
            info = absolute.stat()
        except OSError:
            skipped_binary += 1
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        if info.st_size > FILE_SIZE_LIMIT_BYTES:
            skipped_large += 1
            continue
        if scanned and scanned + info.st_size > SCAN_BUDGET_BYTES:
            cut = "scan"
            break
        try:
            text = absolute.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            skipped_binary += 1
            continue
        scanned += info.st_size
        hits = [index for index, line in enumerate(text.splitlines()) if regex.search(line)]
        if not hits:
            continue
        body = text.splitlines()
        ranges: list[list[int]] = []
        for index in hits:
            start = max(0, index - context)
            end = min(len(body) - 1, index + context)
            if ranges and start <= ranges[-1][1] + 1:
                ranges[-1][1] = max(ranges[-1][1], end)
            else:
                ranges.append([start, end])
        hit_set = set(hits)
        stop = False
        for start, end in ranges:
            for index in range(start, end + 1):
                if index in hit_set:
                    if primaries >= limit:
                        cut = "limit"
                        stop = True
                        break
                    primaries += 1
                    rendered = f"{display}:{index + 1}:{body[index]}"
                else:
                    rendered = f"{display}-{index + 1}-{body[index]}"
                cost = len(rendered.encode("utf-8")) + 1
                if lines and used + cost > BODY_BUDGET_BYTES:
                    cut = "bytes"
                    stop = True
                    break
                lines.append(rendered)
                used += cost
            if stop:
                break
        if stop:
            break

    if not lines and cut is None:
        message = f"no matches for {pattern!r} under {_display_root(root, target, path)}"
        notices = _skip_notices(skipped_large, skipped_binary)
        if state.visit_truncated:
            notices.append(
                f"... traversal stopped after visiting {VISIT_BUDGET:,} entries; "
                "narrow the path, glob or pattern"
            )
        return "\n".join([message, *notices])

    notices = _skip_notices(skipped_large, skipped_binary)
    if cut == "limit":
        notices.append(
            f"... match limit {limit} reached; narrow the path, glob or pattern to see more"
        )
    elif cut == "bytes":
        notices.append(
            f"... output body cut at {BODY_BUDGET_BYTES} bytes; narrow the path, glob "
            "or pattern to see fewer, shorter lines"
        )
    elif cut == "scan":
        notices.append(
            f"... scan stopped after {SCAN_BUDGET_BYTES // (1024 * 1024)} MiB of "
            "candidate content; narrow the path, glob or pattern"
        )
    if state.visit_truncated:
        notices.append(
            f"... traversal stopped after visiting {VISIT_BUDGET:,} entries; "
            "narrow the path, glob or pattern"
        )
    return "\n".join([*lines, *notices])


def _skip_notices(skipped_large: int, skipped_binary: int) -> list[str]:
    notices: list[str] = []
    if skipped_large:
        notices.append(
            f"... skipped {skipped_large} file(s) larger than 1 MiB; "
            "search a narrower path or glob"
        )
    if skipped_binary:
        notices.append(
            f"... skipped {skipped_binary} file(s) that are not valid UTF-8 text; "
            "they are not searched"
        )
    return notices


def _display_root(root: WorkspaceRoot, target: Path, supplied: str) -> str:
    if target.is_relative_to(root.canonical):
        relative = target.relative_to(root.canonical).as_posix()
        return "." if relative == "." else relative
    return str(target)


def _find(root: WorkspaceRoot, args: dict) -> str:
    unexpected = {key: value for key, value in args.items() if key not in _FIND_KEYS}
    bad = _unexpected("find", unexpected)
    if bad:
        return bad
    pattern = args.get("pattern")
    bad = _string_arg("find", "pattern", pattern, 256)
    if bad:
        return bad
    path = args.get("path") or "."
    bad = _string_arg("find", "path", path)
    if bad:
        return bad
    limit, bad = _bounded_int(
        "find", "limit", args.get("limit"), FIND_DEFAULT_LIMIT, 1, FIND_MAX_LIMIT
    )
    if bad:
        return bad

    try:
        resolved = resolve_path(root, path, purpose="read")
    except ValueError as exc:
        return f"Error: find {path}: {exc}"
    target = resolved.canonical
    if not target.exists():
        return f"Error: find {path}: no such file or directory"

    prefix = _prefix(root, target)
    state = _WalkState()
    matches: list[str] = []
    for display, _, is_dir in _walk(target, prefix, state):
        if _glob_matches(pattern, display):
            matches.append(display + "/" if is_dir else display)
    matches.sort(key=os.fsencode)

    notices: list[str] = []
    if state.visit_truncated:
        notices.append(
            f"... traversal stopped after visiting {VISIT_BUDGET:,} entries; "
            "narrow the path or pattern"
        )
    if not matches:
        message = f"no matches for {pattern!r} under {_display_root(root, target, path)}"
        return "\n".join([message, *notices])

    shown: list[str] = []
    used = 0
    for entry in matches[:limit]:
        cost = len(entry.encode("utf-8")) + 1
        if shown and used + cost > BODY_BUDGET_BYTES:
            break
        shown.append(entry)
        used += cost
    omitted = len(matches) - len(shown)
    if omitted:
        notices.append(
            f"... {omitted} more result(s); use a larger limit or narrower pattern"
        )
    return "\n".join([*shown, *notices])


_GREP_KEYS = frozenset(
    {"pattern", "path", "glob", "ignoreCase", "literal", "context", "limit"}
)
_FIND_KEYS = frozenset({"pattern", "path", "limit"})


def make_tools(root: WorkspaceRoot, settings) -> list[Tool]:
    """The enabled search declarations for this registry build."""
    tools: list[Tool] = []
    if getattr(settings, "grep_enabled", True):
        tools.append(
            Tool(
                name="grep",
                description=(
                    "Search UTF-8 text files under a file or directory root with bounded "
                    "matches and optional context; results are deterministic and truncation "
                    "is explicit."
                ),
                input_schema=GREP_SCHEMA,
                fn=lambda **kwargs: _grep(root, kwargs),
            )
        )
    if getattr(settings, "find_enabled", True):
        tools.append(
            Tool(
                name="find",
                description=(
                    "Find files and directories whose relative path matches a glob; return "
                    "at most the requested limit with an explicit truncation notice."
                ),
                input_schema=FIND_SCHEMA,
                fn=lambda **kwargs: _find(root, kwargs),
            )
        )
    return tools


__all__ = ["make_tools", "EXCLUDED_DIRS"]
