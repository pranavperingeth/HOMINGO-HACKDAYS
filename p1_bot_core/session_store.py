"""SQLite-backed per-citizen session store, idempotency deduplication, and notification log."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading
from typing import Iterator

from p1_bot_core.models import CitizenSession, utc_now_iso
from p1_bot_core.reliability import normalize_phone

MAX_HISTORY_TURNS = 30


class SessionStore:
    """Thread-safe persistent store for citizen sessions, deduplicated message/event IDs, and notifications."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._db_lock = threading.Lock()
        self._phone_locks_guard = threading.Lock()
        self._phone_locks: dict[str, threading.Lock] = {}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._db_lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    phone TEXT PRIMARY KEY,
                    application_id TEXT,
                    stage TEXT NOT NULL DEFAULT 'idle',
                    data TEXT NOT NULL,
                    last_user_msg_at TEXT,
                    last_bot_msg_at TEXT,
                    reminder_count INTEGER NOT NULL DEFAULT 0,
                    last_reminder_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_app_id ON sessions(application_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_stage ON sessions(stage);

                CREATE TABLE IF NOT EXISTS dedup_events (
                    provider TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (provider, event_id)
                );

                CREATE TABLE IF NOT EXISTS notification_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT,
                    application_id TEXT,
                    phone TEXT NOT NULL,
                    new_status TEXT NOT NULL,
                    delivery_status TEXT NOT NULL,
                    provider_message_id TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    @contextmanager
    def phone_lock(self, phone: str) -> Iterator[None]:
        """Serialize message processing per citizen phone number."""
        key = normalize_phone(phone) or phone
        with self._phone_locks_guard:
            lock = self._phone_locks.setdefault(key, threading.Lock())
        lock.acquire()
        try:
            yield
        finally:
            lock.release()

    def claim_event(self, provider: str, event_id: str) -> bool:
        """Atomically record (provider, event_id). Returns True if new, False if already processed."""
        if not event_id:
            return True
        now = utc_now_iso()
        with self._db_lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO dedup_events (provider, event_id, created_at) VALUES (?, ?, ?)",
                (provider, event_id, now),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def get(self, phone: str) -> CitizenSession | None:
        key = normalize_phone(phone)
        with self._db_lock:
            row = self._conn.execute("SELECT data FROM sessions WHERE phone = ?", (key,)).fetchone()
        if not row:
            return None
        return CitizenSession.from_dict(json.loads(row["data"]))

    def get_or_create(self, phone: str) -> CitizenSession:
        key = normalize_phone(phone)
        existing = self.get(key)
        if existing is not None:
            return existing
        session = CitizenSession(phone=key)
        self.save(session)
        return session

    def save(self, session: CitizenSession) -> CitizenSession:
        session.phone = normalize_phone(session.phone)
        if len(session.history) > MAX_HISTORY_TURNS:
            session.history = session.history[-MAX_HISTORY_TURNS:]
        session.updated_at = utc_now_iso()
        payload = json.dumps(session.to_dict(), ensure_ascii=False)
        with self._db_lock:
            self._conn.execute(
                """
                INSERT INTO sessions (
                    phone, application_id, stage, data,
                    last_user_msg_at, last_bot_msg_at,
                    reminder_count, last_reminder_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(phone) DO UPDATE SET
                    application_id = excluded.application_id,
                    stage = excluded.stage,
                    data = excluded.data,
                    last_user_msg_at = excluded.last_user_msg_at,
                    last_bot_msg_at = excluded.last_bot_msg_at,
                    reminder_count = excluded.reminder_count,
                    last_reminder_at = excluded.last_reminder_at,
                    updated_at = excluded.updated_at
                """,
                (
                    session.phone,
                    session.application_id,
                    session.stage,
                    payload,
                    session.last_user_msg_at,
                    session.last_bot_msg_at,
                    session.reminder_count,
                    session.last_reminder_at,
                    session.created_at,
                    session.updated_at,
                ),
            )
            self._conn.commit()
        return session

    def reset(self, phone: str) -> CitizenSession:
        key = normalize_phone(phone)
        fresh = CitizenSession(phone=key)
        return self.save(fresh)

    def find_phone_by_application(self, application_id: str) -> str | None:
        if not application_id:
            return None
        with self._db_lock:
            row = self._conn.execute(
                "SELECT phone FROM sessions WHERE application_id = ? ORDER BY updated_at DESC LIMIT 1",
                (application_id,),
            ).fetchone()
        return row["phone"] if row else None

    def list_idle_sessions(self, cutoff_iso: str, max_reminders: int) -> list[CitizenSession]:
        """Return mid-flow sessions whose last user activity (and last reminder) is older than cutoff_iso."""
        with self._db_lock:
            rows = self._conn.execute(
                """
                SELECT data FROM sessions
                WHERE stage NOT IN ('idle', 'submitted', 'completed')
                  AND last_user_msg_at IS NOT NULL
                  AND last_user_msg_at <= ?
                  AND reminder_count < ?
                  AND (last_reminder_at IS NULL OR last_reminder_at <= ?)
                """,
                (cutoff_iso, max_reminders, cutoff_iso),
            ).fetchall()
        return [CitizenSession.from_dict(json.loads(r["data"])) for r in rows]

    def log_notification(
        self,
        *,
        event_id: str | None,
        application_id: str | None,
        phone: str,
        new_status: str,
        delivery_status: str,
        provider_message_id: str | None = None,
        error: str | None = None,
    ) -> None:
        with self._db_lock:
            self._conn.execute(
                """
                INSERT INTO notification_log (
                    event_id, application_id, phone, new_status,
                    delivery_status, provider_message_id, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    application_id,
                    normalize_phone(phone),
                    new_status,
                    delivery_status,
                    provider_message_id,
                    error,
                    utc_now_iso(),
                ),
            )
            self._conn.commit()

    def get_notifications(self, phone: str | None = None, application_id: str | None = None) -> list[dict]:
        clauses, params = [], []
        if phone:
            clauses.append("phone = ?")
            params.append(normalize_phone(phone))
        if application_id:
            clauses.append("application_id = ?")
            params.append(application_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._db_lock:
            rows = self._conn.execute(
                f"SELECT * FROM notification_log {where} ORDER BY id DESC", tuple(params)
            ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        with self._db_lock:
            self._conn.close()
