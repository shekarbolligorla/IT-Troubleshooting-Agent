# Contributions

Everything in square brackets is a placeholder for the team to fill in. Do not submit this file
with placeholders left in it.

## Group

| Item | Value |
|---|---|
| Group ID | [fill in] |
| Coordinator | [fill in] |
| Project number | P07 |
| Project number calculation | A = [ ], B = [ ], C = [ ], D = [ ]. Sum = [ ]. Sum mod 50 = [ ]. P = [ ] + 1 = [ ] |

## Contribution matrix

The technical areas below match the folders in the repository. Assign one member to each, then fill in
the remaining columns from your own commits and your own part of the video.

| Member | Registration No. | Technical contribution | Video timestamp | Demonstrated component | Repository evidence |
|---|---|---|---|---|---|
| Perla Rajesh | 2025aa05310 | Conversation flow: `src/app/`, `app.py`, `src/core/orchestrator.py`, `src/core/policy.py`, `src/core/input_guard.py` | [mm:ss-mm:ss] | [what you ran] | [commit IDs] |
| Perla Harish | 2025aa05065 | Memory (L5): `src/memory/` | [mm:ss-mm:ss] | [what you ran] | [commit IDs] |
| Bolligorla Shekar | 2025aa05951 | Tools (L4): `src/tools/` (gateway, tool cards, model decider), `src/data/` | [mm:ss-mm:ss] | [what you ran] | [commit IDs] |
| Sukanya Yadav | 2025aa05630 | Understanding and replies: `src/extract/`, `src/core/replies.py`, `src/core/output_validator.py`, `src/app/scenarios.py` | [mm:ss-mm:ss] | [what you ran] | [commit IDs] |

## Per-member items required by the brief

| Member | Tested code component | Experimental or review artifact | Cross-module review (module reviewed) | Technical challenge resolved |
|---|---|---|---|---|
| [Name 1] | [files and test file] | [fill in] | Memory: [link or commit] | [fill in] |
| [Name 2] | [files and test file] | [fill in] | Tools: [link or commit] | [fill in] |
| [Name 3] | [files and test file] | [fill in] | Understanding and replies: [link or commit] | [fill in] |
| [Name 4] | [files and test file] | [fill in] | Conversation flow: [link or commit] | [fill in] |

## Open tasks members can take on

These are known gaps, listed under Limitations in the README. Each is a self-contained change in one
area, with its own tests, and would be that member's own work.

| Area | Task |
|---|---|
| Conversation flow | Let the user ask for a technician at any point, so a user who cannot give a device ID is not asked for it on every turn |
| Memory (L5) | Let a session take a second problem after the first is resolved, keeping the history of the first |
| Tools (L4) | Add the "login" problem type that the earlier version of this repository had: a check, its synthetic data and two or three fixes |
| Tools (L4), alternative | Track failures per tool across turns and stop offering a tool to the model after three failures in a row (exercise 4 of the Session 4 lab) |
| Any area, experiment | Compare the model's decisions with the rules' on the same scenarios (`MODEL_DECIDES=true` against `false`) and write up where they differ and why |
| Understanding and replies | Answer questions about the pending fix ("how do I do step 2?") instead of only asking again whether it worked |

## AI-tool use disclosure

The brief requires meaningful AI assistance to be disclosed. The first row below is a factual record
of how this repository started. Add what the team changed, tested and verified afterwards.

| Tool | Purpose | Parts assisted or generated | What the group changed, tested and verified |
|---|---|---|---|
| Claude (Anthropic), used as a coding assistant on 2026-12-08 and 2026-12-09 | Architecture design, initial implementation, a code review, the fixes for the fifteen issues that review found, connecting and testing the live model, recognising fixes the user already tried, adapting the Streamlit page, moving this code into the team repository, and letting the model choose the tools and the fix (model decider, tool cards and their tests) | First version of all source files in `src/`, the tests in `tests/` (including `test_review_findings.py`), `run.py`, `README.md`, the architecture page in `docs/`, and the generated files in `evidence/` | [fill in: what each member reviewed, ran, changed and can explain] |
| Claude (Anthropic), used by harishperla09 as a coding assistant on 2026-12-10 | Long-term memory across sessions, privacy controls (erase on request, retention, no raw text in the turn log), and model retries with a circuit breaker | `_device_history`, `delete_session` and `purge_expired` in `src/memory/store.py`, the history ranking in `src/tools/fix_catalog.py`, the retry and `CircuitBreaker` in `src/extract/model_client.py`, `DELETE /sessions/{id}`, `/forget`, `tests/test_long_term_memory.py`, `test_privacy.py`, `test_model_reliability.py`, and the matching README sections | [fill in: what harishperla09 checked, ran and can explain] |
| [other tools, if any] | [fill in] | [fill in] | [fill in] |

Individual AI-use declarations:

| Member | AI tools I used | What I used them for | What I checked or rewrote myself |
|---|---|---|---|
| [Name 1] | [fill in] | [fill in] | [fill in] |
| [Name 2] | [fill in] | [fill in] | [fill in] |
| [Name 3] | [fill in] | [fill in] | [fill in] |
| [Name 4] | [fill in] | [fill in] | [fill in] |

## Individual contribution declaration

We declare that the identified contributions are accurate, code and evaluation evidence are authentic,
AI assistance is disclosed, and every member can explain and reproduce their own work.

| Member | Registration No. | Owned source files / tasks | Commit IDs / evidence | Signature / date |
|---|---|---|---|---|
| 1 | [ ] | [ ] | [ ] | [ ] |
| 2 | [ ] | [ ] | [ ] | [ ] |
| 3 | [ ] | [ ] | [ ] | [ ] |
| 4 | [ ] | [ ] | [ ] | [ ] |
