"""The turn loop: order of steps, error handling and what gets saved."""
import json

import pytest

from core import replies
from core.orchestrator import UnknownSessionError
from tools import fix_catalog


def test_unknown_session_is_an_error(orchestrator):
    with pytest.raises(UnknownSessionError):
        orchestrator.handle_turn("missing", "hello")


def test_rejected_input_saves_nothing(chat):
    result = chat("")
    assert result.rejected == "empty" and result.reply.action.value == "reject_input"
    case = chat.case()
    assert case.turn_count == 0 and case.symptoms == [] and case.recent_turns == []


def test_context_is_carried_across_turns(chat):
    assert chat("the wifi keeps dropping").reply.action.value == "ask_question"
    result = chat("DEV-1001")
    assert result.reply.fix_id == "NET-01"
    case = chat.case()
    assert case.symptoms == ["the wifi keeps dropping"] and case.device_id == "DEV-1001"
    assert case.os == "Windows 11"  # filled in from the system check


def test_a_failed_fix_is_never_suggested_again(chat):
    suggested = [chat("My app keeps crashing on DEV-1004").reply.fix_id]
    while True:
        result = chat("that did not work")
        if result.reply.fix_id is None:
            break
        suggested.append(result.reply.fix_id)
    assert len(suggested) == 3 and len(set(suggested)) == 3
    assert result.reply.action.value == "escalate" and result.phase == "escalated"


def test_escalation_when_the_catalogue_runs_out(chat, monkeypatch):
    # Printing has only three fixes, and the failure limit is three, so raise the limit to reach an empty list.
    monkeypatch.setattr("config.MAX_FAILED_FIXES", 10)
    chat("The printer will not print on DEV-1003")
    replies_seen = [chat("no luck") for _ in range(3)]
    last = replies_seen[-1]
    assert last.reply.action.value == "escalate"
    assert "no untried fix left" in last.reply.message
    assert last.tool_calls[-1].tool == "get_candidate_fixes" and last.tool_calls[-1].data == []


def test_summary_request_changes_nothing(chat):
    chat("The wifi is down on DEV-1001")
    before = chat.case().to_dict()
    result = chat("what have we tried so far?")
    after = chat.case().to_dict()
    assert result.reply.action.value == "summarise_case" and not result.tool_calls
    assert "NET-01" in result.reply.message
    before.pop("turn_count"), after.pop("turn_count")
    assert before == after


def test_internal_error_rolls_the_whole_turn_back(chat, monkeypatch):
    def broken(*_):
        raise RuntimeError("template bug")

    monkeypatch.setattr(replies, "build", broken)
    result = chat("The wifi is down on DEV-1001")
    assert result.reply.action.value == "fallback"
    assert result.violation.startswith("internal error")
    case = chat.case()
    assert case.turn_count == 0 and case.device_id is None and case.symptoms == [] and case.checks == []


def test_reply_that_fails_validation_is_replaced_by_the_fallback(chat, monkeypatch):
    bogus = {"fix_id": "NOPE-99", "title": "Not a real fix", "steps": ["do nothing"], "check": None, "basis": "none"}
    monkeypatch.setattr(fix_catalog, "get_candidate_fixes", lambda *args, **kwargs: [bogus])
    result = chat("The wifi is down on DEV-1001")
    assert result.reply.action.value == "fallback"
    assert "not in the catalogue" in result.violation
    case = chat.case()
    assert case.pending_fix is None  # the bad suggestion was never recorded
    assert case.device_id == "DEV-1001" and case.turn_count == 1  # what the user said is kept


def test_a_rules_mode_turn_with_two_tool_calls_answers_within_three_seconds(chat):
    """Measurable success criterion from the README: a turn answers in under 3 seconds without a model."""
    import time

    started = time.perf_counter()
    result = chat("The wifi is down on DEV-1001")
    assert len(result.tool_calls) == 2
    assert time.perf_counter() - started < 3.0


def test_one_log_line_is_written_per_turn(chat):
    chat("")
    chat("The wifi is down on DEV-1001")
    lines = chat.orchestrator.turn_log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    rejected, handled = (json.loads(line) for line in lines)
    assert rejected["rejected"] == "empty" and rejected["turn_no"] is None
    assert handled["action"] == "suggest_fix" and handled["extractor"] == "rules"
    assert [call["tool"] for call in handled["tool_calls"]] == ["run_system_check", "get_candidate_fixes"]
    assert handled["facts"]["device_id"] == "DEV-1001"
