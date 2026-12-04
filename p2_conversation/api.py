"""P2 adapters for P1's in-process and HTTP integration modes."""
from datetime import date, datetime
import re
from typing import Any, Callable

from flask import Flask, jsonify, request

from p1_bot_core.config import SCHEME_NAMES
from p1_bot_core.models import CitizenSession, IncomingMessage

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


def handle_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Run the English scheme-selection and eligibility-details conversation."""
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
                "text": "I have collected the requested details. Eligibility has not been decided; it must be checked against the official scheme rules.",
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
            "text": "I have collected the requested details. Eligibility has not been decided; it must be checked against the official scheme rules.",
            "session_updates": {"stage": "eligibility_ready", "applicant_details": details},
        }

    if stage == "eligibility_ready" and scheme_id:
        return {
            "text": "Your details are ready for an official eligibility check. I can't provide a verdict until the scheme rules service is connected.",
            "session_updates": {"stage": "eligibility_ready"},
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
