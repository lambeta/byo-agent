"""Workspace/path primitives and the shared output budget for the pi-style tools.

Phase A (T003) covers byo/tools/workspace.py only: WorkspaceRoot, ResolvedPath,
the pre-commit mutation recheck, and OutputBudget. The read/ls/grep/find and
write/edit behavior tests land with their tool modules (T009/T015).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from byo.tools import build_registry
from byo.tools.workspace import (
    UNITS,
    OutputBudget,
    WorkspaceRoot,
    recheck_mutation,
    resolve_path,
    resolve_workspace,
)


def test_resolve_workspace_captures_the_canonical_root_once(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)

    root = resolve_workspace(link)

    assert isinstance(root, WorkspaceRoot)
    assert root.requested == link
    assert root.canonical == real.resolve()
    assert root.canonical.is_absolute()
    with pytest.raises(AttributeError):  # frozen: a captured root never moves
        root.canonical = tmp_path  # type: ignore[misc]


def test_resolve_workspace_defaults_to_the_process_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = resolve_workspace(None)
    assert root.requested == Path.cwd()
    assert root.canonical == Path.cwd().resolve() == tmp_path.resolve()


def test_shell_eligible_means_an_existing_directory_other_than_root(tmp_path):
    assert resolve_workspace(tmp_path).shell_eligible is True
    assert resolve_workspace(tmp_path / "missing").shell_eligible is False
    assert resolve_workspace(Path("/")).shell_eligible is False
    plain_file = tmp_path / "file.txt"
    plain_file.write_text("x", encoding="utf-8")
    assert resolve_workspace(plain_file).shell_eligible is False


def test_relative_paths_anchor_to_the_canonical_root(tmp_path):
    root = resolve_workspace(tmp_path)
    resolved = resolve_path(root, "notes/todo.txt", purpose="read")
    assert resolved.supplied == "notes/todo.txt"
    assert resolved.absolute == root.canonical / "notes" / "todo.txt"
    assert resolved.canonical == root.canonical / "notes" / "todo.txt"
    assert resolved.purpose == "read"
    assert resolved.within_workspace is True


def test_absolute_paths_stay_absolute(tmp_path):
    root = resolve_workspace(tmp_path)
    elsewhere = tmp_path / "elsewhere.txt"
    resolved = resolve_path(root, str(elsewhere), purpose="read")
    assert resolved.absolute == elsewhere
    assert resolved.canonical == elsewhere.resolve()
    assert resolved.within_workspace is True


def test_read_purpose_may_leave_the_workspace(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("sentinel", encoding="utf-8")
    root = resolve_workspace(work)

    absolute = resolve_path(root, str(outside), purpose="read")
    assert absolute.within_workspace is False
    assert absolute.canonical == outside.resolve()

    relative = resolve_path(root, "../outside.txt", purpose="read")
    assert relative.within_workspace is False
    assert relative.canonical == outside.resolve()


def test_mutate_purpose_requires_workspace_equality_or_descendance(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    root = resolve_workspace(work)

    same = resolve_path(root, str(work), purpose="mutate")
    assert same.within_workspace is True

    created_parents = resolve_path(root, "new/dir/file.txt", purpose="mutate")
    assert created_parents.within_workspace is True

    with pytest.raises(ValueError, match="outside session workspace"):
        resolve_path(root, str(tmp_path / "outside.txt"), purpose="mutate")
    with pytest.raises(ValueError, match="outside session workspace"):
        resolve_path(root, "../outside.txt", purpose="mutate")


def test_mutate_boundary_is_not_a_string_prefix_check(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    sibling = tmp_path / "work2"
    sibling.mkdir()
    root = resolve_workspace(work)
    # "/x/work2/f".startswith("/x/work") is True; only is_relative_to rejects it.
    with pytest.raises(ValueError, match="outside session workspace"):
        resolve_path(root, str(sibling / "f.txt"), purpose="mutate")


def test_existing_symlink_targets_are_checked_for_mutate(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (work / "link").symlink_to(outside, target_is_directory=True)
    root = resolve_workspace(work)

    with pytest.raises(ValueError, match="outside session workspace"):
        resolve_path(root, "link/escaped.txt", purpose="mutate")

    resolved = resolve_path(root, "link/escaped.txt", purpose="read")
    assert resolved.within_workspace is False
    assert resolved.canonical == (outside / "escaped.txt").resolve()


def test_symlink_into_the_workspace_resolves_to_its_canonical_target(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    real = work / "real"
    real.mkdir()
    (work / "link").symlink_to(real, target_is_directory=True)
    root = resolve_workspace(work)
    resolved = resolve_path(root, "link/file.txt", purpose="mutate")
    assert resolved.within_workspace is True
    assert resolved.canonical == real.resolve() / "file.txt"


def test_resolve_path_rejects_an_unknown_purpose(tmp_path):
    root = resolve_workspace(tmp_path)
    with pytest.raises(ValueError, match="purpose"):
        resolve_path(root, "x", purpose="delete")


def test_recheck_mutation_passes_for_a_stable_target(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    root = resolve_workspace(work)
    resolved = resolve_path(root, "dir/file.txt", purpose="mutate")
    recheck_mutation(resolved, root)  # must not raise


def test_recheck_mutation_catches_a_parent_swapped_for_a_symlink(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    sub = work / "sub"
    sub.mkdir()
    root = resolve_workspace(work)
    resolved = resolve_path(root, "sub/file.txt", purpose="mutate")

    sub.rmdir()
    sub.symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="outside session workspace"):
        recheck_mutation(resolved, root)


def test_recheck_mutation_catches_a_target_swapped_for_a_symlink(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("sentinel", encoding="utf-8")
    target = work / "file.txt"
    target.write_text("original", encoding="utf-8")
    root = resolve_workspace(work)
    resolved = resolve_path(root, "file.txt", purpose="mutate")

    target.unlink()
    target.symlink_to(outside_file)

    with pytest.raises(ValueError, match="outside session workspace"):
        recheck_mutation(resolved, root)


def test_output_budget_rejects_boolean_and_non_integer_limits():
    with pytest.raises(ValueError, match="requested_limit"):
        OutputBudget(requested_limit=True, unit="lines", returned_count=0)
    with pytest.raises(ValueError, match="requested_limit"):
        OutputBudget(requested_limit="10", unit="lines", returned_count=0)
    with pytest.raises(ValueError, match="requested_limit"):
        OutputBudget(requested_limit=0, unit="lines", returned_count=0)


def test_output_budget_requires_a_known_unit():
    for unit in UNITS:
        OutputBudget(requested_limit=1, unit=unit, returned_count=0)
    with pytest.raises(ValueError, match="unit"):
        OutputBudget(requested_limit=1, unit="paragraphs", returned_count=0)


def test_output_budget_validates_counts_and_flags():
    with pytest.raises(ValueError, match="returned_count"):
        OutputBudget(requested_limit=1, unit="lines", returned_count=True)
    with pytest.raises(ValueError, match="returned_count"):
        OutputBudget(requested_limit=1, unit="lines", returned_count=-1)
    with pytest.raises(ValueError, match="omitted_count"):
        OutputBudget(requested_limit=1, unit="lines", returned_count=0, omitted_count=-1)
    with pytest.raises(ValueError, match="total_bytes"):
        OutputBudget(requested_limit=1, unit="bytes", returned_count=0, total_bytes=-5)
    with pytest.raises(ValueError, match="truncated"):
        OutputBudget(requested_limit=1, unit="lines", returned_count=0, truncated="yes")


def test_empty_and_truncated_success_are_distinct_states():
    empty = OutputBudget(requested_limit=10, unit="matches", returned_count=0)
    assert empty.is_empty is True
    assert empty.notice() is None

    full = OutputBudget(requested_limit=10, unit="lines", returned_count=10)
    assert full.is_empty is False
    assert full.notice() is None

    cut = OutputBudget(
        requested_limit=10,
        unit="lines",
        returned_count=10,
        omitted_count=35,
        truncated=True,
        continuation="use offset=11",
    )
    assert cut.is_empty is False
    notice = cut.notice()
    assert "35 more lines" in notice
    assert "offset=11" in notice


def test_byte_cuts_name_total_and_retained_counts():
    cut = OutputBudget(
        requested_limit=65536,
        unit="bytes",
        returned_count=65536,
        total_bytes=200000,
        truncated=True,
        continuation="narrow the command output",
    )
    notice = cut.notice()
    assert "65536" in notice
    assert "200000" in notice
    assert "narrow the command output" in notice


def test_truncation_is_never_silent():
    with pytest.raises(ValueError, match="continuation"):
        OutputBudget(requested_limit=10, unit="entries", returned_count=10, truncated=True)
    with pytest.raises(ValueError, match="truncated"):
        OutputBudget(
            requested_limit=10, unit="entries", returned_count=10, omitted_count=3
        )

# ---------------------------------------------------------------------------
# T009 (red): read and ls - schemas, bounds, notices, and error text.
# Fails until byo/tools/file_tools.py registers read and ls (T012).
# ---------------------------------------------------------------------------

CONTRACTS_DIR = (
    Path(__file__).resolve().parents[2] / "specs" / "012-pi-agent-tools" / "contracts"
)


def _contract_input_schemas() -> dict:
    data = json.loads((CONTRACTS_DIR / "tool-schemas.json").read_text(encoding="utf-8"))
    return {tool["name"]: tool["input_schema"] for tool in data["tools"]}


def _declared_schema(registry, name: str) -> dict:
    tool = registry.get(name)
    assert tool is not None, f"{name!r} is not registered in the tool registry"
    schema = getattr(tool, "input_schema", None)
    if schema is not None:
        return schema
    for declared in registry.schemas():
        if declared.get("name") == name:
            return declared["input_schema"]
    raise AssertionError(f"{name!r} has no discoverable input schema")


def _require(registry, name: str) -> None:
    assert registry.get(name) is not None, f"{name!r} is not registered in the tool registry"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "work"
    root.mkdir()
    return root


@pytest.fixture
def registry(conn, settings, workspace: Path):
    return build_registry(conn, settings, workspace=workspace)


def _write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def _numbered(output: str, line_number: int, text: str) -> bool:
    """True when a numbered output line carries the original 1-based number and text."""
    return re.search(rf"(?m)^\s*{line_number}\D.*{re.escape(text)}", output) is not None


def _ls_entries(output: str) -> list[str]:
    return [
        line
        for line in output.splitlines()
        if not line.startswith("...") and "more entr" not in line
    ]


def _ls_notice(output: str) -> str:
    return next((line for line in output.splitlines() if "more entr" in line), "")


def test_t02_read_schema_matches_the_contract(registry):
    assert _declared_schema(registry, "read") == _contract_input_schemas()["read"]


def test_t02_read_rejects_extra_keys_and_boolean_integers(registry, workspace):
    _require(registry, "read")
    _write_lines(workspace / "notes.txt", ["alpha", "beta"])
    extra = registry.execute("read", {"path": "notes.txt", "verbose": True})
    assert extra.startswith("Error:")
    assert "read" in extra
    for field in ("offset", "limit"):
        output = registry.execute("read", {"path": "notes.txt", field: True})
        assert output.startswith("Error:"), output
        assert field in output


def test_t02_read_returns_a_source_header_and_numbered_original_lines(registry, workspace):
    _require(registry, "read")
    _write_lines(workspace / "notes.txt", ["alpha", "beta", "gamma", "delta", "epsilon"])
    output = registry.execute("read", {"path": "notes.txt", "offset": 2, "limit": 3})
    assert not output.startswith("Error:")
    assert "notes.txt" in output.splitlines()[0]  # source/range header
    assert _numbered(output, 2, "beta")
    assert _numbered(output, 3, "gamma")
    assert _numbered(output, 4, "delta")
    assert "alpha" not in output
    assert "epsilon" not in output


def test_t02_read_defaults_to_400_lines_and_names_the_next_offset(registry, workspace):
    _require(registry, "read")
    _write_lines(workspace / "big.txt", [f"line-{n:04d}" for n in range(1, 501)])
    output = registry.execute("read", {"path": "big.txt"})
    assert not output.startswith("Error:")
    assert _numbered(output, 1, "line-0001")
    assert _numbered(output, 400, "line-0400")
    assert "line-0401" not in output
    assert re.search(r"offset\D*401", output[-300:]), "a truncated read names the next offset"


def test_t02_read_limit_is_capped_at_2000_lines(registry, workspace):
    _require(registry, "read")
    _write_lines(workspace / "big.txt", [f"line-{n:04d}" for n in range(1, 2501)])
    output = registry.execute("read", {"path": "big.txt", "limit": 2000})
    assert _numbered(output, 2000, "line-2000")
    assert "line-2001" not in output
    assert re.search(r"offset\D*2001", output[-300:])
    too_many = registry.execute("read", {"path": "big.txt", "limit": 2001})
    assert too_many.startswith("Error:")
    assert "limit" in too_many or "2000" in too_many


def test_t02_read_body_is_capped_at_64_kib_with_an_explicit_notice(registry, workspace):
    _require(registry, "read")
    # 400 lines x ~202 bytes = ~80 KiB, over the 64 KiB retained-body budget.
    _write_lines(workspace / "wide.txt", [f"row-{n:04d}-" + "x" * 192 for n in range(1, 401)])
    output = registry.execute("read", {"path": "wide.txt"})
    assert not output.startswith("Error:")
    shown = len(re.findall(r"(?m)^\s*\d+\D.*row-\d{4}", output))
    assert 0 < shown < 400
    assert "row-0400" not in output
    tail = output[-300:]
    assert re.search(r"offset\D*\d+", tail)  # the continuation hint survives the byte cut
    assert re.search(r"byte", tail, re.IGNORECASE) or re.search(r"\d{5,}", tail)


def test_t02_read_cuts_a_single_line_at_2000_characters_explicitly(registry, workspace):
    _require(registry, "read")
    (workspace / "long.txt").write_text("Z" * 3000 + "\nshort\n", encoding="utf-8")
    output = registry.execute("read", {"path": "long.txt"})
    assert not output.startswith("Error:")
    assert output.count("Z") == 2000
    assert "short" in output
    assert re.search(r"cut|truncat", output, re.IGNORECASE)


def test_t02_read_offset_past_eof_is_an_explicit_end_of_file_result(registry, workspace):
    _require(registry, "read")
    _write_lines(workspace / "notes.txt", ["alpha", "beta"])
    output = registry.execute("read", {"path": "notes.txt", "offset": 100})
    assert not output.startswith("Error:")
    assert re.search(r"end.of.file|eof", output, re.IGNORECASE)
    assert "alpha" not in output


def test_t02_read_missing_path_is_an_error_naming_the_path(registry, workspace):
    _require(registry, "read")
    output = registry.execute("read", {"path": "no/such/file.txt"})
    assert output.startswith("Error:")
    assert "no/such/file.txt" in output


def test_t02_read_of_a_directory_is_an_error_naming_the_path(registry, workspace):
    _require(registry, "read")
    (workspace / "adir").mkdir()
    output = registry.execute("read", {"path": "adir"})
    assert output.startswith("Error:")
    assert "adir" in output


def test_t02_read_of_invalid_utf8_is_an_error_naming_the_path(registry, workspace):
    _require(registry, "read")
    (workspace / "binary.bin").write_bytes(b"\xff\xfe\x00\x01 not text")
    output = registry.execute("read", {"path": "binary.bin"})
    assert output.startswith("Error:")
    assert "binary.bin" in output


def test_t02_read_allows_an_absolute_path_outside_the_workspace(registry, workspace, tmp_path):
    _require(registry, "read")
    outside = tmp_path / "outside.txt"
    outside.write_text("sentinel-line\n", encoding="utf-8")
    output = registry.execute("read", {"path": str(outside)})
    assert not output.startswith("Error:")
    assert _numbered(output, 1, "sentinel-line")


def test_t03_ls_schema_matches_the_contract(registry):
    assert _declared_schema(registry, "ls") == _contract_input_schemas()["ls"]


def test_t03_ls_defaults_to_the_workspace_and_rejects_boolean_limits(registry, workspace):
    _require(registry, "ls")
    (workspace / "a.txt").write_text("x", encoding="utf-8")
    default_path = registry.execute("ls", {})
    assert not default_path.startswith("Error:")
    assert "a.txt" in default_path.splitlines()
    bad = registry.execute("ls", {"limit": True})
    assert bad.startswith("Error:")
    assert "limit" in bad


def test_t03_ls_sorts_files_then_directories_by_utf8_name_bytes(registry, workspace):
    _require(registry, "ls")
    for name in ("a.txt", "Z.txt", "\u00e9.txt", ".hidden"):
        (workspace / name).write_text("x", encoding="utf-8")
    (workspace / "zdir").mkdir()
    (workspace / "adir").mkdir()
    output = registry.execute("ls", {"path": "."})
    assert not output.startswith("Error:")
    assert _ls_entries(output) == [".hidden", "Z.txt", "a.txt", "\u00e9.txt", "adir/", "zdir/"]


def test_t03_ls_marks_directories_and_never_recurses_into_symlinked_dirs(registry, workspace):
    _require(registry, "ls")
    real = workspace / "realdir"
    real.mkdir()
    (real / "inner.txt").write_text("x", encoding="utf-8")
    (workspace / "linkdir").symlink_to(real, target_is_directory=True)
    (workspace / "plain.txt").write_text("x", encoding="utf-8")
    output = registry.execute("ls", {"path": "."})
    assert not output.startswith("Error:")
    entries = _ls_entries(output)
    assert "realdir/" in entries
    assert "plain.txt" in entries
    assert any(entry.startswith("linkdir") for entry in entries)
    assert "inner.txt" not in entries


def test_t03_ls_limit_omits_entries_with_an_exact_remaining_count(registry, workspace):
    _require(registry, "ls")
    for n in range(7):
        (workspace / f"f{n}.txt").write_text("x", encoding="utf-8")
    output = registry.execute("ls", {"path": ".", "limit": 3})
    assert not output.startswith("Error:")
    assert _ls_entries(output) == ["f0.txt", "f1.txt", "f2.txt"]
    notice = _ls_notice(output)
    assert "4 more entries" in notice
    assert re.search(r"limit|narrower", notice)


def test_t03_ls_default_limit_is_500_entries(registry, workspace):
    _require(registry, "ls")
    for n in range(600):
        (workspace / f"f{n:04d}.txt").write_text("x", encoding="utf-8")
    output = registry.execute("ls", {"path": "."})
    assert not output.startswith("Error:")
    assert len(_ls_entries(output)) == 500
    assert "100 more entries" in _ls_notice(output)


def test_t03_ls_output_is_capped_at_64_kib_with_a_remaining_count_notice(registry, workspace):
    _require(registry, "ls")
    # 1000 entries x 75 bytes each = ~73 KiB, over the 64 KiB output budget.
    for n in range(1000):
        (workspace / f"{'d' * 66}{n:04d}.txt").write_text("x", encoding="utf-8")
    output = registry.execute("ls", {"path": ".", "limit": 1000})
    assert not output.startswith("Error:")
    entries = _ls_entries(output)
    assert 0 < len(entries) < 1000
    assert f"{1000 - len(entries)} more entries" in _ls_notice(output)



# ---------------------------------------------------------------------------
# US2: T09 write semantics, T10 edit semantics, T11 outside/symlink refusals.
# These are the numbered red tests for phase 4: they fail until write/edit are
# implemented (T017/T018) and registered (T019).
# ---------------------------------------------------------------------------


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def _leftovers(directory: Path, known: set[str]) -> list[str]:
    return sorted(child.name for child in directory.iterdir() if child.name not in known)


def test_t09_write_schema_matches_the_contract(registry):
    assert _declared_schema(registry, "write") == _contract_input_schemas()["write"]


def test_t09_write_rejects_extra_missing_and_oversized_arguments(registry, workspace):
    _require(registry, "write")
    assert (workspace / "a.txt").exists() is False
    extra = registry.execute("write", {"path": "a.txt", "content": "x", "append": True})
    assert extra.startswith("Error:")
    assert "write" in extra
    missing = registry.execute("write", {"content": "x"})
    assert missing.startswith("Error:")
    empty_path = registry.execute("write", {"path": "", "content": "x"})
    assert empty_path.startswith("Error:")
    long_path = registry.execute("write", {"path": "a" * 4097, "content": "x"})
    assert long_path.startswith("Error:")
    assert "path" in long_path
    assert (workspace / "a.txt").exists() is False


def test_t09_write_creates_nested_file_and_reports_status_and_byte_count(registry, workspace):
    _require(registry, "write")
    content = "héllo\nMAGIC-PAYLOAD world"
    encoded = len(content.encode("utf-8"))
    out = registry.execute("write", {"path": "deep/nested/note.txt", "content": content})
    assert not out.startswith("Error:")
    target = workspace / "deep" / "nested" / "note.txt"
    assert target.read_bytes() == content.encode("utf-8")
    assert "deep/nested/note.txt" in out
    assert "created" in out
    assert str(encoded) in out
    assert "MAGIC-PAYLOAD" not in out


def test_t09_write_replaces_a_whole_file_and_preserves_its_mode(registry, workspace):
    _require(registry, "write")
    target = workspace / "cfg.txt"
    target.write_text("old line\n", encoding="utf-8")
    target.chmod(0o640)
    out = registry.execute("write", {"path": "cfg.txt", "content": "new line without newline"})
    assert not out.startswith("Error:")
    assert target.read_bytes() == b"new line without newline"
    assert _mode(target) == 0o640
    assert "replaced" in out


def test_t09_write_accepts_empty_content(registry, workspace):
    _require(registry, "write")
    out = registry.execute("write", {"path": "empty.txt", "content": ""})
    assert not out.startswith("Error:")
    assert (workspace / "empty.txt").read_bytes() == b""
    assert "0" in out


def test_t09_write_rejects_content_over_4_mib_before_mutating(registry, workspace):
    _require(registry, "write")
    target = workspace / "big.txt"
    target.write_text("original", encoding="utf-8")
    oversized = "x" * (4 * 1024 * 1024 + 1)
    out = registry.execute("write", {"path": "big.txt", "content": oversized})
    assert out.startswith("Error:")
    assert "4 MiB" in out or "4194304" in out
    assert target.read_text(encoding="utf-8") == "original"


def test_t09_write_commit_failure_leaves_original_bytes_and_no_temporary_file(
    registry, workspace, monkeypatch
):
    _require(registry, "write")
    import os as os_module

    target = workspace / "atomic.txt"
    target.write_text("original", encoding="utf-8")
    captured = {}

    def fail_replace(source, destination, *args, **kwargs):
        captured["source"] = Path(source)
        captured["destination"] = Path(destination)
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os_module, "replace", fail_replace)
    out = registry.execute("write", {"path": "atomic.txt", "content": "rewritten"})
    assert out.startswith("Error:")
    assert target.read_bytes() == b"original"
    assert captured["source"].parent == captured["destination"].parent == workspace
    assert _leftovers(workspace, {"atomic.txt"}) == []


def test_t10_edit_schema_matches_the_contract(registry):
    assert _declared_schema(registry, "edit") == _contract_input_schemas()["edit"]


def _edit_fixture(workspace: Path) -> Path:
    target = workspace / "notes.txt"
    target.write_text("alpha\nbravo\ncharlie\n", encoding="utf-8")
    return target


def test_t10_edit_rejects_malformed_batches_without_touching_the_file(registry, workspace):
    _require(registry, "edit")
    target = _edit_fixture(workspace)
    original = target.read_bytes()
    cases = [
        {"path": "notes.txt", "edits": [{"oldText": "alpha", "newText": "A"}], "all": True},
        {"path": "notes.txt"},
        {"path": "notes.txt", "edits": []},
        {"path": "notes.txt", "edits": [{"oldText": f"v{i}", "newText": "x"} for i in range(51)]},
        {"path": "notes.txt", "edits": [{"oldText": "alpha"}]},
        {"path": "notes.txt", "edits": [{"oldText": "", "newText": "x"}]},
        {"path": "notes.txt", "edits": [{"oldText": 5, "newText": "x"}]},
    ]
    for call in cases:
        out = registry.execute("edit", call)
        assert out.startswith("Error:"), call
        assert target.read_bytes() == original, call
    assert "edit" in registry.execute("edit", cases[0])


def test_t10_edit_replaces_a_unique_occurrence_once(registry, workspace):
    _require(registry, "edit")
    target = _edit_fixture(workspace)
    out = registry.execute(
        "edit", {"path": "notes.txt", "edits": [{"oldText": "bravo", "newText": "BRAVO!"}]}
    )
    assert not out.startswith("Error:")
    expected = "alpha\nBRAVO!\ncharlie\n"
    assert target.read_text(encoding="utf-8") == expected
    assert "notes.txt" in out
    assert "1" in out
    assert str(len(expected.encode("utf-8"))) in out
    assert "BRAVO!" not in out


def test_t10_edit_applies_grouped_edits_once_each(registry, workspace):
    _require(registry, "edit")
    target = _edit_fixture(workspace)
    out = registry.execute(
        "edit",
        {
            "path": "notes.txt",
            "edits": [
                {"oldText": "alpha", "newText": "ALPHA"},
                {"oldText": "charlie", "newText": "CHARLIE"},
            ],
        },
    )
    assert not out.startswith("Error:")
    assert target.read_text(encoding="utf-8") == "ALPHA\nbravo\nCHARLIE\n"
    assert "2" in out


def test_t10_edit_deletes_when_new_text_is_empty(registry, workspace):
    _require(registry, "edit")
    target = workspace / "trim.txt"
    target.write_text("keep REMOVE keep\n", encoding="utf-8")
    out = registry.execute(
        "edit", {"path": "trim.txt", "edits": [{"oldText": "REMOVE ", "newText": ""}]}
    )
    assert not out.startswith("Error:")
    assert target.read_text(encoding="utf-8") == "keep keep\n"


def test_t10_edit_rejects_duplicate_no_match_overlap_and_repeated_old_text(registry, workspace):
    _require(registry, "edit")
    target = workspace / "dup.txt"
    cases = [
        ("x x\n", [{"oldText": "x", "newText": "y"}]),
        ("abcdef\n", [{"oldText": "zzz", "newText": "y"}]),
        ("abcdef\n", [{"oldText": "abcd", "newText": "1"}, {"oldText": "cdef", "newText": "2"}]),
        ("abcdef\n", [{"oldText": "ab", "newText": "1"}, {"oldText": "ab", "newText": "2"}]),
    ]
    for original, edits in cases:
        target.write_text(original, encoding="utf-8")
        before = target.read_bytes()
        out = registry.execute("edit", {"path": "dup.txt", "edits": edits})
        assert out.startswith("Error:"), (original, edits)
        assert target.read_bytes() == before, (original, edits)


def test_t10_edit_rejects_a_result_over_4_mib_before_mutating(registry, workspace):
    _require(registry, "edit")
    target = workspace / "huge.txt"
    side = 3 * 1024 * 1024 // 2
    target.write_text("a" * side + "UNIQUE" + "b" * side, encoding="utf-8")
    before = target.read_bytes()
    out = registry.execute(
        "edit",
        {"path": "huge.txt", "edits": [{"oldText": "UNIQUE", "newText": "X" * (3 * 1024 * 1024)}]},
    )
    assert out.startswith("Error:")
    assert "4 MiB" in out or "4194304" in out
    assert target.read_bytes() == before


def test_t10_edit_commit_failure_leaves_the_original_and_no_temporary_file(
    registry, workspace, monkeypatch
):
    _require(registry, "edit")
    import os as os_module

    target = _edit_fixture(workspace)
    before = target.read_bytes()
    captured = {}

    def fail_replace(source, destination, *args, **kwargs):
        captured["source"] = Path(source)
        captured["destination"] = Path(destination)
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os_module, "replace", fail_replace)
    out = registry.execute(
        "edit", {"path": "notes.txt", "edits": [{"oldText": "bravo", "newText": "B"}]}
    )
    assert out.startswith("Error:")
    assert target.read_bytes() == before
    assert captured["source"].parent == captured["destination"].parent == workspace
    assert _leftovers(workspace, {"notes.txt"}) == []


def test_t10_edit_preserves_mode_and_rejects_invalid_utf8(registry, workspace):
    _require(registry, "edit")
    target = _edit_fixture(workspace)
    target.chmod(0o600)
    out = registry.execute(
        "edit", {"path": "notes.txt", "edits": [{"oldText": "alpha", "newText": "a"}]}
    )
    assert not out.startswith("Error:")
    assert _mode(target) == 0o600
    binary = workspace / "binary.bin"
    binary.write_bytes(b"\xff\xfe\x00alpha")
    out = registry.execute(
        "edit", {"path": "binary.bin", "edits": [{"oldText": "alpha", "newText": "a"}]}
    )
    assert out.startswith("Error:")
    assert "binary.bin" in out


def test_t11_write_and_edit_refuse_paths_outside_the_workspace(registry, workspace, tmp_path):
    _require(registry, "write")
    _require(registry, "edit")
    outside = tmp_path / "sentinel.txt"
    outside.write_text("sentinel\n", encoding="utf-8")
    sentinel = outside.read_bytes()
    for supplied in (str(outside), "../sentinel.txt"):
        assert registry.execute("write", {"path": supplied, "content": "pwned"}).startswith(
            "Error:"
        )
        assert registry.execute(
            "edit", {"path": supplied, "edits": [{"oldText": "sentinel", "newText": "pwned"}]}
        ).startswith("Error:")
    assert outside.read_bytes() == sentinel


def test_t11_write_and_edit_refuse_symlinked_parents_and_targets(registry, workspace, tmp_path):
    _require(registry, "write")
    _require(registry, "edit")
    outside_dir = tmp_path / "elsewhere"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("secret\n", encoding="utf-8")
    (workspace / "link").symlink_to(outside_dir, target_is_directory=True)
    (workspace / "alias.txt").symlink_to(outside_file)
    assert registry.execute("write", {"path": "link/escape.txt", "content": "x"}).startswith(
        "Error:"
    )
    assert not (outside_dir / "escape.txt").exists()
    assert registry.execute("write", {"path": "alias.txt", "content": "changed"}).startswith(
        "Error:"
    )
    assert registry.execute(
        "edit", {"path": "alias.txt", "edits": [{"oldText": "secret", "newText": "changed"}]}
    ).startswith("Error:")
    assert outside_file.read_text(encoding="utf-8") == "secret\n"
