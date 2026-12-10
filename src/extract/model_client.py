"""Client for an optional language model behind an OpenAI-compatible chat API.

Works with any provider that speaks that API (Google AI Studio, a hosted
open-source model service, or a local Ollama server). Only the standard
library is used. Two things use it:

  - extract_with_model: step 3 of a turn, reading the user's message into facts
  - tools.model_decider: step 5, choosing tools and a fix (function calling)

Every failure raises ModelError, and the caller then falls back to rules.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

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


class ModelError(Exception):
    """The model could not give a usable answer. `status` is the HTTP status, when there was one."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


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
        with urllib.request.urlopen(request, timeout=settings.timeout_s) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        reason = "rate limited" if exc.code == 429 else "request rejected"
        raise ModelError(f"HTTP {exc.code} ({reason})", status=exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModelError(f"could not reach the model ({type(exc).__name__})") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ModelError("response body was not JSON") from exc
    except ValueError as exc:  # for example a MODEL_BASE_URL without http:// or https://
        raise ModelError(f"bad model settings ({exc})") from exc
    except Exception as exc:  # for example a response that was cut off part-way
        raise ModelError(f"request failed ({type(exc).__name__})") from exc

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
