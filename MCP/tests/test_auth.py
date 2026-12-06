from __future__ import annotations

import base64
import hashlib
import hmac
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fiscal_mcp.auth import (
    AGENT_SCOPES,
    CHALLENGE_CREATE_LIMIT,
    MAX_FAILED_PER_CHALLENGE,
    PANEL_LOGIN_FAIL_GLOBAL_LIMIT,
    PANEL_LOGIN_FAIL_SOURCE_LIMIT,
    PANEL_SCOPES,
    ApiKeyRegistry,
    TotpSessionRegistry,
    _fingerprint,
)
from fiscal_mcp.contracts import Scope
from fiscal_mcp.errors import FiscalMCPError


SECRET = "JBSWY3DPEHPK3PXP"
NOW = datetime(2026, 12, 6, 4, 0, 0, tzinfo=timezone.utc)
AGENT_KEY = "agent-key-0123456789-abcdef0123456789"
AGENT_FP = _fingerprint(AGENT_KEY)
OTHER_AGENT_FP = _fingerprint("other-agent-key-0123456789-abcdef")


def totp(secret: str, now: datetime) -> str:
    counter = int(now.timestamp()) // 30
    raw = base64.b32decode(secret, casefold=True)
    digest = hmac.new(raw, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    number = (int.from_bytes(digest[digest[-1] & 0x0F :][:4], "big") & 0x7FFFFFFF) % 1_000_000
    return f"{number:06d}"


class TotpSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.step = 0

    def make_registry(self, db_path: str | Path = ":memory:") -> TotpSessionRegistry:
        registry = TotpSessionRegistry(
            SECRET,
            db_path=db_path,
            panel_idle_seconds=604_800,
            panel_absolute_seconds=2_592_000,
            write_window_seconds=3_600,
            challenge_seconds=600,
        )
        self.addCleanup(registry.close)
        return registry

    def next_code_time(self) -> datetime:
        """Each approval uses the next 30-second code; a code is accepted once."""
        self.step += 1
        return NOW + timedelta(seconds=30 * self.step)

    def assert_code(self, code: str, call) -> None:
        with self.assertRaises(FiscalMCPError) as caught:
            call()
        self.assertEqual(caught.exception.code, code)

    def test_panel_login_session_metadata_and_idempotent_logout(self) -> None:
        registry = self.make_registry()
        at = self.next_code_time()
        login = registry.panel_login(totp(SECRET, at), source="10.0.0.1", now=at)
        token = str(login["session_token"])
        self.assertTrue(token.startswith("fiscal_panel_v1_"))
        self.assertEqual(login["label"], "owner-panel")
        self.assertEqual(login["scopes"], ["export:reports", "read:ledger", "read:reports"])
        self.assertEqual(login["issued_at"], at.isoformat())
        self.assertEqual(login["session_expires_at"], (at + timedelta(days=7)).isoformat())
        self.assertEqual(login["absolute_expires_at"], (at + timedelta(days=30)).isoformat())

        session = registry.resolve_panel_session(token, Scope.READ_REPORTS, now=at)
        self.assertEqual(session.scopes, PANEL_SCOPES)
        self.assert_code(
            "insufficient_scope",
            lambda: registry.resolve_panel_session(token, Scope.STAGE_IMPORTS, now=at),
        )
        self.assert_code(
            "insufficient_scope",
            lambda: registry.resolve_panel_session(token, Scope.COMMIT_IMPORTS, now=at),
        )
        meta = registry.panel_session_metadata(token, now=at)
        self.assertEqual(
            set(meta),
            {"label", "scopes", "issued_at", "session_expires_at", "absolute_expires_at"},
        )

        # Same 30s code cannot be reused for another login.
        self.assert_code("totp_reused", lambda: registry.panel_login(totp(SECRET, at), source="10.0.0.1", now=at))

        # Logout revokes immediately and repeat logout is idempotent.
        self.assertEqual(registry.panel_logout(token, now=at), {"status": "logged_out"})
        self.assertEqual(registry.panel_logout(token, now=at), {"status": "logged_out"})
        self.assertEqual(registry.panel_logout("fiscal_panel_v1_unknown", now=at), {"status": "logged_out"})
        self.assert_code("session_expired", lambda: registry.resolve_panel_session(token, now=at))

    def test_panel_session_idle_7d_absolute_30d_and_last_seen_60s_throttle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "auth.sqlite3"
            registry = self.make_registry(db_file)
            at = self.next_code_time()
            token = str(registry.panel_login(totp(SECRET, at), now=at)["session_token"])
            fp = _fingerprint(token)

            # Read at +30s is within 60s throttle: last_seen_at must NOT be rewritten.
            at_30 = at + timedelta(seconds=30)
            registry.resolve_panel_session(token, now=at_30)
            with registry.store.read_connection() as conn:
                row = conn.execute("SELECT last_seen_at FROM panel_sessions WHERE token_fingerprint = ?", (fp,)).fetchone()
                self.assertEqual(float(row["last_seen_at"]), at.timestamp())

            # Read at +60s updates last_seen_at and slides idle expiry.
            at_60 = at + timedelta(seconds=60)
            meta = registry.panel_session_metadata(token, now=at_60)
            self.assertEqual(meta["session_expires_at"], (at_60 + timedelta(days=7)).isoformat())
            with registry.store.read_connection() as conn:
                row = conn.execute("SELECT last_seen_at FROM panel_sessions WHERE token_fingerprint = ?", (fp,)).fetchone()
                self.assertEqual(float(row["last_seen_at"]), at_60.timestamp())

            # Idle for >= 7 days expires the session.
            self.assert_code(
                "session_expired",
                lambda: registry.resolve_panel_session(token, now=at_60 + timedelta(days=7)),
            )

            # Even with active touches every 5 days, absolute 30-day cap expires the session.
            t0 = self.next_code_time()
            token2 = str(registry.panel_login(totp(SECRET, t0), now=t0)["session_token"])
            for day in (5, 10, 15, 20, 25, 29):
                registry.resolve_panel_session(token2, now=t0 + timedelta(days=day))
            meta_day29 = registry.panel_session_metadata(token2, now=t0 + timedelta(days=29))
            self.assertEqual(meta_day29["session_expires_at"], (t0 + timedelta(days=30)).isoformat())
            self.assert_code(
                "session_expired",
                lambda: registry.resolve_panel_session(token2, now=t0 + timedelta(days=30)),
            )

    def test_sqlite_persistence_across_restart_permissions_and_no_plaintext(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "auth.sqlite3"
            reg1 = self.make_registry(db_file)

            # Verify file permissions (0600) and PRAGMAs (WAL, synchronous=FULL, busy_timeout=5000).
            self.assertEqual(os.stat(db_file).st_mode & 0o777, 0o600)
            with reg1.store.read_connection() as conn:
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
                self.assertEqual(int(conn.execute("PRAGMA synchronous").fetchone()[0]), 2)
                self.assertEqual(int(conn.execute("PRAGMA busy_timeout").fetchone()[0]), 5000)

            t1 = self.next_code_time()
            code1 = totp(SECRET, t1)
            panel_token = str(reg1.panel_login(code1, now=t1)["session_token"])

            t2 = self.next_code_time()
            code2 = totp(SECRET, t2)
            challenge, poll_token = reg1.create_write_window_challenge(
                principal_fingerprint=AGENT_FP,
                kind="write_window",
                label="agent-1",
                intent="提交测试",
                now=t2,
            )
            reg1.approve(challenge.challenge_id, code2, now=t2)
            reg1.close()

            # Ensure no plaintext token/key/code exists in the SQLite database file or WAL.
            raw_bytes = db_file.read_bytes()
            wal = Path(f"{db_file}-wal")
            if wal.exists():
                raw_bytes += wal.read_bytes()
            for secret_value in (panel_token, poll_token, AGENT_KEY, SECRET):
                self.assertNotIn(secret_value.encode("utf-8"), raw_bytes)

            # Reopen brand-new registry instance on the same SQLite file (simulating HZ restart).
            reg2 = self.make_registry(db_file)
            self.assertEqual(
                reg2.resolve_panel_session(panel_token, Scope.READ_REPORTS, now=t2 + timedelta(minutes=5)).label,
                "owner-panel",
            )
            # Active 60-minute write window survives restart, expires at +60m.
            window = reg2.require_write_window(AGENT_FP, now=t2 + timedelta(minutes=59))
            self.assertEqual(window.expires_at, t2 + timedelta(minutes=60))
            self.assert_code(
                "write_window_required",
                lambda: reg2.require_write_window(AGENT_FP, now=t2 + timedelta(minutes=60)),
            )
            self.assert_code(
                "write_window_required",
                lambda: reg2.require_write_window(OTHER_AGENT_FP, now=t2 + timedelta(minutes=1)),
            )
            # Replaying the last used TOTP counter after restart is blocked.
            self.assert_code("totp_reused", lambda: reg2.panel_login(code2, now=t2))

            # Logout persists across another restart.
            reg2.panel_logout(panel_token, now=t2 + timedelta(minutes=10))
            reg2.close()
            reg3 = self.make_registry(db_file)
            self.assert_code(
                "session_expired",
                lambda: reg3.resolve_panel_session(panel_token, now=t2 + timedelta(minutes=11)),
            )

    def test_concurrent_totp_replay_allows_only_one_winner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "concurrent.sqlite3"
            registry = self.make_registry(db_file)
            at = self.next_code_time()
            code = totp(SECRET, at)
            workers = 8
            barrier = threading.Barrier(workers)

            def attempt(_idx: int) -> str:
                barrier.wait()
                try:
                    registry.panel_login(code, source="10.0.0.9", now=at)
                    return "ok"
                except FiscalMCPError as error:
                    return error.code

            with ThreadPoolExecutor(max_workers=workers) as pool:
                outcomes = list(pool.map(attempt, range(workers)))
            self.assertEqual(outcomes.count("ok"), 1)
            self.assertEqual(outcomes.count("totp_reused"), workers - 1)

    def test_cross_instance_and_cross_endpoint_totp_replay_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "shared.sqlite3"
            reg_a = self.make_registry(db_file)
            reg_b = self.make_registry(db_file)
            at = self.next_code_time()
            code = totp(SECRET, at)
            ch, _ = reg_a.create_write_window_challenge(
                principal_fingerprint=AGENT_FP, intent="cross-endpoint", now=at
            )
            barrier = threading.Barrier(2)

            def do_panel_login() -> str:
                barrier.wait()
                try:
                    reg_a.panel_login(code, source="10.0.0.1", now=at)
                    return "ok"
                except FiscalMCPError as error:
                    return error.code

            def do_approve() -> str:
                barrier.wait()
                try:
                    reg_b.approve(ch.challenge_id, code, source="10.0.0.2", now=at)
                    return "ok"
                except FiscalMCPError as error:
                    return error.code

            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(do_panel_login)
                f2 = pool.submit(do_approve)
                outcomes = [f1.result(), f2.result()]
            self.assertEqual(outcomes.count("ok"), 1)
            self.assertEqual(outcomes.count("totp_reused"), 1)

    def test_session_challenge_is_disabled_and_legacy_operation_kind_maps_to_write_window(self) -> None:
        registry = self.make_registry()
        self.assert_code(
            "session_challenge_disabled",
            lambda: registry.create_write_window_challenge(
                principal_fingerprint=AGENT_FP, kind="session", now=NOW
            ),
        )
        self.assert_code(
            "invalid_challenge",
            lambda: registry.create_write_window_challenge(
                principal_fingerprint=AGENT_FP, kind=["write_window"], now=NOW
            ),
        )
        legacy, _ = registry.create_write_window_challenge(
            principal_fingerprint=AGENT_FP, kind="operation", now=NOW
        )
        self.assertEqual(legacy.kind, "write_window")

    def test_challenge_create_rate_limit_and_replacement(self) -> None:
        registry = self.make_registry()
        ids: list[str] = []
        for idx in range(CHALLENGE_CREATE_LIMIT):
            ch, _ = registry.create_write_window_challenge(
                principal_fingerprint=AGENT_FP,
                intent=f"req-{idx}",
                now=NOW + timedelta(seconds=idx),
            )
            ids.append(ch.challenge_id)
        # Only the latest pending challenge remains visible.
        pending = registry.pending(now=NOW + timedelta(seconds=10))
        self.assertEqual([item["challenge_id"] for item in pending], [ids[-1]])
        # 6th request within 15 minutes is rejected.
        self.assert_code(
            "too_many_pending",
            lambda: registry.create_write_window_challenge(
                principal_fingerprint=AGENT_FP, now=NOW + timedelta(minutes=14)
            ),
        )
        # After 15 minutes the quota resets.
        ch_after, _ = registry.create_write_window_challenge(
            principal_fingerprint=AGENT_FP, now=NOW + timedelta(minutes=15, seconds=10)
        )
        self.assertEqual(ch_after.kind, "write_window")

    def test_single_challenge_locks_after_five_wrong_codes_and_hides_from_pending(self) -> None:
        registry = self.make_registry()
        at = self.next_code_time()
        valid_code = totp(SECRET, at)
        wrong = "000000" if valid_code != "000000" else "111111"
        ch, poll_token = registry.create_write_window_challenge(
            principal_fingerprint=AGENT_FP, intent="测试锁定", now=at
        )
        self.assertEqual(len(registry.pending(now=at)), 1)
        for attempt in range(MAX_FAILED_PER_CHALLENGE - 1):
            self.assert_code(
                "invalid_totp",
                lambda src=f"ip-{attempt}": registry.approve(ch.challenge_id, wrong, source=src, now=at),
            )
        # 5th wrong code locks the challenge immediately.
        self.assert_code(
            "challenge_locked",
            lambda: registry.approve(ch.challenge_id, wrong, source="ip-4", now=at),
        )
        # Locked challenge disappears from /pending, rejects even valid code, and reports locked on poll.
        self.assertEqual(registry.pending(now=at), [])
        self.assert_code(
            "challenge_locked",
            lambda: registry.approve(ch.challenge_id, valid_code, source="owner-ip", now=at),
        )
        self.assert_code(
            "challenge_locked",
            lambda: registry.poll(ch.challenge_id, poll_token, now=at),
        )

    def test_panel_login_and_agent_approval_rate_buckets_are_isolated(self) -> None:
        registry = self.make_registry()
        at = self.next_code_time()
        valid_code = totp(SECRET, at)
        wrong = "000000" if valid_code != "000000" else "111111"

        # Exhaust panel login per-source limit AND global limit (20 failures across IPs).
        for idx in range(PANEL_LOGIN_FAIL_GLOBAL_LIMIT):
            self.assert_code(
                "invalid_totp",
                lambda src=f"attacker-{idx // PANEL_LOGIN_FAIL_SOURCE_LIMIT}": registry.panel_login(
                    wrong, source=src, now=at
                ),
            )
        self.assert_code(
            "auth_rate_limited",
            lambda: registry.panel_login(valid_code, source="fresh-owner-ip", now=at),
        )

        # Panel login exhaustion MUST NOT block Agent write-window approval from the owner!
        ch, poll_token = registry.create_write_window_challenge(
            principal_fingerprint=AGENT_FP, intent="正常记账", now=at
        )
        approved, expires_at = registry.approve(ch.challenge_id, valid_code, source="attacker-0", now=at)
        self.assertEqual(approved.challenge_id, ch.challenge_id)
        self.assertEqual(expires_at, at + timedelta(minutes=60))
        polled = registry.poll(ch.challenge_id, poll_token, now=at)
        self.assertEqual(polled["status"], "approved")
        self.assertEqual(polled["write_window_expires_at"], expires_at.isoformat())
        registry.require_write_window(AGENT_FP, now=at)

    def test_api_key_registry_agent_and_break_glass_rules(self) -> None:
        registry = ApiKeyRegistry()
        agent = registry.register_agent_key(AGENT_KEY)
        self.assertEqual(agent.key_kind, "agent")
        self.assertEqual(agent.scopes, AGENT_SCOPES)
        self.assertNotIn(Scope.COMMIT_IMPORTS, agent.scopes)
        with self.assertRaises(ValueError):
            registry.register("another-agent-key-0123456789", [Scope.COMMIT_IMPORTS], key_kind="agent")

        with patch.dict(
            os.environ,
            {
                "FISCAL_MCP_AGENT_KEY": "agent-env-key-0123456789",
                "FISCAL_MCP_BREAK_GLASS_KEY": "break-glass-key-0123456789",
                "FISCAL_MCP_API_KEY": "",
            },
            clear=False,
        ):
            env_reg, static_key = ApiKeyRegistry.from_environment()
            self.assertEqual(static_key, "agent-env-key-0123456789")
            self.assertEqual(env_reg.resolve("agent-env-key-0123456789").key_kind, "agent")
            self.assertEqual(env_reg.resolve("break-glass-key-0123456789").key_kind, "break_glass")

        # Duplicate keys across env vars must fail fast.
        with patch.dict(
            os.environ,
            {
                "FISCAL_MCP_AGENT_KEY": "same-secret-key-0123456789",
                "FISCAL_MCP_BREAK_GLASS_KEY": "same-secret-key-0123456789",
                "FISCAL_MCP_API_KEY": "",
            },
            clear=False,
        ):
            with self.assertRaises(ValueError):
                ApiKeyRegistry.from_environment()


if __name__ == "__main__":
    unittest.main()
