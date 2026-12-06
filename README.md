# P7 — IT Troubleshooting Dialogue Agent

## 1. Purpose

This project implements Assignment 1 Phase I Project P7: a Streamlit conversational
UI backed by a FastAPI service that collects IT symptoms over multiple turns,
remembers prior fixes, invokes validated deterministic mock checks, and records
approved remediation decisions in SQLite audit logs.

Repository: https://github.com/shekarbolligorla/conversational_ai_assig_p7

The implementation uses only synthetic data and mock checks. It has **no shell,
network-administration, registry, printer-control, or operating-system side effects**.

## 2. Architecture and project flow

The UI, API, response rules, diagnostic tool, and persistent memory are separate
components. The diagram shows how a user message travels through them:

![P7 architecture and project flow](docs/architecture.png)

The same flow is represented below in Mermaid, which GitHub renders as a diagram:

```mermaid
flowchart LR
    U[User] --> UI["Streamlit UI<br/>app.py"]
    UI -->|HTTP request| API["FastAPI routes and orchestrator<br/>src/conversation_manager.py"]
    API --> RE["Response engine<br/>src/response_engine.py"]
    RULES["Issue rules<br/>data/issue_mapping.json"] --> RE
    API <-->|read/write state and audit| STORE["SQLite manager<br/>src/memory_manager.py"]
    STORE <-->|SQLite| DB[("memory/session.db")]
    API -->|only when diagnosis is requested| TOOL["Validated mock checks<br/>src/diagnostics.py"]
    TOOL -->|synthetic result| API
    API -->|reply and updated state| UI
    UI --> U
```

### What happens during a conversation

1. `app.py` creates a conversation through the FastAPI service and displays the welcome message.
2. Each user turn is sent to `src/conversation_manager.py`.
3. `src/response_engine.py` reads `data/issue_mapping.json` to identify a supported service and extract recognized symptoms or attempted fixes.
4. `src/memory_manager.py` saves the updated conversation state and audit events in SQLite.
5. If the user asks for a diagnostic, the API validates the request and calls `src/diagnostics.py`. The check returns synthetic data only; it does not inspect or change the device.
6. The API returns its reply and updated state to the UI. Suggested remediation is only logged after explicit approval and is never executed.

### Example conversation

The bot uses deterministic responses, so the example below is shortened to show
the important state changes:

**User:** My Wi-Fi isn't working.

**Bot:** I identified the Wi-Fi issue and retained the symptom. No attempted fix is recorded yet.

**User:** Yes, I restarted the router.

**Bot:** I retained `Restarted router/modem` as an attempted fix. You can ask me to run a diagnostic.

**User:** Check Wi-Fi status.

**Bot:** The mock result is `router_restart_already_attempted`. The restart is already in the conversation history, so the agent does not recommend repeating it. The result is synthetic and has no device side effects.

The current UI's exact wording differs slightly from the shortened example; see
[`evidence/transcripts/scenario-transcript.txt`](evidence/transcripts/scenario-transcript.txt)
for a complete executed conversation.

## Project layout

```text
app.py                           Streamlit UI entry point
requirements.txt
README.md
memory/
  session.db                     Created at runtime; ignored by Git
data/
  issue_mapping.json             Data-driven issue and remediation rules
src/
  memory_manager.py              SQLite session and audit persistence
  diagnostics.py                 Validated synthetic diagnostic functions
  response_engine.py             Classification and fact extraction
  conversation_manager.py        FastAPI routes and conversation orchestration
tests/
  test_app.py                    Executable automated tests
  test_cases.md                  Human-readable test map
demo/
  run_scenarios.py               Five use cases and two negative inputs
evidence/
  screenshots/                   Genuine UI screenshots (capture before submission)
  transcripts/                   Executed conversation transcript
  test-results/                  Saved test-run output
  demo.db                        Synthetic SQLite demo records
docs/
  architecture.png               Project-flow diagram
  generate_report.py              Reproducible report source
```

The API creates `memory/session.db` the first time it starts. Issue-classification
and action mappings are read from `data/issue_mapping.json`, keeping project rules
separate from the Python conversation flow.

### Folder and file guide

| Path | Purpose |
|---|---|
| [`app.py`](./app.py) | Streamlit entry point: renders chat, session controls, and the explicit approval checkbox. |
| [`src/`](./src/) | Backend implementation modules used by the API. |
| [`src/conversation_manager.py`](./src/conversation_manager.py) | FastAPI endpoints and the turn-by-turn orchestration flow. |
| [`src/response_engine.py`](./src/response_engine.py) | Rule-based service classification, symptom/fix extraction, and approved-action lookup. |
| [`src/diagnostics.py`](./src/diagnostics.py) | Validates diagnostic arguments and dispatches allowlisted synthetic checks. |
| [`src/memory_manager.py`](./src/memory_manager.py) | Creates and reads/writes session, audit, and remediation records in SQLite. |
| [`data/`](./data/) | Rule/configuration data, not runtime database files. |
| [`data/issue_mapping.json`](./data/issue_mapping.json) | Service keywords, symptom phrases, and mappings to approved remediation descriptions. |
| [`memory/`](./memory/) | Location for the runtime `session.db`; the database is generated locally and ignored by Git. `.gitkeep` only preserves the folder in the repository. |
| [`tests/`](./tests/) | Automated regression tests and their human-readable test case map. |
| [`demo/`](./demo/) | Reproducible five-scenario demonstration; writes the transcript and a separate synthetic demo database under `evidence/`. |
| [`evidence/`](./evidence/) | Test output, executed scenario transcript, synthetic demo database, and a place for genuine screenshots. Screenshots still need to be captured before final submission. |
| [`docs/`](./docs/) | Architecture diagram and the Python source used to generate the technical report. |
| [`requirements.txt`](./requirements.txt) | Python packages needed to run the API, UI, and tests. |
| [`.env.example`](./.env.example) | Optional environment-variable examples; it is not loaded automatically and must contain no secrets. |
| [`.gitignore`](./.gitignore) | Excludes local environments, caches, and runtime SQLite databases from Git. |

## 3. Prerequisites

- Python 3.11 or newer
- The packages listed in `requirements.txt`

## 4. Setup

```powershell
cd C:\Mtech\Sem3\ConversationalAI\Assignment1
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

No `.env` file is required. The app uses local defaults; `.env.example` documents
optional environment variables but is not loaded automatically.

## 5. Run the API and Streamlit UI

Start the FastAPI backend in Terminal 1:

```powershell
python -m uvicorn src.conversation_manager:app --reload --host 127.0.0.1 --port 8017
```

Start the Streamlit chat in Terminal 2:

```powershell
python -m streamlit run app.py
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
New-Item -ItemType Directory -Force .\evidence\test-results, .\evidence\transcripts | Out-Null
python -m pytest -q --import-mode=importlib tests\test_app.py
python .\demo\run_scenarios.py
```

The explicit test path avoids accidentally collecting tests from any unrelated
nested checkout in the workspace. The test suite covers all five use cases and
negative/edge cases for empty input, random text, unsupported tool input,
unsupported remediation and missing sessions. The demonstration runs five
distinct scenarios and two negative inputs; its transcript and SQLite database
are kept under `evidence/transcripts/` and `evidence/`, respectively.
For a quick mapping from each requirement to its executable test, see
[`tests/test_cases.md`](tests/test_cases.md).

## 7. SQLite Data

The default database is `memory/session.db`. Tables include `sessions`,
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
