<div align="center">

# WhatsApp Citizen Scheme Bot

**An end-to-end citizen-facing WhatsApp assistant for government scheme eligibility checks, document verification, submission, proactive status updates, and an officer pre-check dashboard.**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000?style=for-the-badge&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?style=for-the-badge&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Google Gemini](https://img.shields.io/badge/Google%20Gemini-3.5%20Flash%20Lite-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white)](https://ai.google.dev/)
[![WhatsApp](https://img.shields.io/badge/WhatsApp-Multi--Provider-25D366?style=for-the-badge&logo=whatsapp&logoColor=white)](https://business.whatsapp.com/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)

</div>

---

## Services & Stack

| Layer | Technologies & Services | Role |
|---|---|---|
| **P1 · Bot Core** | ![WhatsApp](https://img.shields.io/badge/WhatsApp-25D366?style=flat-square&logo=whatsapp&logoColor=white) ![Twilio](https://img.shields.io/badge/Twilio-F22F46?style=flat-square&logo=twilio&logoColor=white) ![Meta](https://img.shields.io/badge/Meta%20Cloud%20API-0467DF?style=flat-square&logo=meta&logoColor=white) ![Docker](https://img.shields.io/badge/WAHA%20%2F%20Evolution%20API-2496ED?style=flat-square&logo=docker&logoColor=white) ![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white) | WhatsApp webhooks (`/webhook/mock`, `waha`, `evolution`, `twilio`, `meta`), `/chat` web simulator, E.164 session state, media storage, retries, deduplication, inactivity reminders, proactive status alerts |
| **P2 · Conversation AI** | ![Google Gemini](https://img.shields.io/badge/Gemini%20NLU%20%26%20Malayalam-8E75B2?style=flat-square&logo=googlegemini&logoColor=white) ![Flask](https://img.shields.io/badge/Flask-000000?style=flat-square&logo=flask&logoColor=white) | Natural English/Malayalam understanding, multi-field intake extraction, Q&A, scheme switching, exception handling, universal status lookup — never decides eligibility directly |
| **P3 · Documents** | ![Google Gemini](https://img.shields.io/badge/Gemini%20Vision-8E75B2?style=flat-square&logo=googlegemini&logoColor=white) ![OpenRouter](https://img.shields.io/badge/OpenRouter-6466F1?style=flat-square&logo=openai&logoColor=white) ![Pillow](https://img.shields.io/badge/Pillow%20%2B%20Tesseract-3776AB?style=flat-square&logo=python&logoColor=white) | Phone-photo preprocessing, OCR + Vision field extraction with confidence scores, expiry & required-field checks, cross-document & applicant identity matching, DigiLocker mock consent |
| **P4 · Rules & Department** | ![Python](https://img.shields.io/badge/Deterministic%20Rule%20Engine-3776AB?style=flat-square&logo=python&logoColor=white) ![SQLite](https://img.shields.io/badge/Audit%20Trail%20DB-003B57?style=flat-square&logo=sqlite&logoColor=white) ![Flask](https://img.shields.io/badge/Officer%20Dashboard-000000?style=flat-square&logo=flask&logoColor=white) | Pure-Python scheme rules (borderline discretion + multi-scheme recommendations), submissions DB, status transitions, traceable audit trail, read-only Department UI, P1 webhook triggers |

---

## Architecture

```mermaid
flowchart LR
    Citizen["Citizen (WhatsApp / /chat Simulator)"] <--> P1["P1: Bot Core (:5001)<br/>Providers · Sessions · Dedup · Media"]
    P1 <--> P2["P2: Conversation AI<br/>Gemini NLU/ML + State Machine"]
    P2 --> P3["P3: Documents<br/>Gemini Vision / OpenRouter + Validation"]
    P2 --> P4["P4: Rules & Department (:5004)<br/>Rule Engine · Submissions · Audit Log"]
    P4 -- "POST /events/status-update" --> P1
    Officer["Officer (Read-Only View / CLI)"] --> P4
```

---

## Locked Schemes

| ID | Scheme | Eligibility Criteria (Kerala) | Required Documents |
|---|---|---|---|
| `SCH-MERIT` | Post-Matric Merit Scholarship | Age `17–25`, Income `<= ₹2,50,000` (review up to `₹2,75,000`), Marks `>= 75%` (review `>= 72%`) | Aadhaar ID, Income Certificate, Marksheet, Bonafide Certificate, Bank Passbook |
| `SCH-GIRL` | Girl Child Higher Education Support | Female, Age `17–25`, Income `<= ₹3,00,000` (review up to `₹3,30,000`), Marks `>= 60%` (review `>= 57%`) | Aadhaar ID, Income Certificate, Marksheet, Bank Passbook |
| `SCH-PENSION` | Senior Citizen Social Security Pension | Age `>= 60` (review `58–59`), Income `<= ₹1,00,000` (review up to `₹1,10,000`) | Aadhaar ID, Income Certificate, Bank Passbook |

---

## Quickstart (Full Stack with Local Simulator)

### 1. Install Dependencies
```bash
pip install -r p1_bot_core/requirements.txt
pip install -r p3_documents/requirements.txt
```

### 2. Configure API Key (Optional, for Live Gemini NLU + Vision)
Create a `.env` file in the repo root (gitignored):
```env
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.5-flash-lite
```
*(Without an API key, P2 runs deterministically and P3 uses `.truth.json` mock sidecars on sample docs.)*

### 3. Start Department Service (P4) & Bot Core (P1 + P2 + P3)

**Terminal 1 — Department Service & Read-Only Officer Dashboard (`:5004`):**
```bash
export P1_WEBHOOK_URL=http://localhost:5001
python3 -m p4_department.app
```

**Terminal 2 — Bot Core & WhatsApp Web Simulator (`:5001`):**
```bash
export WHATSAPP_PROVIDER=mock
export P2_AGENT_MODULE=p4_department.p2_adapter:handle_message
export P4_SERVICE_URL=http://localhost:5004
python3 -m p1_bot_core.app
```

### 4. Demo & Status Transitions
- **WhatsApp Simulator:** Open **http://localhost:5001/chat** (supports quick-reply buttons, Malayalam, mock doc chips, and file uploads).
- **Department Pre-Check View:** Open **http://localhost:5004/** to see pre-checked applications and the full traceable audit trail.
- **Trigger Proactive WhatsApp Update:**
  ```bash
  python3 -m p4_department.cli list
  python3 -m p4_department.cli move APP-2026-XXXXXX under_review
  ```

> **Real WhatsApp:** This quickstart uses the mock provider. For QR pairing and WAHA/GOWS setup, see [p1_bot_core/README.md](p1_bot_core/README.md). WAHA is an unofficial WhatsApp integration. Set `WHATSAPP_ALLOWED_NUMBERS` in the ignored root `.env` to the authorized E.164 client numbers (comma-separated); unlisted senders are ignored, and an empty allowlist blocks all live contacts. Do not commit `.env`.

---

## Running Tests & Evaluations

```bash
# P1: Bot Core, providers (Mock/WAHA/Evolution/Twilio/Meta), /chat & reliability
python3 -m unittest discover -s p1_bot_core/tests -v

# P2: Conversation flow, scheme switching, status lookup & mocked Gemini NLU
python3 -m unittest discover -s p2_conversation/tests -v

# P3: Document validation & messy phone-photo checks (offline)
(cd p3_documents && python3 run_tests.py)

# P4: Rule-engine accuracy (20/20) & full-stack P1+P2+P3+P4 integration
python3 p4_department/eval_testset.py
python3 -m unittest discover -s p4_department/tests -v
```

---

## Repository Structure

```text
├── p1_bot_core/       # WhatsApp providers, /chat simulator, session store, router, proactive alerts
├── p2_conversation/   # Conversation AI, Gemini NLU/Malayalam layer, P4 tool boundary
├── p3_documents/      # Mock document generator, Gemini Vision/OpenRouter OCR & validation
├── p4_department/     # Deterministic rule engine, SQLite service, audit log, Officer UI & test set
└── shared/            # Step 0 JSON schema (application.schema.json) & cross-part API contracts
```
