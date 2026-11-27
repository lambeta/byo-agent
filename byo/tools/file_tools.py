"""Local file tools: bounded reads, directory listings, and atomic mutations.

Mechanism: every declaration mirrors the model-facing contract in
specs/012-pi-agent-tools/contracts/tool-schemas.json, and every function repeats
those bounds at runtime, because a JSON Schema is a description and not a gate.
Paths resolve through byo.tools.workspace against the workspace captured at
startup, so a shell `cd` can never move them. Failures are returned as text
beginning ``Error:`` rather than raised, because the turn must survive a bad
argument and the model must be able to correct itself.

Rejected alternative: letting the registry's exception handling describe bad
arguments. It loses the tool's own vocabulary (which field, which bound) and
would make the tests, the prompt and the implementation disagree.
"""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from pathlib import Path

from byo.tools.registry import Tool
from byo.tools.workspace import (
    OutputBudget,
    WorkspaceRoot,
    recheck_mutation,
    resolve_path,
)

READ_DEFAULT_OFFSET = 1
READ_DEFAULT_LIMIT = 400
READ_MAX_LIMIT = 2000
READ_MAX_LINE_CHARS = 2000
BODY_BUDGET_BYTES = 64 * 1024

LS_DEFAULT_LIMIT = 500
LS_MAX_LIMIT = 1000

MAX_TEXT_BYTES = 4 * 1024 * 1024
MAX_EDITS = 50
MAX_EDIT_TEXT_CHARS = 4194304

READ_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "path": {
            "type": "string",
            "minLength": 1,
            "maxLength": 4096,
            "description": "Absolute path, or a path relative to the session working directory.",
        },
        "offset": {
            "type": "integer",
            "minimum": 1,
            "default": 1,
            "description": "First 1-based line to read.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 2000,
            "default": 400,
            "description": "Maximum lines to read, also subject to the 64 KiB output body budget.",
        },
    },
    "required": ["path"],
}

LS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "path": {
            "type": "string",
            "minLength": 1,
            "maxLength": 4096,
            "description": "Absolute path, or a path relative to the session working directory.",
            "default": ".",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 1000,
            "default": 500,
            "description": "Maximum directory entries.",
        },
    },
    "required": [],
}



WRITE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "path": {
            "type": "string",
            "minLength": 1,
            "maxLength": 4096,
            "description": "Absolute path, or a path relative to the session working directory.",
        },
        "content": {
            "type": "string",
            "maxLength": 4194304,
            "description": "Whole-file UTF-8 content; encoded content may not exceed 4 MiB.",
        },
    },
    "required": ["path", "content"],
}

EDIT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "path": {
            "type": "string",
            "minLength": 1,
            "maxLength": 4096,
            "description": "Absolute path, or a path relative to the session working directory.",
        },
        "edits": {
            "type": "array",
            "minItems": 1,
            "maxItems": 50,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "oldText": {"type": "string", "minLength": 1, "maxLength": 4194304},
                    "newText": {"type": "string", "maxLength": 4194304},
                },
                "required": ["oldText", "newText"],
            },
            "description": (
                "At most 4 MiB of combined original/replacement input and 4 MiB of "
                "resulting UTF-8 content."
            ),
        },
    },
    "required": ["path", "edits"],
}

def _unexpected(tool: str, extra: dict) -> str | None:
    if not extra:
        return None
    names = ", ".join(sorted(extra))
    return f"Error: {tool}: unexpected argument(s): {names}"


def _bounded_int(
    tool: str,
    name: str,
    value,
    default: int,
    minimum: int,
    maximum: int,
) -> tuple[int | None, str | None]:
    """Validate one integer argument; booleans are not integers here."""
    if value is None:
        return default, None
    if isinstance(value, bool) or not isinstance(value, int):
        return None, f"Error: {tool}: {name} must be an integer, not {value!r}"
    if value < minimum or value > maximum:
        return None, (
            f"Error: {tool}: {name} must be between {minimum} and {maximum}, got {value}"
        )
    return value, None


def _string_arg(tool: str, name: str, value, maximum: int = 4096) -> str | None:
    if not isinstance(value, str) or not value:
        return f"Error: {tool}: {name} must be a non-empty string"
    if len(value) > maximum:
        return f"Error: {tool}: {name} is longer than {maximum} characters"
    return None


def _display(root: WorkspaceRoot, canonical: Path) -> str:
    """Workspace-relative for in-workspace targets, absolute for permitted reads."""
    if canonical.is_relative_to(root.canonical):
        relative = canonical.relative_to(root.canonical)
        return "." if str(relative) == "." else relative.as_posix()
    return str(canonical)


def _read(root: WorkspaceRoot, args: dict) -> str:
    unexpected = {key: value for key, value in args.items() if key not in _READ_KEYS}
    bad = _unexpected("read", unexpected)
    if bad:
        return bad
    path = args.get("path")
    offset = args.get("offset")
    limit = args.get("limit")
    bad = _string_arg("read", "path", path)
    if bad:
        return bad
    offset_value, bad = _bounded_int("read", "offset", offset, READ_DEFAULT_OFFSET, 1, 10**9)
    if bad:
        return bad
    limit_value, bad = _bounded_int("read", "limit", limit, READ_DEFAULT_LIMIT, 1, READ_MAX_LIMIT)
    if bad:
        return bad

    try:
        resolved = resolve_path(root, path, purpose="read")
    except ValueError as exc:
        return f"Error: read {path}: {exc}"

    target = resolved.canonical
    display = _display(root, target)
    if not target.exists():
        return f"Error: read {path}: no such file or directory"
    if target.is_dir():
        return f"Error: read {path}: is a directory; use ls"
    try:
        data = target.read_bytes()
    except OSError as exc:
        return f"Error: read {path}: {exc}"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return f"Error: read {path}: not valid UTF-8 text (decode failed)"

    lines = text.splitlines()
    if not lines:
        return f"{display}: empty file (0 lines)"

    if offset_value > len(lines):
        return (
            f"{display}: {len(lines)} lines; offset {offset_value} is past the "
            "end of file (EOF)"
        )

    selected = lines[offset_value - 1 : offset_value - 1 + limit_value]
    rendered: list[str] = []
    used = 0
    body_cut = False
    line_cut = False
    for index, raw in enumerate(selected):
        line_number = offset_value + index
        body = raw
        if len(body) > READ_MAX_LINE_CHARS:
            body = (
                body[:READ_MAX_LINE_CHARS]
                + f" ... [line cut: 2000 of {len(raw)} characters]"
            )
            line_cut = True
        chunk = f"{line_number:>6}\t{body}"
        cost = len(chunk.encode("utf-8")) + 1
        if rendered and used + cost > BODY_BUDGET_BYTES:
            body_cut = True
            break
        rendered.append(chunk)
        used += cost

    shown = len(rendered)
    next_offset = offset_value + shown
    remaining = len(lines) - (offset_value - 1 + shown)
    header = f"{display}: lines {offset_value}-{offset_value + shown - 1} of {len(lines)}"
    parts = [header, *rendered]
    if remaining > 0 or body_cut:
        if body_cut:
            parts.append(
                f"... body cut at {BODY_BUDGET_BYTES} bytes; {remaining} more lines "
                f"not shown; continue with offset={next_offset}"
            )
        else:
            budget = OutputBudget(
                requested_limit=limit_value,
                unit="lines",
                returned_count=shown,
                omitted_count=remaining,
                truncated=True,
                continuation=f"continue with offset={next_offset}",
            )
            parts.append(str(budget.notice()))
    elif line_cut:
        parts.append("... a long line was cut explicitly; the file was fully read")
    return "\n".join(parts)


def _ls(root: WorkspaceRoot, args: dict) -> str:
    unexpected = {key: value for key, value in args.items() if key not in _LS_KEYS}
    bad = _unexpected("ls", unexpected)
    if bad:
        return bad
    path = args.get("path") or "."
    limit = args.get("limit")
    bad = _string_arg("ls", "path", path)
    if bad:
        return bad
    limit_value, bad = _bounded_int("ls", "limit", limit, LS_DEFAULT_LIMIT, 1, LS_MAX_LIMIT)
    if bad:
        return bad

    try:
        resolved = resolve_path(root, path, purpose="read")
    except ValueError as exc:
        return f"Error: ls {path}: {exc}"

    target = resolved.canonical
    result = _display(root, target)
    if not target.exists():
        return f"Error: ls {path}: no such file or directory"
    if not target.is_dir():
        return f"Error: ls {path}: is not a directory"
    try:
        children = list(target.iterdir())
    except OSError as exc:
        return f"Error: ls {path}: {exc}"

    entries = []
    for child in children:
        try:
            is_dir = child.is_dir()
        except OSError:
            is_dir = False
        label = f"{child.name}/" if is_dir else child.name
        entries.append((1 if is_dir else 0, os.fsencode(child.name), label))
    entries.sort(key=lambda item: (item[0], item[1]))
    labels = [label for _, _, label in entries]
    if not labels:
        return f"{result}: no entries"

    shown: list[str] = []
    used = 0
    for label in labels[:limit_value]:
        cost = len(label.encode("utf-8")) + 1
        if shown and used + cost > BODY_BUDGET_BYTES:
            break
        shown.append(label)
        used += cost
    omitted = len(labels) - len(shown)
    if omitted:
        shown.append(
            f"... {omitted} more entries; use a larger limit or narrower path"
        )
    return "\n".join(shown)



def _encode(tool: str, path: str, text: str) -> tuple[bytes | None, str | None]:
    try:
        return text.encode("utf-8"), None
    except UnicodeEncodeError:
        return None, f"Error: {tool} {path}: content is not valid UTF-8 text"


def _commit(root: WorkspaceRoot, resolved, data: bytes, mode: int | None) -> None:
    """Stage in the target's directory, recheck, then commit with os.replace.

    The temporary file never leaves the target directory, so the rename is one
    atomic filesystem operation and a crash cannot expose a half-written file.
    The canonical parent and target are rechecked after staging, because a
    symlink swapped in mid-call must not redirect the commit.
    """
    target = resolved.canonical
    prefix = f".{target.name}."
    fd, temporary = tempfile.mkstemp(dir=str(target.parent), prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode if mode is not None else 0o644)
        recheck_mutation(resolved, root)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _write(root: WorkspaceRoot, args: dict) -> str:
    unexpected = {key: value for key, value in args.items() if key not in _WRITE_KEYS}
    bad = _unexpected("write", unexpected)
    if bad:
        return bad
    path = args.get("path")
    bad = _string_arg("write", "path", path)
    if bad:
        return bad
    content = args.get("content")
    if not isinstance(content, str):
        return "Error: write: content must be a string"
    if len(content) > MAX_EDIT_TEXT_CHARS:
        return f"Error: write {path}: content is longer than {MAX_EDIT_TEXT_CHARS} characters"
    encoded, bad = _encode("write", path, content)
    if bad:
        return bad
    if len(encoded) > MAX_TEXT_BYTES:
        return (
            f"Error: write {path}: encoded content is {len(encoded)} bytes; "
            f"the limit is 4 MiB ({MAX_TEXT_BYTES})"
        )

    try:
        resolved = resolve_path(root, path, purpose="mutate")
    except ValueError as exc:
        return f"Error: write {path}: {exc}"
    target = resolved.canonical
    if target.exists() and target.is_dir():
        return f"Error: write {path}: target is a directory"
    existed = target.exists()
    mode = _mode(target)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        recheck_mutation(resolved, root)
        _commit(root, resolved, encoded, mode)
    except ValueError as exc:
        return f"Error: write {path}: {exc}"
    except OSError as exc:
        return f"Error: write {path}: {exc}"
    label = "replaced" if existed else "created"
    return f"{_display(root, target)}: {label} {len(encoded)} bytes"


def _edit_operation(tool: str, index: int, operation) -> tuple[dict | None, str | None]:
    if not isinstance(operation, dict):
        return None, f"Error: {tool}: edits[{index}] must be an object"
    extra = set(operation) - {"oldText", "newText"}
    if extra:
        names = ", ".join(sorted(extra))
        return None, f"Error: {tool}: edits[{index}]: unexpected key(s): {names}"
    old_text = operation.get("oldText")
    new_text = operation.get("newText")
    if not isinstance(old_text, str) or not old_text:
        return None, f"Error: {tool}: edits[{index}].oldText must be a non-empty string"
    if not isinstance(new_text, str):
        return None, f"Error: {tool}: edits[{index}].newText must be a string"
    if len(old_text) > MAX_EDIT_TEXT_CHARS or len(new_text) > MAX_EDIT_TEXT_CHARS:
        return None, (
            f"Error: {tool}: edits[{index}] text is longer than {MAX_EDIT_TEXT_CHARS} characters"
        )
    return {"oldText": old_text, "newText": new_text}, None


def _edit(root: WorkspaceRoot, args: dict) -> str:
    unexpected = {key: value for key, value in args.items() if key not in _EDIT_KEYS}
    bad = _unexpected("edit", unexpected)
    if bad:
        return bad
    path = args.get("path")
    bad = _string_arg("edit", "path", path)
    if bad:
        return bad
    raw_edits = args.get("edits")
    if not isinstance(raw_edits, list) or not raw_edits:
        return "Error: edit: edits must be a non-empty array of operations"
    if len(raw_edits) > MAX_EDITS:
        return f"Error: edit: edits has {len(raw_edits)} operations; the maximum is {MAX_EDITS}"
    operations: list[dict] = []
    combined = 0
    for index, raw in enumerate(raw_edits):
        operation, bad = _edit_operation("edit", index, raw)
        if bad:
            return bad
        operations.append(operation)
        combined += len(operation["oldText"].encode("utf-8", "surrogatepass"))
        combined += len(operation["newText"].encode("utf-8", "surrogatepass"))
    if combined > MAX_TEXT_BYTES:
        return (
            f"Error: edit {path}: combined edit input is {combined} bytes; "
            f"the limit is 4 MiB ({MAX_TEXT_BYTES})"
        )

    try:
        resolved = resolve_path(root, path, purpose="mutate")
    except ValueError as exc:
        return f"Error: edit {path}: {exc}"
    target = resolved.canonical
    if not target.exists():
        return f"Error: edit {path}: no such file or directory"
    if target.is_dir():
        return f"Error: edit {path}: target is a directory"
    try:
        original = target.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return f"Error: edit {path}: target is not valid UTF-8 text"
    except OSError as exc:
        return f"Error: edit {path}: {exc}"

    seen: set[str] = set()
    spans: list[tuple[int, int, str]] = []
    for operation in operations:
        old_text = operation["oldText"]
        if old_text in seen:
            return f"Error: edit {path}: oldText {old_text!r} appears in more than one operation"
        seen.add(old_text)
        occurrences = original.count(old_text)
        if occurrences != 1:
            return (
                f"Error: edit {path}: oldText {old_text!r} occurs {occurrences} times; "
                "provide a unique replacement"
            )
        start = original.find(old_text)
        spans.append((start, start + len(old_text), operation["newText"]))
    spans.sort()
    for previous, current in zip(spans, spans[1:], strict=False):
        if current[0] < previous[1]:
            return (
                f"Error: edit {path}: replacement ranges overlap; "
                "split them into separate edits"
            )

    rendered = original
    for start, end, new_text in sorted(spans, reverse=True):
        rendered = rendered[:start] + new_text + rendered[end:]
    encoded, bad = _encode("edit", path, rendered)
    if bad:
        return bad
    if len(encoded) > MAX_TEXT_BYTES:
        return (
            f"Error: edit {path}: resulting content is {len(encoded)} bytes; "
            f"the limit is 4 MiB ({MAX_TEXT_BYTES})"
        )
    mode = _mode(target)
    try:
        recheck_mutation(resolved, root)
        _commit(root, resolved, encoded, mode)
    except ValueError as exc:
        return f"Error: edit {path}: {exc}"
    except OSError as exc:
        return f"Error: edit {path}: {exc}"
    return f"{_display(root, target)}: applied {len(spans)} replacement(s), {len(encoded)} bytes"


_READ_KEYS = frozenset({"path", "offset", "limit"})
_WRITE_KEYS = frozenset({"path", "content"})
_EDIT_KEYS = frozenset({"path", "edits"})
_LS_KEYS = frozenset({"path", "limit"})


def make_tools(root: WorkspaceRoot, settings) -> list[Tool]:
    """The enabled file declarations for this registry build."""
    tools: list[Tool] = []
    if getattr(settings, "read_enabled", True):
        tools.append(
            Tool(
                name="read",
                description=(
                    "Read a bounded, numbered text range. The default offset is 1 and "
                    "limit is 400; a truncated result names the next offset."
                ),
                input_schema=READ_SCHEMA,
                fn=lambda **kwargs: _read(root, kwargs),
            )
        )
    if getattr(settings, "ls_enabled", True):
        tools.append(
            Tool(
                name="ls",
                description=(
                    "List one directory with files before directories, bytewise names, "
                    "a trailing / on directories, dotfiles included, and an explicit "
                    "truncation notice."
                ),
                input_schema=LS_SCHEMA,
                fn=lambda **kwargs: _ls(root, kwargs),
            )
        )
    if getattr(settings, "write_enabled", True):
        tools.append(
            Tool(
                name="write",
                description=(
                    "Create or atomically replace a whole UTF-8 text file inside the "
                    "session workspace, creating in-workspace parent directories as needed."
                ),
                input_schema=WRITE_SCHEMA,
                fn=lambda **kwargs: _write(root, kwargs),
            )
        )
    if getattr(settings, "edit_enabled", True):
        tools.append(
            Tool(
                name="edit",
                description=(
                    "Apply one atomic batch of exact, unique, non-overlapping text "
                    "replacements inside the session workspace. Any failed operation "
                    "leaves the file unchanged."
                ),
                input_schema=EDIT_SCHEMA,
                fn=lambda **kwargs: _edit(root, kwargs),
            )
        )
    return tools


def _mode(path: Path) -> int | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    return stat.S_IMODE(info.st_mode) if stat.S_ISREG(info.st_mode) else None
