"""Terminal chat client. Runs the same orchestrator the API uses.

    python run.py chat            start a chat and save the transcript on exit
    python run.py chat --no-save  do not write a transcript

Commands inside the chat: /case shows the stored case file, /forget erases
the case and starts a new one, /quit ends.
"""
from __future__ import annotations

import argparse
import json
import platform
from datetime import datetime
from typing import List, Optional, Tuple

import config
from app import transcript
from core import replies
from core.orchestrator import Orchestrator, TurnResult
from extract import extractor


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="run.py chat", description="Chat with the IT troubleshooting agent.")
    parser.add_argument("--no-save", action="store_true", help="do not save a transcript when the chat ends")
    args = parser.parse_args(argv)

    orchestrator = Orchestrator()
    session_id = orchestrator.start_session()
    mode = extractor.mode_label()
    started = datetime.now()

    print("IT Troubleshooting Dialogue Agent")
    print(f"Session {session_id} | mode: {mode}")
    print("Commands: /case shows the stored case file, /forget erases it and starts again, /quit ends the chat.")
    print()
    print(f"agent> {replies.GREETING}")

    exchanges: List[Tuple[str, TurnResult]] = []
    while True:
        try:
            text = input("you> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        command = text.strip().lower()
        if command in ("/quit", "/exit", "quit", "exit"):
            break
        if command == "/case":
            print(json.dumps(orchestrator.case_summary(session_id), indent=2))
            continue
        if command == "/forget":
            # Erase on request: the stored case, and the messages this client
            # was holding for the transcript, so nothing of it is saved later.
            orchestrator.forget_session(session_id)
            exchanges.clear()
            session_id = orchestrator.start_session()
            print("Your case and its messages have been erased. A new case has started.")
            print(f"Session {session_id}")
            print(f"agent> {replies.GREETING}")
            continue
        result = orchestrator.handle_turn(session_id, text)
        for line in transcript.trace_lines(result):
            print(line)
        print(f"agent [{result.reply.action.value}, phase {result.phase}]> {result.reply.message}")
        exchanges.append((text, result))

    if exchanges and not args.no_save:
        header = [
            "Manual chat session (terminal client)",
            f"Started: {started.isoformat(timespec='seconds')} | Session: {session_id}",
            f"Mode: {mode} | Python {platform.python_version()}",
            "Unedited program output, written by: python run.py chat",
        ]
        name = f"cli_{started.strftime('%Y%m%d_%H%M%S')}_{session_id}.txt"
        path = transcript.save(
            config.EVIDENCE_DIR / "transcripts" / name,
            transcript.render(header, replies.GREETING, exchanges, orchestrator.case_summary(session_id)),
        )
        print(f"Transcript saved to {path}")
    return 0
