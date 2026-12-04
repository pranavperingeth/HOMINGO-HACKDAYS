"""WhatsApp provider implementations: Mock, Twilio Sandbox/API, and Meta Cloud API."""
from abc import ABC, abstractmethod
import base64
import hashlib
import hmac
import logging
import mimetypes
from pathlib import Path
from typing import Any
import uuid

import requests

from p1_bot_core.config import Settings
from p1_bot_core.formatting import build_meta_message_payload, format_buttons_as_text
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


def create_provider(settings: Settings) -> WhatsAppProvider:
    """Instantiate the configured WhatsAppProvider."""
    name = (settings.provider or "mock").lower()
    if name == "twilio":
        return TwilioWhatsAppProvider(settings)
    if name == "meta":
        return MetaCloudProvider(settings)
    if name == "mock":
        return MockWhatsAppProvider(settings)
    raise ValueError(f"Unsupported WHATSAPP_PROVIDER={settings.provider!r}; expected 'mock', 'twilio', or 'meta'")
