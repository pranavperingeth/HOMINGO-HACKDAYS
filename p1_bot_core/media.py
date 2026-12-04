"""Local media storage and safe file naming for WhatsApp document photos and attachments."""
import hashlib
import mimetypes
from pathlib import Path
import re

from p1_bot_core.models import MediaAttachment
from p1_bot_core.reliability import PermanentError, normalize_phone

MIME_EXTENSION_MAP = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
}


def infer_extension(mime_type: str | None, filename: str | None = None) -> str:
    """Pick a safe file extension from MIME type or original filename."""
    if mime_type:
        base_mime = mime_type.split(";")[0].strip().lower()
        if base_mime in MIME_EXTENSION_MAP:
            return MIME_EXTENSION_MAP[base_mime]
        guessed = mimetypes.guess_extension(base_mime)
        if guessed:
            return guessed
    if filename:
        suffix = Path(filename).suffix.lower()
        if re.fullmatch(r"\.[a-z0-9]{1,5}", suffix):
            return suffix
    return ".bin"


def safe_token(value: str, fallback: str = "file") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value or "").strip("._-")
    return cleaned[:64] or fallback


class MediaStore:
    """Persists downloaded WhatsApp media bytes onto disk in phone-scoped directories."""

    def __init__(self, root_dir: str, max_bytes: int = 16 * 1024 * 1024):
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes

    def _citizen_dir(self, phone: str) -> Path:
        norm = normalize_phone(phone) or "unknown"
        digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
        folder = self.root_dir / digest
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def save_bytes(
        self,
        *,
        phone: str,
        message_id: str,
        data: bytes,
        mime_type: str | None = None,
        media_id: str | None = None,
        url: str | None = None,
        original_filename: str | None = None,
    ) -> MediaAttachment:
        if len(data) > self.max_bytes:
            raise PermanentError(f"Media exceeds max size ({len(data)} > {self.max_bytes} bytes)")
        if not data:
            raise PermanentError("Downloaded media payload is empty")

        ext = infer_extension(mime_type, original_filename)
        filename = f"{safe_token(message_id, 'msg')}{ext}"
        dest = self._citizen_dir(phone) / filename
        dest.write_bytes(data)

        return MediaAttachment(
            media_id=media_id,
            url=url,
            mime_type=mime_type,
            local_path=str(dest.resolve()),
            filename=filename,
            size_bytes=len(data),
        )
