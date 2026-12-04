import unittest
from unittest.mock import patch

from p1_bot_core.models import CitizenSession, IncomingMessage
from p2_conversation.api import create_app, handle_message, handle_payload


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

    def test_greeting_offers_three_schemes(self):
        reply = handle_payload(self._payload())

        self.assertEqual(reply["session_updates"]["stage"], "selecting_scheme")
        self.assertEqual(
            [button["id"] for button in reply["buttons"]],
            ["SCH-MERIT", "SCH-GIRL", "SCH-PENSION"],
        )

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
        self.assertIn("has not been decided", reply["text"])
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

    def test_module_hook_runs_shared_conversation_flow(self):
        reply = handle_message(
            CitizenSession(phone="+919876543210"),
            IncomingMessage(message_id="m1", provider="mock", phone="+919876543210", msg_type="text", text="Hi"),
        )

        self.assertIn("Hello!", reply["text"])
        self.assertEqual(len(reply["buttons"]), 3)


if __name__ == "__main__":
    unittest.main()
