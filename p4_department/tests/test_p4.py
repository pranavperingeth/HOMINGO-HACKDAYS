"""Comprehensive unit and cross-team (P1+P2+P3+P4) integration tests for P4."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from p1_bot_core.app import create_app as create_p1_app
from p1_bot_core.config import Settings
from p4_department.app import create_app as create_p4_app
from p4_department.eval_testset import run_evaluation
from p4_department.p2_adapter import LocalP4Tools, handle_payload
from p4_department.rule_engine import check_all_schemes, evaluate_scheme
from p4_department.schemes import REFERENCE_DATE
from p4_department.service import DepartmentService, InvalidTransitionError

SAMPLES = REPO_ROOT / "p3_documents" / "samples"


class TestP4RuleEngineAndTestSet(unittest.TestCase):
    def test_labeled_testset_accuracy_is_100_percent(self):
        passed, total = run_evaluation()
        self.assertEqual(passed, total)
        self.assertGreaterEqual(total, 20)

    def test_check_all_schemes_answers_which_other_schemes(self):
        details = {
            "name": "Anjali S Menon",
            "dob": "2007-04-12",
            "state": "Kerala",
            "annual_income": 180000,
            "marks_percentage": 91.5,
            "gender": "Female",
        }
        res = check_all_schemes(details, exclude_scheme_id="SCH-MERIT", today=REFERENCE_DATE)
        self.assertEqual(res["eligible_schemes"], ["SCH-GIRL"])
        self.assertIn("SCH-PENSION", res["ineligible_schemes"])

    def test_missing_fields_returns_manual_review_none(self):
        res = evaluate_scheme("SCH-MERIT", {"state": "Kerala"}, today=REFERENCE_DATE)
        self.assertIsNone(res["eligible"])
        self.assertEqual(sorted(res["missing_fields"]), ["annual_income", "dob", "marks_percentage"])


class TestP4DepartmentServiceAndView(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.svc = DepartmentService(db_path=str(Path(self.tmp) / "dept.db"))
        self.app = create_p4_app(service=self.svc)
        self.client = self.app.test_client()

    def tearDown(self):
        self.svc.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_submit_transition_audit_and_readonly_view(self):
        elig = self.client.post(
            "/api/eligibility",
            json={
                "scheme_id": "SCH-MERIT",
                "phone": "+919876543210",
                "applicant_details": {
                    "name": "Anjali S Menon",
                    "dob": "2007-04-12",
                    "state": "Kerala",
                    "annual_income": 180000,
                    "marks_percentage": 91.5,
                },
            },
        )
        self.assertEqual(elig.status_code, 200)
        elig_data = elig.get_json()
        self.assertTrue(elig_data["eligible"])
        self.assertEqual(elig_data["other_eligible_schemes"], ["SCH-GIRL"])

        sub = self.client.post(
            "/api/applications",
            json={
                "scheme_id": "SCH-MERIT",
                "phone": "+919876543210",
                "applicant_details": {
                    "name": "Anjali S Menon",
                    "dob": "2007-04-12",
                    "state": "Kerala",
                    "annual_income": 180000,
                    "marks_percentage": 91.5,
                },
                "extracted_fields": {"aadhaar_id": {"name": "Anjali S Menon", "gender": "Female"}},
                "documents": [{"doc_type": "aadhaar_id", "status": "ok"}],
                "check_results": elig_data,
            },
        )
        self.assertEqual(sub.status_code, 201)
        app_id = sub.get_json()["application_id"]

        # Move status submitted -> under_review -> query_raised -> approved
        t1 = self.client.post(f"/api/applications/{app_id}/status", json={"new_status": "under_review"})
        self.assertEqual(t1.status_code, 200)
        t2 = self.client.post(f"/api/applications/{app_id}/status", json={"new_status": "query_raised", "reason": "Verify bonafide seal"})
        self.assertEqual(t2.status_code, 200)
        t3 = self.client.post(f"/api/applications/{app_id}/status", json={"new_status": "approved"})
        self.assertEqual(t3.status_code, 200)

        # Invalid transition from approved -> submitted rejected
        bad = self.client.post(f"/api/applications/{app_id}/status", json={"new_status": "submitted"})
        self.assertEqual(bad.status_code, 400)
        with self.assertRaises(InvalidTransitionError):
            self.svc.transition_status(app_id, "submitted")

        # Audit trail captures every decision with same trace_id
        audit = self.client.get(f"/api/audit?application_id={app_id}").get_json()["audit_log"]
        events = [e["event_type"] for e in audit]
        self.assertIn("application_submitted", events)
        self.assertEqual(events.count("status_transition"), 3)

        # Read-only department HTML view renders table with application, status, and audit trail
        html_resp = self.client.get("/")
        self.assertEqual(html_resp.status_code, 200)
        html = html_resp.get_data(as_text=True)
        self.assertIn(app_id, html)
        self.assertIn("Anjali S Menon", html)
        self.assertIn("Rule Engine: PASS", html)
        self.assertIn("SCH-GIRL", html)


class TestFullStackP1P2P3P4Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.p1_cfg = Settings(
            provider="mock",
            db_path=str(Path(self.tmp) / "p1.db"),
            media_dir=str(Path(self.tmp) / "media"),
        )
        # Wire P4 directly into P1's ProactiveNotifier and P2's conversation handler
        self.p1_app = None
        self.dept = None

    def tearDown(self):
        if self.dept:
            self.dept.close()
        if self.p1_app:
            self.p1_app.extensions["p1"]["store"].close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_citizen_goes_from_hi_through_p2_p3_p4_to_proactive_status_update(self):
        def _agent(session, message):
            return handle_payload(
                {
                    "phone": session.phone,
                    "message": message.to_agent_dict(),
                    "session": session.to_dict(),
                },
                service=self.dept,
            )

        self.p1_app = create_p1_app(settings=self.p1_cfg, agent_handler=_agent)
        p1_ext = self.p1_app.extensions["p1"]
        self.dept = DepartmentService(
            db_path=str(Path(self.tmp) / "p4.db"),
            p1_notifier=lambda ev: p1_ext["notifier"].handle_status_event(ev)[0],
        )
        client = self.p1_app.test_client()
        phone = "+919876543210"

        def send_text(mid, text):
            r = client.post("/webhook/mock", json={"message_id": mid, "phone": phone, "type": "text", "text": text})
            self.assertEqual(r.status_code, 200)
            return r.get_json()

        def send_img(mid, filename):
            r = client.post(
                "/webhook/mock",
                json={
                    "message_id": mid,
                    "phone": phone,
                    "type": "image",
                    "local_path": str(SAMPLES / filename),
                    "mime_type": "image/png",
                },
            )
            self.assertEqual(r.status_code, 200)
            return r.get_json()

        # 1. Greet & select Senior Pension
        send_text("1", "hi")
        send_text("2", "3")
        # 2. Answer P2's 4 eligibility questions
        send_text("3", "Gopalan Nair")
        send_text("4", "1955-08-03")
        send_text("5", "Kerala")
        r_elig_ready = send_text("6", "60000")
        self.assertEqual(r_elig_ready["results"][0]["stage"], "eligibility_ready")

        # 3. Check eligibility (calls P4 RuleEngine)
        r_check = send_text("7", "1")
        self.assertEqual(r_check["results"][0]["stage"], "eligible_collecting_documents")
        self.assertIn("eligible", r_check["outbox"][0]["text"].lower())

        # 4. Upload 3 senior documents (validated by P3)
        send_img("8", "senior_aadhaar_id.png")
        send_img("9", "senior_income_cert.png")
        r_docs_done = send_img("10", "senior_passbook.png")
        self.assertEqual(r_docs_done["results"][0]["stage"], "eligible_documents_verified")

        # 5. Submit application (calls P4 submit_application)
        r_sub = send_text("11", "1")
        self.assertEqual(r_sub["results"][0]["stage"], "submitted")
        app_id = p1_ext["store"].get(phone).application_id
        self.assertTrue(app_id.startswith("APP-2026-"))

        # 6. Department moves status -> under_review -> P1 sends proactive WhatsApp message!
        trans = self.dept.transition_status(app_id, "under_review")
        self.assertTrue(trans["notification"]["dispatched"])
        self.assertIn("Under Review", p1_ext["provider"].outbox[-1]["text"])

        # 7. Citizen checks status via P2 -> calls P4 get_status
        r_status = send_text("12", "1")
        self.assertIn("under_review", r_status["outbox"][0]["text"])

        # 8. Even after saying "hi" (fresh session), "Check status" looks up by phone
        send_text("13", "hi")
        r_status2 = send_text("14", "Check status")
        self.assertIn(app_id, r_status2["outbox"][0]["text"])
        self.assertIn("under_review", r_status2["outbox"][0]["text"])


if __name__ == "__main__":
    unittest.main()
