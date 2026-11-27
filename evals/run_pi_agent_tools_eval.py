"""Score the pi-style local tools scenarios against the immutable baseline.

Mechanism: each numbered scenario maps to the numbered deterministic tests that
prove it; the report scores scenario states, never the raw pytest totals. The
baseline fixture is read-only, and the report is a separate file that records
every scenario's baseline/post state, the delta, and the exact reason.

Rejected alternative: an aggregate pass count. A total cannot say which
scenario moved, and a suite that skips everything would look like a win.
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

FEATURE = "012-pi-agent-tools"
TOTAL = 20
SCENARIOS = tuple(f"T{number:02d}" for number in range(1, TOTAL + 1))
STATES = ("passed", "failed", "skipped")

ROOT = Path(__file__).resolve().parent.parent
TEST_FILES = {
    "files": "evals/deterministic/test_pi_agent_tools_files.py",
    "search": "evals/deterministic/test_pi_agent_tools_search.py",
    "integration": "evals/deterministic/test_pi_agent_tools_integration.py",
}

# The fixed scenario -> (test file, numbered function prefix) mapping.
SCENARIO_PREFIXES = {
    "T01": ("integration", "test_t01_"),
    "T02": ("files", "test_t02_read_"),
    "T03": ("files", "test_t03_ls_"),
    "T04": ("search", "test_t04_grep_"),
    "T05": ("search", "test_t05_find_"),
    "T06": ("search", "test_t06_"),
    "T07": ("integration", "test_t07_read_errors_"),
    "T08": ("integration", "test_t08_write_then_read_back_"),
    "T09": ("files", "test_t09_write_"),
    "T10": ("files", "test_t10_edit_"),
    "T11": ("files", "test_t11_write_and_edit_"),
    "T12": ("integration", "test_t12_"),
    "T13": ("integration", "test_t13_real_shell_"),
    "T14": ("integration", "test_t14_non_zero_"),
    "T15": ("integration", "test_t15_timeout_"),
    "T16": ("integration", "test_t16_over_64_kib_"),
    "T17": ("integration", "test_t17_real_shell_"),
    "T18": ("integration", "test_t18_refusal_"),
    "T19": ("integration", "test_t19_mixed_calls_"),
    "T20": ("integration", "test_t20_repair_loop_"),
}

COLLECTED = re.compile(
    r"^(evals/deterministic/test_pi_agent_tools_[a-z_]+\.py)::(test_t\d\d_[^\s:]+)$"
)
SUMMARY = re.compile(r"(\d+) (passed|failed|skipped|error)")
FAILED_LINE = re.compile(r"^FAILED (\S+)$", re.M)
SKIPPED_LINE = re.compile(r"^SKIPPED \[\d+\] ([^:]+:\d+): (.*)$", re.M)


@dataclass(frozen=True)
class ScenarioResult:
    """One scenario's observed state, with the tests and reason behind it."""

    id: str
    state: str
    node_ids: tuple[str, ...] = ()
    reason: str = ""
    observed: str = ""

    def __post_init__(self) -> None:
        if self.id not in SCENARIOS:
            raise ValueError(f"unknown scenario {self.id!r}")
        if self.state not in STATES:
            raise ValueError(f"unknown scenario state {self.state!r}")


def load_baseline(path: str | Path) -> dict:
    """Read and validate the immutable pre-feature baseline."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"baseline fixture not found: {target}")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"baseline is not valid JSON: {target}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"baseline must be a JSON object: {target}")
    if data.get("feature") != FEATURE:
        raise ValueError(
            f"baseline feature is {data.get('feature')!r}, expected {FEATURE!r}"
        )
    scenarios = data.get("scenarios")
    if not isinstance(scenarios, list):
        raise ValueError("baseline has no scenarios list")
    ids = [row.get("id") if isinstance(row, dict) else None for row in scenarios]
    if len(ids) != TOTAL:
        raise ValueError(f"baseline has {len(ids)} scenarios, expected {TOTAL}")
    if sorted(ids) != list(SCENARIOS):
        raise ValueError(
            f"baseline scenario ids are not exactly {SCENARIOS}: {sorted(ids)}"
        )
    for row in scenarios:
        if not isinstance(row.get("passed"), bool):
            raise ValueError(f"baseline scenario {row.get('id')} needs a boolean passed")
    score = data.get("score")
    if not isinstance(score, dict) or score.get("total") != TOTAL:
        raise ValueError(f"baseline score total must be {TOTAL}")
    measured = sum(1 for row in scenarios if row["passed"])
    if score.get("passed") != measured:
        raise ValueError(
            f"baseline score says {score.get('passed')} passed but {measured} scenarios pass"
        )
    return data


def scenario_for(filename: str, function: str) -> str | None:
    """The scenario a numbered test proves, or None when it is not numbered."""
    for scenario, (file_key, prefix) in SCENARIO_PREFIXES.items():
        if filename == TEST_FILES[file_key] and function.startswith(prefix):
            return scenario
    return None


def node_ids_by_scenario(collected: str) -> dict[str, list[str]]:
    """Group collected numbered node ids by scenario; unmapped ids are an error."""
    grouped: dict[str, list[str]] = {scenario: [] for scenario in SCENARIOS}
    for raw in collected.splitlines():
        line = raw.strip()
        match = COLLECTED.match(line)
        if match is None:
            continue
        scenario = scenario_for(match.group(1), match.group(2))
        if scenario is None:
            raise ValueError(f"unmapped numbered test: {line}")
        grouped[scenario].append(line)
    return grouped


def require_complete(grouped: dict[str, list[str]]) -> None:
    """Every scenario needs at least one numbered test before scoring."""
    missing = [scenario for scenario, ids in grouped.items() if not ids]
    if missing:
        raise ValueError(f"scenarios without numbered tests: {', '.join(missing)}")


def scenario_score(results: list[ScenarioResult]) -> dict:
    """Score one scenario at a time; pytest totals cannot be passed in here."""
    results = list(results)
    if not all(isinstance(result, ScenarioResult) for result in results):
        raise TypeError("scenario_score takes ScenarioResult instances, not pytest totals")
    ids = [result.id for result in results]
    if sorted(ids) != list(SCENARIOS):
        raise ValueError(f"score needs exactly one result per scenario, got {sorted(ids)}")
    states = {state: sum(1 for result in results if result.state == state) for state in STATES}
    return {
        "passed": states["passed"],
        "total": TOTAL,
        "failed": states["failed"],
        "skipped": states["skipped"],
        "states": states,
    }


def acceptance(score: dict) -> dict:
    """The release claim, stated separately from the measured score."""
    skipped = score["skipped"]
    return {
        "target": f"{TOTAL}/{TOTAL}",
        "minimum": f"{TOTAL - 1}/{TOTAL}",
        "minimum_met": score["passed"] >= TOTAL - 1,
        "release_accepted": score["passed"] == TOTAL and skipped == 0,
        "supported_host_completion_required": skipped > 0,
        "note": (
            "Skipped real-backend scenarios (T13/T17) never count as passes; release "
            "acceptance for shell execution needs them on a supported host."
        ),
    }


def compare(baseline: dict, results: list[ScenarioResult]) -> dict:
    """Per-scenario baseline/post states, moved cases and regressions."""
    by_id = {result.id: result for result in results}
    score = scenario_score(results)
    rows = []
    moved: list[str] = []
    regressions: list[str] = []
    for row in baseline["scenarios"]:
        scenario = row["id"]
        result = by_id[scenario]
        was = bool(row["passed"])
        entry = {
            "id": scenario,
            "baseline_passed": was,
            "post_state": result.state,
            "moved": not was and result.state == "passed",
            "reason": result.reason,
            "node_ids": list(result.node_ids),
        }
        rows.append(entry)
        if entry["moved"]:
            moved.append(scenario)
        if was and result.state != "passed":
            regressions.append(scenario)
    return {
        "score": {
            "passed_before": baseline["score"]["passed"],
            "passed_after": score["passed"],
            "total": TOTAL,
            "failed_after": score["failed"],
            "skipped_after": score["skipped"],
        },
        "moved_cases": moved,
        "regressions": regressions,
        "scenarios": rows,
    }


def build_report(
    baseline_path: str | Path,
    baseline: dict,
    results: list[ScenarioResult],
    commands: list[str],
    host: dict | None = None,
) -> dict:
    """The full post report; the baseline dict is only read, never rewritten."""
    score = scenario_score(results)
    comparison = compare(baseline, results)
    observed = {result.id: result.observed for result in results}
    scenarios = [
        {**row, "observed": observed.get(row["id"], "")} for row in comparison["scenarios"]
    ]
    return {
        "feature": FEATURE,
        "generated_at": datetime.now(UTC).isoformat(),
        "host": host
        or {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "system": platform.system(),
        },
        "baseline": {
            "path": str(baseline_path),
            "measured_at": baseline.get("measured_at"),
            "score": baseline["score"],
        },
        "post": {"score": score, "scenarios": scenarios},
        "comparison": comparison,
        "moved_cases": comparison["moved_cases"],
        "regressions": comparison["regressions"],
        "release_acceptance": acceptance(score),
        "commands": list(commands),
        "pre_feature_failures": baseline.get("pre_feature_failures", {}),
    }


def collect_node_ids() -> tuple[str, str]:
    """Collect the numbered node ids of the feature tests."""
    command = [
        sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-p",
        "no:cacheprovider",
        *TEST_FILES.values(),
    ]
    proc = subprocess.run(
        command, cwd=ROOT, capture_output=True, text=True, timeout=600, check=False
    )
    if proc.returncode not in (0, 5):
        raise RuntimeError(f"collection failed ({proc.returncode}): {proc.stderr.strip()}")
    return " ".join(command), proc.stdout


def run_scenario(node_ids: list[str]) -> tuple[str, str, str, str]:
    """Run one scenario's numbered tests and summarize its state."""
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--tb=line",
        "-rs",
        "-p",
        "no:cacheprovider",
        *node_ids,
    ]
    proc = subprocess.run(
        command, cwd=ROOT, capture_output=True, text=True, timeout=600, check=False
    )
    output = proc.stdout + proc.stderr
    counts = {kind: 0 for kind in ("passed", "failed", "skipped", "error")}
    for number, kind in SUMMARY.findall(output):
        counts[kind] += int(number)
    rendered = " ".join(command)
    observed = output.strip()[-500:]
    if proc.returncode == 5 or "no tests ran" in output:
        return "failed", "no tests ran", observed, rendered
    if counts["failed"] or counts["error"] or proc.returncode != 0:
        failed_ids = FAILED_LINE.findall(output)
        reason = (
            "failed: " + ", ".join(failed_ids)
            if failed_ids
            else f"pytest exited {proc.returncode} without a failure line"
        )
        return "failed", reason, observed, rendered
    skips = [f"{where}: {why}" for where, why in SKIPPED_LINE.findall(output)]
    if skips or counts["skipped"]:
        reason = "; ".join(skips) if skips else "skipped without a reason line"
        return "skipped", reason, observed, rendered
    return "passed", "", observed, rendered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the pi-style local tools scenarios.")
    parser.add_argument("--baseline", required=True, help="immutable pre-feature baseline JSON")
    parser.add_argument(
        "--output",
        default="evals/reports/pi-agent-tools-post.json",
        help="where to write the post report",
    )
    args = parser.parse_args(argv)
    baseline_path = Path(args.baseline)
    baseline = load_baseline(baseline_path)
    collect_command, collected = collect_node_ids()
    grouped = node_ids_by_scenario(collected)
    require_complete(grouped)
    commands = [collect_command]
    results = []
    for scenario in SCENARIOS:
        state, reason, observed, command = run_scenario(grouped[scenario])
        commands.append(command)
        results.append(
            ScenarioResult(
                id=scenario,
                state=state,
                node_ids=tuple(grouped[scenario]),
                reason=reason,
                observed=observed,
            )
        )
        suffix = f": {reason}" if reason else ""
        print(f"{scenario} {state}{suffix}")
    report = build_report(baseline_path, baseline, results, commands)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    score = report["post"]["score"]
    print(f"score {score['passed']}/{score['total']} -> {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
