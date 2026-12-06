import os
from pathlib import Path
import unittest
from unittest.mock import patch

from p1_bot_core.models import CitizenSession, IncomingMessage
from p2_conversation.api import create_app, handle_message, handle_payload
from p2_conversation.messages import render_button, render_message
from p2_conversation.tools import ToolUnavailable

SAMPLES = Path(__file__).resolve().parents[2] / "p3_documents" / "samples"


class FakeP4Tools:
    def __init__(self, *, eligibility=None, submission=None, status=None, submit_unavailable=False):
        self.eligibility = eligibility if eligibility is not None else {"eligible": True, "reasons": []}
        self.submission = submission if submission is not None else {"application_id": "APP-TEST-1"}
        self.status = status if status is not None else {"status": "under_review", "reason": None}
        self.checked = []
        self.submitted = []
        self.status_queries = []
        self.submit_unavailable = submit_unavailable

    def check_eligibility(self, scheme_id, applicant_details):
        self.checked.append((scheme_id, applicant_details))
        return self.eligibility

    def submit_application(self, application):
        self.submitted.append(application)
        if self.submit_unavailable:
            raise ToolUnavailable("submission is unavailable")
        return self.submission

    def get_status(self, application_id):
        self.status_queries.append(application_id)
        return self.status


class TestP2Adapters(unittest.TestCase):
    def test_module_hook_converts_p1_models_to_shared_payload(self):
        session = CitizenSession(phone="+919876543210", stage="selecting_scheme")
        message = IncomingMessage(
            message_id="msg-1",
            provider="mock",
            phone=session.phone,
            msg_type="text",
            text="hello",
        )

        with patch("p2_conversation.api.handle_payload", return_value={"text": "ok"}) as handler:
            self.assertEqual(handle_message(session, message), {"text": "ok"})

        payload = handler.call_args.args[0]
        self.assertEqual(payload["phone"], session.phone)
        self.assertEqual(payload["message"]["message_id"], "msg-1")
        self.assertEqual(payload["session"]["stage"], "selecting_scheme")

    def test_http_adapter_accepts_p1_contract_and_returns_agent_reply(self):
        handler = lambda payload: {"text": payload["message"]["text"], "session_updates": {}}
        client = create_app(handler).test_client()

        response = client.post(
            "/turn",
            json={
                "phone": "+919876543210",
                "message": {"type": "text", "text": "hello"},
                "session": {"stage": "idle"},
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"text": "hello", "session_updates": {}})

    def test_http_adapter_rejects_malformed_payload(self):
        response = create_app().test_client().post("/turn", json={"phone": "+919876543210"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("message", response.get_json()["error"])

    def test_default_http_handler_offers_scheme_choices(self):
        response = create_app().test_client().post(
            "/turn",
            json={
                "phone": "+919876543210",
                "message": {"type": "text", "text": "Hi"},
                "session": {"stage": "idle", "applicant_details": {}},
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.get_json()["buttons"]), 3)


class TestConversationFlow(unittest.TestCase):
    def _payload(self, *, stage="idle", scheme_id=None, details=None, text="Hi", button_id=None):
        return {
            "phone": "+919876543210",
            "message": {
                "type": "interactive" if button_id else "text",
                "text": text,
                "button_id": button_id,
            },
            "session": {
                "stage": stage,
                "scheme_id": scheme_id,
                "applicant_details": details or {},
            },
        }

    def _document_payload(
        self,
        *,
        stage="collecting_documents",
        scheme_id="SCH-PENSION",
        doc_type="aadhaar_id",
        path=None,
        context=None,
        pending_result=None,
        text="",
        button_id=None,
    ):
        return {
            "phone": "+919876543210",
            "message": {
                "type": "interactive" if button_id else ("image" if path else "text"),
                "text": text,
                "button_id": button_id,
                "media": {"local_path": str(path)} if path else None,
            },
            "session": {
                "stage": stage,
                "scheme_id": scheme_id,
                "pending_doc_type": doc_type,
                "pending_validation_result": pending_result,
                "doc_context": context or {"verified": {}},
            },
        }

    def test_missing_malayalam_copy_falls_back_to_english(self):
        self.assertEqual(
            render_message("WELCOME", "ml"),
            "Hello! I can help you with these schemes. Please choose one:",
        )
        self.assertEqual(
            render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", "ml")["title"],
            "Check eligibility",
        )

    def test_greeting_offers_three_schemes(self):
        reply = handle_payload(self._payload())

        self.assertEqual(reply["session_updates"]["stage"], "selecting_scheme")
        self.assertIn("reply English or Malayalam", reply["text"])
        self.assertEqual(
            [button["id"] for button in reply["buttons"]],
            ["SCH-MERIT", "SCH-GIRL", "SCH-PENSION"],
        )

    def test_language_switch_preserves_eligibility_progress(self):
        payload = self._payload(
            stage="eligibility_check",
            scheme_id="SCH-MERIT",
            details={"name": "Anjali Menon"},
            text="Language",
        )
        menu = handle_payload(payload)

        self.assertEqual(menu["session_updates"], {"stage": "eligibility_check"})
        malayalam = next(button for button in menu["buttons"] if button["id"].startswith("LANGUAGE:ml:"))
        payload["message"] = {"type": "interactive", "text": "", "button_id": malayalam["id"]}
        changed = handle_payload(payload)

        self.assertEqual(changed["session_updates"], {"language": "ml", "stage": "eligibility_check"})
        self.assertIn("date of birth", changed["text"])
        self.assertNotIn("applicant_details", changed["session_updates"])

        payload["session"]["language"] = changed["session_updates"]["language"]
        payload["message"] = {"type": "text", "text": "03/08/2005"}
        next_turn = handle_payload(payload)
        self.assertEqual(next_turn["session_updates"]["applicant_details"], {
            "name": "Anjali Menon",
            "dob": "2005-08-03",
        })

    def test_language_switch_preserves_pending_scheme_change(self):
        session = {
            "stage": "confirming_scheme_change",
            "scheme_id": "SCH-PENSION",
            "applicant_details": {"name": "Gopalan Nair"},
            "last_buttons": [
                {"id": "SCHEME_CHANGE:SWITCH:SCH-MERIT:eligibility_ready", "title": "Yes, switch"},
                {"id": "SCHEME_CHANGE:KEEP:SCH-PENSION:eligibility_ready", "title": "No, stay"},
            ],
        }
        payload = {
            "phone": "+919876543210",
            "message": {"type": "text", "text": "Language"},
            "session": session,
        }
        menu = handle_payload(payload)
        malayalam = next(button for button in menu["buttons"] if button["id"].startswith("LANGUAGE:ml:"))
        payload["message"] = {"type": "interactive", "text": "", "button_id": malayalam["id"]}
        changed = handle_payload(payload)

        self.assertEqual(changed["session_updates"], {"language": "ml", "stage": "confirming_scheme_change"})
        self.assertEqual(
            [button["id"] for button in changed["buttons"]],
            [
                "SCHEME_CHANGE:SWITCH:SCH-MERIT:eligibility_ready",
                "SCHEME_CHANGE:KEEP:SCH-PENSION:eligibility_ready",
            ],
        )
        self.assertIn("applicant details", changed["text"])

    def test_selects_scheme_from_typed_code_and_normalizes_answers(self):
        reply = handle_payload(self._payload(text="SCH-PENSION"))
        self.assertIn("full name", reply["text"])
        details = reply["session_updates"]["applicant_details"]

        for answer in ("Gopalan Nair", "03/08/1955", "Kerala"):
            reply = handle_payload(
                self._payload(stage="eligibility_check", scheme_id="SCH-PENSION", details=details, text=answer)
            )
            details = reply["session_updates"]["applicant_details"]

        reply = handle_payload(
            self._payload(
                stage="eligibility_check",
                scheme_id="SCH-PENSION",
                details=details,
                text="₹60,000",
            )
        )

        self.assertEqual(reply["session_updates"]["stage"], "eligibility_ready")
        self.assertEqual(
            reply["session_updates"]["applicant_details"],
            {
                "name": "Gopalan Nair",
                "dob": "1955-08-03",
                "state": "Kerala",
                "annual_income": 60000,
            },
        )

    def test_asks_one_eligibility_question_per_turn(self):
        selected = handle_payload(self._payload(button_id="SCH-MERIT"))
        self.assertIn("full name", selected["text"])
        self.assertEqual(selected["session_updates"]["stage"], "eligibility_check")

        answered = handle_payload(
            self._payload(
                stage="eligibility_check",
                scheme_id="SCH-MERIT",
                details=selected["session_updates"]["applicant_details"],
                text="Anjali Menon",
            )
        )

        self.assertEqual(answered["text"], "What is the applicant's date of birth? Please use DD/MM/YYYY.")
        self.assertEqual(answered["session_updates"]["applicant_details"], {"name": "Anjali Menon"})

    def test_invalid_answer_repeats_current_question_without_saving_it(self):
        reply = handle_payload(
            self._payload(
                stage="eligibility_check",
                scheme_id="SCH-MERIT",
                details={"name": "Anjali Menon"},
                text="not a date",
            )
        )

        self.assertIn("couldn't read that date", reply["text"])
        self.assertIn("date of birth", reply["text"])
        self.assertNotIn("applicant_details", reply["session_updates"])

    def test_ambiguous_answer_does_not_save_a_value(self):
        reply = handle_payload(
            self._payload(
                stage="eligibility_check",
                scheme_id="SCH-PENSION",
                text="I don't know",
            )
        )

        self.assertIn("answer this question", reply["text"])
        self.assertIn("full name", reply["text"])
        self.assertEqual(reply["session_updates"]["stage"], "eligibility_check")
        self.assertNotIn("applicant_details", reply["session_updates"])

    def test_completed_details_do_not_produce_an_eligibility_verdict(self):
        details = {
            "name": "Anjali Menon",
            "dob": "2007-04-12",
            "state": "Kerala",
            "annual_income": 180000,
            "marks_percentage": 91.5,
        }
        reply = handle_payload(
            self._payload(
                stage="eligibility_check",
                scheme_id="SCH-MERIT",
                details=details,
                text="unused",
            )
        )

        self.assertEqual(reply["session_updates"]["stage"], "eligibility_ready")
        self.assertIn("has not been checked", reply["text"])
        self.assertNotIn("eligible", reply["session_updates"])

    def test_pension_skips_marks_question(self):
        details = {
            "name": "Gopalan Nair",
            "dob": "1955-08-03",
            "state": "Kerala",
            "annual_income": 60000,
        }
        reply = handle_payload(
            self._payload(
                stage="eligibility_check",
                scheme_id="SCH-PENSION",
                details=details,
                text="unused",
            )
        )

        self.assertEqual(reply["session_updates"]["stage"], "eligibility_ready")
        self.assertNotIn("marks_percentage", reply["session_updates"].get("applicant_details", {}))

    def test_scheme_change_requires_confirmation_without_mutating_current_progress(self):
        context = {"verified": {"aadhaar_id": {"name": "Anjali Menon"}}}
        payload = self._payload(
            stage="collecting_documents",
            scheme_id="SCH-MERIT",
            details={"name": "Anjali Menon"},
            text="Senior Pension",
        )
        payload["session"]["doc_context"] = context
        payload["session"]["pending_doc_type"] = "income_certificate"

        reply = handle_payload(payload)

        self.assertIn("Switch from", reply["text"])
        self.assertEqual(reply["session_updates"], {"stage": "confirming_scheme_change"})
        self.assertEqual(payload["session"]["scheme_id"], "SCH-MERIT")
        self.assertEqual(payload["session"]["doc_context"], context)
        self.assertEqual(
            [button["id"].split(":")[1] for button in reply["buttons"]],
            ["SWITCH", "KEEP"],
        )

    def test_confirmed_scheme_change_keeps_only_compatible_verified_documents(self):
        details = {
            "name": "Anjali Menon",
            "dob": "2007-04-12",
            "state": "Kerala",
            "annual_income": 180000,
            "marks_percentage": 91.5,
        }
        context = {
            "verified": {
                doc_type: {}
                for doc_type in (
                    "aadhaar_id",
                    "income_certificate",
                    "bank_passbook",
                    "marksheet",
                    "bonafide_certificate",
                )
            }
        }
        payload = self._payload(
            stage="eligible_awaiting_confirmation",
            scheme_id="SCH-MERIT",
            details=details,
            text="Senior Pension",
        )
        payload["session"].update(
            {
                "doc_context": context,
                "pending_doc_type": "marksheet",
                "pending_validation_result": {"confirm": [{"field": "name"}]},
            }
        )
        prompt = handle_payload(payload)

        confirmation = self._payload(
            stage="confirming_scheme_change",
            scheme_id="SCH-MERIT",
            details=details,
            text="yes",
        )
        confirmation["session"].update(
            {
                "doc_context": context,
                "pending_doc_type": "marksheet",
                "pending_validation_result": {"confirm": [{"field": "name"}]},
                "last_buttons": prompt["buttons"],
            }
        )
        reply = handle_payload(confirmation)

        updates = reply["session_updates"]
        self.assertEqual(updates["stage"], "eligibility_ready")
        self.assertEqual(updates["scheme_id"], "SCH-PENSION")
        self.assertEqual(updates["applicant_details"], details)
        self.assertEqual(
            set(updates["doc_context"]["verified"]),
            {"aadhaar_id", "income_certificate", "bank_passbook"},
        )
        self.assertIsNone(updates["pending_doc_type"])
        self.assertIsNone(updates["pending_validation_result"])

    def test_declined_scheme_change_resumes_previous_document_prompt(self):
        payload = self._payload(
            stage="collecting_documents",
            scheme_id="SCH-MERIT",
            details={"name": "Anjali Menon"},
            text="Senior Pension",
        )
        payload["session"]["pending_doc_type"] = "income_certificate"
        prompt = handle_payload(payload)

        confirmation = self._payload(
            stage="confirming_scheme_change",
            scheme_id="SCH-MERIT",
            details={"name": "Anjali Menon"},
            text="no",
        )
        confirmation["session"].update(
            {
                "pending_doc_type": "income_certificate",
                "last_buttons": prompt["buttons"],
            }
        )
        reply = handle_payload(confirmation)

        self.assertEqual(reply["session_updates"]["stage"], "collecting_documents")
        self.assertNotIn("pending_doc_type", reply["session_updates"])
        self.assertEqual(confirmation["session"]["pending_doc_type"], "income_certificate")
        self.assertIn("progress is unchanged", reply["text"])

    def test_module_hook_runs_shared_conversation_flow(self):
        reply = handle_message(
            CitizenSession(phone="+919876543210"),
            IncomingMessage(message_id="m1", provider="mock", phone="+919876543210", msg_type="text", text="Hi"),
        )

        self.assertIn("Hello!", reply["text"])
        self.assertEqual(len(reply["buttons"]), 3)

    def test_check_documents_starts_with_first_missing_document(self):
        payload = self._payload(stage="eligibility_ready", scheme_id="SCH-PENSION", button_id="CONTINUE_DOCS")

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload)

        self.assertEqual(reply["session_updates"]["stage"], "collecting_documents")
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "aadhaar_id")
        self.assertIn("Aadhaar-style ID", reply["text"])
        self.assertIn("does not determine eligibility", reply["text"])

    def test_missing_document_reply_keeps_collection_pending_and_gives_safe_guidance(self):
        reply = handle_payload(
            self._document_payload(
                doc_type="income_certificate",
                text="I don't have it",
            )
        )

        self.assertEqual(reply["session_updates"]["stage"], "collecting_documents")
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "income_certificate")
        self.assertIn("contact the department responsible", reply["text"])
        self.assertIn("don't have verified office contact details", reply["text"])
        self.assertNotIn("application_id", reply["session_updates"])

    def test_ambiguous_document_request_repeats_the_pending_upload(self):
        reply = handle_payload(
            self._document_payload(
                doc_type="income_certificate",
                text="What do you mean?",
            )
        )

        self.assertIn("upload your *income certificate*", reply["text"])
        self.assertEqual(reply["session_updates"]["stage"], "collecting_documents")
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "income_certificate")

    def test_complete_checklist_does_not_submit_an_application(self):
        payload = self._payload(stage="eligibility_ready", scheme_id="SCH-PENSION", button_id="CONTINUE_DOCS")
        payload["session"]["doc_context"] = {
            "verified": {
                "aadhaar_id": {},
                "income_certificate": {},
                "bank_passbook": {},
            }
        }

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload)

        self.assertEqual(reply["session_updates"]["stage"], "documents_verified")
        self.assertNotIn("application_id", reply["session_updates"])
        self.assertIn("does not determine eligibility or submit an application", reply["text"])

    def test_p4_eligibility_result_is_authoritative(self):
        details = {"name": "Gopalan Nair", "dob": "1955-08-03", "state": "Kerala", "annual_income": 60000}
        payload = self._payload(
            stage="eligibility_ready",
            scheme_id="SCH-PENSION",
            details=details,
            button_id="CHECK_ELIGIBILITY",
        )
        tools = FakeP4Tools(eligibility={"eligible": True, "reasons": ["Age and income rules passed."]})

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload, tools)

        self.assertEqual(tools.checked, [("SCH-PENSION", details)])
        self.assertEqual(reply["session_updates"]["stage"], "eligible_collecting_documents")
        self.assertIn("official rules service says you are eligible", reply["text"])
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "aadhaar_id")

    def test_p4_ineligible_result_stops_document_collection(self):
        payload = self._payload(
            stage="eligibility_ready",
            scheme_id="SCH-PENSION",
            details={"name": "Gopalan Nair"},
            button_id="CHECK_ELIGIBILITY",
        )
        tools = FakeP4Tools(eligibility={"eligible": False, "reasons": ["Income exceeds the scheme limit."]})

        reply = handle_payload(payload, tools)

        self.assertEqual(reply["session_updates"]["stage"], "ineligible")
        self.assertIn("Income exceeds the scheme limit.", reply["text"])
        self.assertNotIn("pending_doc_type", reply["session_updates"])

    def test_indeterminate_p4_result_is_not_converted_to_a_verdict(self):
        payload = self._payload(
            stage="eligibility_ready",
            scheme_id="SCH-PENSION",
            details={"name": "Gopalan Nair"},
            button_id="CHECK_ELIGIBILITY",
        )
        tools = FakeP4Tools(eligibility={"eligible": None, "reasons": ["Needs department review."]})

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload, tools)

        self.assertEqual(reply["session_updates"]["stage"], "eligibility_review")
        self.assertIn("could not determine eligibility", reply["text"])
        self.assertIn("still need:", reply["text"])
        self.assertIn("contact the department office", reply["text"])
        self.assertIn("don't have verified office contact details", reply["text"])
        self.assertIn("Needs department review.", reply["text"])
        self.assertEqual([button["id"] for button in reply["buttons"]], ["CONTINUE_DOCS"])
        self.assertNotIn("eligible", reply["session_updates"])

    def test_indeterminate_eligibility_can_continue_to_p3_document_collection(self):
        payload = self._payload(
            stage="eligibility_review",
            scheme_id="SCH-PENSION",
            button_id="CONTINUE_DOCS",
        )

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload)

        self.assertEqual(reply["session_updates"]["stage"], "collecting_documents")
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "aadhaar_id")

    def test_indeterminate_eligibility_with_complete_documents_still_requires_department_review(self):
        payload = self._payload(
            stage="eligibility_ready",
            scheme_id="SCH-PENSION",
            button_id="CHECK_ELIGIBILITY",
        )
        payload["session"]["doc_context"] = {
            "verified": {
                "aadhaar_id": {},
                "income_certificate": {},
                "bank_passbook": {},
            }
        }
        tools = FakeP4Tools(eligibility={"eligible": None, "reasons": []})

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload, tools)

        self.assertEqual(reply["session_updates"]["stage"], "eligibility_review")
        self.assertIn("you've sent everything needed", reply["text"].lower())
        self.assertIn("not an approval or rejection", reply["text"])
        self.assertNotIn("application_id", reply["session_updates"])

    def test_submission_requires_verified_documents_and_persists_p4_id(self):
        context = {
            "verified": {
                "aadhaar_id": {"name": "Gopalan Nair"},
                "income_certificate": {"name": "Gopalan Nair"},
                "bank_passbook": {"name": "Gopalan Nair"},
            }
        }
        payload = self._payload(
            stage="eligible_documents_verified",
            scheme_id="SCH-PENSION",
            details={"name": "Gopalan Nair"},
            button_id="SUBMIT_APPLICATION",
        )
        payload["session"]["doc_context"] = context
        tools = FakeP4Tools()

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload, tools)

        self.assertEqual(reply["session_updates"]["application_id"], "APP-TEST-1")
        self.assertEqual(reply["session_updates"]["stage"], "submitted")
        self.assertEqual(tools.submitted[0]["check_results"], {"eligible": True, "reasons": []})
        self.assertNotIn("application_id", tools.submitted[0])

    def test_submission_does_not_call_p4_when_documents_are_missing(self):
        payload = self._payload(
            stage="eligible_documents_verified",
            scheme_id="SCH-PENSION",
            details={"name": "Gopalan Nair"},
            button_id="SUBMIT_APPLICATION",
        )
        tools = FakeP4Tools()

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload, tools)

        self.assertEqual(reply["session_updates"]["stage"], "eligible_collecting_documents")
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "aadhaar_id")
        self.assertEqual(tools.submitted, [])
        self.assertNotIn("application_id", reply["session_updates"])

    def test_submit_rechecks_eligibility_and_stops_if_rules_change(self):
        payload = self._payload(
            stage="eligible_documents_verified",
            scheme_id="SCH-PENSION",
            details={"name": "Gopalan Nair"},
            button_id="SUBMIT_APPLICATION",
        )
        payload["session"]["doc_context"] = {
            "verified": {"aadhaar_id": {}, "income_certificate": {}, "bank_passbook": {}}
        }
        tools = FakeP4Tools(eligibility={"eligible": False, "reasons": ["Income changed."]})

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload, tools)

        self.assertEqual(reply["session_updates"]["stage"], "ineligible")
        self.assertEqual(tools.submitted, [])

    def test_submit_recheck_indeterminate_routes_to_department_guidance(self):
        payload = self._payload(
            stage="eligible_documents_verified",
            scheme_id="SCH-PENSION",
            details={"name": "Gopalan Nair"},
            button_id="SUBMIT_APPLICATION",
        )
        payload["session"]["doc_context"] = {
            "verified": {"aadhaar_id": {}, "income_certificate": {}, "bank_passbook": {}}
        }
        tools = FakeP4Tools(eligibility={"eligible": None, "reasons": ["Manual review required."]})

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload, tools)

        self.assertEqual(reply["session_updates"]["stage"], "eligibility_review")
        self.assertIn("Manual review required.", reply["text"])
        self.assertIn("department office", reply["text"])
        self.assertNotIn("application_id", reply["session_updates"])
        self.assertEqual(tools.submitted, [])

    def test_status_uses_p4_result_and_application_id(self):
        payload = self._payload(
            stage="submitted",
            scheme_id="SCH-PENSION",
            text="check status",
        )
        payload["session"]["application_id"] = "APP-TEST-1"
        tools = FakeP4Tools(status={"status": "under_review", "reason": "Documents are being reviewed."})

        reply = handle_payload(payload, tools)

        self.assertEqual(tools.status_queries, ["APP-TEST-1"])
        self.assertIn("under_review", reply["text"])
        self.assertIn("Documents are being reviewed.", reply["text"])

    def test_unavailable_p4_tools_never_fabricate_results(self):
        eligibility_payload = self._payload(
            stage="eligibility_ready",
            scheme_id="SCH-PENSION",
            button_id="CHECK_ELIGIBILITY",
        )
        eligibility = handle_payload(eligibility_payload)
        self.assertEqual(eligibility["session_updates"]["stage"], "eligibility_ready")
        self.assertIn("No decision has been made.", eligibility["text"])
        self.assertNotIn("eligible", eligibility["session_updates"])

        submission_payload = self._payload(
            stage="eligible_documents_verified",
            scheme_id="SCH-PENSION",
            button_id="SUBMIT_APPLICATION",
        )
        submission_payload["session"]["doc_context"] = {
            "verified": {"aadhaar_id": {}, "income_certificate": {}, "bank_passbook": {}}
        }
        tools = FakeP4Tools(submit_unavailable=True)
        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            submission = handle_payload(submission_payload, tools)
        self.assertEqual(submission["session_updates"]["stage"], "eligible_documents_verified")
        self.assertIn("has not been submitted", submission["text"])
        self.assertNotIn("application_id", submission["session_updates"])
        self.assertEqual(len(tools.submitted), 1)

    def test_valid_document_advances_to_next_missing_document(self):
        payload = self._document_payload(path=SAMPLES / "senior_aadhaar_id.png")

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload)

        self.assertEqual(reply["session_updates"]["stage"], "collecting_documents")
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "income_certificate")
        self.assertIn("income certificate", reply["text"])
        self.assertEqual(
            reply["session_updates"]["doc_context"]["verified"]["aadhaar_id"]["name"],
            "Gopalan Nair",
        )

    def test_wrong_document_asks_for_expected_document_again(self):
        payload = self._document_payload(path=SAMPLES / "student_marksheet.png")

        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload)

        self.assertEqual(reply["session_updates"]["stage"], "collecting_documents")
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "aadhaar_id")
        self.assertIn("looks like your", reply["text"])

    def test_ambiguous_document_confirmation_does_not_confirm_a_value(self):
        payload = self._document_payload(
            stage="awaiting_confirmation",
            pending_result={
                "confirm": [{"field": "name"}],
                "citizen_message": "Is this the same person?",
            },
            text="What do you mean?",
        )

        reply = handle_payload(payload)

        self.assertIn("Please answer Yes or No", reply["text"])
        self.assertIn("Is this the same person?", reply["text"])
        self.assertEqual(reply["session_updates"]["stage"], "awaiting_confirmation")
        self.assertNotIn("pending_validation_result", reply["session_updates"])
        self.assertEqual(
            [button["id"] for button in reply["buttons"]],
            ["CONFIRM_YES", "CONFIRM_NO"],
        )

    def test_document_confirmation_yes_accepts_p3_result_and_advances(self):
        context = {"verified": {"aadhaar_id": {"name": "Anjali S Menon", "dob": "2007-04-12"}}}
        upload = self._document_payload(
            scheme_id="SCH-MERIT",
            doc_type="marksheet",
            path=SAMPLES / "bad_marksheet_name_typo.png",
            context=context,
        )
        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            confirmation = handle_payload(upload)

        self.assertEqual(confirmation["session_updates"]["stage"], "awaiting_confirmation")
        self.assertEqual(
            [button["id"] for button in confirmation["buttons"]],
            ["CONFIRM_YES", "CONFIRM_NO"],
        )

        pending = confirmation["session_updates"]["pending_validation_result"]
        retake = handle_payload(
            self._document_payload(
                stage="awaiting_confirmation",
                scheme_id="SCH-MERIT",
                doc_type="marksheet",
                context=context,
                pending_result=pending,
                text="No",
                button_id="CONFIRM_NO",
            )
        )
        self.assertEqual(retake["session_updates"]["stage"], "collecting_documents")
        self.assertIsNone(retake["session_updates"]["pending_validation_result"])
        self.assertIn("retake the document", retake["text"])

        answer = self._document_payload(
            stage="awaiting_confirmation",
            scheme_id="SCH-MERIT",
            doc_type="marksheet",
            context=context,
            pending_result=pending,
            text="Yes",
            button_id="CONFIRM_YES",
        )
        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            accepted = handle_payload(answer)

        self.assertEqual(accepted["session_updates"]["stage"], "collecting_documents")
        self.assertEqual(accepted["session_updates"]["pending_doc_type"], "income_certificate")
        self.assertIn("Anjana S Menon", accepted["session_updates"]["doc_context"]["verified"]["marksheet"]["name"])

    def test_second_request_after_ineligible_or_submitted_does_not_loop(self):
        # Fallback from ineligible clears stale scheme_id and allows picking Senior Pension
        stale = self._payload(stage="ineligible", scheme_id="SCH-GIRL", text="choose scheme")
        prompt = handle_payload(stale)
        self.assertEqual(prompt["session_updates"]["stage"], "selecting_scheme")
        self.assertIsNone(prompt["session_updates"]["scheme_id"])

        pick_pension = handle_payload(
            self._payload(stage="selecting_scheme", scheme_id="SCH-GIRL", text="Senior Pension", button_id="SCH-PENSION")
        )
        self.assertEqual(pick_pension["session_updates"]["stage"], "eligibility_check")
        self.assertEqual(pick_pension["session_updates"]["scheme_id"], "SCH-PENSION")

        # After submission, saying "hi" or picking another scheme starts a fresh application
        sub_hi = self._payload(stage="submitted", scheme_id="SCH-GIRL", text="hi")
        sub_hi["session"]["application_id"] = "APP-1"
        fresh = handle_payload(sub_hi)
        self.assertEqual(fresh["session_updates"]["stage"], "selecting_scheme")
        self.assertIsNone(fresh["session_updates"]["scheme_id"])
        self.assertIsNone(fresh["session_updates"]["application_id"])

    def test_gemini_nlu_extracts_malayalam_scheme_and_multi_fields(self):
        from unittest.mock import MagicMock

        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": (
                            '{"language":"ml","intent":"select_scheme","scheme_id":"SCH-MERIT",'
                            '"extracted_details":{"name":"Anjali S Menon","dob":"2007-04-12","state":"Kerala","annual_income":180000,"marks_percentage":null,"gender":"Female"},'
                            '"corrected_value":null,"answer_to_user_question":null}'
                        )
                    }]
                }
            }]
        }
        trans_resp = MagicMock(status_code=200)
        trans_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "നിങ്ങളുടെ മാർക്ക് ശതമാനം എത്രയാണ്?"}]}}]
        }
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "P2_USE_LLM": "true"}):
            with patch("p2_conversation.llm.requests.post", side_effect=[mock_resp, trans_resp]):
                reply = handle_payload(self._payload(text="എന്റെ മകൾക്ക് സ്കോളർഷിപ്പ് വേണം"))

        self.assertEqual(reply["session_updates"]["scheme_id"], "SCH-MERIT")
        self.assertEqual(reply["session_updates"]["language"], "ml")
        self.assertEqual(reply["session_updates"]["applicant_details"]["annual_income"], 180000)
        self.assertIn("മാർക്ക്", reply["text"])

    def test_documents_verified_allows_checking_eligibility_to_submit(self):
        payload = self._payload(
            stage="documents_verified",
            scheme_id="SCH-PENSION",
            details={"name": "Gopalan Nair", "dob": "1955-08-03", "state": "Kerala", "annual_income": 60000},
            button_id="CHECK_ELIGIBILITY",
        )
        payload["session"]["doc_context"] = {
            "verified": {"aadhaar_id": {}, "income_certificate": {}, "bank_passbook": {}}
        }
        tools = FakeP4Tools()
        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload, tools)
        self.assertEqual(reply["session_updates"]["stage"], "eligible_documents_verified")
        self.assertEqual(reply["buttons"][0]["id"], "SUBMIT_APPLICATION")

    def test_first_document_rejects_name_and_dob_mismatch_against_applicant_details(self):
        payload = self._document_payload(
            stage="eligible_collecting_documents",
            scheme_id="SCH-MERIT",
            doc_type="aadhaar_id",
            path=SAMPLES / "student_aadhaar_id.png",
        )
        payload["session"]["applicant_details"] = {
            "name": "Souparnika V P",
            "dob": "2007-03-17",
            "state": "Kerala",
            "annual_income": 120000,
            "marks_percentage": 99.9,
        }
        with patch.dict(os.environ, {"DOCS_EXTRACTOR": "mock"}):
            reply = handle_payload(payload)
        self.assertEqual(reply["session_updates"]["stage"], "eligible_collecting_documents")
        self.assertEqual(reply["session_updates"]["pending_doc_type"], "aadhaar_id")
        self.assertIn("Souparnika V P", reply["text"])
        self.assertIn("Anjali S Menon", reply["text"])
        self.assertNotIn("doc_context", reply["session_updates"])


if __name__ == "__main__":
    unittest.main()
