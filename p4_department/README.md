# P4: Rules & Department Side

Implements the deterministic eligibility rule engine, official scheme checklists, mock department service (SQLite submissions + status transitions), traceable audit log, read-only officer department view, P1 proactive status webhook trigger, P2 tool adapter, and labeled accuracy test set.

## Components
- `schemes.py`: Official criteria and document checklists for `SCH-MERIT`, `SCH-GIRL`, and `SCH-PENSION` (aligned with `p3_documents/config.py`).
- `rule_engine.py`: Pure Python rule evaluation (`evaluate_scheme`, `check_all_schemes`) with pass/fail/discretion reasons, borderline income/marks/age edge cases, and `"which other schemes could I qualify for?"`.
- `service.py`: SQLite-backed `DepartmentService` (`applications` and `audit_log` tables), status transition enforcement, and P1 `/events/status-update` webhook dispatch.
- `app.py`: Flask server (port `5004`) hosting the read-only Department View (`GET /`) and REST API (`/api/eligibility`, `/api/check-all-schemes`, `/api/applications`, `/api/applications/<id>/status`, `/api/audit`).
- `cli.py`: CLI script to list applications, inspect audit logs, and transition statuses.
- `p2_adapter.py`: `LocalP4Tools`, `HttpP4Tools`, and `handle_message` connecting P1 + P2 + P3 + P4 end-to-end.
- `eval_testset.py` + `testdata/eligibility_cases.json`: Labeled eligibility test set reporting accuracy numbers.

## Quickstart

```bash
# Run P4 unit & end-to-end integration tests
python3 -m unittest discover -s p4_department/tests -v

# Run labeled rule-engine accuracy evaluation
python3 p4_department/eval_testset.py

# Start P4 department service + read-only web view (http://localhost:5004)
export P1_WEBHOOK_URL=http://localhost:5001
python3 -m p4_department.app

# Move an application status from CLI (triggers proactive WhatsApp message via P1)
python3 -m p4_department.cli move APP-2026-XXXXXX under_review

# Run P1 connected to the full P2 + P3 + P4 stack:
export P2_AGENT_MODULE=p4_department.p2_adapter:handle_message
python3 -m p1_bot_core.app
```
