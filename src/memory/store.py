"""Memory manager (L5): reads and writes the case file in SQLite.

The case file is separate from the chat transcript. Decisions and replies
read it, so the agent still knows the device, the symptoms and every fix it
has tried long after those turns were said.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

import config
from core.types import (
    ActionKind,
    AttemptedFix,
    CaseFile,
    Category,
    CheckRecord,
    FixStatus,
    PastFix,
    Phase,
    Reply,
    ReportedFix,
    Turn,
)
from extract.schemas import Facts

_SCHEMA = (Path(__file__).resolve().parent / "schema.sql").read_text(encoding="utf-8")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryStore:
    def __init__(self, path: Optional[Union[str, Path]] = None):
        self.path = str(path) if path is not None else str(config.db_path())
        # isolation_level=None gives explicit BEGIN/COMMIT (see transaction()).
        # check_same_thread=False lets the API's worker threads share the
        # connection; the orchestrator serialises turns with a lock.
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(_SCHEMA)

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """One transaction per turn: a turn that fails leaves no half-written state.

        A failed COMMIT is rolled back too. Without that, the connection would
        stay inside the dead transaction and every later turn would fail.
        """
        if self.conn.in_transaction:  # left over from an earlier failure: start clean
            self.conn.execute("ROLLBACK")
        self.conn.execute("BEGIN")
        try:
            yield
            self.conn.execute("COMMIT")
        except BaseException:
            if self.conn.in_transaction:
                try:
                    self.conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise

    # --- sessions ----------------------------------------------------------

    def create_session(self) -> str:
        session_id = uuid.uuid4().hex[:12]
        now = _now()
        self.conn.execute(
            "INSERT INTO sessions (session_id, phase, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (session_id, Phase.INTAKE.value, now, now),
        )
        return session_id

    def load(self, session_id: str) -> Optional[CaseFile]:
        """READ: build the case file for a session, or None if it does not exist."""
        row = self.conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        symptoms = [
            r["text"]
            for r in self.conn.execute("SELECT text FROM symptoms WHERE session_id = ? ORDER BY id", (session_id,))
        ]
        fixes = [
            AttemptedFix(r["fix_id"], FixStatus(r["status"]), r["suggested_turn_no"], r["outcome_turn_no"])
            for r in self.conn.execute(
                "SELECT * FROM attempted_fixes WHERE session_id = ? ORDER BY id", (session_id,)
            )
        ]
        reported = [
            ReportedFix(r["label"], r["fix_id"], r["turn_no"])
            for r in self.conn.execute(
                "SELECT label, fix_id, turn_no FROM reported_fixes WHERE session_id = ? ORDER BY id", (session_id,)
            )
        ]
        checks = []
        for r in self.conn.execute(
            "SELECT * FROM tool_calls WHERE session_id = ? AND tool = 'run_system_check' ORDER BY id", (session_id,)
        ):
            args = json.loads(r["args_json"])
            data = json.loads(r["result_json"]) if r["result_json"] else None
            checks.append(
                CheckRecord(
                    check_type=str(args.get("check_type")),
                    device_id=args.get("device_id"),
                    ok=bool(r["ok"]),
                    error=r["error"],
                    data=data if isinstance(data, dict) else None,
                    turn_no=r["turn_no"],
                )
            )
        recent = [
            Turn(r["turn_no"], r["role"], r["text"])
            for r in self.conn.execute(
                "SELECT turn_no, role, text FROM turns WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, config.RECENT_TURNS),
            )
        ]
        recent.reverse()
        turn_count = self.conn.execute(
            "SELECT COALESCE(MAX(turn_no), 0) FROM turns WHERE session_id = ?", (session_id,)
        ).fetchone()[0]
        history = self._device_history(session_id, row["device_id"], row["category"])
        return CaseFile(
            session_id=session_id,
            phase=Phase(row["phase"]),
            device_id=row["device_id"],
            os=row["os"],
            category=Category(row["category"]) if row["category"] else None,
            symptoms=symptoms,
            attempted_fixes=fixes,
            reported_fixes=reported,
            checks=checks,
            recent_turns=recent,
            turn_count=turn_count,
            device_history=history,
        )

    def _device_history(self, session_id: str, device_id: Optional[str], category: Optional[str]) -> List[PastFix]:
        """READ (long-term memory): fixes tried on this device for this problem type in earlier sessions.

        Only fix IDs and the outcome the user reported are recalled, never the
        earlier messages. When a fix was tried in more than one earlier
        session, the latest outcome counts.
        """
        if not device_id or not category:
            return []
        latest: Dict[str, PastFix] = {}
        for r in self.conn.execute(
            "SELECT f.fix_id, f.status, s.updated_at, s.session_id FROM attempted_fixes f "
            "JOIN sessions s ON s.session_id = f.session_id "
            "WHERE s.device_id = ? AND s.category = ? AND s.session_id != ? AND f.status IN ('worked', 'failed') "
            "ORDER BY f.id",
            (device_id, category, session_id),
        ):
            latest.pop(r["fix_id"], None)  # re-insert, so the order follows the latest outcome
            latest[r["fix_id"]] = PastFix(r["fix_id"], FixStatus(r["status"]), r["updated_at"][:10], r["session_id"])
        return list(latest.values())

    # --- privacy: erase on request, and expire --------------------------------

    _SESSION_TABLES = ("tool_calls", "turns", "symptoms", "attempted_fixes", "reported_fixes", "sessions")

    def delete_session(self, session_id: str) -> bool:
        """Erase one session and everything stored for it. Returns False if it did not exist.

        Its fixes also disappear from the device history that later sessions
        recall, so nothing of the erased case is remembered anywhere.
        """
        exists = self.conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if exists is None:
            return False
        with self.transaction():  # all of the case or none of it, never half
            self._delete_rows(session_id)
        return True

    def purge_expired(self, days: float) -> int:
        """Erase sessions not updated for `days` days. 0 keeps everything. Returns how many were erased."""
        if days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        stale = [r[0] for r in self.conn.execute("SELECT session_id FROM sessions WHERE updated_at < ?", (cutoff,))]
        if stale:
            with self.transaction():
                for session_id in stale:
                    self._delete_rows(session_id)
        return len(stale)

    def _delete_rows(self, session_id: str) -> None:
        # Called outside a turn only (the turn lock is held, no turn transaction is open).
        for table in self._SESSION_TABLES:  # child tables first, sessions last
            self.conn.execute(f"DELETE FROM {table} WHERE session_id = ?", (session_id,))

    def summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        case = self.load(session_id)
        return case.to_dict() if case else None

    # --- writes ------------------------------------------------------------

    def _set(self, session_id: str, column: str, value: Any) -> None:
        self.conn.execute(
            f"UPDATE sessions SET {column} = ?, updated_at = ? WHERE session_id = ?", (value, _now(), session_id)
        )

    def record_facts(self, session_id: str, facts: Facts, turn_no: int) -> Dict[str, Any]:
        """UPDATE 1: store what the user just told us. Returns what changed.

        Device, OS and category are only filled when empty: the first clear
        statement wins, so a later vague message cannot overwrite it.
        """
        case = self.load(session_id)
        if case is None:
            raise KeyError(session_id)
        changes: Dict[str, Any] = {}
        if facts.device_id and not case.device_id:
            self._set(session_id, "device_id", facts.device_id)
            changes["device_id"] = facts.device_id
        elif facts.device_id and facts.device_id != case.device_id:
            # One session covers one device. A different ID given later is not
            # stored, but it is reported back so the reply can say so instead
            # of ignoring the user's correction without a word.
            changes["device_kept"] = {"kept": case.device_id, "ignored": facts.device_id}
        if facts.os and not case.os:
            self._set(session_id, "os", facts.os)
            changes["os"] = facts.os
        if facts.category and case.category is None:
            self._set(session_id, "category", facts.category.value)
            changes["category"] = facts.category.value

        known = {text.lower() for text in case.symptoms}
        added = []
        for text in facts.symptoms:
            if text.lower() in known:
                continue
            known.add(text.lower())
            self.conn.execute(
                "INSERT INTO symptoms (session_id, text, first_turn_no) VALUES (?, ?, ?)", (session_id, text, turn_no)
            )
            added.append(text)
        if added:
            changes["symptoms"] = added

        pending = case.pending_fix
        if facts.fix_outcome is not None and pending is not None:
            self.conn.execute(
                "UPDATE attempted_fixes SET status = ?, outcome_turn_no = ? WHERE session_id = ? AND fix_id = ?",
                (facts.fix_outcome.value, turn_no, session_id, pending.fix_id),
            )
            changes["fix_outcome"] = {"fix_id": pending.fix_id, "status": facts.fix_outcome.value}
        return changes

    def record_reported_fixes(
        self, session_id: str, attempts: List[Tuple[Optional[str], str]], turn_no: int
    ) -> List[str]:
        """UPDATE 1 (continued): store fixes the user says they already tried.

        Each attempt is (fix_id or None, label). Nothing is stored twice, and
        a fix the agent itself suggested is not stored again as user-reported.
        Returns the labels that were added.
        """
        case = self.load(session_id)
        if case is None:
            raise KeyError(session_id)
        known_labels = {reported.label.lower() for reported in case.reported_fixes}
        known_ids = {fix.fix_id for fix in case.attempted_fixes}
        known_ids.update(reported.fix_id for reported in case.reported_fixes if reported.fix_id)
        added: List[str] = []
        for fix_id, label in attempts:
            if label.lower() in known_labels or (fix_id and fix_id in known_ids):
                continue
            known_labels.add(label.lower())
            if fix_id:
                known_ids.add(fix_id)
            self.conn.execute(
                "INSERT INTO reported_fixes (session_id, label, fix_id, turn_no) VALUES (?, ?, ?, ?)",
                (session_id, label, fix_id, turn_no),
            )
            added.append(label)
        return added

    def clear_device(self, session_id: str) -> None:
        """Forget a device ID that the system check rejected, so the user is asked again."""
        self._set(session_id, "device_id", None)

    def fill_os(self, session_id: str, os_name: Optional[str]) -> None:
        if os_name:
            self.conn.execute(
                "UPDATE sessions SET os = ? WHERE session_id = ? AND os IS NULL", (os_name, session_id)
            )

    def set_phase(self, session_id: str, phase: Phase) -> None:
        self._set(session_id, "phase", phase.value)

    def record_tool_call(self, session_id: str, turn_no: int, result: Any) -> None:
        """UPDATE 2: log a tool call, whether it worked or not."""
        self.conn.execute(
            "INSERT INTO tool_calls (session_id, turn_no, tool, args_json, ok, error, result_json, duration_ms, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                turn_no,
                result.tool,
                json.dumps(result.args),
                1 if result.ok else 0,
                result.error,
                json.dumps(result.data) if result.data is not None else None,
                result.duration_ms,
                _now(),
            ),
        )

    def save_turn(self, session_id: str, turn_no: int, user_text: str, reply: Reply, phase: Phase) -> None:
        """UPDATE 3: store both messages, the suggested fix as pending, and the new phase."""
        now = _now()
        self.conn.executemany(
            "INSERT INTO turns (session_id, turn_no, role, text, created_at) VALUES (?, ?, ?, ?, ?)",
            [(session_id, turn_no, "user", user_text, now), (session_id, turn_no, "agent", reply.message, now)],
        )
        if reply.action == ActionKind.SUGGEST_FIX and reply.fix_id:
            self.conn.execute(
                "INSERT INTO attempted_fixes (session_id, fix_id, status, suggested_turn_no) VALUES (?, ?, ?, ?)",
                (session_id, reply.fix_id, FixStatus.PENDING.value, turn_no),
            )
        self._set(session_id, "phase", phase.value)
