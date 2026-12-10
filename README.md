# IT Troubleshooting Dialogue Agent

Conversational AI, Assignment 1, Phase I. Project P7.

A chat agent that collects IT symptoms over several turns, remembers which fixes were already tried,
and runs a validated mock system check before it suggests the next fix.

With a language model configured, the model chooses which check to run and which fix to suggest, by
calling tools (function calling); the app checks every call before it runs. With no model, or whenever
the model fails, rules make the same choices, so the agent always works without an API key.

## 1. Purpose

| | |
|---|---|
| Domain | First-line IT troubleshooting for network, performance, printing and software problems |
| Users | Staff or students who report a problem with a registered device |
| Why a conversation | People describe a fault in pieces. The agent asks only for what is missing, and it must not repeat a fix that has already failed |
| Expected benefit | The user gets a first check and a first fix without waiting for a technician, is never told to repeat something already tried, and a technician who takes over gets a complete summary |
| In scope | Collecting symptoms, running a mock system check, suggesting catalogue fixes one at a time, summarising the case, escalating |
| Out of scope | Changing anything on a real device, real ticketing, account or password actions, anything that is not IT troubleshooting |
| Constraints | Python only. Synthetic data only. No action on any real device. Must run with no API key and no network access. One conversation turn at a time |

### How the Problem 7 statement is met

| P7 asks for | How it is met |
|---|---|
| Collect symptoms across turns | Each message adds to a stored case file, and the agent asks only for what is still missing (UC1) |
| Retain previously attempted fixes | Two kinds are stored: fixes the agent suggested, each with its result, and fixes the user says they already tried themselves. Neither is suggested again (UC1, UC6) |
| Invoke a validated mock system-check function | `run_system_check` runs only through the tool gateway, which checks the tool name, the arguments and the state of the case first. With a model configured, the model writes the call and the gateway still checks it (UC3, UC5, N2) |

### Functional requirements

| ID | Requirement | Shown by |
|---|---|---|
| FR1 | Collect the device, the problem type and at least one symptom, asking only for what is missing | UC1, L1 |
| FR2 | Run a system check before the first suggestion, and a second check after a fix fails | UC1, UC2 |
| FR3 | Suggest one catalogue fix at a time, the most relevant to the check results first | UC1, UC4 |
| FR4 | Record whether each suggested fix worked, and never suggest a fix twice | UC1, UC2, UC4 |
| FR5 | Record fixes the user already tried on their own, and never suggest those | UC6 |
| FR6 | Answer "what have we tried" from stored memory | UC2, UC6 |
| FR7 | Escalate with a hand-off summary after three failed fixes, or when no untried fix is left | UC4 |
| FR8 | Refuse invalid input, invalid tool arguments and off-topic requests without changing the case | N1, N2, N3 |
| FR9 | With a model configured, let the model choose the checks and the fix, check every call it makes, and hand the turn to the rules whenever it fails | Live-model evidence, `tests/test_model_decisions.py` |
| FR10 | In a new session, recall what was tried on the same device for the same problem type in earlier sessions, and use it to rank fixes | `tests/test_long_term_memory.py` |
| FR11 | Erase a case on request, erase cases past the retention limit, and keep what the user typed out of the turn log | `tests/test_privacy.py` |
| FR12 | Retry a temporary model failure once, and stop calling a model that keeps failing for a while | `tests/test_model_reliability.py` |

### Measurable success criteria

Results are from the runs recorded in `evidence/` (rules only) and `evidence/model_mode/` (live model,
2026-12-10). The earlier live run of 2026-12-09, made before the device-correction, memory, privacy
and retry changes, is kept in the repository history (`evidence/model_mode/` at commit `1a0bae7`).

| Criterion | Target | Rules only | Live model, 2026-12-09 | Live model, 2026-12-10 |
|---|---|---|---|---|
| Use cases that end in the expected phase with every check met | 6 of 6 | 6 of 6 | 6 of 6 | 6 of 6 |
| Fixes suggested twice in one case | 0 | 0 | 0 | 0 |
| Fixes the user reported as already tried that were suggested anyway | 0 | 0 | 0 | 0 |
| Invalid inputs or invalid tool arguments that changed stored state | 0 | 0 | 0 | 0 |
| Turns from a complete first message to a fix suggestion | 1 | 1 | 1 | 1 |
| Turns with a real choice in which the model chose the tools and the fix | all, unless the provider fails | not applicable | 17 of 17 | 16 of 17 (the provider timed out once and the rules finished that turn) |
| Average time for one turn | under 3 seconds | 0.002 seconds | 2.3 seconds | 5.1 seconds (missed) |
| Average time for a turn in which the model chose a fix | under 5 seconds | not applicable | 3.3 seconds | 6.4 seconds (missed) |

The two live runs made the same 64 model calls with almost the same number of tokens. The difference
in time is the provider's response time: 1.2 seconds per model call on 2026-12-09 and 2.6 seconds on
2026-12-10. The time targets were met in the first run and missed in the second.

The use-case table in the assignment's columns is generated at `evidence/use_cases.md`.

Syllabus mapping:

| Lesson area | What is implemented | Where |
|---|---|---|
| L1 to L3: conversation workflow, controlled output, architecture | Seven-step turn loop, phase policy, fixed reply templates, input guard, output validator. Reliability (Session 3, slide 48): timeouts, one retry with backoff and jitter for a temporary model failure, a circuit breaker, rules as fallback, human hand-off. Privacy by design (Session 3, slide 16): erase on request, no raw text in the log | `src/core/`, `src/extract/model_client.py` |
| L4: tools and function calling | Two allowlisted tools behind a gateway that validates arguments, enforces a call limit and a timeout, and returns structured errors. With a model configured, the model reads a tool card for each tool and chooses which to call and with what arguments, in a ReAct loop with the six safety guards from Session 4 | `src/tools/` |
| L5: memory | A per-session case file in SQLite: device, symptoms, check results, every fix the agent suggested with its outcome, and every fix the user says they already tried. Long-term memory across sessions (Session 5, slide 8): a new case on the same device recalls which fixes worked or failed there before. Privacy controls (Session 5, slide 25): view, erase on request, a retention limit, no raw text in the turn log | `src/memory/` |

Possible Phase II extension (plan only, nothing is built): approved remediation with an audit log.

## 2. Architecture

Code owns the turn loop, the memory, the checks on every tool call, and every reply. A language model
is optional. When one is configured it has two jobs: reading the user's message into a small set of
facts (step 3), and choosing the troubleshooting steps (step 5): which system check to run, when to look
up fixes, and which fix to suggest. Rules do both jobs when there is no model, and take over whenever
the model fails, so the agent runs with no API key.

```
user message
     |
 1   check input ........... src/core/input_guard.py
 2   load state ............ src/memory/store.py                  memory READ
 3   understand turn ....... src/extract/                         model if configured, else rules
 4   record facts .......... src/memory/store.py                  memory UPDATE 1
 5   decide and act ........ src/tools/model_decider.py           model if configured, else
                             src/core/policy.py                   the phase policy (rules);
                             src/tools/gateway.py                 every tool call checked here,
                                                                  memory UPDATE 2 (tool log)
 6   build and check reply . src/core/replies.py, output_validator.py
 7   save turn ............. src/memory/store.py                  memory UPDATE 3
     |
   reply
```

Steps 4 to 7 run in one database transaction. A turn that fails leaves the case file as it was.

```mermaid
flowchart LR
    U[User] --> C["Chat page, terminal chat<br/>or Streamlit page"]
    C -->|POST /chat| API["FastAPI<br/>src/app/main.py"]
    API --> O["Orchestrator<br/>src/core/orchestrator.py"]
    O --> G["1 Input guard"]
    O <-->|"2 READ, then UPDATE 1 to 3"| M["Memory manager<br/>src/memory/store.py"]
    M <--> DB[("SQLite case file")]
    O --> E["3 Extractor<br/>src/extract/"]
    E -. optional .-> LM["Language model"]
    O -->|model configured| MD["5 Model decider<br/>src/tools/model_decider.py"]
    MD -. tool cards, results .-> LM
    O -->|no model, or model failed| P["5 Phase policy<br/>src/core/policy.py"]
    MD -->|model's call| T["5 Tool gateway<br/>src/tools/gateway.py"]
    P -->|policy's call| T
    T --> D[("Synthetic devices<br/>and fix catalogue")]
    O --> R["6 Reply builder and<br/>output validator"]
    R -->|reply| C
```

The two annotated diagrams and the component tables are in [docs/architecture.html](docs/architecture.html).

### Dialogue phases

| Phase | Entered when | Reply actions allowed |
|---|---|---|
| intake | The session starts | `ask_question` |
| diagnose | Device, problem type and one symptom are known | `ask_question` (a system check runs here) |
| suggest | A check has run, or the device did not answer | `suggest_fix`, `ask_question` |
| verify | A suggested fix is waiting for its result | `ask_question` |
| resolved | The user confirms a fix worked | `close` |
| escalated | Three fixes failed, or no untried fix is left | `escalate` |
| any | | `summarise_case`, `decline` |

### Who decides

The model is asked only where there is a real choice. Everywhere else the case allows one step, and the
phase policy takes it without a model call.

| Phase | With a model configured | With no model |
|---|---|---|
| intake | Rules: ask for the first missing detail | Rules |
| diagnose, suggest | **Model**: which check to run, when to look up fixes, which fix to suggest | Rules: the planned check, then the top-ranked fix |
| verify | Rules: ask whether the fix worked | Rules |
| resolved, escalated | Rules: close, or hand over with a summary | Rules |
| any (summary, off-topic) | Rules, from the intent read in step 3 | Rules |

### Tools

| Tool | Arguments | Returns |
|---|---|---|
| `run_system_check` | `device_id` matching `DEV-0000`, `check_type` one of `network`, `dns`, `disk`, `memory_cpu`, `service` | A synthetic reading with a status |
| `get_candidate_fixes` | `category` one of `network`, `performance`, `printing`, `software` | Untried catalogue fixes, most relevant first |
| `suggest_fix` (model only) | `fix_id` from the latest `get_candidate_fixes` result | Ends the model's turn; the app checks the fix before it is suggested |

Structured tool errors: `tool_not_allowed`, `invalid_arguments`, `not_allowed_now`, `tool_limit_reached`,
`unknown_device`, `check_unavailable`, `tool_failed`. Calls the model makes can also be refused with
`repeated_call`, `already_run` (that check already ran on this device) or `no_tool_call`.

### How the model's decisions are made and checked

In the terms of the Session 4 lab:

1. **Tool.** The model reads a card for each tool: a name, when to use it, and an input schema
   (`src/tools/cards.py`). The schemas are built from the gateway's own argument models. Every card also
   asks for a one-sentence `reason`, which is shown as the model's thought.
2. **Function calling.** The model replies with a request: a tool name and JSON arguments. It never
   runs code.
3. **Tool calling.** The app checks the request, runs it through the gateway, and sends the result
   back.
4. **ReAct.** This repeats until the model calls `suggest_fix`. A typical turn takes two model calls:
   a check and a fix lookup together, then the choice of fix.

| Session 4 guard | How it is implemented |
|---|---|
| Iteration limit | At most 4 model calls per turn (`MAX_MODEL_STEPS`) |
| Repetition detection | The same call twice in a turn is refused, and a check that already ran on this device is not run again |
| Tool-failure tracking | After 2 refused or failed calls in a turn the model is stopped (`MAX_REFUSED_MODEL_CALLS`) |
| Timeouts | 10 seconds per model call (a temporary failure is retried once inside the same 10 seconds), 5 seconds per tool call |
| Input validation | The gateway's schemas check every argument; a suggested fix must be in the latest lookup's result |
| Graceful degradation | Whenever the model is stopped or unavailable, the phase policy finishes the turn, with its own tool budget |

## 3. Prerequisites

- Python 3.11 or newer (the pinned FastAPI, Uvicorn and httpx2 need it). Tested with Python 3.12.16 on
  Windows 11.
- No API key, no model and no network access are needed for the default mode.
- Optional: a language model behind an OpenAI-compatible API that supports tool calls (see section 7).

## 4. Setup and installation

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

With `uv`: `uv venv --python 3.12 .venv` then `uv pip install -r requirements.txt`.

## 5. Run commands

| Command | What it does |
|---|---|
| `python run.py chat` | Chat in the terminal. `/case` prints the stored case file, `/forget` erases it and starts a new case, `/quit` ends and saves a transcript to `evidence/transcripts/` |
| `python run.py serve` | Start the API and a demo chat page at http://127.0.0.1:8000 (API docs at `/docs`) |
| `python run.py scenarios` | Run the six use cases, three negative tests and one limitation probe, and rewrite `evidence/` |
| `python -m pytest -v` | Run the unit and end-to-end tests |

There is also an optional Streamlit page, `app.py`, which talks to the same API. Start the API with
`python run.py serve`, then in a second terminal run `pip install -r requirements-streamlit.txt` once and
`python -m streamlit run app.py`. It is not needed for anything else and has no automated tests.

`python run.py scenarios --rules-only` ignores any model settings. `--out FOLDER` writes the evidence
somewhere else, and `--pause SECONDS` waits before each turn for a rate-limited hosted model.

## 6. Expected input and output

### Synthetic devices

The mock system check knows these devices (`src/data/devices.json`). No real machine is described.

| Device ID | What the check finds |
|---|---|
| `DEV-1001` | Wi-Fi warning and a DNS failure |
| `DEV-1002` | Memory and CPU failure, low disk space |
| `DEV-1003` | Print spooler stopped |
| `DEV-1004` | Pending application updates |
| `DEV-1005` | Does not answer checks (`check_unavailable`) |

Any other ID gives `unknown_device`. An ID that is not `DEV-` plus four digits gives `invalid_arguments`.

### Example conversation

Turns 2 and 3 of test UC1 with the rules deciding (real output from
`evidence/transcripts/UC1_network_multi_turn.txt`, timings and fix steps left out):

```
[2] user> It's DEV-1001, running Windows 11
    understood by: rules
    decided by: rules
    tool call: run_system_check(device_id=DEV-1001, check_type=network) -> ok, status=warn
    tool call: get_candidate_fixes(category=network) -> ok, 4 candidate(s): NET-01, NET-03, NET-02, NET-04
    agent (suggest_fix, phase verify)> System check result - network check on DEV-1001: WARN (wifi signal pct 38, packet loss pct 12, gateway reachable yes).
        Suggested fix NET-01: Restart the Wi-Fi adapter (why: the network check raised a warning).
[3] user> I tried that but it still drops
    understood by: rules
    decided by: rules
    tool call: run_system_check(device_id=DEV-1001, check_type=dns) -> ok, status=fail
    tool call: get_candidate_fixes(category=network) -> ok, 3 candidate(s): NET-02, NET-04, NET-03
    agent (suggest_fix, phase verify)> Thanks, I've recorded that NET-01 (Restart the Wi-Fi adapter) did not help.
        System check result - dns check on DEV-1001: FAIL (resolver 10.0.0.53, lookup ok no).
        Suggested fix NET-02: Flush the DNS cache (why: the dns check failed).
```

Turn 3 of the same test with the model deciding (real output from
`evidence/model_mode/transcripts/UC1_network_multi_turn.txt`). It chose not to run another check and
suggested a different fix, giving its reason:

```
[3] user> I tried that but it still drops
    understood by: model
    decided by: model
    model thought: Get candidate network fixes after restarting the Wi-Fi adapter failed.
    tool call: get_candidate_fixes(category=network) -> ok, 3 candidate(s): NET-03, NET-02, NET-04
    model thought: Since restarting the Wi-Fi adapter did not work and the Wi-Fi signal is weak with packet loss, forgetting and rejoining the network is the next best candidate fix.
    model chose: suggest_fix(fix_id=NET-03)
    agent (suggest_fix, phase verify)> Thanks, I've recorded that NET-01 (Restart the Wi-Fi adapter) did not help.
        Suggested fix NET-03: Forget and rejoin the Wi-Fi network (why: the network check raised a warning).
```

### Example API call

```
POST /chat
{"session_id": "<session id>", "message": "The wifi is down on DEV-1001"}
```

Response in rules-only mode (real output, session ID replaced):

```json
{
  "session_id": "<session id>",
  "reply": "System check result - network check on DEV-1001: WARN (wifi signal pct 38, packet loss pct 12, gateway reachable yes).\nSuggested fix NET-01: Restart the Wi-Fi adapter (why: the network check raised a warning).\n1. Turn Wi-Fi off from the system tray or menu bar.\n2. Wait 10 seconds.\n3. Turn Wi-Fi back on and reconnect.\nPlease try it and tell me whether it worked.",
  "action": "suggest_fix",
  "phase": "verify",
  "fix_id": "NET-01",
  "turn_no": 1,
  "extractor": "rules",
  "rejected": null,
  "decider": "rules",
  "decider_note": null,
  "model_steps": [],
  "tool_calls": [
    {"tool": "run_system_check", "args": {"device_id": "DEV-1001", "check_type": "network"}, "ok": true, "error": null, "detail": null, "duration_ms": 1},
    {"tool": "get_candidate_fixes", "args": {"category": "network"}, "ok": true, "error": null, "detail": null, "duration_ms": 1}
  ]
}
```

Other endpoints: `POST /sessions` starts a session, `GET /sessions/{id}` returns the stored case file
(with `device_history` when the device had earlier cases), `DELETE /sessions/{id}` erases the case and
its messages, and `GET /health` reports the mode and, with a model configured, the circuit breaker's
state. In model mode the `/chat` response also carries `decider` and `model_steps` (each step's reason,
tool, arguments and outcome).

### Memory across sessions and privacy

A session is one case. When a new case names a device and a problem type, the memory manager also
reads the fixes tried on that device for that problem type in earlier sessions, with the outcome the
user reported (the latest one counts). Only fix IDs and outcomes are recalled, never earlier
messages. A fix that worked there is suggested first; one that did not help is offered last, because
the cause may differ this time. The first suggestion says what is remembered, for example
`Earlier network cases on DEV-1001: NET-01 Restart the Wi-Fi adapter did not work (2026-12-09); NET-02 Flush the DNS cache worked (2026-12-09).`

| Control | How |
|---|---|
| View | `GET /sessions/{id}`, or `/case` in the terminal chat |
| Erase on request | `DELETE /sessions/{id}`, or `/forget` in the terminal chat. An erased case is also gone from the device history of later cases |
| Retention | Sessions not updated for `HELPDESK_RETENTION_DAYS` days (default 30; 0 keeps everything) are erased when the service starts and whenever a session starts |
| No raw text in logs | The turn log replaces what the user typed (message, symptoms, their own words about fixes they tried) with its length. `HELPDESK_LOG_TEXT=true` keeps the text; the scenario runner turns it on for its own log, whose inputs are synthetic |

## 7. Model mode

Copy `.env.example` to `.env` and set `MODEL_BASE_URL`, `MODEL_NAME` and, for a hosted provider,
`MODEL_API_KEY`. Any OpenAI-compatible chat endpoint that supports tool calls works: `.env.example` has
examples for Google AI Studio (Gemini), a hosted open-source model, and a local Ollama server. `.env` is
in `.gitignore` and must never be committed.

For a model that "thinks" before answering, set `MODEL_REASONING_EFFORT=low`; these short tasks do not
need more, and it keeps each turn fast. `MODEL_DECIDES=false` keeps the model to reading messages and
leaves every decision to the rules, which is useful for comparing the two.

Reading the message (step 3):

- One model call per turn, with a 10 second timeout.
- The reply is checked against the facts schema (`src/extract/schemas.py`). A device ID is accepted
  only if the same ID is literally in the user's text.
- On a timeout, a rate limit, a bad reply, a bad setting or any other error, the rules read the
  message instead and the turn log records why.
- A temporary failure (HTTP 429 or 5xx, or a refused connection) is first retried once, after
  0.25 to 0.75 seconds (backoff with jitter) or the provider's `Retry-After` if that is under 2
  seconds. The retry fits inside the same 10 seconds; a timeout is not retried.
- After three failed calls in a row the circuit breaker opens: for 60 seconds the provider is not
  called and the rules take over at once (`model paused ... (circuit open)` in the turn log). After
  the pause one trial call decides whether the model is used again. Both steps share the breaker.
- A message the model marks as out of scope, or as a request for a summary, never changes the case.
- Code checks two more things the model tends to get wrong: a reply that only reports on the fix
  ("it still drops") is not stored as a new symptom, and a short acknowledgement ("ok thanks") is
  never treated as off-topic.

Choosing the steps (step 5), only in the diagnose and suggest phases:

- The model gets the case file and three tool cards, and works as described in "How the model's
  decisions are made and checked" in section 2. Usually two model calls; at most four.
- The reply text is still a fixed template filled from the case file; the model chooses, it does not
  write what the user reads.
- If the model fails, is unavailable, or makes two calls the app refuses, the rules finish the turn.
  The transcript then says `decided by: rules (model stopped: ...)`.

Only the user's message and the synthetic case details are sent to the provider.

Model mode was run live twice against Google AI Studio with `gemini-flash-lite-latest`, the model
reading every message and choosing the tools. Both runs passed all ten scenarios. The latest run, on
2026-12-10 with the current code, is in `evidence/model_mode/`. The run of 2026-12-09, made before the
device-correction, memory, privacy and retry changes, is in the repository history at commit `1a0bae7`.

| | 2026-12-09 | 2026-12-10 |
|---|---|---|
| Scenarios passed | 10 of 10 | 10 of 10 |
| Saved turns with a real choice, decided by the model (the others had only one possible step) | 17 of 17 | 16 of 17; on one the provider timed out and the rules finished the turn |
| Of those, turns where the model chose a different check or fix from the rules | 7 | 8 |
| Messages read by the model | 32 of 33; the provider answered 503 once and the rules read that message | 33 of 33 |
| Model calls retried after a temporary failure | retries did not exist yet | 1, which then succeeded |
| Tool calls that failed with the error the scenario is built to trigger | 3 | 3 |
| Average time for a turn (slowest) | 2.3 s (4.2 s) | 5.1 s (13.0 s) |
| Average time for a turn in which the model chose a fix (about three model calls) | 3.3 s | 6.4 s |
| Model calls; input and output tokens | 64; 49,772 and 4,363 | 64; 48,697 and 4,306 |
| Average time per model call | 1.2 s | 2.6 s |

Each different choice came with a stated reason. In both runs, for a laptop that is slow to start, the
model suggested disabling startup programs rather than closing browser tabs. The three failed tool
calls are an unknown device, a device that does not answer and a malformed ID, and each was handled as
designed. The two runs did the same work, about 1,500 input and 130 output tokens a turn; the second was
slower because each call to the provider took about twice as long. To repeat it:

```
python run.py scenarios --out evidence/model_mode --pause 12
```

`--pause 12` waits twelve seconds before each turn, to stay inside a free tier's requests-per-minute
limit. Each transcript states the mode that produced it. Both model jobs are also covered by tests
against a local stand-in for the API (`tests/test_model_client.py`, `tests/test_model_decisions.py`),
which need no key.

## 8. Tests and evidence

| File | Contents |
|---|---|
| `evidence/use_cases.md` | The use-case table in the assignment's columns, written from the scenarios that were run |
| `evidence/test_results.md` | One row per test: input, expected result, actual result, pass or fail, link to the transcript |
| `evidence/transcripts/` | The unedited conversation, who decided each turn, the model's steps, tool calls and final case file for each test |
| `evidence/turn_log.jsonl` | One JSON line per turn: extracted facts, decider, model steps, action, tool calls, model calls and tokens, timing |
| `evidence/pytest_output.txt` | Output of `python -m pytest -v` |

The same files exist under `evidence/model_mode/` for the latest live model run (2026-12-10).

Scenario results from the last runs:

| ID | Scenario | Covers | Rules only | Live model |
|---|---|---|---|---|
| UC1 | Network problem solved over several turns | L4, L5, multi-turn context | PASS | PASS |
| UC2 | Performance problem with a "what have we tried" question | L5 summary from memory, L4 | PASS | PASS |
| UC3 | Printing problem where the first device ID is unknown | L4 tool failure, L5 | PASS | PASS |
| UC4 | Software problem escalated after three failed fixes | L5 hand-off summary, L4 | PASS | PASS |
| UC5 | Device does not answer the system check | L4 tool failure | PASS | PASS |
| UC6 | User has already tried two fixes on their own | L5 fixes the user reports, L4 | PASS | PASS |
| N1 | Empty, oversized, symbol-only and non-text input | Input validation | PASS | PASS |
| N2 | Malformed device ID | L4 argument validation | PASS | PASS |
| N3 | Out-of-scope requests in the middle of a case | Controlled output, state untouched | PASS | PASS |
| L1 | Symptom described with words the rules do not know | Known limitation of the rules | FAIL (known limitation) | PASS |

Some checks name the exact check or fix the rules choose, for example "suggests NET-01". When the
model decides it may reasonably choose differently, so those checks are skipped in the live-model run
and marked `[SKIP]` in its transcripts; every scenario also has checks that hold in both modes.

These files are regenerated by the commands in section 5. Nothing in `evidence/` is written by hand.

`tests/test_review_findings.py` holds the regression tests for the fifteen issues found in the code
review of 2026-12-08, numbered as in that review.

## 9. Limitations

These are observed behaviours of the current build.

- **Keyword coverage.** In rules-only mode the problem type is recognised from fixed keyword lists.
  "My machine takes ages to do anything" is not classified, so the agent has to ask (test L1). With
  a model configured, the same message is classified at once.
- **Unlisted off-topic messages.** Out-of-scope requests are caught by a short pattern list. An
  off-topic question that is not on the list is stored as a problem description and the agent asks
  which type of problem it is.
- **Reading whether a fix worked.** The result is read from fixed phrases. An unclear reply such as
  "ok", "perfect, thanks" or "it's a bit better" counts as no answer, and the agent asks again. A
  reply outside the phrase lists can still be misread.
- **Recognising fixes the user already tried.** Statements such as "I already restarted the router" are
  found with fixed patterns and matched to catalogue fixes by phrase lists in `src/data/fixes.json`. A
  statement that matches no fix is kept word for word, but then no catalogue fix is ruled out by it.
- **Questions about a fix are not answered.** If the user asks how to do a step, or says a step could
  not be carried out, the agent only asks again whether the fix worked.
- **No way out when information is missing.** A user who cannot give a device ID, or cannot choose
  one of the four problem types, is asked again on every turn. There is no "pass me to a technician"
  request.
- **One problem and one device per session.** The first device and problem type stated are kept. A
  second problem mentioned later is stored as a symptom of the first.
- **Long-term memory is narrow.** Only the fixes the agent suggested in earlier sessions, and their
  outcomes, are recalled, and only for the same device and problem type. Symptoms, check readings and
  fixes the user tried on their own are not carried over. There is no authentication, so anyone who
  knows a device ID can see that device's earlier fixes in the reply.
- **Privacy controls cover view, erase and expiry.** A case cannot be edited, and export is the JSON
  from `GET /sessions/{id}`. The database keeps each message until its case is erased or expires,
  because recent turns are part of the context. The turn log keeps the model's one-line reason for
  each step, which can repeat the user's words. With a model configured, messages go to its provider.
- **One retry, one breaker per process.** A temporary model failure is retried once only. The
  breaker's state is kept in memory, so restarting the service closes it.
- **Device ID wording.** Only the `DEV` prefix is recognised. "device 1001" is not read as an ID.
- **Synthetic tools.** The system check returns fixed readings from a JSON file, and the catalogue
  holds 15 fixes. No real device is contacted or changed.
- **A tool that times out is abandoned, not stopped.** Python cannot cancel a running thread. The
  call is reported as unavailable and left to finish on a background thread.
- **Model mode was run against one provider and one model.** Other models may read messages and choose
  tools differently. A hosted model can also be slow or unavailable: in testing, `gemini-flash-latest`
  took 7 to 30 seconds and returned 503 errors, which is why the lite model is the documented choice.
  When a call fails or times out, the rules do that job instead.
- **The model's choices are not repeatable.** The same conversation can lead the model to a different
  check or fix on another run. Every choice is still checked, and the rules-only evidence is fully
  repeatable.
- **The model decides only during diagnosis.** It chooses checks and fixes; asking for missing details,
  asking whether a fix worked, closing and escalating stay with the rules, because only one step is
  possible there. It never writes the reply text.
- **Model turns are slower, and their speed depends on the provider.** A turn in which the model
  chooses a fix needs about three model calls in all. Such a turn took 3.3 seconds on average in the
  live run of 2026-12-09 and 6.4 seconds on 2026-12-10, when each provider call took about twice as
  long; the slowest turn took 13 seconds. On the second day the time targets in section 1 were missed.
- **Escalation is a summary.** No ticket is created in any real system.
- **Single-user demo.** Turns are handled one at a time across all sessions, so a slow model call
  makes other sessions wait. There is no authentication.
- **The demo page has no automated test.** Its JavaScript was checked by reading only.
- **English only.**

## 10. Repository layout

```
run.py                  single entry point (chat, serve, scenarios)
app.py                  optional Streamlit page (needs requirements-streamlit.txt)
requirements.txt        pinned dependencies
.env.example            optional model settings, placeholders only
src/
  config.py             limits and settings
  app/                  terminal chat, FastAPI service, demo page, scenario runner
  core/                 input guard, orchestrator, phase policy, reply builder, output validator
  extract/              rule-based extractor, optional model client, facts schema
  memory/               SQLite schema and memory manager
  tools/                tool gateway, tool cards, model decider, mock system check, fix catalogue
  data/                 synthetic devices and fixes
tests/                  unit and end-to-end tests
evidence/               generated transcripts, test results and logs
docs/                   architecture page
report/                 the Phase I report PDF goes here
CONTRIBUTIONS.md        team ownership, contribution matrix, AI-tool disclosure
STREAM_LINK.txt         Microsoft Stream video link
```

## 11. Team ownership

Each area is a separate folder with its own tests. Names, registration numbers, commit IDs and video
timestamps are recorded in [CONTRIBUTIONS.md](CONTRIBUTIONS.md).

| Area | Code | Tests |
|---|---|---|
| Conversation flow | `src/app/`, `app.py`, `src/core/orchestrator.py`, `src/core/policy.py`, `src/core/input_guard.py` | `test_orchestrator.py`, `test_api.py`, `test_input_guard.py` |
| Memory (L5) | `src/memory/` | `test_memory.py`, `test_long_term_memory.py`, `test_privacy.py` |
| Tools (L4) | `src/tools/` (gateway, tool cards, model decider), `src/data/` | `test_tools.py`, `test_model_decisions.py` |
| Understanding and replies | `src/extract/`, `src/core/replies.py`, `src/core/output_validator.py`, `src/app/scenarios.py` | `test_rules_extractor.py`, `test_model_client.py`, `test_model_reliability.py`, `test_policy_validator.py`, `test_scenarios.py` |

`test_reported_fixes.py` and `test_review_findings.py` cut across all four areas.

## 12. Repository history

This repository first held a smaller version of the agent, in which the user had to ask for a
diagnostic by keyword. That backend was replaced by the current one in December 2026. The approval
step and audit log from the earlier version belong to the planned Phase II extension, so they were
taken out of Phase I and are kept on the branch `phase-2-preview`.
