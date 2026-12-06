"""Configuration and citizen-facing templates for P1 Bot Core."""
from dataclasses import dataclass, field
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BASE_DIR.parent


@dataclass
class Settings:
    """Runtime settings loaded from environment variables."""

    provider: str = field(default_factory=lambda: os.getenv("WHATSAPP_PROVIDER", "mock").lower())
    db_path: str = field(default_factory=lambda: os.getenv("P1_DB_PATH", str(BASE_DIR / "data" / "bot_core.db")))
    media_dir: str = field(default_factory=lambda: os.getenv("P1_MEDIA_DIR", str(BASE_DIR / "media_store")))
    max_media_bytes: int = field(default_factory=lambda: int(os.getenv("P1_MAX_MEDIA_BYTES", str(16 * 1024 * 1024))))

    # Twilio WhatsApp Sandbox / Business API
    twilio_account_sid: str = field(default_factory=lambda: os.getenv("TWILIO_ACCOUNT_SID", ""))
    twilio_auth_token: str = field(default_factory=lambda: os.getenv("TWILIO_AUTH_TOKEN", ""))
    twilio_whatsapp_number: str = field(
        default_factory=lambda: os.getenv("TWILIO_WHATSAPP_NUMBER", "whatsapp:+14155238886")
    )
    twilio_verify_signature: bool = field(
        default_factory=lambda: os.getenv("TWILIO_VERIFY_SIGNATURE", "false").lower() == "true"
    )

    # Meta WhatsApp Cloud API
    meta_access_token: str = field(default_factory=lambda: os.getenv("META_ACCESS_TOKEN", ""))
    meta_phone_number_id: str = field(default_factory=lambda: os.getenv("META_PHONE_NUMBER_ID", ""))
    meta_verify_token: str = field(default_factory=lambda: os.getenv("META_VERIFY_TOKEN", "homingo-verify-token"))
    meta_app_secret: str = field(default_factory=lambda: os.getenv("META_APP_SECRET", ""))
    meta_graph_version: str = field(default_factory=lambda: os.getenv("META_GRAPH_VERSION", "v21.0"))

    # Evolution API (self-hosted WhatsApp REST / Baileys / Cloud gateway)
    evolution_api_url: str = field(default_factory=lambda: os.getenv("EVOLUTION_API_URL", "http://localhost:8080"))
    evolution_api_key: str = field(default_factory=lambda: os.getenv("EVOLUTION_API_KEY", ""))
    evolution_instance: str = field(default_factory=lambda: os.getenv("EVOLUTION_INSTANCE", "citizen-bot"))
    evolution_webhook_secret: str = field(default_factory=lambda: os.getenv("EVOLUTION_WEBHOOK_SECRET", ""))
    evolution_use_interactive: bool = field(
        default_factory=lambda: os.getenv("EVOLUTION_USE_INTERACTIVE", "false").lower() == "true"
    )
    evolution_ignore_groups: bool = field(
        default_factory=lambda: os.getenv("EVOLUTION_IGNORE_GROUPS", "true").lower() == "true"
    )

    # WAHA (WhatsApp HTTP API - devlikeapro/waha)
    waha_api_url: str = field(default_factory=lambda: os.getenv("WAHA_API_URL", "http://localhost:3005"))
    waha_api_key: str = field(default_factory=lambda: os.getenv("WAHA_API_KEY", ""))
    waha_session: str = field(default_factory=lambda: os.getenv("WAHA_SESSION", "default"))
    waha_webhook_secret: str = field(default_factory=lambda: os.getenv("WAHA_WEBHOOK_SECRET", ""))
    waha_ignore_groups: bool = field(
        default_factory=lambda: os.getenv("WAHA_IGNORE_GROUPS", "true").lower() == "true"
    )
    whatsapp_allowed_numbers: str = field(default_factory=lambda: os.getenv("WHATSAPP_ALLOWED_NUMBERS", ""))

    # P2 Conversation AI bridge
    p2_agent_url: str = field(default_factory=lambda: os.getenv("P2_AGENT_URL", ""))
    p2_agent_module: str = field(default_factory=lambda: os.getenv("P2_AGENT_MODULE", ""))
    p2_agent_timeout: float = field(default_factory=lambda: float(os.getenv("P2_AGENT_TIMEOUT", "25")))

    # P4 internal webhook security & reminders
    internal_webhook_secret: str = field(default_factory=lambda: os.getenv("P1_INTERNAL_SECRET", ""))
    idle_reminder_seconds: int = field(default_factory=lambda: int(os.getenv("IDLE_REMINDER_SECONDS", "300")))
    max_reminders: int = field(default_factory=lambda: int(os.getenv("MAX_REMINDERS", "2")))
    enable_reminder_worker: bool = field(
        default_factory=lambda: os.getenv("ENABLE_REMINDER_WORKER", "false").lower() == "true"
    )

    # Reliability & retries
    retry_max_attempts: int = field(default_factory=lambda: int(os.getenv("RETRY_MAX_ATTEMPTS", "3")))
    retry_base_delay_seconds: float = field(
        default_factory=lambda: float(os.getenv("RETRY_BASE_DELAY_SECONDS", "0.5"))
    )
    http_timeout_seconds: float = field(default_factory=lambda: float(os.getenv("HTTP_TIMEOUT_SECONDS", "15")))


SCHEME_NAMES = {
    "SCH-MERIT": "Post-Matric Merit Scholarship",
    "SCH-GIRL": "Girl Child Higher Education Support",
    "SCH-PENSION": "Senior Citizen Social Security Pension",
}

STATUS_TEMPLATES = {
    "submitted": {
        "en": "*Application Update* ({app_id})\nYour application for *{scheme_name}* has been submitted and queued for verification.",
        "ml": "*അപേക്ഷാ അപ്‌ഡേറ്റ്* ({app_id})\n*{scheme_name}* എന്നതിനായുള്ള നിങ്ങളുടെ അപേക്ഷ സമർപ്പിച്ചിരിക്കുന്നു.",
    },
    "under_review": {
        "en": "*Application Update* ({app_id})\nYour application for *{scheme_name}* has moved to *Under Review* by the department officer.",
        "ml": "*അപേക്ഷാ അപ്‌ഡേറ്റ്* ({app_id})\n*{scheme_name}* അപേക്ഷ ഇപ്പോൾ ഓഫീസറുടെ *പരിശോധനയിലാണ്*.",
    },
    "approved": {
        "en": "*Congratulations!* ({app_id})\nYour application for *{scheme_name}* has been *Approved* ✅",
        "ml": "*അഭിനന്ദനങ്ങൾ!* ({app_id})\n*{scheme_name}* എന്നതിനായുള്ള നിങ്ങളുടെ അപേക്ഷ *അംഗീകരിച്ചു* ✅",
    },
    "query_raised": {
        "en": "*Action Needed* ({app_id})\nA query was raised on your *{scheme_name}* application: _{reason}_\nReply here to resolve it.",
        "ml": "*ശ്രദ്ധിക്കുക* ({app_id})\n*{scheme_name}* അപേക്ഷയിൽ ഒരു സംശയം ഉന്നയിച്ചിട്ടുണ്ട്: _{reason}_\nപരിഹരിക്കാൻ ഇവിടെ മറുപടി നൽകുക.",
    },
    "rejected": {
        "en": "*Application Update* ({app_id})\nYour application for *{scheme_name}* was not approved. Reason: _{reason}_",
        "ml": "*അപേക്ഷാ അപ്‌ഡേറ്റ്* ({app_id})\n*{scheme_name}* അപേക്ഷ നിരസിക്കപ്പെട്ടു. കാരണം: _{reason}_",
    },
}

ALSO_QUALIFY_TEMPLATE = {
    "en": "\n\n💡 _By the way, you might also qualify for:_ {schemes}. Reply if you'd like to apply!",
    "ml": "\n\n💡 _കൂടാതെ, നിങ്ങൾക്ക് ഇവയ്ക്കും അർഹതയുണ്ടാകാം:_ {schemes}. അപേക്ഷിക്കാൻ താല്പര്യമുണ്ടെങ്കിൽ മറുപടി നൽകുക!",
}

REMINDER_TEMPLATES = {
    "en": "👋 Hi! You were partway through *{scheme_name}* ({step_hint}). Would you like to pick up where you left off?",
    "ml": "👋 നമസ്കാരം! നിങ്ങൾ *{scheme_name}* അപേക്ഷയുടെ പകുതിയിലായിരുന്നു ({step_hint}). തുടരാൻ ആഗ്രഹിക്കുന്നുണ്ടോ?",
}

FALLBACK_ERROR_MESSAGE = {
    "en": "Sorry, something went wrong on our side while processing your message. Please try again in a moment.",
    "ml": "ക്ഷമിക്കണം, നിങ്ങളുടെ സന്ദേശം പ്രോസസ്സ് ചെയ്യുന്നതിൽ സാങ്കേതിക തടസ്സം നേരിട്ടു. അല്പസമയത്തിന് ശേഷം വീണ്ടും ശ്രമിക്കുക.",
}

MEDIA_DOWNLOAD_ERROR_MESSAGE = {
    "en": "I couldn't download that file from WhatsApp. Please send the photo again.",
    "ml": "വാട്സ്ആപ്പിൽ നിന്ന് ആ ഫയൽ ഡൗൺലോഡ് ചെയ്യാൻ കഴിഞ്ഞില്ല. ദയവായി ഫോട്ടോ വീണ്ടും അയക്കുക.",
}

UNSUPPORTED_MEDIA_MESSAGE = {
    "en": "I received your message, but right now I can only process text messages and document photos (JPG/PNG/PDF). Please send a photo or text.",
    "ml": "ഇപ്പോൾ ടെക്സ്റ്റ് സന്ദേശങ്ങളും രേഖകളുടെ ഫോട്ടോകളും (JPG/PNG/PDF) മാത്രമേ പരിശോധിക്കാൻ കഴിയൂ. ദയവായി ഫോട്ടോയോ ടെക്സ്റ്റോ അയക്കുക.",
}
