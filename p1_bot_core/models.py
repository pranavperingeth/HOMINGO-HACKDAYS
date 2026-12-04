"""Normalized data models for P1 Bot Core."""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class MediaAttachment:
    """Inbound or downloaded WhatsApp media attachment."""

    media_id: str | None = None
    url: str | None = None
    mime_type: str | None = None
    local_path: str | None = None
    filename: str | None = None
    size_bytes: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IncomingMessage:
    """Provider-agnostic inbound WhatsApp message."""

    message_id: str
    provider: str
    phone: str
    msg_type: str  # "text" | "image" | "interactive" | "audio" | "unsupported"
    text: str = ""
    button_id: str | None = None
    media: MediaAttachment | None = None
    timestamp: str = field(default_factory=utc_now_iso)
    raw_payload: dict[str, Any] = field(default_factory=dict)

    def to_agent_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "provider": self.provider,
            "type": self.msg_type,
            "text": self.text,
            "button_id": self.button_id,
            "media": self.media.to_dict() if self.media else None,
            "timestamp": self.timestamp,
        }


@dataclass
class QuickReplyButton:
    """Interactive reply button (Meta interactive buttons or Twilio numbered fallback)."""

    id: str
    title: str

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "title": self.title}


@dataclass
class AgentReply:
    """Normalized reply returned by P2 (or local stub) to P1."""

    text: str
    buttons: list[QuickReplyButton] = field(default_factory=list)
    media_path: str | None = None
    media_url: str | None = None
    session_updates: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentReply":
        buttons = [
            b if isinstance(b, QuickReplyButton) else QuickReplyButton(id=str(b["id"]), title=str(b["title"]))
            for b in (data.get("buttons") or [])
        ]
        return cls(
            text=str(data.get("text") or ""),
            buttons=buttons,
            media_path=data.get("media_path"),
            media_url=data.get("media_url"),
            session_updates=dict(data.get("session_updates") or {}),
        )


@dataclass
class CitizenSession:
    """Per-citizen state persisted by phone number."""

    phone: str
    language: str = "en"
    stage: str = "idle"
    scheme_id: str | None = None
    applicant_details: dict[str, Any] = field(default_factory=dict)
    doc_context: dict[str, Any] = field(default_factory=lambda: {"verified": {}})
    pending_doc_type: str | None = None
    pending_validation_result: dict[str, Any] | None = None
    last_buttons: list[dict[str, str]] = field(default_factory=list)
    application_id: str | None = None
    history: list[dict[str, str]] = field(default_factory=list)
    last_user_msg_at: str | None = None
    last_bot_msg_at: str | None = None
    reminder_count: int = 0
    last_reminder_at: str | None = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CitizenSession":
        known = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in data.items() if k in known}
        if "doc_context" not in filtered or not filtered["doc_context"]:
            filtered["doc_context"] = {"verified": {}}
        return cls(**filtered)
