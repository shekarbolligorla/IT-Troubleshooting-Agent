"""FastAPI routes and orchestration for multi-turn troubleshooting sessions."""

import json
import os
import uuid
from typing import Dict

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from src.diagnostics import mock_system_check
from src.memory_manager import StateStore
from src.response_engine import (
    APPROVED_REMEDIATIONS,
    approved_action_for_service,
    extract_facts,
    new_state,
)


DATABASE_PATH = os.getenv("DATABASE_PATH", "memory/session.db")
store = StateStore(DATABASE_PATH)

app = FastAPI(
    title="IT Troubleshooting Dialogue Agent",
    version="1.0.0",
    description="A stateful, safe mock IT troubleshooting API for dialogue-based troubleshooting.",
)


class MessageRequest(BaseModel):
    """Validate message payloads and reject messages above the size limit."""

    text: str = Field(..., max_length=2000)


class RemediationRequest(BaseModel):
    """Carry the selected safe action and the user's explicit approval."""

    action_id: str = Field(..., min_length=1, max_length=100)
    approved: bool = False


def process_message(session_id: str, text: str) -> Dict[str, object]:
    """Process a user turn from session lookup through the persisted response.

    The sequence is: load and validate the session; append the user turn;
    extract facts through ``response_engine``; optionally invoke the validated
    diagnostic; compose a response; persist updated state and audit events.
    No step performs a real operating-system or network action.
    """
    state = store.get_session(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")

    # This guard also gives direct callers the same clear error as API callers.
    if not text.strip():
        raise HTTPException(status_code=422, detail="Input cannot be empty.")

    # Save the raw message and update structured context before deciding whether
    # this turn asks for a diagnostic.
    state["turn_count"] = int(state["turn_count"]) + 1
    state["messages"].append({"role": "user", "text": text})
    extract_facts(text, state)

    tool_result = None
    lowered = text.lower()
    should_check = any(
        phrase in lowered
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

    # Only explicit diagnostic intent reaches the input validator/dispatcher.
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
            # Keep validation failures explicit and auditable; do not mask them
            # as a successful diagnostic result.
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

    # Choose the reply based on the tool result first, then on the saved facts.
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
                "Please specify Wi-Fi, printer, slow computer/disk, application crash, "
                "login, VPN, or DNS for a more specific check."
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

    # Persist the full exchange, then append the assistant-response audit event.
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
    """Report that the API is ready and identify its configured database."""
    return {"status": "ok", "database": DATABASE_PATH, "mock_mode": True}


@app.post("/sessions")
def create_session() -> Dict[str, object]:
    """Create a session, save its welcome message, and audit its creation."""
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
    """Send one validated message into the conversation manager."""
    return process_message(session_id, request.text)


@app.get("/sessions/{session_id}")
def get_session(session_id: str) -> Dict[str, object]:
    """Return the saved memory and message history for an existing session."""
    state = store.get_session(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return state


@app.get("/sessions/{session_id}/audit")
def get_audit(session_id: str) -> Dict[str, object]:
    """Return ordered audit events with JSON detail fields decoded."""
    if store.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Session not found")
    rows = store.get_audit(session_id)
    return {
        "session_id": session_id,
        "audit": [
            {
                "id": row["id"],
                "event_type": row["event_type"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ],
    }


@app.post("/sessions/{session_id}/remediations")
def log_remediation(session_id: str, request: RemediationRequest) -> Dict[str, object]:
    """Log a catalog action and approval decision without executing the action."""
    if store.get_session(session_id) is None:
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
