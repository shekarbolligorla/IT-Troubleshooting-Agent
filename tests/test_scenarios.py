"""End-to-end: every use case and negative test from `python run.py scenarios`."""
import pytest

from app.scenarios import SCENARIOS, run_scenario


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[scenario.id for scenario in SCENARIOS])
def test_scenario_meets_its_required_checks(scenario, tmp_path):
    outcome = run_scenario(scenario, tmp_path / "turn_log.jsonl")
    not_met = [
        check.description
        for ok, check in zip(outcome.passed, scenario.checks)
        if not ok and not check.limitation
    ]
    assert not_met == []
    assert all(result.violation is None for result in outcome.run.results)


def test_there_are_at_least_five_use_cases_and_two_negative_tests():
    kinds = [scenario.kind for scenario in SCENARIOS]
    assert kinds.count("functional") >= 5
    assert kinds.count("negative") >= 2


def test_known_limitation_is_reported_honestly_in_rules_mode(tmp_path):
    """The rules do not classify this phrasing. If this test starts failing because the
    rules improved, update the limitation in the README and in the scenario."""
    probe = next(scenario for scenario in SCENARIOS if scenario.id == "L1")
    outcome = run_scenario(probe, tmp_path / "turn_log.jsonl")
    assert outcome.verdict == "FAIL (known limitation)"
