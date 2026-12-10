-- Case-file memory (L5). One row set per chat session.

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    phase      TEXT NOT NULL DEFAULT 'intake',
    device_id  TEXT,
    os         TEXT,
    category   TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    turn_no    INTEGER NOT NULL,
    role       TEXT NOT NULL CHECK (role IN ('user', 'agent')),
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS symptoms (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES sessions(session_id),
    text          TEXT NOT NULL,
    first_turn_no INTEGER NOT NULL
);

-- UNIQUE (session_id, fix_id) means the database itself refuses to record
-- the same fix twice for one session.
CREATE TABLE IF NOT EXISTS attempted_fixes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id        TEXT NOT NULL REFERENCES sessions(session_id),
    fix_id            TEXT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('pending', 'worked', 'failed')),
    suggested_turn_no INTEGER NOT NULL,
    outcome_turn_no   INTEGER,
    UNIQUE (session_id, fix_id)
);

-- Fixes the user says they already tried on their own. fix_id is filled when
-- the statement matches a catalogue fix, which then is never suggested.
CREATE TABLE IF NOT EXISTS reported_fixes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    label      TEXT NOT NULL,
    fix_id     TEXT,
    turn_no    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL REFERENCES sessions(session_id),
    turn_no     INTEGER NOT NULL,
    tool        TEXT NOT NULL,
    args_json   TEXT NOT NULL,
    ok          INTEGER NOT NULL,
    error       TEXT,
    result_json TEXT,
    duration_ms INTEGER NOT NULL,
    created_at  TEXT NOT NULL
);
