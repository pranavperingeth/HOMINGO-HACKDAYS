"""English-first P2 copy, with missing translations falling back to English."""

MESSAGES = {
    "WELCOME": {"en": "Hello! I can help you with these schemes. Please choose one:", "ml": None},
    "SCHEME_SELECTED": {"en": "Let's get started with {scheme_name}. {question}", "ml": None},
    "NAME_QUESTION": {"en": "What is the applicant's full name?", "ml": None},
    "DOB_QUESTION": {"en": "What is the applicant's date of birth? Please use DD/MM/YYYY.", "ml": None},
    "STATE_QUESTION": {"en": "Which state does the applicant live in?", "ml": None},
    "INCOME_QUESTION": {"en": "What is the household's annual income in rupees?", "ml": None},
    "MARKS_QUESTION": {"en": "What percentage did the applicant score?", "ml": None},
    "ANSWER_REQUIRED": {"en": "Please provide an answer.", "ml": None},
    "DOB_FUTURE": {"en": "That date is in the future. Please check it.", "ml": None},
    "DOB_INVALID": {"en": "I couldn't read that date. Please use DD/MM/YYYY.", "ml": None},
    "INCOME_INVALID": {"en": "Please enter the annual amount as a number of rupees.", "ml": None},
    "MARKS_INVALID": {"en": "Please enter the percentage as a number from 0 to 100.", "ml": None},
    "MARKS_OUT_OF_RANGE": {"en": "The percentage must be between 0 and 100.", "ml": None},
    "DOCUMENT_PROMPT": {"en": "Please send a clear photo of your *{label}*.", "ml": None},
    "CLARIFY_ANSWER": {
        "en": "I didn't understand that. Please answer this question: {question}",
        "ml": None,
    },
    "CLARIFY_DOCUMENT": {
        "en": "Please upload your *{label}*, or tell me if you don't have it.",
        "ml": None,
    },
    "DOCUMENT_NOT_AVAILABLE": {
        "en": "The {label} is required for this scheme. If you don't have it, contact the department "
        "responsible for the scheme to ask about accepted alternatives. I don't have verified office contact details.",
        "ml": None,
    },
    "CLARIFY_CONFIRMATION": {
        "en": "Please answer Yes or No, or type the corrected value.",
        "ml": None,
    },
    "SCHEME_SWITCH_CONFIRM": {
        "en": "Switch from {current_scheme} to {target_scheme}? Your applicant details and compatible verified documents will be kept.",
        "ml": None,
    },
    "SCHEME_SWITCHED": {
        "en": "Switched to {scheme_name}. Your applicant details and compatible verified documents are kept. {question}",
        "ml": None,
    },
    "SCHEME_SWITCHED_READY": {
        "en": "Switched to {scheme_name}. Your applicant details and compatible verified documents are kept. "
        "No eligibility decision has been made for this scheme; choose an option below.",
        "ml": None,
    },
    "SCHEME_SWITCH_STAYED": {
        "en": "Okay, staying with {scheme_name}. Your existing progress is unchanged.",
        "ml": None,
    },
    "SCHEME_ALREADY_SELECTED": {
        "en": "You're already working on {scheme_name}. Your existing progress is unchanged.",
        "ml": None,
    },
    "LANGUAGE_MENU": {"en": "Choose a language:", "ml": None},
    "LANGUAGE_CHANGED": {
        "en": "Language set to {language}. I'll use it for the rest of our conversation.",
        "ml": None,
    },
    "LANGUAGE_SWITCH_PROMPT": {
        "en": "To change language, reply English or Malayalam, or choose Language.",
        "ml": None,
    },
    "INELIGIBLE_REMINDER": {
        "en": "The official rules service said you are not eligible for {scheme_name}. Your existing details are unchanged.",
        "ml": None,
    },
    "DOCS_VERIFIED_SUBMIT": {
        "en": "Your documents are verified. Choose Submit application to send them to the department.",
        "ml": None,
    },
    "DOCS_ONLY_COMPLETE": {
        "en": "This checks document readiness only; it does not determine eligibility or submit an application.",
        "ml": None,
    },
    "DOCS_RULES_PASSED": {"en": "The official rules check passed. ", "ml": None},
    "DOCS_ONLY_NOTICE": {
        "en": "This checks document readiness only; it does not determine eligibility.\n",
        "ml": None,
    },
    "ELIGIBILITY_UNAVAILABLE": {
        "en": "The official eligibility check is unavailable. No decision has been made.",
        "ml": None,
    },
    "ELIGIBILITY_UNAVAILABLE_SUBMIT": {
        "en": "The official eligibility check is unavailable. Your application has not been submitted.",
        "ml": None,
    },
    "ELIGIBLE": {"en": "The official rules service says you are eligible.", "ml": None},
    "INELIGIBLE": {"en": "The official rules service says you are not eligible for this scheme.", "ml": None},
    "ELIGIBILITY_UNKNOWN": {
        "en": "The official rules service could not determine eligibility.",
        "ml": None,
    },
    "ELIGIBILITY_REVIEW_GUIDANCE": {
        "en": "This is not an approval or rejection. For an official review, contact the department office "
        "responsible for {scheme_name}. I don't have verified office contact details.",
        "ml": None,
    },
    "SUBMISSION_UNAVAILABLE": {
        "en": "The department submission service is unavailable. Your application has not been submitted.",
        "ml": None,
    },
    "SUBMITTED": {"en": "Your application was submitted. Reference ID: {application_id}.", "ml": None},
    "STATUS_UNAVAILABLE": {
        "en": "The department status service is unavailable. Please try again later.",
        "ml": None,
    },
    "STATUS": {"en": "Your application status is: {status}.", "ml": None},
    "STATUS_REASON": {"en": "Department note: {reason}", "ml": None},
    "ALL_CHECKS_COMPLETE": {"en": "All required checks are complete.", "ml": None},
    "DOCS_COMPLETE_NOT_ELIGIBLE": {
        "en": "Eligibility has not been decided, and no application has been submitted.",
        "ml": None,
    },
    "DETAILS_COLLECTED": {
        "en": "I have collected the requested details. Eligibility has not been checked. "
        "You can request an official eligibility check or check document readiness separately.",
        "ml": None,
    },
    "TEXT_ANSWER_REQUIRED": {
        "en": "Please reply with text so I can record this detail.",
        "ml": None,
    },
    "ELIGIBILITY_READY": {
        "en": "Eligibility has not been checked. You may request a document-readiness check, "
        "but it does not determine eligibility.",
        "ml": None,
    },
    "RETAKE_DOCUMENT": {"en": "Okay. Please retake the document.", "ml": None},
    "ELIGIBILITY_AND_DOCS_READY": {
        "en": "Your documents and official eligibility check are complete. "
        "Choose Submit application to send the application.",
        "ml": None,
    },
    "DOCS_VERIFIED_NOT_SUBMITTED": {
        "en": "Document checks are complete. Eligibility has not been decided, and no application has been submitted.",
        "ml": None,
    },
    "CHOOSE_SCHEME": {"en": "Please choose a scheme to get started:", "ml": None},
}

BUTTON_LABELS = {
    "MERIT": {"en": "Merit Scholarship", "ml": None},
    "GIRL_SUPPORT": {"en": "Girl Child Support", "ml": None},
    "PENSION": {"en": "Senior Pension", "ml": None},
    "CHECK_ELIGIBILITY": {"en": "Check eligibility", "ml": None},
    "CHECK_DOCUMENTS": {"en": "Check documents", "ml": None},
    "SUBMIT": {"en": "Submit application", "ml": None},
    "RETRY": {"en": "Try again", "ml": None},
    "RETRY_SUBMISSION": {"en": "Retry submission", "ml": None},
    "STATUS": {"en": "Check status", "ml": None},
    "YES": {"en": "Yes", "ml": None},
    "NO_RETAKE": {"en": "No, retake", "ml": None},
    "YES_SWITCH": {"en": "Yes, switch", "ml": None},
    "NO_STAY": {"en": "No, stay", "ml": None},
    "LANGUAGE": {"en": "Language", "ml": None},
    "ENGLISH": {"en": "English", "ml": None},
    "MALAYALAM": {"en": "Malayalam", "ml": None},
}

SCHEME_BUTTONS = (
    ("SCH-MERIT", "MERIT"),
    ("SCH-GIRL", "GIRL_SUPPORT"),
    ("SCH-PENSION", "PENSION"),
)


def render_message(code: str, lang: str = "en", **values: str) -> str:
    translations = MESSAGES[code]
    return (translations.get(lang) or translations["en"]).format(**values)


def render_button(button_id: str, label_code: str, lang: str = "en") -> dict[str, str]:
    translations = BUTTON_LABELS[label_code]
    return {"id": button_id, "title": translations.get(lang) or translations["en"]}


def render_buttons(lang: str = "en") -> list[dict[str, str]]:
    return [render_button(button_id, label, lang) for button_id, label in SCHEME_BUTTONS]
