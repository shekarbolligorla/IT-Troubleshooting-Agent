"""L4 tools: the gateway, the mock system check and the fix catalogue."""
import time

import pytest

from core.types import AttemptedFix, CaseFile, Category, CheckRecord, FixStatus, Phase
from tools import gateway
from tools.gateway import RunSystemCheckArgs, ToolSpec


def make_case(**overrides) -> CaseFile:
    values = dict(
        session_id="t", phase=Phase.DIAGNOSE, device_id="DEV-1001", category=Category.NETWORK, symptoms=["wifi drops"]
    )
    values.update(overrides)
    return CaseFile(**values)


def check(args, case=None, calls=0):
    return gateway.call("run_system_check", args, case or make_case(), calls)


def test_system_check_returns_the_synthetic_reading():
    result = check({"device_id": "DEV-1001", "check_type": "dns"})
    assert result.ok and result.error is None
    assert result.data["status"] == "fail" and result.data["device_id"] == "DEV-1001"


def test_same_input_gives_the_same_reading():
    args = {"device_id": "DEV-1002", "check_type": "memory_cpu"}
    assert check(args, make_case(device_id="DEV-1002")).data == check(args, make_case(device_id="DEV-1002")).data


def test_tool_outside_the_allowlist_is_refused():
    result = gateway.call("delete_files", {"path": "C:/"}, make_case(), 0)
    assert not result.ok and result.error == "tool_not_allowed"


@pytest.mark.parametrize(
    "args",
    [
        {"device_id": "DEV-12", "check_type": "dns"},
        {"device_id": "dev-1001", "check_type": "dns"},
        {"device_id": "DEV-1001", "check_type": "battery"},
        {"device_id": "DEV-1001"},
        {"device_id": "DEV-1001", "check_type": "dns", "as_admin": True},
    ],
)
def test_arguments_that_fail_the_schema_never_reach_the_tool(args, monkeypatch):
    def must_not_run(*_):
        raise AssertionError("the tool ran with invalid arguments")

    spec = gateway.ALLOWLIST["run_system_check"]
    monkeypatch.setitem(gateway.ALLOWLIST, "run_system_check", ToolSpec(spec.args_model, must_not_run, spec.allowed_now))
    result = check(args, make_case(device_id=args.get("device_id")))
    assert not result.ok and result.error == "invalid_arguments"
    assert result.detail


def test_unknown_device_is_a_structured_error():
    result = check({"device_id": "DEV-9999", "check_type": "network"}, make_case(device_id="DEV-9999"))
    assert not result.ok and result.error == "unknown_device"


def test_offline_device_reports_check_unavailable():
    result = check({"device_id": "DEV-1005", "check_type": "network"}, make_case(device_id="DEV-1005"))
    assert not result.ok and result.error == "check_unavailable"


def test_no_system_check_before_a_device_is_known():
    result = check({"device_id": "DEV-1001", "check_type": "network"}, make_case(device_id=None))
    assert not result.ok and result.error == "not_allowed_now"


def test_system_check_may_only_target_the_case_device():
    result = check({"device_id": "DEV-1002", "check_type": "network"}, make_case(device_id="DEV-1001"))
    assert not result.ok and result.error == "not_allowed_now"


def test_no_tool_runs_on_a_closed_case():
    result = check({"device_id": "DEV-1001", "check_type": "network"}, make_case(phase=Phase.RESOLVED))
    assert not result.ok and result.error == "not_allowed_now"


def test_third_tool_call_in_a_turn_is_refused():
    result = check({"device_id": "DEV-1001", "check_type": "network"}, calls=2)
    assert not result.ok and result.error == "tool_limit_reached"


def test_slow_tool_is_cut_off_by_the_timeout(monkeypatch):
    monkeypatch.setenv("TOOL_TIMEOUT_S", "0.2")
    slow = ToolSpec(RunSystemCheckArgs, lambda args, case: time.sleep(1.0) or {}, lambda args, case: None)
    monkeypatch.setitem(gateway.ALLOWLIST, "run_system_check", slow)
    started = time.perf_counter()
    result = check({"device_id": "DEV-1001", "check_type": "network"})
    assert time.perf_counter() - started < 0.9
    assert not result.ok and result.error == "check_unavailable"
    assert "did not finish" in result.detail


def test_a_bug_inside_a_tool_is_contained(monkeypatch):
    def broken(args, case):
        raise ValueError("boom")

    monkeypatch.setitem(
        gateway.ALLOWLIST, "run_system_check", ToolSpec(RunSystemCheckArgs, broken, lambda args, case: None)
    )
    result = check({"device_id": "DEV-1001", "check_type": "network"})
    assert not result.ok and result.error == "tool_failed"


def test_candidate_fixes_leave_out_everything_already_tried():
    case = make_case(
        phase=Phase.SUGGEST,
        attempted_fixes=[AttemptedFix("NET-01", FixStatus.FAILED, 1, 2), AttemptedFix("NET-02", FixStatus.PENDING, 2)],
    )
    result = gateway.call("get_candidate_fixes", {"category": "network"}, case, 0)
    assert result.ok
    assert [fix["fix_id"] for fix in result.data] == ["NET-03", "NET-04"]


def test_candidate_fixes_are_ordered_by_check_findings():
    dns_failed = CheckRecord("dns", "DEV-1001", True, None, {"status": "fail"}, 1)
    network_ok = CheckRecord("network", "DEV-1001", True, None, {"status": "ok"}, 1)
    case = make_case(phase=Phase.SUGGEST, checks=[dns_failed, network_ok])
    result = gateway.call("get_candidate_fixes", {"category": "network"}, case, 0)
    assert [fix["fix_id"] for fix in result.data] == ["NET-02", "NET-04", "NET-01", "NET-03"]
    assert result.data[0]["basis"] == "the dns check failed"


def test_fix_lookup_is_limited_to_the_case_problem_type():
    result = gateway.call("get_candidate_fixes", {"category": "printing"}, make_case(phase=Phase.SUGGEST), 0)
    assert not result.ok and result.error == "not_allowed_now"


def test_every_catalogue_fix_has_an_id_title_and_steps():
    from tools import fix_catalog

    ids = [fix["fix_id"] for fix in fix_catalog._fixes()]
    assert len(ids) == len(set(ids))
    for fix in fix_catalog._fixes():
        assert fix["title"] and fix["steps"] and fix["category"] in {c.value for c in Category}
