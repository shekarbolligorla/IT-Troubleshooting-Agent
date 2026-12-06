# P7 — IT Troubleshooting Dialogue Agent

## 1. Purpose

This project implements Assignment 1 Phase I Project P7: a Streamlit conversational
UI backed by a FastAPI service that collects IT symptoms over multiple turns,
remembers prior fixes, invokes validated deterministic mock system-check functions,
and records approved remediation decisions in SQLite audit logs.

Repository: https://github.com/shekarbolligorla/conversational_ai

The implementation uses only synthetic data and mock checks. It has **no shell,
network-administration, registry, printer-control, or operating-system side effects**.

## 2. Architecture

- `app/main.py`: API routes, controlled response rules, intent classification,
  fact extraction, goal/action loop and remediation audit endpoints.
- `streamlit_app.py`: chat UI that calls the FastAPI backend and shows approval/audit boundaries.
- `app/diagnostics.py`: validated allowlisted mock diagnostics for Wi-Fi, printer,
  slow-computer/disk, application crash, login, VPN and DNS.
- `app/state_store.py`: SQLite session state, message/audit persistence and
  remediation-action records.
- `tests/test_app.py`: 15 checks covering the five scenarios, memory, diagnostics,
  remediation audit, negative inputs and the local response-time target.
- `demo/run_scenarios.py`: executable end-to-end scenario demonstration.

## 3. Prerequisites

- Python 3.11 or newer
- The packages listed in `requirements.txt`

## 4. Setup

```powershell
cd C:\Mtech\Sem3\ConversationalAI\Assignment1
python -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Do not add secrets to `.env`; the project requires none.

## 5. Run the API and Streamlit UI

Start the FastAPI backend in Terminal 1:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8017
```

Start the Streamlit chat in Terminal 2:

```powershell
python -m streamlit run streamlit_app.py
```

Open the URL printed by Streamlit, usually `http://localhost:8501`.
FastAPI's interactive Swagger UI is at `http://127.0.0.1:8017/docs`.

Representative flow:

1. `POST /sessions`
2. `POST /sessions/{session_id}/messages` with
   `{"text":"My laptop has no internet over Wi-Fi."}`
3. Send another turn such as
   `{"text":"Yes, I restarted the router."}`
4. Send `{"text":"Check Wi-Fi status."}`
5. Inspect `GET /sessions/{session_id}` and `GET /sessions/{session_id}/audit`.
6. Optionally call `POST /sessions/{session_id}/remediations` with
   `{"action_id":"wifi-restart-adapter","approved":true}`.

## 6. Run Tests and Demo

```powershell
python -m pytest -q --import-mode=importlib tests\test_app.py
python demo/run_scenarios.py
```

The explicit test path avoids accidentally collecting tests from any unrelated
nested checkout in the workspace. The test suite covers all five use cases and
negative/edge cases for empty input, random text, unsupported tool input,
unsupported remediation and missing sessions. The demonstration runs five
distinct scenarios and two negative inputs; its transcript and SQLite database
are written under `evidence/`.

## 7. SQLite Data

The default database is `data/assignment.db`. Tables include `sessions`,
`audit_logs`, and `remediation_actions`. Delete the database to start fresh.
No personal or credential data should be entered.

## 8. Current Limitations

- The tool is deterministic and synthetic, not an OS probe.
- Text intent extraction is keyword/rule based and may miss ambiguous phrasing.
- Remediations are instructions and audit records; they are not executed.
- Diagnostics return synthetic classroom values, not real system state.
- There is no external LLM, semantic retrieval or real authentication.
- These omissions are intentional Phase I boundaries for P7.

## 9. Team Ownership Template

Member names and BITS IDs are included in `CONTRIBUTIONS.md` and the report.
The group ID and coordinator designation remain to be confirmed. Each member must
fill in their actual source ownership, test/review artifact, individual commit ID,
technical challenge, video timestamp and AI-use declaration. The current integrated
baseline commit is not evidence of four individual contributions.

The Microsoft Stream link is currently pending recording upload. Add the real
institutional-access URL to `STREAM_LINK.txt` and the report after uploading and
testing playback permissions.
