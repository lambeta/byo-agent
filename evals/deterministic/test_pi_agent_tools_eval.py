"""Accounting for the pi-style tool eval: scenario scoring, no shortcuts.

T027 pins the report math: every T01-T20 scenario maps to its numbered tests,
skips are never passes, the baseline is validated, and the score cannot be
fabricated from pytest totals or an always-pass helper.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest
import run_pi_agent_tools_eval as ev

REPO = Path(__file__).resolve().parents[2]
BASELINE = REPO / "evals" / "fixtures" / "pi-agent-tools-baseline.json"


def _results(**overrides: str) -> list[ev.ScenarioResult]:
    """One result per scenario, passed unless overridden by scenario id."""
    return [
        ev.ScenarioResult(id=scenario, state=overrides.get(scenario, "passed"))
        for scenario in ev.SCENARIOS
    ]


def _baseline_after(**overrides: dict) -> dict:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    for scenario, values in overrides.items():
        for row in baseline["scenarios"]:
            if row["id"] == scenario:
                row.update(values)
    baseline["score"]["passed"] = sum(1 for row in baseline["scenarios"] if row["passed"])
    return baseline


def test_the_fixed_mapping_covers_every_scenario_and_test():
    assert tuple(f"T{number:02d}" for number in range(1, 21)) == ev.SCENARIOS
    assert set(ev.SCENARIO_PREFIXES) == set(ev.SCENARIOS)
    collected = "\n".join(
        f"{ev.TEST_FILES[file_key]}::{prefix}does_something"
        for file_key, prefix in ev.SCENARIO_PREFIXES.values()
    )
    grouped = ev.node_ids_by_scenario(collected)
    assert list(grouped) == list(ev.SCENARIOS)
    assert all(grouped[scenario] for scenario in ev.SCENARIOS)


def test_collected_parameterized_tests_stay_with_their_scenario():
    collected = "\n".join(
        [
            f"{ev.TEST_FILES['integration']}::test_t12_a[one]",
            f"{ev.TEST_FILES['integration']}::test_t12_b[two]",
            f"{ev.TEST_FILES['files']}::test_t09_write_creates",
        ]
    )
    grouped = ev.node_ids_by_scenario(collected)
    assert grouped["T12"] == [
        f"{ev.TEST_FILES['integration']}::test_t12_a[one]",
        f"{ev.TEST_FILES['integration']}::test_t12_b[two]",
    ]
    assert grouped["T09"] == [f"{ev.TEST_FILES['files']}::test_t09_write_creates"]
    partial = ev.node_ids_by_scenario(collected)
    with pytest.raises(ValueError, match="without numbered tests"):
        ev.require_complete(partial)


def test_the_real_baseline_is_the_immutable_zero_of_twenty():
    baseline = ev.load_baseline(BASELINE)
    assert baseline["score"] == {"passed": 0, "total": 20}
    assert [row["id"] for row in baseline["scenarios"]] == list(ev.SCENARIOS)
    assert not any(row["passed"] for row in baseline["scenarios"])


def test_baseline_validation_rejects_malformed_input(tmp_path):
    missing = pytest.raises(FileNotFoundError, match="baseline fixture not found")
    with missing:
        ev.load_baseline(tmp_path / "nope.json")

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        ev.load_baseline(broken)

    wrong_feature = _baseline_after()
    wrong_feature["feature"] = "other"
    path = tmp_path / "wrong.json"
    path.write_text(json.dumps(wrong_feature), encoding="utf-8")
    with pytest.raises(ValueError, match="expected '012-pi-agent-tools'"):
        ev.load_baseline(path)

    missing_ids = _baseline_after()
    missing_ids["scenarios"] = missing_ids["scenarios"][:-1]
    path = tmp_path / "short.json"
    path.write_text(json.dumps(missing_ids), encoding="utf-8")
    with pytest.raises(ValueError, match="19 scenarios"):
        ev.load_baseline(path)

    duplicate = _baseline_after()
    duplicate["scenarios"][-1]["id"] = "T19"
    path = tmp_path / "duplicate.json"
    path.write_text(json.dumps(duplicate), encoding="utf-8")
    with pytest.raises(ValueError, match="not exactly"):
        ev.load_baseline(path)

    wrong_score = _baseline_after(T01={"passed": True})
    wrong_score["score"]["passed"] = 0
    path = tmp_path / "score.json"
    path.write_text(json.dumps(wrong_score), encoding="utf-8")
    with pytest.raises(ValueError, match="needs a boolean passed|says .* passed"):
        ev.load_baseline(path)

    not_bool = _baseline_after()
    not_bool["scenarios"][0]["passed"] = "yes"
    path = tmp_path / "bool.json"
    path.write_text(json.dumps(not_bool), encoding="utf-8")
    with pytest.raises(ValueError, match="boolean passed"):
        ev.load_baseline(path)


def test_skips_are_never_counted_as_passes():
    score = ev.scenario_score(_results(T13="skipped", T17="skipped"))
    assert score["passed"] == 18
    assert score["skipped"] == 2
    assert score["total"] == 20
    claim = ev.acceptance(score)
    assert claim["minimum_met"] is False
    assert claim["release_accepted"] is False
    assert claim["supported_host_completion_required"] is True

    one_skip = ev.acceptance(ev.scenario_score(_results(T13="skipped")))
    assert one_skip["minimum_met"] is True
    assert one_skip["release_accepted"] is False
    assert one_skip["supported_host_completion_required"] is True

    full = ev.acceptance(ev.scenario_score(_results()))
    assert full["release_accepted"] is True
    assert full["supported_host_completion_required"] is False


def test_moved_cases_come_only_from_baseline_failures():
    baseline = ev.load_baseline(BASELINE)
    results = _results(T06="failed", T20="skipped")
    comparison = ev.compare(baseline, results)
    assert comparison["moved_cases"] == [
        scenario
        for scenario in ev.SCENARIOS
        if scenario not in ("T06", "T20")
    ]
    assert comparison["regressions"] == []
    assert comparison["score"] == {
        "passed_before": 0,
        "passed_after": 18,
        "total": 20,
        "failed_after": 1,
        "skipped_after": 1,
    }

    regressed = ev.compare(_baseline_after(T01={"passed": True}), _results(T01="failed"))
    assert regressed["moved_cases"] == [
        scenario for scenario in ev.SCENARIOS if scenario != "T01"
    ]
    assert regressed["regressions"] == ["T01"]


def test_report_records_every_scenario_and_the_delta(tmp_path):
    baseline = ev.load_baseline(BASELINE)
    results = _results(T13="skipped")
    report = ev.build_report(BASELINE, baseline, results, ["pytest -q"], host={"platform": "x"})
    assert report["baseline"]["score"] == {"passed": 0, "total": 20}
    assert report["post"]["score"]["passed"] == 19
    assert [row["id"] for row in report["post"]["scenarios"]] == list(ev.SCENARIOS)
    assert all(
        "baseline_passed" in row and "post_state" in row
        for row in report["post"]["scenarios"]
    )
    assert report["moved_cases"] == [scenario for scenario in ev.SCENARIOS if scenario != "T13"]
    assert report["release_acceptance"]["release_accepted"] is False
    assert report["commands"] == ["pytest -q"]
    assert report["host"] == {"platform": "x"}

    output = tmp_path / "post.json"
    output.write_text(json.dumps(report), encoding="utf-8")
    assert json.loads(output.read_text(encoding="utf-8"))["post"]["score"]["passed"] == 19
    assert baseline["score"]["passed"] == 0


def test_no_shortcut_can_fabricate_the_score():
    assert not hasattr(ev, "test_matrix_score")
    assert "pytest_totals" not in inspect.signature(ev.build_report).parameters
    assert "tests" not in inspect.signature(ev.scenario_score).parameters

    with pytest.raises(ValueError, match="exactly one result per scenario"):
        ev.scenario_score(_results()[:-1])

    with pytest.raises((TypeError, ValueError)):
        ev.scenario_score({"passed": 999, "total": 1000})

    marker = ev.build_report(
        BASELINE,
        ev.load_baseline(BASELINE),
        _results(T01="failed"),
        ["pytest -q"],
        host={"totals": {"passed": 999}},
    )
    assert marker["post"]["score"]["passed"] == 19
    assert marker["post"]["score"]["failed"] == 1
