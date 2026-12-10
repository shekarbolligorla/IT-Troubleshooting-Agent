"""FastAPI service: a thin HTTP layer over the orchestrator.

    POST /sessions            start a session
    POST /chat                send one message, get one reply
    GET  /sessions/{id}       read the stored case file
    DELETE /sessions/{id}     erase the case file and its messages
    GET  /health              mode and status
    GET  /                    a minimal chat page for demonstrations
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

import config
from core import replies
from core.orchestrator import Orchestrator, UnknownSessionError
from extract import extractor, model_client

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    # Length is deliberately generous here: the input guard applies the real
    # 1,000 character limit and answers with a fixed reply.
    message: str = Field(max_length=20000)


class ToolCallOut(BaseModel):
    tool: str
    args: Dict[str, Any]
    ok: bool
    error: Optional[str] = None
    detail: Optional[str] = None
    duration_ms: int


class ModelStepOut(BaseModel):
    """One tool call the model asked for, and what the app did with it."""

    thought: Optional[str] = None  # the model's reason for the call
    tool: Optional[str] = None
    args: Dict[str, Any] = Field(default_factory=dict)
    outcome: str  # "ok", "chosen", or the error code that refused or failed the call
    detail: Optional[str] = None
    result_index: Optional[int] = None  # position in tool_calls, when the gateway ran it


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    action: str
    phase: str
    fix_id: Optional[str] = None
    turn_no: Optional[int] = None
    extractor: Optional[str] = None
    rejected: Optional[str] = None
    decider: Optional[str] = None  # who chose the action: "model" or "rules"
    decider_note: Optional[str] = None
    model_steps: List[ModelStepOut] = Field(default_factory=list)
    tool_calls: List[ToolCallOut] = Field(default_factory=list)


class SessionResponse(BaseModel):
    session_id: str
    greeting: str
    mode: str


def create_app(orchestrator: Optional[Orchestrator] = None) -> FastAPI:
    app = FastAPI(title="IT Troubleshooting Dialogue Agent", version="1.0.0")
    state: Dict[str, Optional[Orchestrator]] = {"orchestrator": orchestrator}
    init_lock = threading.Lock()

    def get_orchestrator() -> Orchestrator:
        # Created on first use, so importing this module never opens the
        # database. Handlers run in a thread pool, so the first use is guarded:
        # two requests arriving together must not build two orchestrators.
        if state["orchestrator"] is None:
            with init_lock:
                if state["orchestrator"] is None:
                    state["orchestrator"] = Orchestrator()
        return state["orchestrator"]

    app.state.get_orchestrator = get_orchestrator

    @app.get("/health")
    def health() -> Dict[str, str]:
        body = {"status": "ok", "mode": extractor.mode_label()}
        if config.model_settings() is not None:
            # closed: the model is used; open: paused after repeated failures; half-open: next call is a trial.
            body["model_circuit"] = model_client.BREAKER.state()
        return body

    @app.post("/sessions", response_model=SessionResponse)
    def start_session() -> SessionResponse:
        session_id = get_orchestrator().start_session()
        return SessionResponse(session_id=session_id, greeting=replies.GREETING, mode=extractor.mode_label())

    @app.post("/chat", response_model=ChatResponse)
    def chat(request: ChatRequest) -> ChatResponse:
        try:
            result = get_orchestrator().handle_turn(request.session_id, request.message)
        except UnknownSessionError:
            raise HTTPException(status_code=404, detail="Unknown session. Start one with POST /sessions.")
        return ChatResponse(
            session_id=request.session_id,
            reply=result.reply.message,
            action=result.reply.action.value,
            phase=result.phase,
            fix_id=result.reply.fix_id,
            turn_no=result.turn_no,
            extractor=result.extractor,
            rejected=result.rejected,
            decider=result.decider,
            decider_note=result.decider_note,
            model_steps=[ModelStepOut(**step.to_dict()) for step in result.decision_steps],
            tool_calls=[
                ToolCallOut(
                    tool=call.tool,
                    args=call.args,
                    ok=call.ok,
                    error=call.error,
                    detail=call.detail,
                    duration_ms=call.duration_ms,
                )
                for call in result.tool_calls
            ],
        )

    @app.get("/sessions/{session_id}")
    def read_case(session_id: str) -> Dict[str, Any]:
        case = get_orchestrator().case_summary(session_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Unknown session.")
        return case

    @app.delete("/sessions/{session_id}")
    def forget_case(session_id: str) -> Dict[str, Any]:
        # Erase on request (Session 5, slide 25): the case file and every message of the session.
        if not get_orchestrator().forget_session(session_id):
            raise HTTPException(status_code=404, detail="Unknown session.")
        return {"session_id": session_id, "deleted": True}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    return app


app = create_app()
