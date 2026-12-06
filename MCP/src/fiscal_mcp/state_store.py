"""SQLite-backed state store for Fiscal MCP authentication.

Stores only opaque SHA-256 fingerprints, integer TOTP counters, rate-limit
timestamps and expiry metadata — never plaintext tokens, keys or 6-digit codes.
Uses only Python's standard-library ``sqlite3`` module with WAL mode,
``synchronous=FULL``, ``busy_timeout=5000`` and ``BEGIN IMMEDIATE`` write
transactions serialized by a process-local lock.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = "1"
RATE_EVENT_RETENTION_SECONDS = 86_400.0
DEFAULT_LAST_SEEN_THROTTLE_SECONDS = 60

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS totp_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_counter INTEGER NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS panel_sessions (
    token_fingerprint TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    scopes_json TEXT NOT NULL,
    issued_at REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    absolute_expires_at REAL NOT NULL,
    revoked_at REAL
);

CREATE INDEX IF NOT EXISTS idx_panel_sessions_absolute_expires_at
    ON panel_sessions (absolute_expires_at);

CREATE TABLE IF NOT EXISTS write_windows (
    principal_fingerprint TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    opened_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_challenges (
    challenge_id TEXT PRIMARY KEY,
    poll_fingerprint TEXT NOT NULL,
    kind TEXT NOT NULL,
    principal_fingerprint TEXT NOT NULL,
    label TEXT NOT NULL,
    intent TEXT NOT NULL,
    pairing_code TEXT NOT NULL,
    source TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    approved_at REAL
);

CREATE INDEX IF NOT EXISTS idx_auth_challenges_principal_expires
    ON auth_challenges (principal_fingerprint, expires_at);

CREATE TABLE IF NOT EXISTS auth_rate_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bucket TEXT NOT NULL,
    scope_key TEXT NOT NULL,
    occurred_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_rate_events_lookup
    ON auth_rate_events (bucket, scope_key, occurred_at);
"""


def _dt(timestamp: float) -> datetime:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc)


@dataclass(slots=True)
class StoredPanelSession:
    token_fingerprint: str
    label: str
    scopes: tuple[str, ...]
    issued_at: datetime
    last_seen_at: datetime
    absolute_expires_at: datetime
    revoked_at: datetime | None = None


@dataclass(slots=True)
class StoredWriteWindow:
    principal_fingerprint: str
    label: str
    opened_at: datetime
    expires_at: datetime


@dataclass(slots=True)
class StoredChallenge:
    challenge_id: str
    poll_fingerprint: str
    kind: str
    principal_fingerprint: str
    label: str
    intent: str
    pairing_code: str
    source: str
    failed_attempts: int
    created_at: datetime
    expires_at: datetime
    approved_at: datetime | None = None


class AuthStateStore:
    """Thread-safe, crash-safe SQLite store for Fiscal MCP auth state."""

    def __init__(
        self,
        db_path: str | Path = ":memory:",
        *,
        last_seen_throttle_seconds: int = DEFAULT_LAST_SEEN_THROTTLE_SECONDS,
    ) -> None:
        self.db_path = str(db_path)
        self._is_memory = self.db_path == ":memory:" or self.db_path.startswith("file::memory:")
        self.last_seen_throttle_seconds = max(0, int(last_seen_throttle_seconds))
        self._lock = threading.RLock()
        if not self._is_memory:
            path = Path(self.db_path)
            path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            self.db_path,
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout = 5000")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = FULL")
            with self.write_transaction() as conn:
                for statement in SCHEMA_SQL.strip().split(";"):
                    sql = statement.strip()
                    if sql:
                        conn.execute(sql)
                conn.execute(
                    "INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                    (SCHEMA_VERSION,),
                )
            self._enforce_file_permissions()

    def _enforce_file_permissions(self) -> None:
        if self._is_memory:
            return
        for suffix in ("", "-wal", "-shm"):
            target = f"{self.db_path}{suffix}"
            if os.path.exists(target):
                os.chmod(target, 0o600)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            yield self._conn

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
            else:
                if self._conn.in_transaction:
                    self._conn.execute("COMMIT")

    @staticmethod
    def prune(conn: sqlite3.Connection, now_ts: float) -> None:
        conn.execute("DELETE FROM auth_challenges WHERE expires_at <= ?", (now_ts,))
        conn.execute(
            "DELETE FROM auth_rate_events WHERE occurred_at <= ?",
            (now_ts - RATE_EVENT_RETENTION_SECONDS,),
        )
        conn.execute("DELETE FROM write_windows WHERE expires_at <= ?", (now_ts,))
        conn.execute("DELETE FROM panel_sessions WHERE absolute_expires_at <= ?", (now_ts,))

    # -- Rate-limit events -------------------------------------------------

    @staticmethod
    def count_rate_events(
        conn: sqlite3.Connection,
        *,
        bucket: str,
        scope_key: str,
        since_ts: float,
    ) -> int:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM auth_rate_events "
            "WHERE bucket = ? AND scope_key = ? AND occurred_at > ?",
            (bucket, scope_key, since_ts),
        ).fetchone()
        return int(row["cnt"]) if row is not None else 0

    @staticmethod
    def record_rate_event(
        conn: sqlite3.Connection,
        *,
        bucket: str,
        scope_key: str,
        occurred_at: float,
    ) -> None:
        conn.execute(
            "INSERT INTO auth_rate_events (bucket, scope_key, occurred_at) VALUES (?, ?, ?)",
            (bucket, scope_key, occurred_at),
        )

    # -- TOTP replay protection --------------------------------------------

    @staticmethod
    def get_last_totp_counter(conn: sqlite3.Connection) -> int | None:
        row = conn.execute("SELECT last_counter FROM totp_state WHERE id = 1").fetchone()
        return int(row["last_counter"]) if row is not None else None

    @staticmethod
    def set_last_totp_counter(conn: sqlite3.Connection, counter: int, updated_at: float) -> None:
        conn.execute(
            "INSERT INTO totp_state (id, last_counter, updated_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET last_counter = excluded.last_counter, updated_at = excluded.updated_at",
            (counter, updated_at),
        )

    # -- Panel sessions ----------------------------------------------------

    @staticmethod
    def _panel_session_from_row(row: sqlite3.Row) -> StoredPanelSession:
        raw_scopes = json.loads(str(row["scopes_json"]))
        return StoredPanelSession(
            token_fingerprint=str(row["token_fingerprint"]),
            label=str(row["label"]),
            scopes=tuple(str(item) for item in raw_scopes),
            issued_at=_dt(float(row["issued_at"])),
            last_seen_at=_dt(float(row["last_seen_at"])),
            absolute_expires_at=_dt(float(row["absolute_expires_at"])),
            revoked_at=_dt(float(row["revoked_at"])) if row["revoked_at"] is not None else None,
        )

    @staticmethod
    def insert_panel_session(
        conn: sqlite3.Connection,
        *,
        token_fingerprint: str,
        label: str,
        scopes: tuple[str, ...],
        issued_at: float,
        last_seen_at: float,
        absolute_expires_at: float,
    ) -> StoredPanelSession:
        scopes_json = json.dumps(list(scopes), separators=(",", ":"))
        conn.execute(
            "INSERT INTO panel_sessions "
            "(token_fingerprint, label, scopes_json, issued_at, last_seen_at, absolute_expires_at, revoked_at) "
            "VALUES (?, ?, ?, ?, ?, ?, NULL)",
            (token_fingerprint, label, scopes_json, issued_at, last_seen_at, absolute_expires_at),
        )
        return StoredPanelSession(
            token_fingerprint=token_fingerprint,
            label=label,
            scopes=scopes,
            issued_at=_dt(issued_at),
            last_seen_at=_dt(last_seen_at),
            absolute_expires_at=_dt(absolute_expires_at),
            revoked_at=None,
        )

    def resolve_panel_session(
        self,
        token_fingerprint: str,
        *,
        now_ts: float,
        idle_seconds: int,
    ) -> StoredPanelSession | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT token_fingerprint, label, scopes_json, issued_at, last_seen_at, absolute_expires_at, revoked_at "
                "FROM panel_sessions WHERE token_fingerprint = ?",
                (token_fingerprint,),
            ).fetchone()
            if row is None or row["revoked_at"] is not None:
                return None
            last_seen = float(row["last_seen_at"])
            absolute_expires = float(row["absolute_expires_at"])
            if now_ts >= absolute_expires or now_ts >= last_seen + idle_seconds:
                return None
            if now_ts - last_seen >= self.last_seen_throttle_seconds:
                with self.write_transaction() as conn:
                    fresh = conn.execute(
                        "SELECT token_fingerprint, label, scopes_json, issued_at, last_seen_at, absolute_expires_at, revoked_at "
                        "FROM panel_sessions WHERE token_fingerprint = ?",
                        (token_fingerprint,),
                    ).fetchone()
                    if fresh is None or fresh["revoked_at"] is not None:
                        return None
                    fresh_last_seen = float(fresh["last_seen_at"])
                    fresh_abs = float(fresh["absolute_expires_at"])
                    if now_ts >= fresh_abs or now_ts >= fresh_last_seen + idle_seconds:
                        return None
                    if now_ts > fresh_last_seen:
                        conn.execute(
                            "UPDATE panel_sessions SET last_seen_at = ? "
                            "WHERE token_fingerprint = ? AND revoked_at IS NULL",
                            (now_ts, token_fingerprint),
                        )
                        fresh_last_seen = now_ts
                    row = fresh
                    last_seen = fresh_last_seen
                return StoredPanelSession(
                    token_fingerprint=str(row["token_fingerprint"]),
                    label=str(row["label"]),
                    scopes=tuple(str(item) for item in json.loads(str(row["scopes_json"]))),
                    issued_at=_dt(float(row["issued_at"])),
                    last_seen_at=_dt(last_seen),
                    absolute_expires_at=_dt(float(row["absolute_expires_at"])),
                    revoked_at=None,
                )
            return self._panel_session_from_row(row)

    def revoke_panel_session(self, token_fingerprint: str, *, now_ts: float) -> bool:
        with self.write_transaction() as conn:
            self.prune(conn, now_ts)
            cursor = conn.execute(
                "UPDATE panel_sessions SET revoked_at = ? "
                "WHERE token_fingerprint = ? AND revoked_at IS NULL",
                (now_ts, token_fingerprint),
            )
            return cursor.rowcount > 0

    # -- Write windows -----------------------------------------------------

    @staticmethod
    def _write_window_from_row(row: sqlite3.Row) -> StoredWriteWindow:
        return StoredWriteWindow(
            principal_fingerprint=str(row["principal_fingerprint"]),
            label=str(row["label"]),
            opened_at=_dt(float(row["opened_at"])),
            expires_at=_dt(float(row["expires_at"])),
        )

    @staticmethod
    def upsert_write_window(
        conn: sqlite3.Connection,
        *,
        principal_fingerprint: str,
        label: str,
        opened_at: float,
        expires_at: float,
    ) -> StoredWriteWindow:
        conn.execute(
            "INSERT INTO write_windows (principal_fingerprint, label, opened_at, expires_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(principal_fingerprint) DO UPDATE SET "
            "label = excluded.label, opened_at = excluded.opened_at, expires_at = excluded.expires_at",
            (principal_fingerprint, label, opened_at, expires_at),
        )
        return StoredWriteWindow(
            principal_fingerprint=principal_fingerprint,
            label=label,
            opened_at=_dt(opened_at),
            expires_at=_dt(expires_at),
        )

    def get_active_write_window(
        self,
        principal_fingerprint: str,
        *,
        now_ts: float,
    ) -> StoredWriteWindow | None:
        with self.read_connection() as conn:
            row = conn.execute(
                "SELECT principal_fingerprint, label, opened_at, expires_at "
                "FROM write_windows WHERE principal_fingerprint = ? AND expires_at > ?",
                (principal_fingerprint, now_ts),
            ).fetchone()
            return self._write_window_from_row(row) if row is not None else None

    @staticmethod
    def get_write_window_in_tx(
        conn: sqlite3.Connection,
        principal_fingerprint: str,
    ) -> StoredWriteWindow | None:
        row = conn.execute(
            "SELECT principal_fingerprint, label, opened_at, expires_at "
            "FROM write_windows WHERE principal_fingerprint = ?",
            (principal_fingerprint,),
        ).fetchone()
        return AuthStateStore._write_window_from_row(row) if row is not None else None

    # -- Auth challenges ---------------------------------------------------

    @staticmethod
    def _challenge_from_row(row: sqlite3.Row) -> StoredChallenge:
        return StoredChallenge(
            challenge_id=str(row["challenge_id"]),
            poll_fingerprint=str(row["poll_fingerprint"]),
            kind=str(row["kind"]),
            principal_fingerprint=str(row["principal_fingerprint"]),
            label=str(row["label"]),
            intent=str(row["intent"]),
            pairing_code=str(row["pairing_code"]),
            source=str(row["source"]),
            failed_attempts=int(row["failed_attempts"]),
            created_at=_dt(float(row["created_at"])),
            expires_at=_dt(float(row["expires_at"])),
            approved_at=_dt(float(row["approved_at"])) if row["approved_at"] is not None else None,
        )

    @staticmethod
    def replace_pending_challenge(
        conn: sqlite3.Connection,
        *,
        challenge_id: str,
        poll_fingerprint: str,
        kind: str,
        principal_fingerprint: str,
        label: str,
        intent: str,
        pairing_code: str,
        source: str,
        created_at: float,
        expires_at: float,
    ) -> StoredChallenge:
        conn.execute(
            "DELETE FROM auth_challenges WHERE principal_fingerprint = ? AND approved_at IS NULL",
            (principal_fingerprint,),
        )
        conn.execute(
            "INSERT INTO auth_challenges "
            "(challenge_id, poll_fingerprint, kind, principal_fingerprint, label, intent, "
            "pairing_code, source, failed_attempts, created_at, expires_at, approved_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, NULL)",
            (
                challenge_id,
                poll_fingerprint,
                kind,
                principal_fingerprint,
                label,
                intent,
                pairing_code,
                source,
                created_at,
                expires_at,
            ),
        )
        return StoredChallenge(
            challenge_id=challenge_id,
            poll_fingerprint=poll_fingerprint,
            kind=kind,
            principal_fingerprint=principal_fingerprint,
            label=label,
            intent=intent,
            pairing_code=pairing_code,
            source=source,
            failed_attempts=0,
            created_at=_dt(created_at),
            expires_at=_dt(expires_at),
            approved_at=None,
        )

    @staticmethod
    def get_challenge_in_tx(conn: sqlite3.Connection, challenge_id: str) -> StoredChallenge | None:
        row = conn.execute(
            "SELECT challenge_id, poll_fingerprint, kind, principal_fingerprint, label, intent, "
            "pairing_code, source, failed_attempts, created_at, expires_at, approved_at "
            "FROM auth_challenges WHERE challenge_id = ?",
            (challenge_id,),
        ).fetchone()
        return AuthStateStore._challenge_from_row(row) if row is not None else None

    def get_challenge(self, challenge_id: str) -> StoredChallenge | None:
        with self.read_connection() as conn:
            return self.get_challenge_in_tx(conn, challenge_id)

    def list_pending_challenges(
        self,
        *,
        now_ts: float,
        max_failed_attempts: int,
    ) -> list[StoredChallenge]:
        with self.read_connection() as conn:
            rows = conn.execute(
                "SELECT challenge_id, poll_fingerprint, kind, principal_fingerprint, label, intent, "
                "pairing_code, source, failed_attempts, created_at, expires_at, approved_at "
                "FROM auth_challenges "
                "WHERE kind = 'write_window' AND approved_at IS NULL AND expires_at > ? AND failed_attempts < ? "
                "ORDER BY created_at ASC",
                (now_ts, max_failed_attempts),
            ).fetchall()
            return [self._challenge_from_row(row) for row in rows]

    @staticmethod
    def increment_challenge_failure(conn: sqlite3.Connection, challenge_id: str) -> int:
        conn.execute(
            "UPDATE auth_challenges SET failed_attempts = failed_attempts + 1 WHERE challenge_id = ?",
            (challenge_id,),
        )
        row = conn.execute(
            "SELECT failed_attempts FROM auth_challenges WHERE challenge_id = ?",
            (challenge_id,),
        ).fetchone()
        return int(row["failed_attempts"]) if row is not None else 0

    @staticmethod
    def mark_challenge_approved(
        conn: sqlite3.Connection,
        challenge_id: str,
        approved_at: float,
    ) -> None:
        conn.execute(
            "UPDATE auth_challenges SET approved_at = ? WHERE challenge_id = ?",
            (approved_at, challenge_id),
        )
