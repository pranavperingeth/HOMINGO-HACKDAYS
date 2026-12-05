"""Pure deterministic rule engine for government scheme eligibility (no LLM)."""
from datetime import date, datetime
import re
from typing import Any

from p4_department.schemes import SCHEMES, get_today


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if value is None:
        return None
    s = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def compute_age(dob_or_age: Any, today: date | None = None) -> int | None:
    """Compute completed years of age from DOB or accept explicit integer age."""
    if dob_or_age is None:
        return None
    if isinstance(dob_or_age, int) and not isinstance(dob_or_age, bool):
        return dob_or_age
    if isinstance(dob_or_age, str) and dob_or_age.strip().isdigit():
        return int(dob_or_age.strip())
    dob = _parse_date(dob_or_age)
    if dob is None:
        return None
    ref = today or get_today()
    return ref.year - dob.year - ((ref.month, ref.day) < (dob.month, dob.day))


def _parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    cleaned = re.sub(r"(?i)rs\.?|₹|[,\s]", "", str(value))
    if cleaned.isdigit():
        return int(cleaned)
    m = re.search(r"\d+", cleaned)
    return int(m.group()) if m else None


def _parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = str(value).replace("%", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _rule_entry(rule_id: str, field: str, status: str, reason: str) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "field": field,
        "status": status,  # "pass" | "fail" | "discretion"
        "passed": True if status == "pass" else (False if status == "fail" else None),
        "discretion_needed": status == "discretion",
        "reason": reason,
    }


def _check_state(rules: dict[str, Any], details: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    raw_state = details.get("state")
    if raw_state is None or not str(raw_state).strip():
        return None, "state"
    norm = re.sub(r"[^a-z]", " ", str(raw_state).lower()).strip()
    tokens = norm.split()
    allowed = set(rules["allowed_states"])
    if norm in allowed or any(t in allowed for t in tokens):
        return _rule_entry("STATE_DOMICILE", "state", "pass", f"Resident of {str(raw_state).strip()} meets Kerala domicile rule."), None
    return _rule_entry("STATE_DOMICILE", "state", "fail", f"Scheme requires Kerala domicile (got '{raw_state}')."), None


def _check_age(rules: dict[str, Any], details: dict[str, Any], today: date) -> tuple[dict[str, Any] | None, str | None]:
    age = compute_age(details.get("age") if details.get("age") is not None else details.get("dob"), today=today)
    if age is None:
        return None, "dob"

    amin, amax = rules["age_min"], rules["age_max"]
    bmin, bmax = rules["age_borderline_min"], rules["age_borderline_max"]

    if (amin is None or age >= amin) and (amax is None or age <= amax):
        bounds = f"{amin}–{amax}" if amax is not None else f"{amin}+"
        return _rule_entry("AGE_ELIGIBILITY", "age", "pass", f"Age {age} is within the eligible range ({bounds} years)."), None

    if (bmin is not None and bmin <= age < (amin or 0)) or (bmax is not None and (amax or 999) < age <= bmax):
        return _rule_entry(
            "AGE_ELIGIBILITY",
            "age",
            "discretion",
            f"Age {age} is borderline for the required threshold ({amin}{f'–{amax}' if amax else '+'} years); officer discretion needed.",
        ), None

    bounds = f"{amin}–{amax}" if amax is not None else f"{amin}+"
    return _rule_entry("AGE_ELIGIBILITY", "age", "fail", f"Age {age} does not meet the {bounds} years requirement."), None


def _check_income(rules: dict[str, Any], details: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    income = _parse_int(details.get("annual_income"))
    if income is None:
        return None, "annual_income"
    if income < 0:
        return _rule_entry("INCOME_LIMIT", "annual_income", "fail", "Annual income cannot be negative."), None

    imax = rules["income_max"]
    bmax = rules["income_borderline_max"]
    if income <= imax:
        return _rule_entry("INCOME_LIMIT", "annual_income", "pass", f"Annual income ₹{income:,} is within limit ₹{imax:,}."), None
    if bmax is not None and income <= bmax:
        return _rule_entry(
            "INCOME_LIMIT",
            "annual_income",
            "discretion",
            f"Borderline income: ₹{income:,} slightly exceeds the ₹{imax:,} limit (within ₹{bmax:,} review band); requires officer discretion.",
        ), None
    return _rule_entry("INCOME_LIMIT", "annual_income", "fail", f"Annual income ₹{income:,} exceeds the ₹{imax:,} limit."), None


def _check_marks(rules: dict[str, Any], details: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    mmin = rules["marks_min"]
    if mmin is None:
        return None, None
    marks = _parse_float(details.get("marks_percentage"))
    if marks is None:
        return None, "marks_percentage"

    bmin = rules["marks_borderline_min"]
    if marks >= mmin:
        return _rule_entry("MIN_MARKS", "marks_percentage", "pass", f"Marks {marks:.1f}% meet the {mmin:.1f}% minimum."), None
    if bmin is not None and marks >= bmin:
        return _rule_entry(
            "MIN_MARKS",
            "marks_percentage",
            "discretion",
            f"Borderline marks: {marks:.1f}% is just below {mmin:.1f}% (within {bmin:.1f}% review band); requires officer discretion.",
        ), None
    return _rule_entry("MIN_MARKS", "marks_percentage", "fail", f"Marks {marks:.1f}% are below the {mmin:.1f}% minimum."), None


def _check_gender(rules: dict[str, Any], details: dict[str, Any]) -> dict[str, Any] | None:
    req = rules.get("gender_required")
    if not req:
        return None
    raw = details.get("gender")
    if raw is None or not str(raw).strip():
        # P2 intake does not ask gender upfront; Aadhaar verification confirms it later
        return None
    norm = str(raw).strip().lower()
    if norm in ("f", "female", "woman", "girl"):
        return _rule_entry("GENDER_ELIGIBILITY", "gender", "pass", "Applicant gender satisfies female-only scheme rule.")
    return _rule_entry("GENDER_ELIGIBILITY", "gender", "fail", f"Scheme is restricted to female applicants (got '{raw}').")


def evaluate_scheme(
    scheme_id: str,
    applicant_details: dict[str, Any],
    *,
    today: date | None = None,
    include_other_schemes: bool = True,
) -> dict[str, Any]:
    """Evaluate a citizen's applicant_details against a scheme's deterministic rules."""
    if scheme_id not in SCHEMES:
        raise ValueError(f"Unknown scheme_id {scheme_id!r}; expected one of {list(SCHEMES)}")

    ref_today = today or get_today()
    scheme = SCHEMES[scheme_id]
    rules = scheme["rules"]
    details = applicant_details or {}

    rule_results: list[dict[str, Any]] = []
    missing_fields: list[str] = []

    for fn in (
        lambda: _check_state(rules, details),
        lambda: _check_age(rules, details, ref_today),
        lambda: _check_income(rules, details),
        lambda: _check_marks(rules, details),
    ):
        res, missing = fn()
        if missing:
            missing_fields.append(missing)
        elif res is not None:
            rule_results.append(res)

    gender_res = _check_gender(rules, details)
    if gender_res is not None:
        rule_results.append(gender_res)

    if details.get("special_circumstance") or details.get("discretion_note"):
        note = str(details.get("discretion_note") or details.get("special_circumstance"))
        rule_results.append(
            _rule_entry("SPECIAL_DISCRETION", "special_circumstance", "discretion", f"Special circumstance noted for officer review: {note}")
        )

    failed = [r for r in rule_results if r["status"] == "fail"]
    discretion = [r for r in rule_results if r["status"] == "discretion"]

    if failed:
        eligible: bool | None = False
        reasons = [r["reason"] for r in failed]
    elif discretion or missing_fields:
        eligible = None
        reasons = [r["reason"] for r in discretion]
        if missing_fields:
            reasons.append(f"Missing required eligibility details: {', '.join(missing_fields)}.")
    else:
        eligible = True
        reasons = [r["reason"] for r in rule_results]

    other_eligible: list[str] = []
    if include_other_schemes:
        for other_id in SCHEMES:
            if other_id == scheme_id:
                continue
            other_res = evaluate_scheme(other_id, details, today=ref_today, include_other_schemes=False)
            if other_res["eligible"] is True:
                other_eligible.append(other_id)

    return {
        "scheme_id": scheme_id,
        "scheme_name": scheme["name"],
        "eligible": eligible,
        "reasons": reasons,
        "rule_results": rule_results,
        "discretion_needed": bool(discretion),
        "missing_fields": missing_fields,
        "other_eligible_schemes": other_eligible,
        "checklist": list(scheme["documents"]),
    }


def check_all_schemes(
    applicant_details: dict[str, Any],
    *,
    exclude_scheme_id: str | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Evaluate all schemes to answer 'which other schemes could I qualify for?'."""
    ref_today = today or get_today()
    results: dict[str, dict[str, Any]] = {}
    eligible_schemes: list[str] = []
    review_schemes: list[str] = []
    ineligible_schemes: list[str] = []

    for sid in SCHEMES:
        if sid == exclude_scheme_id:
            continue
        res = evaluate_scheme(sid, applicant_details, today=ref_today, include_other_schemes=False)
        results[sid] = res
        if res["eligible"] is True:
            eligible_schemes.append(sid)
        elif res["eligible"] is None:
            review_schemes.append(sid)
        else:
            ineligible_schemes.append(sid)

    return {
        "eligible_schemes": eligible_schemes,
        "review_schemes": review_schemes,
        "ineligible_schemes": ineligible_schemes,
        "results": results,
    }
