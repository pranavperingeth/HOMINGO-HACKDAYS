"""Message router, proactive P4 status notifier, and mid-flow inactivity reminder service."""
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from p1_bot_core.agent_bridge import AgentBridge
from p1_bot_core.config import (
    ALSO_QUALIFY_TEMPLATE,
    FALLBACK_ERROR_MESSAGE,
    MEDIA_DOWNLOAD_ERROR_MESSAGE,
    REMINDER_TEMPLATES,
    SCHEME_NAMES,
    STATUS_TEMPLATES,
    UNSUPPORTED_MEDIA_MESSAGE,
    Settings,
)
from p1_bot_core.formatting import normalize_button_selection
from p1_bot_core.media import MediaStore
from p1_bot_core.models import (
    AgentReply,
    CitizenSession,
    IncomingMessage,
    QuickReplyButton,
    utc_now_iso,
)
from p1_bot_core.providers import WhatsAppProvider
from p1_bot_core.reliability import mask_phone, normalize_phone
from p1_bot_core.session_store import SessionStore

log = logging.getLogger("p1_bot_core.router")

SESSION_MUTABLE_FIELDS = {
    "language",
    "stage",
    "scheme_id",
    "applicant_details",
    "doc_context",
    "pending_doc_type",
    "pending_validation_result",
    "application_id",
}


def _client_allowlist(settings: Settings) -> set[str]:
    return {
        number
        for value in settings.whatsapp_allowed_numbers.split(",")
        if (number := normalize_phone(value))
    }


def _is_allowed_client(
    settings: Settings,
    allowlist: set[str],
    phone: str,
    message_provider: str | None = None,
) -> bool:
    if message_provider is None:
        return settings.provider == "mock" or normalize_phone(phone) in allowlist
    return message_provider == "mock" or normalize_phone(phone) in allowlist


def is_allowed_client(settings: Settings, phone: str) -> bool:
    return _is_allowed_client(settings, _client_allowlist(settings), phone)


class BotRouter:
    """Routes normalized WhatsApp messages through dedup, media download, session state, and P2."""

    def __init__(
        self,
        *,
        settings: Settings,
        provider: WhatsAppProvider,
        store: SessionStore,
        media_store: MediaStore,
        agent_bridge: AgentBridge,
    ):
        self.settings = settings
        self.provider = provider
        self.store = store
        self.media_store = media_store
        self.agent_bridge = agent_bridge
        self.allowed_client_numbers = _client_allowlist(settings)

    def _apply_session_updates(self, session: CitizenSession, updates: dict[str, Any]) -> None:
        for key, value in updates.items():
            if key in SESSION_MUTABLE_FIELDS:
                setattr(session, key, value)

    def _send_reply(self, phone: str, reply: AgentReply) -> list[str]:
        sent_ids: list[str] = []
        if reply.media_path or reply.media_url:
            target = reply.media_path or reply.media_url
            assert target is not None
            sent_ids.append(self.provider.send_image(phone, target, caption=reply.text or None))
            if reply.buttons:
                sent_ids.append(self.provider.send_text(phone, "Choose an option:", buttons=reply.buttons))
        elif reply.text:
            sent_ids.append(self.provider.send_text(phone, reply.text, buttons=reply.buttons))
        return sent_ids

    def process_message(self, msg: IncomingMessage) -> dict[str, Any]:
        if not _is_allowed_client(self.settings, self.allowed_client_numbers, msg.phone, msg.provider):
            log.info("Ignoring message from non-allowlisted contact %s", mask_phone(msg.phone))
            return {"status": "ignored", "reason": "number_not_allowlisted", "message_id": msg.message_id}

        if not self.store.claim_event(msg.provider, msg.message_id):
            log.info("Duplicate message ignored: provider=%s id=%s", msg.provider, msg.message_id)
            return {"status": "duplicate", "message_id": msg.message_id, "phone": msg.phone}

        with self.store.phone_lock(msg.phone):
            session = self.store.get_or_create(msg.phone)
            lang = session.language or "en"
            masked = mask_phone(session.phone)

            # Unsupported media type (e.g., video/sticker/location)
            if msg.msg_type == "unsupported":
                reply = AgentReply(text=UNSUPPORTED_MEDIA_MESSAGE.get(lang, UNSUPPORTED_MEDIA_MESSAGE["en"]))
                sent_ids = self._send_reply(session.phone, reply)
                session.last_user_msg_at = utc_now_iso()
                session.last_bot_msg_at = utc_now_iso()
                self.store.save(session)
                return {"status": "unsupported", "message_id": msg.message_id, "sent_ids": sent_ids}

            # Download inbound media if present and not already on disk
            if msg.media and not msg.media.local_path:
                try:
                    msg.media = self.provider.download_media(msg.media, self.media_store, session.phone, msg.message_id)
                    log.info("Stored media for %s at %s (%s bytes)", masked, msg.media.local_path, msg.media.size_bytes)
                except Exception:
                    log.exception("Failed to download media for %s (msg=%s)", masked, msg.message_id)
                    err_text = MEDIA_DOWNLOAD_ERROR_MESSAGE.get(lang, MEDIA_DOWNLOAD_ERROR_MESSAGE["en"])
                    sent_ids = self._send_reply(session.phone, AgentReply(text=err_text))
                    session.last_user_msg_at = utc_now_iso()
                    session.last_bot_msg_at = utc_now_iso()
                    self.store.save(session)
                    return {"status": "media_error", "message_id": msg.message_id, "sent_ids": sent_ids}

            # Map numeric or typed reply back to quick-reply button ID if applicable
            if msg.button_id is None and msg.text and session.last_buttons:
                resolved_btn = normalize_button_selection(msg.text, session.last_buttons)
                if resolved_btn:
                    msg.button_id = resolved_btn

            session.last_user_msg_at = utc_now_iso()
            session.reminder_count = 0

            # Hand turn to P2 (or local P3 stub)
            try:
                reply = self.agent_bridge.handle_turn(session, msg)
            except Exception:
                log.exception("Agent error for %s (stage=%s, msg=%s)", masked, session.stage, msg.message_id)
                fallback = FALLBACK_ERROR_MESSAGE.get(lang, FALLBACK_ERROR_MESSAGE["en"])
                sent_ids = self._send_reply(session.phone, AgentReply(text=fallback))
                session.last_bot_msg_at = utc_now_iso()
                self.store.save(session)
                return {"status": "agent_error", "message_id": msg.message_id, "sent_ids": sent_ids}

            self._apply_session_updates(session, reply.session_updates)
            session.last_buttons = [b.to_dict() for b in reply.buttons]

            # Record turn history concisely
            user_summary = msg.text or (f"[{msg.msg_type}]" if not msg.media else f"[{msg.msg_type}: {msg.media.filename or 'media'}]")
            session.history.append({"role": "user", "text": user_summary})
            session.history.append({"role": "assistant", "text": reply.text})

            try:
                sent_ids = self._send_reply(session.phone, reply)
            except Exception:
                log.exception("Outbound WhatsApp send failed for %s (msg=%s)", masked, msg.message_id)
                self.store.save(session)
                return {"status": "send_error", "message_id": msg.message_id, "sent_ids": []}

            session.last_bot_msg_at = utc_now_iso()
            self.store.save(session)
            log.info("Processed msg=%s for %s -> stage=%s", msg.message_id, masked, session.stage)
            return {
                "status": "ok",
                "message_id": msg.message_id,
                "phone": session.phone,
                "stage": session.stage,
                "sent_ids": sent_ids,
            }

    def handle_webhook(
        self,
        *,
        form_data: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        messages = self.provider.parse_webhook(form_data=form_data or {}, json_data=json_data)
        return [self.process_message(m) for m in messages]


class ProactiveNotifier:
    """Sends proactive WhatsApp updates when P4's department service transitions an application status."""

    def __init__(self, *, settings: Settings, provider: WhatsAppProvider, store: SessionStore):
        self.settings = settings
        self.provider = provider
        self.store = store
        self.allowed_client_numbers = _client_allowlist(settings)

    def format_status_message(self, payload: dict[str, Any], lang: str = "en") -> str:
        new_status = str(payload.get("new_status") or "").lower()
        app_id = str(payload.get("application_id") or "N/A")
        scheme_id = str(payload.get("scheme_id") or "")
        scheme_name = SCHEME_NAMES.get(scheme_id, scheme_id or "Government Scheme")
        reason = str(payload.get("reason") or "Please check details with the department.")

        entry = STATUS_TEMPLATES.get(new_status)
        if entry:
            tpl = entry.get(lang) or entry["en"]
            body = tpl.format(app_id=app_id, scheme_name=scheme_name, reason=reason)
        else:
            body = f"*Application Update* ({app_id})\nStatus for *{scheme_name}* changed to *{new_status}*."

        others = payload.get("other_eligible_schemes") or []
        if others:
            labels = ", ".join(SCHEME_NAMES.get(s, s) for s in others)
            extra = (ALSO_QUALIFY_TEMPLATE.get(lang) or ALSO_QUALIFY_TEMPLATE["en"]).format(schemes=labels)
            body += extra
        return body

    def handle_status_event(self, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        event_id = str(payload.get("event_id") or "")
        app_id = str(payload.get("application_id") or "")
        new_status = str(payload.get("new_status") or "").lower()
        if not new_status:
            return {"status": "error", "error": "new_status is required"}, 400

        raw_phone = payload.get("phone")
        phone = normalize_phone(str(raw_phone)) if raw_phone else self.store.find_phone_by_application(app_id)
        if not phone:
            return {
                "status": "error",
                "error": f"No phone number provided or mapped for application_id={app_id!r}",
            }, 404

        if not _is_allowed_client(self.settings, self.allowed_client_numbers, phone):
            log.info("Ignoring proactive notification for non-allowlisted contact %s", mask_phone(phone))
            return {"status": "ignored", "reason": "number_not_allowlisted"}, 200

        if event_id and not self.store.claim_event("p4_status", event_id):
            log.info("Duplicate P4 status event ignored: event_id=%s", event_id)
            return {"status": "duplicate", "event_id": event_id, "application_id": app_id}, 200

        with self.store.phone_lock(phone):
            session = self.store.get_or_create(phone)
            lang = str(payload.get("lang") or session.language or "en")
            text = payload.get("custom_message") or self.format_status_message(payload, lang=lang)
            try:
                provider_msg_id = self.provider.send_text(phone, text)
            except Exception as exc:
                log.exception("Failed proactive status notification for app=%s phone=%s", app_id, mask_phone(phone))
                self.store.log_notification(
                    event_id=event_id or None,
                    application_id=app_id or None,
                    phone=phone,
                    new_status=new_status,
                    delivery_status="failed",
                    error=str(exc),
                )
                return {"status": "send_failed", "error": str(exc)}, 502

            if app_id:
                session.application_id = app_id
            session.history.append({"role": "assistant", "text": text})
            session.last_bot_msg_at = utc_now_iso()
            self.store.save(session)

            self.store.log_notification(
                event_id=event_id or None,
                application_id=app_id or None,
                phone=phone,
                new_status=new_status,
                delivery_status="sent",
                provider_message_id=provider_msg_id,
            )
            log.info("Sent proactive status=%s for app=%s to %s", new_status, app_id, mask_phone(phone))
            return {
                "status": "sent",
                "event_id": event_id or None,
                "application_id": app_id or None,
                "phone": phone,
                "provider_message_id": provider_msg_id,
            }, 200


class ReminderService:
    """Detects citizens who went silent mid-flow and sends gentle resume reminders."""

    def __init__(self, *, settings: Settings, provider: WhatsAppProvider, store: SessionStore):
        self.settings = settings
        self.provider = provider
        self.store = store
        self.allowed_client_numbers = _client_allowlist(settings)

    def _step_hint(self, session: CitizenSession) -> str:
        if session.stage == "awaiting_confirmation":
            return "confirming a document detail"
        if session.pending_doc_type:
            return f"uploading {session.pending_doc_type.replace('_', ' ')}"
        return session.stage.replace("_", " ")

    def run_once(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now_dt = now or datetime.now(timezone.utc)
        cutoff = (now_dt - timedelta(seconds=self.settings.idle_reminder_seconds)).isoformat()
        idle_sessions = self.store.list_idle_sessions(cutoff, self.settings.max_reminders)
        results: list[dict[str, Any]] = []

        for sess in idle_sessions:
            if not _is_allowed_client(self.settings, self.allowed_client_numbers, sess.phone):
                continue

            with self.store.phone_lock(sess.phone):
                # Re-read under lock to avoid race with concurrent inbound message
                current = self.store.get(sess.phone)
                if not current or current.stage in ("idle", "submitted", "completed"):
                    continue
                if current.reminder_count >= self.settings.max_reminders:
                    continue
                if current.last_user_msg_at and current.last_user_msg_at > cutoff:
                    continue

                lang = current.language or "en"
                scheme_name = SCHEME_NAMES.get(current.scheme_id or "", "your application")
                tpl = REMINDER_TEMPLATES.get(lang) or REMINDER_TEMPLATES["en"]
                text = tpl.format(scheme_name=scheme_name, step_hint=self._step_hint(current))
                buttons = [
                    QuickReplyButton(id="RESUME", title="Resume"),
                    QuickReplyButton(id="RESTART", title="Start over"),
                ]

                try:
                    msg_id = self.provider.send_text(current.phone, text, buttons=buttons)
                    current.reminder_count += 1
                    current.last_reminder_at = now_dt.isoformat()
                    current.last_bot_msg_at = now_dt.isoformat()
                    current.last_buttons = [b.to_dict() for b in buttons]
                    self.store.save(current)
                    results.append({"phone": current.phone, "status": "reminded", "message_id": msg_id})
                except Exception as exc:
                    log.exception("Failed sending reminder to %s", mask_phone(current.phone))
                    results.append({"phone": current.phone, "status": "failed", "error": str(exc)})
        return results
