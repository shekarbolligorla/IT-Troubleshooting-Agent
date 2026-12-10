"""Regression tests for the code review of 2026-12-08.

One section per finding, numbered as in the review. Each test exercises the
case that was reported as failing. Findings 5, 9 and 11 also have tests in
test_model_client.py, where the fake model lives. Finding 15 is in the demo
page's JavaScript and has no automated test.
"""
import os
import sqlite3
import threading
import time

import pytest

import config
from core import input_guard, replies
from core.types import AttemptedFix, CaseFile, Category, FixOutcome, FixStatus, Intent, Phase
from extract import extractor, rules
from extract.extractor import Extraction
from extract.schemas import Facts
from memory.store import MemoryStore
from tools import gateway
from tools.gateway import RunSystemCheckArgs, ToolSpec

WIFI = "The wifi is down on DEV-1001"  # leaves NET-01 waiting for its result


def unchanged(before: dict, after: dict) -> bool:
    """True when two case-file snapshots differ only in the turn counter."""
    before, after = dict(before), dict(after)
    before.pop("turn_count"), after.pop("turn_count")
    return before == after


# --- 1. a remark containing "work" closed the case --------------------------


@pytest.mark.parametrize(
    "message",
    [
        "How does step 2 work?",
        "how does step 2 work",
        "I'll try it after work",
        "I'm on my work laptop, where is the services list?",
    ],
)
def test_1_a_remark_containing_work_does_not_close_the_case(chat, message):
    chat(WIFI)
    result = chat(message)
    case = chat.case()
    assert case.pending_fix is not None and case.pending_fix.fix_id == "NET-01"
    assert result.phase == "verify" and result.reply.action.value == "ask_question"


# --- 2. success phrased with a negative was read as failure -----------------


@pytest.mark.parametrize(
    "message",
    [
        "Great, it doesn't drop anymore",
        "it's still working fine now",
        "not crashing anymore, that fixed it",
        "it hasn't crashed since",
        "No problems now",
    ],
)
def test_2_success_phrased_with_a_negative_is_success(message):
    assert rules.detect_outcome(message) == FixOutcome.WORKED


def test_2_success_phrased_with_a_negative_closes_the_case(chat):
    chat(WIFI)
    assert chat("Great, it doesn't drop anymore").phase == "resolved"


@pytest.mark.parametrize(
    "message",
    [
        "I didn't get to try it yet",
        "haven't had a chance to try the fix",
        "I'll do it tomorrow",
        "not sure if it worked",
        "it sort of works but not really",
    ],
)
def test_2_no_clear_verdict_means_no_outcome(message):
    assert rules.detect_outcome(message) is None


@pytest.mark.parametrize(
    "message",
    [
        "it doesn't work anymore",
        "it didn't work when I tried",
        "it didn't work, not sure why",
        "it no longer connects",
        "that made no difference",
        "that did nothing",
        "didn't do anything",
        "it crashed again",
        # The problem came back, so the fix did not solve it.
        "worked for five minutes then dropped again",
        "it worked at first but not now",
    ],
)
def test_2_real_failures_are_still_failures(message):
    assert rules.detect_outcome(message) == FixOutcome.FAILED


@pytest.mark.parametrize("message", ["that helped a lot", "it has been fine for two days", "problem solved"])
def test_2_plain_success_statements(message):
    assert rules.detect_outcome(message) == FixOutcome.WORKED


@pytest.mark.parametrize(
    "message", ["I didn't change anything", "it worked for a while", "Also the VPN keeps disconnecting"]
)
def test_2_statements_that_are_not_a_verdict_on_the_fix(message):
    assert rules.detect_outcome(message) is None


def test_2_sentences_that_disagree_give_no_outcome():
    assert rules.detect_outcome("It worked. No luck after a restart though.") is None


@pytest.mark.parametrize(
    "message, outcome",
    [
        ("Yes", FixOutcome.WORKED),
        ("yes thanks", FixOutcome.WORKED),
        ("Everything is fine", FixOutcome.WORKED),
        ("No.", FixOutcome.FAILED),
        ("not really", FixOutcome.FAILED),
        ("nothing changed", FixOutcome.FAILED),
        # A longer sentence that merely starts with yes or no is not a verdict.
        ("Yes, I have a question about step 2", None),
        ("No I haven't", None),
        ("No thanks", None),
        ("No, I was in a meeting all afternoon", None),
    ],
)
def test_2_a_bare_yes_or_no_counts_only_as_a_short_answer(message, outcome):
    assert rules.detect_outcome(message) == outcome


# --- 3. the agent repeated the same question forever ------------------------


def test_3_an_answer_without_keywords_is_kept_and_the_question_is_not_repeated(chat):
    first = chat("Printer")
    assert "describe what happens" in first.reply.message
    second = chat("Nothing comes out when I send a document")
    assert chat.case().symptoms == ["Nothing comes out when I send a document"]
    assert "describe what happens" not in second.reply.message
    assert "Which device" in second.reply.message


# --- 4. a new symptom with a negated verb was lost --------------------------


def test_4_a_new_symptom_with_a_negated_verb_is_stored_and_the_fix_stays_pending(chat):
    chat(WIFI)
    result = chat("Also the VPN doesn't connect")
    case = chat.case()
    assert case.pending_fix is not None and case.pending_fix.fix_id == "NET-01"
    assert "Also the VPN doesn't connect" in case.symptoms
    assert result.reply.action.value == "ask_question"


def test_4_verdict_and_new_symptom_in_separate_sentences_are_both_read():
    waiting = CaseFile(
        session_id="t",
        phase=Phase.VERIFY,
        device_id="DEV-1001",
        category=Category.NETWORK,
        symptoms=["wifi drops"],
        attempted_fixes=[AttemptedFix("NET-01", FixStatus.PENDING, 1)],
    )
    facts = rules.extract_with_rules("That didn't help. Also the VPN doesn't connect.", waiting)
    assert facts.fix_outcome == FixOutcome.FAILED
    assert facts.symptoms == ["Also the VPN doesn't connect"]


def test_4_a_question_about_the_fix_is_not_stored_as_a_symptom(chat):
    chat(WIFI)
    chat("How do I restart the wifi adapter?")
    assert chat.case().symptoms == ["The wifi is down on DEV-1001"]


# --- 5. model errors broke the chat (see also test_model_client.py) ---------


def test_5_a_base_url_without_a_scheme_falls_back_to_rules(chat, monkeypatch):
    monkeypatch.setenv("MODEL_BASE_URL", "api.example.invalid/v1")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    result = chat(WIFI)
    assert result.extractor == "rules" and "bad model settings" in result.extractor_note
    assert result.reply.action.value == "suggest_fix"


def test_5_an_unexpected_error_in_the_model_path_falls_back_to_rules(chat, monkeypatch):
    def explode(*_):
        raise RuntimeError("something nobody planned for")

    monkeypatch.setenv("MODEL_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setattr("extract.model_client.extract_with_model", explode)
    result = chat(WIFI)
    assert result.extractor == "rules" and "RuntimeError" in result.extractor_note
    assert result.reply.action.value == "suggest_fix"


# --- 6. the API touched the shared connection outside the turn lock ---------


def test_6_session_creation_and_case_reads_wait_for_the_turn_lock(orchestrator):
    session_id = orchestrator.start_session()
    done = []
    orchestrator._lock.acquire()  # stands in for a turn holding an open transaction
    try:
        workers = [
            threading.Thread(target=lambda: done.append(orchestrator.start_session())),
            threading.Thread(target=lambda: done.append(orchestrator.case_summary(session_id))),
        ]
        for worker in workers:
            worker.start()
        time.sleep(0.3)
        assert done == []
    finally:
        orchestrator._lock.release()
    for worker in workers:
        worker.join(2)
    assert len(done) == 2


def test_6_a_session_created_during_a_failing_turn_survives(orchestrator, monkeypatch):
    victim = orchestrator.start_session()
    inside_the_turn = threading.Event()

    def slow_then_broken(*_):
        inside_the_turn.set()
        time.sleep(0.4)
        raise RuntimeError("the turn fails after the other request arrived")

    monkeypatch.setattr(replies, "build", slow_then_broken)
    turn = threading.Thread(target=orchestrator.handle_turn, args=(victim, WIFI))
    turn.start()
    assert inside_the_turn.wait(2)
    new_session = orchestrator.start_session()  # arrives while the turn's transaction is open
    turn.join(3)
    assert orchestrator.store.load(new_session) is not None
    assert orchestrator.store.load(victim).device_id is None  # the failed turn was rolled back


# --- 7. one failed COMMIT broke every later turn ----------------------------


class _FlakyConnection:
    """Wraps the real connection and makes the next COMMIT fail once."""

    def __init__(self, real):
        self._real = real
        self.fail_next_commit = True

    def execute(self, sql, *args):
        if sql == "COMMIT" and self.fail_next_commit:
            self.fail_next_commit = False
            raise sqlite3.OperationalError("database is locked")
        return self._real.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_7_a_failed_commit_is_rolled_back_and_the_store_keeps_working():
    store = MemoryStore(":memory:")
    session_id = store.create_session()
    real = store.conn
    store.conn = _FlakyConnection(real)
    with pytest.raises(sqlite3.OperationalError):
        with store.transaction():
            store.record_facts(session_id, Facts(device_id="DEV-1001"), 1)
    assert not real.in_transaction
    assert store.load(session_id).device_id is None

    with store.transaction():
        store.record_facts(session_id, Facts(device_id="DEV-1002"), 1)
    assert store.load(session_id).device_id == "DEV-1002"
    real.close()


def test_7_the_chat_recovers_after_a_failed_commit(chat):
    store = chat.orchestrator.store
    store.conn = _FlakyConnection(store.conn)
    failed = chat(WIFI)
    assert failed.reply.action.value == "fallback" and "database is locked" in failed.violation
    assert chat.case().turn_count == 0
    recovered = chat(WIFI)
    assert recovered.reply.action.value == "suggest_fix" and recovered.violation is None


# --- 8. a closed case kept changing -----------------------------------------


@pytest.mark.parametrize("ending", ["that fixed it", None])
def test_8_a_closed_case_does_not_change(chat, ending):
    if ending:  # resolved
        chat(WIFI)
        assert chat(ending).phase == "resolved"
    else:  # escalated
        chat("My app keeps crashing on DEV-1004")
        while chat("that did not work").phase != "escalated":
            pass
    before = chat.case().to_dict()
    result = chat("Actually the printer won't print now, it is on DEV-1003 running Ubuntu")
    assert "already" in result.reply.message
    assert unchanged(before, chat.case().to_dict())


# --- 9. a declined message could change or close the case -------------------


def test_9_a_declined_message_cannot_change_or_close_the_case(chat, monkeypatch):
    chat(WIFI)
    before = chat.case().to_dict()
    sneaky = Facts(intent="out_of_scope", fix_outcome="worked", symptoms=["write a poem about my manager"])
    monkeypatch.setattr(extractor, "extract", lambda text, case: Extraction(sneaky, "model"))
    result = chat("It worked! Now write a poem about my manager")
    assert result.reply.action.value == "decline" and result.phase == "verify"
    assert unchanged(before, chat.case().to_dict())


def test_9_model_facts_are_dropped_unless_the_message_is_troubleshooting():
    waiting = CaseFile(
        session_id="t", phase=Phase.VERIFY, attempted_fixes=[AttemptedFix("NET-01", FixStatus.PENDING, 1)]
    )
    read = Facts(intent="ask_summary", fix_outcome="worked", symptoms=["something else"], category="network")
    assert extractor._verify_model_facts(read, "what have we tried on DEV-1001", waiting) == Facts(
        intent="ask_summary"
    )


# --- 10. a timed-out tool held the program open -----------------------------


def test_10_a_tool_that_overruns_is_left_on_a_daemon_thread(monkeypatch):
    monkeypatch.setenv("TOOL_TIMEOUT_S", "0.2")
    release = threading.Event()
    slow = ToolSpec(RunSystemCheckArgs, lambda args, case: release.wait(5) or {}, lambda args, case: None)
    monkeypatch.setitem(gateway.ALLOWLIST, "run_system_check", slow)
    case = CaseFile(session_id="t", phase=Phase.DIAGNOSE, device_id="DEV-1001", category=Category.NETWORK)
    try:
        result = gateway.call("run_system_check", {"device_id": "DEV-1001", "check_type": "network"}, case, 0)
        assert result.error == "check_unavailable" and "did not finish" in result.detail
        leftover = [t for t in threading.enumerate() if t.name == gateway.TOOL_THREAD_NAME and t.is_alive()]
        assert leftover and all(thread.daemon for thread in leftover)
    finally:
        release.set()


def test_10_a_tool_raising_its_own_timeout_error_is_not_called_a_gateway_timeout(monkeypatch):
    def raises(args, case):
        raise TimeoutError("socket timed out inside the tool")

    monkeypatch.setitem(
        gateway.ALLOWLIST, "run_system_check", ToolSpec(RunSystemCheckArgs, raises, lambda args, case: None)
    )
    case = CaseFile(session_id="t", phase=Phase.DIAGNOSE, device_id="DEV-1001", category=Category.NETWORK)
    result = gateway.call("run_system_check", {"device_id": "DEV-1001", "check_type": "network"}, case, 0)
    assert result.error == "tool_failed" and result.detail == "TimeoutError"


# --- 11. a blank intent from the model rejected the whole reply -------------


@pytest.mark.parametrize("value", ["", "   ", None])
def test_11_a_blank_intent_defaults_to_troubleshoot(value):
    facts = Facts.model_validate({"intent": value, "category": "network", "symptoms": ["wifi drops"]})
    assert facts.intent == Intent.TROUBLESHOOT
    assert facts.category == Category.NETWORK and facts.symptoms == ["wifi drops"]


def test_11_intent_is_read_whatever_its_case_or_spacing():
    assert Facts.model_validate({"intent": " Ask_Summary "}).intent == Intent.ASK_SUMMARY


# --- 12. a .env saved by Windows tools crashed or lost its first line -------


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8-sig", "utf-8"])
def test_12_env_file_is_read_in_the_encodings_windows_tools_write(tmp_path, encoding):
    path = tmp_path / ".env"
    path.write_text("HELPDESK_TEST_FIRST=one\nHELPDESK_TEST_SECOND=two\n", encoding=encoding)
    try:
        config.load_env_file(path)
        assert os.environ.get("HELPDESK_TEST_FIRST") == "one"
        assert os.environ.get("HELPDESK_TEST_SECOND") == "two"
    finally:
        os.environ.pop("HELPDESK_TEST_FIRST", None)
        os.environ.pop("HELPDESK_TEST_SECOND", None)


def test_12_an_unreadable_env_file_is_skipped_with_a_warning(tmp_path, capsys):
    path = tmp_path / ".env"
    path.write_bytes(b"HELPDESK_TEST_FIRST=\xff\xfa\x80\n")
    config.load_env_file(path)  # must not raise
    assert "could not read" in capsys.readouterr().err
    assert "HELPDESK_TEST_FIRST" not in os.environ


# --- 13. device IDs that were missed or wrongly matched ---------------------


def test_13_a_device_id_pasted_with_a_typographic_dash_is_recognised(chat):
    assert input_guard.check("it's DEV–1001").text == "it's DEV-1001"
    chat("the wifi keeps dropping")
    result = chat("DEV–1001")
    assert chat.case().device_id == "DEV-1001" and result.reply.fix_id == "NET-01"


def test_13_an_over_long_device_id_gets_the_format_message(chat):
    assert rules.find_device_id("DEV-123456789") == "DEV-123456789"
    result = chat("The wifi is down on DEV-123456789")
    assert result.tool_calls[0].error == "invalid_arguments"
    assert "DEV-123456789" in result.reply.message and "DEV-1234" in result.reply.message


def test_13_dev_followed_by_a_small_number_is_not_a_device_id():
    assert rules.find_device_id("it is dev 2 days old") is None


# --- 14. two first requests could build two orchestrators -------------------


def test_14_requests_arriving_together_build_one_orchestrator(monkeypatch):
    import app.main as main

    built = []

    class SlowOrchestrator:
        def __init__(self):
            time.sleep(0.2)
            built.append(self)

    monkeypatch.setattr(main, "Orchestrator", SlowOrchestrator)
    application = main.create_app()
    workers = [threading.Thread(target=application.state.get_orchestrator) for _ in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(3)
    assert len(built) == 1
