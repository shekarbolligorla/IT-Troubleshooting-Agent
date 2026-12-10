"""Client for an optional language model behind an OpenAI-compatible chat API.

Works with any provider that speaks that API (Google AI Studio, a hosted
open-source model service, or a local Ollama server). Only the standard
library is used. Two things use it:

  - extract_with_model: step 3 of a turn, reading the user's message into facts
  - tools.model_decider: step 5, choosing tools and a fix (function calling)

Every failure raises ModelError, and the caller then falls back to rules.

Reliability (Session 3, slide 48): a temporary failure (HTTP 429 or 5xx, or
a refused connection) is retried once after a short wait with jitter, inside
the same time budget. A timeout is not retried, because the budget is spent.
A circuit breaker pauses the model after several failed calls in a row, so a
provider that is down does not slow every turn; after the pause one trial
call decides whether the model is used again.
"""
from __future__ import annotations

import json
import random
import socket
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from pydantic import ValidationError

import config
from core.types import CaseFile
from extract.schemas import Facts
from tools import fix_catalog

SYSTEM_PROMPT = """You extract facts from ONE message sent to an IT troubleshooting assistant.
Return ONLY a JSON object with exactly these keys:
  "device_id": the device ID the user states (for example "DEV-1234"), otherwise null
  "os": the operating system the user states, otherwise null
  "category": one of "network", "performance", "printing", "software", or null if unclear
  "symptoms": a list of short strings, one per NEW problem described in this message ([] if none)
  "tried_before": a list of short strings, one per fix the user says they ALREADY tried on their own,
                  for example "restarted the router" ([] if none; never the pending fix)
  "fix_outcome": "worked" or "failed" if the user reports the result of the pending fix, otherwise null
  "intent": "troubleshoot", or "ask_summary" if the user asks what has been tried or for a recap,
            or "out_of_scope" if the user asks for something that is not IT troubleshooting
Rules:
- Use only what the user wrote. Never invent a device ID. Do not suggest fixes. No extra keys.
- A symptom is new only if it is not already in "Known symptoms". A message that just says whether
  the pending fix worked (for example "it still drops" or "that didn't help") has "symptoms": [].
- Greetings, thanks, short acknowledgements ("ok thanks") and answers to the assistant's question
  are "troubleshoot". Use "out_of_scope" only for a request about a different topic."""


RETRY_STATUSES = {429, 500, 502, 503, 504}


class ModelError(Exception):
    """The model could not give a usable answer. `status` is the HTTP status, when there was one.

    `unavailable` means the provider could not be reached, timed out or
    answered 429/5xx: only these failures count for the circuit breaker.
    `retryable` means a second attempt may work. `retry_after` is the wait
    the provider asked for, in seconds, when it said.
    """

    def __init__(
        self,
        message: str,
        status: Optional[int] = None,
        unavailable: bool = False,
        retryable: bool = False,
        retry_after: Optional[float] = None,
    ):
        super().__init__(message)
        self.status = status
        self.unavailable = unavailable
        self.retryable = retryable
        self.retry_after = retry_after


class CircuitBreaker:
    """Stop calling a model that keeps failing, and try again after a pause (Session 3, slide 48).

    Closed: calls go through and failed calls in a row are counted.
    Open: after MODEL_BREAKER_FAILURES failures in a row, calls fail at once,
    without contacting the provider, for MODEL_BREAKER_COOLDOWN_S seconds.
    Half-open: after the pause the next call is a trial. Success closes the
    breaker; failure opens it again for another pause.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self.failures = 0
        self.opened_at: Optional[float] = None

    def reset(self) -> None:
        with self._lock:
            self.failures, self.opened_at = 0, None

    def before_call(self) -> None:
        """Raise ModelError while the breaker is open."""
        with self._lock:
            if self.opened_at is None:
                return
            left = config.MODEL_BREAKER_COOLDOWN_S - (self._clock() - self.opened_at)
            if left > 0:
                raise ModelError(
                    f"model paused after {self.failures} failed calls in a row "
                    f"(circuit open, next try in {max(1, round(left))}s)"
                )
            # The pause is over: this call is the trial (half-open).

    def record(self, ok: bool) -> None:
        with self._lock:
            if ok:
                self.failures, self.opened_at = 0, None
                return
            self.failures += 1
            if self.failures >= config.MODEL_BREAKER_FAILURES:
                self.opened_at = self._clock()  # open, or open again after a failed trial

    def state(self) -> str:
        with self._lock:
            if self.opened_at is None:
                return "closed"
            open_for = self._clock() - self.opened_at
            return "open" if open_for < config.MODEL_BREAKER_COOLDOWN_S else "half-open"


# One breaker for the process: the reading step and the decision step call the same provider.
BREAKER = CircuitBreaker()
_sleep = time.sleep  # replaced in tests


def _retry_after(exc: urllib.error.HTTPError) -> Optional[float]:
    try:
        value = float(exc.headers.get("Retry-After", ""))
    except (TypeError, ValueError, AttributeError):
        return None
    return value if value >= 0 else None


def _send(settings: config.ModelSettings, body: Dict[str, Any], headers: Dict[str, str], timeout: float) -> Any:
    """One HTTP attempt. Returns the decoded JSON body; any failure becomes a ModelError."""
    # Everything from building the request to decoding the body is inside the
    # try block: whatever goes wrong here must become a ModelError, so the
    # caller can fall back to rules instead of failing the turn.
    try:
        request = urllib.request.Request(
            f"{settings.base_url}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        temporary = exc.code in RETRY_STATUSES
        reason = "rate limited" if exc.code == 429 else ("provider error" if exc.code >= 500 else "request rejected")
        raise ModelError(
            f"HTTP {exc.code} ({reason})",
            status=exc.code,
            unavailable=temporary,
            retryable=temporary,
            retry_after=_retry_after(exc) if temporary else None,
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", None)
        timed_out = isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(reason, (TimeoutError, socket.timeout))
        raise ModelError(
            f"could not reach the model ({type(exc).__name__})", unavailable=True, retryable=not timed_out
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ModelError("response body was not JSON") from exc
    except ValueError as exc:  # for example a MODEL_BASE_URL without http:// or https://
        raise ModelError(f"bad model settings ({exc})") from exc
    except Exception as exc:  # for example a response that was cut off part-way
        raise ModelError(f"request failed ({type(exc).__name__})") from exc


def _retry_wait(exc: ModelError, attempt: int, time_left: float) -> Optional[float]:
    """Seconds to wait before retrying, or None when the failure should not be retried."""
    if not exc.retryable or attempt >= config.MODEL_RETRIES:
        return None
    wait = config.MODEL_RETRY_BACKOFF_S * (2**attempt) * random.uniform(0.5, 1.5)  # exponential backoff with jitter
    if exc.retry_after is not None:
        wait = max(wait, exc.retry_after)
    if wait > config.MODEL_RETRY_MAX_WAIT_S or time_left - wait < 1.0:
        return None  # the turn cannot afford the wait: the rules take over now
    return wait


def chat(
    settings: config.ModelSettings, body: Dict[str, Any], usage: Optional[Dict[str, int]] = None
) -> Dict[str, Any]:
    """Send one chat-completions request and return the assistant message as a dict.

    `usage`, when given, is updated with the number of calls and the tokens the
    provider reports, so a turn can log what it cost.
    """
    headers = {"Content-Type": "application/json", "User-Agent": "helpdesk-agent/0.1"}
    if settings.api_key:
        headers["Authorization"] = f"Bearer {settings.api_key}"
    BREAKER.before_call()
    # A retry fits inside the same time budget as one call, so a turn never
    # waits longer for the model than MODEL_TIMEOUT_S.
    deadline = time.monotonic() + settings.timeout_s
    attempt = 0
    while True:
        try:
            payload = _send(settings, body, headers, timeout=max(0.1, deadline - time.monotonic()))
            break
        except ModelError as exc:
            wait = _retry_wait(exc, attempt, deadline - time.monotonic())
            if wait is None:
                BREAKER.record(ok=not exc.unavailable)
                if attempt:
                    raise ModelError(
                        f"{exc}, again after {attempt} retry", status=exc.status, unavailable=exc.unavailable
                    ) from exc
                raise
            attempt += 1
            if usage is not None:
                usage["retries"] = usage.get("retries", 0) + 1
            _sleep(wait)
    BREAKER.record(ok=True)

    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError("response had no message content") from exc
    if not isinstance(message, dict):
        raise ModelError("response had no message content")

    if usage is not None:
        usage["calls"] = usage.get("calls", 0) + 1
        tokens = payload.get("usage")
        if isinstance(tokens, dict):
            usage["input_tokens"] = usage.get("input_tokens", 0) + int(tokens.get("prompt_tokens") or 0)
            usage["output_tokens"] = usage.get("output_tokens", 0) + int(tokens.get("completion_tokens") or 0)
    return message


def _context(case: CaseFile) -> str:
    pending = case.pending_fix
    pending_text = "none"
    if pending is not None:
        fix = fix_catalog.get_fix(pending.fix_id)
        pending_text = f"{pending.fix_id} ({fix['title']})" if fix else pending.fix_id
    lines = [
        f"Known device: {case.device_id or 'unknown'}",
        f"Known category: {case.category.value if case.category else 'unknown'}",
        "Known symptoms: " + ("; ".join(case.symptoms) if case.symptoms else "none"),
        f"Pending fix waiting for a result: {pending_text}",
        "Recent turns:",
    ]
    lines.extend(f"  {turn.role}: {turn.text}" for turn in case.recent_turns)
    return "\n".join(lines)


def _parse_json_object(content: str) -> Dict[str, Any]:
    """Accept a bare JSON object, or one wrapped in a code fence or prose."""
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end <= start:
        raise ModelError("reply contained no JSON object")
    try:
        data = json.loads(content[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ModelError(f"reply was not valid JSON ({exc.msg})") from exc
    if not isinstance(data, dict):
        raise ModelError("reply JSON was not an object")
    return data


def extract_with_model(
    text: str, case: CaseFile, settings: config.ModelSettings, usage: Optional[Dict[str, int]] = None
) -> Facts:
    """Step 3 with a model: read one message into the facts schema."""
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"{_context(case)}\n\nNew message:\n{text}"},
    ]
    body: Dict[str, Any] = {"model": settings.name, "messages": messages, "temperature": 0}
    if settings.json_mode:
        body["response_format"] = {"type": "json_object"}
    if settings.reasoning_effort:
        # Models that "think" before answering are slow by default. This asks
        # for less of it; reading one short message does not need more.
        body["reasoning_effort"] = settings.reasoning_effort

    content = chat(settings, body, usage).get("content")
    if not isinstance(content, str) or not content.strip():
        raise ModelError("response message was empty")

    try:
        return Facts.model_validate(_parse_json_object(content))
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first.get("loc", ())) or "facts"
        raise ModelError(f"facts failed the schema at '{field}'") from exc
