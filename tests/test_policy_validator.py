"""L1 to L3: the phase policy and the output validator."""
import pytest

import config
from core import output_validator, policy
from core.types import (
    ActionKind,
    AttemptedFix,
    CaseFile,
    Category,
    CheckRecord,
    CheckType,
    FixStatus,
    Intent,
    Phase,
    Reply,
)


def make_case(**overrides) -> CaseFile:
    values = dict(session_id="t", phase=Phase.INTAKE)
    values.update(overrides)
    return CaseFile(**values)


READY = dict(device_id="DEV-1001", category=Category.NETWORK, symptoms=["wifi drops"])
NETWORK_CHECK = CheckRecord("network", "DEV-1001", True, None, {"status": "warn"}, 1)


def failed(fix_id: str) -> AttemptedFix:
    return AttemptedFix(fix_id, FixStatus.FAILED, 1, 2)


@pytest.mark.parametrize(
    "case, phase",
    [
        (make_case(), Phase.INTAKE),
        (make_case(category=Category.NETWORK, symptoms=["wifi drops"]), Phase.INTAKE),
        (make_case(**READY), Phase.DIAGNOSE),
        (make_case(**READY, checks=[NETWORK_CHECK]), Phase.SUGGEST),
        (
            make_case(**READY, checks=[NETWORK_CHECK], attempted_fixes=[AttemptedFix("NET-01", FixStatus.PENDING, 1)]),
            Phase.VERIFY,
        ),
        (make_case(**READY, attempted_fixes=[AttemptedFix("NET-01", FixStatus.WORKED, 1, 2)]), Phase.RESOLVED),
        (
            make_case(**READY, attempted_fixes=[failed("NET-01"), failed("NET-02"), failed("NET-03")]),
            Phase.ESCALATED,
        ),
        (make_case(phase=Phase.ESCALATED), Phase.ESCALATED),
    ],
)
def test_phase_is_derived_from_the_case_file(case, phase):
    assert policy.current_phase(case) == phase


def test_missing_information_is_asked_for_in_order():
    assert policy.missing_slots(make_case()) == ["problem", "device"]
    assert policy.missing_slots(make_case(symptoms=["something odd"])) == ["category", "device"]
    assert policy.missing_slots(make_case(category=Category.NETWORK)) == ["symptom", "device"]
    assert policy.missing_slots(make_case(**READY)) == []


def test_policy_picks_the_action_for_each_phase():
    assert policy.next_action(make_case(), Intent.TROUBLESHOOT).slot == "problem"
    diagnose = policy.next_action(make_case(**READY), Intent.TROUBLESHOOT)
    assert diagnose.kind == ActionKind.RUN_CHECK and diagnose.check_type == CheckType.NETWORK
    suggest = policy.next_action(make_case(**READY, checks=[NETWORK_CHECK]), Intent.TROUBLESHOOT)
    assert suggest.kind == ActionKind.SUGGEST_FIX
    waiting = make_case(**READY, checks=[NETWORK_CHECK], attempted_fixes=[AttemptedFix("NET-01", FixStatus.PENDING, 1)])
    assert policy.next_action(waiting, Intent.TROUBLESHOOT).slot == "fix_outcome"


def test_second_check_runs_only_after_a_fix_has_failed():
    before = make_case(**READY, checks=[NETWORK_CHECK])
    assert policy.next_check(before) is None
    after = make_case(**READY, checks=[NETWORK_CHECK], attempted_fixes=[failed("NET-01")])
    assert policy.next_check(after) == CheckType.DNS


def test_summary_and_decline_are_available_in_every_phase():
    for phase in Phase:
        assert ActionKind.SUMMARISE_CASE in policy.allowed_actions(phase)
        assert ActionKind.DECLINE in policy.allowed_actions(phase)
    assert policy.next_action(make_case(phase=Phase.RESOLVED), Intent.ASK_SUMMARY).kind == ActionKind.SUMMARISE_CASE
    assert policy.next_action(make_case(**READY), Intent.OUT_OF_SCOPE).kind == ActionKind.DECLINE


# --- output validator -------------------------------------------------------

SUGGEST_CASE = make_case(**READY, checks=[NETWORK_CHECK], attempted_fixes=[failed("NET-01")])


def suggest(fix_id, message="Try this fix."):
    return Reply(action=ActionKind.SUGGEST_FIX, message=message, fix_id=fix_id)


def test_valid_suggestion_passes():
    assert output_validator.validate(suggest("NET-02"), SUGGEST_CASE, Phase.SUGGEST) is None


@pytest.mark.parametrize(
    "reply, phase, fragment",
    [
        (suggest("NET-01"), Phase.SUGGEST, "already tried"),
        (suggest("NOPE-99"), Phase.SUGGEST, "not in the catalogue"),
        (suggest("PRN-01"), Phase.SUGGEST, "does not belong"),
        (suggest(None), Phase.SUGGEST, "needs a fix_id"),
        (suggest("NET-02"), Phase.INTAKE, "not allowed in phase"),
        (Reply(action=ActionKind.CLOSE, message="done"), Phase.SUGGEST, "not allowed in phase"),
        (Reply(action=ActionKind.ASK_QUESTION, message="which?", fix_id="NET-02"), Phase.SUGGEST, "only suggest_fix"),
        (suggest("NET-02", message="   "), Phase.SUGGEST, "empty"),
        (suggest("NET-02", message="x" * (config.MAX_REPLY_CHARS + 1)), Phase.SUGGEST, "longer than"),
    ],
)
def test_validator_names_the_rule_that_was_broken(reply, phase, fragment):
    violation = output_validator.validate(reply, SUGGEST_CASE, phase)
    assert violation is not None and fragment in violation
