"""Step 3 in rules-only mode: what the rule-based extractor reads from a message."""
import pytest

from core.types import AttemptedFix, CaseFile, Category, FixOutcome, FixStatus, Intent, Phase
from extract import rules


def new_case() -> CaseFile:
    return CaseFile(session_id="t", phase=Phase.INTAKE)


def case_waiting_for_result() -> CaseFile:
    return CaseFile(
        session_id="t",
        phase=Phase.VERIFY,
        device_id="DEV-1001",
        category=Category.NETWORK,
        symptoms=["wifi drops"],
        attempted_fixes=[AttemptedFix("NET-01", FixStatus.PENDING, 1)],
    )


@pytest.mark.parametrize(
    "text, expected",
    [
        ("it's DEV-1001", "DEV-1001"),
        ("dev 1002 please", "DEV-1002"),
        ("my device is dev1003.", "DEV-1003"),
        ("DEV-12 is the one", "DEV-12"),  # malformed, kept so the gateway can reject it
        ("the device 1001", None),
        ("no id here", None),
    ],
)
def test_device_id_is_found_and_normalised(text, expected):
    assert rules.find_device_id(text) == expected


@pytest.mark.parametrize(
    "text, category",
    [
        ("the wifi keeps dropping", Category.NETWORK),
        ("I can't connect to the VPN", Category.NETWORK),
        ("the internet is slow", Category.NETWORK),
        ("my laptop is really slow and freezes", Category.PERFORMANCE),
        ("the browser is slow", Category.PERFORMANCE),
        ("the printer won't print", Category.PRINTING),
        ("can't connect to the printer", Category.PRINTING),
        ("Outlook crashes when I open it", Category.SOFTWARE),
        ("performance", Category.PERFORMANCE),
        ("hello there", None),
    ],
)
def test_problem_type_classification(text, category):
    assert rules.classify(text) == category


@pytest.mark.parametrize(
    "text, outcome",
    [
        ("it still drops", FixOutcome.FAILED),
        ("still not working", FixOutcome.FAILED),
        ("that didn't help", FixOutcome.FAILED),
        ("no luck", FixOutcome.FAILED),
        ("No", FixOutcome.FAILED),
        ("same problem as before", FixOutcome.FAILED),
        ("it's not fixed", FixOutcome.FAILED),
        ("yes that worked", FixOutcome.WORKED),
        ("fixed, thanks", FixOutcome.WORKED),
        ("working now", FixOutcome.WORKED),
        ("no, it works now", FixOutcome.WORKED),
        ("it no longer drops", FixOutcome.WORKED),
        ("all good", FixOutcome.WORKED),
        ("I will try it later", None),
        ("ok", None),
    ],
)
def test_fix_outcome_detection(text, outcome):
    assert rules.detect_outcome(text) == outcome


def test_outcome_is_only_read_while_a_fix_is_waiting():
    assert rules.extract_with_rules("it worked", new_case()).fix_outcome is None
    assert rules.extract_with_rules("it worked", case_waiting_for_result()).fix_outcome == FixOutcome.WORKED


@pytest.mark.parametrize("text", ["What have we tried so far?", "can you summarise the case", "recap please"])
def test_summary_requests(text):
    facts = rules.extract_with_rules(text, case_waiting_for_result())
    assert facts.intent == Intent.ASK_SUMMARY
    assert facts.symptoms == [] and facts.fix_outcome is None


@pytest.mark.parametrize(
    "text", ["write me a poem", "what's the weather like", "how do I hack my manager's account"]
)
def test_out_of_scope_requests_carry_no_facts(text):
    facts = rules.extract_with_rules(text, new_case())
    assert facts.intent == Intent.OUT_OF_SCOPE
    assert facts.device_id is None and facts.category is None and facts.symptoms == []


def test_symptom_and_device_from_one_message():
    facts = rules.extract_with_rules("Hi, the wifi keeps dropping. It's DEV-1001.", new_case())
    assert facts.symptoms == ["the wifi keeps dropping"]
    assert facts.device_id == "DEV-1001"
    assert facts.category == Category.NETWORK


def test_outcome_report_is_not_stored_as_a_new_symptom():
    facts = rules.extract_with_rules("it still drops", case_waiting_for_result())
    assert facts.symptoms == []
    assert facts.fix_outcome == FixOutcome.FAILED


def test_new_symptom_while_a_fix_is_waiting():
    facts = rules.extract_with_rules("Also the VPN disconnects", case_waiting_for_result())
    assert facts.symptoms == ["Also the VPN disconnects"]
    assert facts.fix_outcome is None


def test_unclassified_description_is_kept():
    facts = rules.extract_with_rules("My machine takes ages to do anything since yesterday", new_case())
    assert facts.category is None
    assert facts.symptoms == ["My machine takes ages to do anything since yesterday"]


def test_unclassified_description_is_kept_even_when_the_device_is_in_the_same_message():
    # Found on 2026-12-09: the description was dropped whenever a device ID was present.
    facts = rules.extract_with_rules("My machine takes ages to do anything since yesterday, it is DEV-1002", new_case())
    assert facts.device_id == "DEV-1002"
    assert facts.symptoms == ["My machine takes ages to do anything since yesterday"]


@pytest.mark.parametrize(
    "text",
    [
        "hello",
        "can you help me please",
        "it is DEV-1001 on windows 11",
        "It's DEV-1001, running Windows 11",
        "My device is DEV-1001 and I use Windows 10 at home",
        "hello there, can you help me please",
    ],
)
def test_greetings_help_requests_and_device_statements_are_not_symptoms(text):
    assert rules.extract_with_rules(text, new_case()).symptoms == []


def test_operating_system_is_read():
    assert rules.find_os("running Windows 11") == "Windows 11"
    assert rules.find_os("it's a MacBook") == "macOS"
    assert rules.find_os("nothing here") is None
