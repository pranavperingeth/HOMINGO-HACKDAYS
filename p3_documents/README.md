# P3: Documents (Phase 1)

Photo of a document -> structured fields with confidence -> validation -> a citizen-ready message.

## Run it
```bash
pip install -r requirements.txt
python generate_docs.py          # 15 mock docs + .truth.json into samples/
python run_tests.py              # offline, mock extractor, 19 checks
export OPENROUTER_API_KEY=sk-or-...   # then, for real extraction:
export OPENROUTER_MODEL=google/gemini-2.5-flash   # optional; any vision model on OpenRouter
python run_tests.py --live       # prints field accuracy on the clean docs

`DOCS_EXTRACTOR=mock` makes `validate_document` read `samples/<name>.truth.json` instead of calling the API. P2 can build against this today.

## Schemes (fixed, mock; P4 owns the real checklists)
| id | scheme | documents |
|---|---|---|
| SCH-MERIT | Post-Matric Merit Scholarship | ID, income cert, marksheet, bonafide, passbook |
| SCH-GIRL | Girl Child Higher Education Support | ID, income cert, marksheet, passbook |
| SCH-PENSION | Senior Citizen Social Security Pension | ID, income cert, passbook |

## Contract for P2 (tools)
```python
validate_document(image_path, expected_type, scheme_id=None, context=None, lang="en") -> result
confirm_field(result, field, context=None, corrected_value=None) -> result      # citizen answered Yes / typed a value
add_to_context(context, result) -> context                                       # call when status == "ok"
check_scheme_documents(scheme_id, context) -> {complete, have, missing, citizen_message}
required_documents(scheme_id) -> [{doc_type, label}]
request_digilocker_consent(expected_type, lang="en") -> {status: "needs_consent", expected_type, citizen_message}
submit_digilocker_consent(expected_type, consented, scheme_id=None, context=None, persona="student", lang="en") -> result
```
`context` is JSON: `{"verified": {"<doc_type>": {<field values>}}}`. P1 stores it per phone number.

`result.status`:
- `ok`: send `citizen_message`, then `add_to_context`.
- `needs_fix`: send `citizen_message`, wait for a new upload. `retake=true` means the photo itself was the problem.
- `needs_confirmation`: send `citizen_message` (a Yes/No question). On Yes call `confirm_field(result, field)`; if they type a value, pass `corrected_value`.

Other keys: `fields`, `confidence`, `issues[{code,severity,field,message}]`, `confirm[]`, `documents_still_needed` (when `scheme_id` is given and status is ok), `extracted` (internal, keep it for `confirm_field`).

## What it checks
unreadable photo, unrecognised or wrong document type, missing required fields, low field confidence, expired / future-dated documents (income cert 1 year, bonafide 6 months, mock rules), name match against the already-verified ID (token based, ignores initials, 3 bands: same / ask "same person?" / mismatch), date-of-birth match, and a system-error fallback if the API fails.

## Messages and Malayalam
All citizen text is in `config.MESSAGES` as `{code: {"en": ..., "ml": None}}`. Fill `ml` in Phase 2; `render()` falls back to English.

## Known limits (Phase 1)
- Live extraction (OpenRouter) is written but not tested without an API key: run `python run_tests.py --live` first thing.
- Mock documents are clean renders, so Phase 2 should stress-test with messier photos (`phone_photo()` in generate_docs.py).
- Full 12-digit ID numbers are masked to the last 4 digits in the prompt and in code. Do not log or store raw images longer than needed.
