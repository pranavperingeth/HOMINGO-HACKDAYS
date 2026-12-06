"""Comprehensive unit and integration tests for P1 Bot Core."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from p1_bot_core.app import create_app
from p1_bot_core.config import Settings
from p1_bot_core.formatting import build_meta_message_payload, format_buttons_as_text, normalize_button_selection
from p1_bot_core.media import MediaStore
from p1_bot_core.models import QuickReplyButton
from p1_bot_core.providers import (
    EvolutionAPIProvider,
    MetaCloudProvider,
    MockWhatsAppProvider,
    TwilioWhatsAppProvider,
    WAHAProvider,
)
from p1_bot_core.reliability import PermanentError, mask_phone, normalize_phone
from p1_bot_core.session_store import SessionStore

SAMPLES_DIR = REPO_ROOT / "p3_documents" / "samples"


class TestReliabilityAndFormatting(unittest.TestCase):
    def test_phone_normalization_and_masking(self):
        self.assertEqual(normalize_phone("whatsapp:+91 98765-43210"), "+919876543210")
        self.assertEqual(normalize_phone("919876543210"), "+919876543210")
        self.assertEqual(mask_phone("+919876543210"), "+91****3210")
        self.assertEqual(mask_phone("12345"), "***")

    def test_meta_interactive_button_and_list_payloads(self):
        btns3 = [QuickReplyButton(id=f"id{i}", title=f"Option {i} very long label") for i in range(1, 4)]
        p_btn = build_meta_message_payload("919876543210", "Pick one:", btns3)
        self.assertEqual(p_btn["type"], "interactive")
        self.assertEqual(p_btn["interactive"]["type"], "button")
        self.assertEqual(len(p_btn["interactive"]["action"]["buttons"]), 3)
        self.assertLessEqual(len(p_btn["interactive"]["action"]["buttons"][0]["reply"]["title"]), 20)

        btns5 = [QuickReplyButton(id=f"id{i}", title=f"Opt {i}") for i in range(1, 6)]
        p_list = build_meta_message_payload("919876543210", "Pick one:", btns5)
        self.assertEqual(p_list["interactive"]["type"], "list")
        self.assertEqual(len(p_list["interactive"]["action"]["sections"][0]["rows"]), 5)

    def test_twilio_text_buttons_and_selection_resolution(self):
        btns = [QuickReplyButton(id="SCH-MERIT", title="Merit Scholarship"), QuickReplyButton(id="SCH-GIRL", title="Girl Child")]
        rendered = format_buttons_as_text("Choose:", btns)
        self.assertIn("1. *Merit Scholarship*", rendered)
        last = [b.to_dict() for b in btns]
        self.assertEqual(normalize_button_selection("1", last), "SCH-MERIT")
        self.assertEqual(normalize_button_selection("girl child", last), "SCH-GIRL")
        self.assertIsNone(normalize_button_selection("99", last))


class TestSessionStoreAndMedia(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = str(Path(self.tmp) / "test.db")
        self.media_dir = str(Path(self.tmp) / "media")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_session_persistence_and_dedup(self):
        store = SessionStore(self.db_path)
        s = store.get_or_create("whatsapp:+919876543210")
        s.stage = "collecting_documents"
        s.scheme_id = "SCH-PENSION"
        s.application_id = "APP-123"
        s.doc_context = {"verified": {"aadhaar_id": {"name": "Gopalan Nair"}}}
        store.save(s)
        store.close()

        reopened = SessionStore(self.db_path)
        loaded = reopened.get("+919876543210")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.scheme_id, "SCH-PENSION")
        self.assertEqual(loaded.doc_context["verified"]["aadhaar_id"]["name"], "Gopalan Nair")
        self.assertEqual(reopened.find_phone_by_application("APP-123"), "+919876543210")
        self.assertTrue(reopened.claim_event("meta", "msg-1"))
        self.assertFalse(reopened.claim_event("meta", "msg-1"))
        reopened.close()

    def test_media_store_saves_and_enforces_limit(self):
        ms = MediaStore(self.media_dir, max_bytes=1024)
        att = ms.save_bytes(phone="+919876543210", message_id="m1", data=b"PNGDATA", mime_type="image/png")
        self.assertTrue(Path(att.local_path).exists())
        self.assertTrue(att.local_path.endswith(".png"))
        with self.assertRaises(PermanentError):
            ms.save_bytes(phone="+919876543210", message_id="m2", data=b"x" * 2048, mime_type="image/png")


class TestTwilioAndMetaProviders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.media_store = MediaStore(str(Path(self.tmp) / "media"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_twilio_signature_parse_and_retry_download(self):
        cfg = Settings(
            provider="twilio",
            twilio_account_sid="AC123",
            twilio_auth_token="secret-token",
            twilio_verify_signature=True,
            retry_max_attempts=2,
            retry_base_delay_seconds=0.01,
        )
        p = TwilioWhatsAppProvider(cfg)
        url = "https://example.com/webhook/twilio"
        params = {"Body": "hi", "From": "whatsapp:+919876543210", "MessageSid": "SM111", "NumMedia": "1",
                  "MediaUrl0": "https://api.twilio.com/media/1", "MediaContentType0": "image/jpeg"}
        raw_body = urlencode(params).encode("utf-8")
        signed = url + "".join(f"{k}{params[k]}" for k in sorted(params))
        sig = base64.b64encode(hmac.new(b"secret-token", signed.encode("utf-8"), hashlib.sha1).digest()).decode("utf-8")

        ok, _, code = p.verify_webhook(method="POST", headers={"X-Twilio-Signature": sig}, args={}, raw_body=raw_body, url=url)
        self.assertTrue(ok)
        self.assertEqual(code, 200)

        ok_bad, _, code_bad = p.verify_webhook(method="POST", headers={"X-Twilio-Signature": "wrong"}, args={}, raw_body=raw_body, url=url)
        self.assertFalse(ok_bad)
        self.assertEqual(code_bad, 403)

        msgs = p.parse_webhook(form_data=params, json_data=None)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].msg_type, "image")

        fail_resp = MagicMock(status_code=503, text="busy")
        good_resp = MagicMock(status_code=200, content=b"JPEG_BYTES", headers={"Content-Type": "image/jpeg"})
        with patch("p1_bot_core.providers.requests.get", side_effect=[fail_resp, good_resp]) as m_get:
            downloaded = p.download_media(msgs[0].media, self.media_store, msgs[0].phone, msgs[0].message_id)
            self.assertEqual(m_get.call_count, 2)
            self.assertTrue(Path(downloaded.local_path).exists())

    def test_meta_challenge_signature_parse_and_two_step_download(self):
        cfg = Settings(
            provider="meta",
            meta_access_token="tok",
            meta_phone_number_id="1001",
            meta_verify_token="verify-me",
            meta_app_secret="app-sec",
            retry_max_attempts=2,
            retry_base_delay_seconds=0.01,
        )
        p = MetaCloudProvider(cfg)
        ok, challenge, code = p.verify_webhook(
            method="GET", headers={}, args={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "999"},
            raw_body=b"", url=""
        )
        self.assertTrue(ok)
        self.assertEqual(challenge, "999")
        self.assertEqual(code, 200)

        payload = {
            "entry": [{
                "changes": [{
                    "value": {
                        "messages": [
                            {"id": "wamid.1", "from": "919876543210", "type": "interactive",
                             "interactive": {"type": "button_reply", "button_reply": {"id": "SCH-MERIT", "title": "Merit"}}},
                            {"id": "wamid.2", "from": "919876543210", "type": "image",
                             "image": {"id": "media-99", "mime_type": "image/png"}},
                        ]
                    }
                }]
            }]
        }
        raw = json.dumps(payload).encode("utf-8")
        sig = "sha256=" + hmac.new(b"app-sec", raw, hashlib.sha256).hexdigest()
        ok_post, _, _ = p.verify_webhook(method="POST", headers={"X-Hub-Signature-256": sig}, args={}, raw_body=raw, url="")
        self.assertTrue(ok_post)

        msgs = p.parse_webhook(form_data={}, json_data=payload)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0].button_id, "SCH-MERIT")
        self.assertEqual(msgs[1].media.media_id, "media-99")

        lookup_resp = MagicMock(status_code=200)
        lookup_resp.json.return_value = {"url": "https://lookaside.fbsbx.com/file/1", "mime_type": "image/png"}
        bin_resp = MagicMock(status_code=200, content=b"PNG_DATA")
        with patch("p1_bot_core.providers.requests.get", side_effect=[lookup_resp, bin_resp]):
            saved = p.download_media(msgs[1].media, self.media_store, msgs[1].phone, msgs[1].message_id)
            self.assertEqual(Path(saved.local_path).read_bytes(), b"PNG_DATA")


class TestEvolutionAPIProvider(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.media_store = MediaStore(str(Path(self.tmp) / "media"))
        self.cfg = Settings(
            provider="evolution",
            db_path=str(Path(self.tmp) / "evo.db"),
            media_dir=str(Path(self.tmp) / "media"),
            evolution_api_url="http://evo.local:8080",
            evolution_api_key="evo-key-123",
            evolution_instance="citizen-bot",
            evolution_webhook_secret="evo-wh-sec",
            whatsapp_allowed_numbers="+919876543210",
            retry_max_attempts=2,
            retry_base_delay_seconds=0.01,
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_verify_parse_filters_and_media_download(self):
        p = EvolutionAPIProvider(self.cfg)
        ok, _, code = p.verify_webhook(
            method="POST", headers={"X-Webhook-Secret": "evo-wh-sec"}, args={}, raw_body=b"{}", url=""
        )
        self.assertTrue(ok)
        self.assertEqual(code, 200)

        bad, _, bad_code = p.verify_webhook(
            method="POST", headers={"X-Webhook-Secret": "nope"}, args={}, raw_body=b"{}", url=""
        )
        self.assertFalse(bad)
        self.assertEqual(bad_code, 401)

        # Non-upsert events, fromMe, and group messages are ignored
        self.assertEqual(p.parse_webhook(form_data={}, json_data={"event": "connection.update", "data": {}}), [])
        self.assertEqual(
            p.parse_webhook(
                form_data={},
                json_data={
                    "event": "messages.upsert",
                    "data": [
                        {"key": {"id": "own1", "fromMe": True, "remoteJid": "919876543210@s.whatsapp.net"},
                         "message": {"conversation": "bot echo"}},
                        {"key": {"id": "grp1", "fromMe": False, "remoteJid": "1203630000@g.us"},
                         "message": {"conversation": "group chatter"}},
                    ],
                },
            ),
            [],
        )

        # Parse text (via @lid + remoteJidAlt), interactive button reply, and image (with getBase64FromMediaMessage retry)
        upsert_payload = {
            "event": "MESSAGES_UPSERT",
            "instance": "citizen-bot",
            "data": [
                {
                    "key": {"id": "evo-1", "fromMe": False, "remoteJid": "12345@lid", "remoteJidAlt": "919876543210@s.whatsapp.net"},
                    "message": {"extendedTextMessage": {"text": "Hi there"}},
                },
                {
                    "key": {"id": "evo-2", "fromMe": False, "remoteJid": "919876543210@s.whatsapp.net"},
                    "message": {"buttonsResponseMessage": {"selectedButtonId": "SCH-GIRL", "selectedDisplayText": "Girl Child"}},
                },
                {
                    "key": {"id": "evo-3", "fromMe": False, "remoteJid": "919876543210@s.whatsapp.net"},
                    "message": {"imageMessage": {"mimetype": "image/png", "caption": "my id"}},
                },
            ],
        }
        msgs = p.parse_webhook(form_data={}, json_data=upsert_payload)
        self.assertEqual(len(msgs), 3)
        self.assertEqual(msgs[0].phone, "+919876543210")
        self.assertEqual(msgs[0].text, "Hi there")
        self.assertEqual(msgs[1].button_id, "SCH-GIRL")
        self.assertEqual(msgs[2].msg_type, "image")

        b64_sample = base64.b64encode(b"EVO_PNG_BYTES").decode("ascii")
        fail_resp = MagicMock(status_code=503, text="busy")
        good_resp = MagicMock(status_code=200, content=b"{}")
        good_resp.json.return_value = {"base64": f"data:image/png;base64,{b64_sample}"}
        with patch("p1_bot_core.providers.requests.post", side_effect=[fail_resp, good_resp]) as m_post:
            att = p.download_media(msgs[2].media, self.media_store, msgs[2].phone, msgs[2].message_id)
            self.assertEqual(m_post.call_count, 2)
            self.assertEqual(Path(att.local_path).read_bytes(), b"EVO_PNG_BYTES")
            self.assertIn("/chat/getBase64FromMediaMessage/citizen-bot", m_post.call_args[0][0])

        # Inline base64 shortcut (WEBHOOK_BASE64=true) avoids network call
        inline_payload = {
            "event": "messages.upsert",
            "data": {
                "key": {"id": "evo-4", "fromMe": False, "remoteJid": "919876543210@s.whatsapp.net"},
                "message": {"imageMessage": {"mimetype": "image/jpeg", "base64": base64.b64encode(b"INLINE_JPG").decode("ascii")}},
            },
        }
        inline_msgs = p.parse_webhook(form_data={}, json_data=inline_payload)
        saved_inline = p.download_media(inline_msgs[0].media, self.media_store, inline_msgs[0].phone, inline_msgs[0].message_id)
        self.assertEqual(Path(saved_inline.local_path).read_bytes(), b"INLINE_JPG")

    def test_outbound_send_text_interactive_and_media_and_flask_route(self):
        p = EvolutionAPIProvider(self.cfg)
        ok_resp = MagicMock(status_code=201, content=b"{}")
        ok_resp.json.return_value = {"key": {"id": "sent-evo-1"}}
        btns = [QuickReplyButton(id="SCH-MERIT", title="Merit Scholarship"), QuickReplyButton(id="SCH-GIRL", title="Girl Child")]

        # Default numbered text mode (reliable across Baileys versions)
        with patch("p1_bot_core.providers.requests.post", return_value=ok_resp) as m_post:
            mid = p.send_text("+919876543210", "Choose scheme:", buttons=btns)
            self.assertEqual(mid, "sent-evo-1")
            self.assertIn("/message/sendText/citizen-bot", m_post.call_args[0][0])
            self.assertEqual(m_post.call_args[1]["headers"]["apikey"], "evo-key-123")
            self.assertIn("1. *Merit Scholarship*", m_post.call_args[1]["json"]["text"])

        # Interactive buttons mode when enabled
        p.settings.evolution_use_interactive = True
        with patch("p1_bot_core.providers.requests.post", return_value=ok_resp) as m_post:
            p.send_text("+919876543210", "Choose scheme:", buttons=btns)
            self.assertIn("/message/sendButtons/citizen-bot", m_post.call_args[0][0])

        # Local image upload via sendMedia
        with patch("p1_bot_core.providers.requests.post", return_value=ok_resp) as m_post:
            p.send_image("+919876543210", str(SAMPLES_DIR / "student_aadhaar_id.png"), caption="Sample")
            self.assertIn("/message/sendMedia/citizen-bot", m_post.call_args[0][0])
            self.assertEqual(m_post.call_args[1]["json"]["mediatype"], "image")

        # Full Flask webhook integration (both /webhook/evolution and /webhook/evolution/messages-upsert)
        app = create_app(settings=self.cfg)
        try:
            client = app.test_client()
            with patch("p1_bot_core.providers.requests.post", return_value=ok_resp) as m_post:
                unauth = client.post("/webhook/evolution", json={"event": "messages.upsert", "data": {}})
                self.assertEqual(unauth.status_code, 401)

                r = client.post(
                    "/webhook/evolution/messages-upsert",
                    headers={"apikey": "evo-wh-sec"},
                    json={
                        "event": "messages.upsert",
                        "data": {
                            "key": {"id": "evo-fl-1", "fromMe": False, "remoteJid": "919876543210@s.whatsapp.net"},
                            "message": {"conversation": "hi"},
                        },
                    },
                )
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.get_json()["results"][0]["stage"], "selecting_scheme")
                self.assertEqual(m_post.call_count, 1)
        finally:
            app.extensions["p1"]["store"].close()


class TestWAHAProvider(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.media_store = MediaStore(str(Path(self.tmp) / "media"))
        self.cfg = Settings(
            provider="waha",
            db_path=str(Path(self.tmp) / "waha.db"),
            media_dir=str(Path(self.tmp) / "media"),
            waha_api_url="http://localhost:3005",
            waha_api_key="waha-key-1",
            waha_session="default",
            waha_webhook_secret="waha-wh-sec",
            whatsapp_allowed_numbers="+919876543210",
            retry_max_attempts=2,
            retry_base_delay_seconds=0.01,
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_send_text_resolves_gows_phone_jid_to_lid(self):
        p = WAHAProvider(self.cfg)
        msg = p.parse_webhook(
            form_data={},
            json_data={
                "event": "message",
                "session": "default",
                "payload": {
                    "id": "gows-in-1",
                    "from": "919876543210@s.whatsapp.net",
                    "fromMe": False,
                    "body": "hi",
                },
            },
        )[0]
        lid_resp = MagicMock(status_code=200, text="", content=b'{"lid":"123456789012345@lid"}')
        lid_resp.json.return_value = {"lid": "123456789012345@lid"}
        send_resp = MagicMock(status_code=201, content=b'{"id":"gows-out-1"}')
        send_resp.json.return_value = {"id": "gows-out-1"}
        with patch("p1_bot_core.providers.requests.get", return_value=lid_resp) as m_get, patch(
            "p1_bot_core.providers.requests.post", return_value=send_resp
        ) as m_post:
            p.send_text(msg.phone, "reply")
        self.assertIn("/api/default/lids/pn/919876543210", m_get.call_args[0][0])
        self.assertEqual(m_post.call_args[1]["json"]["chatId"], "123456789012345@lid")

    def test_waha_blocks_unallowlisted_outbound_recipients(self):
        cfg = Settings(
            provider="waha",
            waha_api_url="http://localhost:3005",
            whatsapp_allowed_numbers="+911111111111",
        )
        p = WAHAProvider(cfg)
        with patch("p1_bot_core.providers.requests.post") as m_post:
            with self.assertRaisesRegex(PermanentError, "not in WHATSAPP_ALLOWED_NUMBERS"):
                p.send_text("+919876543210", "blocked")
            with self.assertRaisesRegex(PermanentError, "not in WHATSAPP_ALLOWED_NUMBERS"):
                p.send_image("+919876543210", "https://example.test/image.png")
        m_post.assert_not_called()

    def test_gows_lid_message_uses_sender_alt_phone_and_keeps_lid_for_reply(self):
        p = WAHAProvider(self.cfg)
        msg = p.parse_webhook(
            form_data={},
            json_data={
                "event": "message",
                "session": "default",
                "payload": {
                    "id": "gows-lid-in-1",
                    "from": "123456789012345@lid",
                    "fromMe": False,
                    "body": "hi",
                    "_data": {
                        "Info": {
                            "Chat": "123456789012345@lid",
                            "SenderAlt": "919876543210@s.whatsapp.net",
                        }
                    },
                },
            },
        )[0]
        self.assertEqual(msg.phone, "+919876543210")
        send_resp = MagicMock(status_code=201, content=b'{"id":"gows-lid-out-1"}')
        send_resp.json.return_value = {"id": "gows-lid-out-1"}
        with patch("p1_bot_core.providers.requests.get") as m_get, patch(
            "p1_bot_core.providers.requests.post", return_value=send_resp
        ) as m_post:
            p.send_text(msg.phone, "reply")
        m_get.assert_not_called()
        self.assertEqual(m_post.call_args[1]["json"]["chatId"], "123456789012345@lid")

    def test_verify_parse_filters_media_download_and_flask_route(self):
        p = WAHAProvider(self.cfg)
        ok, _, code = p.verify_webhook(
            method="POST", headers={"X-Webhook-Secret": "waha-wh-sec"}, args={}, raw_body=b"{}", url=""
        )
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        bad, _, bad_code = p.verify_webhook(
            method="POST", headers={"X-Webhook-Secret": "wrong"}, args={}, raw_body=b"{}", url=""
        )
        self.assertFalse(bad)
        self.assertEqual(bad_code, 401)

        # Ignore non-message events, fromMe, and groups
        self.assertEqual(p.parse_webhook(form_data={}, json_data={"event": "session.status", "payload": {}}), [])
        self.assertEqual(
            p.parse_webhook(
                form_data={},
                json_data={"event": "message", "payload": {"id": "1", "fromMe": True, "from": "919876543210@c.us", "body": "x"}},
            ),
            [],
        )
        self.assertEqual(
            p.parse_webhook(
                form_data={},
                json_data={"event": "message", "payload": {"id": "2", "fromMe": False, "from": "12036300@g.us", "body": "grp"}},
            ),
            [],
        )

        # Parse inbound media webhook (rewriting internal :3000 file URL to configured :3005)
        img_payload = {
            "event": "message",
            "session": "default",
            "payload": {
                "id": "false_919876543210@c.us_ABC",
                "from": "919876543210@c.us",
                "fromMe": False,
                "body": "aadhaar",
                "hasMedia": True,
                "media": {
                    "url": "http://localhost:3000/api/files/default/abc.png",
                    "mimetype": "image/png",
                    "filename": "abc.png",
                },
            },
        }
        msgs = p.parse_webhook(form_data={}, json_data=img_payload)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].phone, "+919876543210")
        self.assertEqual(msgs[0].msg_type, "image")

        fail_resp = MagicMock(status_code=503, text="busy")
        good_resp = MagicMock(status_code=200, content=b"WAHA_PNG", headers={"Content-Type": "image/png"})
        with patch("p1_bot_core.providers.requests.get", side_effect=[fail_resp, good_resp]) as m_get:
            saved = p.download_media(msgs[0].media, self.media_store, msgs[0].phone, msgs[0].message_id)
            self.assertEqual(m_get.call_count, 2)
            self.assertTrue(m_get.call_args[0][0].startswith("http://localhost:3005/api/files/"))
            self.assertEqual(m_get.call_args[1]["headers"]["X-Api-Key"], "waha-key-1")
            self.assertEqual(Path(saved.local_path).read_bytes(), b"WAHA_PNG")

        # Outbound sendText and Flask /webhook/waha route
        ok_resp = MagicMock(status_code=201, content=b"{}")
        ok_resp.json.return_value = {"id": "waha-out-1"}
        app = create_app(settings=self.cfg)
        try:
            client = app.test_client()
            with patch("p1_bot_core.providers.requests.post", return_value=ok_resp) as m_post:
                r = client.post(
                    "/webhook/waha",
                    headers={"X-Webhook-Secret": "waha-wh-sec"},
                    json={
                        "event": "message",
                        "session": "default",
                        "payload": {
                            "id": "waha-in-1",
                            "from": "123456789012345@lid",
                            "fromMe": False,
                            "body": "hi",
                            "hasMedia": False,
                            "_data": {"key": {"remoteJidAlt": "919876543210@c.us"}},
                        },
                    },
                )
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.get_json()["results"][0]["stage"], "selecting_scheme")
                self.assertIn("/api/sendText", m_post.call_args[0][0])
                self.assertEqual(m_post.call_args[1]["headers"]["X-Api-Key"], "waha-key-1")
                self.assertEqual(m_post.call_args[1]["json"]["chatId"], "123456789012345@lid")
        finally:
            app.extensions["p1"]["store"].close()

    def test_waha_webhook_ignores_non_allowlisted_number(self):
        cfg = Settings(
            provider="waha",
            db_path=str(Path(self.tmp) / "allowlist.db"),
            media_dir=str(Path(self.tmp) / "allowlist-media"),
            waha_api_url="http://localhost:3005",
            waha_webhook_secret="waha-wh-sec",
            whatsapp_allowed_numbers="+911111111111",
        )
        app = create_app(settings=cfg)
        try:
            with patch("p1_bot_core.providers.requests.post") as m_post:
                response = app.test_client().post(
                    "/webhook/waha",
                    headers={"X-Webhook-Secret": "waha-wh-sec"},
                    json={
                        "event": "message",
                        "payload": {
                            "id": "blocked-client-1",
                            "from": "919876543210@c.us",
                            "fromMe": False,
                            "body": "hi",
                        },
                    },
                )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()["results"][0]["status"], "ignored")
            self.assertIsNone(app.extensions["p1"]["store"].get("+919876543210"))
            m_post.assert_not_called()

            notification, status = app.extensions["p1"]["notifier"].handle_status_event(
                {"phone": "+919876543210", "new_status": "under_review"}
            )
            self.assertEqual(status, 200)
            self.assertEqual(notification["status"], "ignored")
            m_post.assert_not_called()

            store = app.extensions["p1"]["store"]
            blocked_session = store.get_or_create("+919876543210")
            blocked_session.stage = "collecting_documents"
            blocked_session.last_user_msg_at = "2020-01-01T00:00:00+00:00"
            store.save(blocked_session)
            self.assertEqual(
                app.extensions["p1"]["reminders"].run_once(now=datetime.now(timezone.utc)),
                [],
            )
            m_post.assert_not_called()
        finally:
            app.extensions["p1"]["store"].close()

    def test_waha_webhook_allowlist_applies_when_mock_is_primary(self):
        cfg = Settings(
            provider="mock",
            db_path=str(Path(self.tmp) / "mock-primary.db"),
            media_dir=str(Path(self.tmp) / "mock-primary-media"),
            waha_webhook_secret="waha-wh-sec",
            whatsapp_allowed_numbers="+911111111111",
        )
        app = create_app(settings=cfg)
        try:
            response = app.test_client().post(
                "/webhook/waha",
                headers={"X-Webhook-Secret": "waha-wh-sec"},
                json={
                    "event": "message",
                    "payload": {
                        "id": "blocked-with-mock-primary",
                        "from": "919876543210@c.us",
                        "fromMe": False,
                        "body": "hi",
                    },
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()["results"][0]["status"], "ignored")
            self.assertIsNone(app.extensions["p1"]["store"].get("+919876543210"))
        finally:
            app.extensions["p1"]["store"].close()


class TestEndToEndBotRouterAndPhase2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = Settings(
            provider="mock",
            db_path=str(Path(self.tmp) / "bot.db"),
            media_dir=str(Path(self.tmp) / "media"),
            internal_webhook_secret="p4-secret",
            whatsapp_allowed_numbers="+919111122222,+919111133333",
            idle_reminder_seconds=60,
            max_reminders=2,
            retry_max_attempts=2,
            retry_base_delay_seconds=0.01,
        )
        self.app = create_app(settings=self.cfg)
        self.client = self.app.test_client()
        self.p1 = self.app.extensions["p1"]
        self.provider: MockWhatsAppProvider = self.p1["provider"]

    def tearDown(self):
        self.p1["store"].close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _post_mock(self, payload: dict):
        resp = self.client.post("/webhook/mock", json=payload)
        self.assertEqual(resp.status_code, 200)
        return resp.get_json()

    def test_full_pension_flow_and_proactive_p4_status_and_dedup(self):
        phone = "+919876543210"
        # 1. Citizen says hi
        r1 = self._post_mock({"message_id": "m1", "phone": phone, "type": "text", "text": "Hi"})
        self.assertEqual(r1["results"][0]["stage"], "selecting_scheme")
        self.assertEqual(len(r1["outbox"][0]["buttons"]), 3)

        # Duplicate message ignored
        r_dup = self._post_mock({"message_id": "m1", "phone": phone, "type": "text", "text": "Hi"})
        self.assertEqual(r_dup["results"][0]["status"], "duplicate")
        self.assertEqual(len(self.provider.outbox), 1)

        # 2. Citizen picks option 3 (Senior Pension) via numeric reply
        r2 = self._post_mock({"message_id": "m2", "phone": phone, "type": "text", "text": "3"})
        self.assertEqual(r2["results"][0]["stage"], "collecting_documents")
        self.assertIn("Aadhaar-style ID", r2["outbox"][0]["text"])

        # 3. Citizen uploads 3 clean senior docs
        for idx, fname in enumerate(["senior_aadhaar_id.png", "senior_income_cert.png", "senior_passbook.png"], start=3):
            res = self._post_mock({
                "message_id": f"m{idx}",
                "phone": phone,
                "type": "image",
                "local_path": str(SAMPLES_DIR / fname),
                "mime_type": "image/png",
            })
        self.assertEqual(res["results"][0]["stage"], "submitted")
        self.assertIn("Application submitted!", res["outbox"][0]["text"])

        sess = self.p1["store"].get(phone)
        app_id = sess.application_id
        self.assertTrue(app_id.startswith("APP-2026-"))

        # 4. P4 triggers proactive status update WITHOUT passing phone (resolved via application_id!)
        # Unauthorized without secret
        unauth = self.client.post("/events/status-update", json={"application_id": app_id, "new_status": "under_review"})
        self.assertEqual(unauth.status_code, 401)

        ev = self.client.post(
            "/events/status-update",
            headers={"X-Webhook-Secret": "p4-secret"},
            json={
                "event_id": "evt-100",
                "application_id": app_id,
                "scheme_id": "SCH-PENSION",
                "old_status": "submitted",
                "new_status": "under_review",
                "other_eligible_schemes": ["SCH-GIRL"],
                "lang": "en",
            },
        )
        self.assertEqual(ev.status_code, 200)
        self.assertEqual(ev.get_json()["status"], "sent")
        last_msg = self.provider.outbox[-1]["text"]
        self.assertIn("Under Review", last_msg)
        self.assertIn("Girl Child Higher Education Support", last_msg)

        # Duplicate event_id is deduplicated
        ev_dup = self.client.post(
            "/events/status-update",
            headers={"X-Webhook-Secret": "p4-secret"},
            json={"event_id": "evt-100", "application_id": app_id, "new_status": "under_review"},
        )
        self.assertEqual(ev_dup.get_json()["status"], "duplicate")

    def test_confirmation_flow_unsupported_media_and_inactivity_resume(self):
        phone = "+919000000001"
        self._post_mock({"message_id": "c1", "phone": phone, "type": "text", "text": "SCH-MERIT"})
        self._post_mock({
            "message_id": "c2", "phone": phone, "type": "image",
            "local_path": str(SAMPLES_DIR / "student_aadhaar_id.png"), "mime_type": "image/png",
        })
        self._post_mock({
            "message_id": "c3", "phone": phone, "type": "image",
            "local_path": str(SAMPLES_DIR / "student_income_cert.png"), "mime_type": "image/png",
        })
        # Upload marksheet with name typo -> needs_confirmation
        r_conf = self._post_mock({
            "message_id": "c4", "phone": phone, "type": "image",
            "local_path": str(SAMPLES_DIR / "bad_marksheet_name_typo.png"), "mime_type": "image/png",
        })
        self.assertEqual(r_conf["results"][0]["stage"], "awaiting_confirmation")
        self.assertEqual([b["id"] for b in r_conf["outbox"][0]["buttons"]], ["CONFIRM_YES", "CONFIRM_NO"])

        # Citizen replies "1" -> CONFIRM_YES -> advances to bonafide_certificate
        r_yes = self._post_mock({"message_id": "c5", "phone": phone, "type": "text", "text": "1"})
        self.assertEqual(r_yes["results"][0]["stage"], "collecting_documents")
        self.assertIn("bonafide", r_yes["outbox"][0]["text"].lower())

        # Unsupported media type handled gracefully
        r_unsup = self._post_mock({"message_id": "c6", "phone": phone, "type": "unsupported"})
        self.assertEqual(r_unsup["results"][0]["status"], "unsupported")

        # Citizen goes silent mid-flow -> backdate last_user_msg_at and run reminder
        sess = self.p1["store"].get(phone)
        sess.last_user_msg_at = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
        self.p1["store"].save(sess)

        rem = self.client.post("/admin/run-reminders", headers={"X-Webhook-Secret": "p4-secret"})
        self.assertEqual(rem.status_code, 200)
        reminded = rem.get_json()["reminded"]
        self.assertEqual(len(reminded), 1)
        self.assertIn("Resume", [b["title"] for b in self.provider.outbox[-1]["buttons"]])

        # Citizen taps "1" (Resume) -> resumes right on bonafide_certificate!
        r_res = self._post_mock({"message_id": "c7", "phone": phone, "type": "text", "text": "1"})
        self.assertIn("Welcome back!", r_res["outbox"][0]["text"])
        self.assertIn("bonafide", r_res["outbox"][0]["text"].lower())

    def test_p2_http_bridge_and_error_fallback(self):
        cfg = Settings(
            provider="mock",
            db_path=str(Path(self.tmp) / "p2http.db"),
            media_dir=str(Path(self.tmp) / "media2"),
            p2_agent_url="http://p2.local:5002",
            retry_max_attempts=2,
            retry_base_delay_seconds=0.01,
        )
        app2 = create_app(settings=cfg)
        c2 = app2.test_client()
        try:
            mock_resp = MagicMock(status_code=200)
            mock_resp.json.return_value = {
                "text": "Hello from P2!",
                "buttons": [{"id": "OK", "title": "Okay"}],
                "session_updates": {"stage": "eligibility_check"},
            }
            with patch("p1_bot_core.agent_bridge.requests.post", return_value=mock_resp) as m_post:
                resp = c2.post("/webhook/mock", json={"message_id": "p2-1", "phone": "+919999988888", "type": "text", "text": "hi"})
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(m_post.call_count, 1)
                self.assertEqual(resp.get_json()["outbox"][0]["text"], "Hello from P2!")

            # If P2 raises permanently, P1 sends friendly fallback instead of crashing
            with patch("p1_bot_core.agent_bridge.requests.post", side_effect=RuntimeError("boom")):
                resp_err = c2.post("/webhook/mock", json={"message_id": "p2-2", "phone": "+919999988888", "type": "text", "text": "hi"})
                self.assertEqual(resp_err.status_code, 200)
                self.assertEqual(resp_err.get_json()["results"][0]["status"], "agent_error")
                self.assertIn("something went wrong", resp_err.get_json()["outbox"][0]["text"])
        finally:
            app2.extensions["p1"]["store"].close()

    def test_flask_health_and_provider_webhooks(self):
        h = self.client.get("/health")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.get_json()["provider"], "mock")

        tw = self.client.post(
            "/webhook/twilio",
            data={"MessageSid": "SM999", "From": "whatsapp:+919111122222", "Body": "hi", "NumMedia": "0"},
        )
        self.assertEqual(tw.status_code, 200)
        self.assertIn("<Response></Response>", tw.get_data(as_text=True))
        self.assertEqual(self.provider.outbox[-1]["to"], "+919111122222")

        meta_get = self.client.get("/webhook/meta?hub.mode=subscribe&hub.verify_token=homingo-verify-token&hub.challenge=abc123")
        self.assertEqual(meta_get.status_code, 200)
        self.assertEqual(meta_get.get_data(as_text=True), "abc123")

        meta_post = self.client.post(
            "/webhook/meta",
            json={
                "entry": [{
                    "changes": [{
                        "value": {
                            "messages": [{"id": "wamid.888", "from": "919111133333", "type": "text", "text": {"body": "SCH-GIRL"}}]
                        }
                    }]
                }]
            },
        )
        self.assertEqual(meta_post.status_code, 200)
        self.assertEqual(meta_post.get_json()["results"][0]["stage"], "collecting_documents")

    def test_chat_simulator_and_sample_and_multipart_uploads(self):
        import io

        home = self.client.get("/")
        self.assertEqual(home.status_code, 302)
        self.assertEqual(home.headers["Location"], "/chat")

        chat = self.client.get("/chat")
        self.assertEqual(chat.status_code, 200)
        self.assertIn("Kerala Citizen Scheme Bot", chat.get_data(as_text=True))

        samples = self.client.get("/admin/samples")
        self.assertEqual(samples.status_code, 200)
        self.assertIn("student_aadhaar_id.png", samples.get_json()["samples"])

        phone = "+919777766666"
        self._post_mock({"message_id": "cs1", "phone": phone, "type": "text", "text": "SCH-PENSION"})
        r_sample = self._post_mock({"message_id": "cs2", "phone": phone, "sample_file": "senior_aadhaar_id.png"})
        self.assertEqual(r_sample["results"][0]["status"], "ok")
        self.assertIn("income certificate", r_sample["outbox"][0]["text"].lower())

        # Path traversal in sample_file is rejected
        bad_sample = self.client.post("/webhook/mock", json={"phone": phone, "sample_file": "../config.py"})
        self.assertEqual(bad_sample.status_code, 400)

        # Multipart file upload stores attachment and routes to P3/P2
        r_file = self.client.post(
            "/webhook/mock",
            data={"phone": phone, "message_id": "cs3", "file": (io.BytesIO(b"FAKEIMG"), "doc.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_file.status_code, 200)
        self.assertEqual(len(r_file.get_json()["outbox"]), 1)

        # Outbox filter & session reset
        out_filtered = self.client.get(f"/admin/outbox?phone={phone}", headers={"X-Webhook-Secret": "p4-secret"})
        self.assertEqual(out_filtered.status_code, 200)
        self.assertTrue(all(m["to"] == phone for m in out_filtered.get_json()["outbox"]))

        rst = self.client.post(f"/admin/reset/{phone}", headers={"X-Webhook-Secret": "p4-secret"})
        self.assertEqual(rst.status_code, 200)
        self.assertEqual(self.p1["store"].get(phone).stage, "idle")


if __name__ == "__main__":
    unittest.main()
