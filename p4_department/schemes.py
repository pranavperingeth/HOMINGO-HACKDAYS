"""Official scheme checklists and structured eligibility rules owned by P4."""
from datetime import date
import os
from typing import Any

# Aligned with p3_documents/config.py for deterministic demo & test dates
REFERENCE_DATE = date(2026, 12, 3)


def get_today() -> date:
    env = os.getenv("TODAY")
    return date.fromisoformat(env) if env else REFERENCE_DATE


SCHEMES: dict[str, dict[str, Any]] = {
    "SCH-MERIT": {
        "scheme_id": "SCH-MERIT",
        "name": "Post-Matric Merit Scholarship",
        "department": "Department of Collegiate & Technical Education",
        "documents": [
            "aadhaar_id",
            "income_certificate",
            "marksheet",
            "bonafide_certificate",
            "bank_passbook",
        ],
        "rules": {
            "allowed_states": ["kerala", "kl"],
            "age_min": 17,
            "age_max": 25,
            "age_borderline_min": 16,
            "age_borderline_max": 26,
            "income_max": 250000,
            "income_borderline_max": 275000,
            "marks_min": 75.0,
            "marks_borderline_min": 72.0,
            "gender_required": None,
        },
    },
    "SCH-GIRL": {
        "scheme_id": "SCH-GIRL",
        "name": "Girl Child Higher Education Support",
        "department": "Department of Women & Child Development",
        "documents": [
            "aadhaar_id",
            "income_certificate",
            "marksheet",
            "bank_passbook",
        ],
        "rules": {
            "allowed_states": ["kerala", "kl"],
            "age_min": 17,
            "age_max": 25,
            "age_borderline_min": 16,
            "age_borderline_max": 26,
            "income_max": 300000,
            "income_borderline_max": 330000,
            "marks_min": 60.0,
            "marks_borderline_min": 57.0,
            # Enforced when gender is provided; otherwise verified at Aadhaar ID check
            "gender_required": "female",
        },
    },
    "SCH-PENSION": {
        "scheme_id": "SCH-PENSION",
        "name": "Senior Citizen Social Security Pension",
        "department": "Department of Social Justice",
        "documents": [
            "aadhaar_id",
            "income_certificate",
            "bank_passbook",
        ],
        "rules": {
            "allowed_states": ["kerala", "kl"],
            "age_min": 60,
            "age_max": None,
            "age_borderline_min": 58,
            "age_borderline_max": None,
            "income_max": 100000,
            "income_borderline_max": 110000,
            "marks_min": None,
            "marks_borderline_min": None,
            "gender_required": None,
        },
    },
}

VALID_STATUSES = ("submitted", "under_review", "query_raised", "approved", "rejected")

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "submitted": {"under_review", "query_raised", "approved", "rejected"},
    "under_review": {"query_raised", "approved", "rejected", "under_review"},
    "query_raised": {"under_review", "approved", "rejected"},
    "approved": set(),
    "rejected": set(),
}
