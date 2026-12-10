"""Phase policy: the goal-directed decision logic (L1 to L3).

Pure functions over the case file. The policy decides what the agent does
next; no model is involved in this decision.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional

import config
from core.types import (
    ActionKind,
    CaseFile,
    Category,
    CheckType,
    FixStatus,
    Intent,
    Phase,
    Reply,
    TERMINAL_PHASES,
)


@dataclass
class Action:
    kind: ActionKind
    slot: Optional[str] = None  # which question to ask
    check_type: Optional[CheckType] = None  # which check to run
    fix: Optional[Dict[str, Any]] = None  # the catalogue fix to suggest
    detail: Optional[str] = None  # extra text for the reply, e.g. a rejected device ID


# Which checks belong to which problem type. The first is run before the
# first suggestion; the second is run after a fix has failed.
CHECK_PLAN: Dict[Category, List[CheckType]] = {
    Category.NETWORK: [CheckType.NETWORK, CheckType.DNS],
    Category.PERFORMANCE: [CheckType.MEMORY_CPU, CheckType.DISK],
    Category.PRINTING: [CheckType.SERVICE],
    Category.SOFTWARE: [CheckType.SERVICE, CheckType.DISK],
}

ANY_PHASE: FrozenSet[ActionKind] = frozenset({ActionKind.SUMMARISE_CASE, ActionKind.DECLINE})

PHASE_ACTIONS: Dict[Phase, FrozenSet[ActionKind]] = {
    Phase.INTAKE: frozenset({ActionKind.ASK_QUESTION}),
    Phase.DIAGNOSE: frozenset({ActionKind.ASK_QUESTION, ActionKind.RUN_CHECK}),
    Phase.SUGGEST: frozenset({ActionKind.SUGGEST_FIX, ActionKind.ASK_QUESTION, ActionKind.RUN_CHECK}),
    Phase.VERIFY: frozenset({ActionKind.ASK_QUESTION}),
    Phase.RESOLVED: frozenset({ActionKind.CLOSE}),
    Phase.ESCALATED: frozenset({ActionKind.ESCALATE}),
}


def allowed_actions(phase: Phase) -> FrozenSet[ActionKind]:
    return PHASE_ACTIONS[phase] | ANY_PHASE


def missing_slots(case: CaseFile) -> List[str]:
    """What the agent still needs before it can diagnose, in asking order."""
    slots: List[str] = []
    if case.category is None and not case.symptoms:
        slots.append("problem")
    elif case.category is None:
        slots.append("category")
    elif not case.symptoms:
        slots.append("symptom")
    if not case.device_id:
        slots.append("device")
    return slots


def current_phase(case: CaseFile) -> Phase:
    """Derive the phase from what is in the case file."""
    if case.phase in TERMINAL_PHASES:
        return case.phase
    if case.fixes_with(FixStatus.WORKED):
        return Phase.RESOLVED
    if len(case.fixes_with(FixStatus.FAILED)) >= config.MAX_FAILED_FIXES:
        return Phase.ESCALATED
    if missing_slots(case):
        return Phase.INTAKE
    if case.pending_fix is not None:
        return Phase.VERIFY
    if not case.attempted_checks():
        return Phase.DIAGNOSE
    return Phase.SUGGEST


def next_check(case: CaseFile) -> Optional[CheckType]:
    """The next system check worth running, or None."""
    if case.category is None:
        return None
    attempted = {check.check_type for check in case.attempted_checks()}
    plan = CHECK_PLAN[case.category]
    if not attempted:
        return plan[0]
    if case.fixes_with(FixStatus.FAILED):
        for check in plan:
            if check.value not in attempted:
                return check
    return None


def next_action(case: CaseFile, intent: Intent) -> Action:
    """Step 5: pick the next action from the phase and the case file."""
    if intent == Intent.OUT_OF_SCOPE:
        return Action(ActionKind.DECLINE)
    if intent == Intent.ASK_SUMMARY:
        return Action(ActionKind.SUMMARISE_CASE)

    phase = current_phase(case)
    if phase == Phase.RESOLVED:
        return Action(ActionKind.CLOSE)
    if phase == Phase.ESCALATED:
        return Action(ActionKind.ESCALATE)
    if phase == Phase.INTAKE:
        return Action(ActionKind.ASK_QUESTION, slot=missing_slots(case)[0])
    if phase == Phase.VERIFY:
        return Action(ActionKind.ASK_QUESTION, slot="fix_outcome")

    check = next_check(case)
    if check is not None:
        return Action(ActionKind.RUN_CHECK, check_type=check)
    return Action(ActionKind.SUGGEST_FIX)


def phase_after(phase: Phase, reply: Reply) -> Phase:
    """The phase to store once the reply has been sent."""
    if reply.action == ActionKind.SUGGEST_FIX:
        return Phase.VERIFY
    return phase
