"""The functions P2's agent calls. Everything in/out is plain JSON-serialisable (store `context` per phone number).

context = {"verified": {"<doc_type>": {<flat field values>}}}   # only documents with status "ok" are added
"""
import copy
import logging
from datetime import date

from config import DOC_TYPES, SCHEMES, get_today, render
from extract import coerce_field, extract_document
from validate import validate

log = logging.getLogger("p3.documents")


def required_documents(scheme_id):
    return [{"doc_type": t, "label": DOC_TYPES[t]["label"]} for t in SCHEMES[scheme_id]["documents"]]


def add_to_context(context, result):
    """Call after a document comes back status == "ok". Mutates and returns context."""
    if result["status"] == "ok":
        context.setdefault("verified", {})[result["expected_type"]] = {k: v for k, v in result["fields"].items() if v is not None}
    return context


def check_scheme_documents(scheme_id, context, lang="en"):
    scheme = SCHEMES[scheme_id]
    have = set((context or {}).get("verified", {}))
    missing = [t for t in scheme["documents"] if t not in have]
    msg = (render("SCHEME_COMPLETE", lang, scheme_name=scheme["name"]) if not missing else
           render("SCHEME_MISSING_DOCS", lang, scheme_name=scheme["name"],
                  missing_list=", ".join(DOC_TYPES[t]["label"] for t in missing)))
    return {"complete": not missing, "have": [t for t in scheme["documents"] if t in have],
            "missing": missing, "citizen_message": msg}


def _finish(result, scheme_id, context, lang):
    result["scheme_id"] = scheme_id
    if scheme_id and result["status"] == "ok":
        ctx = add_to_context(copy.deepcopy(context or {}), result)
        result["documents_still_needed"] = check_scheme_documents(scheme_id, ctx, lang)["missing"]
    return result


def validate_document(image_path, expected_type, scheme_id=None, context=None, lang="en", today=None):
    """THE tool for P2. One call: read the photo, validate it, return a citizen-ready answer.

    status: "ok" | "needs_fix" (ask for a new upload) | "needs_confirmation" (ask Yes/No, then confirm_field)
    Send result["citizen_message"] to the citizen. If status == "ok": context = add_to_context(context, result).
    """
    if expected_type not in DOC_TYPES:
        raise ValueError(f"unknown document type {expected_type!r}; use one of {list(DOC_TYPES)}")
    today = today or get_today()
    try:
        extracted = extract_document(image_path)
    except Exception:
        log.exception("extraction failed for %s", image_path)
        extracted = {"doc_type": "unknown", "legibility": "unreadable", "fields": {}, "confirmed": []}
        result = validate(extracted, expected_type, context, today, lang)
        result["issues"][0]["code"] = "SYSTEM_ERROR"
        result["issues"][0]["message"] = result["citizen_message"] = render("SYSTEM_ERROR", lang)
        return _finish(result, scheme_id, context, lang)
    return _finish(validate(extracted, expected_type, context, today, lang), scheme_id, context, lang)


def confirm_field(result, field, context=None, corrected_value=None, lang="en"):
    """Citizen answered a confirmation question. Yes -> corrected_value=None; or pass the value they typed."""
    ext = copy.deepcopy(result["extracted"])
    if field not in ext["fields"]:
        raise ValueError(f"{field!r} is not a field of {result['expected_type']}")
    if corrected_value is not None:
        ext["fields"][field] = {"value": coerce_field(field, corrected_value), "confidence": 1.0}
    else:
        ext["fields"][field]["confidence"] = 1.0
    ext.setdefault("confirmed", []).append(field)
    today = date.fromisoformat(result["today"]) if result.get("today") else get_today()
    out = validate(ext, result["expected_type"], context, today, lang)
    return _finish(out, result.get("scheme_id"), context, lang)
