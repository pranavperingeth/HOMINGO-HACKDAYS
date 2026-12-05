"""Shared config for P3 (Documents): document types, scheme checklists (stub), thresholds, citizen messages.

NOTE: SCHEMES here is a stub so P3 can test alone. P4 owns the real scheme checklists:
once P4's checklist exists, replace SCHEMES with an import from P4's module (same shape).
"""
import os
from datetime import date

# Fixed "today" so tests and the demo are repeatable. Override with e.g. TODAY=2026-12-20
REFERENCE_DATE = date(2026, 12, 3)


def get_today() -> date:
    env = os.getenv("TODAY")
    return date.fromisoformat(env) if env else REFERENCE_DATE


# ---------------------------------------------------------------- document types
# "name" is always the person the document is about (holder / student / applicant).
DOC_TYPES = {
    "aadhaar_id": {
        "label": "Aadhaar-style ID",
        "required": ["name", "dob", "id_number_masked"],
        "optional": ["gender", "address"],
        "max_age_days": None,
        "date_field": None,
    },
    "income_certificate": {
        "label": "income certificate",
        "required": ["name", "annual_income", "issue_date", "certificate_number"],
        "optional": ["guardian_name", "issuing_authority"],
        "max_age_days": 365,          # mock rule: valid for 1 year. P4 to confirm per scheme.
        "date_field": "issue_date",
    },
    "marksheet": {
        "label": "marksheet",
        "required": ["name", "exam", "exam_year", "percentage"],
        "optional": ["dob", "register_number", "institution"],
        "max_age_days": None,
        "date_field": None,
    },
    "bonafide_certificate": {
        "label": "bonafide (study) certificate",
        "required": ["name", "institution", "course", "academic_year", "issue_date"],
        "optional": [],
        "max_age_days": 180,          # mock rule: issued within the last 6 months
        "date_field": "issue_date",
    },
    "bank_passbook": {
        "label": "bank passbook (first page)",
        "required": ["name", "bank_name", "ifsc", "account_number_masked"],
        "optional": ["branch"],
        "max_age_days": None,
        "date_field": None,
    },
}

FIELD_LABELS = {
    "name": "name", "dob": "date of birth", "id_number_masked": "ID number", "gender": "gender",
    "address": "address", "annual_income": "annual income", "issue_date": "issue date",
    "certificate_number": "certificate number", "guardian_name": "parent/guardian name",
    "issuing_authority": "issuing authority", "exam": "examination", "exam_year": "exam year",
    "percentage": "percentage", "register_number": "register number", "institution": "institution",
    "course": "course", "academic_year": "academic year", "bank_name": "bank name", "ifsc": "IFSC code",
    "account_number_masked": "account number", "branch": "branch",
}

# ---------------------------------------------------------------- schemes (3 fixed, mock)
SCHEMES = {
    "SCH-MERIT": {
        "name": "Post-Matric Merit Scholarship (mock)",
        "documents": ["aadhaar_id", "income_certificate", "marksheet", "bonafide_certificate", "bank_passbook"],
    },
    "SCH-GIRL": {
        "name": "Girl Child Higher Education Support (mock)",
        "documents": ["aadhaar_id", "income_certificate", "marksheet", "bank_passbook"],
    },
    "SCH-PENSION": {
        "name": "Senior Citizen Social Security Pension (mock)",
        "documents": ["aadhaar_id", "income_certificate", "bank_passbook"],
    },
}

# ---------------------------------------------------------------- thresholds
FIELD_CONF_MIN = 0.70     # required field below this -> ask the citizen to confirm
NAME_OK = 0.92            # name similarity >= this -> same person
NAME_CONFIRM = 0.75       # between NAME_CONFIRM and NAME_OK -> ask "same person?"; below -> mismatch

# ---------------------------------------------------------------- citizen messages
# Structure is {code: {lang: text}}. P2: fill "ml" after native-speaker review; "en" is the fallback.
MESSAGES = {
    "OK": {"en": "Your {label} looks good ✅", "ml": None},
    "SYSTEM_ERROR": {"en": "Sorry, I had trouble checking that document. Please send it again.", "ml": None},
    "DIGILOCKER_CONSENT_PROMPT": {"en": "Would you like to fetch your {doc_label} directly from DigiLocker instead of uploading a photo? Reply Yes to give consent, or send a photo.", "ml": None},
    "DIGILOCKER_FETCHED": {"en": "Fetched your {doc_label} from DigiLocker and verified it.", "ml": None},
    "DIGILOCKER_DECLINED": {"en": "No problem! Please upload a clear photo of your {doc_label} instead.", "ml": None},
    "DIGILOCKER_UNAVAILABLE": {"en": "DigiLocker doesn't have a {doc_label} on file for this profile. Please upload a photo instead.", "ml": None},
    "UNREADABLE": {"en": "I couldn't read your {label}. Please retake the photo in good light, with the whole page flat and visible.", "ml": None},
    "NOT_RECOGNISED": {"en": "I couldn't tell what this document is. I need your {label}. Please send a clear photo of it.", "ml": None},
    "WRONG_DOCUMENT": {"en": "This looks like your {detected_label}, but I need your {label}. Please send the {label}.", "ml": None},
    "MISSING_FIELD": {"en": "I can't find the {field_label} on your {label}. Please send a clearer photo, or the complete page.", "ml": None},
    "LOW_CONFIDENCE": {"en": "I'm not fully sure I read the {field_label} on your {label} correctly. Is it {value_text}? Reply Yes, send the correct value, or retake the photo.", "ml": None},
    "EXPIRED": {"en": "Your {label} is dated {date_text}. It must be issued within the last {validity} (on or after {earliest_text}). Please upload a newer one.", "ml": None},
    "FUTURE_DATE": {"en": "The date on your {label} ({date_text}) is in the future. Please check and send the correct document.", "ml": None},
    "NAME_MISMATCH": {"en": "The name on your {label} ('{name}') doesn't match the name on your {ref_label} ('{ref_name}'). Please send a document with the same name, or a name-correction certificate.", "ml": None},
    "NAME_CONFIRM": {"en": "The name on your {label} reads '{name}', while your {ref_label} says '{ref_name}'. Are these the same person? Reply Yes or No.", "ml": None},
    "DOB_MISMATCH": {"en": "The date of birth on your {label} ({dob_text}) doesn't match your {ref_label} ({ref_dob_text}). Please send the correct document.", "ml": None},
    "SCHEME_MISSING_DOCS": {"en": "For {scheme_name} I still need: {missing_list}.", "ml": None},
    "SCHEME_COMPLETE": {"en": "You've sent everything needed for {scheme_name} ✅", "ml": None},
}


class _Safe(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def render(code: str, lang: str = "en", **params) -> str:
    entry = MESSAGES[code]
    text = entry.get(lang) or entry["en"]
    return text.format_map(_Safe(params))
