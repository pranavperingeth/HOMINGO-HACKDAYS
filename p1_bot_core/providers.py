"""WhatsApp provider implementations: Mock, Twilio Sandbox/API, and Meta Cloud API."""
from abc import ABC, abstractmethod
import base64
import hashlib
import hmac
import logging
import mimetypes
from pathlib import Path
import threading
from typing import Any
import uuid

import requests

from p1_bot_core.config import Settings
from p1_bot_core.formatting import build_meta_message_payload, format_buttons_as_text, truncate_label
from p1_bot_core.media import MediaStore
from p1_bot_core.models import IncomingMessage, MediaAttachment, QuickReplyButton
from p1_bot_core.reliability import (
    PermanentError,
    normalize_phone,
    raise_for_http_status,
    retry_with_backoff,
)

log = logging.getLogger("p1_bot_core.providers")

SUPPORTED_INBOUND_MIMES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "image/gif",
    "application/pdf",
}


class WhatsAppProvider(ABC):
    """Abstract channel interface separating WhatsApp transport from bot routing."""

    name: str = "base"

    def verify_webhook(self, *, method: str, headers: dict[str, str], args: dict[str, str], raw_body: bytes, url: str) -> tuple[bool, str | None, int]:
        """Verify webhook challenge or request signature. Returns (ok, response_body, status_code)."""
        return True, None, 200

    @abstractmethod
    def parse_webhook(self, *, form_data: dict[str, Any], json_data: dict[str, Any] | None) -> list[IncomingMessage]:
        """Normalize provider webhook payload into IncomingMessage objects."""

    @abstractmethod
    def send_text(self, to: str, text: str, buttons: list[QuickReplyButton] | None = None) -> str:
        """Send a text or interactive message to a WhatsApp user; return provider message id."""

    @abstractmethod
    def send_image(self, to: str, image_path_or_url: str, caption: str | None = None) -> str:
        """Send an image message to a WhatsApp user; return provider message id."""

    @abstractmethod
    def download_media(self, media: MediaAttachment, media_store: MediaStore, phone: str, message_id: str) -> MediaAttachment:
        """Download inbound media to disk via MediaStore and return updated MediaAttachment."""


class MockWhatsAppProvider(WhatsAppProvider):
    """In-memory / local-file WhatsApp provider for offline tests, CLI simulation, and local demos."""

    name = "mock"

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings()
        self.outbox: list[dict[str, Any]] = []

    def parse_webhook(self, *, form_data: dict[str, Any], json_data: dict[str, Any] | None) -> list[IncomingMessage]:
        payload = json_data or form_data or {}
        if not payload:
            return []
        phone = normalize_phone(str(payload.get("phone") or payload.get("from") or ""))
        if not phone:
            raise PermanentError("Mock webhook payload missing 'phone'")

        msg_id = str(payload.get("message_id") or f"mock-{uuid.uuid4().hex[:12]}")
        msg_type = str(payload.get("type") or ("image" if (payload.get("media_url") or payload.get("local_path")) else "text"))
        media = None
        if payload.get("media_url") or payload.get("local_path") or payload.get("media_id"):
            media = MediaAttachment(
                media_id=payload.get("media_id"),
                url=payload.get("media_url"),
                mime_type=payload.get("mime_type") or "image/jpeg",
                local_path=payload.get("local_path"),
                filename=payload.get("filename"),
            )

        return [
            IncomingMessage(
                message_id=msg_id,
                provider=self.name,
                phone=phone,
                msg_type=msg_type,
                text=str(payload.get("text") or ""),
                button_id=payload.get("button_id"),
                media=media,
                raw_payload=dict(payload),
            )
        ]

    def send_text(self, to: str, text: str, buttons: list[QuickReplyButton] | None = None) -> str:
        msg_id = f"mock-out-{uuid.uuid4().hex[:12]}"
        self.outbox.append(
            {
                "message_id": msg_id,
                "to": normalize_phone(to),
                "type": "interactive" if buttons else "text",
                "text": text,
                "buttons": [b.to_dict() for b in (buttons or [])],
            }
        )
        return msg_id

    def send_image(self, to: str, image_path_or_url: str, caption: str | None = None) -> str:
        msg_id = f"mock-img-{uuid.uuid4().hex[:12]}"
        self.outbox.append(
            {
                "message_id": msg_id,
                "to": normalize_phone(to),
                "type": "image",
                "image": image_path_or_url,
                "caption": caption or "",
            }
        )
        return msg_id

    def download_media(self, media: MediaAttachment, media_store: MediaStore, phone: str, message_id: str) -> MediaAttachment:
        if media.local_path:
            src = Path(media.local_path)
            if not src.exists():
                raise PermanentError(f"Mock media file not found: {src}")
            mime = media.mime_type or mimetypes.guess_type(src.name)[0] or "image/jpeg"
            return media_store.save_bytes(
                phone=phone,
                message_id=message_id,
                data=src.read_bytes(),
                mime_type=mime,
                media_id=media.media_id,
                url=media.url,
                original_filename=media.filename or src.name,
            )

        if media.url:
            def _fetch() -> tuple[bytes, str | None]:
                resp = requests.get(media.url, timeout=self.settings.http_timeout_seconds)
                raise_for_http_status(resp, "mock media download")
                return resp.content, resp.headers.get("Content-Type")

            data, ct = retry_with_backoff(
                _fetch,
                max_attempts=self.settings.retry_max_attempts,
                base_delay=self.settings.retry_base_delay_seconds,
                logger=log,
                op_name="mock media download",
            )
            return media_store.save_bytes(
                phone=phone,
                message_id=message_id,
                data=data,
                mime_type=media.mime_type or ct,
                media_id=media.media_id,
                url=media.url,
                original_filename=media.filename,
            )

        raise PermanentError("Mock media attachment has neither local_path nor url")


class TwilioWhatsAppProvider(WhatsAppProvider):
    """Twilio WhatsApp Sandbox / Messaging API provider."""

    name = "twilio"

    def __init__(self, settings: Settings):
        self.settings = settings

    def verify_webhook(self, *, method: str, headers: dict[str, str], args: dict[str, str], raw_body: bytes, url: str) -> tuple[bool, str | None, int]:
        if not self.settings.twilio_verify_signature:
            return True, None, 200
        if not self.settings.twilio_auth_token:
            return False, "Missing TWILIO_AUTH_TOKEN", 500
        sig = headers.get("X-Twilio-Signature") or headers.get("x-twilio-signature")
        if not sig:
            return False, "Missing X-Twilio-Signature", 403
        # Standard Twilio form signature check uses sorted POST params appended to full URL
        from urllib.parse import parse_qsl
        params = dict(parse_qsl(raw_body.decode("utf-8"), keep_blank_values=True))
        signed_str = url + "".join(f"{k}{params[k]}" for k in sorted(params))
        expected = base64.b64encode(
            hmac.new(self.settings.twilio_auth_token.encode("utf-8"), signed_str.encode("utf-8"), hashlib.sha1).digest()
        ).decode("utf-8")
        if not hmac.compare_digest(sig, expected):
            return False, "Invalid Twilio signature", 403
        return True, None, 200

    def parse_webhook(self, *, form_data: dict[str, Any], json_data: dict[str, Any] | None) -> list[IncomingMessage]:
        data = form_data or json_data or {}
        if not data or not data.get("From"):
            return []
        phone = normalize_phone(str(data["From"]))
        msg_id = str(data.get("MessageSid") or data.get("SmsMessageSid") or uuid.uuid4().hex)
        body = str(data.get("Body") or "").strip()
        button_payload = data.get("ButtonPayload")
        num_media = int(data.get("NumMedia") or 0)

        media = None
        msg_type = "text"
        if num_media > 0 and data.get("MediaUrl0"):
            mime = str(data.get("MediaContentType0") or "application/octet-stream").split(";")[0].strip().lower()
            media = MediaAttachment(
                media_id=msg_id,
                url=str(data["MediaUrl0"]),
                mime_type=mime,
            )
            if mime in SUPPORTED_INBOUND_MIMES:
                msg_type = "image"
            elif mime.startswith("audio/"):
                msg_type = "audio"
            else:
                msg_type = "unsupported"
        elif button_payload:
            msg_type = "interactive"
            body = body or str(data.get("ButtonText") or button_payload)

        return [
            IncomingMessage(
                message_id=msg_id,
                provider=self.name,
                phone=phone,
                msg_type=msg_type,
                text=body,
                button_id=str(button_payload) if button_payload else None,
                media=media,
                raw_payload=dict(data),
            )
        ]

    def _twilio_endpoint(self) -> str:
        if not self.settings.twilio_account_sid or not self.settings.twilio_auth_token:
            raise PermanentError("TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN are required")
        return f"https://api.twilio.com/2010-04-01/Accounts/{self.settings.twilio_account_sid}/Messages.json"

    def _format_twilio_addr(self, phone: str) -> str:
        norm = normalize_phone(phone)
        return norm if norm.lower().startswith("whatsapp:") else f"whatsapp:{norm}"

    def _send_twilio_payload(self, data: dict[str, str]) -> str:
        endpoint = self._twilio_endpoint()
        auth = (self.settings.twilio_account_sid, self.settings.twilio_auth_token)

        def _post() -> str:
            resp = requests.post(endpoint, data=data, auth=auth, timeout=self.settings.http_timeout_seconds)
            raise_for_http_status(resp, "Twilio send")
            return str(resp.json().get("sid") or "")

        return retry_with_backoff(
            _post,
            max_attempts=self.settings.retry_max_attempts,
            base_delay=self.settings.retry_base_delay_seconds,
            logger=log,
            op_name="Twilio send",
        )

    def send_text(self, to: str, text: str, buttons: list[QuickReplyButton] | None = None) -> str:
        body = format_buttons_as_text(text, buttons or []) if buttons else text
        return self._send_twilio_payload(
            {
                "From": self._format_twilio_addr(self.settings.twilio_whatsapp_number),
                "To": self._format_twilio_addr(to),
                "Body": body[:1600],
            }
        )

    def send_image(self, to: str, image_path_or_url: str, caption: str | None = None) -> str:
        if not image_path_or_url.startswith(("http://", "https://")):
            raise PermanentError(
                "Twilio WhatsApp requires a public HTTPS MediaUrl to send images (got local path)."
            )
        payload = {
            "From": self._format_twilio_addr(self.settings.twilio_whatsapp_number),
            "To": self._format_twilio_addr(to),
            "MediaUrl": image_path_or_url,
        }
        if caption:
            payload["Body"] = caption[:1600]
        return self._send_twilio_payload(payload)

    def download_media(self, media: MediaAttachment, media_store: MediaStore, phone: str, message_id: str) -> MediaAttachment:
        if not media.url:
            raise PermanentError("Twilio media attachment missing URL")
        auth = (
            (self.settings.twilio_account_sid, self.settings.twilio_auth_token)
            if self.settings.twilio_account_sid and self.settings.twilio_auth_token
            else None
        )

        def _download() -> tuple[bytes, str | None]:
            resp = requests.get(media.url, auth=auth, timeout=self.settings.http_timeout_seconds, allow_redirects=True)
            raise_for_http_status(resp, "Twilio media download")
            return resp.content, resp.headers.get("Content-Type")

        content, ct = retry_with_backoff(
            _download,
            max_attempts=self.settings.retry_max_attempts,
            base_delay=self.settings.retry_base_delay_seconds,
            logger=log,
            op_name="Twilio media download",
        )
        return media_store.save_bytes(
            phone=phone,
            message_id=message_id,
            data=content,
            mime_type=media.mime_type or ct,
            media_id=media.media_id,
            url=media.url,
        )


class MetaCloudProvider(WhatsAppProvider):
    """Meta WhatsApp Cloud API provider (Graph API)."""

    name = "meta"

    def __init__(self, settings: Settings):
        self.settings = settings

    def verify_webhook(self, *, method: str, headers: dict[str, str], args: dict[str, str], raw_body: bytes, url: str) -> tuple[bool, str | None, int]:
        if method.upper() == "GET":
            mode = args.get("hub.mode")
            token = args.get("hub.verify_token")
            challenge = args.get("hub.challenge", "")
            if mode == "subscribe" and hmac.compare_digest(token or "", self.settings.meta_verify_token):
                return True, challenge, 200
            return False, "Verification failed", 403

        if self.settings.meta_app_secret:
            sig_header = headers.get("X-Hub-Signature-256") or headers.get("x-hub-signature-256") or ""
            expected = "sha256=" + hmac.new(
                self.settings.meta_app_secret.encode("utf-8"), raw_body, hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(sig_header, expected):
                return False, "Invalid Meta webhook signature", 403
        return True, None, 200

    def parse_webhook(self, *, form_data: dict[str, Any], json_data: dict[str, Any] | None) -> list[IncomingMessage]:
        payload = json_data or {}
        messages: list[IncomingMessage] = []
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                for msg in value.get("messages") or []:
                    phone = normalize_phone(str(msg.get("from") or ""))
                    msg_id = str(msg.get("id") or uuid.uuid4().hex)
                    raw_type = msg.get("type") or "unsupported"

                    text = ""
                    button_id = None
                    media = None
                    norm_type = "unsupported"

                    if raw_type == "text":
                        norm_type = "text"
                        text = str((msg.get("text") or {}).get("body") or "").strip()
                    elif raw_type == "interactive":
                        norm_type = "interactive"
                        inter = msg.get("interactive") or {}
                        reply = inter.get("button_reply") or inter.get("list_reply") or {}
                        button_id = reply.get("id")
                        text = str(reply.get("title") or button_id or "").strip()
                    elif raw_type == "button":
                        norm_type = "interactive"
                        btn = msg.get("button") or {}
                        button_id = btn.get("payload")
                        text = str(btn.get("text") or button_id or "").strip()
                    elif raw_type in ("image", "document"):
                        obj = msg.get(raw_type) or {}
                        mime = str(obj.get("mime_type") or "image/jpeg").split(";")[0].strip().lower()
                        norm_type = "image" if mime in SUPPORTED_INBOUND_MIMES else "unsupported"
                        text = str(obj.get("caption") or "").strip()
                        media = MediaAttachment(
                            media_id=obj.get("id"),
                            mime_type=mime,
                            filename=obj.get("filename"),
                        )
                    elif raw_type == "audio":
                        obj = msg.get("audio") or {}
                        norm_type = "audio"
                        media = MediaAttachment(
                            media_id=obj.get("id"),
                            mime_type=obj.get("mime_type") or "audio/ogg",
                        )

                    messages.append(
                        IncomingMessage(
                            message_id=msg_id,
                            provider=self.name,
                            phone=phone,
                            msg_type=norm_type,
                            text=text,
                            button_id=button_id,
                            media=media,
                            raw_payload=msg,
                        )
                    )
        return messages

    def _graph_base(self) -> str:
        return f"https://graph.facebook.com/{self.settings.meta_graph_version}"

    def _auth_headers(self) -> dict[str, str]:
        if not self.settings.meta_access_token:
            raise PermanentError("META_ACCESS_TOKEN is required")
        return {"Authorization": f"Bearer {self.settings.meta_access_token}"}

    def _send_meta_payload(self, payload: dict[str, Any]) -> str:
        if not self.settings.meta_phone_number_id:
            raise PermanentError("META_PHONE_NUMBER_ID is required")
        url = f"{self._graph_base()}/{self.settings.meta_phone_number_id}/messages"
        headers = {**self._auth_headers(), "Content-Type": "application/json"}

        def _post() -> str:
            resp = requests.post(url, json=payload, headers=headers, timeout=self.settings.http_timeout_seconds)
            raise_for_http_status(resp, "Meta Cloud send")
            msgs = resp.json().get("messages") or []
            return str(msgs[0].get("id") or "") if msgs else ""

        return retry_with_backoff(
            _post,
            max_attempts=self.settings.retry_max_attempts,
            base_delay=self.settings.retry_base_delay_seconds,
            logger=log,
            op_name="Meta Cloud send",
        )

    def send_text(self, to: str, text: str, buttons: list[QuickReplyButton] | None = None) -> str:
        payload = build_meta_message_payload(normalize_phone(to).lstrip("+"), text, buttons)
        return self._send_meta_payload(payload)

    def send_image(self, to: str, image_path_or_url: str, caption: str | None = None) -> str:
        recipient = normalize_phone(to).lstrip("+")
        image_obj: dict[str, Any] = {}
        if caption:
            image_obj["caption"] = caption[:1024]

        if image_path_or_url.startswith(("http://", "https://")):
            image_obj["link"] = image_path_or_url
        else:
            src = Path(image_path_or_url)
            if not src.exists():
                raise PermanentError(f"Image file not found: {src}")
            mime = mimetypes.guess_type(src.name)[0] or "image/jpeg"
            upload_url = f"{self._graph_base()}/{self.settings.meta_phone_number_id}/media"

            def _upload() -> str:
                with src.open("rb") as fh:
                    resp = requests.post(
                        upload_url,
                        headers=self._auth_headers(),
                        data={"messaging_product": "whatsapp"},
                        files={"file": (src.name, fh, mime)},
                        timeout=self.settings.http_timeout_seconds,
                    )
                raise_for_http_status(resp, "Meta media upload")
                return str(resp.json()["id"])

            image_obj["id"] = retry_with_backoff(
                _upload,
                max_attempts=self.settings.retry_max_attempts,
                base_delay=self.settings.retry_base_delay_seconds,
                logger=log,
                op_name="Meta media upload",
            )

        return self._send_meta_payload(
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "image",
                "image": image_obj,
            }
        )

    def download_media(self, media: MediaAttachment, media_store: MediaStore, phone: str, message_id: str) -> MediaAttachment:
        if not media.media_id:
            raise PermanentError("Meta media attachment missing media_id")
        headers = self._auth_headers()
        meta_url = f"{self._graph_base()}/{media.media_id}"

        def _fetch_media() -> tuple[bytes, str | None, str]:
            info_resp = requests.get(meta_url, headers=headers, timeout=self.settings.http_timeout_seconds)
            raise_for_http_status(info_resp, "Meta media lookup")
            info = info_resp.json()
            download_url = info["url"]
            mime = info.get("mime_type") or media.mime_type
            bin_resp = requests.get(download_url, headers=headers, timeout=self.settings.http_timeout_seconds)
            raise_for_http_status(bin_resp, "Meta media download")
            return bin_resp.content, mime, download_url

        data, mime, dl_url = retry_with_backoff(
            _fetch_media,
            max_attempts=self.settings.retry_max_attempts,
            base_delay=self.settings.retry_base_delay_seconds,
            logger=log,
            op_name="Meta media download",
        )
        return media_store.save_bytes(
            phone=phone,
            message_id=message_id,
            data=data,
            mime_type=mime,
            media_id=media.media_id,
            url=dl_url,
            original_filename=media.filename,
        )


def _decode_base64_payload(b64_str: str) -> tuple[bytes, str | None]:
    """Decode raw base64 or a 'data:<mime>;base64,...' URI into bytes and optional MIME type."""
    mime = None
    raw = (b64_str or "").strip()
    if raw.startswith("data:") and ";base64," in raw:
        header, raw = raw.split(";base64,", 1)
        mime = header[5:].split(";")[0].strip().lower() or None
    try:
        return base64.b64decode(raw), mime
    except Exception as exc:
        raise PermanentError(f"Invalid base64 media payload: {exc}") from exc


def _unwrap_evolution_message(msg_obj: dict[str, Any]) -> dict[str, Any]:
    """Unwrap nested WhatsApp wrappers (ephemeral, viewOnce, documentWithCaption)."""
    cur = msg_obj or {}
    for _ in range(3):
        for wrapper in ("ephemeralMessage", "viewOnceMessage", "viewOnceMessageV2", "documentWithCaptionMessage"):
            if wrapper in cur and isinstance(cur[wrapper], dict) and isinstance(cur[wrapper].get("message"), dict):
                cur = cur[wrapper]["message"]
                break
        else:
            break
    return cur


class EvolutionAPIProvider(WhatsAppProvider):
    """Evolution API v2 provider (self-hosted WhatsApp REST gateway)."""

    name = "evolution"

    def __init__(self, settings: Settings):
        self.settings = settings
        self._pending_media_meta: dict[str, tuple[str | None, dict[str, Any] | None]] = {}

    def verify_webhook(
        self, *, method: str, headers: dict[str, str], args: dict[str, str], raw_body: bytes, url: str
    ) -> tuple[bool, str | None, int]:
        secret = self.settings.evolution_webhook_secret
        if not secret:
            return True, None, 200
        provided = (
            headers.get("X-Webhook-Secret")
            or headers.get("x-webhook-secret")
            or headers.get("apikey")
            or headers.get("Apikey")
            or ""
        )
        if not provided and raw_body:
            try:
                import json

                provided = str(json.loads(raw_body.decode("utf-8")).get("apikey") or "")
            except Exception:
                provided = ""
        if not provided or not hmac.compare_digest(provided, secret):
            return False, "Invalid Evolution webhook secret", 401
        return True, None, 200

    def _stash_media_meta(self, msg_id: str, inline_b64: str | None, key: dict[str, Any]) -> None:
        if len(self._pending_media_meta) > 500:
            self._pending_media_meta.clear()
        self._pending_media_meta[msg_id] = (inline_b64, key)

    def parse_webhook(self, *, form_data: dict[str, Any], json_data: dict[str, Any] | None) -> list[IncomingMessage]:
        payload = json_data or {}
        if not payload:
            return []

        event = str(payload.get("event") or "").strip().lower().replace("_", ".")
        if event and event != "messages.upsert":
            return []

        raw_data = payload.get("data")
        items = raw_data if isinstance(raw_data, list) else ([raw_data] if isinstance(raw_data, dict) else [])
        messages: list[IncomingMessage] = []

        for item in items:
            key = item.get("key") or {}
            if key.get("fromMe"):
                continue

            remote_jid = str(key.get("remoteJid") or "")
            if self.settings.evolution_ignore_groups and (
                "@g.us" in remote_jid or remote_jid == "status@broadcast" or "@newsletter" in remote_jid
            ):
                continue

            # Evolution v2.2+ provides remoteJidAlt when primary JID uses WhatsApp @lid
            jid_for_phone = str(key.get("remoteJidAlt") or remote_jid)
            phone_digits = jid_for_phone.split("@", 1)[0].split(":", 1)[0]
            phone = normalize_phone(phone_digits)
            if not phone:
                continue

            msg_id = str(key.get("id") or uuid.uuid4().hex)
            raw_msg = _unwrap_evolution_message(item.get("message") or {})
            top_b64 = item.get("base64") or raw_msg.get("base64")

            text = ""
            button_id = None
            media = None
            norm_type = "unsupported"

            if "conversation" in raw_msg:
                norm_type = "text"
                text = str(raw_msg.get("conversation") or "").strip()
            elif "extendedTextMessage" in raw_msg:
                norm_type = "text"
                text = str((raw_msg.get("extendedTextMessage") or {}).get("text") or "").strip()
            elif "buttonsResponseMessage" in raw_msg:
                norm_type = "interactive"
                br = raw_msg.get("buttonsResponseMessage") or {}
                button_id = br.get("selectedButtonId")
                text = str(br.get("selectedDisplayText") or button_id or "").strip()
            elif "listResponseMessage" in raw_msg:
                norm_type = "interactive"
                lr = raw_msg.get("listResponseMessage") or {}
                button_id = (lr.get("singleSelectReply") or {}).get("selectedRowId")
                text = str(lr.get("title") or button_id or "").strip()
            elif "templateButtonReplyMessage" in raw_msg:
                norm_type = "interactive"
                tr = raw_msg.get("templateButtonReplyMessage") or {}
                button_id = tr.get("selectedId")
                text = str(tr.get("selectedDisplayText") or button_id or "").strip()
            elif "imageMessage" in raw_msg:
                img = raw_msg.get("imageMessage") or {}
                mime = str(img.get("mimetype") or "image/jpeg").split(";")[0].strip().lower()
                norm_type = "image" if mime in SUPPORTED_INBOUND_MIMES else "unsupported"
                text = str(img.get("caption") or "").strip()
                media = MediaAttachment(media_id=msg_id, url=img.get("url"), mime_type=mime)
                self._stash_media_meta(msg_id, img.get("base64") or top_b64, key)
            elif "documentMessage" in raw_msg:
                doc = raw_msg.get("documentMessage") or {}
                mime = str(doc.get("mimetype") or "application/pdf").split(";")[0].strip().lower()
                norm_type = "image" if mime in SUPPORTED_INBOUND_MIMES else "unsupported"
                text = str(doc.get("caption") or "").strip()
                media = MediaAttachment(
                    media_id=msg_id,
                    url=doc.get("url"),
                    mime_type=mime,
                    filename=doc.get("fileName"),
                )
                self._stash_media_meta(msg_id, doc.get("base64") or top_b64, key)
            elif "audioMessage" in raw_msg:
                aud = raw_msg.get("audioMessage") or {}
                mime = str(aud.get("mimetype") or "audio/ogg").split(";")[0].strip().lower()
                norm_type = "audio"
                media = MediaAttachment(media_id=msg_id, url=aud.get("url"), mime_type=mime)
                self._stash_media_meta(msg_id, aud.get("base64") or top_b64, key)

            messages.append(
                IncomingMessage(
                    message_id=msg_id,
                    provider=self.name,
                    phone=phone,
                    msg_type=norm_type,
                    text=text,
                    button_id=button_id,
                    media=media,
                    raw_payload=item,
                )
            )
        return messages

    def _base_url(self) -> str:
        base = (self.settings.evolution_api_url or "").rstrip("/")
        if not base:
            raise PermanentError("EVOLUTION_API_URL is required")
        return base

    def _headers(self) -> dict[str, str]:
        if not self.settings.evolution_api_key:
            raise PermanentError("EVOLUTION_API_KEY is required")
        return {"apikey": self.settings.evolution_api_key, "Content-Type": "application/json"}

    def _instance(self) -> str:
        inst = (self.settings.evolution_instance or "").strip()
        if not inst:
            raise PermanentError("EVOLUTION_INSTANCE is required")
        return inst

    def _post_evolution(self, path: str, payload: dict[str, Any], op_name: str) -> dict[str, Any]:
        url = f"{self._base_url()}/{path.lstrip('/')}"
        headers = self._headers()

        def _post() -> dict[str, Any]:
            resp = requests.post(url, json=payload, headers=headers, timeout=self.settings.http_timeout_seconds)
            raise_for_http_status(resp, op_name)
            return resp.json() if resp.content else {}

        return retry_with_backoff(
            _post,
            max_attempts=self.settings.retry_max_attempts,
            base_delay=self.settings.retry_base_delay_seconds,
            logger=log,
            op_name=op_name,
        )

    def send_text(self, to: str, text: str, buttons: list[QuickReplyButton] | None = None) -> str:
        number = normalize_phone(to).lstrip("+")
        inst = self._instance()
        btns = buttons or []

        if btns and self.settings.evolution_use_interactive and len(btns) <= 3:
            res = self._post_evolution(
                f"message/sendButtons/{inst}",
                {
                    "number": number,
                    "title": "",
                    "description": text,
                    "buttons": [
                        {"type": "reply", "displayText": truncate_label(b.title, 20), "id": b.id}
                        for b in btns
                    ],
                },
                "Evolution sendButtons",
            )
        elif btns and self.settings.evolution_use_interactive and 4 <= len(btns) <= 10:
            res = self._post_evolution(
                f"message/sendList/{inst}",
                {
                    "number": number,
                    "title": "Options",
                    "description": text,
                    "buttonText": "Choose option",
                    "sections": [
                        {
                            "title": "Options",
                            "rows": [
                                {"rowId": b.id, "title": truncate_label(b.title, 24)}
                                for b in btns
                            ],
                        }
                    ],
                },
                "Evolution sendList",
            )
        else:
            body = format_buttons_as_text(text, btns) if btns else text
            res = self._post_evolution(
                f"message/sendText/{inst}",
                {"number": number, "text": body},
                "Evolution sendText",
            )

        return str((res.get("key") or {}).get("id") or res.get("id") or "")

    def send_image(self, to: str, image_path_or_url: str, caption: str | None = None) -> str:
        number = normalize_phone(to).lstrip("+")
        inst = self._instance()

        if image_path_or_url.startswith(("http://", "https://")):
            media_val = image_path_or_url
            filename = Path(image_path_or_url.split("?", 1)[0]).name or "image.jpg"
            mime = mimetypes.guess_type(filename)[0] or "image/jpeg"
        else:
            src = Path(image_path_or_url)
            if not src.exists():
                raise PermanentError(f"Image file not found: {src}")
            filename = src.name
            mime = mimetypes.guess_type(filename)[0] or "image/jpeg"
            media_val = base64.b64encode(src.read_bytes()).decode("ascii")

        res = self._post_evolution(
            f"message/sendMedia/{inst}",
            {
                "number": number,
                "mediatype": "image",
                "mimetype": mime,
                "caption": caption or "",
                "media": media_val,
                "fileName": filename,
            },
            "Evolution sendMedia",
        )
        return str((res.get("key") or {}).get("id") or res.get("id") or "")

    def download_media(self, media: MediaAttachment, media_store: MediaStore, phone: str, message_id: str) -> MediaAttachment:
        inline_b64, key = self._pending_media_meta.pop(message_id, (None, None))
        if inline_b64:
            raw_bytes, b64_mime = _decode_base64_payload(inline_b64)
            return media_store.save_bytes(
                phone=phone,
                message_id=message_id,
                data=raw_bytes,
                mime_type=media.mime_type or b64_mime,
                media_id=media.media_id,
                url=media.url,
                original_filename=media.filename,
            )

        inst = self._instance()
        req_key = key or {"id": media.media_id or message_id}
        res = self._post_evolution(
            f"chat/getBase64FromMediaMessage/{inst}",
            {"message": {"key": req_key}, "convertToMp4": False},
            "Evolution media download",
        )
        b64_str = res.get("base64")
        if not b64_str:
            raise PermanentError("Evolution getBase64FromMediaMessage returned no base64 data")
        raw_bytes, b64_mime = _decode_base64_payload(str(b64_str))
        return media_store.save_bytes(
            phone=phone,
            message_id=message_id,
            data=raw_bytes,
            mime_type=media.mime_type or b64_mime,
            media_id=media.media_id,
            url=media.url,
            original_filename=media.filename,
        )


class WAHAProvider(WhatsAppProvider):
    """WAHA (WhatsApp HTTP API - devlikeapro/waha) provider."""

    name = "waha"

    def __init__(self, settings: Settings):
        self.settings = settings
        self._chat_ids_lock = threading.Lock()
        self._chat_ids: dict[str, str] = {}

    def verify_webhook(
        self, *, method: str, headers: dict[str, str], args: dict[str, str], raw_body: bytes, url: str
    ) -> tuple[bool, str | None, int]:
        secret = self.settings.waha_webhook_secret
        if not secret:
            return True, None, 200
        provided = (
            headers.get("X-Webhook-Secret")
            or headers.get("x-webhook-secret")
            or headers.get("X-Api-Key")
            or headers.get("x-api-key")
            or ""
        )
        if not provided or not hmac.compare_digest(provided, secret):
            return False, "Invalid WAHA webhook secret", 401
        return True, None, 200

    def parse_webhook(self, *, form_data: dict[str, Any], json_data: dict[str, Any] | None) -> list[IncomingMessage]:
        payload = json_data or {}
        if not payload:
            return []
        event = str(payload.get("event") or "").strip().lower()
        if event and event != "message":
            return []

        msg = payload.get("payload") or {}
        if not isinstance(msg, dict) or msg.get("fromMe"):
            return []

        raw_from = str(msg.get("from") or "")
        if self.settings.waha_ignore_groups and (
            "@g.us" in raw_from or raw_from == "status@broadcast" or "@newsletter" in raw_from
        ):
            return []

        raw_data = msg.get("_data") or {}
        alt_jid = None
        if raw_from.endswith("@lid"):
            alt_jid = (
                ((raw_data.get("key") or {}).get("remoteJidAlt"))
                or ((raw_data.get("Info") or {}).get("SenderAlt"))
            )
        jid = str(alt_jid or raw_from)
        phone_digits = jid.split("@", 1)[0].split(":", 1)[0]
        phone = normalize_phone(phone_digits)
        if not phone:
            return []
        with self._chat_ids_lock:
            self._chat_ids.pop(phone, None)
            self._chat_ids[phone] = raw_from
            if len(self._chat_ids) > 1000:
                self._chat_ids.pop(next(iter(self._chat_ids)))

        msg_id = str(msg.get("id") or uuid.uuid4().hex)
        text = str(msg.get("body") or "").strip()
        media = None
        norm_type = "text"

        if msg.get("hasMedia") and isinstance(msg.get("media"), dict):
            m = msg["media"]
            mime = str(m.get("mimetype") or "image/jpeg").split(";")[0].strip().lower()
            media = MediaAttachment(
                media_id=msg_id,
                url=m.get("url"),
                mime_type=mime,
                filename=m.get("filename"),
            )
            if mime in SUPPORTED_INBOUND_MIMES:
                norm_type = "image"
            elif mime.startswith("audio/"):
                norm_type = "audio"
            else:
                norm_type = "unsupported"

        return [
            IncomingMessage(
                message_id=msg_id,
                provider=self.name,
                phone=phone,
                msg_type=norm_type,
                text=text,
                media=media,
                raw_payload=payload,
            )
        ]

    def _base_url(self) -> str:
        base = (self.settings.waha_api_url or "").rstrip("/")
        if not base:
            raise PermanentError("WAHA_API_URL is required")
        return base

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.settings.waha_api_key:
            headers["X-Api-Key"] = self.settings.waha_api_key
        return headers

    def _chat_id(self, phone: str) -> str:
        normalized_phone = normalize_phone(phone)
        with self._chat_ids_lock:
            chat_id = self._chat_ids.get(normalized_phone)
        if chat_id and chat_id.endswith("@s.whatsapp.net"):
            session = self.settings.waha_session or "default"
            url = f"{self._base_url()}/api/{session}/lids/pn/{normalized_phone.lstrip('+')}"
            resp = requests.get(url, headers=self._headers(), timeout=self.settings.http_timeout_seconds)
            raise_for_http_status(resp, "WAHA LID lookup")
            lid = resp.json().get("lid")
            if not isinstance(lid, str) or not lid.endswith("@lid"):
                raise PermanentError("WAHA did not return a valid LID for the recipient")
            with self._chat_ids_lock:
                if self._chat_ids.get(normalized_phone) == chat_id:
                    self._chat_ids[normalized_phone] = lid
            return lid
        return chat_id or f"{normalized_phone.lstrip('+')}@c.us"

    def _ensure_allowed_recipient(self, to: str) -> str:
        recipient = normalize_phone(to)
        allowed = {
            number
            for value in self.settings.whatsapp_allowed_numbers.split(",")
            if (number := normalize_phone(value))
        }
        if not recipient or recipient not in allowed:
            raise PermanentError("WAHA recipient is not in WHATSAPP_ALLOWED_NUMBERS")
        return recipient

    def _post_waha(self, path: str, payload: dict[str, Any], op_name: str) -> dict[str, Any]:
        url = f"{self._base_url()}/{path.lstrip('/')}"
        headers = self._headers()

        def _post() -> dict[str, Any]:
            resp = requests.post(url, json=payload, headers=headers, timeout=self.settings.http_timeout_seconds)
            raise_for_http_status(resp, op_name)
            return resp.json() if resp.content else {}

        return retry_with_backoff(
            _post,
            max_attempts=self.settings.retry_max_attempts,
            base_delay=self.settings.retry_base_delay_seconds,
            logger=log,
            op_name=op_name,
        )

    def send_text(self, to: str, text: str, buttons: list[QuickReplyButton] | None = None) -> str:
        to = self._ensure_allowed_recipient(to)
        body = format_buttons_as_text(text, buttons or []) if buttons else text
        res = self._post_waha(
            "api/sendText",
            {
                "session": self.settings.waha_session or "default",
                "chatId": self._chat_id(to),
                "text": body,
            },
            "WAHA sendText",
        )
        return str((res.get("id") or (res.get("_data") or {}).get("id") or ""))

    def send_image(self, to: str, image_path_or_url: str, caption: str | None = None) -> str:
        to = self._ensure_allowed_recipient(to)
        if image_path_or_url.startswith(("http://", "https://")):
            filename = Path(image_path_or_url.split("?", 1)[0]).name or "image.jpg"
            mime = mimetypes.guess_type(filename)[0] or "image/jpeg"
            file_obj: dict[str, Any] = {"mimetype": mime, "url": image_path_or_url, "filename": filename}
        else:
            src = Path(image_path_or_url)
            if not src.exists():
                raise PermanentError(f"Image file not found: {src}")
            mime = mimetypes.guess_type(src.name)[0] or "image/jpeg"
            file_obj = {
                "mimetype": mime,
                "filename": src.name,
                "data": base64.b64encode(src.read_bytes()).decode("ascii"),
            }

        res = self._post_waha(
            "api/sendImage",
            {
                "session": self.settings.waha_session or "default",
                "chatId": self._chat_id(to),
                "file": file_obj,
                "caption": caption or "",
            },
            "WAHA sendImage",
        )
        return str((res.get("id") or (res.get("_data") or {}).get("id") or ""))

    def _resolve_media_url(self, raw_url: str) -> str:
        from urllib.parse import urlparse, urlunparse

        parsed = urlparse(raw_url)
        if "/api/files/" in parsed.path:
            base = urlparse(self._base_url())
            return urlunparse((base.scheme, base.netloc, parsed.path, parsed.params, parsed.query, ""))
        return raw_url

    def download_media(self, media: MediaAttachment, media_store: MediaStore, phone: str, message_id: str) -> MediaAttachment:
        if not media.url:
            raise PermanentError("WAHA media attachment missing URL")
        target_url = self._resolve_media_url(media.url)
        headers = {"X-Api-Key": self.settings.waha_api_key} if self.settings.waha_api_key else {}

        def _download() -> tuple[bytes, str | None]:
            resp = requests.get(target_url, headers=headers, timeout=self.settings.http_timeout_seconds)
            raise_for_http_status(resp, "WAHA media download")
            return resp.content, resp.headers.get("Content-Type")

        content, ct = retry_with_backoff(
            _download,
            max_attempts=self.settings.retry_max_attempts,
            base_delay=self.settings.retry_base_delay_seconds,
            logger=log,
            op_name="WAHA media download",
        )
        return media_store.save_bytes(
            phone=phone,
            message_id=message_id,
            data=content,
            mime_type=media.mime_type or ct,
            media_id=media.media_id,
            url=target_url,
            original_filename=media.filename,
        )


def create_provider(settings: Settings) -> WhatsAppProvider:
    """Instantiate the configured WhatsAppProvider."""
    name = (settings.provider or "mock").lower()
    if name == "waha":
        return WAHAProvider(settings)
    if name == "evolution":
        return EvolutionAPIProvider(settings)
    if name == "twilio":
        return TwilioWhatsAppProvider(settings)
    if name == "meta":
        return MetaCloudProvider(settings)
    if name == "mock":
        return MockWhatsAppProvider(settings)
    raise ValueError(
        f"Unsupported WHATSAPP_PROVIDER={settings.provider!r}; expected 'mock', 'waha', 'evolution', 'twilio', or 'meta'"
    )
