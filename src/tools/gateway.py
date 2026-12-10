"""Tool gateway (L4): the only way a tool can run.

Checks, in order:
  1. the tool name is on the allowlist
  2. the arguments parse against the tool's schema
  3. the current case allows the tool
  4. the turn has not used up its tool calls
  5. the call finishes within the timeout
The caller (the orchestrator) logs every result to the tool_calls table.
A failure is returned as a structured ToolResult and is never raised.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Type

from pydantic import BaseModel, ConfigDict, Field, ValidationError

import config
from core.types import CaseFile, Category, CheckType, TERMINAL_PHASES
from tools import fix_catalog, system_check
from tools.system_check import ToolError


TOOL_THREAD_NAME = "tool-call"


class RunSystemCheckArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The descriptions are part of the tool card a model reads (tools/cards.py).
    device_id: str = Field(pattern=r"^DEV-\d{4}$", description="The device in this case, in the form DEV-1234.")
    check_type: CheckType = Field(
        description=(
            "network: Wi-Fi signal and packet loss. dns: name lookups for websites. disk: free space. "
            "memory_cpu: memory and processor load. service: background services such as the print "
            "spooler or the application updater."
        )
    )


class GetCandidateFixesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Category = Field(description="The problem type in this case.")


class ToolResult(BaseModel):
    tool: str
    args: Dict[str, Any]
    ok: bool
    data: Any = None
    error: Optional[str] = None
    detail: Optional[str] = None
    duration_ms: int = 0


def is_device_error(result: ToolResult) -> bool:
    """True when a system check was refused because the device ID itself is wrong."""
    if result.tool != "run_system_check" or result.ok:
        return False
    if result.error == "unknown_device":
        return True
    return result.error == "invalid_arguments" and (result.detail or "").startswith("device_id")


def _run_system_check(args: RunSystemCheckArgs, case: CaseFile) -> Any:
    """Run the synthetic system check using already-validated arguments."""
    return system_check.run_system_check(args.device_id, args.check_type.value)


def _get_candidate_fixes(args: GetCandidateFixesArgs, case: CaseFile) -> Any:
    """Return eligible fixes ranked using this case's checks and device history."""
    # The exclusion list, the findings and the device's earlier cases come
    # from memory, not from the caller, so a tried fix can never be offered
    # again by mistake.
    history = {past.fix_id: (past.status.value, past.date) for past in case.device_history}
    return fix_catalog.get_candidate_fixes(
        args.category.value, exclude=case.tried_fix_ids(), findings=case.findings(), history=history
    )


def _check_allowed_now(args: RunSystemCheckArgs, case: CaseFile) -> Optional[str]:
    """Explain why a system check is not valid for the current case, if any."""
    if case.phase in TERMINAL_PHASES:
        return "the case is closed"
    if not case.device_id or case.category is None:
        return "a system check needs a known device and problem type"
    if args.device_id != case.device_id:
        return "a system check may only target the device in this case"
    return None


def _fixes_allowed_now(args: GetCandidateFixesArgs, case: CaseFile) -> Optional[str]:
    """Explain why a fix lookup is not valid for the current case, if any."""
    if case.phase in TERMINAL_PHASES:
        return "the case is closed"
    if case.category is None or args.category != case.category:
        return "fixes may only be looked up for the problem type in this case"
    return None


@dataclass(frozen=True)
class ToolSpec:
    args_model: Type[BaseModel]
    func: Callable[[Any, CaseFile], Any]
    allowed_now: Callable[[Any, CaseFile], Optional[str]]


ALLOWLIST: Dict[str, ToolSpec] = {
    "run_system_check": ToolSpec(RunSystemCheckArgs, _run_system_check, _check_allowed_now),
    "get_candidate_fixes": ToolSpec(GetCandidateFixesArgs, _get_candidate_fixes, _fixes_allowed_now),
}


class _ToolTimedOut(Exception):
    """The tool was still running when the timeout expired."""


def _run_with_timeout(func: Callable[[Any, CaseFile], Any], args: Any, case: CaseFile, timeout: float) -> Any:
    """Run a tool in a daemon thread and wait at most `timeout` seconds.

    Python cannot stop a running thread, so a tool that overruns is abandoned
    rather than cancelled. It runs in a daemon thread, which means it can
    never keep the program from exiting. An exception raised by the tool
    itself (including its own TimeoutError) is re-raised here unchanged, so
    it is not mistaken for the gateway's timeout.
    """
    outcome: Dict[str, Any] = {}

    def target() -> None:
        """Run the tool in the worker thread and capture its result or exception."""
        try:
            outcome["value"] = func(args, case)
        except BaseException as exc:  # handed to the caller below
            outcome["error"] = exc

    worker = threading.Thread(target=target, name=TOOL_THREAD_NAME, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise _ToolTimedOut()
    error = outcome.get("error")
    if isinstance(error, Exception):
        raise error
    if error is not None or "value" not in outcome:  # the tool tried to exit, or ended with no result
        raise RuntimeError("the tool stopped without returning a result")
    return outcome["value"]


def _first_error(exc: ValidationError) -> str:
    """Format the first argument-validation failure as a concise field message."""
    first = exc.errors()[0]
    field = ".".join(str(part) for part in first.get("loc", ())) or "arguments"
    return f"{field}: {first.get('msg', 'invalid value')}"


def call(name: str, args: Dict[str, Any], case: CaseFile, calls_this_turn: int) -> ToolResult:
    """Validate, authorize, time and execute a tool call; return structured failures."""
    started = time.perf_counter()

    def finish(ok: bool, data: Any = None, error: Optional[str] = None, detail: Optional[str] = None) -> ToolResult:
        """Create a result for this call and include its elapsed time."""
        return ToolResult(
            tool=name,
            args=dict(args),
            ok=ok,
            data=data,
            error=error,
            detail=detail,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    spec = ALLOWLIST.get(name)
    if spec is None:
        return finish(False, error="tool_not_allowed", detail=f"'{name}' is not on the allowlist")

    try:
        parsed = spec.args_model.model_validate(args)
    except ValidationError as exc:
        return finish(False, error="invalid_arguments", detail=_first_error(exc))

    reason = spec.allowed_now(parsed, case)
    if reason:
        return finish(False, error="not_allowed_now", detail=reason)

    if calls_this_turn >= config.MAX_TOOL_CALLS_PER_TURN:
        return finish(
            False,
            error="tool_limit_reached",
            detail=f"a turn may make at most {config.MAX_TOOL_CALLS_PER_TURN} tool calls",
        )

    timeout = config.tool_timeout_s()
    try:
        data = _run_with_timeout(spec.func, parsed, case, timeout)
    except _ToolTimedOut:
        return finish(False, error="check_unavailable", detail=f"the tool did not finish within {timeout:g} s")
    except ToolError as exc:
        return finish(False, error=exc.code, detail=exc.detail)
    except Exception as exc:  # a bug in a tool must not crash the turn
        return finish(False, error="tool_failed", detail=type(exc).__name__)
    return finish(True, data=data)
