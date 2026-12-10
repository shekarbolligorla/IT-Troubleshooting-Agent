"""P7: "retain previously attempted fixes".

The agent remembers two kinds of attempted fix: the ones it suggested (covered
elsewhere) and the ones the user says they already tried on their own. These
tests cover the second kind, from reading the message to never suggesting it.
"""
import pytest

from core.types import AttemptedFix, CaseFile, Category, FixOutcome, FixStatus, Phase
from extract import rules
from tools import fix_catalog


def new_case() -> CaseFile:
    return CaseFile(session_id="t", phase=Phase.INTAKE)


def waiting_for_net_01() -> CaseFile:
    return CaseFile(
        session_id="t",
        phase=Phase.VERIFY,
        device_id="DEV-1001",
        category=Category.NETWORK,
        symptoms=["wifi drops"],
        attempted_fixes=[AttemptedFix("NET-01", FixStatus.PENDING, 1)],
    )


# --- reading the message ----------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("I already restarted the wifi adapter", ["I already restarted the wifi adapter"]),
        ("Yes, I restarted the router.", ["I restarted the router"]),
        ("We reinstalled the printer yesterday", ["We reinstalled the printer yesterday"]),
        ("I tried to flush the DNS", ["tried to flush the DNS"]),
        ("The wifi drops and I've already restarted the router", ["I've already restarted the router"]),
        # Not statements about an earlier attempt:
        ("I tried that but it still drops", []),
        ("The wifi keeps dropping", []),
        ("Have you tried restarting it?", []),
        ("I restart my laptop every morning", []),
    ],
)
def test_statements_about_fixes_already_tried(text, expected):
    assert rules.tried_statements(text) == expected


def test_what_was_tried_is_not_stored_as_a_symptom():
    facts = rules.extract_with_rules("The wifi keeps dropping and I already restarted the wifi adapter", new_case())
    assert facts.symptoms == ["The wifi keeps dropping"]
    assert facts.tried_before == ["I already restarted the wifi adapter"]


def test_a_message_that_only_says_what_was_tried_has_no_symptom():
    facts = rules.extract_with_rules("I already restarted the router", new_case())
    assert facts.symptoms == [] and facts.tried_before == ["I already restarted the router"]


def test_verdict_on_an_earlier_attempt_is_not_a_verdict_on_the_pending_fix():
    # NET-01 (restart the adapter) is waiting. The user talks about the router.
    facts = rules.extract_with_rules("I already restarted the router and it did not help", waiting_for_net_01())
    assert facts.fix_outcome is None
    assert facts.tried_before == ["I already restarted the router and it did not help"]


def test_verdict_that_names_the_pending_fix_itself_counts():
    facts = rules.extract_with_rules("I restarted the wifi adapter and it did not help", waiting_for_net_01())
    assert facts.fix_outcome == FixOutcome.FAILED


# --- naming the attempt against the catalogue --------------------------------


@pytest.mark.parametrize(
    "statement, category, expected",
    [
        ("I already restarted the wifi adapter", "network", [("NET-01", "NET-01 Restart the Wi-Fi adapter")]),
        ("I flushed the DNS cache", "network", [("NET-02", "NET-02 Flush the DNS cache")]),
        ("I restarted the router", "network", [(None, "Restarted the router or modem")]),
        (
            "I already restarted the wifi adapter and the router",
            "network",
            [("NET-01", "NET-01 Restart the Wi-Fi adapter"), (None, "Restarted the router or modem")],
        ),
        ("we reinstalled the printer", "printing", [("PRN-03", "PRN-03 Remove and re-add the printer")]),
        ("I rebooted my laptop", None, [("PERF-04", "PERF-04 Restart the device")]),
        ("I turned it off and on again", "network", [(None, "I turned it off and on again")]),
    ],
)
def test_attempts_are_named_against_the_catalogue(statement, category, expected):
    assert fix_catalog.describe_attempts(statement, category) == expected


def test_every_catalogue_fix_has_phrases_for_recognising_it():
    assert all(fix.get("tried_patterns") for fix in fix_catalog._fixes())


def test_candidate_fixes_do_not_leak_the_internal_phrases():
    assert all("tried_patterns" not in fix for fix in fix_catalog.get_candidate_fixes("network"))


# --- the whole turn ----------------------------------------------------------


def test_a_fix_the_user_already_tried_is_never_suggested(chat):
    result = chat("The wifi is down on DEV-1001. I already restarted the wifi adapter and the router.")
    case = chat.case()
    assert [(reported.fix_id, reported.label) for reported in case.reported_fixes] == [
        ("NET-01", "NET-01 Restart the Wi-Fi adapter"),
        (None, "Restarted the router or modem"),
    ]
    assert result.reply.fix_id == "NET-03"  # NET-01 would have been first
    assert "Noted that you already tried" in result.reply.message
    candidates = result.tool_calls[-1].data
    assert "NET-01" not in [fix["fix_id"] for fix in candidates]

    # ...and it stays excluded for the rest of the case.
    suggested = [result.reply.fix_id]
    while True:
        result = chat("that did not work")
        if result.reply.fix_id is None:
            break
        suggested.append(result.reply.fix_id)
    assert "NET-01" not in suggested and len(set(suggested)) == len(suggested)


def test_attempts_mentioned_later_are_added_and_shown_in_the_summary(chat):
    chat("The printer won't print on DEV-1003")  # PRN-01 suggested
    chat("Before this I already reinstalled the printer")
    case = chat.case()
    assert [reported.fix_id for reported in case.reported_fixes] == ["PRN-03"]
    assert case.pending_fix.fix_id == "PRN-01"  # still waiting: the message was not about PRN-01
    summary = chat("what have we tried so far?").reply.message
    assert "Already tried before I suggested anything" in summary and "PRN-03" in summary


def test_the_same_attempt_is_stored_once(chat):
    chat("The wifi is down on DEV-1001. I already restarted the router.")
    chat("As I said, I restarted the router")
    assert [reported.label for reported in chat.case().reported_fixes] == ["Restarted the router or modem"]


def test_saying_you_tried_the_agents_own_suggestion_is_not_a_separate_attempt(chat):
    chat("The wifi is down on DEV-1001")  # NET-01 suggested and waiting
    chat("I restarted the wifi adapter and it did not help")
    case = chat.case()
    assert case.reported_fixes == []
    assert case.attempted_fixes[0].fix_id == "NET-01" and case.attempted_fixes[0].status.value == "failed"


def test_escalation_when_the_user_has_already_tried_everything(chat):
    result = chat(
        "The printer won't print on DEV-1003. I already restarted the spooler, "
        "cleared the queue and reinstalled the printer."
    )
    assert result.reply.action.value == "escalate" and result.phase == "escalated"
    assert "no untried fix left" in result.reply.message
    assert "Already tried before I suggested anything" in result.reply.message
