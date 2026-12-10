"""Reply builder: fills a fixed template for the chosen action.

Every word the user sees comes from here, from the fix catalogue or from the
case file. Plain ASCII only, so replies print correctly in any terminal.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

import config
from core.policy import Action, current_phase, missing_slots
from core.types import ActionKind, CaseFile, FixStatus, Reply
from tools import fix_catalog
from tools.gateway import ToolResult

GREETING = (
    "Hello, I'm the IT troubleshooting assistant. Tell me what is going wrong and which device it is on "
    "(the device ID looks like DEV-1234)."
)

QUESTIONS = {
    "problem": (
        "What is going wrong? For example: the Wi-Fi keeps dropping, the laptop is very slow, "
        "the printer won't print, or an application crashes."
    ),
    "category": "Is this mainly a network, performance, printing or software problem?",
    "symptom": "Can you describe what happens, and when it started?",
    "device": "Which device is this on? Please give its ID in the form DEV-1234.",
}

FALLBACK_MESSAGE = (
    "Sorry, something went wrong on my side and I could not finish that step. "
    "Please send your last message again."
)


@dataclass
class TurnContext:
    changes: Dict[str, Any] = field(default_factory=dict)  # what step 4 recorded this turn
    tool_results: List[ToolResult] = field(default_factory=list)
    first_time: bool = True  # False when the case was already closed before this turn


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _title(fix_id: str) -> str:
    fix = fix_catalog.get_fix(fix_id)
    return fix["title"] if fix else fix_id


def _show(value: Any) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return "n/a" if value is None else str(value)


def describe_check(data: Dict[str, Any]) -> str:
    """One line for a check result, e.g. 'dns check on DEV-1001: FAIL (lookup ok no)'."""
    status = str(data.get("status", "unknown")).upper()
    details = [
        f"{key.replace('_', ' ')} {_show(value)}"
        for key, value in data.items()
        if key not in ("device_id", "os", "check", "status")
    ]
    line = f"{data.get('check')} check on {data.get('device_id')}: {status}"
    return f"{line} ({', '.join(details)})" if details else line


def _case_lines(case: CaseFile) -> List[str]:
    """The case file as short bullet lines. Sizes are capped to keep replies short."""
    device = case.device_id or "not given yet"
    if case.device_id and case.os:
        device += f" ({case.os})"
    lines = [
        f"- Device: {device}",
        f"- Problem type: {case.category.value if case.category else 'not identified yet'}",
    ]
    if case.symptoms:
        shown = case.symptoms[-3:]
        text = "; ".join(_clip(symptom, 90) for symptom in shown)
        earlier = len(case.symptoms) - len(shown)
        lines.append(f"- Symptoms ({len(case.symptoms)}): {text}" + (f" (+{earlier} earlier)" if earlier else ""))
    else:
        lines.append("- Symptoms: none recorded yet")

    checks = []
    for check in case.attempted_checks():
        status = str(check.data.get("status", "unknown")).upper() if check.ok and check.data else "could not run"
        checks.append(f"{check.check_type}: {status}")
    lines.append("- Checks run: " + (", ".join(checks) if checks else "none yet"))

    labels = {
        FixStatus.WORKED: "worked",
        FixStatus.FAILED: "did not work",
        FixStatus.PENDING: "waiting for your result",
    }
    fixes = [f"{fix.fix_id} {_title(fix.fix_id)} - {labels[fix.status]}" for fix in case.attempted_fixes]
    lines.append("- Fixes tried: " + ("; ".join(fixes) if fixes else "none yet"))
    if case.reported_fixes:
        shown = case.reported_fixes[-4:]
        text = "; ".join(_clip(reported.label, 70) for reported in shown)
        earlier = len(case.reported_fixes) - len(shown)
        lines.append("- Already tried before I suggested anything: " + text + (f" (+{earlier} more)" if earlier else ""))
    if case.device_history:
        lines.append("- Earlier cases on this device: " + history_text(case, with_titles=False))
    return lines


HISTORY_WORDS = {FixStatus.WORKED: "worked", FixStatus.FAILED: "did not work"}


def history_text(case: CaseFile, with_titles: bool) -> str:
    """The device's earlier cases (long-term memory), e.g. 'NET-02 worked (2026-12-09)'."""
    shown = case.device_history[-3:]
    items = []
    for past in shown:
        name = f"{past.fix_id} {_title(past.fix_id)}" if with_titles else past.fix_id
        items.append(f"{name} {HISTORY_WORDS[past.status]} ({past.date})")
    earlier = len(case.device_history) - len(shown)
    return "; ".join(items) + (f" (+{earlier} more)" if earlier else "")


def _noted_attempts(ctx: TurnContext) -> str:
    """One sentence acknowledging fixes the user said, in this turn, that they already tried."""
    labels = ctx.changes.get("reported_fixes") or []
    if not labels:
        return ""
    return "Noted that you already tried: " + "; ".join(_clip(label, 70) for label in labels[:3]) + ". I won't suggest that again."


def _ask(action: Action, case: CaseFile, ctx: TurnContext) -> Reply:
    slot = action.slot or "problem"
    if slot == "device_unknown":
        message = (
            f"I can't find {action.detail} in the asset list, so I could not run a system check. "
            "Please check the ID and send it again (it looks like DEV-1234)."
        )
    elif slot == "device_invalid":
        message = (
            f'"{action.detail}" is not a valid device ID. IDs have the form DEV-1234 '
            "(DEV- followed by four digits). Please send it again."
        )
    elif slot == "fix_outcome":
        pending = case.pending_fix
        name = f'"{_title(pending.fix_id)}" ({pending.fix_id})' if pending else "the last fix"
        prefix = "I've added that to the case. " if ctx.changes.get("symptoms") else ""
        message = f"{prefix}Did {name} solve the problem? Please tell me whether it worked or not."
    else:
        prefix = ""
        if ctx.changes.get("device_id") and slot != "device":
            prefix = f"Thanks, I've noted device {ctx.changes['device_id']}. "
        elif ctx.changes.get("symptoms") or ctx.changes.get("category"):
            prefix = "Thanks, I've noted that. "
        message = prefix + QUESTIONS[slot]
    noted = _noted_attempts(ctx)
    if noted:
        message = f"{noted} {message}"
    return Reply(action=ActionKind.ASK_QUESTION, message=message)


def _suggest(action: Action, case: CaseFile, ctx: TurnContext) -> Reply:
    fix = action.fix or {}
    parts: List[str] = []
    outcome = ctx.changes.get("fix_outcome")
    if outcome and outcome["status"] == FixStatus.FAILED.value:
        parts.append(f"Thanks, I've recorded that {outcome['fix_id']} ({_title(outcome['fix_id'])}) did not help.")
    noted = _noted_attempts(ctx)
    if noted:
        parts.append(noted)
    for result in ctx.tool_results:
        if result.tool != "run_system_check":
            continue
        if result.ok:
            parts.append(f"System check result - {describe_check(result.data)}.")
        elif result.error == "check_unavailable":
            parts.append(
                f"I could not run the {result.args.get('check_type')} check because "
                f"{result.args.get('device_id')} did not respond, so this suggestion is based on your description only."
            )
    if case.device_history and not case.attempted_fixes:
        # The first suggestion of the case says what the agent remembers about this device.
        category = case.category.value if case.category else "this problem"
        parts.append(f"Earlier {category} cases on {case.device_id}: {history_text(case, with_titles=True)}.")
    parts.append(f"Suggested fix {fix.get('fix_id')}: {fix.get('title')} (why: {fix.get('basis')}).")
    parts.extend(f"{number}. {step}" for number, step in enumerate(fix.get("steps", []), 1))
    parts.append("Please try it and tell me whether it worked.")
    return Reply(action=ActionKind.SUGGEST_FIX, message="\n".join(parts), fix_id=fix.get("fix_id"))


def _next_step_line(case: CaseFile) -> str:
    pending = case.pending_fix
    if pending is not None:
        return f"Next: tell me whether {pending.fix_id} ({_title(pending.fix_id)}) worked."
    slots = missing_slots(case)
    if slots:
        return "Next: " + QUESTIONS[slots[0]]
    return "Next: send any message and I will continue from here."


def _summarise(case: CaseFile) -> Reply:
    lines = ["Here is what I have on this case so far:"] + _case_lines(case)
    phase = current_phase(case)
    lines.append(f"- Status: {phase.value}")
    if phase.value not in ("resolved", "escalated"):
        lines.append(_next_step_line(case))
    return Reply(action=ActionKind.SUMMARISE_CASE, message="\n".join(lines))


def _close(case: CaseFile, ctx: TurnContext) -> Reply:
    if not ctx.first_time:
        return Reply(
            action=ActionKind.CLOSE,
            message="This case is already closed as resolved. Start a new session if there is another problem.",
        )
    worked = case.fixes_with(FixStatus.WORKED)
    solved_by = f"{worked[-1].fix_id} ({_title(worked[-1].fix_id)})" if worked else "the last fix"
    lines = [f"Good to hear. I've recorded that {solved_by} solved the problem and closed the case.", "Case summary:"]
    lines.extend(_case_lines(case))
    return Reply(action=ActionKind.CLOSE, message="\n".join(lines))


def _escalate(case: CaseFile, ctx: TurnContext) -> Reply:
    if not ctx.first_time:
        return Reply(
            action=ActionKind.ESCALATE,
            message=(
                "This case has already been escalated. Please pass the hand-off summary to your IT service desk, "
                "or start a new session for a different problem."
            ),
        )
    failed = len(case.fixes_with(FixStatus.FAILED))
    if failed >= config.MAX_FAILED_FIXES:
        reason = f"The problem is still there after {failed} fixes"
    else:
        reason = "I have no untried fix left for this problem"
    lines = [f"{reason}, so the case needs a technician.", "Hand-off summary:"]
    lines.extend(_case_lines(case))
    lines.append("Please pass this summary to your IT service desk. No ticket has been created automatically.")
    return Reply(action=ActionKind.ESCALATE, message="\n".join(lines))


def _decline(case: CaseFile) -> Reply:
    message = (
        "I can only help with IT troubleshooting: network, performance, printing and software problems "
        "on a registered device. I can't help with that request."
    )
    if case.turn_count and case.phase.value not in ("resolved", "escalated"):
        message += " We can carry on with your current case whenever you like."
    return Reply(action=ActionKind.DECLINE, message=message)


def fallback() -> Reply:
    return Reply(action=ActionKind.FALLBACK, message=FALLBACK_MESSAGE)


def device_kept_note(case: CaseFile, ctx: TurnContext) -> str:
    """One sentence when the user named a different device from the one this case is about.

    Nothing is said if the kept device was rejected by the system check later
    in the same turn: the device was then forgotten and the reply asks for it.
    """
    kept = ctx.changes.get("device_kept")
    if not kept or case.device_id != kept["kept"]:
        return ""
    return (
        f"This case is about {kept['kept']}, so I have kept that device and not switched to {kept['ignored']}. "
        "One session covers one device: start a new session to troubleshoot another one."
    )


def _build(action: Action, case: CaseFile, ctx: TurnContext) -> Reply:
    if action.kind == ActionKind.ASK_QUESTION:
        return _ask(action, case, ctx)
    if action.kind == ActionKind.SUGGEST_FIX:
        return _suggest(action, case, ctx)
    if action.kind == ActionKind.SUMMARISE_CASE:
        return _summarise(case)
    if action.kind == ActionKind.CLOSE:
        return _close(case, ctx)
    if action.kind == ActionKind.ESCALATE:
        return _escalate(case, ctx)
    if action.kind == ActionKind.DECLINE:
        return _decline(case)
    raise ValueError(f"no reply template for action {action.kind.value}")


def build(action: Action, case: CaseFile, ctx: TurnContext) -> Reply:
    """Step 6a: turn the chosen action into the reply text."""
    reply = _build(action, case, ctx)
    note = device_kept_note(case, ctx)
    if note:
        separator = " " if reply.action == ActionKind.ASK_QUESTION else "\n"
        reply = reply.model_copy(update={"message": f"{note}{separator}{reply.message}"})
    return reply
