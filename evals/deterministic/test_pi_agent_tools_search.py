"""grep and find tools: schemas, search semantics, traversal exclusions, and budgets.

Phase B (T010) is red until byo/tools/search_tools.py registers grep and find
(T013). Contract: specs/012-pi-agent-tools/contracts/tool-schemas.json and
contracts/tool-results.md.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from byo.tools import build_registry

CONTRACTS_DIR = (
    Path(__file__).resolve().parents[2] / "specs" / "012-pi-agent-tools" / "contracts"
)

EXCLUDED_DIRS = (".git", ".venv", "venv", "node_modules", "__pycache__", ".byo")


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


def _populate_excluded_dirs(workspace: Path) -> None:
    for excluded in EXCLUDED_DIRS:
        _write_lines(workspace / excluded / "hidden.txt", ["needle"])
    _write_lines(workspace / "pkg" / "node_modules" / "dep.js", ["needle"])


# --- T04: grep search semantics -------------------------------------------------


def test_t04_grep_schema_matches_the_contract(registry):
    assert _declared_schema(registry, "grep") == _contract_input_schemas()["grep"]


def test_t04_grep_rejects_extra_keys_and_boolean_integers(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "notes.txt", ["alpha"])
    extra = registry.execute("grep", {"pattern": "alpha", "recursive": True})
    assert extra.startswith("Error:")
    assert "grep" in extra
    for field in ("context", "limit"):
        output = registry.execute("grep", {"pattern": "alpha", field: True})
        assert output.startswith("Error:"), output
        assert field in output


def test_t04_grep_reports_path_line_text_in_deterministic_order(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "b.txt", ["nothing", "needle in b"])
    _write_lines(workspace / "a.txt", ["needle in a", "nothing"])
    _write_lines(workspace / "sub" / "c.txt", ["needle in c"])
    output = registry.execute("grep", {"pattern": "needle"})
    assert not output.startswith("Error:")
    matches = [line for line in output.splitlines() if re.match(r"\S+:\d+:", line)]
    assert matches == [
        "a.txt:1:needle in a",
        "b.txt:2:needle in b",
        "sub/c.txt:1:needle in c",
    ]


def test_t04_grep_treats_pattern_as_a_regex_unless_literal(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "notes.txt", ["a.b", "aXb"])
    as_regex = registry.execute("grep", {"pattern": "a.b"})
    assert "notes.txt:1:a.b" in as_regex.splitlines()
    assert "notes.txt:2:aXb" in as_regex.splitlines()
    literal = registry.execute("grep", {"pattern": "a.b", "literal": True})
    assert "notes.txt:1:a.b" in literal.splitlines()
    assert "notes.txt:2:aXb" not in literal


def test_t04_grep_ignore_case_is_opt_in(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "notes.txt", ["beta", "BETA"])
    sensitive = registry.execute("grep", {"pattern": "BETA"})
    assert "notes.txt:2:BETA" in sensitive.splitlines()
    assert "notes.txt:1:beta" not in sensitive
    folded = registry.execute("grep", {"pattern": "BETA", "ignoreCase": True})
    assert "notes.txt:1:beta" in folded.splitlines()
    assert "notes.txt:2:BETA" in folded.splitlines()


def test_t04_grep_glob_without_a_slash_matches_basenames(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "top.py", ["needle"])
    _write_lines(workspace / "pkg" / "mod.py", ["needle"])
    _write_lines(workspace / "pkg" / "notes.txt", ["needle"])
    output = registry.execute("grep", {"pattern": "needle", "glob": "*.py"})
    assert "top.py:1:needle" in output.splitlines()
    assert "pkg/mod.py:1:needle" in output.splitlines()
    assert "notes.txt" not in output


def test_t04_grep_glob_with_double_star_spans_directories(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "pkg" / "deep" / "c.py", ["needle"])
    _write_lines(workspace / "top.py", ["needle"])
    output = registry.execute("grep", {"pattern": "needle", "glob": "pkg/**/*.py"})
    assert "pkg/deep/c.py:1:needle" in output.splitlines()
    assert "top.py" not in output


def test_t04_grep_context_lines_are_coalesced_and_bounded(registry, workspace):
    _require(registry, "grep")
    _write_lines(
        workspace / "notes.txt", ["l1", "l2", "hit one", "l4", "hit two", "l6", "l7"]
    )
    bare = registry.execute("grep", {"pattern": "hit", "context": 0})
    assert "l2" not in bare
    assert "l4" not in bare
    assert "l6" not in bare
    with_context = registry.execute("grep", {"pattern": "hit", "context": 1})
    assert re.search(r"notes\.txt:3:.*hit one", with_context)
    assert re.search(r"notes\.txt:5:.*hit two", with_context)
    for neighbour in ("l2", "l6"):
        assert neighbour in with_context
    assert with_context.count("l4") == 1  # shared context is coalesced, not duplicated
    too_much = registry.execute("grep", {"pattern": "hit", "context": 6})
    assert too_much.startswith("Error:")
    assert "context" in too_much or "5" in too_much


def test_t04_grep_no_match_is_an_explicit_success_not_an_error(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "notes.txt", ["alpha"])
    output = registry.execute("grep", {"pattern": "zeta"})
    assert not output.startswith("Error:")
    assert "no match" in output.lower()


def test_t04_grep_invalid_regex_returns_the_parser_message(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "notes.txt", ["alpha"])
    output = registry.execute("grep", {"pattern": "("})
    assert output.startswith("Error:")
    assert re.search(r"missing|unterminated|position", output)


def test_t04_grep_default_limit_is_100_matches_with_a_narrowing_notice(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "many.txt", [f"needle {n:04d}" for n in range(1, 151)])
    output = registry.execute("grep", {"pattern": "needle"})
    matches = [line for line in output.splitlines() if re.match(r"many\.txt:\d+:", line)]
    assert len(matches) == 100
    assert re.search(r"narrow|limit|path|glob|pattern", output[-400:], re.IGNORECASE)


def test_t04_grep_limit_maxes_at_500_with_an_explicit_cutoff(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "many.txt", [f"needle {n:04d}" for n in range(1, 601)])
    output = registry.execute("grep", {"pattern": "needle", "limit": 500})
    matches = [line for line in output.splitlines() if re.match(r"many\.txt:\d+:", line)]
    assert len(matches) == 500
    assert "many.txt:501:" not in output
    assert re.search(r"narrow|limit|path|glob|pattern", output[-400:], re.IGNORECASE)
    too_many = registry.execute("grep", {"pattern": "needle", "limit": 501})
    assert too_many.startswith("Error:")
    assert "limit" in too_many or "500" in too_many


# --- T05: find path matching ----------------------------------------------------


def test_t05_find_schema_matches_the_contract(registry):
    assert _declared_schema(registry, "find") == _contract_input_schemas()["find"]


def test_t05_find_rejects_extra_keys_boolean_integers_and_a_missing_pattern(
    registry, workspace
):
    _require(registry, "find")
    bad_limit = registry.execute("find", {"pattern": "*.txt", "limit": True})
    assert bad_limit.startswith("Error:")
    assert "limit" in bad_limit
    extra = registry.execute("find", {"pattern": "*.txt", "contents": True})
    assert extra.startswith("Error:")
    assert "find" in extra
    missing = registry.execute("find", {})
    assert missing.startswith("Error:")
    assert "find" in missing


def test_t05_find_lists_sorted_relative_paths_with_a_directory_suffix(registry, workspace):
    _require(registry, "find")
    _write_lines(workspace / "b.txt", ["x"])
    _write_lines(workspace / "a.txt", ["x"])
    _write_lines(workspace / "pkg" / "c.txt", ["x"])
    _write_lines(workspace / ".dot", ["x"])
    (workspace / "zdir").mkdir()
    output = registry.execute("find", {"pattern": "*"})
    assert not output.startswith("Error:")
    entries = output.splitlines()
    for expected in ("a.txt", "b.txt", "pkg/c.txt", ".dot", "zdir/"):
        assert expected in entries
    assert output.index("a.txt") < output.index("b.txt") < output.index("pkg/c.txt")
    assert registry.execute("find", {"pattern": "*"}) == output  # deterministic


def test_t05_find_slashless_patterns_match_basenames_and_double_star_spans_dirs(
    registry, workspace
):
    _require(registry, "find")
    _write_lines(workspace / "top.py", ["x"])
    _write_lines(workspace / "pkg" / "mod.py", ["x"])
    _write_lines(workspace / "pkg" / "deep" / "c.py", ["x"])
    _write_lines(workspace / "pkg" / "notes.txt", ["x"])
    by_basename = registry.execute("find", {"pattern": "*.py"}).splitlines()
    assert "top.py" in by_basename
    assert "pkg/mod.py" in by_basename
    assert "pkg/deep/c.py" in by_basename
    assert "pkg/notes.txt" not in by_basename
    spanned = registry.execute("find", {"pattern": "pkg/**/*.py"}).splitlines()
    assert "pkg/deep/c.py" in spanned
    assert "top.py" not in spanned


def test_t05_find_never_includes_file_contents(registry, workspace):
    _require(registry, "find")
    _write_lines(workspace / "secret.txt", ["TOP-SECRET-CONTENTS"])
    output = registry.execute("find", {"pattern": "*.txt"})
    assert "secret.txt" in output.splitlines()
    assert "TOP-SECRET-CONTENTS" not in output


def test_t05_find_no_match_is_an_explicit_success(registry, workspace):
    _require(registry, "find")
    _write_lines(workspace / "a.txt", ["x"])
    output = registry.execute("find", {"pattern": "*.zzz"})
    assert not output.startswith("Error:")
    assert "no match" in output.lower()


def test_t05_find_limit_truncates_with_a_count_and_narrowing_hint(registry, workspace):
    _require(registry, "find")
    for n in range(5):
        _write_lines(workspace / f"f{n}.txt", ["x"])
    output = registry.execute("find", {"pattern": "*.txt", "limit": 2})
    entries = [line for line in output.splitlines() if re.fullmatch(r"f\d\.txt", line)]
    assert entries == ["f0.txt", "f1.txt"]
    tail = output[-300:]
    assert "3" in tail  # the omitted count
    assert re.search(r"narrow|limit|pattern", tail, re.IGNORECASE)


# --- T06: shared traversal exclusions and scan/output budgets -------------------


def test_t06_grep_skips_excluded_dirs_dotfiles_and_symlinked_dirs(registry, workspace):
    _require(registry, "grep")
    _populate_excluded_dirs(workspace)
    _write_lines(workspace / ".env", ["needle"])
    _write_lines(workspace / "real" / "keep.txt", ["needle"])
    (workspace / "link").symlink_to(workspace / "real", target_is_directory=True)
    output = registry.execute("grep", {"pattern": "needle"})
    assert not output.startswith("Error:")
    lines = output.splitlines()
    assert ".env:1:needle" in lines  # dotfiles are searched
    assert "real/keep.txt:1:needle" in lines
    assert output.count("needle") == 2
    for excluded in EXCLUDED_DIRS:
        assert f"{excluded}/" not in output
    assert "dep.js" not in output  # nested dependency dirs are skipped too
    assert "link/" not in output  # directory symlinks are never followed


def test_t06_find_skips_excluded_dirs_and_symlinked_dirs(registry, workspace):
    _require(registry, "find")
    _populate_excluded_dirs(workspace)
    _write_lines(workspace / "real" / "keep.txt", ["needle"])
    (workspace / "link").symlink_to(workspace / "real", target_is_directory=True)
    output = registry.execute("find", {"pattern": "*"})
    assert not output.startswith("Error:")
    assert "real/keep.txt" in output.splitlines()
    for excluded in EXCLUDED_DIRS:
        assert excluded not in output
    assert "dep.js" not in output
    assert "link/" not in output
    assert output.count("keep.txt") == 1


def test_t06_grep_skips_files_over_1_mib_and_summarizes(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "small.txt", ["needle"])
    (workspace / "big.txt").write_text("needle\n" + "x" * (1024 * 1024), encoding="utf-8")
    output = registry.execute("grep", {"pattern": "needle"})
    assert "small.txt:1:needle" in output.splitlines()
    assert "big.txt:1:" not in output
    assert re.search(r"skip", output, re.IGNORECASE)
    assert "1 MiB" in output or "big.txt" in output or re.search(r"larg", output, re.IGNORECASE)


def test_t06_grep_skips_non_utf8_files_and_summarizes(registry, workspace):
    _require(registry, "grep")
    _write_lines(workspace / "small.txt", ["needle"])
    (workspace / "binary.dat").write_bytes(b"needle \xff\xfe more")
    output = registry.execute("grep", {"pattern": "needle"})
    assert "small.txt:1:needle" in output.splitlines()
    assert "binary.dat:1:" not in output
    assert re.search(r"skip", output, re.IGNORECASE)


def test_t06_grep_stops_at_16_mib_of_candidate_content_with_a_notice(registry, workspace):
    _require(registry, "grep")
    padding = ("y" * 1023 + "\n") * 1023  # ~1 MiB of non-matching lines per file
    for n in range(20):
        (workspace / f"c{n:02d}.txt").write_text(f"needle {n}\n" + padding, encoding="utf-8")
    output = registry.execute("grep", {"pattern": "needle", "limit": 500})
    matches = [line for line in output.splitlines() if re.match(r"c\d\d\.txt:\d+:", line)]
    assert "c00.txt:1:needle 0" in matches
    assert len(matches) < 20  # the scan stopped before reading every candidate
    assert "c19.txt" not in output
    tail = output[-500:]
    assert re.search(r"16\s*MiB|candidate|bytes|budget|truncat", tail, re.IGNORECASE)
    assert re.search(r"narrow|path|glob|pattern", tail, re.IGNORECASE)


def test_t06_grep_output_body_is_capped_at_64_kib_with_a_narrowing_hint(registry, workspace):
    _require(registry, "grep")
    # 500 matches x ~215 bytes each exceeds the 64 KiB output body.
    _write_lines(
        workspace / "wide.txt", [f"needle {n:04d} " + "w" * 190 for n in range(1, 501)]
    )
    output = registry.execute("grep", {"pattern": "needle", "limit": 500})
    matches = [line for line in output.splitlines() if re.match(r"wide\.txt:\d+:", line)]
    assert 0 < len(matches) < 500
    assert re.search(r"narrow|limit|glob|pattern", output[-400:], re.IGNORECASE)


def test_t06_find_stops_at_50000_visited_entries_with_a_notice(registry, workspace):
    _require(registry, "find")
    big = workspace / "big"
    big.mkdir()
    for n in range(51_000):
        (big / f"f{n:05d}").touch()
    output = registry.execute("find", {"pattern": "*.none"})
    assert re.search(r"50,?000", output)
    assert re.search(r"narrow|truncat|limit|visited", output, re.IGNORECASE)
