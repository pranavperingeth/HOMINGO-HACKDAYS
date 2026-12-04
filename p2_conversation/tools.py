"""P2's replaceable boundary to P4's rule and department services."""
from typing import Any, Protocol


class ToolUnavailable(RuntimeError):
    """Raised when P4's service has not been connected."""


class P4Tools(Protocol):
    def check_eligibility(self, scheme_id: str, applicant_details: dict[str, Any]) -> dict[str, Any]:
        """Return {"eligible": bool | None, "reasons": list[str]} from P4's rules."""

    def submit_application(self, application: dict[str, Any]) -> dict[str, Any]:
        """Accept application data without server-owned fields; return {"application_id": str}."""

    def get_status(self, application_id: str) -> dict[str, Any]:
        """Return {"status": str, "reason": str | None} from the department service."""


class UnavailableP4Tools:
    def check_eligibility(self, scheme_id: str, applicant_details: dict[str, Any]) -> dict[str, Any]:
        raise ToolUnavailable("P4 eligibility service is not configured")

    def submit_application(self, application: dict[str, Any]) -> dict[str, Any]:
        raise ToolUnavailable("P4 submission service is not configured")

    def get_status(self, application_id: str) -> dict[str, Any]:
        raise ToolUnavailable("P4 status service is not configured")


P4_TOOLS: P4Tools = UnavailableP4Tools()
