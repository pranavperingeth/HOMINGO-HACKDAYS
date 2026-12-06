"""P2 adapters for P1's in-process and HTTP integration modes."""
from datetime import date, datetime
import importlib
import os
import re
import sys
from typing import Any, Callable

from flask import Flask, jsonify, request

from p1_bot_core.config import REPO_ROOT, SCHEME_NAMES
from p1_bot_core.models import CitizenSession, IncomingMessage
from p2_conversation import llm as llm_layer
from p2_conversation.messages import BUTTON_LABELS, render_button, render_buttons, render_message
from p2_conversation import tools as p4_tool_module
from p2_conversation.tools import P4Tools, ToolUnavailable

PayloadHandler = Callable[[dict[str, Any]], dict[str, Any]]

COMMON_QUESTIONS = [
    ("name", "NAME_QUESTION"),
    ("dob", "DOB_QUESTION"),
    ("state", "STATE_QUESTION"),
    ("annual_income", "INCOME_QUESTION"),
]
MARKS_QUESTION = ("marks_percentage", "MARKS_QUESTION")
SCHEME_CHANGE_STAGES = frozenset(
    {
        "eligibility_check",
        "eligibility_ready",
        "collecting_documents",
        "eligible_collecting_documents",
        "awaiting_confirmation",
        "eligible_awaiting_confirmation",
        "eligible_documents_verified",
        "documents_verified",
        "ineligible",
        "eligibility_review",
    }
)


def _load_p3_api():
    p3_dir = str((REPO_ROOT / "p3_documents").resolve())
    if p3_dir not in sys.path:
        sys.path.insert(0, p3_dir)
    if "DOCS_EXTRACTOR" not in os.environ and not os.getenv("OPENROUTER_API_KEY") and not os.getenv("GEMINI_API_KEY"):
        os.environ["DOCS_EXTRACTOR"] = "mock"
    return importlib.import_module("api")


def _scheme_from_message(message: dict[str, Any]) -> str | None:
    button_id = message.get("button_id")
    if button_id in SCHEME_NAMES:
        return button_id

    text = str(message.get("text") or "").strip().lower()
    if text.upper() in SCHEME_NAMES:
        return text.upper()
    if "pension" in text or "senior" in text:
        return "SCH-PENSION"
    if "girl child" in text or "girl support" in text:
        return "SCH-GIRL"
    if "merit" in text:
        return "SCH-MERIT"
    return None


def _normalized_phrase(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", "", text.casefold()).split())


def _is_ambiguous_request(text: str) -> bool:
    return _normalized_phrase(text) in {
        "help",
        "not sure",
        "im not sure",
        "i dont know",
        "dont know",
        "i dont understand",
        "what",
        "what do you mean",
        "what does that mean",
    }


def _is_missing_document_reply(text: str) -> bool:
    phrase = _normalized_phrase(text)
    return phrase in {"not available", "dont have it", "i dont have it"} or phrase.startswith(
        ("i dont have ", "i cannot provide ", "cant provide ")
    )


def _scheme_change_target(message: dict[str, Any]) -> str | None:
    button_id = message.get("button_id")
    if button_id in SCHEME_NAMES:
        return button_id

    phrase = _normalized_phrase(str(message.get("text") or ""))
    aliases = {
        "merit": "SCH-MERIT",
        "merit scholarship": "SCH-MERIT",
        "girl child support": "SCH-GIRL",
        "girl child higher education support": "SCH-GIRL",
        "senior pension": "SCH-PENSION",
        "pension": "SCH-PENSION",
    }
    aliases.update({_normalized_phrase(scheme_id): scheme_id for scheme_id in SCHEME_NAMES})
    aliases.update({_normalized_phrase(name): scheme_id for scheme_id, name in SCHEME_NAMES.items()})

    for scheme_id, label_code in (
        ("SCH-MERIT", "MERIT"),
        ("SCH-GIRL", "GIRL_SUPPORT"),
        ("SCH-PENSION", "PENSION"),
    ):
        aliases[_normalized_phrase(BUTTON_LABELS[label_code]["en"])] = scheme_id

    for prefix in (
        "i want to switch to ",
        "i want to change to ",
        "can i switch to ",
        "can i change to ",
        "i want to apply for ",
        "switch to ",
        "change to ",
        "apply for ",
        "i want ",
    ):
        if phrase.startswith(prefix):
            phrase = phrase[len(prefix):]
            break
    return aliases.get(phrase)


def _parse_scheme_switch_button(button_id: Any) -> tuple[str, str, str] | None:
    if not isinstance(button_id, str):
        return None
    parts = button_id.split(":")
    if (
        len(parts) == 4
        and parts[0] == "SCHEME_CHANGE"
        and parts[1] in ("SWITCH", "KEEP")
        and parts[2] in SCHEME_NAMES
        and parts[3] in SCHEME_CHANGE_STAGES
    ):
        return parts[1], parts[2], parts[3]
    return None


def _language_menu_button_id(
    language: str,
    stage: str,
    session: dict[str, Any],
) -> str:
    parts = ["LANGUAGE", language, stage]
    if stage == "confirming_scheme_change":
        switch_choice = _last_scheme_switch_choice(session, "SWITCH")
        keep_choice = _last_scheme_switch_choice(session, "KEEP")
        if switch_choice and keep_choice and switch_choice[2] == keep_choice[2]:
            parts.extend((switch_choice[1], switch_choice[2]))
    return ":".join(parts)


def _language_selection(message: dict[str, Any]) -> tuple[str, str | None, str | None] | None:
    button_id = message.get("button_id")
    if button_id in ("CHANGE_LANGUAGE",):
        return "menu", None, None
    if button_id in ("LANG_EN", "LANG_ML"):
        return "select", "en" if button_id == "LANG_EN" else "ml", None
    if isinstance(button_id, str) and button_id.startswith("LANGUAGE:"):
        parts = button_id.split(":")
        if len(parts) in (3, 5) and parts[1] in ("en", "ml"):
            metadata = ":".join(parts[3:]) if len(parts) == 5 else None
            return "select", parts[1], metadata

    text = _normalized_phrase(str(message.get("text") or ""))
    if text in ("language", "change language", "switch language"):
        return "menu", None, None
    for prefix in ("switch to ", "change to ", "use "):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    if text in ("english", "en"):
        return "select", "en", None
    if text in ("malayalam", "ml", "മലയാളം"):
        return "select", "ml", None
    return None


def _scheme_switch_buttons(
    target_scheme: str,
    current_scheme: str,
    previous_stage: str,
    lang: str,
) -> list[dict[str, str]]:
    return [
        render_button(
            f"SCHEME_CHANGE:SWITCH:{target_scheme}:{previous_stage}",
            "YES_SWITCH",
            lang,
        ),
        render_button(
            f"SCHEME_CHANGE:KEEP:{current_scheme}:{previous_stage}",
            "NO_STAY",
            lang,
        ),
    ]


def _questions_for(scheme_id: str, lang: str) -> list[tuple[str, str]]:
    questions = list(COMMON_QUESTIONS)
    if scheme_id in ("SCH-MERIT", "SCH-GIRL"):
        questions.append(MARKS_QUESTION)
    return [(field, render_message(code, lang)) for field, code in questions]


def _parse_answer(field: str, text: str, lang: str) -> tuple[Any, str | None]:
    answer = text.strip()
    if not answer:
        return None, render_message("ANSWER_REQUIRED", lang)
    if field in ("name", "state"):
        return answer, None
    if field == "dob":
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(answer, fmt).date()
                if parsed > date.today():
                    return None, render_message("DOB_FUTURE", lang)
                return parsed.isoformat(), None
            except ValueError:
                continue
        return None, render_message("DOB_INVALID", lang)
    if field == "annual_income":
        normalized = re.sub(r"(?i)rs\.?|₹|[, ]", "", answer)
        if normalized.isdigit():
            return int(normalized), None
        return None, render_message("INCOME_INVALID", lang)
    if field == "marks_percentage":
        normalized = answer.removesuffix("%").strip()
        try:
            percentage = float(normalized)
        except ValueError:
            return None, render_message("MARKS_INVALID", lang)
        if 0 <= percentage <= 100:
            return percentage, None
        return None, render_message("MARKS_OUT_OF_RANGE", lang)
    raise ValueError(f"Unknown eligibility field: {field}")


def _document_prompt(p3: Any, scheme_id: str, doc_type: str, lang: str) -> str:
    labels = {item["doc_type"]: item["label"] for item in p3.required_documents(scheme_id)}
    return render_message("DOCUMENT_PROMPT", lang, label=labels[doc_type])


def _start_document_check(
    p3: Any,
    scheme_id: str,
    context: dict[str, Any],
    lang: str,
    *,
    eligibility_approved: bool = False,
    prefix: str = "",
) -> dict[str, Any]:
    check = p3.check_scheme_documents(scheme_id, context, lang=lang)
    missing = check["missing"]
    if not missing:
        return {
            "text": (
                f"{prefix}{check['citizen_message']}\n"
                + (
                    render_message("DOCS_VERIFIED_SUBMIT", lang)
                    if eligibility_approved
                    else render_message("DOCS_ONLY_COMPLETE", lang)
                )
            ),
            "buttons": (
                [render_button("SUBMIT_APPLICATION", "SUBMIT", lang)]
                if eligibility_approved
                else [
                    render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
                    {"id": "NEW_APPLICATION", "title": "Start over"},
                ]
            ),
            "session_updates": {
                "stage": "eligible_documents_verified" if eligibility_approved else "documents_verified",
                "pending_doc_type": None,
            },
        }
    doc_type = missing[0]
    return {
        "text": (
            f"{prefix}{check['citizen_message']}\n"
            + (
                render_message("DOCS_RULES_PASSED", lang)
                if eligibility_approved
                else render_message("DOCS_ONLY_NOTICE", lang)
            )
            + _document_prompt(p3, scheme_id, doc_type, lang)
        ),
        "session_updates": {
            "stage": "eligible_collecting_documents" if eligibility_approved else "collecting_documents",
            "pending_doc_type": doc_type,
        },
    }


def _eligibility_review_response(
    scheme_id: str,
    context: dict[str, Any],
    reasons: list[str],
    lang: str,
) -> dict[str, Any]:
    p3 = _load_p3_api()
    checklist = p3.check_scheme_documents(scheme_id, context, lang=lang)
    reason_text = "\n".join(f"- {reason}" for reason in reasons)
    text = render_message("ELIGIBILITY_UNKNOWN", lang)
    if reason_text:
        text += f"\n{reason_text}"
    text += (
        f"\n{checklist['citizen_message']}\n"
        + render_message(
            "ELIGIBILITY_REVIEW_GUIDANCE",
            lang,
            scheme_name=SCHEME_NAMES[scheme_id],
        )
    )
    return {
        "text": text,
        "buttons": [render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", lang)],
        "session_updates": {"stage": "eligibility_review"},
    }


def _check_eligibility(
    p4_tools: P4Tools,
    scheme_id: str,
    details: dict[str, Any],
    context: dict[str, Any],
    lang: str,
) -> dict[str, Any]:
    try:
        result = _run_eligibility_check(p4_tools, scheme_id, details)
    except ToolUnavailable:
        return {
            "text": render_message("ELIGIBILITY_UNAVAILABLE", lang),
            "buttons": [
                render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
                render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", lang),
            ],
            "session_updates": {"stage": "eligibility_ready"},
        }

    eligible = result.get("eligible")
    reasons = result.get("reasons", [])
    if reasons is None:
        reasons = []

    reason_text = "\n".join(f"- {reason}" for reason in reasons)
    if eligible is True:
        prefix = render_message("ELIGIBLE", lang) + "\n"
        if reason_text:
            prefix += f"{reason_text}\n"
        return _start_document_check(
            _load_p3_api(),
            scheme_id,
            context,
            lang,
            eligibility_approved=True,
            prefix=prefix,
        )
    if eligible is False:
        return {
            "text": render_message("INELIGIBLE", lang)
            + (f"\n{reason_text}" if reason_text else ""),
            "session_updates": {"stage": "ineligible"},
        }
    return _eligibility_review_response(scheme_id, context, reasons, lang)


def _run_eligibility_check(
    p4_tools: P4Tools,
    scheme_id: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    result = p4_tools.check_eligibility(scheme_id, details)
    if not isinstance(result, dict):
        raise ValueError("P4 eligibility result must be an object")
    eligible = result.get("eligible")
    reasons = result.get("reasons", [])
    if reasons is None:
        reasons = []
    if (eligible is not None and type(eligible) is not bool) or not isinstance(reasons, list):
        raise ValueError("P4 returned an invalid eligibility result")
    if any(not isinstance(reason, str) for reason in reasons):
        raise ValueError("P4 eligibility reasons must be strings")
    return result


def _submit_application(
    p4_tools: P4Tools,
    payload: dict[str, Any],
    scheme_id: str,
    context: dict[str, Any],
    lang: str,
) -> dict[str, Any]:
    p3 = _load_p3_api()
    check = p3.check_scheme_documents(scheme_id, context, lang=lang)
    if not check["complete"]:
        return _start_document_check(p3, scheme_id, context, lang, eligibility_approved=True)

    verified = context.get("verified") or {}
    effective_details = dict(payload["session"].get("applicant_details") or {})
    if isinstance(verified.get("aadhaar_id"), dict):
        for k in ("dob", "gender"):
            if verified["aadhaar_id"].get(k) is not None:
                effective_details[k] = verified["aadhaar_id"][k]
    if isinstance(verified.get("income_certificate"), dict) and verified["income_certificate"].get("annual_income") is not None:
        effective_details["annual_income"] = verified["income_certificate"]["annual_income"]
    if isinstance(verified.get("marksheet"), dict) and verified["marksheet"].get("percentage") is not None:
        effective_details["marks_percentage"] = verified["marksheet"]["percentage"]

    try:
        eligibility_result = _run_eligibility_check(
            p4_tools,
            scheme_id,
            effective_details,
        )
    except ToolUnavailable:
        return {
            "text": render_message("ELIGIBILITY_UNAVAILABLE_SUBMIT", lang),
            "buttons": [render_button("SUBMIT_APPLICATION", "RETRY", lang)],
            "session_updates": {"stage": "eligible_documents_verified"},
        }

    eligible = eligibility_result["eligible"]
    if eligible is not True:
        reasons = "\n".join(f"- {reason}" for reason in eligibility_result.get("reasons") or [])
        if eligible is False:
            return {
                "text": render_message("INELIGIBLE", lang)
                + (f"\n{reasons}" if reasons else ""),
                "session_updates": {"stage": "ineligible"},
            }
        return _eligibility_review_response(
            scheme_id,
            context,
            eligibility_result.get("reasons") or [],
            lang,
        )

    application = {
        "scheme_id": scheme_id,
        "phone": payload["phone"],
        "language": lang,
        "applicant_details": payload["session"].get("applicant_details") or {},
        "extracted_fields": context.get("verified") or {},
        "documents": [
            {"doc_type": doc_type, "status": "ok", "source": "upload", "fields": fields}
            for doc_type, fields in (context.get("verified") or {}).items()
        ],
        "check_results": eligibility_result,
    }
    try:
        result = p4_tools.submit_application(application)
    except ToolUnavailable:
        return {
            "text": render_message("SUBMISSION_UNAVAILABLE", lang),
            "buttons": [render_button("SUBMIT_APPLICATION", "RETRY_SUBMISSION", lang)],
            "session_updates": {"stage": "eligible_documents_verified"},
        }

    if not isinstance(result, dict):
        raise ValueError("P4 submission result must be an object")
    application_id = result.get("application_id")
    if not isinstance(application_id, str) or not application_id.strip():
        raise ValueError("P4 submission result must include a non-empty application_id")
    application_id = application_id.strip()
    return {
        "text": render_message("SUBMITTED", lang, application_id=application_id),
        "buttons": [render_button("CHECK_STATUS", "STATUS", lang)],
        "session_updates": {
            "stage": "submitted",
            "application_id": application_id,
        },
    }


def _get_application_status(p4_tools: P4Tools, application_id: str, lang: str) -> dict[str, Any]:
    try:
        result = p4_tools.get_status(application_id)
    except ToolUnavailable:
        return {
            "text": render_message("STATUS_UNAVAILABLE", lang),
            "buttons": [render_button("CHECK_STATUS", "STATUS", lang)],
            "session_updates": {"stage": "submitted"},
        }

    if not isinstance(result, dict):
        raise ValueError("P4 status result must be an object")
    status = result.get("status")
    reason = result.get("reason")
    if not isinstance(status, str) or not status.strip():
        raise ValueError("P4 status result must include a non-empty status")
    if reason is not None and not isinstance(reason, str):
        raise ValueError("P4 status reason must be a string")
    text = render_message("STATUS", lang, status=status)
    if reason:
        text += "\n" + render_message("STATUS_REASON", lang, reason=reason)
    return {
        "text": text,
        "buttons": [render_button("CHECK_STATUS", "STATUS", lang)],
        "session_updates": {"stage": "submitted"},
    }


def _handle_status_lookup(
    p4_tools: P4Tools,
    payload: dict[str, Any],
    session: dict[str, Any],
    text: str,
    lang: str,
) -> dict[str, Any]:
    """Look up status by explicit APP ID, session application_id, or citizen phone number."""
    stage = session.get("stage", "idle")
    scheme_id = session.get("scheme_id")
    m = re.search(r"\bAPP-[A-Z0-9-]+\b", text.upper())
    app_id = m.group(0) if m else session.get("application_id")
    if app_id:
        res = _get_application_status(p4_tools, app_id, lang)
        if stage != "submitted":
            res["buttons"] = _buttons_for_stage(stage, lang) or render_buttons(lang)
            res["session_updates"] = {"stage": stage, "application_id": app_id}
        return res

    phone_lookup = getattr(p4_tools, "get_applications_for_phone", None)
    if callable(phone_lookup):
        try:
            apps = phone_lookup(payload["phone"])
        except Exception:
            apps = []
        if apps:
            lines = []
            for a in apps[:5]:
                sname = a.get("scheme_name") or SCHEME_NAMES.get(a.get("scheme_id", ""), a.get("scheme_id", ""))
                st = a.get("status", "submitted")
                reason = f" — {a['status_reason']}" if a.get("status_reason") else ""
                lines.append(f"• `{a['application_id']}` ({sname}): *{st}*{reason}")
            return {
                "text": "Your submitted applications:\n" + "\n".join(lines),
                "buttons": _buttons_for_stage(stage, lang) if scheme_id else render_buttons(lang),
                "session_updates": {"stage": stage, "application_id": apps[0]["application_id"]},
            }

    return {
        "text": "No submitted applications were found for your phone number yet. Please choose a scheme below to apply:",
        "buttons": _buttons_for_stage(stage, lang) if scheme_id else render_buttons(lang),
        "session_updates": {"stage": stage},
    }


def _doc_context_for_p3(context: dict[str, Any], details: dict[str, Any]) -> dict[str, Any]:
    """Attach declared applicant identity so P3 catches mismatched documents on the very first upload."""
    p3_ctx: dict[str, Any] = {"verified": dict((context or {}).get("verified") or {})}
    if details.get("name") or details.get("dob"):
        p3_ctx["applicant"] = {
            k: details[k] for k in ("name", "dob") if details.get(k) is not None
        }
    return p3_ctx


def _handle_document_result(
    p3: Any,
    result: dict[str, Any],
    scheme_id: str,
    context: dict[str, Any],
    lang: str,
    *,
    eligible: bool,
) -> dict[str, Any]:
    if result["status"] == "ok":
        updated_context = p3.add_to_context(dict(context), result)
        next_check = p3.check_scheme_documents(scheme_id, updated_context, lang=lang)
        if next_check["complete"]:
            if eligible:
                return {
                    "text": (
                        f"{result['citizen_message']}\n{next_check['citizen_message']}\n"
                        f"{render_message('ALL_CHECKS_COMPLETE', lang)}"
                    ),
                    "buttons": [render_button("SUBMIT_APPLICATION", "SUBMIT", lang)],
                    "session_updates": {
                        "stage": "eligible_documents_verified",
                        "doc_context": updated_context,
                        "pending_doc_type": None,
                        "pending_validation_result": None,
                    },
                }
            return {
                "text": (
                    f"{result['citizen_message']}\n{next_check['citizen_message']}\n"
                    f"{render_message('DOCS_COMPLETE_NOT_ELIGIBLE', lang)}"
                ),
                "buttons": [
                    render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
                    {"id": "NEW_APPLICATION", "title": "Start over"},
                ],
                "session_updates": {
                    "stage": "documents_verified",
                    "doc_context": updated_context,
                    "pending_doc_type": None,
                    "pending_validation_result": None,
                },
            }

        next_doc = next_check["missing"][0]
        return {
            "text": f"{result['citizen_message']}\n{_document_prompt(p3, scheme_id, next_doc, lang)}",
            "buttons": [],
            "session_updates": {
                "stage": "eligible_collecting_documents" if eligible else "collecting_documents",
                "doc_context": updated_context,
                "pending_doc_type": next_doc,
                "pending_validation_result": None,
            },
        }

    if result["status"] == "needs_confirmation":
        return {
            "text": result["citizen_message"],
            "buttons": [
                render_button("CONFIRM_YES", "YES", lang),
                render_button("CONFIRM_NO", "NO_RETAKE", lang),
            ],
            "session_updates": {
                "stage": "eligible_awaiting_confirmation" if eligible else "awaiting_confirmation",
                "pending_validation_result": result,
            },
        }

    if result["status"] == "needs_fix":
        return {
            "text": result["citizen_message"],
            "session_updates": {
                "stage": "eligible_collecting_documents" if eligible else "collecting_documents",
                "pending_validation_result": None,
                "pending_doc_type": result["expected_type"],
            },
        }
    raise ValueError(f"Unknown P3 document validation status: {result['status']!r}")


def _last_scheme_switch_choice(
    session: dict[str, Any],
    action: str,
) -> tuple[str, str, str] | None:
    for button in session.get("last_buttons") or []:
        choice = _parse_scheme_switch_button(button.get("id"))
        if choice and choice[0] == action:
            return choice
    return None


def _scheme_switch_confirmation(
    target_scheme: str,
    current_scheme: str,
    previous_stage: str,
    lang: str,
) -> dict[str, Any]:
    return {
        "text": render_message(
            "SCHEME_SWITCH_CONFIRM",
            lang,
            current_scheme=SCHEME_NAMES[current_scheme],
            target_scheme=SCHEME_NAMES[target_scheme],
        ),
        "buttons": _scheme_switch_buttons(target_scheme, current_scheme, previous_stage, lang),
        "session_updates": {"stage": "confirming_scheme_change"},
    }


def _buttons_for_stage(stage: str, lang: str) -> list[dict[str, str]]:
    if stage in ("eligibility_ready", "ineligible", "eligibility_review"):
        if stage == "eligibility_ready":
            return [
                render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
                render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", lang),
            ]
        return render_buttons(lang)
    if stage in ("awaiting_confirmation", "eligible_awaiting_confirmation"):
        return [
            render_button("CONFIRM_YES", "YES", lang),
            render_button("CONFIRM_NO", "NO_RETAKE", lang),
        ]
    if stage == "eligible_documents_verified":
        return [render_button("SUBMIT_APPLICATION", "SUBMIT", lang)]
    return []


def _apply_scheme_change(
    target_scheme: str,
    details: dict[str, Any],
    session: dict[str, Any],
    lang: str,
) -> dict[str, Any]:
    p3 = _load_p3_api()
    context = dict(session.get("doc_context") or {"verified": {}})
    verified = context.get("verified") or {}
    if not isinstance(verified, dict):
        raise ValueError("Document context verified field must be an object")
    required_types = {item["doc_type"] for item in p3.required_documents(target_scheme)}
    context["verified"] = {
        doc_type: document
        for doc_type, document in verified.items()
        if doc_type in required_types
    }

    questions = _questions_for(target_scheme, lang)
    pending = next(((field, prompt) for field, prompt in questions if field not in details), None)
    if pending:
        stage = "eligibility_check"
        text = render_message(
            "SCHEME_SWITCHED",
            lang,
            scheme_name=SCHEME_NAMES[target_scheme],
            question=pending[1],
        )
        buttons = []
    else:
        stage = "eligibility_ready"
        text = render_message("SCHEME_SWITCHED_READY", lang, scheme_name=SCHEME_NAMES[target_scheme])
        buttons = [
            render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
            render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", lang),
        ]

    return {
        "text": text,
        "buttons": buttons,
        "session_updates": {
            "stage": stage,
            "scheme_id": target_scheme,
            "applicant_details": details,
            "doc_context": context,
            "pending_doc_type": None,
            "pending_validation_result": None,
        },
    }


def _render_language_changed(
    payload: dict[str, Any],
    selected_lang: str,
    selector_metadata: str | None,
) -> dict[str, Any]:
    session = payload["session"]
    stage = session.get("stage", "idle")
    scheme_id = session.get("scheme_id")
    details = dict(session.get("applicant_details") or {})
    response_text = render_message(
        "LANGUAGE_CHANGED",
        selected_lang,
        language="English" if selected_lang == "en" else "Malayalam",
    )
    buttons: list[dict[str, str]] = []
    if stage in ("idle", "selecting_scheme") and not scheme_id:
        response_text += "\n" + render_message("WELCOME", selected_lang)
        buttons = render_buttons(selected_lang)
    elif stage == "eligibility_check" and scheme_id:
        pending = next(
            ((field, prompt) for field, prompt in _questions_for(scheme_id, selected_lang) if field not in details),
            None,
        )
        if pending:
            response_text += "\n" + pending[1]
        else:
            response_text += "\n" + render_message("DETAILS_COLLECTED", selected_lang)
            buttons = [
                render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", selected_lang),
                render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", selected_lang),
            ]
    elif stage == "eligibility_ready" and scheme_id:
        response_text += "\n" + render_message("ELIGIBILITY_READY", selected_lang)
        buttons = [
            render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", selected_lang),
            render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", selected_lang),
        ]
    elif stage in ("collecting_documents", "eligible_collecting_documents") and scheme_id:
        expected_type = session.get("pending_doc_type")
        if expected_type:
            response_text += "\n" + _document_prompt(_load_p3_api(), scheme_id, expected_type, selected_lang)
        else:
            p3 = _load_p3_api()
            check = p3.check_scheme_documents(
                scheme_id,
                session.get("doc_context") or {"verified": {}},
                lang=selected_lang,
            )
            response_text += "\n" + check["citizen_message"]
    elif stage in ("awaiting_confirmation", "eligible_awaiting_confirmation") and scheme_id:
        pending = session.get("pending_validation_result")
        if not pending or not pending.get("citizen_message"):
            raise ValueError("Awaiting document confirmation without a complete P3 result")
        response_text += "\n" + pending["citizen_message"]
        buttons = [
            render_button("CONFIRM_YES", "YES", selected_lang),
            render_button("CONFIRM_NO", "NO_RETAKE", selected_lang),
        ]
    elif stage == "confirming_scheme_change" and scheme_id:
        switch_choice = _last_scheme_switch_choice(session, "SWITCH")
        if selector_metadata:
            target_scheme, previous_stage = selector_metadata.split(":", 1)
            if not switch_choice or switch_choice[1:] != (target_scheme, previous_stage):
                raise ValueError("Language selector does not match the pending scheme-change choice")
        elif switch_choice:
            target_scheme, previous_stage = switch_choice[1], switch_choice[2]
        else:
            raise ValueError("Scheme-change confirmation is missing its pending choice")
        if target_scheme not in SCHEME_NAMES or previous_stage not in SCHEME_CHANGE_STAGES:
            raise ValueError("Language selector contains invalid scheme-change state")
        confirmation = _scheme_switch_confirmation(target_scheme, scheme_id, previous_stage, selected_lang)
        response_text += "\n" + confirmation["text"]
        buttons = confirmation["buttons"]
    elif stage == "eligible_documents_verified" and scheme_id:
        response_text += "\n" + render_message("ELIGIBILITY_AND_DOCS_READY", selected_lang)
        buttons = [render_button("SUBMIT_APPLICATION", "SUBMIT", selected_lang)]
    elif stage == "submitted" and scheme_id:
        application_id = session.get("application_id")
        if not application_id:
            raise ValueError("Submitted session is missing application_id")
        response_text += "\n" + render_message("SUBMITTED", selected_lang, application_id=application_id)
        buttons = [render_button("CHECK_STATUS", "STATUS", selected_lang)]
    elif stage == "documents_verified" and scheme_id:
        response_text += "\n" + render_message("DOCS_VERIFIED_NOT_SUBMITTED", selected_lang)
    elif stage == "eligibility_review" and scheme_id:
        review = _eligibility_review_response(
            scheme_id,
            session.get("doc_context") or {"verified": {}},
            [],
            selected_lang,
        )
        response_text += "\n" + review["text"]
        buttons = review.get("buttons", [])
    elif stage == "ineligible" and scheme_id:
        response_text += "\n" + render_message(
            "INELIGIBLE_REMINDER",
            selected_lang,
            scheme_name=SCHEME_NAMES[scheme_id],
        )
        buttons = render_buttons(selected_lang)
    else:
        response_text += "\n" + render_message("CHOOSE_SCHEME", selected_lang)
        buttons = render_buttons(selected_lang)

    return {
        "text": response_text,
        "buttons": buttons,
        "session_updates": {"language": selected_lang, "stage": stage},
    }


def _fresh_start_response(lang: str, text: str | None = None) -> dict[str, Any]:
    return {
        "text": text or render_message("WELCOME", lang),
        "buttons": render_buttons(lang),
        "session_updates": {
            "stage": "selecting_scheme",
            "scheme_id": None,
            "applicant_details": {},
            "doc_context": {"verified": {}},
            "pending_doc_type": None,
            "pending_validation_result": None,
            "application_id": None,
        },
    }


def _handle_payload(payload: dict[str, Any], p4_tools: P4Tools | None = None) -> dict[str, Any]:
    """Run the scheme-selection and eligibility-details conversation."""
    p4_tools = p4_tools or p4_tool_module.P4_TOOLS
    message = payload["message"]
    session = payload["session"]
    lang = session.get("language")
    if not isinstance(lang, str) or not lang:
        lang = "en"
    text = str(message.get("text") or "")
    norm = _normalized_phrase(text)
    button_id = message.get("button_id")
    stage = session.get("stage", "idle")
    scheme_id = session.get("scheme_id")
    details = dict(session.get("applicant_details") or {})

    if button_id == "NEW_APPLICATION" or norm in {"restart", "reset", "start over", "new application"}:
        return _fresh_start_response(lang)

    if stage in ("ineligible", "submitted") and norm in {"hi", "hello", "hey"}:
        return _fresh_start_response(lang)

    if stage != "submitted" and (
        button_id == "CHECK_STATUS"
        or norm in {"check status", "status", "application status", "track status", "track application"}
        or re.search(r"\bAPP-[A-Z0-9-]+\b", text.upper())
    ):
        return _handle_status_lookup(p4_tools, payload, session, text, lang)

    if stage == "confirming_scheme_change":
        switch_choice = _last_scheme_switch_choice(session, "SWITCH")
        keep_choice = _last_scheme_switch_choice(session, "KEEP")
        if (
            not scheme_id
            or not switch_choice
            or not keep_choice
            or switch_choice[2] != keep_choice[2]
            or keep_choice[1] != scheme_id
            or switch_choice[1] == scheme_id
        ):
            raise ValueError("Scheme-change confirmation is missing valid pending buttons")

        selected = _parse_scheme_switch_button(message.get("button_id"))
        if selected not in (switch_choice, keep_choice):
            answer = _normalized_phrase(text)
            if answer in {"yes", "y", "yes switch", "switch"}:
                selected = switch_choice
            elif answer in {"no", "n", "no stay", "stay", "keep current"}:
                selected = keep_choice

        if selected == switch_choice:
            return _apply_scheme_change(switch_choice[1], details, session, lang)
        if selected == keep_choice:
            return {
                "text": render_message(
                    "SCHEME_SWITCH_STAYED",
                    lang,
                    scheme_name=SCHEME_NAMES[scheme_id],
                ),
                "buttons": _buttons_for_stage(keep_choice[2], lang),
                "session_updates": {"stage": keep_choice[2]},
            }
        return _scheme_switch_confirmation(
            switch_choice[1],
            scheme_id,
            switch_choice[2],
            lang,
        )

    if scheme_id and stage in SCHEME_CHANGE_STAGES:
        target_scheme = _scheme_change_target(message)
        if target_scheme:
            if target_scheme == scheme_id:
                return {
                    "text": render_message(
                        "SCHEME_ALREADY_SELECTED",
                        lang,
                        scheme_name=SCHEME_NAMES[scheme_id],
                    ),
                    "buttons": _buttons_for_stage(stage, lang),
                    "session_updates": {"stage": stage},
                }
            return _scheme_switch_confirmation(target_scheme, scheme_id, stage, lang)

    if stage in ("idle", "selecting_scheme"):
        selected = _scheme_from_message(message)
        if not selected:
            return {
                "text": render_message("WELCOME", lang),
                "buttons": render_buttons(lang),
                "session_updates": {
                    "stage": "selecting_scheme",
                    "scheme_id": None,
                    "pending_doc_type": None,
                    "pending_validation_result": None,
                },
            }

        _, question = _questions_for(selected, lang)[0]
        return {
            "text": render_message("SCHEME_SELECTED", lang, scheme_name=SCHEME_NAMES[selected], question=question),
            "session_updates": {
                "stage": "eligibility_check",
                "scheme_id": selected,
                "applicant_details": details,
            },
        }

    if stage == "eligibility_check" and scheme_id:
        questions = _questions_for(scheme_id, lang)
        pending = next(((field, prompt) for field, prompt in questions if field not in details), None)
        if pending is None:
            return {
                "text": render_message("DETAILS_COLLECTED", lang),
                "buttons": [
                    render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
                    render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", lang),
                ],
                "session_updates": {"stage": "eligibility_ready", "applicant_details": details},
            }

        field, prompt = pending
        if message.get("type") == "text" and _is_ambiguous_request(text):
            return {
                "text": render_message("CLARIFY_ANSWER", lang, question=prompt),
                "session_updates": {"stage": "eligibility_check"},
            }
        value, error = _parse_answer(field, text, lang) if message.get("type") == "text" else (
            None,
            render_message("TEXT_ANSWER_REQUIRED", lang),
        )
        if error:
            return {"text": f"{error} {prompt}", "session_updates": {"stage": "eligibility_check"}}

        details[field] = value
        next_question = next(((key, question) for key, question in questions if key not in details), None)
        if next_question:
            return {
                "text": next_question[1],
                "session_updates": {"stage": "eligibility_check", "applicant_details": details},
            }
        return {
            "text": render_message("DETAILS_COLLECTED", lang),
            "buttons": [
                render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
                render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", lang),
            ],
            "session_updates": {"stage": "eligibility_ready", "applicant_details": details},
        }

    if stage == "eligibility_ready" and scheme_id:
        context = session.get("doc_context") or {"verified": {}}
        if message.get("button_id") == "CHECK_ELIGIBILITY" or text.strip().casefold() == "check eligibility":
            return _check_eligibility(p4_tools, scheme_id, details, context, lang)
        if message.get("button_id") == "CONTINUE_DOCS" or text.strip().casefold() in ("documents", "check documents"):
            return _start_document_check(_load_p3_api(), scheme_id, context, lang)
        return {
            "text": render_message("ELIGIBILITY_READY", lang),
            "buttons": [
                render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
                render_button("CONTINUE_DOCS", "CHECK_DOCUMENTS", lang),
            ],
            "session_updates": {"stage": "eligibility_ready"},
        }

    if stage == "eligibility_review" and scheme_id:
        context = session.get("doc_context") or {"verified": {}}
        if message.get("button_id") == "CONTINUE_DOCS" or text.strip().casefold() in (
            "documents",
            "check documents",
        ):
            return _start_document_check(_load_p3_api(), scheme_id, context, lang)
        return _eligibility_review_response(scheme_id, context, [], lang)

    if stage in ("collecting_documents", "eligible_collecting_documents") and scheme_id:
        p3 = _load_p3_api()
        context = session.get("doc_context") or {"verified": {}}
        media = message.get("media") or {}
        expected_type = session.get("pending_doc_type")
        eligible = stage == "eligible_collecting_documents"
        if not media.get("local_path"):
            if not expected_type:
                return _start_document_check(p3, scheme_id, context, lang, eligibility_approved=eligible)
            label = next(
                item["label"] for item in p3.required_documents(scheme_id) if item["doc_type"] == expected_type
            )
            if message.get("type") == "text" and _is_missing_document_reply(text):
                return {
                    "text": render_message("DOCUMENT_NOT_AVAILABLE", lang, label=label),
                    "session_updates": {"stage": stage, "pending_doc_type": expected_type},
                }
            if message.get("type") == "text" and _is_ambiguous_request(text):
                return {
                    "text": render_message("CLARIFY_DOCUMENT", lang, label=label),
                    "session_updates": {"stage": stage, "pending_doc_type": expected_type},
                }
            return {
                "text": _document_prompt(p3, scheme_id, expected_type, lang),
                "session_updates": {"stage": stage, "pending_doc_type": expected_type},
            }

        if not expected_type:
            missing = p3.check_scheme_documents(scheme_id, context, lang=lang)["missing"]
            if not missing:
                return _start_document_check(p3, scheme_id, context, lang, eligibility_approved=eligible)
            expected_type = missing[0]
        result = p3.validate_document(
            media["local_path"],
            expected_type,
            scheme_id=scheme_id,
            context=_doc_context_for_p3(context, details),
            lang=lang,
        )
        return _handle_document_result(
            p3,
            result,
            scheme_id,
            context,
            lang,
            eligible=eligible,
        )

    if stage in ("awaiting_confirmation", "eligible_awaiting_confirmation") and scheme_id:
        eligible = stage == "eligible_awaiting_confirmation"
        pending = session.get("pending_validation_result")
        if not pending:
            raise ValueError("Awaiting document confirmation without a pending P3 result")
        confirms = pending.get("confirm") or []
        if not confirms:
            raise ValueError("P3 confirmation result did not include a field to confirm")
        field = confirms[0]["field"]
        answer = text.strip().casefold()
        button_id = message.get("button_id")
        if button_id not in ("CONFIRM_YES", "CONFIRM_NO") and _is_ambiguous_request(text):
            return {
                "text": f"{render_message('CLARIFY_CONFIRMATION', lang)}\n{pending['citizen_message']}",
                "buttons": [
                    render_button("CONFIRM_YES", "YES", lang),
                    render_button("CONFIRM_NO", "NO_RETAKE", lang),
                ],
                "session_updates": {"stage": stage},
            }
        p3 = _load_p3_api()
        if button_id == "CONFIRM_NO" or answer in ("no", "nope", "retake"):
            pending_doc_type = session.get("pending_doc_type")
            if not pending_doc_type:
                raise ValueError("P3 confirmation session is missing pending_doc_type")
            return {
                "text": (
                    f"{render_message('RETAKE_DOCUMENT', lang)}\n"
                    f"{_document_prompt(p3, scheme_id, pending_doc_type, lang)}"
                ),
                "session_updates": {
                    "stage": "eligible_collecting_documents" if eligible else "collecting_documents",
                    "pending_validation_result": None,
                },
            }

        corrected_value = None if button_id == "CONFIRM_YES" or answer in ("yes", "y", "same") else text
        doc_ctx = session.get("doc_context") or {"verified": {}}
        result = p3.confirm_field(
            pending,
            field,
            context=_doc_context_for_p3(doc_ctx, details),
            corrected_value=corrected_value,
            lang=lang,
        )
        return _handle_document_result(
            p3,
            result,
            scheme_id,
            session.get("doc_context") or {"verified": {}},
            lang,
            eligible=eligible,
        )

    if stage == "eligible_documents_verified" and scheme_id:
        if message.get("button_id") == "SUBMIT_APPLICATION" or text.strip().casefold() in ("submit", "submit application"):
            return _submit_application(
                p4_tools,
                payload,
                scheme_id,
                session.get("doc_context") or {"verified": {}},
                lang,
            )
        return {
            "text": render_message("ELIGIBILITY_AND_DOCS_READY", lang),
            "buttons": [render_button("SUBMIT_APPLICATION", "SUBMIT", lang)],
            "session_updates": {"stage": "eligible_documents_verified"},
        }

    if stage == "submitted" and scheme_id:
        application_id = session.get("application_id")
        if not application_id:
            raise ValueError("Submitted session is missing application_id")
        if message.get("button_id") == "CHECK_STATUS" or text.strip().casefold() in ("status", "check status"):
            return _get_application_status(p4_tools, application_id, lang)
        selected_new = _scheme_from_message(message)
        if selected_new:
            _, question = _questions_for(selected_new, lang)[0]
            return {
                "text": render_message("SCHEME_SELECTED", lang, scheme_name=SCHEME_NAMES[selected_new], question=question),
                "session_updates": {
                    "stage": "eligibility_check",
                    "scheme_id": selected_new,
                    "applicant_details": {},
                    "doc_context": {"verified": {}},
                    "pending_doc_type": None,
                    "pending_validation_result": None,
                    "application_id": None,
                },
            }
        return {
            "text": render_message("SUBMITTED", lang, application_id=application_id),
            "buttons": [render_button("CHECK_STATUS", "STATUS", lang)],
            "session_updates": {"stage": "submitted"},
        }

    if stage == "documents_verified" and scheme_id:
        context = session.get("doc_context") or {"verified": {}}
        if button_id == "CHECK_ELIGIBILITY" or norm in {"check eligibility", "eligibility", "submit", "apply", "yes"}:
            pending = next(((field, prompt) for field, prompt in _questions_for(scheme_id, lang) if field not in details), None)
            if pending:
                return {
                    "text": pending[1],
                    "session_updates": {"stage": "eligibility_check", "applicant_details": details},
                }
            return _check_eligibility(p4_tools, scheme_id, details, context, lang)
        return {
            "text": render_message("DOCS_VERIFIED_NOT_SUBMITTED", lang),
            "buttons": [
                render_button("CHECK_ELIGIBILITY", "CHECK_ELIGIBILITY", lang),
                {"id": "NEW_APPLICATION", "title": "Start over"},
            ],
            "session_updates": {"stage": "documents_verified"},
        }

    return {
        "text": render_message("CHOOSE_SCHEME", lang),
        "buttons": render_buttons(lang),
        "session_updates": {
            "stage": "selecting_scheme",
            "scheme_id": None,
            "pending_doc_type": None,
            "pending_validation_result": None,
        },
    }


def _apply_nlu_assistance(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Use Gemini NLU (when GEMINI_API_KEY is configured) to enrich free-form/Malayalam messages."""
    if not llm_layer.llm_enabled():
        return payload, None

    message = dict(payload["message"])
    session = dict(payload["session"])
    text = str(message.get("text") or "").strip()
    if not text or message.get("button_id") or (message.get("media") or {}).get("local_path"):
        return payload, None

    stage = session.get("stage", "idle")
    scheme_id = session.get("scheme_id")
    details = dict(session.get("applicant_details") or {})
    lang = session.get("language") or "en"

    pending_field = None
    if stage == "eligibility_check" and scheme_id in SCHEME_NAMES:
        pending = next(((f, q) for f, q in _questions_for(scheme_id, lang) if f not in details), None)
        pending_field = pending[0] if pending else None

    nlu = llm_layer.understand_turn(
        text=text,
        stage=stage,
        scheme_id=scheme_id,
        pending_field=pending_field,
        pending_doc_type=session.get("pending_doc_type"),
        applicant_details=details,
        lang=lang,
    )
    if not nlu:
        return payload, None

    # Update language if citizen wrote in Malayalam or explicitly switched
    detected_lang = nlu.get("language")
    if detected_lang in ("en", "ml"):
        session["language"] = detected_lang

    intent = nlu.get("intent")
    nlu_scheme = nlu.get("scheme_id")
    extracted = nlu.get("extracted_details") or {}

    # Pre-populate any extra applicant fields extracted from natural language
    if isinstance(extracted, dict):
        # Accept valid gender even if P2 doesn't ask for it directly
        if extracted.get("gender") in ("Female", "Male") and "gender" not in details:
            details["gender"] = extracted["gender"]
        for field_name in ("name", "dob", "state", "annual_income", "marks_percentage"):
            raw_val = extracted.get(field_name)
            if raw_val is not None and field_name not in details:
                parsed_val, err = _parse_answer(field_name, str(raw_val), session.get("language") or "en")
                if not err and parsed_val is not None:
                    # Do not skip the very last pending field via NLU if we are directly answering it below
                    if stage == "eligibility_check" and field_name == pending_field:
                        message["text"] = str(raw_val)
                    else:
                        details[field_name] = parsed_val
        session["applicant_details"] = details

    if intent == "restart":
        message["button_id"] = "NEW_APPLICATION"
    elif intent == "select_scheme" and nlu_scheme in SCHEME_NAMES and not _scheme_from_message(message):
        message["button_id"] = nlu_scheme
    elif intent == "check_eligibility" and stage == "eligibility_ready":
        message["button_id"] = "CHECK_ELIGIBILITY"
    elif intent == "check_documents" and stage in ("eligibility_ready", "eligibility_review"):
        message["button_id"] = "CONTINUE_DOCS"
    elif intent == "submit" and stage == "eligible_documents_verified":
        message["button_id"] = "SUBMIT_APPLICATION"
    elif intent == "check_status":
        message["button_id"] = "CHECK_STATUS"
    elif intent == "confirm_yes" and stage in ("awaiting_confirmation", "eligible_awaiting_confirmation"):
        message["button_id"] = "CONFIRM_YES"
    elif intent == "confirm_no" and stage in ("awaiting_confirmation", "eligible_awaiting_confirmation"):
        message["button_id"] = "CONFIRM_NO"
    elif nlu.get("corrected_value") and stage in ("awaiting_confirmation", "eligible_awaiting_confirmation"):
        message["text"] = str(nlu["corrected_value"])

    enriched = {**payload, "message": message, "session": session}
    return enriched, nlu


def handle_payload(payload: dict[str, Any], p4_tools: P4Tools | None = None) -> dict[str, Any]:
    """Handle language commands before routing the citizen's current conversation step."""
    message = payload["message"]
    session = payload["session"]
    selection = _language_selection(message)
    nlu: dict[str, Any] | None = None
    if selection:
        action, selected_lang, metadata = selection
        stage = session.get("stage", "idle")
        if action == "menu":
            current_lang = session.get("language")
            if current_lang not in ("en", "ml"):
                current_lang = "en"
            return {
                "text": render_message("LANGUAGE_MENU", current_lang),
                "buttons": [
                    render_button(_language_menu_button_id("en", stage, session), "ENGLISH", current_lang),
                    render_button(_language_menu_button_id("ml", stage, session), "MALAYALAM", current_lang),
                ],
                "session_updates": {"stage": stage},
            }
        response = _render_language_changed(payload, selected_lang, metadata)
    else:
        enriched_payload, nlu = _apply_nlu_assistance(payload)
        if nlu and nlu.get("intent") == "ask_question" and nlu.get("answer_to_user_question"):
            # Let deterministic handler produce the current prompt/buttons, then prepend the helpful answer
            cur_stage = enriched_payload["session"].get("stage", "idle")
            cur_scheme = enriched_payload["session"].get("scheme_id")
            cur_lang = enriched_payload["session"].get("language") or "en"
            response = {
                "text": str(nlu["answer_to_user_question"]),
                "buttons": _buttons_for_stage(cur_stage, cur_lang) if cur_scheme else render_buttons(cur_lang),
                "session_updates": {
                    "stage": cur_stage,
                    "language": cur_lang,
                    "applicant_details": enriched_payload["session"].get("applicant_details") or {},
                },
            }
        else:
            response = _handle_payload(enriched_payload, p4_tools)
            if nlu and enriched_payload["session"].get("language") in ("en", "ml"):
                response.setdefault("session_updates", {})["language"] = enriched_payload["session"]["language"]
            if nlu and enriched_payload["session"].get("applicant_details") and "applicant_details" not in response.get("session_updates", {}):
                response.setdefault("session_updates", {})["applicant_details"] = enriched_payload["session"]["applicant_details"]

    stage = response.get("session_updates", {}).get("stage", session.get("stage", "idle"))
    effective_scheme = response.get("session_updates", {}).get("scheme_id", session.get("scheme_id"))
    final_lang = response.get("session_updates", {}).get("language", session.get("language") or "en")
    if stage in ("idle", "selecting_scheme") and not effective_scheme:
        response["text"] += "\n" + render_message("LANGUAGE_SWITCH_PROMPT", final_lang)

    if final_lang == "ml" and llm_layer.llm_enabled():
        response["text"] = llm_layer.translate_to_malayalam(response["text"])
    return response


def handle_message(session: CitizenSession, message: IncomingMessage) -> dict[str, Any]:
    """P1 Python-module hook; adapt its model arguments to the shared JSON contract."""
    return handle_payload(
        {
            "phone": session.phone,
            "message": message.to_agent_dict(),
            "session": session.to_dict(),
        }
    )


def create_app(handler: PayloadHandler = handle_payload) -> Flask:
    """Create the HTTP adapter expected by P1's P2_AGENT_URL integration."""
    app = Flask(__name__)

    @app.post("/turn")
    def turn():
        payload = request.get_json(silent=True)
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("phone"), str)
            or not isinstance(payload.get("message"), dict)
            or not isinstance(payload.get("session"), dict)
        ):
            return jsonify({"error": "Expected phone, message, and session objects"}), 400

        try:
            return jsonify(handler(payload)), 200
        except NotImplementedError as exc:
            return jsonify({"error": str(exc)}), 501

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=5002, debug=False)
