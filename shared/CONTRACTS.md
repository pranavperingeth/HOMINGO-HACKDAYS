# Step 0 Shared Contracts (P1, P2, P3, P4)

## 1. Locked Schemes
Aligned with `p3_documents/config.py`:
- `SCH-MERIT`: Post-Matric Merit Scholarship (`aadhaar_id`, `income_certificate`, `marksheet`, `bonafide_certificate`, `bank_passbook`)
- `SCH-GIRL`: Girl Child Higher Education Support (`aadhaar_id`, `income_certificate`, `marksheet`, `bank_passbook`)
- `SCH-PENSION`: Senior Citizen Social Security Pension (`aadhaar_id`, `income_certificate`, `bank_passbook`)

---

## 2. P1 (Bot Core) <-> P2 (Conversation AI) Contract

P1 passes each inbound WhatsApp message to P2 as a normalized dict over HTTP (`POST {P2_AGENT_URL}/turn`). For Python-module integration, P1 calls `handle_message(session, message)` with the `CitizenSession` and `IncomingMessage` models; P2 adapts these to the same JSON payload:

```json
{
  "phone": "+919876543210",
  "message": {
    "message_id": "wamid.HBg...",
    "provider": "meta",
    "type": "text | image | interactive | audio | unsupported",
    "text": "My daughter needs a scholarship",
    "button_id": null,
    "media": {
      "media_id": "123456",
      "mime_type": "image/jpeg",
      "local_path": "/abs/path/to/media_store/...",
      "filename": "doc.jpg",
      "size_bytes": 51200
    },
    "timestamp": "2026-12-04T10:15:00+00:00"
  },
  "session": {
    "phone": "+919876543210",
    "language": "en",
    "stage": "idle",
    "scheme_id": null,
    "applicant_details": {},
    "doc_context": {"verified": {}},
    "pending_doc_type": null,
    "pending_validation_result": null,
    "application_id": null,
    "history": []
  }
}
```

P2 returns an `AgentReply` dict:

```json
{
  "text": "Welcome! Which scheme are you looking for?",
  "buttons": [
    {"id": "SCH-MERIT", "title": "Merit Scholarship"},
    {"id": "SCH-GIRL", "title": "Girl Child Support"},
    {"id": "SCH-PENSION", "title": "Senior Pension"}
  ],
  "media_path": null,
  "session_updates": {
    "language": "en",
    "stage": "selecting_scheme",
    "scheme_id": null,
    "applicant_details": {},
    "doc_context": {"verified": {}},
    "pending_doc_type": null,
    "pending_validation_result": null,
    "application_id": null
  }
}
```

- `buttons` is optional (WhatsApp Cloud API supports up to 3 quick-reply buttons, each title <= 20 chars; if > 3, P1 renders an interactive list on Meta or numbered options on Twilio).
- `session_updates` are merged into the persisted session keyed by `phone`.
- When P2 submits an application via P4 and receives `application_id`, P2 sets `session_updates.application_id` so P1 can route proactive status updates even if P4 only passes `application_id`.

---

## 3. P1 (Bot Core) <-> P4 (Rules & Department) Proactive Status Webhook

When P4 moves an application status (`submitted` -> `under_review` -> `approved` / `query_raised` / `rejected`), P4 calls P1:

`POST http://<p1-host>:<port>/events/status-update`
Headers: `X-Webhook-Secret: <P1_INTERNAL_SECRET>` (optional if unset)

```json
{
  "event_id": "evt-2026-0042",
  "application_id": "APP-2026-0001",
  "phone": "+919876543210",
  "scheme_id": "SCH-MERIT",
  "old_status": "submitted",
  "new_status": "under_review",
  "reason": null,
  "other_eligible_schemes": ["SCH-GIRL"],
  "lang": "en"
}
```

Response (`200 OK`):
```json
{
  "status": "sent",
  "event_id": "evt-2026-0042",
  "application_id": "APP-2026-0001",
  "phone": "+919876543210",
  "provider_message_id": "wamid..."
}
```

If `phone` is omitted, P1 resolves it from `application_id` in its `sessions` table. Duplicate `event_id` calls are deduplicated (`"status": "duplicate"`).

---

## 4. P1 <-> P3 (Documents)

P1 downloads WhatsApp media to disk (`local_path`) and passes `media.local_path` in the normalized message. P2 (or P1's built-in P3 stub when P2 isn't wired yet) calls:
`p3_documents.api.validate_document(image_path, expected_type, scheme_id=..., context=session["doc_context"], lang=session["language"])`
and stores updated `doc_context` back into `session["doc_context"]`.
