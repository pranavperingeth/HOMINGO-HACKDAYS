"""WhatsApp message formatting and interactive quick-reply helpers."""
from typing import Any

from p1_bot_core.models import QuickReplyButton


def truncate_label(text: str, max_len: int) -> str:
    """Truncate label cleanly to fit WhatsApp interactive component limits."""
    clean = " ".join((text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def format_buttons_as_text(text: str, buttons: list[QuickReplyButton]) -> str:
    """Render quick-reply buttons as clean WhatsApp-formatted numbered choices."""
    if not buttons:
        return text
    lines = [text.rstrip(), "", "_Reply with a number or option:_"]
    for idx, btn in enumerate(buttons, start=1):
        lines.append(f"{idx}. *{btn.title}*")
    return "\n".join(lines)


def build_meta_message_payload(
    to: str,
    text: str,
    buttons: list[QuickReplyButton] | None = None,
) -> dict[str, Any]:
    """Build Meta WhatsApp Cloud API payload using interactive buttons (<=3), list (4-10), or plain text."""
    base: dict[str, Any] = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
    btns = buttons or []

    if 1 <= len(btns) <= 3:
        return {
            **base,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": text[:1024]},
                "action": {
                    "buttons": [
                        {
                            "type": "reply",
                            "reply": {
                                "id": b.id[:256],
                                "title": truncate_label(b.title, 20),
                            },
                        }
                        for b in btns
                    ]
                },
            },
        }

    if 4 <= len(btns) <= 10:
        return {
            **base,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": text[:1024]},
                "action": {
                    "button": "Choose option",
                    "sections": [
                        {
                            "title": "Options",
                            "rows": [
                                {
                                    "id": b.id[:200],
                                    "title": truncate_label(b.title, 24),
                                }
                                for b in btns
                            ],
                        }
                    ],
                },
            },
        }

    rendered = format_buttons_as_text(text, btns) if btns else text
    return {**base, "type": "text", "text": {"preview_url": False, "body": rendered[:4096]}}


def normalize_button_selection(text: str, last_buttons: list[dict[str, str]]) -> str | None:
    """Map numeric reply ('1') or typed label ('Yes') to the corresponding QuickReplyButton id."""
    if not text or not last_buttons:
        return None
    cleaned = text.strip().rstrip(".")
    if cleaned.isdigit():
        idx = int(cleaned) - 1
        if 0 <= idx < len(last_buttons):
            return last_buttons[idx].get("id")
    folded = cleaned.casefold()
    for btn in last_buttons:
        if folded == str(btn.get("id", "")).casefold() or folded == str(btn.get("title", "")).casefold():
            return btn.get("id")
    return None
