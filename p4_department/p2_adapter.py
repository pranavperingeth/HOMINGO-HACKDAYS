"""Adapters connecting P4's rule engine & department service into P2 (P4Tools) and P1."""
import os
from typing import Any

import requests

from p1_bot_core.models import CitizenSession, IncomingMessage
from p2_conversation import api as p2_api
from p2_conversation.tools import ToolUnavailable
from p4_department.service import ApplicationNotFoundError, DepartmentService

_DEFAULT_SERVICE: DepartmentService | None = None


def get_default_service() -> DepartmentService:
    global _DEFAULT_SERVICE
    if _DEFAULT_SERVICE is None:
        _DEFAULT_SERVICE = DepartmentService()
    return _DEFAULT_SERVICE


class LocalP4Tools:
    """In-process implementation of p2_conversation.tools.P4Tools backed by DepartmentService."""

    def __init__(self, service: DepartmentService | None = None):
        self.service = service or get_default_service()

    def check_eligibility(self, scheme_id: str, applicant_details: dict[str, Any]) -> dict[str, Any]:
        return self.service.check_eligibility(scheme_id, applicant_details)

    def submit_application(self, application: dict[str, Any]) -> dict[str, Any]:
        return self.service.submit_application(application)

    def get_status(self, application_id: str) -> dict[str, Any]:
        try:
            return self.service.get_status(application_id)
        except ApplicationNotFoundError as exc:
            raise ToolUnavailable(str(exc)) from exc

    def get_applications_for_phone(self, phone: str) -> list[dict[str, Any]]:
        return self.service.list_applications(phone=phone)


class HttpP4Tools:
    """HTTP client implementation of p2_conversation.tools.P4Tools calling a running P4 server."""

    def __init__(self, base_url: str | None = None, timeout: float = 10.0):
        self.base_url = (base_url or os.getenv("P4_SERVICE_URL", "http://localhost:5004")).rstrip("/")
        self.timeout = timeout

    def check_eligibility(self, scheme_id: str, applicant_details: dict[str, Any]) -> dict[str, Any]:
        resp = requests.post(
            f"{self.base_url}/api/eligibility",
            json={"scheme_id": scheme_id, "applicant_details": applicant_details},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def submit_application(self, application: dict[str, Any]) -> dict[str, Any]:
        resp = requests.post(
            f"{self.base_url}/api/applications",
            json=application,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def get_status(self, application_id: str) -> dict[str, Any]:
        resp = requests.get(
            f"{self.base_url}/api/applications/{application_id}/status",
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def get_applications_for_phone(self, phone: str) -> list[dict[str, Any]]:
        resp = requests.get(
            f"{self.base_url}/api/applications",
            params={"phone": phone},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return list(resp.json().get("applications") or [])


def handle_payload(payload: dict[str, Any], service: DepartmentService | None = None) -> dict[str, Any]:
    """Run P2's conversation handler wired directly to P4's LocalP4Tools (or HttpP4Tools if P4_SERVICE_URL is set)."""
    p4_url = os.getenv("P4_SERVICE_URL", "").strip()
    tools = HttpP4Tools(p4_url) if (p4_url and service is None) else LocalP4Tools(service)
    return p2_api.handle_payload(payload, p4_tools=tools)


def handle_message(session: CitizenSession, message: IncomingMessage) -> dict[str, Any]:
    """P1 P2_AGENT_MODULE entrypoint: P2_AGENT_MODULE=p4_department.p2_adapter:handle_message."""
    payload = {
        "phone": session.phone,
        "message": message.to_agent_dict(),
        "session": session.to_dict(),
    }
    return handle_payload(payload)
