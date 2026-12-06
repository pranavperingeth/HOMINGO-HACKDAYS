"""Mock Department Service: SQLite submissions table, status transitions, audit trail, and P1 proactive webhook."""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
import threading
from typing import Any, Callable
import uuid

import requests

from p4_department.rule_engine import evaluate_scheme
from p4_department.schemes import ALLOWED_TRANSITIONS, SCHEMES, VALID_STATUSES

log = logging.getLogger("p4_department.service")

BASE_DIR = Path(__file__).resolve().parent


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class InvalidTransitionError(ValueError):
    """Raised when an application status transition is not valid."""


class ApplicationNotFoundError(KeyError):
    """Raised when an application_id does not exist."""


class DepartmentService:
    """Thread-safe SQLite-backed mock department service with full audit logging."""

    def __init__(
        self,
        db_path: str | None = None,
        *,
        p1_webhook_url: str | None = None,
        p1_webhook_secret: str | None = None,
        p1_notifier: Callable[[dict[str, Any]], Any] | None = None,
    ):
        self.db_path = db_path or os.getenv("P4_DB_PATH", str(BASE_DIR / "data" / "department.db"))
        self.p1_webhook_url = (
            p1_webhook_url if p1_webhook_url is not None else os.getenv("P1_WEBHOOK_URL", "")
        ).rstrip("/")
        self.p1_webhook_secret = (
            p1_webhook_secret if p1_webhook_secret is not None else os.getenv("P1_INTERNAL_SECRET", "")
        )
        self.p1_notifier = p1_notifier

        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS applications (
                    application_id TEXT PRIMARY KEY,
                    trace_id TEXT NOT NULL,
                    scheme_id TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'en',
                    status TEXT NOT NULL DEFAULT 'submitted',
                    status_reason TEXT,
                    applicant_details TEXT NOT NULL,
                    extracted_fields TEXT NOT NULL,
                    documents TEXT NOT NULL,
                    check_results TEXT NOT NULL,
                    other_eligible_schemes TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_apps_status ON applications(status);
                CREATE INDEX IF NOT EXISTS idx_apps_scheme ON applications(scheme_id);

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    application_id TEXT,
                    scheme_id TEXT,
                    phone TEXT,
                    decision TEXT,
                    details_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_app ON audit_log(application_id);
                CREATE INDEX IF NOT EXISTS idx_audit_trace ON audit_log(trace_id);
                """
            )
            self._conn.commit()

    def _record_audit(
        self,
        *,
        trace_id: str,
        actor: str,
        event_type: str,
        application_id: str | None = None,
        scheme_id: str | None = None,
        phone: str | None = None,
        decision: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now_iso()
        payload = json.dumps(details or {}, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_log (
                    timestamp, trace_id, actor, event_type,
                    application_id, scheme_id, phone, decision, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (now, trace_id, actor, event_type, application_id, scheme_id, phone, decision, payload),
            )
            self._conn.commit()

    def check_eligibility(
        self,
        scheme_id: str,
        applicant_details: dict[str, Any],
        *,
        phone: str | None = None,
        trace_id: str | None = None,
        actor: str = "rule_engine",
    ) -> dict[str, Any]:
        tid = trace_id or f"trc-{uuid.uuid4().hex[:10]}"
        result = evaluate_scheme(scheme_id, applicant_details)
        decision = (
            "eligible"
            if result["eligible"] is True
            else ("ineligible" if result["eligible"] is False else "manual_review")
        )
        result["trace_id"] = tid
        self._record_audit(
            trace_id=tid,
            actor=actor,
            event_type="eligibility_check",
            scheme_id=scheme_id,
            phone=phone,
            decision=decision,
            details={
                "eligible": result["eligible"],
                "reasons": result["reasons"],
                "rule_results": result["rule_results"],
                "other_eligible_schemes": result["other_eligible_schemes"],
            },
        )
        return result

    def submit_application(
        self,
        application: dict[str, Any],
        *,
        actor: str = "citizen_bot",
    ) -> dict[str, Any]:
        scheme_id = str(application.get("scheme_id") or "")
        if scheme_id not in SCHEMES:
            raise ValueError(f"Unknown scheme_id {scheme_id!r}")
        phone = str(application.get("phone") or "").strip()
        if not phone:
            raise ValueError("Application must include 'phone'")

        details = dict(application.get("applicant_details") or {})
        extracted = dict(application.get("extracted_fields") or {})
        # Enrich and cross-check authoritative verified document values against declared details
        if isinstance(extracted.get("aadhaar_id"), dict):
            for k in ("dob", "gender"):
                if extracted["aadhaar_id"].get(k) is not None:
                    details[k] = extracted["aadhaar_id"][k]
        if isinstance(extracted.get("income_certificate"), dict) and extracted["income_certificate"].get("annual_income") is not None:
            details["annual_income"] = extracted["income_certificate"]["annual_income"]
        if isinstance(extracted.get("marksheet"), dict) and extracted["marksheet"].get("percentage") is not None:
            details["marks_percentage"] = extracted["marksheet"]["percentage"]

        tid = str((application.get("check_results") or {}).get("trace_id") or f"trc-{uuid.uuid4().hex[:10]}")
        eval_res = evaluate_scheme(scheme_id, details)
        app_id = f"APP-2026-{uuid.uuid4().hex[:6].upper()}"
        now = utc_now_iso()
        docs = list(application.get("documents") or [])
        lang = str(application.get("language") or "en")

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO applications (
                    application_id, trace_id, scheme_id, phone, language,
                    status, status_reason, applicant_details, extracted_fields,
                    documents, check_results, other_eligible_schemes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    app_id,
                    tid,
                    scheme_id,
                    phone,
                    lang,
                    "submitted",
                    None,
                    json.dumps(details, ensure_ascii=False),
                    json.dumps(extracted, ensure_ascii=False),
                    json.dumps(docs, ensure_ascii=False),
                    json.dumps(eval_res, ensure_ascii=False),
                    json.dumps(eval_res["other_eligible_schemes"], ensure_ascii=False),
                    now,
                    now,
                ),
            )
            self._conn.commit()

        self._record_audit(
            trace_id=tid,
            actor=actor,
            event_type="application_submitted",
            application_id=app_id,
            scheme_id=scheme_id,
            phone=phone,
            decision="submitted",
            details={
                "eligible": eval_res["eligible"],
                "document_count": len(docs),
                "other_eligible_schemes": eval_res["other_eligible_schemes"],
            },
        )
        return {
            "application_id": app_id,
            "status": "submitted",
            "trace_id": tid,
            "other_eligible_schemes": eval_res["other_eligible_schemes"],
        }

    def _row_to_app(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "application_id": row["application_id"],
            "trace_id": row["trace_id"],
            "scheme_id": row["scheme_id"],
            "scheme_name": SCHEMES.get(row["scheme_id"], {}).get("name", row["scheme_id"]),
            "phone": row["phone"],
            "language": row["language"],
            "status": row["status"],
            "status_reason": row["status_reason"],
            "applicant_details": json.loads(row["applicant_details"]),
            "extracted_fields": json.loads(row["extracted_fields"]),
            "documents": json.loads(row["documents"]),
            "check_results": json.loads(row["check_results"]),
            "other_eligible_schemes": json.loads(row["other_eligible_schemes"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_application(self, application_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM applications WHERE application_id = ?", (application_id,)
            ).fetchone()
        if not row:
            raise ApplicationNotFoundError(f"Application {application_id!r} not found")
        return self._row_to_app(row)

    def get_status(self, application_id: str) -> dict[str, Any]:
        app = self.get_application(application_id)
        return {
            "application_id": app["application_id"],
            "status": app["status"],
            "reason": app["status_reason"],
            "scheme_id": app["scheme_id"],
            "other_eligible_schemes": app["other_eligible_schemes"],
            "updated_at": app["updated_at"],
        }

    def list_applications(
        self,
        *,
        status: str | None = None,
        scheme_id: str | None = None,
        phone: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses, params = [], []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if scheme_id:
            clauses.append("scheme_id = ?")
            params.append(scheme_id)
        if phone:
            clauses.append("phone = ?")
            params.append(phone.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM applications {where} ORDER BY updated_at DESC", tuple(params)
            ).fetchall()
        return [self._row_to_app(r) for r in rows]

    def _dispatch_p1_notification(self, app: dict[str, Any], old_status: str, new_status: str, reason: str | None) -> dict[str, Any]:
        event = {
            "event_id": f"evt-{uuid.uuid4().hex[:12]}",
            "application_id": app["application_id"],
            "phone": app["phone"],
            "scheme_id": app["scheme_id"],
            "old_status": old_status,
            "new_status": new_status,
            "reason": reason,
            "other_eligible_schemes": app["other_eligible_schemes"] if new_status in ("approved", "under_review") else [],
            "lang": app["language"],
        }

        if self.p1_notifier is not None:
            res = self.p1_notifier(event)
            self._record_audit(
                trace_id=app["trace_id"],
                actor="p1_webhook",
                event_type="proactive_notification_sent",
                application_id=app["application_id"],
                scheme_id=app["scheme_id"],
                phone=app["phone"],
                decision=new_status,
                details={"event_id": event["event_id"], "result": res},
            )
            return {"dispatched": True, "mode": "in_process", "event_id": event["event_id"], "response": res}

        if not self.p1_webhook_url:
            return {"dispatched": False, "reason": "P1_WEBHOOK_URL not configured"}

        headers = {"Content-Type": "application/json"}
        if self.p1_webhook_secret:
            headers["X-Webhook-Secret"] = self.p1_webhook_secret
        try:
            resp = requests.post(
                f"{self.p1_webhook_url}/events/status-update",
                json=event,
                headers=headers,
                timeout=10,
            )
            ok = 200 <= resp.status_code < 300
            self._record_audit(
                trace_id=app["trace_id"],
                actor="p1_webhook",
                event_type="proactive_notification_sent" if ok else "proactive_notification_failed",
                application_id=app["application_id"],
                scheme_id=app["scheme_id"],
                phone=app["phone"],
                decision=new_status,
                details={"event_id": event["event_id"], "http_status": resp.status_code},
            )
            return {"dispatched": ok, "mode": "http", "http_status": resp.status_code, "event_id": event["event_id"]}
        except Exception as exc:
            log.exception("Failed sending P4 status update to P1 for %s", app["application_id"])
            self._record_audit(
                trace_id=app["trace_id"],
                actor="p1_webhook",
                event_type="proactive_notification_failed",
                application_id=app["application_id"],
                scheme_id=app["scheme_id"],
                phone=app["phone"],
                decision=new_status,
                details={"event_id": event["event_id"], "error": str(exc)},
            )
            return {"dispatched": False, "error": str(exc), "event_id": event["event_id"]}

    def transition_status(
        self,
        application_id: str,
        new_status: str,
        *,
        reason: str | None = None,
        actor: str = "officer",
        notify_p1: bool = True,
    ) -> dict[str, Any]:
        target = (new_status or "").strip().lower()
        if target not in VALID_STATUSES:
            raise InvalidTransitionError(f"Unknown status {new_status!r}; expected one of {VALID_STATUSES}")

        app = self.get_application(application_id)
        old_status = app["status"]
        allowed = ALLOWED_TRANSITIONS.get(old_status, set())
        if target not in allowed:
            raise InvalidTransitionError(
                f"Cannot transition {application_id} from {old_status!r} to {target!r} (allowed: {sorted(allowed)})"
            )

        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                UPDATE applications
                SET status = ?, status_reason = ?, updated_at = ?
                WHERE application_id = ?
                """,
                (target, reason, now, application_id),
            )
            self._conn.commit()

        self._record_audit(
            trace_id=app["trace_id"],
            actor=actor,
            event_type="status_transition",
            application_id=application_id,
            scheme_id=app["scheme_id"],
            phone=app["phone"],
            decision=target,
            details={"old_status": old_status, "new_status": target, "reason": reason},
        )

        updated = self.get_application(application_id)
        notification = (
            self._dispatch_p1_notification(updated, old_status, target, reason)
            if notify_p1
            else {"dispatched": False, "reason": "notify_p1=False"}
        )
        return {
            "application_id": application_id,
            "old_status": old_status,
            "new_status": target,
            "reason": reason,
            "trace_id": updated["trace_id"],
            "notification": notification,
        }

    def get_audit_log(self, *, application_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            if application_id:
                rows = self._conn.execute(
                    "SELECT * FROM audit_log WHERE application_id = ? ORDER BY id DESC LIMIT ?",
                    (application_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "timestamp": r["timestamp"],
                    "trace_id": r["trace_id"],
                    "actor": r["actor"],
                    "event_type": r["event_type"],
                    "application_id": r["application_id"],
                    "scheme_id": r["scheme_id"],
                    "phone": r["phone"],
                    "decision": r["decision"],
                    "details": json.loads(r["details_json"]),
                }
            )
        return out

    def close(self) -> None:
        with self._lock:
            self._conn.close()
