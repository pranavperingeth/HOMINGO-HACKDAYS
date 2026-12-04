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
from p2_conversation import tools as p4_tool_module
from p2_conversation.tools import P4Tools, ToolUnavailable

PayloadHandler = Callable[[dict[str, Any]], dict[str, Any]]

SCHEME_BUTTONS = [
    {"id": "SCH-MERIT", "title": "Merit Scholarship"},
    {"id": "SCH-GIRL", "title": "Girl Child Support"},
    {"id": "SCH-PENSION", "title": "Senior Pension"},
]
COMMON_QUESTIONS = [
    ("name", "What is the applicant's full name?"),
    ("dob", "What is the applicant's date of birth? Please use DD/MM/YYYY."),
    ("state", "Which state does the applicant live in?"),
    ("annual_income", "What is the household's annual income in rupees?"),
]
MARKS_QUESTION = ("marks_percentage", "What percentage did the applicant score?")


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


def _questions_for(scheme_id: str) -> list[tuple[str, str]]:
    questions = list(COMMON_QUESTIONS)
    if scheme_id in ("SCH-MERIT", "SCH-GIRL"):
        questions.append(MARKS_QUESTION)
    return questions


def _parse_answer(field: str, text: str) -> tuple[Any, str | None]:
    answer = text.strip()
    if not answer:
        return None, "Please provide an answer."
    if field in ("name", "state"):
        return answer, None
    if field == "dob":
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(answer, fmt).date()
                if parsed > date.today():
                    return None, "That date is in the future. Please check it."
                return parsed.isoformat(), None
            except ValueError:
                continue
        return None, "I couldn't read that date. Please use DD/MM/YYYY."
    if field == "annual_income":
        normalized = re.sub(r"(?i)rs\.?|₹|[, ]", "", answer)
        if normalized.isdigit():
            return int(normalized), None
        return None, "Please enter the annual amount as a number of rupees."
    if field == "marks_percentage":
        normalized = answer.removesuffix("%").strip()
        try:
            percentage = float(normalized)
        except ValueError:
            return None, "Please enter the percentage as a number from 0 to 100."
        if 0 <= percentage <= 100:
            return percentage, None
        return None, "The percentage must be between 0 and 100."
    raise ValueError(f"Unknown eligibility field: {field}")


def _document_prompt(p3: Any, scheme_id: str, doc_type: str) -> str:
    labels = {item["doc_type"]: item["label"] for item in p3.required_documents(scheme_id)}
    return f"Please send a clear photo of your *{labels[doc_type]}*."


def _start_document_check(
    p3: Any,
    scheme_id: str,
    context: dict[str, Any],
    *,
    eligibility_approved: bool = False,
    prefix: str = "",
) -> dict[str, Any]:
    check = p3.check_scheme_documents(scheme_id, context, lang="en")
    missing = check["missing"]
    if not missing:
        return {
            "text": (
                f"{prefix}{check['citizen_message']}\n"
                + (
                    "Your documents are verified. Choose Submit application to send them to the department."
                    if eligibility_approved
                    else "This checks document readiness only; it does not determine eligibility or submit an application."
                )
            ),
            "buttons": [{"id": "SUBMIT_APPLICATION", "title": "Submit application"}] if eligibility_approved else [],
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
                "The official rules check passed. "
                if eligibility_approved
                else "This checks document readiness only; it does not determine eligibility.\n"
            )
            + _document_prompt(p3, scheme_id, doc_type)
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
) -> dict[str, Any]:
    try:
        result = _run_eligibility_check(p4_tools, scheme_id, details)
    except ToolUnavailable:
        return {
            "text": "The official eligibility check is unavailable. No decision has been made.",
            "buttons": [
                {"id": "CHECK_ELIGIBILITY", "title": "Check eligibility"},
                {"id": "CONTINUE_DOCS", "title": "Check documents"},
            ],
            "session_updates": {"stage": "eligibility_ready"},
        }

    eligible = result.get("eligible")
    reasons = result.get("reasons", [])
    if reasons is None:
        reasons = []

    reason_text = "\n".join(f"- {reason}" for reason in reasons)
    if eligible is True:
        prefix = "The official rules service says you are eligible.\n"
        if reason_text:
            prefix += f"{reason_text}\n"
        return _start_document_check(
            _load_p3_api(),
            scheme_id,
            context,
            eligibility_approved=True,
            prefix=prefix,
        )
    if eligible is False:
        return {
            "text": "The official rules service says you are not eligible for this scheme."
            + (f"\n{reason_text}" if reason_text else ""),
            "session_updates": {"stage": "ineligible"},
        }
    return {
        "text": "The official rules service could not determine eligibility."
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
) -> dict[str, Any]:
    p3 = _load_p3_api()
    check = p3.check_scheme_documents(scheme_id, context, lang="en")
    if not check["complete"]:
        return _start_document_check(p3, scheme_id, context, eligibility_approved=True)

    try:
        eligibility_result = _run_eligibility_check(
            p4_tools,
            scheme_id,
            payload["session"].get("applicant_details") or {},
        )
    except ToolUnavailable:
        return {
            "text": "The official eligibility check is unavailable. Your application has not been submitted.",
            "buttons": [{"id": "SUBMIT_APPLICATION", "title": "Try again"}],
            "session_updates": {"stage": "eligible_documents_verified"},
        }

    eligible = eligibility_result["eligible"]
    if eligible is not True:
        reasons = "\n".join(f"- {reason}" for reason in eligibility_result.get("reasons") or [])
        if eligible is False:
            return {
                "text": "The official rules service says you are not eligible for this scheme."
                + (f"\n{reasons}" if reasons else ""),
                "session_updates": {"stage": "ineligible"},
            }
        return {
            "text": "The official rules service could not determine eligibility."
            + (f"\n{reasons}" if reasons else ""),
            "session_updates": {"stage": "eligibility_review"},
        }

    application = {
        "scheme_id": scheme_id,
        "phone": payload["phone"],
        "language": payload["session"].get("language") or "en",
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
            "text": "The department submission service is unavailable. Your application has not been submitted.",
            "buttons": [{"id": "SUBMIT_APPLICATION", "title": "Retry submission"}],
            "session_updates": {"stage": "eligible_documents_verified"},
        }

    if not isinstance(result, dict):
        raise ValueError("P4 submission result must be an object")
    application_id = result.get("application_id")
    if not isinstance(application_id, str) or not application_id.strip():
        raise ValueError("P4 submission result must include a non-empty application_id")
    application_id = application_id.strip()
    return {
        "text": f"Your application was submitted. Reference ID: {application_id}.",
        "buttons": [{"id": "CHECK_STATUS", "title": "Check status"}],
        "session_updates": {
            "stage": "submitted",
            "application_id": application_id,
        },
    }


def _get_application_status(p4_tools: P4Tools, application_id: str) -> dict[str, Any]:
    try:
        result = p4_tools.get_status(application_id)
    except ToolUnavailable:
        return {
            "text": "The department status service is unavailable. Please try again later.",
            "buttons": [{"id": "CHECK_STATUS", "title": "Check status"}],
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
    text = f"Your application status is: {status}."
    if reason:
        text += f"\nDepartment note: {reason}"
    return {
        "text": text,
        "buttons": [{"id": "CHECK_STATUS", "title": "Check status"}],
        "session_updates": {"stage": "submitted"},
    }


def _handle_document_result(
    p3: Any,
    result: dict[str, Any],
    scheme_id: str,
    context: dict[str, Any],
    *,
    eligible: bool,
) -> dict[str, Any]:
    if result["status"] == "ok":
        updated_context = p3.add_to_context(dict(context), result)
        next_check = p3.check_scheme_documents(scheme_id, updated_context, lang="en")
        if next_check["complete"]:
            if eligible:
                return {
                    "text": f"{result['citizen_message']}\n{next_check['citizen_message']}\nAll required checks are complete.",
                    "buttons": [{"id": "SUBMIT_APPLICATION", "title": "Submit application"}],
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
                    "Eligibility has not been decided, and no application has been submitted."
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
            "text": f"{result['citizen_message']}\n{_document_prompt(p3, scheme_id, next_doc)}",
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
                {"id": "CONFIRM_YES", "title": "Yes"},
                {"id": "CONFIRM_NO", "title": "No, retake"},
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
    """Run the English scheme-selection and eligibility-details conversation."""
    p4_tools = p4_tools or p4_tool_module.P4_TOOLS
    message = payload["message"]
    session = payload["session"]
    text = str(message.get("text") or "")
    stage = session.get("stage", "idle")
    scheme_id = session.get("scheme_id")
    details = dict(session.get("applicant_details") or {})

    if stage in ("idle", "selecting_scheme") and not scheme_id:
        selected = _scheme_from_message(message)
        if not selected:
            return {
                "text": "Hello! I can help you with these schemes. Please choose one:",
                "buttons": SCHEME_BUTTONS,
                "session_updates": {"stage": "selecting_scheme"},
            }

        _, question = _questions_for(selected)[0]
        return {
            "text": f"Let's get started with {SCHEME_NAMES[selected]}. {question}",
            "session_updates": {
                "stage": "eligibility_check",
                "scheme_id": selected,
                "applicant_details": details,
            },
        }

    if stage == "eligibility_check" and scheme_id:
        questions = _questions_for(scheme_id)
        pending = next(((field, prompt) for field, prompt in questions if field not in details), None)
        if pending is None:
            return {
                "text": (
                    "I have collected the requested details. Eligibility has not been checked. "
                    "You can request an official eligibility check or check document readiness separately."
                ),
                "buttons": [
                    {"id": "CHECK_ELIGIBILITY", "title": "Check eligibility"},
                    {"id": "CONTINUE_DOCS", "title": "Check documents"},
                ],
                "session_updates": {"stage": "eligibility_ready", "applicant_details": details},
            }

        field, prompt = pending
        value, error = _parse_answer(field, text) if message.get("type") == "text" else (
            None,
            "Please reply with text so I can record this detail.",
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
            "text": (
                "I have collected the requested details. Eligibility has not been checked. "
                "You can request an official eligibility check or check document readiness separately."
            ),
            "buttons": [
                {"id": "CHECK_ELIGIBILITY", "title": "Check eligibility"},
                {"id": "CONTINUE_DOCS", "title": "Check documents"},
            ],
            "session_updates": {"stage": "eligibility_ready", "applicant_details": details},
        }

    if stage == "eligibility_ready" and scheme_id:
        context = session.get("doc_context") or {"verified": {}}
        if message.get("button_id") == "CHECK_ELIGIBILITY" or text.strip().casefold() == "check eligibility":
            return _check_eligibility(p4_tools, scheme_id, details, context)
        if message.get("button_id") == "CONTINUE_DOCS" or text.strip().casefold() in ("documents", "check documents"):
            return _start_document_check(_load_p3_api(), scheme_id, context)
        return {
            "text": (
                "Eligibility has not been checked. You may request a document-readiness check, "
                "but it does not determine eligibility."
            ),
            "buttons": [
                {"id": "CHECK_ELIGIBILITY", "title": "Check eligibility"},
                {"id": "CONTINUE_DOCS", "title": "Check documents"},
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
                return _start_document_check(p3, scheme_id, context, eligibility_approved=eligible)
            return {
                "text": _document_prompt(p3, scheme_id, expected_type),
                "session_updates": {"stage": stage},
            }

        if not expected_type:
            missing = p3.check_scheme_documents(scheme_id, context, lang="en")["missing"]
            if not missing:
                return _start_document_check(p3, scheme_id, context, eligibility_approved=eligible)
            expected_type = missing[0]
        result = p3.validate_document(
            media["local_path"],
            expected_type,
            scheme_id=scheme_id,
            context=context,
            lang="en",
        )
        return _handle_document_result(
            p3,
            result,
            scheme_id,
            context,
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
        p3 = _load_p3_api()
        if button_id == "CONFIRM_NO" or answer in ("no", "nope", "retake"):
            pending_doc_type = session.get("pending_doc_type")
            if not pending_doc_type:
                raise ValueError("P3 confirmation session is missing pending_doc_type")
            return {
                "text": f"Okay. Please retake the document.\n{_document_prompt(p3, scheme_id, pending_doc_type)}",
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
            lang="en",
        )
        return _handle_document_result(
            p3,
            result,
            scheme_id,
            session.get("doc_context") or {"verified": {}},
            eligible=eligible,
        )

    if stage == "eligible_documents_verified" and scheme_id:
        if message.get("button_id") == "SUBMIT_APPLICATION" or text.strip().casefold() in ("submit", "submit application"):
            return _submit_application(
                p4_tools,
                payload,
                scheme_id,
                session.get("doc_context") or {"verified": {}},
            )
        return {
            "text": "Your documents and official eligibility check are complete. Choose Submit application to send the application.",
            "buttons": [{"id": "SUBMIT_APPLICATION", "title": "Submit application"}],
            "session_updates": {"stage": "eligible_documents_verified"},
        }

    if stage == "submitted" and scheme_id:
        application_id = session.get("application_id")
        if not application_id:
            raise ValueError("Submitted session is missing application_id")
        if message.get("button_id") == "CHECK_STATUS" or text.strip().casefold() in ("status", "check status"):
            return _get_application_status(p4_tools, application_id)
        return {
            "text": f"Your application was submitted. Reference ID: {application_id}.",
            "buttons": [{"id": "CHECK_STATUS", "title": "Check status"}],
            "session_updates": {"stage": "submitted"},
        }

    if stage == "documents_verified" and scheme_id:
        return {
            "text": "Document checks are complete. Eligibility has not been decided, and no application has been submitted.",
            "session_updates": {"stage": "documents_verified"},
        }

    return {
        "text": "Please choose a scheme to get started:",
        "buttons": SCHEME_BUTTONS,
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
