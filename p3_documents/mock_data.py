"""Single source of truth for the mock documents: personas, clean docs, bad variants.
Used by generate_docs.py (images + ground truth) and make_prompts.py (LLM/image prompts)."""

STUDENT = "Anjali S Menon"
SENIOR = "Gopalan Nair"

# degrade = phone-photo effect applied after rendering (None = clean scan, saved as PNG)
BLURRY = dict(tilt=4.0, blur=1.4, shadow=0.35, noise=9, scale=0.5)
UNREADABLE = dict(tilt=-6.0, blur=3.5, shadow=0.5, noise=16, scale=0.3)

_student_id = {"name": STUDENT, "dob": "2007-04-12", "gender": "Female", "id_number_masked": "XXXX XXXX 4821",
               "address": "Kizhakkethil House, Kakkanad, Ernakulam, Kerala 682030"}
_student_income = {"name": STUDENT, "guardian_name": "Suresh Menon", "annual_income": 180000,
                   "issue_date": "2026-09-14", "certificate_number": "IC/ERN/2026/004512",
                   "issuing_authority": "Village Officer, Kakkanad"}
_student_marks = {"name": STUDENT, "dob": "2007-04-12", "exam": "Higher Secondary (Plus Two) Examination",
                  "exam_year": 2025, "percentage": 91.5, "register_number": "HS25-304518",
                  "institution": "Govt. Higher Secondary School, Kakkanad"}
_student_bonafide = {"name": STUDENT, "institution": "Sree Vidya College of Science, Ernakulam",
                     "course": "B.Sc. Computer Science (Year 2)", "academic_year": "2026-27", "issue_date": "2026-10-20"}
_student_bank = {"name": STUDENT, "bank_name": "Malabar Co-operative Bank", "ifsc": "MCBL0001234",
                 "account_number_masked": "XXXXXX7731", "branch": "Kakkanad Branch"}


def _d(file, doc_type, fields, group, ext="png", degrade=None, legibility="good", conf=None, null_truth=False, note=""):
    return dict(file=file, doc_type=doc_type, fields=fields, group=group, ext=ext, degrade=degrade,
                legibility=legibility, conf=conf or {}, null_truth=null_truth, note=note)


DOCS = [
    # ---------------- clean: student (SCH-MERIT / SCH-GIRL) ----------------
    _d("student_aadhaar_id", "aadhaar_id", _student_id, "clean"),
    _d("student_income_cert", "income_certificate", _student_income, "clean"),
    _d("student_marksheet", "marksheet", _student_marks, "clean"),
    _d("student_bonafide", "bonafide_certificate", _student_bonafide, "clean"),
    _d("student_passbook", "bank_passbook", _student_bank, "clean"),
    # ---------------- clean: senior citizen (SCH-PENSION) ----------------
    _d("senior_aadhaar_id", "aadhaar_id",
       {"name": SENIOR, "dob": "1955-08-03", "gender": "Male", "id_number_masked": "XXXX XXXX 9152",
        "address": "Panchajanyam, Vadakkanchery, Palakkad, Kerala 678683"}, "clean"),
    _d("senior_income_cert", "income_certificate",
       {"name": SENIOR, "guardian_name": "Krishnan Nair", "annual_income": 60000, "issue_date": "2026-06-10",
        "certificate_number": "IC/PKD/2026/001873", "issuing_authority": "Village Officer, Vadakkanchery"}, "clean"),
    _d("senior_passbook", "bank_passbook",
       {"name": SENIOR, "bank_name": "Malabar Co-operative Bank", "ifsc": "MCBL0004567",
        "account_number_masked": "XXXXXX2290", "branch": "Vadakkanchery Branch"}, "clean"),
    # ---------------- bad variants (all for the student unless noted) ----------------
    _d("bad_income_cert_expired", "income_certificate", {**_student_income, "issue_date": "2024-03-02"}, "bad",
       note="Issue date is in 2024, so the certificate is expired."),
    _d("bad_income_cert_name_mismatch", "income_certificate", {**_student_income, "name": "Anjali Nair"}, "bad",
       note="Name differs from the ID (different surname)."),
    _d("bad_income_cert_missing_field", "income_certificate", {**_student_income, "annual_income": None}, "bad",
       note="The annual income field is left blank."),
    _d("bad_marksheet_blurry", "marksheet", _student_marks, "bad", ext="jpg", degrade=BLURRY, legibility="poor",
       conf={"percentage": 0.45, "exam_year": 0.72, "exam": 0.8, "name": 0.85},
       note="Phone photo: tilted, shadowed, blurry. Percentage is hard to read."),
    _d("bad_marksheet_name_typo", "marksheet", {**_student_marks, "name": "Anjana S Menon"}, "bad",
       note="Name has a one-letter difference (Anjali vs Anjana), so the bot should ask the citizen to confirm."),
    _d("bad_bonafide_old", "bonafide_certificate", {**_student_bonafide, "issue_date": "2026-02-10"}, "bad",
       note="Issued in February 2026, which is older than the 6 month limit."),
    _d("bad_passbook_unreadable", "bank_passbook", _student_bank, "bad", ext="jpg", degrade=UNREADABLE,
       legibility="unreadable", null_truth=True, note="Phone photo that is too blurry to read at all."),
    # ---------------- Phase 2: messy phone-style photos (tilted, shadowed, low-res) ----------------
    _d("messy_aadhaar_tilted", "aadhaar_id", _student_id, "clean",
       ext="jpg", degrade={"tilt": 6.5, "blur": 0.4, "shadow": 0.35, "noise": 8, "scale": 0.75, "seed": 11},
       legibility="poor", note="Tilted and shadowed phone photo of Aadhaar ID, still readable."),
    _d("messy_income_shadowed", "income_certificate", _student_income, "clean",
       ext="jpg", degrade={"tilt": -2.5, "blur": 0.3, "shadow": 0.55, "noise": 12, "scale": 0.8, "seed": 19},
       legibility="poor", note="Heavily shadowed and noisy phone photo of income certificate."),
    _d("messy_marksheet_lowres", "marksheet", _student_marks, "bad",
       ext="jpg", degrade={"tilt": 3.0, "blur": 1.1, "shadow": 0.25, "noise": 10, "scale": 0.45, "seed": 23},
       legibility="poor", conf={"percentage": 0.52, "exam_year": 0.78, "exam": 0.82, "name": 0.88},
       note="Low-resolution phone photo of marksheet; percentage needs confirmation."),
]
