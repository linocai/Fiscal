from __future__ import annotations

import base64
import hashlib
import hmac
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fiscal_mcp.adapter import HttpFiscalBackendAdapter, MockFiscalBackendAdapter
from fiscal_mcp.auth import ApiKeyRegistry, TotpSessionRegistry
from fiscal_mcp.confirmation import HMACConfirmationVerifier
from fiscal_mcp.contracts import Scope
from fiscal_mcp.http_server import MCPHTTPApplication
from fiscal_mcp.server import MCPServer
from fiscal_mcp.service import FiscalMCPService

AGENT_KEY = "agent-key-0123456789-abcdef0123456789"
BREAK_GLASS_KEY = "break-glass-key-0123456789-abcdef0123"
LEGACY_KEY = "legacy-key-0123456789-abcdef012345678"
TOTP_SECRET = "JBSWY3DPEHPK3PXP"
MISSING_BATCH_ID = "00000000-0000-4000-8000-000000000999"
TARGET_TX_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd1"


def totp_at(now: datetime | None = None) -> str:
    current = now or datetime.now(timezone.utc)
    counter = int(current.timestamp()) // 30
    digest = hmac.new(base64.b32decode(TOTP_SECRET), counter.to_bytes(8, "big"), hashlib.sha1).digest()
    number = (int.from_bytes(digest[digest[-1] & 0x0F :][:4], "big") & 0x7FFFFFFF) % 1_000_000
    return f"{number:06d}"


def build_app(db_path: str | Path = ":memory:") -> MCPHTTPApplication:
    registry = ApiKeyRegistry()
    registry.register_agent_key(AGENT_KEY, label="test-agent")
    registry.register_break_glass_key(BREAK_GLASS_KEY, label="owner-break-glass")
    registry.register(LEGACY_KEY, list(Scope), label="legacy-test")
    sessions = TotpSessionRegistry(TOTP_SECRET, db_path=db_path)
    service = FiscalMCPService(
        MockFiscalBackendAdapter(),
        registry,
        HMACConfirmationVerifier("test-confirmation-secret-0123456789"),
        sessions=sessions,
    )
    return MCPHTTPApplication(
        MCPServer(service, sessions=sessions),
        allowed_origins=("https://console.invalid",),
    )


async def request(
    app: MCPHTTPApplication,
    method: str,
    path: str,
    payload: Any = None,
    *,
    authorization: str | None = None,
    origin: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    body = b"" if payload is None else json.dumps(payload).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [(b"content-length", str(len(body)).encode("ascii"))]
    if authorization is not None:
        headers.append((b"authorization", authorization.encode("latin-1")))
    if origin is not None:
        headers.append((b"origin", origin.encode("latin-1")))
    for key, value in (extra_headers or {}).items():
        headers.append((key.lower().encode("latin-1"), value.encode("latin-1")))
    messages = [{"type": "http.request", "body": body, "more_body": False}]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": headers,
        },
        receive,
        send,
    )
    start = next(message for message in sent if message["type"] == "http.response.start")
    body_message = next(message for message in sent if message["type"] == "http.response.body")
    response_headers = {key.decode("latin-1"): value.decode("latin-1") for key, value in start["headers"]}
    return start["status"], response_headers, body_message.get("body", b"")


class MCPHTTPTests(unittest.IsolatedAsyncioTestCase):
    def test_auth_source_groups_ipv6_by_prefix(self) -> None:
        source = MCPHTTPApplication._source
        self.assertEqual(source({"x-forwarded-for": "2001:db8:1:2::abcd"}, {}), "2001:db8:1:2::/64")
        self.assertEqual(source({"x-forwarded-for": "2001:db8:1:2:ffff::1"}, {}), "2001:db8:1:2::/64")
        self.assertEqual(source({}, {"client": ("203.0.113.9", 443)}), "203.0.113.9")
        self.assertEqual(source({"x-forwarded-for": "::ffff:203.0.113.9"}, {}), "203.0.113.9")

    async def test_health_reports_v250_fields_without_secrets_or_paths(self) -> None:
        app = build_app()
        self.addCleanup(app.server.sessions.close)
        status, _, body = await request(app, "GET", "/health")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(
            data,
            {
                "service": "fiscal-mcp",
                "status": "ok",
                "auth_mode": "agent_key_and_panel_totp",
                "totp_configured": True,
                "state_store": "sqlite",
                "panel_idle_seconds": 604_800,
                "panel_absolute_seconds": 2_592_000,
                "write_window_seconds": 3_600,
            },
        )
        self.assertNotIn("db_path", data)

        status, headers, body = await request(
            app,
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        self.assertEqual(status, 401)
        self.assertIn("Bearer", headers["www-authenticate"])
        self.assertEqual(json.loads(body)["error"], "unauthorized")

    async def test_every_mcp_method_rejects_unknown_or_expired_credentials(self) -> None:
        app = build_app()
        self.addCleanup(app.server.sessions.close)
        for method in ("initialize", "tools/list", "ping"):
            message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}
            for authorization, code in (
                ("Session fiscal_panel_v1_stale", "session_expired"),
                ("Bearer not-a-registered-key-000", "unauthorized"),
            ):
                status, headers, body = await request(
                    app, "POST", "/mcp", message, authorization=authorization
                )
                self.assertEqual(status, 401, (method, authorization))
                self.assertIn("Session", headers["www-authenticate"])
                self.assertEqual(json.loads(body)["error"]["code"], code)

    async def test_cors_and_no_store_headers_on_auth_routes(self) -> None:
        app = build_app()
        self.addCleanup(app.server.sessions.close)
        for auth_path in ("/auth/panel/login", "/auth/panel/logout", "/auth/panel/session", "/auth/challenges"):
            status, headers, _ = await request(
                app, "OPTIONS", auth_path, origin="https://console.invalid"
            )
            self.assertEqual(status, 204)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(headers["access-control-allow-origin"], "https://console.invalid")
            self.assertIn("Authorization", headers["access-control-allow-headers"])
            self.assertIn("X-Fiscal-Poll-Token", headers["access-control-allow-headers"])
            self.assertIn("Content-Type", headers["access-control-allow-headers"])
            self.assertEqual(headers["access-control-allow-methods"], "GET, POST, OPTIONS")

    async def test_panel_login_readonly_scope_restart_persistence_and_logout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "panel.sqlite3"
            app = build_app(db_file)
            status, headers, body = await request(
                app,
                "POST",
                "/auth/panel/login",
                {"totp": totp_at()},
                origin="https://console.invalid",
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers["cache-control"], "no-store")
            login = json.loads(body)
            token = login["session_token"]
            self.assertTrue(token.startswith("fiscal_panel_v1_"))
            self.assertEqual(login["scopes"], ["export:reports", "read:ledger", "read:reports"])

            # GET /auth/panel/session returns metadata with Cache-Control: no-store.
            status, headers, body = await request(
                app,
                "GET",
                "/auth/panel/session",
                authorization=f"Session {token}",
                origin="https://console.invalid",
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(json.loads(body)["label"], "owner-panel")

            # Simulate gateway restart: rebuild a fresh app against the same SQLite DB.
            app.server.sessions.close()
            restarted = build_app(db_file)
            self.addCleanup(restarted.server.sessions.close)

            # Panel session still works for reads after restart.
            read_call = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "fiscal_get_monthly_report", "arguments": {"period": "2026-12"}},
            }
            status, _, body = await request(
                restarted, "POST", "/mcp", read_call, authorization=f"Session {token}"
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["result"]["structuredContent"]["meta"]["period"], "2026-12")

            # Panel session CANNOT stage or write or open write window.
            stage_call = {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "fiscal_get_import_batch", "arguments": {"batch_id": MISSING_BATCH_ID}},
            }
            _, _, body = await request(
                restarted, "POST", "/mcp", stage_call, authorization=f"Session {token}"
            )
            self.assertEqual(
                json.loads(body)["result"]["structuredContent"]["error"]["code"],
                "insufficient_scope",
            )
            status, headers, body = await request(
                restarted,
                "POST",
                "/auth/challenges",
                {"kind": "write_window"},
                authorization=f"Session {token}",
            )
            self.assertEqual(status, 403)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(json.loads(body)["error"]["code"], "insufficient_scope")

            # Logout revokes session server-side; idempotent on retry.
            status, headers, body = await request(
                restarted, "POST", "/auth/panel/logout", authorization=f"Session {token}"
            )
            self.assertEqual((status, json.loads(body)), (200, {"status": "logged_out"}))
            self.assertEqual(headers["cache-control"], "no-store")
            status, _, body = await request(
                restarted, "POST", "/auth/panel/logout", authorization=f"Session {token}"
            )
            self.assertEqual((status, json.loads(body)), (200, {"status": "logged_out"}))

            # Revoked session immediately rejected on both /auth/panel/session and /mcp.
            status, _, body = await request(
                restarted, "GET", "/auth/panel/session", authorization=f"Session {token}"
            )
            self.assertEqual(status, 401)
            self.assertEqual(json.loads(body)["error"]["code"], "session_expired")
            status, _, body = await request(
                restarted, "POST", "/mcp", read_call, authorization=f"Session {token}"
            )
            self.assertEqual(status, 401)
            self.assertEqual(json.loads(body)["error"]["code"], "session_expired")

            # Missing header on logout/session returns 401 unauthorized.
            status, _, _ = await request(restarted, "POST", "/auth/panel/logout")
            self.assertEqual(status, 401)
            status, _, _ = await request(restarted, "GET", "/auth/panel/session")
            self.assertEqual(status, 401)

    async def test_anonymous_and_session_challenges_are_closed_and_agent_window_flow_works(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "agent.sqlite3"
            app = build_app(db_file)

            # 1. Anonymous POST /auth/challenges is rejected with 401.
            status, headers, body = await request(
                app, "POST", "/auth/challenges", {"kind": "session"}
            )
            self.assertEqual(status, 401)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(json.loads(body)["error"]["code"], "unauthorized")

            # 2. Break-glass / legacy key cannot request a write window (403).
            status, _, body = await request(
                app,
                "POST",
                "/auth/challenges",
                {"kind": "write_window"},
                authorization=f"Bearer {BREAK_GLASS_KEY}",
            )
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(body)["error"]["code"], "insufficient_scope")

            # 3. Authenticated Agent Key sending kind="session" gets 400 session_challenge_disabled.
            status, headers, body = await request(
                app,
                "POST",
                "/auth/challenges",
                {"kind": "session"},
                authorization=f"Bearer {AGENT_KEY}",
            )
            self.assertEqual(status, 400)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(json.loads(body)["error"]["code"], "session_challenge_disabled")

            # 4. Agent Key reads & stages with 0 TOTP.
            init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
            status, headers, body = await request(
                app, "POST", "/mcp", init, authorization=f"Bearer {AGENT_KEY}"
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["result"]["serverInfo"]["version"], "2.5.0+build61")
            self.assertIn("mcp-session-id", headers)

            # 5. Agent Key attempting a write without open window gets write_window_required.
            commit_call = {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "fiscal_commit_import_batch",
                    "arguments": {
                        "batch_id": MISSING_BATCH_ID,
                        "expected_version": 1,
                        "idempotency_key": "commit-1234",
                    },
                },
            }
            _, _, body = await request(
                app, "POST", "/mcp", commit_call, authorization=f"Bearer {AGENT_KEY}"
            )
            self.assertEqual(
                json.loads(body)["result"]["structuredContent"]["error"]["code"],
                "write_window_required",
            )

            # 6. Agent Key creates write_window challenge -> visible in /pending -> owner approves -> Agent polls.
            status, headers, body = await request(
                app,
                "POST",
                "/auth/challenges",
                {"kind": "write_window", "client_label": "记账 Agent", "intent": "提交本周账单"},
                authorization=f"Bearer {AGENT_KEY}",
                origin="https://console.invalid",
            )
            self.assertEqual(status, 201)
            self.assertEqual(headers["cache-control"], "no-store")
            window = json.loads(body)
            self.assertTrue(window["approval_url"].endswith("/agent/approve/"))

            status, headers, body = await request(
                app, "GET", "/auth/challenges/pending", origin="https://console.invalid"
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers["cache-control"], "no-store")
            [pending] = json.loads(body)["items"]
            self.assertEqual(pending["pairing_code"], window["pairing_code"])
            self.assertNotIn("poll_token", pending)

            # Approve with current TOTP.
            status, headers, body = await request(
                app,
                "POST",
                f"/auth/challenges/{window['challenge_id']}/approve",
                {"totp": totp_at()},
                origin="https://console.invalid",
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers["cache-control"], "no-store")
            approved_body = json.loads(body)
            self.assertEqual(approved_body["status"], "approved")
            self.assertIn("write_window_expires_at", approved_body)

            status, headers, body = await request(
                app,
                "GET",
                f"/auth/challenges/{window['challenge_id']}",
                extra_headers={"X-Fiscal-Poll-Token": window["poll_token"]},
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers["cache-control"], "no-store")
            self.assertEqual(json.loads(body)["write_window_expires_at"], approved_body["write_window_expires_at"])

            # Simulate restart: write window persists in SQLite and commit passes auth (hits batch_not_found).
            app.server.sessions.close()
            restarted = build_app(db_file)
            self.addCleanup(restarted.server.sessions.close)
            _, _, body = await request(
                restarted, "POST", "/mcp", commit_call, authorization=f"Bearer {AGENT_KEY}"
            )
            self.assertEqual(
                json.loads(body)["result"]["structuredContent"]["error"]["code"],
                "batch_not_found",
            )

    async def test_challenge_lockout_returns_429_over_http(self) -> None:
        app = build_app()
        self.addCleanup(app.server.sessions.close)
        _, _, body = await request(
            app,
            "POST",
            "/auth/challenges",
            {"kind": "write_window", "intent": "lock test"},
            authorization=f"Bearer {AGENT_KEY}",
        )
        challenge_id = json.loads(body)["challenge_id"]
        wrong = "000000" if totp_at() != "000000" else "111111"
        for idx in range(4):
            status, _, resp = await request(
                app,
                "POST",
                f"/auth/challenges/{challenge_id}/approve",
                {"totp": wrong},
                extra_headers={"X-Forwarded-For": f"198.51.100.{idx + 1}"},
            )
            self.assertEqual(status, 400)
            self.assertEqual(json.loads(resp)["error"]["code"], "invalid_totp")
        status, _, resp = await request(
            app,
            "POST",
            f"/auth/challenges/{challenge_id}/approve",
            {"totp": wrong},
            extra_headers={"X-Forwarded-For": "198.51.100.9"},
        )
        self.assertEqual(status, 429)
        self.assertEqual(json.loads(resp)["error"]["code"], "challenge_locked")

    async def test_unknown_path_oversized_body_notifications_and_lifespan(self) -> None:
        app = build_app()
        status, _, _ = await request(app, "POST", "/wrong", {}, authorization=f"Bearer {AGENT_KEY}")
        self.assertEqual(status, 404)
        status, _, _ = await request(
            app, "POST", "/mcp", "x" * (1_048_576 + 1), authorization=f"Bearer {AGENT_KEY}"
        )
        self.assertEqual(status, 413)
        notification = {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
        status, headers, body = await request(
            app, "POST", "/mcp", notification, authorization=f"Bearer {AGENT_KEY}"
        )
        self.assertEqual(status, 202)
        self.assertEqual(body, b"")
        self.assertEqual(headers["content-length"], "0")

        # Exercise ASGI lifespan startup/shutdown cleanly.
        events = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
        sent: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return events.pop(0)

        async def send(msg: dict[str, Any]) -> None:
            sent.append(msg)

        await app({"type": "lifespan"}, receive, send)
        self.assertEqual(
            [item["type"] for item in sent],
            ["lifespan.startup.complete", "lifespan.shutdown.complete"],
        )

    async def test_http_mcp_rejects_path_injection_before_backend_request(self) -> None:
        recorded_requests: list[tuple[str, str]] = []

        class RecordingBackendClient:
            async def request(self, method: str, url: str, *, headers: Any, params: Any, json: Any):
                recorded_requests.append((method, url))
                raise AssertionError(f"Backend HTTP request must not be issued: {method} {url}")

            async def aclose(self) -> None:
                return None

        registry = ApiKeyRegistry()
        registry.register_agent_key(AGENT_KEY, label="test-agent")
        sessions = TotpSessionRegistry(TOTP_SECRET, db_path=":memory:")
        self.addCleanup(sessions.close)
        adapter = HttpFiscalBackendAdapter(
            "https://backend.invalid/api/v1",
            batch_path="/import-batches",
            client=RecordingBackendClient(),
        )
        service = FiscalMCPService(
            adapter,
            registry,
            HMACConfirmationVerifier("test-confirmation-secret-0123456789"),
            sessions=sessions,
        )
        app = MCPHTTPApplication(
            MCPServer(service, sessions=sessions),
            allowed_origins=("https://console.invalid",),
        )

        # Agent key has NO open write window, yet holds stage:imports + read:ledger.
        # Path-injected IDs must be rejected with invalid_params before any backend HTTP call.
        payloads = (
            f"../transactions/{TARGET_TX_ID}/void",
            f"../transactions/{TARGET_TX_ID}/void#",
            "foo/bar",
            f"{MISSING_BATCH_ID}?x=1",
            f"{MISSING_BATCH_ID}#frag",
        )
        req_id = 100
        for bad in payloads:
            for tool, arguments in (
                ("fiscal_validate_import_batch", {"batch_id": bad, "expected_version": 1}),
                ("fiscal_get_import_batch", {"batch_id": bad}),
                ("fiscal_ignore_import_batch", {"batch_id": bad, "expected_version": 1}),
                ("fiscal_check_installment", {"transaction_id": bad}),
                ("fiscal_list_installment_plans", {"plan_id": bad}),
                ("fiscal_list_credit_cycle_transactions", {"cycle_id": bad}),
            ):
                req_id += 1
                rpc = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments},
                }
                status, _, body = await request(
                    app, "POST", "/mcp", rpc, authorization=f"Bearer {AGENT_KEY}"
                )
                self.assertEqual(status, 200, (tool, bad))
                parsed = json.loads(body)["result"]
                self.assertTrue(parsed["isError"], (tool, bad))
                self.assertEqual(
                    parsed["structuredContent"]["error"]["code"],
                    "invalid_params",
                    (tool, bad),
                )
        self.assertEqual(len(recorded_requests), 0)


if __name__ == "__main__":
    unittest.main()
