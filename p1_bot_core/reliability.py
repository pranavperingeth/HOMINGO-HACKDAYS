"""Reliability utilities: phone normalization, PII masking, logging, and exponential-backoff retries."""
import logging
import random
import re
import time
from typing import Callable, Iterable, TypeVar

import requests

T = TypeVar("T")


class TransientError(Exception):
    """Raised when an external call fails with a retryable condition (429, 5xx, network timeout)."""


class PermanentError(Exception):
    """Raised when an external call fails with a non-retryable client/config error."""


def normalize_phone(raw: str) -> str:
    """Normalize WhatsApp phone numbers (e.g. 'whatsapp:+91 98765-43210') into E.164 format."""
    if not raw:
        return ""
    cleaned = raw.strip()
    if cleaned.lower().startswith("whatsapp:"):
        cleaned = cleaned[len("whatsapp:"):]
    cleaned = re.sub(r"[\s\-()]+", "", cleaned)
    if cleaned and not cleaned.startswith("+"):
        cleaned = "+" + cleaned
    return cleaned


def mask_phone(phone: str) -> str:
    """Mask middle digits of a phone number for safe log output."""
    if len(phone) <= 6:
        return "***"
    return f"{phone[:3]}****{phone[-4:]}"


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure root logger for p1_bot_core with concise timestamps and module names."""
    logger = logging.getLogger("p1_bot_core")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        logger.addHandler(handler)
    logger.setLevel(level)
    return logger


def retry_with_backoff(
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.5,
    retry_on: tuple[type[BaseException], ...] = (TransientError, requests.RequestException, TimeoutError),
    logger: logging.Logger | None = None,
    op_name: str = "operation",
) -> T:
    """Execute `fn` with exponential backoff and small jitter on transient failures."""
    attempts = max(1, max_attempts)
    last_exc: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except retry_on as exc:
            last_exc = exc
            if attempt >= attempts:
                break
            delay = base_delay * (2 ** (attempt - 1)) + random.uniform(0, 0.1 * base_delay)
            if logger:
                logger.warning("%s failed (attempt %d/%d): %s; retrying in %.2fs", op_name, attempt, attempts, exc, delay)
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def raise_for_http_status(resp: requests.Response, op_name: str = "HTTP request") -> None:
    """Classify HTTP responses into TransientError (429/5xx) vs PermanentError (4xx)."""
    if 200 <= resp.status_code < 300:
        return
    snippet = (resp.text or "")[:300]
    if resp.status_code == 429 or resp.status_code >= 500:
        raise TransientError(f"{op_name} got HTTP {resp.status_code}: {snippet}")
    raise PermanentError(f"{op_name} got HTTP {resp.status_code}: {snippet}")


def safe_str_list(items: Iterable[str]) -> list[str]:
    return [str(x) for x in items if x is not None]
