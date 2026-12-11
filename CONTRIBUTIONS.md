# Contributions

This file is completed from repository records where possible. Items marked for member confirmation
cannot be established from code or commit history; each member must verify personal declarations,
actual recording timestamps, and signatures before submission.

## Group

| Item | Value |
|---|---|
| Group ID | 102 |
| Coordinator | Not identified in repository; team to confirm |
| Project number | P07 |
| Project number calculation | A (Perla Rajesh) = 5310, B (Perla Harish) = 5065, C (Bolligorla Shekar) = 5951, D (Sukanya Yadav) = 5630. Sum = 21956. Sum mod 50 = 6. P = 6 + 1 = 7 |

## Contribution matrix

The technical areas and planned segment windows below are recorded in the repository's demo script.
The windows are planned, not verified against a completed recording. Commit IDs are linked to their
authors; where an author's history has no source-area commit, that limitation is stated explicitly.

| Member | Registration No. | Technical contribution | Video timestamp | Demonstrated component | Repository evidence |
|---|---|---|---|---|---|
| Perla Rajesh | 2025aa05310 | Conversation flow: `src/app/`, `app.py`, `src/core/orchestrator.py`, `src/core/policy.py`, `src/core/input_guard.py` | Planned 02:00-05:30; verify recording | UC1 on chat page; API, orchestrator, policy and input-guard tests (25 expected in demo script) | `89cd411dca76f6f76adc296ccd982e1058c6053a` (phase-policy agent and backend; authored by Rajesh) |
| Perla Harish | 2025aa05065 | Memory (L5): `src/memory/`; model reliability: `src/extract/model_client.py` | Planned 09:00-12:30; verify recording | Long-term memory and case erasure demonstration; memory, privacy and model reliability tests (50 expected in demo script) | `51584905c7efb3b3d5c811bd8c96c173199896c7` (long-term memory); `d7f5b9373db61b240d248edbda36bbcfe97c8410` (privacy); `7e351f2b1a86df8b9c1dda67754a79fc29e0d993` (retry and circuit breaker) |
| Bolligorla Shekar | 2025aa05951 | Tools (L4): `src/tools/` (gateway, tool cards, model decider), `src/data/` | Planned 12:30-16:00; verify recording | Model-mode tool calls and invalid-device rejection; gateway and model-decision tests (43 expected in demo script) | `b5a35799c4b31014586e190f6fa28f23d3a75d21` (tool-module documentation comments; authored by Shekar) |
| Sukanya Yadav | 2025aa05630 | Understanding and replies: `src/extract/`, `src/core/replies.py`, `src/core/output_validator.py`, `src/app/scenarios.py` | Planned 05:30-09:00; verify recording | Terminal chat, scenario runner and extraction/reply tests (84 expected in demo script) | `06d45bfdf8793091b234f0452cea701f25672e40` (architecture documentation typo only; no source-area commit by this author was identified) |

## Per-member items required by the brief

| Member | Tested code component | Experimental or review artifact | Cross-module review (module reviewed) | Technical challenge resolved |
|---|---|---|---|---|
| Perla Rajesh | `src/app/main.py`, `src/core/orchestrator.py`, `src/core/policy.py`, `src/core/input_guard.py`; `tests/test_orchestrator.py`, `tests/test_api.py`, `tests/test_input_guard.py` (25 expected in demo script) | `evidence/transcripts/UC1_network_multi_turn.txt`; `89cd411dca76f6f76adc296ccd982e1058c6053a` | Review record not found in repository; member to confirm | Challenge documented in demo script: serialize access to the shared SQLite connection and keep failed turns atomic; verify personal account |
| Perla Harish | `src/memory/`, `src/extract/model_client.py`; `tests/test_memory.py`, `tests/test_long_term_memory.py`, `tests/test_privacy.py`, `tests/test_model_reliability.py` (50 expected in demo script) | `evidence/model_mode/test_results.md`; commits `51584905c7efb3b3d5c811bd8c96c173199896c7`, `d7f5b9373db61b240d248edbda36bbcfe97c8410`, `7e351f2b1a86df8b9c1dda67754a79fc29e0d993` | Review record not found in repository; member to confirm | Keep one model retry within the original timeout budget and pause repeated failures with a circuit breaker; verify personal account |
| Bolligorla Shekar | `src/tools/`, `src/data/`; `tests/test_tools.py`, `tests/test_model_decisions.py` (43 expected in demo script) | `evidence/model_mode/test_results.md`; `b5a35799c4b31014586e190f6fa28f23d3a75d21` | Review record not found in repository; member to confirm | Reject repeated, invalid or unsupported model tool calls and fall back to rules; verify personal account |
| Sukanya Yadav | `src/extract/`, `src/core/replies.py`, `src/core/output_validator.py`, `src/app/scenarios.py`; `tests/test_rules_extractor.py`, `tests/test_policy_validator.py`, `tests/test_scenarios.py` (84 expected in demo script) | `evidence/transcripts/UC6_fixes_already_tried_by_user.txt`; `06d45bfdf8793091b234f0452cea701f25672e40` (documentation edit, not source-area evidence) | Review record not found in repository; member to confirm | Distinguish a report about a pending fix from a new symptom and verify extracted facts; verify personal account |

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

The brief requires meaningful AI assistance to be disclosed. The rows below record project-level AI
assistance from repository history; members must confirm their own use and the work they personally
changed, tested and verified.

| Tool | Purpose | Parts assisted or generated | What the group changed, tested and verified |
|---|---|---|---|
| Claude (Anthropic), used as a coding assistant on 2026-12-08 and 2026-12-09 | Architecture design, initial implementation, a code review and fixes for the fifteen issues it found, connecting and testing the live model, recognising fixes the user already tried, adapting the Streamlit page, moving this code into the team repository, and implementing model tool selection (model decider, tool cards and tests) | First version of source files in `src/`, tests in `tests/` (including `test_review_findings.py`), `run.py`, `README.md`, architecture page in `docs/`, and generated files in `evidence/` | Repository contains implementation, test suites and evidence; each member must confirm which parts they personally reviewed, ran, changed and can explain |
| Claude (Anthropic), used by harishperla09 as a coding assistant on 2026-12-10 | Long-term memory across sessions, privacy controls (erase on request, retention, no raw text in the turn log), and model retries with a circuit breaker | `_device_history`, `delete_session` and `purge_expired` in `src/memory/store.py`, history ranking in `src/tools/fix_catalog.py`, retry and `CircuitBreaker` in `src/extract/model_client.py`, `DELETE /sessions/{id}`, `/forget`, related tests and README sections | Demo script lists the memory, privacy and reliability test command (50 expected); Harish to confirm actual run and personally reviewed/understood changes |
| Additional AI tools | Not established by repository records; team to confirm whether any were used | No additional tool or generated component is documented here | Each member must disclose any additional tool use accurately |

Individual AI-use declarations:

| Member | AI tools I used | What I used them for | What I checked or rewrote myself |
|---|---|---|---|
| Perla Rajesh | Member confirmation required; group record documents Claude assistance | Member to describe personal AI-tool use, if any | Member to list personally reviewed, tested or rewritten work |
| Perla Harish | Claude is recorded in the project history; personal declaration to confirm | Memory, privacy and retry features are documented in the shared disclosure; confirm personal use | Member to confirm tests run and code independently reviewed |
| Bolligorla Shekar | Member confirmation required; group record documents Claude assistance | Member to describe personal AI-tool use, if any | Member to list personally reviewed, tested or rewritten work |
| Sukanya Yadav | Member confirmation required; group record documents Claude assistance | Member to describe personal AI-tool use, if any | Member to list personally reviewed, tested or rewritten work |

## Individual contribution declaration

We declare that the identified contributions are accurate, code and evaluation evidence are authentic,
AI assistance is disclosed, and every member can explain and reproduce their own work.

| Member | Registration No. | Owned source files / tasks | Commit IDs / evidence | Signature / date |
|---|---|---|---|---|
| Perla Rajesh | 2025aa05310 | Conversation flow: `src/app/`, `app.py`, `src/core/orchestrator.py`, `src/core/policy.py`, `src/core/input_guard.py` | `89cd411dca76f6f76adc296ccd982e1058c6053a`; UC1 transcript and focused test files listed above | Member must personally sign and date |
| Perla Harish | 2025aa05065 | Memory: `src/memory/`; model reliability: `src/extract/model_client.py` | `51584905c7efb3b3d5c811bd8c96c173199896c7`, `d7f5b9373db61b240d248edbda36bbcfe97c8410`, `7e351f2b1a86df8b9c1dda67754a79fc29e0d993` | Member must personally sign and date |
| Bolligorla Shekar | 2025aa05951 | Tools: `src/tools/`, `src/data/` | `b5a35799c4b31014586e190f6fa28f23d3a75d21`; model-mode test results and focused test files listed above | Member must personally sign and date |
| Sukanya Yadav | 2025aa05630 | Understanding and replies: `src/extract/`, `src/core/replies.py`, `src/core/output_validator.py`, `src/app/scenarios.py` | `06d45bfdf8793091b234f0452cea701f25672e40` (architecture documentation edit; source-area commit not identified in author history); evidence and test files listed above | Member must personally sign and date |
