"""Pluggable bridge between P1 (Bot Core) and P2 (Conversation AI), with a P3-wired local fallback."""
import importlib
import logging
import os
from pathlib import Path
import sys
from typing import Any, Callable
import uuid

import requests

from p1_bot_core.config import REPO_ROOT, SCHEME_NAMES, Settings
from p1_bot_core.models import AgentReply, CitizenSession, IncomingMessage, QuickReplyButton
from p1_bot_core.reliability import raise_for_http_status, retry_with_backoff

log = logging.getLogger("p1_bot_core.agent_bridge")

AgentCallable = Callable[[CitizenSession, IncomingMessage], AgentReply | dict[str, Any]]


def _load_p3_api():
    """Import p3_documents/api.py safely (p3_documents uses module-local imports)."""
    p3_dir = str((REPO_ROOT / "p3_documents").resolve())
    if p3_dir not in sys.path:
        sys.path.insert(0, p3_dir)
    if "DOCS_EXTRACTOR" not in os.environ and not os.getenv("OPENROUTER_API_KEY"):
        os.environ["DOCS_EXTRACTOR"] = "mock"
    return importlib.import_module("api")


class LocalP3DemoAgent:
    """Built-in Phase 1 fallback agent wired directly to P3's document validation API.

    Used automatically when P2_AGENT_URL and P2_AGENT_MODULE are not configured so P1 + P3 can be
    tested end-to-end immediately. Replace by setting P2_AGENT_URL or P2_AGENT_MODULE.
    """

    def __init__(self) -> None:
        self._p3 = None

    @property
    def p3(self):
        if self._p3 is None:
            self._p3 = _load_p3_api()
        return self._p3

    def _scheme_buttons(self) -> list[QuickReplyButton]:
        return [
            QuickReplyButton(id="SCH-MERIT", title="Merit Scholarship"),
            QuickReplyButton(id="SCH-GIRL", title="Girl Child Support"),
            QuickReplyButton(id="SCH-PENSION", title="Senior Pension"),
        ]

    def _detect_scheme(self, text: str, button_id: str | None) -> str | None:
        if button_id in SCHEME_NAMES:
            return button_id
        upper = (text or "").strip().upper()
        if upper in SCHEME_NAMES:
            return upper
        low = (text or "").lower()
        if any(w in low for w in ("merit", "scholarship", "സ്കോളർഷിപ്പ്")):
            return "SCH-MERIT"
        if any(w in low for w in ("girl", "daughter", "മകൾ")):
            return "SCH-GIRL"
        if any(w in low for w in ("pension", "senior", "പെൻഷൻ")):
            return "SCH-PENSION"
        return None

    def _next_missing_doc(self, scheme_id: str, doc_context: dict[str, Any], lang: str) -> tuple[str | None, dict[str, Any]]:
        chk = self.p3.check_scheme_documents(scheme_id, doc_context, lang=lang)
        missing = chk.get("missing") or []
        return (missing[0] if missing else None), chk

    def _doc_prompt(self, scheme_id: str, doc_type: str, lang: str) -> str:
        reqs = {d["doc_type"]: d["label"] for d in self.p3.required_documents(scheme_id)}
        label = reqs.get(doc_type, doc_type)
        if lang == "ml":
            return f"ദയവായി നിങ്ങളുടെ *{label}* ഫോട്ടോ അയക്കുക."
        return f"Please send a clear photo of your *{label}*."

    def _handle_validation_result(
        self,
        res: dict[str, Any],
        scheme_id: str,
        doc_context: dict[str, Any],
        lang: str,
    ) -> AgentReply:
        status = res["status"]
        msg = res["citizen_message"]

        if status == "ok":
            updated_ctx = self.p3.add_to_context(dict(doc_context), res)
            next_doc, chk = self._next_missing_doc(scheme_id, updated_ctx, lang)
            if next_doc is None:
                app_id = f"APP-2026-{uuid.uuid4().hex[:6].upper()}"
                return AgentReply(
                    text=(
                        f"{msg}\n\n{chk['citizen_message']}\n"
                        f"*Application submitted!* Reference ID: `{app_id}`.\n"
                        "We will message you here as soon as the department updates your status."
                    ),
                    session_updates={
                        "stage": "submitted",
                        "doc_context": updated_ctx,
                        "pending_doc_type": None,
                        "pending_validation_result": None,
                        "application_id": app_id,
                    },
                )
            return AgentReply(
                text=f"{msg}\n\n{self._doc_prompt(scheme_id, next_doc, lang)}",
                session_updates={
                    "stage": "collecting_documents",
                    "doc_context": updated_ctx,
                    "pending_doc_type": next_doc,
                    "pending_validation_result": None,
                },
            )

        if status == "needs_confirmation":
            return AgentReply(
                text=msg,
                buttons=[
                    QuickReplyButton(id="CONFIRM_YES", title="Yes"),
                    QuickReplyButton(id="CONFIRM_NO", title="No, retake"),
                ],
                session_updates={
                    "stage": "awaiting_confirmation",
                    "pending_validation_result": res,
                },
            )

        return AgentReply(
            text=msg,
            session_updates={
                "stage": "collecting_documents",
                "pending_validation_result": None,
            },
        )

    def __call__(self, session: CitizenSession, message: IncomingMessage) -> AgentReply:
        text = (message.text or "").strip()
        low = text.lower()
        btn = message.button_id

        # Language switches
        if btn == "LANG_ML" or low in ("ml", "malayalam", "മലയാളം"):
            return AgentReply(
                text="ഭാഷ മലയാളത്തിലേക്ക് മാറ്റി. തുടരാൻ സ്കീം തിരഞ്ഞെടുക്കുക അല്ലെങ്കിൽ സന്ദേശം അയക്കുക.",
                buttons=self._scheme_buttons() if session.stage == "idle" else [],
                session_updates={"language": "ml"},
            )
        if btn == "LANG_EN" or low in ("en", "english"):
            return AgentReply(
                text="Switched to English. Please continue or choose a scheme below.",
                buttons=self._scheme_buttons() if session.stage == "idle" else [],
                session_updates={"language": "en"},
            )

        # Restart flow
        if btn == "RESTART" or low in ("restart", "reset", "cancel", "start over"):
            return AgentReply(
                text="Session reset. Welcome! Which government scheme would you like to apply for?",
                buttons=self._scheme_buttons(),
                session_updates={
                    "stage": "selecting_scheme",
                    "scheme_id": None,
                    "doc_context": {"verified": {}},
                    "pending_doc_type": None,
                    "pending_validation_result": None,
                },
            )

        # Resume after inactivity reminder
        if btn == "RESUME" or low == "resume":
            if session.scheme_id and session.pending_doc_type:
                return AgentReply(
                    text=(
                        f"Welcome back! Continuing *{SCHEME_NAMES.get(session.scheme_id, session.scheme_id)}*.\n"
                        + self._doc_prompt(session.scheme_id, session.pending_doc_type, session.language)
                    )
                )
            return AgentReply(
                text="Welcome back! Which scheme would you like to continue with?",
                buttons=self._scheme_buttons(),
                session_updates={"stage": "selecting_scheme"},
            )

        # Confirmation step for low-confidence or borderline name match
        if session.stage == "awaiting_confirmation" and session.pending_validation_result:
            pending = session.pending_validation_result
            confirm_list = pending.get("confirm") or []
            field = confirm_list[0]["field"] if confirm_list else "name"
            if btn == "CONFIRM_NO" or low in ("no", "nope", "retake"):
                return AgentReply(
                    text="Okay — please type the correct value, or send a clearer photo of the document.",
                    session_updates={"stage": "collecting_documents", "pending_validation_result": None},
                )
            corrected = None if (btn == "CONFIRM_YES" or low in ("yes", "y", "ok", "same")) else text
            res = self.p3.confirm_field(
                pending,
                field,
                context=session.doc_context,
                corrected_value=corrected,
                lang=session.language,
            )
            return self._handle_validation_result(res, session.scheme_id or "SCH-MERIT", session.doc_context, session.language)

        # Idle or scheme selection
        chosen_scheme = self._detect_scheme(text, btn)
        if session.stage in ("idle", "selecting_scheme") or (chosen_scheme and not message.media):
            if chosen_scheme:
                next_doc, _ = self._next_missing_doc(chosen_scheme, session.doc_context, session.language)
                if next_doc is None:
                    return AgentReply(
                        text=f"All documents for *{SCHEME_NAMES[chosen_scheme]}* are already verified!",
                        session_updates={"scheme_id": chosen_scheme, "stage": "submitted"},
                    )
                return AgentReply(
                    text=(
                        f"Great — let's check documents for *{SCHEME_NAMES[chosen_scheme]}*.\n"
                        + self._doc_prompt(chosen_scheme, next_doc, session.language)
                    ),
                    session_updates={
                        "stage": "collecting_documents",
                        "scheme_id": chosen_scheme,
                        "pending_doc_type": next_doc,
                    },
                )
            return AgentReply(
                text="Hello! I can help check eligibility and verify documents for government schemes. Which scheme are you interested in?",
                buttons=self._scheme_buttons(),
                session_updates={"stage": "selecting_scheme"},
            )

        # Collecting documents: handle uploaded photo
        if message.media and message.media.local_path:
            scheme_id = session.scheme_id or "SCH-MERIT"
            expected_type = session.pending_doc_type
            if not expected_type:
                expected_type, _ = self._next_missing_doc(scheme_id, session.doc_context, session.language)
            if not expected_type:
                return AgentReply(text="Your documents are already complete for this scheme!")
            res = self.p3.validate_document(
                message.media.local_path,
                expected_type,
                scheme_id=scheme_id,
                context=session.doc_context,
                lang=session.language,
            )
            return self._handle_validation_result(res, scheme_id, session.doc_context, session.language)

        if session.scheme_id and session.pending_doc_type:
            return AgentReply(text=self._doc_prompt(session.scheme_id, session.pending_doc_type, session.language))

        return AgentReply(
            text="Please choose a scheme to get started:",
            buttons=self._scheme_buttons(),
            session_updates={"stage": "selecting_scheme"},
        )


class AgentBridge:
    """Dispatches normalized incoming turns to P2 (HTTP, Python module, custom callable, or local P3 stub)."""

    def __init__(self, settings: Settings, handler: AgentCallable | None = None):
        self.settings = settings
        self._custom_handler = handler
        self._module_handler: AgentCallable | None = None
        self._fallback = LocalP3DemoAgent()

    def _resolve_module_handler(self) -> AgentCallable | None:
        if self._module_handler is not None:
            return self._module_handler
        spec = self.settings.p2_agent_module.strip()
        if not spec:
            return None
        mod_name, _, attr = spec.partition(":")
        attr = attr or "handle_message"
        module = importlib.import_module(mod_name)
        self._module_handler = getattr(module, attr)
        return self._module_handler

    def _call_http_agent(self, session: CitizenSession, message: IncomingMessage) -> AgentReply:
        url = self.settings.p2_agent_url.rstrip("/") + "/turn"
        payload = {
            "phone": session.phone,
            "message": message.to_agent_dict(),
            "session": session.to_dict(),
        }

        def _post() -> AgentReply:
            resp = requests.post(url, json=payload, timeout=self.settings.p2_agent_timeout)
            raise_for_http_status(resp, "P2 agent HTTP")
            return AgentReply.from_dict(resp.json())

        return retry_with_backoff(
            _post,
            max_attempts=self.settings.retry_max_attempts,
            base_delay=self.settings.retry_base_delay_seconds,
            logger=log,
            op_name="P2 agent HTTP",
        )

    def handle_turn(self, session: CitizenSession, message: IncomingMessage) -> AgentReply:
        if self._custom_handler is not None:
            raw = self._custom_handler(session, message)
            return raw if isinstance(raw, AgentReply) else AgentReply.from_dict(raw)

        if self.settings.p2_agent_url:
            return self._call_http_agent(session, message)

        mod_fn = self._resolve_module_handler()
        if mod_fn is not None:
            raw = mod_fn(session, message)
            return raw if isinstance(raw, AgentReply) else AgentReply.from_dict(raw)

        return self._fallback(session, message)
