"""Interactive WhatsApp simulator & Day-1 sandbox media smoke-check CLI for P1."""
import argparse
from pathlib import Path
import sys
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from p1_bot_core.agent_bridge import AgentBridge
from p1_bot_core.config import Settings
from p1_bot_core.media import MediaStore
from p1_bot_core.models import IncomingMessage, MediaAttachment
from p1_bot_core.providers import MockWhatsAppProvider, create_provider
from p1_bot_core.router import BotRouter, ProactiveNotifier, is_allowed_client
from p1_bot_core.session_store import SessionStore


def run_day1_check(to_phone: str | None, image_url: str | None) -> int:
    """Verify outbound send (real sandbox if configured, or mock) + inbound media storage + P3 handoff."""
    settings = Settings()
    provider = create_provider(settings)
    print(f"Day-1 Media Check | provider={provider.name}")

    sample_img = REPO_ROOT / "p3_documents" / "samples" / "student_aadhaar_id.png"
    store = SessionStore(settings.db_path)
    media_store = MediaStore(settings.media_dir)
    router = BotRouter(
        settings=settings,
        provider=provider,
        store=store,
        media_store=media_store,
        agent_bridge=AgentBridge(settings),
    )

    phone = to_phone or "+919876543210"
    # 1. Simulate inbound image message passing through MediaStore -> P3
    msg = IncomingMessage(
        message_id=f"day1-{uuid.uuid4().hex[:8]}",
        provider=provider.name,
        phone=phone,
        msg_type="image",
        media=MediaAttachment(
            media_id="day1-sample",
            mime_type="image/png",
            local_path=str(sample_img),
            filename=sample_img.name,
        ),
    )
    # Prime session on SCH-MERIT expecting aadhaar_id
    sess = store.get_or_create(phone)
    sess.scheme_id = "SCH-MERIT"
    sess.stage = "collecting_documents"
    sess.pending_doc_type = "aadhaar_id"
    store.save(sess)

    res = router.process_message(msg)
    print(f"Inbound image routed -> status={res['status']}, stage={res.get('stage')}")

    if isinstance(provider, MockWhatsAppProvider):
        for out in provider.outbox:
            print(f"Mock outbox [{out['type']}]: {out.get('text')}")
    elif to_phone:
        if not is_allowed_client(settings, to_phone):
            print("Outbound check skipped: recipient is not in WHATSAPP_ALLOWED_NUMBERS")
            return 1
        target = image_url or str(sample_img)
        sent_id = provider.send_image(to_phone, target, caption="Day-1 sandbox image check")
        print(f"Outbound sandbox image sent -> provider_message_id={sent_id}")
    return 0


def run_interactive_chat(phone: str) -> int:
    settings = Settings(provider="mock", db_path=":memory:")
    provider = MockWhatsAppProvider(settings)
    store = SessionStore(settings.db_path)
    media_store = MediaStore(settings.media_dir)
    router = BotRouter(
        settings=settings,
        provider=provider,
        store=store,
        media_store=media_store,
        agent_bridge=AgentBridge(settings),
    )
    notifier = ProactiveNotifier(settings=settings, provider=provider, store=store)

    print("Interactive P1 WhatsApp Simulator (type '/image <path>', '/status <new_status>', or 'quit')")
    while True:
        try:
            line = input("You > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("quit", "exit"):
            return 0
        if line.startswith("/status "):
            new_st = line.split(maxsplit=1)[1].strip()
            sess = store.get_or_create(phone)
            body, code = notifier.handle_status_event(
                {
                    "event_id": f"cli-{uuid.uuid4().hex[:6]}",
                    "application_id": sess.application_id or "APP-2026-DEMO",
                    "phone": phone,
                    "scheme_id": sess.scheme_id or "SCH-MERIT",
                    "new_status": new_st,
                }
            )
            print(f"[Proactive {code}] {provider.outbox[-1]['text']}\n")
            continue

        before = len(provider.outbox)
        if line.startswith("/image "):
            img_path = Path(line.split(maxsplit=1)[1].strip()).expanduser().resolve()
            msg = IncomingMessage(
                message_id=f"cli-{uuid.uuid4().hex[:8]}",
                provider="mock",
                phone=phone,
                msg_type="image",
                media=MediaAttachment(local_path=str(img_path), filename=img_path.name, mime_type="image/png"),
            )
        else:
            msg = IncomingMessage(
                message_id=f"cli-{uuid.uuid4().hex[:8]}",
                provider="mock",
                phone=phone,
                msg_type="text",
                text=line,
            )
        router.process_message(msg)
        for out in provider.outbox[before:]:
            print(f"Bot > {out.get('text')}")
            if out.get("buttons"):
                print("      Buttons:", ", ".join(f"[{i+1}: {b['title']}]" for i, b in enumerate(out["buttons"])))
        print()


def main() -> int:
    parser = argparse.ArgumentParser(description="P1 Bot Core CLI & Day-1 media check")
    parser.add_argument("--day1-check", action="store_true", help="Run Day-1 inbound/outbound image check")
    parser.add_argument("--phone", default="+919876543210", help="Citizen phone number (E.164)")
    parser.add_argument("--image-url", default=None, help="Public image URL for Twilio sandbox outbound test")
    args = parser.parse_args()

    if args.day1_check:
        return run_day1_check(args.phone, args.image_url)
    return run_interactive_chat(args.phone)


if __name__ == "__main__":
    raise SystemExit(main())
