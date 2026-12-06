"""Flask HTTP server exposing WhatsApp webhooks, P4 proactive event hook, and reminder endpoints."""
import hmac
import logging
import threading
import time
from typing import Any

from flask import Flask, Response, jsonify, request

from p1_bot_core.agent_bridge import AgentBridge, AgentCallable
from p1_bot_core.config import Settings
from p1_bot_core.media import MediaStore
from p1_bot_core.providers import (
    EvolutionAPIProvider,
    MetaCloudProvider,
    MockWhatsAppProvider,
    TwilioWhatsAppProvider,
    WAHAProvider,
    WhatsAppProvider,
    create_provider,
)
from p1_bot_core.reliability import configure_logging
from p1_bot_core.router import BotRouter, ProactiveNotifier, ReminderService
from p1_bot_core.session_store import SessionStore

log = logging.getLogger("p1_bot_core.app")


def _check_internal_secret(settings: Settings) -> tuple[bool, tuple[Any, int] | None]:
    expected = settings.internal_webhook_secret
    if not expected:
        return True, None
    provided = request.headers.get("X-Webhook-Secret") or ""
    if not hmac.compare_digest(provided, expected):
        return False, (jsonify({"status": "error", "error": "Unauthorized"}), 401)
    return True, None


def create_app(
    *,
    settings: Settings | None = None,
    provider: WhatsAppProvider | None = None,
    agent_handler: AgentCallable | None = None,
) -> Flask:
    configure_logging()
    cfg = settings or Settings()
    store = SessionStore(cfg.db_path)
    media_store = MediaStore(cfg.media_dir, max_bytes=cfg.max_media_bytes)
    active_provider = provider or create_provider(cfg)
    bridge = AgentBridge(cfg, handler=agent_handler)

    router = BotRouter(
        settings=cfg,
        provider=active_provider,
        store=store,
        media_store=media_store,
        agent_bridge=bridge,
    )
    notifier = ProactiveNotifier(provider=active_provider, store=store)
    reminders = ReminderService(settings=cfg, provider=active_provider, store=store)

    # Allow provider-specific webhook routes to parse payloads even when primary provider differs
    waha_helper = active_provider if isinstance(active_provider, WAHAProvider) else WAHAProvider(cfg)
    evolution_helper = active_provider if isinstance(active_provider, EvolutionAPIProvider) else EvolutionAPIProvider(cfg)
    twilio_helper = active_provider if isinstance(active_provider, TwilioWhatsAppProvider) else TwilioWhatsAppProvider(cfg)
    meta_helper = active_provider if isinstance(active_provider, MetaCloudProvider) else MetaCloudProvider(cfg)
    mock_helper = active_provider if isinstance(active_provider, MockWhatsAppProvider) else MockWhatsAppProvider(cfg)

    app = Flask(__name__)
    app.extensions["p1"] = {
        "settings": cfg,
        "store": store,
        "media_store": media_store,
        "provider": active_provider,
        "router": router,
        "notifier": notifier,
        "reminders": reminders,
    }

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "provider": active_provider.name}), 200

    @app.post("/webhook/twilio")
    def webhook_twilio():
        ok, body, status = twilio_helper.verify_webhook(
            method="POST",
            headers=dict(request.headers),
            args=dict(request.args),
            raw_body=request.get_data(),
            url=request.url,
        )
        if not ok:
            return Response(body or "Forbidden", status=status)

        messages = twilio_helper.parse_webhook(form_data=dict(request.form), json_data=request.get_json(silent=True))
        for msg in messages:
            router.process_message(msg)
        return Response("<Response></Response>", status=200, mimetype="application/xml")

    @app.route("/webhook/meta", methods=["GET", "POST"])
    def webhook_meta():
        ok, body, status = meta_helper.verify_webhook(
            method=request.method,
            headers=dict(request.headers),
            args=dict(request.args),
            raw_body=request.get_data(),
            url=request.url,
        )
        if request.method == "GET":
            return Response(body or "", status=status, mimetype="text/plain")
        if not ok:
            return jsonify({"status": "error", "error": body}), status

        messages = meta_helper.parse_webhook(form_data={}, json_data=request.get_json(silent=True))
        results = [router.process_message(msg) for msg in messages]
        return jsonify({"status": "ok", "results": results}), 200

    @app.post("/webhook/waha")
    def webhook_waha():
        ok, body, status = waha_helper.verify_webhook(
            method="POST",
            headers=dict(request.headers),
            args=dict(request.args),
            raw_body=request.get_data(),
            url=request.url,
        )
        if not ok:
            return jsonify({"status": "error", "error": body}), status

        messages = waha_helper.parse_webhook(form_data={}, json_data=request.get_json(silent=True))
        results = [router.process_message(msg) for msg in messages]
        return jsonify({"status": "ok", "results": results}), 200

    @app.post("/webhook/evolution")
    @app.post("/webhook/evolution/<path:_event_name>")
    def webhook_evolution(_event_name: str = ""):
        ok, body, status = evolution_helper.verify_webhook(
            method="POST",
            headers=dict(request.headers),
            args=dict(request.args),
            raw_body=request.get_data(),
            url=request.url,
        )
        if not ok:
            return jsonify({"status": "error", "error": body}), status

        messages = evolution_helper.parse_webhook(form_data={}, json_data=request.get_json(silent=True))
        results = [router.process_message(msg) for msg in messages]
        return jsonify({"status": "ok", "results": results}), 200

    @app.post("/webhook/mock")
    def webhook_mock():
        payload = request.get_json(silent=True) or dict(request.form)
        messages = mock_helper.parse_webhook(form_data=dict(request.form), json_data=payload)
        results = [router.process_message(msg) for msg in messages]
        resp: dict[str, Any] = {"status": "ok", "results": results}
        if isinstance(active_provider, MockWhatsAppProvider):
            resp["outbox"] = active_provider.outbox[-len(results or [1]):]
        return jsonify(resp), 200

    @app.post("/events/status-update")
    def events_status_update():
        ok, err_resp = _check_internal_secret(cfg)
        if not ok:
            return err_resp
        payload = request.get_json(silent=True) or {}
        body, status = notifier.handle_status_event(payload)
        return jsonify(body), status

    @app.post("/admin/run-reminders")
    def admin_run_reminders():
        ok, err_resp = _check_internal_secret(cfg)
        if not ok:
            return err_resp
        results = reminders.run_once()
        return jsonify({"status": "ok", "reminded": results}), 200

    @app.get("/admin/sessions/<phone>")
    def admin_get_session(phone: str):
        ok, err_resp = _check_internal_secret(cfg)
        if not ok:
            return err_resp
        sess = store.get(phone)
        if not sess:
            return jsonify({"status": "not_found"}), 404
        return jsonify(sess.to_dict()), 200

    @app.get("/admin/outbox")
    def admin_outbox():
        ok, err_resp = _check_internal_secret(cfg)
        if not ok:
            return err_resp
        if not isinstance(active_provider, MockWhatsAppProvider):
            return jsonify({"status": "unavailable", "reason": "Outbox is only recorded in mock provider mode"}), 400
        return jsonify({"outbox": active_provider.outbox}), 200

    if cfg.enable_reminder_worker:
        def _worker() -> None:
            interval = max(10, min(60, cfg.idle_reminder_seconds // 2 or 30))
            while True:
                try:
                    reminders.run_once()
                except Exception:
                    log.exception("Reminder worker iteration failed")
                time.sleep(interval)

        t = threading.Thread(target=_worker, name="p1-reminder-worker", daemon=True)
        t.start()

    return app


if __name__ == "__main__":
    import os

    app = create_app()
    port = int(os.getenv("PORT", "5001"))
    app.run(host="0.0.0.0", port=port, debug=False)
