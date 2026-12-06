"""Credential, SQLite-backed panel session and write-window enforcement.

Three credentials are accepted at the Fiscal MCP boundary:
1. Desktop panel session (``Authorization: Session <token>``) issued by
   ``POST /auth/panel/login`` after one 6-digit TOTP check. Fixed read-only
   scopes (``read:reports``, ``read:ledger``, ``export:reports``), 7-day idle /
   30-day absolute lifetime, persisted in SQLite and revocable via logout.
2. Agent long-lived key (``FISCAL_MCP_AGENT_KEY``, ``Authorization: Bearer``)
   with fixed scopes ``read:reports, read:ledger, export:reports, stage:imports``
   (never ``commit:imports``). Zero TOTP for reads, exports and staging; writes
   require an owner-approved 60-minute ``write_window`` persisted in SQLite.
3. Break-glass key (``FISCAL_MCP_BREAK_GLASS_KEY``) with all five scopes for
   manual emergency access, plus optional ``FISCAL_MCP_API_KEY`` compatibility
   for local development/stdio tests.

Plaintext tokens, keys and TOTP codes are never persisted.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from .contracts import Scope
from .errors import FiscalMCPError, missing_scope
from .state_store import AuthStateStore, StoredChallenge, StoredWriteWindow

PANEL_SCOPES: frozenset[Scope] = frozenset(
    {Scope.READ_REPORTS, Scope.READ_LEDGER, Scope.EXPORT_REPORTS}
)
AGENT_SCOPES: frozenset[Scope] = frozenset(
    {Scope.READ_REPORTS, Scope.READ_LEDGER, Scope.EXPORT_REPORTS, Scope.STAGE_IMPORTS}
)

DEFAULT_PANEL_IDLE_SECONDS = 604_800  # 7 days
DEFAULT_PANEL_ABSOLUTE_SECONDS = 2_592_000  # 30 days
DEFAULT_WRITE_WINDOW_SECONDS = 3_600  # 60 minutes
DEFAULT_CHALLENGE_SECONDS = 600  # 10 minutes

PANEL_LOGIN_FAIL_SOURCE_LIMIT = 5
PANEL_LOGIN_FAIL_SOURCE_WINDOW_SECONDS = 300  # 5 minutes
PANEL_LOGIN_FAIL_GLOBAL_LIMIT = 20
PANEL_LOGIN_FAIL_GLOBAL_WINDOW_SECONDS = 600  # 10 minutes

CHALLENGE_CREATE_LIMIT = 5
CHALLENGE_CREATE_WINDOW_SECONDS = 900  # 15 minutes
CHALLENGE_APPROVE_FAIL_SOURCE_LIMIT = 5
CHALLENGE_APPROVE_FAIL_SOURCE_WINDOW_SECONDS = 300  # 5 minutes
MAX_FAILED_PER_CHALLENGE = 5

BUCKET_PANEL_LOGIN_SOURCE = "panel_login_fail_source"
BUCKET_PANEL_LOGIN_GLOBAL = "panel_login_fail_global"
BUCKET_CHALLENGE_CREATE = "challenge_create"
BUCKET_CHALLENGE_APPROVE_SOURCE = "challenge_approve_fail_source"

PAIRING_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
WRITE_WINDOW_KINDS = {"write_window", "operation"}  # "operation" is the legacy name
KEY_KINDS = {"agent", "break_glass", "legacy"}


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _totp_digest(secret: str, counter: int) -> bytes:
    normalized = "".join(secret.split()).upper()
    normalized += "=" * (-len(normalized) % 8)
    try:
        raw_secret = base64.b32decode(normalized, casefold=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ValueError("FISCAL_MCP_TOTP_SECRET must be base32") from exc
    return hmac.new(raw_secret, counter.to_bytes(8, "big"), hashlib.sha1).digest()


def totp_counter(
    secret: str | None, code: str, *, now: datetime | None = None, window: int = 1
) -> int | None:
    """Return the 30-second time step a valid 6-digit TOTP code belongs to."""

    if not secret or not isinstance(code, str) or not code.isdigit() or len(code) != 6:
        return None
    current = now or datetime.now(timezone.utc)
    counter = int(current.timestamp()) // 30
    try:
        for offset in range(-window, window + 1):
            digest = _totp_digest(secret, counter + offset)
            number = (
                int.from_bytes(digest[digest[-1] & 0x0F :][:4], "big") & 0x7FFFFFFF
            ) % 1_000_000
            if hmac.compare_digest(f"{number:06d}", code):
                return counter + offset
    except ValueError:
        return None
    return None


def verify_totp(
    secret: str | None, code: str, *, now: datetime | None = None, window: int = 1
) -> bool:
    """Verify a Google Authenticator-compatible 6-digit TOTP code."""

    return totp_counter(secret, code, now=now, window=window) is not None


@dataclass(slots=True)
class ApiKeyRecord:
    fingerprint: str
    scopes: frozenset[Scope]
    label: str = ""
    key_kind: str = "legacy"
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def usable(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        return self.revoked_at is None and (self.expires_at is None or self.expires_at > now)

    def as_metadata(self) -> dict[str, object]:
        return {
            "fingerprint": self.fingerprint,
            "label": self.label,
            "key_kind": self.key_kind,
            "scopes": sorted(scope.value for scope in self.scopes),
            "created_at": self.created_at.isoformat(),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "revoked_at": self.revoked_at.isoformat() if self.revoked_at else None,
        }


class ApiKeyRegistry:
    """Resolve and validate bearer keys without persisting key plaintext."""

    def __init__(self) -> None:
        self._records: dict[str, ApiKeyRecord] = {}

    def register(
        self,
        key: str,
        scopes: Iterable[Scope | str],
        *,
        label: str = "",
        key_kind: str = "legacy",
        expires_at: datetime | None = None,
    ) -> ApiKeyRecord:
        if not isinstance(key, str) or len(key) < 16:
            raise ValueError("API keys must be at least 16 characters")
        if key_kind not in KEY_KINDS:
            raise ValueError(f"Unsupported key_kind {key_kind!r}")
        parsed_scopes = frozenset(
            scope if isinstance(scope, Scope) else Scope(scope) for scope in scopes
        )
        effective_kind = "break_glass" if key_kind == "legacy" and label == "owner-break-glass" else key_kind
        if effective_kind == "agent":
            if Scope.COMMIT_IMPORTS in parsed_scopes:
                raise ValueError("Agent keys must never carry commit:imports scope")
            parsed_scopes = AGENT_SCOPES
        record = ApiKeyRecord(
            _fingerprint(key),
            parsed_scopes,
            label=label,
            key_kind=effective_kind,
            expires_at=expires_at,
        )
        self._records[record.fingerprint] = record
        return record

    def register_agent_key(
        self,
        key: str,
        *,
        label: str = "agent-key",
        expires_at: datetime | None = None,
    ) -> ApiKeyRecord:
        return self.register(
            key,
            AGENT_SCOPES,
            label=label,
            key_kind="agent",
            expires_at=expires_at,
        )

    def register_break_glass_key(
        self,
        key: str,
        *,
        label: str = "owner-break-glass",
        expires_at: datetime | None = None,
    ) -> ApiKeyRecord:
        return self.register(
            key,
            list(Scope),
            label=label,
            key_kind="break_glass",
            expires_at=expires_at,
        )

    def revoke(self, key: str) -> None:
        record = self._records.get(_fingerprint(key))
        if record is not None:
            record.revoked_at = datetime.now(timezone.utc)

    def resolve(self, key: str | None) -> ApiKeyRecord:
        if not key:
            raise FiscalMCPError("unauthorized", "A Fiscal MCP API key is required.")
        fingerprint = _fingerprint(key)
        record = self._records.get(fingerprint)
        if (
            record is None
            or not hmac.compare_digest(record.fingerprint, fingerprint)
            or not record.usable()
        ):
            raise FiscalMCPError("unauthorized", "The Fiscal MCP API key is invalid or revoked.")
        return record

    def require(self, key: str | None, scope: Scope) -> ApiKeyRecord:
        record = self.resolve(key)
        if scope not in record.scopes:
            raise missing_scope(scope.value)
        return record

    def metadata(self) -> list[dict[str, object]]:
        return [record.as_metadata() for record in self._records.values()]

    @classmethod
    def from_environment(cls) -> tuple[ApiKeyRegistry, str | None]:
        """Load Agent, Break-glass and optional local compatibility keys."""

        registry = cls()
        agent_key = os.environ.get("FISCAL_MCP_AGENT_KEY", "").strip() or None
        legacy_key = os.environ.get("FISCAL_MCP_API_KEY", "").strip() or None
        break_glass = os.environ.get("FISCAL_MCP_BREAK_GLASS_KEY", "").strip() or None

        configured = [value for value in (agent_key, legacy_key, break_glass) if value]
        if len(configured) != len(set(configured)):
            raise ValueError(
                "FISCAL_MCP_AGENT_KEY, FISCAL_MCP_BREAK_GLASS_KEY and FISCAL_MCP_API_KEY must be distinct"
            )

        if agent_key:
            registry.register_agent_key(agent_key, label="agent-key")
        if legacy_key:
            raw_scopes = os.environ.get(
                "FISCAL_MCP_API_SCOPES",
                ",".join(scope.value for scope in Scope if scope is not Scope.COMMIT_IMPORTS),
            )
            scopes = [Scope(value.strip()) for value in raw_scopes.split(",") if value.strip()]
            registry.register(legacy_key, scopes, label="legacy-environment", key_kind="legacy")
        if break_glass:
            registry.register_break_glass_key(break_glass, label="owner-break-glass")
        return registry, legacy_key or agent_key


@dataclass(slots=True)
class AuthSession:
    token_fingerprint: str
    scopes: frozenset[Scope]
    label: str
    issued_at: datetime
    last_seen_at: datetime
    absolute_expires_at: datetime

    def as_metadata(self, *, idle_seconds: int) -> dict[str, object]:
        idle_expires_at = self.last_seen_at + timedelta(seconds=idle_seconds)
        return {
            "label": self.label,
            "scopes": sorted(scope.value for scope in self.scopes),
            "issued_at": self.issued_at.isoformat(),
            "session_expires_at": min(idle_expires_at, self.absolute_expires_at).isoformat(),
            "absolute_expires_at": self.absolute_expires_at.isoformat(),
        }


class TotpSessionRegistry:
    """SQLite-backed TOTP boundary for desktop panel sessions and Agent write windows."""

    def __init__(
        self,
        secret: str | None,
        *,
        store: AuthStateStore | None = None,
        db_path: str | Path = ":memory:",
        panel_idle_seconds: int = DEFAULT_PANEL_IDLE_SECONDS,
        panel_absolute_seconds: int = DEFAULT_PANEL_ABSOLUTE_SECONDS,
        write_window_seconds: int = DEFAULT_WRITE_WINDOW_SECONDS,
        challenge_seconds: int = DEFAULT_CHALLENGE_SECONDS,
        last_seen_throttle_seconds: int = 60,
    ) -> None:
        self.secret = secret.strip() if isinstance(secret, str) and secret.strip() else None
        if self.secret:
            _totp_digest(self.secret, 0)
        self.panel_idle_seconds = int(panel_idle_seconds)
        self.panel_absolute_seconds = int(panel_absolute_seconds)
        self.write_window_seconds = int(write_window_seconds)
        self.challenge_seconds = int(challenge_seconds)
        if store is not None:
            self.store = store
            self._owns_store = False
        else:
            self.store = AuthStateStore(
                db_path,
                last_seen_throttle_seconds=last_seen_throttle_seconds,
            )
            self._owns_store = True

    def close(self) -> None:
        if self._owns_store:
            self.store.close()

    @property
    def configured(self) -> bool:
        return self.secret is not None

    @staticmethod
    def _panel_token() -> str:
        return f"fiscal_panel_v1_{secrets.token_urlsafe(32)}"

    @staticmethod
    def _challenge_token() -> str:
        return f"fiscal_challenge_v1_{secrets.token_urlsafe(24)}"

    # -- Desktop panel TOTP login / logout / session -----------------------

    def panel_login(
        self,
        code: object,
        *,
        source: str = "unknown",
        label: str = "owner-panel",
        now: datetime | None = None,
    ) -> dict[str, object]:
        if not self.configured:
            raise FiscalMCPError("totp_unconfigured", "Authenticator login is not configured.")
        current = now or datetime.now(timezone.utc)
        now_ts = current.timestamp()
        pending_error: FiscalMCPError | None = None
        token = ""
        session: AuthSession | None = None

        with self.store.write_transaction() as conn:
            self.store.prune(conn, now_ts)
            source_fails = self.store.count_rate_events(
                conn,
                bucket=BUCKET_PANEL_LOGIN_SOURCE,
                scope_key=source,
                since_ts=now_ts - PANEL_LOGIN_FAIL_SOURCE_WINDOW_SECONDS,
            )
            global_fails = self.store.count_rate_events(
                conn,
                bucket=BUCKET_PANEL_LOGIN_GLOBAL,
                scope_key="global",
                since_ts=now_ts - PANEL_LOGIN_FAIL_GLOBAL_WINDOW_SECONDS,
            )
            if (
                source_fails >= PANEL_LOGIN_FAIL_SOURCE_LIMIT
                or global_fails >= PANEL_LOGIN_FAIL_GLOBAL_LIMIT
            ):
                raise FiscalMCPError(
                    "auth_rate_limited",
                    "Too many login attempts; try again later.",
                )
            counter = (
                totp_counter(self.secret, code, now=current)
                if isinstance(code, str)
                else None
            )
            if counter is None:
                self.store.record_rate_event(
                    conn,
                    bucket=BUCKET_PANEL_LOGIN_SOURCE,
                    scope_key=source,
                    occurred_at=now_ts,
                )
                self.store.record_rate_event(
                    conn,
                    bucket=BUCKET_PANEL_LOGIN_GLOBAL,
                    scope_key="global",
                    occurred_at=now_ts,
                )
                pending_error = FiscalMCPError(
                    "invalid_totp", "The Authenticator code is invalid or expired."
                )
            else:
                last_counter = self.store.get_last_totp_counter(conn)
                if last_counter is not None and counter <= last_counter:
                    raise FiscalMCPError(
                        "totp_reused",
                        "This Authenticator code was already used; wait for the next code.",
                    )
                self.store.set_last_totp_counter(conn, counter, now_ts)
                token = self._panel_token()
                scopes_tuple = tuple(sorted(scope.value for scope in PANEL_SCOPES))
                stored = self.store.insert_panel_session(
                    conn,
                    token_fingerprint=_fingerprint(token),
                    label=label[:120] or "owner-panel",
                    scopes=scopes_tuple,
                    issued_at=now_ts,
                    last_seen_at=now_ts,
                    absolute_expires_at=now_ts + self.panel_absolute_seconds,
                )
                session = AuthSession(
                    token_fingerprint=stored.token_fingerprint,
                    scopes=PANEL_SCOPES,
                    label=stored.label,
                    issued_at=stored.issued_at,
                    last_seen_at=stored.last_seen_at,
                    absolute_expires_at=stored.absolute_expires_at,
                )

        if pending_error is not None:
            raise pending_error
        assert session is not None
        return {
            "session_token": token,
            **session.as_metadata(idle_seconds=self.panel_idle_seconds),
        }

    def panel_logout(self, token: str, *, now: datetime | None = None) -> dict[str, object]:
        now_ts = (now or datetime.now(timezone.utc)).timestamp()
        self.store.revoke_panel_session(_fingerprint(token), now_ts=now_ts)
        return {"status": "logged_out"}

    def resolve_panel_session(
        self,
        token: str | None,
        required_scope: Scope | None = None,
        *,
        now: datetime | None = None,
    ) -> AuthSession:
        if not token:
            raise FiscalMCPError(
                "session_expired",
                "The Fiscal panel session has expired; sign in again.",
            )
        now_ts = (now or datetime.now(timezone.utc)).timestamp()
        stored = self.store.resolve_panel_session(
            _fingerprint(token),
            now_ts=now_ts,
            idle_seconds=self.panel_idle_seconds,
        )
        if stored is None:
            raise FiscalMCPError(
                "session_expired",
                "The Fiscal panel session has expired; sign in again.",
            )
        parsed_scopes = frozenset(Scope(item) for item in stored.scopes) & PANEL_SCOPES
        session = AuthSession(
            token_fingerprint=stored.token_fingerprint,
            scopes=parsed_scopes,
            label=stored.label,
            issued_at=stored.issued_at,
            last_seen_at=stored.last_seen_at,
            absolute_expires_at=stored.absolute_expires_at,
        )
        if required_scope is not None and required_scope not in session.scopes:
            raise missing_scope(required_scope.value)
        return session

    def panel_session_metadata(
        self, token: str, *, now: datetime | None = None
    ) -> dict[str, object]:
        session = self.resolve_panel_session(token, now=now)
        return session.as_metadata(idle_seconds=self.panel_idle_seconds)

    # -- Agent write-window challenges -------------------------------------

    def create_write_window_challenge(
        self,
        *,
        principal_fingerprint: str,
        kind: object = "write_window",
        label: str = "agent",
        intent: str = "",
        source: str = "unknown",
        now: datetime | None = None,
    ) -> tuple[StoredChallenge, str]:
        if not self.configured:
            raise FiscalMCPError("totp_unconfigured", "Authenticator approval is not configured.")
        if not isinstance(kind, str):
            raise FiscalMCPError("invalid_challenge", "Challenge kind must be write_window.")
        if kind == "session":
            raise FiscalMCPError(
                "session_challenge_disabled",
                "Session challenges are disabled; use the Agent key or panel login.",
            )
        if kind not in WRITE_WINDOW_KINDS:
            raise FiscalMCPError("invalid_challenge", "Challenge kind must be write_window.")
        current = now or datetime.now(timezone.utc)
        now_ts = current.timestamp()

        with self.store.write_transaction() as conn:
            self.store.prune(conn, now_ts)
            created_count = self.store.count_rate_events(
                conn,
                bucket=BUCKET_CHALLENGE_CREATE,
                scope_key=principal_fingerprint,
                since_ts=now_ts - CHALLENGE_CREATE_WINDOW_SECONDS,
            )
            if created_count >= CHALLENGE_CREATE_LIMIT:
                raise FiscalMCPError(
                    "too_many_pending",
                    "Too many write window requests; try again later.",
                )
            challenge_id = self._challenge_token()
            poll_token = self._challenge_token()
            pairing_code = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(4))
            clean_label = str(label).strip()[:120] or "agent"
            clean_intent = str(intent).strip()[:500]
            challenge = self.store.replace_pending_challenge(
                conn,
                challenge_id=challenge_id,
                poll_fingerprint=_fingerprint(poll_token),
                kind="write_window",
                principal_fingerprint=principal_fingerprint,
                label=clean_label,
                intent=clean_intent,
                pairing_code=pairing_code,
                source=source,
                created_at=now_ts,
                expires_at=now_ts + self.challenge_seconds,
            )
            self.store.record_rate_event(
                conn,
                bucket=BUCKET_CHALLENGE_CREATE,
                scope_key=principal_fingerprint,
                occurred_at=now_ts,
            )
        return challenge, poll_token

    def pending(self, *, now: datetime | None = None) -> list[dict[str, object]]:
        """Public, secret-free view of pending unlocked write-window requests."""

        now_ts = (now or datetime.now(timezone.utc)).timestamp()
        items = self.store.list_pending_challenges(
            now_ts=now_ts,
            max_failed_attempts=MAX_FAILED_PER_CHALLENGE,
        )
        return [
            {
                "challenge_id": item.challenge_id,
                "kind": item.kind,
                "client_label": item.label,
                "intent": item.intent,
                "pairing_code": item.pairing_code,
                "created_at": item.created_at.isoformat(),
                "expires_at": item.expires_at.isoformat(),
            }
            for item in items
        ]

    def approve(
        self,
        challenge_id: str,
        code: object,
        *,
        source: str = "unknown",
        now: datetime | None = None,
    ) -> tuple[StoredChallenge, datetime]:
        if not self.configured:
            raise FiscalMCPError("totp_unconfigured", "Authenticator approval is not configured.")
        current = now or datetime.now(timezone.utc)
        now_ts = current.timestamp()
        pending_error: FiscalMCPError | None = None
        approved: StoredChallenge | None = None
        window_expires_at: datetime | None = None

        with self.store.write_transaction() as conn:
            self.store.prune(conn, now_ts)
            challenge = self.store.get_challenge_in_tx(conn, challenge_id)
            if challenge is None or now_ts >= challenge.expires_at.timestamp():
                raise FiscalMCPError("challenge_expired", "This approval challenge has expired.")
            if challenge.approved_at is not None:
                window = self.store.get_write_window_in_tx(conn, challenge.principal_fingerprint)
                expires = (
                    window.expires_at
                    if window is not None
                    else challenge.approved_at + timedelta(seconds=self.write_window_seconds)
                )
                return challenge, expires
            if challenge.failed_attempts >= MAX_FAILED_PER_CHALLENGE:
                raise FiscalMCPError(
                    "challenge_locked",
                    "This approval challenge has been locked after too many invalid codes.",
                )
            source_fails = self.store.count_rate_events(
                conn,
                bucket=BUCKET_CHALLENGE_APPROVE_SOURCE,
                scope_key=source,
                since_ts=now_ts - CHALLENGE_APPROVE_FAIL_SOURCE_WINDOW_SECONDS,
            )
            if source_fails >= CHALLENGE_APPROVE_FAIL_SOURCE_LIMIT:
                raise FiscalMCPError(
                    "auth_rate_limited",
                    "Too many authentication attempts; try again later.",
                )
            counter = (
                totp_counter(self.secret, code, now=current)
                if isinstance(code, str)
                else None
            )
            if counter is None:
                self.store.record_rate_event(
                    conn,
                    bucket=BUCKET_CHALLENGE_APPROVE_SOURCE,
                    scope_key=source,
                    occurred_at=now_ts,
                )
                failed = self.store.increment_challenge_failure(conn, challenge_id)
                if failed >= MAX_FAILED_PER_CHALLENGE:
                    pending_error = FiscalMCPError(
                        "challenge_locked",
                        "This approval challenge has been locked after too many invalid codes.",
                    )
                else:
                    pending_error = FiscalMCPError(
                        "invalid_totp", "The Authenticator code is invalid or expired."
                    )
            else:
                last_counter = self.store.get_last_totp_counter(conn)
                if last_counter is not None and counter <= last_counter:
                    raise FiscalMCPError(
                        "totp_reused",
                        "This Authenticator code was already used; wait for the next code.",
                    )
                self.store.set_last_totp_counter(conn, counter, now_ts)
                window = self.store.upsert_write_window(
                    conn,
                    principal_fingerprint=challenge.principal_fingerprint,
                    label=challenge.label,
                    opened_at=now_ts,
                    expires_at=now_ts + self.write_window_seconds,
                )
                self.store.mark_challenge_approved(conn, challenge_id, now_ts)
                challenge.approved_at = current
                approved = challenge
                window_expires_at = window.expires_at

        if pending_error is not None:
            raise pending_error
        assert approved is not None and window_expires_at is not None
        return approved, window_expires_at

    def poll(
        self, challenge_id: str, poll_token: str, *, now: datetime | None = None
    ) -> dict[str, object]:
        current = now or datetime.now(timezone.utc)
        now_ts = current.timestamp()
        with self.store.read_connection() as conn:
            challenge = self.store.get_challenge_in_tx(conn, challenge_id)
            if challenge is None or not hmac.compare_digest(
                challenge.poll_fingerprint, _fingerprint(poll_token)
            ):
                raise FiscalMCPError(
                    "challenge_not_found", "The approval challenge is invalid or expired."
                )
            if challenge.approved_at is None:
                if now_ts >= challenge.expires_at.timestamp():
                    raise FiscalMCPError(
                        "challenge_expired", "This approval challenge has expired."
                    )
                if challenge.failed_attempts >= MAX_FAILED_PER_CHALLENGE:
                    raise FiscalMCPError(
                        "challenge_locked",
                        "This approval challenge has been locked after too many invalid codes.",
                    )
            result: dict[str, object] = {
                "challenge_id": challenge.challenge_id,
                "kind": challenge.kind,
                "status": "approved" if challenge.approved_at is not None else "pending",
                "expires_at": challenge.expires_at.isoformat(),
                "pairing_code": challenge.pairing_code,
            }
            if challenge.approved_at is not None:
                window = self.store.get_write_window_in_tx(conn, challenge.principal_fingerprint)
                expires = (
                    window.expires_at
                    if window is not None
                    else challenge.approved_at + timedelta(seconds=self.write_window_seconds)
                )
                result["write_window_expires_at"] = expires.isoformat()
            return result

    def active_write_window(
        self, principal_fingerprint: str, *, now: datetime | None = None
    ) -> StoredWriteWindow | None:
        now_ts = (now or datetime.now(timezone.utc)).timestamp()
        return self.store.get_active_write_window(principal_fingerprint, now_ts=now_ts)

    def require_write_window(
        self, principal_fingerprint: str, *, now: datetime | None = None
    ) -> StoredWriteWindow:
        window = self.active_write_window(principal_fingerprint, now=now)
        if window is None:
            raise FiscalMCPError(
                "write_window_required",
                "No open write window; create a write_window challenge and have the owner approve it.",
            )
        return window
