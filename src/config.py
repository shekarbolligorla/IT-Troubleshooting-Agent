"""Central settings.

Values come from environment variables, or from a local .env file in the
repository root. Nothing secret is stored in code: the optional model key
is read from MODEL_API_KEY at call time.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SRC_DIR = Path(__file__).resolve().parent
ROOT_DIR = SRC_DIR.parent
DATA_DIR = SRC_DIR / "data"
EVIDENCE_DIR = ROOT_DIR / "evidence"

# Fixed limits used by the turn loop. They are constants on purpose, so the
# behaviour described in the README is the behaviour that runs.
MAX_INPUT_CHARS = 1000
MAX_REPLY_CHARS = 1200
RECENT_TURNS = 6
MAX_TOOL_CALLS_PER_TURN = 2
MAX_FAILED_FIXES = 3
# Guards on the model's decision loop (Session 4: iteration limit and failure tracking).
MAX_MODEL_STEPS = 4  # model calls the decision loop may make in one turn
MAX_REFUSED_MODEL_CALLS = 2  # tool calls the app may refuse in one turn before the rules take over
# Model reliability (Session 3, slide 48: retries with backoff and jitter, circuit breakers).
MODEL_RETRIES = 1  # extra attempts after a temporary failure: HTTP 429 or 5xx, or connection refused
MODEL_RETRY_BACKOFF_S = 0.5  # base wait before a retry; jitter makes it 0.25 to 0.75 s
MODEL_RETRY_MAX_WAIT_S = 2.0  # a provider that asks to wait longer is not retried in this turn
MODEL_BREAKER_FAILURES = 3  # failed model calls in a row that pause the model
MODEL_BREAKER_COOLDOWN_S = 60.0  # seconds the model stays paused before one trial call


def _read_env_text(env_path: Path) -> Optional[str]:
    """Decode a .env file as Windows tools actually save it.

    Windows PowerShell 5.1 writes UTF-16 with a byte-order mark when a file is
    created with `>`, and some editors add a UTF-8 byte-order mark. Both are
    accepted. A file that cannot be decoded is skipped with a clear message,
    so a bad .env never crashes the program at import time.
    """
    data = env_path.read_bytes()
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16")
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        print(
            f"Warning: could not read {env_path} (save it as UTF-8). Continuing without it.",
            file=sys.stderr,
        )
        return None


def load_env_file(path: Optional[Path] = None) -> None:
    """Read KEY=VALUE lines from .env into os.environ.

    Variables that are already set win, so a real environment variable always
    overrides the file. This replaces the python-dotenv dependency.
    """
    env_path = path or ROOT_DIR / ".env"
    if not env_path.is_file():
        return
    text = _read_env_text(env_path)
    if text is None:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_env_file()


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def db_path() -> Path:
    return Path(os.getenv("HELPDESK_DB") or ROOT_DIR / "helpdesk.db")


def turn_log_path() -> Path:
    return Path(os.getenv("HELPDESK_TURN_LOG") or ROOT_DIR / "logs" / "turn_log.jsonl")


def tool_timeout_s() -> float:
    return _float("TOOL_TIMEOUT_S", 5.0)


def _flag(name: str, default: bool) -> bool:
    value = (os.getenv(name) or "").strip().lower()
    if not value:
        return default
    return value not in ("0", "false", "no")


def log_text() -> bool:
    """Whether the turn log may keep what the user typed (Session 5, slide 25: "never log raw memories").

    Off by default. The scenario runner turns it on for its own log, because
    those messages are synthetic test inputs that the transcripts show anyway.
    """
    return _flag("HELPDESK_LOG_TEXT", False)


def retention_days() -> float:
    """Days a session is kept after its last update (Session 5, slide 25: "set retention limits"). 0 keeps everything."""
    return max(0.0, _float("HELPDESK_RETENTION_DAYS", 30.0))


@dataclass(frozen=True)
class ModelSettings:
    base_url: str
    name: str
    api_key: str
    timeout_s: float
    json_mode: bool
    reasoning_effort: str = ""  # sent as "reasoning_effort" when set, e.g. "low" or "none"
    decides: bool = True  # the model also chooses tools and fixes; False = it only reads messages


def model_settings() -> Optional[ModelSettings]:
    """Return the model configuration, or None when the agent runs on rules only."""
    base_url = (os.getenv("MODEL_BASE_URL") or "").strip().rstrip("/")
    name = (os.getenv("MODEL_NAME") or "").strip()
    if not base_url or not name:
        return None
    return ModelSettings(
        base_url=base_url,
        name=name,
        api_key=(os.getenv("MODEL_API_KEY") or "").strip(),
        timeout_s=_float("MODEL_TIMEOUT_S", 10.0),
        json_mode=(os.getenv("MODEL_JSON_MODE") or "true").strip().lower() not in ("0", "false", "no"),
        reasoning_effort=(os.getenv("MODEL_REASONING_EFFORT") or "").strip().lower(),
        decides=(os.getenv("MODEL_DECIDES") or "true").strip().lower() not in ("0", "false", "no"),
    )
