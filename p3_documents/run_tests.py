"""Test set for P3 Phase 1.  python run_tests.py          (offline, mock extractor: tests validation logic)
                              python run_tests.py --live   (real LLM extraction (OpenRouter) on clean docs: field accuracy)"""
import json
import os
import sys
from pathlib import Path

LIVE = "--live" in sys.argv
os.environ["DOCS_EXTRACTOR"] = "llm" if LIVE else "mock"

from api import add_to_context, check_scheme_documents, confirm_field, validate_document   # noqa: E402
from config import REFERENCE_DATE                                                           # noqa: E402

S = Path(__file__).parent / "samples"
f = lambda name: str(next(S.glob(name + ".[pj][np]*g")))
TODAY = REFERENCE_DATE


def ctx_from(*pairs):
    c = {}
    for name, dtype in pairs:
        add_to_context(c, validate_document(f(name), dtype, context=c, today=TODAY))
    return c


STUDENT_ID = [("student_aadhaar_id", "aadhaar_id")]
SENIOR_ID = [("senior_aadhaar_id", "aadhaar_id")]

# (file, expected_type, context_pairs, expected_status, expected_issue_codes)
CASES = [
    ("student_aadhaar_id", "aadhaar_id", [], "ok", []),
    ("student_income_cert", "income_certificate", STUDENT_ID, "ok", []),
    ("student_marksheet", "marksheet", STUDENT_ID, "ok", []),
    ("student_bonafide", "bonafide_certificate", STUDENT_ID, "ok", []),
    ("student_passbook", "bank_passbook", STUDENT_ID, "ok", []),
    ("senior_aadhaar_id", "aadhaar_id", [], "ok", []),
    ("senior_income_cert", "income_certificate", SENIOR_ID, "ok", []),
    ("senior_passbook", "bank_passbook", SENIOR_ID, "ok", []),
    ("bad_income_cert_expired", "income_certificate", STUDENT_ID, "needs_fix", ["EXPIRED"]),
    ("bad_income_cert_name_mismatch", "income_certificate", STUDENT_ID, "needs_fix", ["NAME_MISMATCH"]),
    ("bad_income_cert_missing_field", "income_certificate", STUDENT_ID, "needs_fix", ["MISSING_FIELD"]),
    ("bad_marksheet_blurry", "marksheet", STUDENT_ID, "needs_confirmation", ["LOW_CONFIDENCE"]),
    ("bad_marksheet_name_typo", "marksheet", STUDENT_ID, "needs_confirmation", ["NAME_CONFIRM"]),
    ("bad_bonafide_old", "bonafide_certificate", STUDENT_ID, "needs_fix", ["EXPIRED"]),
    ("bad_passbook_unreadable", "bank_passbook", STUDENT_ID, "needs_fix", ["UNREADABLE"]),
    ("student_marksheet", "income_certificate", STUDENT_ID, "needs_fix", ["WRONG_DOCUMENT"]),   # wrong document uploaded
    ("senior_income_cert", "income_certificate", STUDENT_ID, "needs_fix", ["NAME_MISMATCH"]),    # someone else's document
]


def main():
    passed = 0
    for name, dtype, ctx_pairs, status, codes in CASES:
        r = validate_document(f(name), dtype, context=ctx_from(*ctx_pairs), today=TODAY)
        got = sorted(i["code"] for i in r["issues"])
        ok = r["status"] == status and got == sorted(codes)
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:34s} as {dtype:21s} -> {r['status']:19s} {got}")
        if not ok:
            print(f"      expected {status} {codes}")
        if r["status"] != "ok":
            print(f"      bot says: {r['citizen_message'].splitlines()[0]}")

    # confirmation flow: citizen says "Yes, same person" to the typo'd name -> ok
    ctx = ctx_from(*STUDENT_ID)
    r = validate_document(f("bad_marksheet_name_typo"), "marksheet", context=ctx, today=TODAY)
    r2 = confirm_field(r, "name", context=ctx)
    ok = r2["status"] == "ok"
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  confirm flow: name typo + Yes -> {r2['status']}")

    # scheme checklist
    ctx = ctx_from(*STUDENT_ID, ("student_income_cert", "income_certificate"))
    chk = check_scheme_documents("SCH-MERIT", ctx)
    ok = chk["missing"] == ["marksheet", "bonafide_certificate", "bank_passbook"] and not chk["complete"]
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  scheme checklist: {chk['citizen_message']}")

    # Phase 2: messy phone-style photos + preprocessing + DigiLocker consent flow
    from extract import preprocess_image
    from api import request_digilocker_consent, submit_digilocker_consent

    messy_cases = [
        ("messy_aadhaar_tilted", "aadhaar_id", "ok", []),
        ("messy_income_shadowed", "income_certificate", "ok", []),
        ("messy_marksheet_lowres", "marksheet", "needs_confirmation", ["LOW_CONFIDENCE"]),
    ]
    for stem, exp_type, exp_status, exp_codes in messy_cases:
        res = validate_document(str(S / f"{stem}.jpg"), exp_type, context=ctx, today=TODAY)
        codes = [i["code"] for i in res["issues"]]
        ok = res["status"] == exp_status and all(c in codes for c in exp_codes)
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'}  {stem:30s} as {exp_type:20s} -> {res['status']:18s} {codes}")

    _, jpeg_bytes = preprocess_image(str(S / "messy_marksheet_lowres.jpg"))
    ok = len(jpeg_bytes) > 0
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  preprocess_image on low-res phone photo ({len(jpeg_bytes)} bytes)")

    dl_prompt = request_digilocker_consent("income_certificate")
    dl_ok = submit_digilocker_consent("income_certificate", True, scheme_id="SCH-MERIT", context=ctx, today=TODAY)
    dl_declined = submit_digilocker_consent("income_certificate", False, today=TODAY)
    dl_unavail = submit_digilocker_consent("marksheet", True, persona="senior", today=TODAY)
    ok = (
        dl_prompt["status"] == "needs_consent"
        and dl_ok["status"] == "ok" and dl_ok.get("source") == "digilocker"
        and dl_declined["status"] == "needs_fix" and dl_declined["issues"][0]["code"] == "DIGILOCKER_DECLINED"
        and dl_unavail["status"] == "needs_fix" and dl_unavail["issues"][0]["code"] == "DIGILOCKER_UNAVAILABLE"
    )
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  digilocker consent flow (prompt, fetch, decline, unavailable)")

    total = len(CASES) + 2 + len(messy_cases) + 2
    print(f"\n{passed}/{total} passed")

    if LIVE:
        hit = tot = 0
        for p in sorted(S.glob("*.truth.json")):
            if p.name.startswith("bad_"):
                continue
            truth = json.loads(p.read_text())
            img = next(S.glob(p.name.replace(".truth.json", ".[pj][np]*g")))
            ex = validate_document(str(img), truth["doc_type"], today=TODAY)["fields"]
            for k, v in truth["fields"].items():
                if v["value"] is None:
                    continue
                tot += 1
                hit += str(ex.get(k)).casefold() == str(v["value"]).casefold()
        print(f"live field accuracy on clean docs: {hit}/{tot} = {hit / tot:.1%}")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
