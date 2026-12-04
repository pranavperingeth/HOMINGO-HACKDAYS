"""Generate mock documents (PNG/JPG) + ground-truth sidecars (<name>.truth.json) into ./samples.

Run:  python generate_docs.py
The truth files double as the stub extractor (DOCS_EXTRACTOR=mock) so P2 can build without an API key.
"""
import json
import sys
import textwrap
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from config import DOC_TYPES
from mock_data import DOCS

OUT = Path(__file__).parent / "samples"
W, H = 1000, 1300
MARGIN = 70
VALUE_X = 390

# title, issuer line, header colour, [(label, field, format)]
LAYOUTS = {
    "aadhaar_id": ("AADHAAR-STYLE IDENTITY CARD", "GOVERNMENT OF INDIA (MOCK)", (176, 62, 38),
                   [("Name", "name", "text"), ("Date of Birth", "dob", "date"), ("Gender", "gender", "text"),
                    ("ID Number", "id_number_masked", "text"), ("Address", "address", "text")]),
    "income_certificate": ("INCOME CERTIFICATE", "GOVERNMENT OF KERALA - REVENUE DEPARTMENT (MOCK)", (30, 90, 70),
                           [("Certificate No.", "certificate_number", "text"), ("Name", "name", "text"),
                            ("Son/Daughter of", "guardian_name", "text"), ("Annual Family Income", "annual_income", "inr"),
                            ("Date of Issue", "issue_date", "date"), ("Issued By", "issuing_authority", "text")]),
    "marksheet": ("STATEMENT OF MARKS", "BOARD OF HIGHER SECONDARY EDUCATION, KERALA (MOCK)", (40, 60, 120),
                  [("Register No.", "register_number", "text"), ("Name of Candidate", "name", "text"),
                   ("Date of Birth", "dob", "date"), ("Examination", "exam", "text"), ("Year of Exam", "exam_year", "text"),
                   ("School", "institution", "text"), ("Total Percentage", "percentage", "pct")]),
    "bonafide_certificate": ("BONAFIDE CERTIFICATE", "SREE VIDYA COLLEGE OF SCIENCE, ERNAKULAM (MOCK)", (110, 50, 100),
                             [("Name of Student", "name", "text"), ("Institution", "institution", "text"),
                              ("Course", "course", "text"), ("Academic Year", "academic_year", "text"),
                              ("Date of Issue", "issue_date", "date")]),
    "bank_passbook": ("SAVINGS ACCOUNT PASSBOOK", "MALABAR CO-OPERATIVE BANK (MOCK)", (130, 90, 20),
                      [("Account Holder", "name", "text"), ("Bank", "bank_name", "text"), ("Branch", "branch", "text"),
                       ("IFSC", "ifsc", "text"), ("Account No.", "account_number_masked", "text")]),
}


def _font(size, bold=False):
    names = ["DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"] if bold else ["DejaVuSans.ttf", "LiberationSans-Regular.ttf"]
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def inr(n):
    s = str(int(n))
    if len(s) <= 3:
        return s
    head, tail, parts = s[:-3], s[-3:], []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def fmt_value(value, kind):
    if value is None:
        return "........................"      # blank line = field left empty
    if kind == "date":
        y, m, d = str(value).split("-")
        return f"{d}/{m}/{y}"                  # Indian documents print DD/MM/YYYY
    if kind == "inr":
        return f"Rs. {inr(value)}/-"
    if kind == "pct":
        return f"{value}%"
    return str(value)


def render(spec) -> Image.Image:
    title, issuer, colour, rows = LAYOUTS[spec["doc_type"]]
    img = Image.new("RGB", (W, H), (252, 251, 247))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 150], fill=colour)
    d.text((W / 2, 62), issuer, font=_font(26, True), fill="white", anchor="mm")
    d.text((W / 2, 108), f"Ref: MOCK/{spec['file'][:14].upper()}", font=_font(20), fill=(235, 235, 235), anchor="mm")
    d.text((W / 2, 215), title, font=_font(38, True), fill=(20, 20, 20), anchor="mm")
    d.line([MARGIN + 150, 248, W - MARGIN - 150, 248], fill=(20, 20, 20), width=3)
    d.text((W / 2, 285), "This is to certify that the details below are recorded as follows.",
           font=_font(20), fill=(90, 90, 90), anchor="mm")
    y = 340
    for label, key, kind in rows:
        value = spec["fields"].get(key)
        if value is None and key not in spec["fields"] and key not in ("annual_income",):
            continue                           # optional field not defined for this doc
        d.text((MARGIN, y), label, font=_font(22), fill=(90, 90, 90))
        lines = textwrap.wrap(fmt_value(value, kind), 36) or [""]
        for line in lines:
            d.text((VALUE_X, y), line, font=_font(26, True), fill=(15, 15, 15))
            y += 38
        y += 22
        d.line([MARGIN, y - 12, W - MARGIN, y - 12], fill=(220, 218, 210), width=1)
    # seal + signature
    sy = max(y + 90, 930)
    d.ellipse([W - 270, sy - 70, W - 130, sy + 70], outline=colour, width=5)
    d.text((W - 200, sy), "SEAL", font=_font(26, True), fill=colour, anchor="mm")
    d.line([MARGIN, sy + 40, MARGIN + 300, sy + 40], fill=(30, 30, 30), width=2)
    d.text((MARGIN, sy + 55), "Authorised Signatory", font=_font(20), fill=(90, 90, 90))
    d.rectangle([0, H - 70, W, H], fill=(235, 232, 225))
    d.text((W / 2, H - 35), "MOCK DOCUMENT - HACKATHON DEMO ONLY - NOT VALID", font=_font(21, True), fill=(120, 40, 40), anchor="mm")
    return img


def phone_photo(img, tilt=0.0, blur=0.0, shadow=0.0, noise=0.0, scale=1.0, seed=7):
    """Make a clean render look like a WhatsApp phone photo (also useful for Phase 2 stress tests)."""
    rng = np.random.default_rng(seed)
    desk, pad = (92, 78, 64), 120
    bg = Image.new("RGB", (img.width + 2 * pad, img.height + 2 * pad), desk)
    bg.paste(img, (pad, pad))
    if tilt:
        bg = bg.rotate(tilt, resample=Image.BICUBIC, expand=True, fillcolor=desk)
    arr = np.asarray(bg).astype(np.float32)
    if shadow:
        arr *= np.linspace(1.0, 1.0 - shadow, arr.shape[1])[None, :, None]
    if noise:
        arr += rng.normal(0, noise, arr.shape)
    bg = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if scale != 1.0:
        bg = bg.resize((int(bg.width * scale), int(bg.height * scale)), Image.BILINEAR)
    if blur:
        bg = bg.filter(ImageFilter.GaussianBlur(blur))
    return bg


def build_truth(spec):
    t = DOC_TYPES[spec["doc_type"]]
    fields = {}
    for f in t["required"] + t["optional"]:
        v = None if spec["null_truth"] else spec["fields"].get(f)
        c = 0.0 if v is None else spec["conf"].get(f, 0.97)
        fields[f] = {"value": v, "confidence": c}
    return {"doc_type": spec["doc_type"], "legibility": spec["legibility"], "fields": fields}


def main():
    OUT.mkdir(exist_ok=True)
    for spec in DOCS:
        img = render(spec)
        if spec["degrade"]:
            img = phone_photo(img, **spec["degrade"])
        path = OUT / f"{spec['file']}.{spec['ext']}"
        if spec["ext"] == "jpg":
            img.save(path, quality=62)
        else:
            img.save(path)
        (OUT / f"{spec['file']}.truth.json").write_text(json.dumps(build_truth(spec), indent=2, ensure_ascii=False))
        print("wrote", path.name)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--degrade":      # python generate_docs.py --degrade in.png out.jpg
        phone_photo(Image.open(sys.argv[2]).convert("RGB"), tilt=3, blur=1.2, shadow=0.3, noise=8, scale=0.6).save(sys.argv[3], quality=65)
    else:
        main()
