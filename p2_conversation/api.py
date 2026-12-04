"""P2 adapters for P1's in-process and HTTP integration modes."""
from typing import Any, Callable

from flask import Flask, jsonify, request

from p1_bot_core.models import CitizenSession, IncomingMessage

PayloadHandler = Callable[[dict[str, Any]], dict[str, Any]]


def handle_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Handle a normalized P1 turn. The conversation flow is added in the next step."""
    raise NotImplementedError("P2 conversation flow is not implemented yet")


def handle_message(session: CitizenSession, message: IncomingMessage) -> dict[str, Any]:
    """P1 Python-module hook; adapt its model arguments to the shared JSON contract."""
    return handle_payload(
        {
            "phone": session.phone,
            "message": message.to_agent_dict(),
            "session": session.to_dict(),
        }
    )


def create_app(handler: PayloadHandler = handle_payload) -> Flask:
    """Create the HTTP adapter expected by P1's P2_AGENT_URL integration."""
    app = Flask(__name__)

    @app.post("/turn")
    def turn():
        payload = request.get_json(silent=True)
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("phone"), str)
            or not isinstance(payload.get("message"), dict)
            or not isinstance(payload.get("session"), dict)
        ):
            return jsonify({"error": "Expected phone, message, and session objects"}), 400

        try:
            return jsonify(handler(payload)), 200
        except NotImplementedError as exc:
            return jsonify({"error": str(exc)}), 501

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=5002, debug=False)
