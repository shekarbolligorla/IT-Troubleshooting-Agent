"""SQLite persistence for session memory and auditable tool activity."""

import json
import sqlite3
from pathlib import Path
from typing import Dict, Iterable, Optional


class StateStore:
    def __init__(self, database_path: str = "data/assignment.db") -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS remediation_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    action_id TEXT NOT NULL,
                    approved INTEGER NOT NULL,
                    executed INTEGER NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def create_session(self, session_id: str, state: Dict[str, object]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO sessions (
                    session_id, state_json, created_at, updated_at
                ) VALUES (?, ?, datetime('now'), datetime('now'))
                """,
                (session_id, json.dumps(state)),
            )

    def get_session(self, session_id: str) -> Optional[Dict[str, object]]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT state_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return json.loads(row["state_json"]) if row else None

    def save_session(self, session_id: str, state: Dict[str, object]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE sessions
                SET state_json = ?, updated_at = datetime('now')
                WHERE session_id = ?
                """,
                (json.dumps(state), session_id),
            )

    def add_audit(self, session_id: str, event_type: str, details: Dict[str, object]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO audit_logs (
                    session_id, event_type, details_json, created_at
                ) VALUES (?, ?, ?, datetime('now'))
                """,
                (session_id, event_type, json.dumps(details)),
            )

    def get_audit(self, session_id: str) -> Iterable[sqlite3.Row]:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT id, event_type, details_json, created_at
                FROM audit_logs
                WHERE session_id = ?
                ORDER BY id
                """,
                (session_id,),
            ).fetchall()

    def add_remediation(
        self,
        session_id: str,
        action_id: str,
        approved: bool,
        result: Dict[str, object],
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO remediation_actions (
                    session_id, action_id, approved, executed, result_json, created_at
                ) VALUES (?, ?, ?, 0, ?, datetime('now'))
                """,
                (
                    session_id,
                    action_id,
                    1 if approved else 0,
                    json.dumps(result),
                ),
            )
