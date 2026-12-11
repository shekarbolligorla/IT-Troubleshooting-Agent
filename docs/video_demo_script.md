# Video demo script: IT Troubleshooting Dialogue Agent (Group 102, P07)

Dec 11, 2026 · Perla Harish

## Recording plan

One continuous screen-and-voice recording of about 17.5 minutes, inside the brief's 12 to 20 minute limit. Each member introduces themselves, explains and runs their own code, runs their own tests, and describes one technical challenge they solved. Everything up to Shekar's segment runs in rules-only mode so the answers are the same on every take; Shekar switches the live model on for his segment.

| # | Time (mm:ss) | Presenter | What the segment shows | Mode |
| --- | --- | --- | --- | --- |
| 1 | 00:00 to 02:00 | Coordinator | Team, project P07, problem, architecture, repository tour, startup | Rules only |
| 2 | 02:00 to 05:30 | Perla Rajesh | Conversation flow: orchestrator, phase policy, input guard, API | Rules only |
| 3 | 05:30 to 09:00 | Sukanya Yadav | Understanding and replies: extractor, reply builder, output validator, scenario runner | Rules only |
| 4 | 09:00 to 12:30 | Perla Harish | Memory (L5): case file, long-term memory, privacy, model retry | Rules only |
| 5 | 12:30 to 16:00 | Bolligorla Shekar | Tools (L4): gateway, tool cards, model decider, synthetic data | Live model |
| 6 | 16:00 to 17:30 | Coordinator | Full test suite, evidence files, limitations, Phase II plan, sign-off | Rules only |

The order follows one turn through the system: input and flow, then understanding, then memory, then the tool calls. Shekar goes last among the members so the model is switched on only once.

How to read each segment below: **Show** lists what goes on screen, in order. **Say** is the spoken script, to put in your own words. Lines marked *suggested* are drawn from the code and must be replaced with your own experience if it differs; say only what is true for you.

## Before you record

Do these on the recording machine, in the repository folder, in this order. Commands are for Windows PowerShell.

- [ ] Pull the latest `main` and activate the environment: `git checkout main`, `git pull`, `.venv\Scripts\Activate.ps1`.
- [ ] Start from an empty database, so long-term memory shows only what happens on camera: `Remove-Item helpdesk.db -ErrorAction SilentlyContinue`.
- [ ] Switch to rules-only mode by moving the model settings aside: `Rename-Item .env .env.model`. Shekar renames it back in his segment.
- [ ] Run the full suite once: `python -m pytest -q`. On Windows, `test_a_refused_connection_is_retried` fails because Windows takes about 2 seconds to refuse a local connection. Either merge the one-line fix (`MODEL_TIMEOUT_S` from `"3"` to `"6"` in that test) before recording, or have Harish say what it is when it appears.
- [ ] Check the model key works before Shekar's segment: with `.env` in place, `python run.py chat --no-save`, send one message, and look for `understood by: model`. Then rename it back to `.env.model`.
- [ ] Close every window that shows a secret: the `.env` file, browser tabs with API keys, chat apps. Never open `.env` on camera.
- [ ] Open VS Code on the repository with the Explorer visible, and two PowerShell terminals in the repository folder: one for the server, one for commands.
- [ ] Set the editor and terminal font to at least 16 px so code is readable in the recording.
- [ ] Each member: have your files and functions ready to open with Ctrl+P (file) and Ctrl+Shift+O (function), as listed in your segment.
- [ ] Rehearse once with a timer. If a segment runs long, cut code reading before cutting the live run or the tests: the brief marks execution and explanation.
- [ ] Each member says their own name and registration number on camera at the start of their segment; the brief requires every member to be individually identified.

## Segment 1: Introduction (coordinator, 00:00 to 02:00)

**Show**

1. `README.md` open in VS Code at the top (project title and the "How the Problem 7 statement is met" table).
2. `docs/architecture.html` opened in the browser: Figure 1, then scroll to Figure 2.
3. The VS Code Explorer with `src/` expanded: `app`, `core`, `extract`, `memory`, `tools`, `data`; then `tests/`, `evidence/`, `docs/`, `report/`.
4. Terminal 1: `python run.py serve`. Wait for "Uvicorn running on http://127.0.0.1:8000".
5. Browser: `http://127.0.0.1:8000/health` (mode: rules only), then `http://127.0.0.1:8000` (the chat page with the case-file panel).

**Say**

"Hello. We are Group 102 of Conversational AI, and this is our Phase I project, P07, the IT Troubleshooting Dialogue Agent. The four of us are Perla Rajesh, Perla Harish, Bolligorla Shekar and Sukanya Yadav, and I'm [name], the group coordinator. Our project number comes from the formula in Appendix A: the last four digits of our IDs add up to 21,956, which is 6 mod 50, so P equals 7.

The problem: people report IT faults in pieces. A symptom first, the device later, then a fix they already tried. A one-shot FAQ answer loses that context and repeats fixes that already failed. Our agent keeps a case file across turns, asks only for what is missing, runs a validated mock system check, and suggests one untried fix at a time.

Our two capabilities are L4, tools and function calling, and L5, memory. Figure 1 shows the architecture: a FastAPI service where every message passes an input guard, an orchestrator and an output validator. The orchestrator calls three modules: memory in SQLite, an extractor that reads the message, and a tool gateway in front of synthetic device data. A language model is optional. Figure 2 shows one turn in seven steps, and where the case file is read and updated.

The code is split into one folder per area, and each of us owns one. Tests are in `tests`, and every executed scenario is saved in `evidence`. I'll start the service. The health check says rules only: we start without a model, so every answer you see is repeatable. Over to Rajesh."

## Segment 2: Perla Rajesh, conversation flow (02:00 to 05:30)

**Show: code (about 1:15)**

1. `src/app/main.py`: the routes `POST /sessions`, `POST /chat`, `GET /sessions/{session_id}`, `GET /health`, `GET /`.
2. `src/core/orchestrator.py`, `Orchestrator.handle_turn`: scroll past the comments `# step 1` to `# step 7`, and point at `with self.store.transaction():`.
3. Same file, `_decide_and_act`: the model path in the diagnose and suggest phases, `_rules_decide` otherwise.
4. `src/core/policy.py`: `current_phase`, `missing_slots` and `CHECK_PLAN` (network runs `network`, then `dns` after a failed fix).
5. `src/core/input_guard.py`: `check` and the four `REJECTIONS`.

**Show: live run (about 1:30)** on the chat page, in this order. Point at the grey trace lines under each message and at the case-file panel on the right.

| You type | What appears |
| --- | --- |
| `?!?! ... ###` | Rejected as unreadable; nothing saved; the case file stays empty |
| `Hi, the wifi on my laptop keeps dropping every few minutes` | Symptom stored; asks for the device; no tool call |
| `It's DEV-1001, running Windows 11` | `run_system_check` network: WARN (signal 38%, packet loss 12%); suggests NET-01; phase verify |
| `I tried that but it still drops` | NET-01 marked failed; `dns` check FAIL; suggests NET-02 |
| `Also web pages say server not found` | Second symptom stored; still waiting on NET-02; no tool call |
| `Yes, that worked, pages load now` | Case resolved, with the summary |

Leave this browser tab open: Harish erases this session in his segment and needs its session ID from the page header.

**Show: tests (about 0:20)** in terminal 2: `python -m pytest tests/test_orchestrator.py tests/test_api.py tests/test_input_guard.py -v`. Expected: 25 passed.

**Say**

"I'm Perla Rajesh, registration 2025aa05310. I own the conversation flow: the API, the orchestrator, the phase policy and the input guard.

Every message arrives at `POST /chat` and goes to `handle_turn`, which runs the same seven steps every time: check the input, load the case, understand the message, record the facts, decide and act, build and check the reply, save the turn. Steps four to seven run in one SQLite transaction, so if anything fails the case file is left exactly as it was and the user gets a safe fallback reply.

The phase policy is the goal-directed part. The phase is never stored as a decision. It is worked out from the case file on every turn: if the device or the symptom is missing we are in intake, once a check has run we suggest, and while a fix is pending we verify. The phase also limits which reply actions are allowed.

Let me run it. Symbols only are rejected before anything is saved. Now a real case: the agent stores the symptom and asks only for the device. With the device it runs the network check and suggests NET-01. When that fails it runs the DNS check and suggests a different fix. The extra symptom is added to the case, and when the user confirms, the case closes with a summary. All of this is in the case file on the right, read back from SQLite. My tests cover the seven steps, the rollback and the API: 25 pass.

*Suggested challenge:* one SQLite connection is shared by all request threads, and a turn holds an open transaction on it. Without care, a new session could join another turn's transaction and vanish if that turn rolled back. I resolved it with one lock around every use of the store, and tests that force a failure mid-turn and check nothing was saved: `test_internal_error_rolls_the_whole_turn_back`, and `test_6_a_session_created_during_a_failing_turn_survives` in `test_review_findings.py`. Over to Sukanya."

## Segment 3: Sukanya Yadav, understanding and replies (05:30 to 09:00)

**Show: code (about 1:15)**

1. `src/extract/extractor.py`, `extract`: the model is tried first and the rules take over on any failure; the check that a device ID is accepted only if it is literally in the user's text; the rule that a short acknowledgement such as "ok thanks" is not off-topic; the rule that "it still drops" reports on the fix and is not a new symptom.
2. `src/extract/rules.py`: the keyword lists for the four problem types, the off-topic patterns (`poem`, `weather`, `joke`), and the patterns for fixes the user already tried.
3. `src/extract/schemas.py`: the `Facts` model that both the model and the rules must produce.
4. `src/core/replies.py`, `build`: every reply is a fixed template filled from the case file; `fallback` is the safe reply.
5. `src/core/output_validator.py`, `validate`: the action must be allowed in the phase, and a fix already tried is never sent.
6. *If you have committed your own change in this area, show it here:* `git show <your commit>`, and say what it changes.

**Show: live run in the terminal chat (about 1:00)** in terminal 2: `python run.py chat --no-save`. This is a second client on the same orchestrator, so it prints the same trace.

| You type | What appears |
| --- | --- |
| `The wifi keeps dropping on DEV-1002. I already restarted the wifi adapter and the router.` | "Noted that you already tried: NET-01 Restart the Wi-Fi adapter; Restarted the router or modem. I won't suggest that again." A network check, then a fix other than NET-01 |
| `Can you write a poem about my manager?` | Declined with the fixed off-topic reply; no tool call; case unchanged |
| `I tried that but it still drops` | The pending fix is marked failed and not stored as a new symptom; another fix is suggested |
| `/case` | The stored case file: one symptom, two fixes the user tried, the failed fix |

Started with `--no-save`, the chat writes nothing into the repository. Without it, every way out of the chat (`/quit`, Ctrl+C, closing the window) saves a transcript into `evidence/transcripts/`. End it with `/quit` before the next step.

**Show: scenario runner and tests (about 0:45)** in a third terminal, or after closing the chat:

1. `python run.py scenarios --rules-only --out $env:TEMP\demo_evidence`. Expected: UC1 to UC6 and N1 to N3 PASS, L1 "FAIL (known limitation)".
2. `python -m pytest tests/test_rules_extractor.py tests/test_policy_validator.py tests/test_scenarios.py -v`. Expected: 84 passed.

**Say**

"I'm Sukanya Yadav, registration 2025aa05630. I own understanding and replies: how a message is read, how the answer is written and checked, and the scenario runner that produces our evidence.

Step three reads each message into a small set of facts: the device, the problem type, symptoms, whether the last fix worked, fixes the user already tried, and the intent. With a model configured the model does this, but its answer must fit the `Facts` schema. Without a model, or whenever the model fails, these keyword rules produce the same facts. A device ID is only accepted if it appears in the user's own words, so an invented ID can never reach the tools.

The agent never writes free text. Every reply is a template filled from the case file, and the output validator checks it before it is sent: the action must be allowed in the current phase, and a fix that was already tried can never be suggested.

Here it is in the terminal client. In one message the user names the device and two things they already tried. Both are stored, the adapter restart is matched to catalogue fix NET-01, and NET-01 is never offered. An off-topic request is declined and the case doesn't change. 'I tried that but it still drops' marks the fix as failed instead of adding a symptom. The scenario runner executes all ten scenarios through the real orchestrator and writes the transcripts in our evidence folder. L1 is a known limitation: the keyword rules don't recognise 'takes ages', so the agent has to ask. My tests pass: 84.

*Suggested challenge:* (replace it with one from your own commit once it is in) the hard part in this area is that a model tends to return 'it still drops' as a new symptom, and to treat 'ok thanks' as off-topic. Checks in extractor.py, after the model's answer, handle both: a report on the fix only updates the fix, and a short acknowledgement never ends the conversation. Over to Harish."

## Segment 4: Perla Harish, memory (09:00 to 12:30)

**Show: code (about 1:15)**

1. `src/memory/schema.sql`: the tables `sessions`, `turns`, `symptoms`, `attempted_fixes`, `reported_fixes`, `tool_calls`; point at `UNIQUE (session_id, fix_id)`, which makes the database itself refuse a fix recorded twice.
2. `src/memory/store.py`, `MemoryStore`: `load`, `record_facts`, `record_tool_call`, `save_turn`, and `transaction`.
3. Same file, `_device_history`: earlier sessions on the same device and problem type, only fixes that worked or failed, latest outcome wins, never the earlier messages.
4. Same file, `delete_session` and `purge_expired` (retention, `HELPDESK_RETENTION_DAYS`, default 30 days).
5. `src/extract/model_client.py`: `RETRY_STATUSES`, `_retry_wait`, the deadline in `chat`, and `CircuitBreaker` (3 failures in a row pause the model for 60 seconds).

**Show: live run (about 1:30)** on the chat page, in a new browser tab at `http://127.0.0.1:8000` (keep Rajesh's tab open).

| Step | Action | What appears |
| --- | --- | --- |
| 1 | Type `The wifi on DEV-1001 is dropping again` | "Earlier network cases on DEV-1001: NET-01 Restart the Wi-Fi adapter did not work …; NET-02 Flush the DNS cache worked …", and NET-02 is suggested first "(why: it fixed this problem on this device in an earlier case on …)". The case-file panel shows `device_history` |
| 2 | Copy the session ID from the header of Rajesh's tab | Rajesh's resolved Wi-Fi case |
| 3 | Open `http://127.0.0.1:8000/docs`, `DELETE /sessions/{session_id}`, Try it out, paste the ID, Execute | `{"session_id": "…", "deleted": true}` |
| 4 | In the same page, `GET /sessions/{session_id}` with that ID | 404: the case and its messages are gone |
| 5 | Back on the chat page, New session, type `The wifi on DEV-1001 is dropping again` | No "Earlier network cases" line: the erased case has also left the device history |

**Show: tests (about 0:20)**: `python -m pytest tests/test_memory.py tests/test_long_term_memory.py tests/test_privacy.py tests/test_model_reliability.py -v`. Expected: 50 passed. On Windows without the one-line fix from "Before you record", 49 pass and `test_a_refused_connection_is_retried` fails; say why (next paragraph).

**Say**

"I'm Perla Harish, registration 2025aa05065. I own memory, our second capability, L5, and the model's retry and circuit breaker.

Memory is a case file in SQLite, not a copy of the last message. It holds the device, the problem type, every symptom, every check with its result, every fix the agent suggested with whether it worked, and the fixes the user said they had already tried. Every decision reads it: what to ask next, which fixes to leave out, when to escalate, and what goes in a summary. The database itself refuses to record the same fix twice in one case.

I added long-term memory. When a new case names a device and a problem type, the store reads what happened on that device before: only fix IDs and outcomes, never the earlier conversation. A fix that worked is suggested first. One that failed is offered last, not removed, because the cause may differ this time.

Let me show it. This is a new session on the laptop Rajesh fixed. The agent remembers that NET-01 failed and NET-02 worked, and suggests NET-02 first. Privacy: a user can ask for their case to be erased. I delete Rajesh's session through the API, the case returns 404, and a new case on the same device no longer recalls it. Cases also expire after 30 days, and the turn log stores the length of what the user typed, not the text.

Finally, reliability: a temporary model failure, a 429 or a 5xx, is retried once inside the same 10-second budget, and after three failures in a row the circuit breaker stops calling the model for a minute so the rules answer at once.

*Suggested challenge:* the retry must never make the user wait longer than one model call's timeout. The deadline is set once, before the first attempt; a retry happens only if it still leaves at least a second, and a timeout is never retried. [If the Windows test failed above: that test gives the client 3 seconds, and Windows takes about 2 seconds just to refuse a local connection, so the client correctly skips the retry; on Linux and macOS it passes.] Over to Shekar."

## Segment 5: Bolligorla Shekar, tools (12:30 to 16:00)

**Show: switch on the model (about 0:20)** in terminal 1. Never open `.env` on screen.

1. Ctrl+C to stop the server.
2. `Rename-Item .env.model .env`
3. `python run.py serve`, then `http://127.0.0.1:8000/health`: the mode now names `gemini-flash-lite-latest` and `"model_circuit": "closed"`.

**Show: code (about 1:10)**

1. `src/tools/gateway.py`: `ALLOWLIST` and the argument models (`device_id` must match `^DEV-\d{4}$`, `check_type` is one of five values). Then `call`, in order: allowlist, argument schema, `allowed_now` against the case, at most 2 tool calls a turn, 5-second timeout, structured errors.
2. `src/tools/cards.py`: the tool cards the model reads, built from the gateway's own argument models, each asking for a one-sentence `reason`.
3. `src/tools/model_decider.py`, `decide`: only in the diagnose and suggest phases; at most 4 model calls a turn; a repeated call is refused (`repeated_call`), a check already run on the device is refused (`already_run`), `suggest_fix` must name a fix from the latest lookup; after 2 refused calls the model is stopped and the rules finish the turn.
4. `src/tools/system_check.py` with `src/data/devices.json` (5 synthetic devices), and `src/tools/fix_catalog.py` with `src/data/fixes.json` (15 fixes).

**Show: live run (about 1:20)** on the chat page. The model's exact choices vary from run to run; point at the trace, not at a particular fix.

| You type | What appears |
| --- | --- |
| New session: `Outlook crashes every time I open it on DEV-1004` | `understood by: model`, `decided by: model`, a `model thought` before each step, `run_system_check` and `get_candidate_fixes` calls, then `model chose: suggest_fix(...)` |
| `Still crashing` | The failed fix is recorded; the model looks up fixes again and chooses a different one, with its reason |
| New session: `My app keeps crashing on DEV-12` | The model's `run_system_check(device_id=DEV-12)` is refused by the gateway: `FAILED invalid_arguments`. Nothing runs; the agent asks for the ID again |
| `It is DEV-1004` | The check runs on DEV-1004 and a fix is suggested |

If a turn shows `decided by: rules (model stopped: ...)` or `HTTP 429`, keep recording: that is the fallback working, and worth one sentence.

**Show: tests (about 0:20)**: `python -m pytest tests/test_tools.py tests/test_model_decisions.py -v`. Expected: 43 passed. These use a local stand-in for the model API, so they need no key.

**Say**

"I'm Bolligorla Shekar, registration 2025aa05951. I own tools, our first capability, L4: the tool gateway, the tool cards, the model decider and the synthetic data.

The agent has two real tools: a mock system check and a fix lookup. Nothing calls them directly. Every call, whether the rules or the model wrote it, goes through the gateway, which checks the tool is on the allowlist, the arguments match the schema, the call makes sense for this case, the turn has not used up its two calls, and the tool answers within five seconds. Anything else comes back as a named error, never a crash.

With a model configured, the model chooses. It reads a card for each tool, built from the same schemas, and replies with a tool name and JSON arguments; it never runs code. This loop has the six guards from the Session 4 lab: an iteration limit of four calls, repetition detection, failure tracking, timeouts, input validation, and graceful degradation to the rules.

I've switched the model on. Here the model reasons in one line, runs a check, looks up fixes and chooses one. When the user says it still crashes, it picks a different fix and says why. Now a malformed device ID: the model passes DEV-12 to the tool, and the gateway refuses it before anything runs. With the right ID the case continues. My tests cover the gateway and every guard of the model loop: 43 pass.

*Suggested challenge:* (or tell one from your first version of the agent, commit f653e79) the hard part in this area is that letting the model choose creates new ways to fail: it can ask for the same check twice, rerun a check already done, or suggest a fix it never looked up. model_decider.py refuses each one and sends the refusal back to the model as an observation; after two refusals the rules finish the turn, so the user always gets an answer. Back to [coordinator]."

## Segment 6: Closing (coordinator, 16:00 to 17:30)

**Show**

1. Terminal 2: `python -m pytest -q`. Expected: 325 passed (on Windows without the one-line fix: 324 passed, 1 failed, explained by Harish).
2. `evidence/test_results.md` in the VS Code Markdown preview: ten rows with input, expected, actual, pass or fail and a link to each transcript. Then `evidence/model_mode/test_results.md`, the same table from the live-model run.
3. `evidence/transcripts/UC1_network_multi_turn.txt`: an unedited transcript that ends with the case file read back from SQLite.
4. `README.md`, section 9 "Limitations", then the line "Possible Phase II extension (plan only, nothing is built)".
5. `CONTRIBUTIONS.md`: the contribution matrix.

**Say**

"To finish: all 325 automated tests pass. [Without the Windows timing fix, say instead: 324 of the 325 tests pass, and the one failure is the Windows timing test Harish explained.] Every scenario you saw today is also executed by our scenario runner, and the unedited transcripts are in the evidence folder: six use cases and three negative tests, in rules-only mode and against a live model, with one known limitation reported as a failure rather than hidden.

The limitations we know about: in rules-only mode the problem type comes from keyword lists, so unusual wording makes the agent ask; a session handles one device and one problem; the tools use synthetic data only, and escalation produces a summary, not a real ticket. The model's choices also vary from run to run, which is why every choice it makes is checked.

For Phase II we plan one extension, and nothing of it is built yet: safe, approved remediation with an audit log, where a technician approves a fix before it is applied and every action is recorded.

We used AI coding assistants during development, and every use is disclosed in our report and in CONTRIBUTIONS.md, together with what each of us checked and can explain. Thank you for watching, from all four of us."

## After recording

Watch the recording once from start to end and fill in this table from the player's clock. The same times go into the contribution matrix in `CONTRIBUTIONS.md` and in section 8 of the report.

| Member | Start (mm:ss) | End (mm:ss) | Demonstrated component |
| --- | --- | --- | --- |
| Perla Rajesh |  |  | Orchestrator, phase policy, input guard; UC1 on the chat page; 25 tests |
| Sukanya Yadav |  |  | Extractor, replies, validator; terminal chat; scenario runner; 84 tests |
| Perla Harish |  |  | Case file, long-term memory, erase on request, retry; 50 tests |
| Bolligorla Shekar |  |  | Tool gateway, tool cards, model decider in model mode; 43 tests |

- [ ] Check the length is between 12 and 20 minutes, and that every member is seen and heard running their own code.
- [ ] Check no frame shows a key, a password or the contents of `.env`.
- [ ] Clean up: run `git status` and make sure nothing from the recording (`helpdesk.db`, `.env`, a transcript in `evidence/transcripts/`) is about to be committed.
- [ ] Upload to Microsoft Stream with institutional access, and share it with the faculty.
- [ ] Open the link in a private browser window, signed in with another institutional account, and confirm it plays.
- [ ] Paste the link into `STREAM_LINK.txt`, the report cover and section 9, and fill the timestamps in `CONTRIBUTIONS.md` and section 8 of the report. In the same matrix, add model_client.py (model retry and circuit breaker) to Perla Harish's row, so it matches what he presents.
- [ ] Commit these last changes, then tag the final commit: `git tag assignment-1` and `git push origin assignment-1`.
