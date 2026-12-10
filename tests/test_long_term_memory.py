"""Long-term memory (Session 5, slide 8): what was tried on a device in earlier sessions.

Every test uses one orchestrator, so its sessions share one database, as they
do in the running service.
"""
from memory.store import MemoryStore
from tools import fix_catalog


def new_chat(orchestrator):
    session_id = orchestrator.start_session()

    def send(text):
        return orchestrator.handle_turn(session_id, text)

    send.session_id = session_id
    send.case = lambda: orchestrator.store.load(session_id)
    return send


def solve_wifi_with_net_02(orchestrator):
    """An earlier case on DEV-1001: NET-01 did not work, NET-02 did."""
    earlier = new_chat(orchestrator)
    assert earlier("The wifi keeps dropping on DEV-1001").reply.fix_id == "NET-01"
    assert earlier("That did not help").reply.fix_id == "NET-02"
    assert earlier("That worked").reply.action.value == "close"
    return earlier


def test_a_new_case_recalls_what_worked_on_the_same_device(orchestrator):
    solve_wifi_with_net_02(orchestrator)
    later = new_chat(orchestrator)

    result = later("The wifi is dropping again on DEV-1001")

    assert result.reply.fix_id == "NET-02"  # the fix that worked last time comes first
    assert "it fixed this problem on this device in an earlier case" in result.reply.message
    assert "Earlier network cases on DEV-1001:" in result.reply.message
    assert "NET-01 Restart the Wi-Fi adapter did not work" in result.reply.message
    history = {past.fix_id: past.status.value for past in later.case().device_history}
    assert history == {"NET-01": "failed", "NET-02": "worked"}


def test_a_fix_that_failed_on_the_device_comes_last_but_is_still_offered(orchestrator):
    solve_wifi_with_net_02(orchestrator)  # NET-01 did not help in the earlier case
    later = new_chat(orchestrator)
    assert later("The wifi is dropping again on DEV-1001").reply.fix_id == "NET-02"

    result = later("That did not help this time")

    lookup = result.tool_calls[-1]
    assert lookup.tool == "get_candidate_fixes"
    assert [fix["fix_id"] for fix in lookup.data][-1] == "NET-01"  # offered, but last
    assert result.reply.fix_id != "NET-01"

    ranked = fix_catalog.get_candidate_fixes(
        "network", exclude=["NET-02"], findings={"network": "warn"}, history={"NET-01": ("failed", "2026-12-09")}
    )
    assert [fix["fix_id"] for fix in ranked][-1] == "NET-01"
    assert "did not help on this device" in ranked[-1]["basis"]


def test_memory_is_per_device_and_per_problem_type(orchestrator):
    solve_wifi_with_net_02(orchestrator)

    other_device = new_chat(orchestrator)
    other_device("The wifi keeps dropping on DEV-1002")
    assert other_device.case().device_history == []

    other_problem = new_chat(orchestrator)
    other_problem("Outlook crashes on DEV-1001")
    assert other_problem.case().device_history == []


def test_only_finished_outcomes_are_recalled(orchestrator):
    earlier = new_chat(orchestrator)
    earlier("The wifi keeps dropping on DEV-1001")  # NET-01 suggested, result never given
    later = new_chat(orchestrator)
    later("The wifi keeps dropping on DEV-1001")
    assert later.case().device_history == []  # a pending fix is not an outcome
    assert later.case().attempted_fixes[0].fix_id == "NET-01"


def test_summary_and_hand_off_list_the_earlier_cases(orchestrator):
    solve_wifi_with_net_02(orchestrator)
    later = new_chat(orchestrator)
    later("The wifi is dropping again on DEV-1001")
    summary = later("what have we tried so far?")
    assert "- Earlier cases on this device: NET-01 did not work" in summary.reply.message
    assert "NET-02 worked" in summary.reply.message


def test_the_case_file_shows_device_history_only_when_there_is_some(orchestrator):
    first = new_chat(orchestrator)
    first("The wifi keeps dropping on DEV-1001")
    assert "device_history" not in orchestrator.case_summary(first.session_id)

    solve_wifi_with_net_02(orchestrator)
    later = new_chat(orchestrator)
    later("The wifi is dropping again on DEV-1001")
    shown = orchestrator.case_summary(later.session_id)["device_history"]
    assert [entry["fix_id"] for entry in shown] == ["NET-01", "NET-02"]
    assert set(shown[0]) == {"fix_id", "status", "date", "session_id"}


def test_the_latest_outcome_of_a_fix_counts(tmp_path):
    from core.orchestrator import Orchestrator

    orchestrator = Orchestrator(MemoryStore(":memory:"), turn_log=tmp_path / "log.jsonl")
    solve_wifi_with_net_02(orchestrator)  # NET-02 worked
    second = new_chat(orchestrator)
    assert second("The wifi is dropping again on DEV-1001").reply.fix_id == "NET-02"
    second("No, it did not help this time")  # NET-02 failed now
    third = new_chat(orchestrator)
    third("The wifi keeps dropping on DEV-1001")
    assert third.case().history_outcomes()["NET-02"].status.value == "failed"
    orchestrator.store.close()


def test_the_model_is_told_about_earlier_cases(orchestrator):
    from tools import model_decider

    solve_wifi_with_net_02(orchestrator)
    later = new_chat(orchestrator)
    later("The wifi is dropping again on DEV-1001")
    text = model_decider._situation(later.case(), "it drops again")
    assert "- Earlier cases on this device: NET-01 Restart the Wi-Fi adapter (did not work, " in text
    assert "NET-02 Flush the DNS cache (worked, " in text
