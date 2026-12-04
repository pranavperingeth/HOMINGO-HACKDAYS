import unittest
from unittest.mock import patch

from p1_bot_core.models import CitizenSession, IncomingMessage
from p2_conversation.api import create_app, handle_message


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

    def test_unimplemented_default_handler_is_explicit(self):
        response = create_app().test_client().post(
            "/turn",
            json={"phone": "+919876543210", "message": {}, "session": {}},
        )

        self.assertEqual(response.status_code, 501)
        self.assertIn("not implemented", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
