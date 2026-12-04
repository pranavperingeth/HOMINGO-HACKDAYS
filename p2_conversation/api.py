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
from p2_conversation.messages import render_button, render_buttons, render_message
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


def _load_p3_api():
    p3_dir = str((REPO_ROOT / "p3_documents").resolve())
    if p3_dir not in sys.path:
        sys.path.insert(0, p3_dir)
    if "DOCS_EXTRACTOR" not in os.environ and not os.getenv("OPENROUTER_API_KEY"):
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
            "buttons": [render_button("SUBMIT_APPLICATION", "SUBMIT", lang)] if eligibility_approved else [],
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
    return {
        "text": render_message("ELIGIBILITY_UNKNOWN", lang)
        + (f"\n{reason_text}" if reason_text else ""),
        "session_updates": {"stage": "eligibility_review"},
    }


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

    try:
        eligibility_result = _run_eligibility_check(
            p4_tools,
            scheme_id,
            payload["session"].get("applicant_details") or {},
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
        return {
            "text": render_message("ELIGIBILITY_UNKNOWN", lang)
            + (f"\n{reasons}" if reasons else ""),
            "session_updates": {"stage": "eligibility_review"},
        }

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


def handle_payload(payload: dict[str, Any], p4_tools: P4Tools | None = None) -> dict[str, Any]:
    """Run the scheme-selection and eligibility-details conversation."""
    p4_tools = p4_tools or p4_tool_module.P4_TOOLS
    message = payload["message"]
    session = payload["session"]
    lang = session.get("language")
    if not isinstance(lang, str) or not lang:
        lang = "en"
    text = str(message.get("text") or "")
    stage = session.get("stage", "idle")
    scheme_id = session.get("scheme_id")
    details = dict(session.get("applicant_details") or {})

    if stage in ("idle", "selecting_scheme") and not scheme_id:
        selected = _scheme_from_message(message)
        if not selected:
            return {
                "text": render_message("WELCOME", lang),
                "buttons": render_buttons(lang),
                "session_updates": {"stage": "selecting_scheme"},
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
            context=context,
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
        result = p3.confirm_field(
            pending,
            field,
            context=session.get("doc_context") or {"verified": {}},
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
        return {
            "text": render_message("SUBMITTED", lang, application_id=application_id),
            "buttons": [render_button("CHECK_STATUS", "STATUS", lang)],
            "session_updates": {"stage": "submitted"},
        }

    if stage == "documents_verified" and scheme_id:
        return {
            "text": render_message("DOCS_VERIFIED_NOT_SUBMITTED", lang),
            "session_updates": {"stage": "documents_verified"},
        }

    return {
        "text": render_message("CHOOSE_SCHEME", lang),
        "buttons": render_buttons(lang),
        "session_updates": {"stage": "selecting_scheme"},
    }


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
