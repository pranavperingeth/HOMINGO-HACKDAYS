"""Validation rules on top of extraction: wrong doc, unreadable, missing fields, low confidence,
expiry, name / DOB match across documents. Pure code, no LLM."""
import difflib
import re
from datetime import date, timedelta

from config import (DOC_TYPES, FIELD_CONF_MIN, FIELD_LABELS, NAME_CONFIRM, NAME_OK, get_today, render)


def _tokens(s):
    toks = re.findall(r"[a-z]+", s.lower())
    return [t for t in toks if len(t) > 1] or toks          # drop initials ("S")


def name_similarity(a, b):
    """Token-based, order-insensitive, ignores initials. Each token is matched to a distinct token
    on the other side (greedy best pair first) so 'Nair' cannot borrow a match from 'Menon'."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    pairs = sorted(((difflib.SequenceMatcher(None, x, y).ratio(), i, j)
                    for i, x in enumerate(short) for j, y in enumerate(long_)), reverse=True)
    used_i, used_j, scores = set(), set(), []
    for score, i, j in pairs:
        if i not in used_i and j not in used_j:
            used_i.add(i); used_j.add(j); scores.append(score)
    return sum(scores) / len(short)


def fmt_date(iso):
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%B %Y}"


def _inr(n):
    s = str(int(n))
    if len(s) <= 3:
        return s
    head, tail, parts = s[:-3], s[-3:], []
    while len(head) > 2:
        parts.insert(0, head[-2:]); head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def display(field, value):
    if field in ("dob", "issue_date"):
        return fmt_date(value)
    if field == "annual_income":
        return "₹" + _inr(value)
    if field == "percentage":
        return f"{value}%"
    return str(value)


def _validity(days):
    return "1 year" if days == 365 else f"{round(days / 30)} months" if days % 30 == 0 else f"{days} days"


def reference_doc(context, expected_type):
    """The already-verified document used as the identity anchor (ID first, else the first verified doc, else applicant details)."""
    ver = (context or {}).get("verified", {})
    for t in ["aadhaar_id"] + [k for k in ver if k != "aadhaar_id"]:
        if t in ver and t != expected_type and ver[t].get("name"):
            return t, ver[t]
    applicant = (context or {}).get("applicant") or {}
    if applicant.get("name") or applicant.get("dob"):
        return "applicant_details", applicant
    return None, None


def validate(extracted, expected_type, context=None, today=None, lang="en"):
    today = today or get_today()
    spec = DOC_TYPES[expected_type]
    label = spec["label"]
    fields, confirmed = extracted.get("fields", {}), set(extracted.get("confirmed", []))
    issues = []

    def add(code, severity, field=None, **p):
        p.setdefault("label", label)
        issues.append({"code": code, "severity": severity, "field": field, "params": p, "message": render(code, lang, **p)})

    val = lambda f: (fields.get(f) or {}).get("value")
    conf = lambda f: (fields.get(f) or {}).get("confidence", 0.0)
    detected = extracted.get("doc_type", "unknown")

    if extracted.get("legibility") == "unreadable":
        add("UNREADABLE", "error")
    elif detected == "unknown":
        add("NOT_RECOGNISED", "error")
    elif detected != expected_type:
        add("WRONG_DOCUMENT", "error", detected_label=DOC_TYPES[detected]["label"])
    else:
        for f in spec["required"]:
            if val(f) is None:
                add("MISSING_FIELD", "error", f, field_label=FIELD_LABELS[f])
            elif conf(f) < FIELD_CONF_MIN and f not in confirmed:
                add("LOW_CONFIDENCE", "confirm", f, field_label=FIELD_LABELS[f], value_text=display(f, val(f)))

        df = spec["date_field"]
        if df and val(df):
            d = date.fromisoformat(val(df))
            if d > today:
                add("FUTURE_DATE", "error", df, date_text=fmt_date(val(df)))
            elif spec["max_age_days"] and (today - d).days > spec["max_age_days"]:
                earliest = (today - timedelta(days=spec["max_age_days"])).isoformat()
                add("EXPIRED", "error", df, date_text=fmt_date(val(df)), validity=_validity(spec["max_age_days"]),
                    earliest_text=fmt_date(earliest))

        ref_type, ref = reference_doc(context, expected_type)
        if ref and (val("name") or val("dob")):
            ref_label = DOC_TYPES[ref_type]["label"] if ref_type in DOC_TYPES else "application details"
            if ref.get("name") and val("name"):
                sim = name_similarity(val("name"), ref["name"])
                if sim < NAME_CONFIRM:
                    add("NAME_MISMATCH", "error", "name", name=val("name"), ref_name=ref["name"], ref_label=ref_label)
                elif sim < NAME_OK and "name" not in confirmed:
                    add("NAME_CONFIRM", "confirm", "name", name=val("name"), ref_name=ref["name"], ref_label=ref_label)
            if ref.get("dob") and val("dob") and ref["dob"] != val("dob"):
                add("DOB_MISMATCH", "error", "dob", dob_text=fmt_date(val("dob")), ref_dob_text=fmt_date(ref["dob"]), ref_label=ref_label)

    errors = [i for i in issues if i["severity"] == "error"]
    confirms = [i for i in issues if i["severity"] == "confirm"]
    status = "needs_fix" if errors else "needs_confirmation" if confirms else "ok"
    if status == "ok":
        message = render("OK", lang, label=label)
    elif errors:
        message = "\n".join(i["message"] for i in errors)
    else:
        message = "\n".join(i["message"] for i in confirms[:2])      # ask at most 2 things at once
    return {
        "status": status,
        "expected_type": expected_type,
        "detected_type": detected,
        "fields": {f: v["value"] for f, v in fields.items()},
        "confidence": {f: v["confidence"] for f, v in fields.items()},
        "issues": issues,
        "confirm": [{"field": i["field"], "value": val(i["field"]), "question": i["message"]} for i in confirms],
        "retake": any(i["code"] in ("UNREADABLE", "NOT_RECOGNISED") for i in errors),
        "citizen_message": message,
        "today": today.isoformat(),
        "extracted": extracted,            # kept so confirm_field() can re-validate without re-reading the image
    }
