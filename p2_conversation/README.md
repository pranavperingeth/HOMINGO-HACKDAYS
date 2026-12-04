# P2: Conversation AI

P2 provides the conversation handler used by P1. Its Python-module and HTTP adapters share the payload defined in `shared/CONTRACTS.md`.

## Current checkpoint

The English flow greets the citizen, offers the three locked schemes, and asks for applicant details one at a time. Citizens can opt into P3's document-readiness checks; these do not decide eligibility or submit an application. Eligibility decisions and department actions remain with P4.

P2-authored citizen messages and button titles are centralized in `p2_conversation/messages.py`. Each entry is keyed by message or button ID and supports language-specific copy with English fallback. Malayalam translations can be added there later; messages produced by P3 remain owned by P3.

Citizens can type `Language` at any point in the conversation, then choose English or Malayalam. The selected language is persisted in P1's existing session field without resetting conversation progress. P2's Malayalam copy currently falls back to English pending native-speaker review; P3-owned document messages need separate translation coordination.

## Phase 2 progress

Wrong uploads continue from P3's expected-document result. Ambiguous replies during intake or document confirmation do not save an answer or advance the flow. If a citizen says a requested document is unavailable, P2 keeps collection pending and advises contacting the responsible department without inventing office contact details. A confirmed scheme change keeps applicant details and verified documents required by the new scheme, clears pending document state, and requires a fresh eligibility check. If P4 cannot determine eligibility, P2 shows P3's document checklist and recommends an official department review; this is never presented as approval or rejection.

For offline tests, `DOCS_EXTRACTOR=mock` only recognizes P3's sample images with matching `.truth.json` sidecars. Real WhatsApp uploads need P3's live extractor configured with `DOCS_EXTRACTOR=llm` and `OPENROUTER_API_KEY`.

## P4 tool boundary

`p2_conversation.tools.P4_TOOLS` defaults to `UnavailableP4Tools`. Replace it with an adapter implementing `check_eligibility(scheme_id, applicant_details)`, `submit_application(application)`, and `get_status(application_id)` when P4's service contract is available. Eligibility results must contain `eligible` (`true`, `false`, or `null`) and `reasons`; submission receives verified application data and returns P4's `application_id`; status returns P4's `status` and optional `reason`. P2 rechecks eligibility immediately before submission. Until P4 is connected, P2 reports tools as unavailable and does not invent a verdict, application ID, or status.

## Connect to P1

From the repository root, install the existing P1 dependencies:

```powershell
python -m pip install -r p1_bot_core/requirements.txt
```

For in-process integration:

```powershell
$env:P2_AGENT_MODULE = "p2_conversation.api:handle_message"
```

For HTTP integration, run `python -m p2_conversation.api` (port 5002), then configure P1:

```powershell
$env:P2_AGENT_URL = "http://localhost:5002"
```

## Tests

```powershell
python -m unittest discover -s p2_conversation/tests -v
```
