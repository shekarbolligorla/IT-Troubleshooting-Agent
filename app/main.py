"""FastAPI entry point for the IT Troubleshooting Dialogue Agent.

The orchestrator combines explicit response rules (L1-L3), a validated mock
tool (L4), and persistent conversation memory (L5).  It never executes real
operating-system commands or remediation actions.
"""

import os
import re
import uuid
from typing import Dict, List, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.diagnostics import mock_system_check
from app.state_store import StateStore


DATABASE_PATH = os.getenv("DATABASE_PATH", "data/assignment.db")
store = StateStore(DATABASE_PATH)

app = FastAPI(
    title="IT Troubleshooting Dialogue Agent",
    version="1.0.0",
    description="A stateful, safe mock IT troubleshooting API for P7.",
)


class MessageRequest(BaseModel):
    text: str = Field(..., max_length=2000)


class RemediationRequest(BaseModel):
    action_id: str = Field(..., min_length=1, max_length=100)
    approved: bool = False


APPROVED_REMEDIATIONS = {
    "wifi-restart-adapter": "Restart the Wi-Fi adapter through approved device settings",
    "wifi-check-cable": "Verify that the router and modem power lights and cables are normal",
    "printer-clear-queue": "Open the printer queue and remove only the specific stuck print job",
    "disk-cleanup-review": "Review storage usage and remove only files you recognize and no longer need",
    "application-restart-review": "Save work and restart the affected application",
    "official-password-reset": "Use the institution's official password-reset process; never share credentials",
    "vpn-reconnect": "Disconnect and reconnect the approved VPN profile",
    "dns-flush-cache": "On an owned device, run the approved OS DNS-cache refresh command",
}


def new_state(session_id: str) -> Dict[str, object]:
    """Create the normalized persistent state for a new dialogue."""
    return {
        "session_id": session_id,
        "turn_count": 0,
        "service": "unknown",
        "device": None,
        "symptoms": [],
        "attempted_fixes": [],
        "messages": [],
        "diagnostic_results": [],
        "status": "collecting",
    }


def add_unique(items: List[str], value: str) -> None:
    """Add a fact once, preserving dialogue order and avoiding duplicates."""
    normalized = value.strip()
    if normalized and normalized not in items:
        items.append(normalized)


def classify_service(text: str) -> str:
    """Map a user sentence to one of the mock tool's approved categories."""
    lowered = text.lower()
    if any(word in lowered for word in ("wifi", "wi-fi", "wireless", "internet", "router")):
        return "wifi"
    if "printer" in lowered or "printing" in lowered:
        return "printer"
    if "vpn" in lowered:
        return "vpn"
    if "dns" in lowered or "cannot resolve" in lowered or "domain name" in lowered:
        return "dns"
    if any(word in lowered for word in ("slow", "sluggish", "disk space", "low storage")):
        return "slow"
    if any(word in lowered for word in ("crash", "crashing", "keeps closing", "application error")):
        return "application"
    if any(word in lowered for word in ("login", "log in", "sign in", "can't access my account")):
        return "login"
    return "unknown"


def extract_facts(text: str, state: Dict[str, object]) -> None:
    """Extract safe, useful facts from free text.

    This is intentionally deterministic rather than an opaque model call,
    making the memory behavior explainable and testable.
    """
    lowered = text.lower()
    service = classify_service(lowered)
    if service != "unknown":
        state["service"] = service

    device_match = re.search(
        r"\b(?:on|from|using)\s+(my\s+)?([a-z][a-z0-9 -]{2,25}?)(?:\b|[,.])",
        text.lower(),
    )
    if device_match:
        candidate = device_match.group(2).strip()
        if candidate not in ("wifi", "internet", "router", "vpn", "printer"):
            state["device"] = candidate

    symptoms = state["symptoms"]
    if state["service"] == "slow":
        if "slow" in lowered or "sluggish" in lowered:
            add_unique(symptoms, "Slow computer performance")
        if any(word in lowered for word in ("disk", "storage", "space")):
            add_unique(symptoms, "Possible low disk space")
    elif state["service"] == "application" and any(
        word in lowered for word in ("crash", "crashing", "keeps closing")
    ):
        add_unique(symptoms, "Application crashes or closes unexpectedly")
    elif state["service"] == "login" and any(
        phrase in lowered for phrase in ("cannot", "can't", "unable", "failed", "failure")
    ):
        add_unique(symptoms, "Unable to log in")
    symptom_phrases = (
        ("no internet", "No internet connection"),
        ("cannot connect", "Cannot connect to Wi-Fi"),
        ("can't connect", "Cannot connect to Wi-Fi"),
        ("not working", "Service not working"),
        ("disconnect", "Repeated disconnections"),
        ("slow", "Slow connectivity"),
        ("sluggish", "Slow computer performance"),
        ("low storage", "Low available disk space"),
        ("offline", "Printer reports offline"),
        ("cannot print", "Cannot print"),
        ("not printing", "Printer not printing"),
        ("no service", "No VPN service"),
        ("hang", "Application hangs"),
        ("crash", "Application crashes"),
        ("cannot resolve", "DNS cannot resolve names"),
    )
    for pattern, label in symptom_phrases:
        if pattern in lowered:
            add_unique(symptoms, label)

    attempted_fixes = state["attempted_fixes"]
    if re.search(
        r"\b(tried|attempted|already|restarted|ran|updated|reinstalled|reconnected|reset)\b",
        lowered,
    ):
        for pattern, label in (
            (r"(restarted|restart).{0,20}(router|modem)", "Restarted router/modem"),
            (r"(restarted|restart).{0,20}(wifi|wi-fi|adapter)", "Restarted Wi-Fi adapter"),
            (r"ran.{0,20}dns", "Ran DNS repair"),
            (r"(updated|update).{0,20}(driver)", "Updated driver"),
            (r"(reinstalled|reinstall).{0,20}(printer)", "Reinstalled printer"),
            (r"(reconnected|reconnect).{0,20}(vpn)", "Reconnected VPN"),
            (r"(reset|restarted|restart).{0,20}(password|account)", "Attempted account/password reset"),
        ):
            if re.search(pattern, lowered):
                add_unique(attempted_fixes, label)


def approved_action_for_service(service: str) -> Optional[str]:
    """Select only an approved, low-risk remediation suggestion."""
    mapping = {
        "wifi": "wifi-restart-adapter",
        "printer": "printer-clear-queue",
        "slow": "disk-cleanup-review",
        "application": "application-restart-review",
        "login": "official-password-reset",
        "vpn": "vpn-reconnect",
        "dns": "dns-flush-cache",
    }
    return mapping.get(service)


def process_message(session_id: str, text: str) -> Dict[str, object]:
    """Orchestrate input validation, memory updates, tool use and response."""
    state = store.get_session(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")

    # Pydantic has already length-validated this field; this guard protects
    # callers of the orchestrator and prevents blank memory entries.
    if not text.strip():
        raise HTTPException(status_code=422, detail="Input cannot be empty.")

    state["turn_count"] = int(state["turn_count"]) + 1
    state["messages"].append({"role": "user", "text": text})
    extract_facts(text, state)

    tool_result = None
    lower = text.lower()
    should_check = any(
        phrase in lower
        for phrase in (
            "check",
            "diagnose",
            "run diagnostic",
            "what is wrong",
            "analyze",
            "analyse",
            "status",
        )
    )

    if should_check:
        try:
            tool_result = mock_system_check(
                session_id,
                str(state["service"]),
                list(state["symptoms"]),
                list(state["attempted_fixes"]),
            )
            state["diagnostic_results"].append(tool_result)
            state["status"] = "diagnosed"
            store.add_audit(
                session_id,
                "tool_call",
                {
                    "tool": "mock_system_check",
                    "input": tool_result["arguments"],
                    "status": tool_result["status"],
                },
            )
        except ValueError as error:
            tool_result = {"status": "validation_error", "error": str(error)}
            state["status"] = "needs_clarification"
            store.add_audit(
                session_id,
                "tool_validation_error",
                {"error": str(error), "service": state["service"]},
            )

    store.add_audit(
        session_id,
        "message",
        {"role": "user", "text": text, "turn": state["turn_count"]},
    )

    if tool_result:
        status = tool_result["status"]
        evidence = tool_result.get("evidence", tool_result.get("error"))
        action_id = approved_action_for_service(str(state["service"]))
        if action_id:
            answer = (
                f"Mock diagnostic status: {status}. {evidence} "
                f"One approved next step is '{APPROVED_REMEDIATIONS[action_id]}'. "
                "Send the action ID with approval to log it; no real system change is made."
            )
        else:
            answer = (
                f"Mock diagnostic status: {status}. {evidence} "
                "Please specify Wi-Fi, printer, VPN, or DNS for a more specific check."
            )
    elif state["service"] == "unknown":
        answer = (
            "Please describe your issue more clearly. You can report Wi-Fi, printer, "
            "slow computer/disk, application crash, login, VPN, or DNS symptoms."
        )
    elif not state["symptoms"]:
        answer = (
            f"I identified the issue area as {state['service']}. "
            "What exact symptom are you seeing, and have you tried any fix?"
        )
    else:
        action_id = approved_action_for_service(str(state["service"]))
        if action_id:
            answer = (
                f"I retained the {state['service']} issue and symptoms "
                f"{', '.join(state['symptoms'])}. "
                f"Previously attempted fixes: {', '.join(state['attempted_fixes']) or 'none recorded'}. "
                "You can say 'run diagnostic' next. An approved remediation would be "
                f"{APPROVED_REMEDIATIONS[action_id]}."
            )
        else:
            answer = (
                f"I retained the {state['service']} issue and symptoms "
                f"{', '.join(state['symptoms'])}. "
                "Previously attempted fixes: "
                f"{', '.join(state['attempted_fixes']) or 'none recorded'}. "
                "You can say 'run diagnostic' next."
            )

    state["messages"].append({"role": "assistant", "text": answer})
    store.save_session(session_id, state)
    store.add_audit(
        session_id,
        "assistant_response",
        {"text": answer, "turn": state["turn_count"]},
    )
    return {
        "session_id": session_id,
        "reply": answer,
        "state": state,
        "tool_result": tool_result,
    }


@app.get("/health")
def health() -> Dict[str, object]:
    return {"status": "ok", "database": DATABASE_PATH, "mock_mode": True}


@app.post("/sessions")
def create_session() -> Dict[str, object]:
    session_id = str(uuid.uuid4())
    state = new_state(session_id)
    store.create_session(session_id, state)
    store.add_audit(session_id, "session_created", {"created": True})
    welcome = (
        "Hello. Describe your IT issue, affected device, exact symptoms, "
        "and any fixes already attempted."
    )
    state["messages"].append({"role": "assistant", "text": welcome})
    store.save_session(session_id, state)
    return {"session_id": session_id, "reply": welcome, "state": state}


@app.post("/sessions/{session_id}/messages")
def send_message(session_id: str, request: MessageRequest) -> Dict[str, object]:
    return process_message(session_id, request.text)


@app.get("/sessions/{session_id}")
def get_session(session_id: str) -> Dict[str, object]:
    state = store.get_session(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return state


@app.get("/sessions/{session_id}/audit")
def get_audit(session_id: str) -> Dict[str, object]:
    state = store.get_session(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    rows = store.get_audit(session_id)
    return {
        "session_id": session_id,
        "audit": [
            {
                "id": row["id"],
                "event_type": row["event_type"],
                "details": __import__("json").loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ],
    }


@app.post("/sessions/{session_id}/remediations")
def log_remediation(session_id: str, request: RemediationRequest) -> Dict[str, object]:
    """Log an approved remediation suggestion without running any real action."""
    state = store.get_session(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if request.action_id not in APPROVED_REMEDIATIONS:
        raise HTTPException(status_code=400, detail="Action is not in the approved catalog")
    if not request.approved:
        result = {
            "action": request.action_id,
            "status": "not_approved",
            "executed": False,
        }
    else:
        result = {
            "action": request.action_id,
            "instruction": APPROVED_REMEDIATIONS[request.action_id],
            "status": "approved_and_logged",
            "executed": False,
            "note": "No real system-side change is permitted in this assignment.",
        }
    store.add_remediation(session_id, request.action_id, request.approved, result)
    store.add_audit(session_id, "remediation", result)
    return result
