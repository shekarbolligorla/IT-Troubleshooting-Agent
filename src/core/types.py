"""Shared enums and data structures used by every module."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class Phase(str, Enum):
    INTAKE = "intake"
    DIAGNOSE = "diagnose"
    SUGGEST = "suggest"
    VERIFY = "verify"
    RESOLVED = "resolved"
    ESCALATED = "escalated"


TERMINAL_PHASES = (Phase.RESOLVED, Phase.ESCALATED)


class Category(str, Enum):
    NETWORK = "network"
    PERFORMANCE = "performance"
    PRINTING = "printing"
    SOFTWARE = "software"


class CheckType(str, Enum):
    NETWORK = "network"
    DNS = "dns"
    DISK = "disk"
    MEMORY_CPU = "memory_cpu"
    SERVICE = "service"


class ActionKind(str, Enum):
    ASK_QUESTION = "ask_question"
    RUN_CHECK = "run_check"
    SUGGEST_FIX = "suggest_fix"
    SUMMARISE_CASE = "summarise_case"
    CLOSE = "close"
    ESCALATE = "escalate"
    DECLINE = "decline"
    # The two kinds below are never chosen by the phase policy.
    REJECT_INPUT = "reject_input"  # sent by the input guard
    FALLBACK = "fallback"  # sent when a reply fails validation or a turn errors


class Intent(str, Enum):
    TROUBLESHOOT = "troubleshoot"
    ASK_SUMMARY = "ask_summary"
    OUT_OF_SCOPE = "out_of_scope"


class FixOutcome(str, Enum):
    WORKED = "worked"
    FAILED = "failed"


class FixStatus(str, Enum):
    PENDING = "pending"
    WORKED = "worked"
    FAILED = "failed"


class Reply(BaseModel):
    """The controlled output of one turn. Every reply has this shape."""

    action: ActionKind
    message: str
    fix_id: Optional[str] = None


@dataclass
class Turn:
    turn_no: int
    role: str
    text: str


@dataclass
class AttemptedFix:
    fix_id: str
    status: FixStatus
    suggested_turn_no: int
    outcome_turn_no: Optional[int] = None


@dataclass
class ReportedFix:
    """A fix the user says they tried on their own, before the agent suggested anything."""

    label: str
    fix_id: Optional[str]  # set when it is one of the catalogue fixes
    turn_no: int


@dataclass
class PastFix:
    """Long-term memory: a fix tried on the same device, for the same problem
    type, in an earlier session, with the outcome the user reported then."""

    fix_id: str
    status: FixStatus  # worked or failed, never pending
    date: str  # YYYY-MM-DD, when that earlier session was last updated
    session_id: str


@dataclass
class CheckRecord:
    check_type: str
    device_id: Optional[str]
    ok: bool
    error: Optional[str]
    data: Optional[Dict[str, Any]]
    turn_no: int


@dataclass
class CaseFile:
    """Everything the agent remembers about one session (read from SQLite)."""

    session_id: str
    phase: Phase
    device_id: Optional[str] = None
    os: Optional[str] = None
    category: Optional[Category] = None
    symptoms: List[str] = field(default_factory=list)
    attempted_fixes: List[AttemptedFix] = field(default_factory=list)
    reported_fixes: List[ReportedFix] = field(default_factory=list)
    checks: List[CheckRecord] = field(default_factory=list)
    recent_turns: List[Turn] = field(default_factory=list)
    turn_count: int = 0
    # Earlier sessions on the same device and problem type (long-term memory).
    device_history: List[PastFix] = field(default_factory=list)

    @property
    def pending_fix(self) -> Optional[AttemptedFix]:
        for fix in self.attempted_fixes:
            if fix.status == FixStatus.PENDING:
                return fix
        return None

    def fixes_with(self, status: FixStatus) -> List[AttemptedFix]:
        return [fix for fix in self.attempted_fixes if fix.status == status]

    def tried_fix_ids(self) -> List[str]:
        """Every catalogue fix that must not be suggested: the ones the agent
        already suggested, and the ones the user says they tried themselves."""
        ids = [fix.fix_id for fix in self.attempted_fixes]
        for reported in self.reported_fixes:
            if reported.fix_id and reported.fix_id not in ids:
                ids.append(reported.fix_id)
        return ids

    def attempted_checks(self) -> List[CheckRecord]:
        """Checks on the current device that ran, or that the device did not answer."""
        return [
            check
            for check in self.checks
            if check.device_id == self.device_id and (check.ok or check.error == "check_unavailable")
        ]

    def findings(self) -> Dict[str, str]:
        """check type -> status, for checks that ran on the current device."""
        found: Dict[str, str] = {}
        for check in self.attempted_checks():
            if check.ok and check.data:
                found[check.check_type] = str(check.data.get("status", "unknown"))
        return found

    def history_outcomes(self) -> Dict[str, PastFix]:
        """fix ID -> what happened to it on this device in an earlier session."""
        return {past.fix_id: past for past in self.device_history}

    def to_dict(self) -> Dict[str, Any]:
        data = self._to_dict()
        # Only present when there is something to show, so a case on a device
        # with no earlier sessions looks exactly as it did before.
        if self.device_history:
            data["device_history"] = [
                {"fix_id": past.fix_id, "status": past.status.value, "date": past.date, "session_id": past.session_id}
                for past in self.device_history
            ]
        return data

    def _to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "phase": self.phase.value,
            "device_id": self.device_id,
            "os": self.os,
            "category": self.category.value if self.category else None,
            "symptoms": list(self.symptoms),
            "attempted_fixes": [
                {
                    "fix_id": fix.fix_id,
                    "status": fix.status.value,
                    "suggested_turn_no": fix.suggested_turn_no,
                    "outcome_turn_no": fix.outcome_turn_no,
                }
                for fix in self.attempted_fixes
            ],
            "reported_fixes": [
                {"label": reported.label, "fix_id": reported.fix_id, "turn_no": reported.turn_no}
                for reported in self.reported_fixes
            ],
            "checks": [
                {
                    "check_type": check.check_type,
                    "device_id": check.device_id,
                    "ok": check.ok,
                    "error": check.error,
                    "data": check.data,
                    "turn_no": check.turn_no,
                }
                for check in self.checks
            ],
            "turn_count": self.turn_count,
        }
