# P7 Test Case Map

The executable checks are in `test_app.py`. Run them from the repository root:

```powershell
python -m pytest -q --import-mode=importlib tests\test_app.py
```

| Test ID | Behavior checked | Executable test |
|---|---|---|
| T1 | Classify a Wi-Fi issue and save its symptom. | `test_s1_wifi_symptom_collection` |
| T2 | Remember a router restart across turns. | `test_s2_attempted_fix_retention` |
| T3 | Call the validated Wi-Fi mock with retained context. | `test_s3_validated_mock_tool` |
| T4 | Keep printer context in SQLite and return a printer check. | `test_s4_multi_turn_sqlite_continuity` |
| T5 | Route a slow-computer issue to the disk mock. | `test_s5_slow_computer_disk_check` |
| T6 | Route an application crash to its mock check. | `test_s6_application_crash_check` |
| T7 | Diagnose a login issue without requesting credentials. | `test_s7_login_failure_safe_guidance` |
| T8 | Keep all named mock diagnostics deterministic. | `test_mock_diagnostic_functions_are_deterministic` |
| T9 | Record approved remediation without executing it. | `test_s8_audit_and_safe_remediation` |
| T10 | Keep one local message operation below the three-second target. | `test_response_latency_under_three_seconds` |
| N1 | Reject a blank message with an explicit error. | `test_n1_blank_input_validation` |
| N2 | Reject an unsupported diagnostic service. | `test_n2_unknown_service_tool_validation` |
| N3 | Reject an action outside the remediation allowlist. | `test_n3_unknown_remediation` |
| N4 | Return not-found for a missing session. | `test_n4_missing_session` |
| N5 | Ask for a clearer issue description without calling a tool. | `test_n5_random_text_requests_clearer_issue_description` |

All diagnostic results are synthetic. These tests do not inspect or modify the
machine running the project.
