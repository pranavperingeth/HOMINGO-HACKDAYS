# P1: Bot Core (WhatsApp Integration, Session State, Message Routing, Proactive Notifications)

Owns the WhatsApp transport layer, persistent per-citizen session state (keyed by normalized E.164 phone number), inbound media download & handoff to P3/P2, message routing, quick-reply formatting, reliability (dedup + retries + error fallback), inactivity reminders, and proactive status updates triggered by P4.

## Architecture
- `config.py`: Environment settings (`WHATSAPP_PROVIDER`, Evolution API / Twilio / Meta credentials, P2/P4 hooks, retry & reminder thresholds) and `en`/`ml` status & reminder templates.
- `models.py`: Provider-agnostic `IncomingMessage`, `MediaAttachment`, `QuickReplyButton`, `AgentReply`, and `CitizenSession`.
- `session_store.py`: Thread-safe SQLite persistence (`sessions`, atomic `dedup_events`, `notification_log`) + per-phone locks.
- `media.py`: Safe local media persistence under `media_store/` with MIME-to-extension mapping and size limits.
- `formatting.py`: WhatsApp formatting, Meta/Evolution interactive button/list payloads, numbered fallback, and numeric/label reply resolution.
- `providers.py`: `WAHAProvider`, `EvolutionAPIProvider`, `MockWhatsAppProvider`, `TwilioWhatsAppProvider`, and `MetaCloudProvider` (webhook verification, parsing, media download with retries, outbound send with retries).
- `agent_bridge.py`: Pluggable P2 connector (`P2_AGENT_URL`, `P2_AGENT_MODULE`, or `LocalP3DemoAgent` wired directly to `p3_documents/api.py`).
- `router.py`: `BotRouter`, `ProactiveNotifier` (P4 status updates), and `ReminderService` (mid-flow silence detection & resume).
- `app.py`: Flask HTTP server exposing `/chat`, `/webhook/waha`, `/webhook/evolution`, `/webhook/twilio`, `/webhook/meta`, `/webhook/mock`, `/events/status-update`, `/admin/run-reminders`, `/admin/sessions/<phone>`, `/admin/outbox`, `/admin/reset/<phone>`, `/admin/samples`, and `/health`.
- `chat_ui.py`: Browser-based WhatsApp simulator served at `GET /chat` with quick-reply buttons, mock doc chips, file uploads, and live proactive status updates.
- `cli_demo.py`: Interactive terminal WhatsApp simulator and Day-1 media smoke check.

## Quickstart

```bash
# From repo root:
pip install -r p1_bot_core/requirements.txt

# 1. Run automated P1 test suite (offline, uses Mock + HTTP mocks + P3 integration)
python3 -m unittest discover -s p1_bot_core/tests -v

# 2. Run Day-1 image routing smoke check
python3 p1_bot_core/cli_demo.py --day1-check

# 3. Try interactive WhatsApp chat simulator in terminal
python3 p1_bot_core/cli_demo.py

# 4. Run Flask webhook server (default mock provider on port 5001)
python3 -m p1_bot_core.app
```

## Connecting WhatsApp

### Option A (Recommended for local testing): WAHA

WAHA is the simplest self-hosted option here: one container, unlike Evolution's API + database + cache. This setup uses its GOWS engine because the WEBJS engine failed on some WhatsApp LID chats during testing. WAHA is an unofficial WhatsApp integration, not Meta's official WhatsApp Business API. Switching engines requires scanning a fresh QR; the previous WEBJS session data is preserved.

From the repository root, start WAHA:
```powershell
docker compose -f p1_bot_core/docker-compose.waha.yml up -d
```

Open http://localhost:3005/dashboard and sign in with `homingo` / `homingo-waha-pass`, then scan the QR code with the WhatsApp account you want to connect.

Run the department service in one PowerShell terminal:
```powershell
$env:P1_WEBHOOK_URL = "http://localhost:5001"
python -m p4_department.app
```

Run the bot in a second PowerShell terminal:
```powershell
$env:WHATSAPP_PROVIDER = "waha"
$env:WAHA_API_URL = "http://localhost:3005"
$env:WAHA_API_KEY = "homingo-waha-key"
$env:WAHA_SESSION = "default"
$env:P2_AGENT_MODULE = "p4_department.p2_adapter:handle_message"
$env:P4_SERVICE_URL = "http://localhost:5004"
python -m p1_bot_core.app
```

Only numbers in `WHATSAPP_ALLOWED_NUMBERS` are processed or sent proactive updates/reminders. Set it to authorized client E.164 number(s), comma-separated, in the ignored root `.env` file (for example: `WHATSAPP_ALLOWED_NUMBERS=+<country-code><number>`). An empty value blocks all live WhatsApp contacts. The local chat simulator remains available for testing.

The chat simulator remains available at http://localhost:5001/chat. To stop WAHA:
```powershell
docker compose -f p1_bot_core/docker-compose.waha.yml down
```

### Option B: Evolution API v2
```bash
export WHATSAPP_PROVIDER=evolution
export EVOLUTION_API_URL=http://localhost:8080
export EVOLUTION_API_KEY=your-evolution-api-key
export EVOLUTION_INSTANCE=citizen-bot
# Optional shared webhook secret check (matches X-Webhook-Secret or apikey header/body):
export EVOLUTION_WEBHOOK_SECRET=your-webhook-secret
# Optional native interactive buttons/lists (default false uses numbered text for Baileys reliability):
export EVOLUTION_USE_INTERACTIVE=false
python3 -m p1_bot_core.app
# In Evolution API, point instance webhook URL to:
#   http://<your-p1-host>:5001/webhook/evolution
# Enable event: MESSAGES_UPSERT (works with both WEBHOOK_BY_EVENTS=true/false and WEBHOOK_BASE64=true/false)
```

### Option C: Twilio WhatsApp Sandbox
```bash
export WHATSAPP_PROVIDER=twilio
export TWILIO_ACCOUNT_SID=AC...
export TWILIO_AUTH_TOKEN=...
export TWILIO_WHATSAPP_NUMBER=whatsapp:+14155238886
# Optional in production:
export TWILIO_VERIFY_SIGNATURE=true
python3 -m p1_bot_core.app
# Point Twilio Sandbox webhook URL to: https://<your-tunnel>/webhook/twilio
```

### Option D: Meta WhatsApp Cloud API
```bash
export WHATSAPP_PROVIDER=meta
export META_ACCESS_TOKEN=EAAG...
export META_PHONE_NUMBER_ID=1234567890
export META_VERIFY_TOKEN=homingo-verify-token
# Optional webhook HMAC verification:
export META_APP_SECRET=...
python3 -m p1_bot_core.app
# Configure Meta Webhook URL: https://<your-tunnel>/webhook/meta
```

## Plugging in P2 (Conversation AI) & P4 (Department Service)
- **P2 via HTTP**: `export P2_AGENT_URL=http://localhost:5002` (P1 POSTs `{phone, message, session}` to `/turn`).
- **P2 via Python module**: `export P2_AGENT_MODULE=p2_conversation.api:handle_message`.
- **P4 Proactive Status Hook**: P4 POSTs to `POST /events/status-update` with `{event_id, application_id, phone, scheme_id, old_status, new_status, reason, other_eligible_schemes, lang}` (see `shared/CONTRACTS.md`).
