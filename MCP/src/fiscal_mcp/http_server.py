"""Remote HTTP transport for the Fiscal MCP server.

The tool service remains transport-agnostic. This ASGI boundary accepts
JSON-RPC over a protected HTTP endpoint, handles desktop panel TOTP login/logout/
session probes and Agent write-window challenges under ``/auth/*``, enforces
bounded bodies and CORS for the Web console, and never exposes secrets or paths.
"""

from __future__ import annotations

import importlib
import ipaddress
import json
import os
import secrets
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from .contracts import Scope
from .errors import FiscalMCPError
from .server import MCPServer, build_default_server

ASGIMessage = dict[str, Any]
Send = Callable[[ASGIMessage], Awaitable[None]]
Receive = Callable[[], Awaitable[ASGIMessage]]

MAX_BODY_BYTES = 1_048_576
DEFAULT_PATH = "/mcp"
DEFAULT_HEALTH_PATH = "/health"
DEFAULT_AUTH_PREFIX = "/auth/"
DEFAULT_APPROVAL_URL = "https://console.fiscal.linotsai.top/agent/approve"
NO_STORE_HEADER = (("cache-control", "no-store"),)


def _headers(scope: dict[str, Any]) -> dict[str, str]:
    return {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }


def _header_bytes(values: Iterable[tuple[str, str]]) -> list[tuple[bytes, bytes]]:
    return [(key.encode("latin-1"), value.encode("latin-1")) for key, value in values]


class MCPHTTPApplication:
    """JSON-RPC-over-HTTP + ``/auth/*`` ASGI application."""

    def __init__(
        self,
        server: MCPServer,
        *,
        path: str = DEFAULT_PATH,
        health_path: str = DEFAULT_HEALTH_PATH,
        allowed_origins: Iterable[str] = (),
        max_body_bytes: int = MAX_BODY_BYTES,
        approval_url: str = DEFAULT_APPROVAL_URL,
    ) -> None:
        self.server = server
        self.path = "/" + path.strip("/") if path.strip("/") else DEFAULT_PATH
        self.health_path = (
            "/" + health_path.strip("/") if health_path.strip("/") else DEFAULT_HEALTH_PATH
        )
        self.allowed_origins = frozenset(
            origin.strip() for origin in allowed_origins if origin.strip()
        )
        self.max_body_bytes = max_body_bytes
        self.approval_url = approval_url.rstrip("/")

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        scope_type = scope.get("type")
        if scope_type == "lifespan":
            await self._handle_lifespan(receive, send)
            return
        if scope_type != "http":
            return
        request_headers = _headers(scope)
        origin = request_headers.get("origin")
        cors = self._cors_headers(origin)
        method = str(scope.get("method", "")).upper()
        path = str(scope.get("path", ""))

        if path == self.health_path and method == "GET":
            sessions = self.server.sessions
            await self._respond(
                send,
                200,
                {
                    "service": "fiscal-mcp",
                    "status": "ok",
                    "auth_mode": "agent_key_and_panel_totp",
                    "totp_configured": bool(sessions and sessions.configured),
                    "state_store": "sqlite",
                    "panel_idle_seconds": sessions.panel_idle_seconds if sessions else None,
                    "panel_absolute_seconds": (
                        sessions.panel_absolute_seconds if sessions else None
                    ),
                    "write_window_seconds": sessions.write_window_seconds if sessions else None,
                },
                cors=cors,
            )
            return
        if path.startswith(DEFAULT_AUTH_PREFIX):
            await self._handle_auth_route(
                scope, request_headers, method, path, receive, send, cors
            )
            return
        if path != self.path:
            await self._respond(send, 404, {"error": "not_found"}, cors=cors)
            return
        if method == "OPTIONS":
            await self._respond(send, 204, None, cors=cors, allow_options=True)
            return
        if method != "POST":
            await self._respond(
                send,
                405,
                {"error": "method_not_allowed"},
                cors=cors,
                extra_headers=(("allow", "POST"),),
            )
            return

        auth_scheme, token = self._authorization(request_headers.get("authorization"))
        if token is None:
            await self._respond(
                send,
                401,
                {
                    "error": "unauthorized",
                    "message": "A Fiscal MCP Bearer or Session credential is required.",
                },
                cors=cors,
                extra_headers=(
                    ("www-authenticate", 'Bearer realm="fiscal-mcp", Session realm="fiscal-mcp"'),
                ),
            )
            await self._drain(receive)
            return

        try:
            raw_body = await self._read_body(receive, request_headers.get("content-length"))
            payload = json.loads(raw_body)
        except BodyTooLarge:
            await self._respond(send, 413, {"error": "request_too_large"}, cors=cors)
            return
        except (UnicodeDecodeError, json.JSONDecodeError):
            await self._respond(
                send, 400, MCPServer._error(None, -32700, "Invalid JSON."), cors=cors
            )
            return

        try:
            self._require_live_credential(auth_scheme, token)
        except FiscalMCPError as error:
            await self._respond(
                send,
                401,
                {"error": error.as_dict()},
                cors=cors,
                extra_headers=(
                    ("www-authenticate", 'Bearer realm="fiscal-mcp", Session realm="fiscal-mcp"'),
                ),
            )
            return

        responses = await self._handle_payload(payload, auth_scheme, token)
        if responses is None:
            await self._respond(send, 202, None, cors=cors)
            return
        result: Any = (
            responses[0] if len(responses) == 1 and not isinstance(payload, list) else responses
        )
        session_id = self._session_header(payload, request_headers)
        extra = [("mcp-protocol-version", "2024-11-05")]
        if session_id:
            extra.append(("mcp-session-id", session_id))
        await self._respond(send, 200, result, cors=cors, extra_headers=extra)

    async def _handle_lifespan(self, receive: Receive, send: Send) -> None:
        while True:
            message = await receive()
            msg_type = message.get("type")
            if msg_type == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif msg_type == "lifespan.shutdown":
                try:
                    await self.server.aclose()
                finally:
                    await send({"type": "lifespan.shutdown.complete"})
                return

    async def _handle_payload(
        self, payload: Any, scheme: str, token: str
    ) -> list[dict[str, Any]] | None:
        if isinstance(payload, list):
            if not payload:
                return [MCPServer._error(None, -32600, "Invalid JSON-RPC request.")]
            messages = payload
        else:
            messages = [payload]
        responses: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, dict):
                responses.append(MCPServer._error(None, -32600, "Invalid JSON-RPC request."))
                continue
            authenticated = self._with_auth(message, scheme, token)
            response = await self.server.handle_message(authenticated)
            if response is not None:
                responses.append(response)
        return responses or None

    @staticmethod
    def _with_auth(message: dict[str, Any], scheme: str, token: str) -> dict[str, Any]:
        if message.get("method") != "tools/call":
            return message
        params = message.get("params")
        params = dict(params) if isinstance(params, dict) else {}
        meta = params.get("_meta")
        meta = dict(meta) if isinstance(meta, dict) else {}
        if scheme == "session":
            meta["fiscal_session_token"] = token
            meta.pop("fiscal_api_key", None)
        else:
            meta["fiscal_api_key"] = token
            meta.pop("fiscal_session_token", None)
        params["_meta"] = meta
        return {**message, "params": params}

    def _require_live_credential(self, scheme: str, token: str) -> None:
        """Reject expired or unknown credentials for every MCP method, not only tools/call."""
        if scheme == "session":
            if self.server.sessions is None:
                raise FiscalMCPError("unauthorized", "Authenticator sessions are not configured.")
            self.server.sessions.resolve_panel_session(token)
        else:
            self.server.service.key_registry.resolve(token)

    @staticmethod
    def _authorization(value: str | None) -> tuple[str, str | None]:
        if not value:
            return "", None
        scheme, separator, token = value.partition(" ")
        normalized = scheme.lower()
        if not separator or normalized not in {"bearer", "session"} or not token.strip():
            return "", None
        return normalized, token.strip()

    @staticmethod
    def _source(request_headers: dict[str, str], scope: dict[str, Any]) -> str:
        """Client address for auth limits; IPv6 is grouped by /64 so one host cannot rotate addresses."""
        forwarded = request_headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        raw = forwarded or str((scope.get("client") or ("unknown", 0))[0])
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            return raw
        if address.version == 6 and address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        if address.version == 6:
            return str(ipaddress.ip_network(f"{address}/64", strict=False))
        return str(address)

    async def _respond_auth(
        self,
        send: Send,
        status: int,
        value: Any,
        *,
        cors: tuple[tuple[str, str], ...],
        allow_options: bool = False,
        extra_headers: Iterable[tuple[str, str]] = (),
    ) -> None:
        headers = (*NO_STORE_HEADER, *extra_headers)
        await self._respond(
            send,
            status,
            value,
            cors=cors,
            allow_options=allow_options,
            extra_headers=headers,
        )

    async def _handle_auth_route(
        self,
        scope: dict[str, Any],
        request_headers: dict[str, str],
        method: str,
        path: str,
        receive: Receive,
        send: Send,
        cors: tuple[tuple[str, str], ...],
    ) -> None:
        if method == "OPTIONS":
            await self._respond_auth(send, 204, None, cors=cors, allow_options=True)
            return
        sessions = self.server.sessions
        if sessions is None:
            await self._respond_auth(
                send,
                503,
                {
                    "error": {
                        "code": "totp_unconfigured",
                        "message": "Authenticator approval is not configured.",
                    }
                },
                cors=cors,
            )
            return

        segments = [segment for segment in path.split("/") if segment]

        # -- Desktop panel auth routes -------------------------------------
        if segments == ["auth", "panel", "login"]:
            if method != "POST":
                await self._respond_auth(
                    send,
                    405,
                    {"error": "method_not_allowed"},
                    cors=cors,
                    extra_headers=(("allow", "POST"),),
                )
                return
            try:
                payload = await self._read_json(receive, request_headers.get("content-length"))
                source = self._source(request_headers, scope)
                result = sessions.panel_login(payload.get("totp"), source=source)
                await self._respond_auth(send, 200, result, cors=cors)
            except BodyTooLarge:
                await self._respond_auth(send, 413, {"error": "request_too_large"}, cors=cors)
            except (UnicodeDecodeError, json.JSONDecodeError):
                await self._respond_auth(send, 400, {"error": "invalid_json"}, cors=cors)
            except FiscalMCPError as error:
                await self._respond_auth(
                    send, self._auth_status(error), {"error": error.as_dict()}, cors=cors
                )
            return

        if segments == ["auth", "panel", "logout"]:
            if method != "POST":
                await self._respond_auth(
                    send,
                    405,
                    {"error": "method_not_allowed"},
                    cors=cors,
                    extra_headers=(("allow", "POST"),),
                )
                return
            scheme, token = self._authorization(request_headers.get("authorization"))
            await self._drain(receive)
            if scheme != "session" or token is None:
                await self._respond_auth(
                    send,
                    401,
                    {
                        "error": {
                            "code": "unauthorized",
                            "message": "A Fiscal panel Session credential is required.",
                        }
                    },
                    cors=cors,
                    extra_headers=(("www-authenticate", 'Session realm="fiscal-mcp"'),),
                )
                return
            result = sessions.panel_logout(token)
            await self._respond_auth(send, 200, result, cors=cors)
            return

        if segments == ["auth", "panel", "session"]:
            if method != "GET":
                await self._respond_auth(
                    send,
                    405,
                    {"error": "method_not_allowed"},
                    cors=cors,
                    extra_headers=(("allow", "GET"),),
                )
                return
            scheme, token = self._authorization(request_headers.get("authorization"))
            if scheme != "session" or token is None:
                await self._respond_auth(
                    send,
                    401,
                    {
                        "error": {
                            "code": "unauthorized",
                            "message": "A Fiscal panel Session credential is required.",
                        }
                    },
                    cors=cors,
                    extra_headers=(("www-authenticate", 'Session realm="fiscal-mcp"'),),
                )
                return
            try:
                result = sessions.panel_session_metadata(token)
                await self._respond_auth(send, 200, result, cors=cors)
            except FiscalMCPError as error:
                await self._respond_auth(
                    send,
                    self._auth_status(error),
                    {"error": error.as_dict()},
                    cors=cors,
                    extra_headers=(("www-authenticate", 'Session realm="fiscal-mcp"'),),
                )
            return

        # -- Agent write-window challenge routes ---------------------------
        if segments == ["auth", "challenges"]:
            if method != "POST":
                await self._respond_auth(
                    send,
                    405,
                    {"error": "method_not_allowed"},
                    cors=cors,
                    extra_headers=(("allow", "POST"),),
                )
                return
            scheme, token = self._authorization(request_headers.get("authorization"))
            if token is None:
                await self._drain(receive)
                await self._respond_auth(
                    send,
                    401,
                    {
                        "error": {
                            "code": "unauthorized",
                            "message": "An Agent Bearer key is required to request a write window.",
                        }
                    },
                    cors=cors,
                    extra_headers=(("www-authenticate", 'Bearer realm="fiscal-mcp"'),),
                )
                return
            body_read = False
            try:
                if scheme == "session":
                    sessions.resolve_panel_session(token)
                    raise FiscalMCPError(
                        "insufficient_scope",
                        "Read-only panel sessions cannot request a write window.",
                        {"scope": Scope.STAGE_IMPORTS.value},
                    )
                principal = self.server.service.key_registry.resolve(token)
                if principal.key_kind != "agent":
                    raise FiscalMCPError(
                        "insufficient_scope",
                        "Only the dedicated Agent key can request a write window.",
                        {"scope": Scope.STAGE_IMPORTS.value},
                    )
                body_read = True
                payload = await self._read_json(receive, request_headers.get("content-length"))
                kind = payload.get("kind")
                if payload.get("scope", Scope.COMMIT_IMPORTS.value) != Scope.COMMIT_IMPORTS.value:
                    raise FiscalMCPError(
                        "invalid_scope",
                        "Only commit:imports can be opened as a write window.",
                    )
                source = self._source(request_headers, scope)
                client_label = payload.get("client_label")
                intent = payload.get("intent", "")
                challenge, poll_token = sessions.create_write_window_challenge(
                    principal_fingerprint=principal.fingerprint,
                    kind=kind,
                    label=str(client_label) if client_label is not None else (principal.label or "agent"),
                    intent=str(intent) if intent is not None else "",
                    source=source,
                )
                await self._respond_auth(
                    send,
                    201,
                    {
                        "challenge_id": challenge.challenge_id,
                        "poll_token": poll_token,
                        "kind": challenge.kind,
                        "expires_at": challenge.expires_at.isoformat(),
                        "pairing_code": challenge.pairing_code,
                        "approval_url": f"{self.approval_url}/",
                    },
                    cors=cors,
                )
            except BodyTooLarge:
                await self._respond_auth(send, 413, {"error": "request_too_large"}, cors=cors)
            except (UnicodeDecodeError, json.JSONDecodeError):
                await self._respond_auth(send, 400, {"error": "invalid_json"}, cors=cors)
            except FiscalMCPError as error:
                if not body_read:
                    await self._drain(receive)
                status = self._auth_status(error)
                extra = (
                    (("www-authenticate", 'Bearer realm="fiscal-mcp"'),) if status == 401 else ()
                )
                await self._respond_auth(
                    send, status, {"error": error.as_dict()}, cors=cors, extra_headers=extra
                )
            return

        if segments == ["auth", "challenges", "pending"]:
            if method != "GET":
                await self._respond_auth(
                    send,
                    405,
                    {"error": "method_not_allowed"},
                    cors=cors,
                    extra_headers=(("allow", "GET"),),
                )
                return
            await self._respond_auth(send, 200, {"items": sessions.pending()}, cors=cors)
            return

        if len(segments) == 3 and segments[:2] == ["auth", "challenges"] and segments[2]:
            if method != "GET":
                await self._respond_auth(
                    send,
                    405,
                    {"error": "method_not_allowed"},
                    cors=cors,
                    extra_headers=(("allow", "GET"),),
                )
                return
            poll_token = request_headers.get("x-fiscal-poll-token", "")
            try:
                result = sessions.poll(segments[2], poll_token)
                await self._respond_auth(send, 200, result, cors=cors)
            except FiscalMCPError as error:
                await self._respond_auth(
                    send, self._auth_status(error), {"error": error.as_dict()}, cors=cors
                )
            return

        if len(segments) == 4 and segments[:2] == ["auth", "challenges"] and segments[3] == "approve":
            if method != "POST":
                await self._respond_auth(
                    send,
                    405,
                    {"error": "method_not_allowed"},
                    cors=cors,
                    extra_headers=(("allow", "POST"),),
                )
                return
            try:
                payload = await self._read_json(receive, request_headers.get("content-length"))
                code = payload.get("totp")
                source = self._source(request_headers, scope)
                challenge, write_window_expires_at = sessions.approve(
                    segments[2], code, source=source
                )
                await self._respond_auth(
                    send,
                    200,
                    {
                        "challenge_id": challenge.challenge_id,
                        "status": "approved",
                        "kind": challenge.kind,
                        "write_window_expires_at": write_window_expires_at.isoformat(),
                    },
                    cors=cors,
                )
            except BodyTooLarge:
                await self._respond_auth(send, 413, {"error": "request_too_large"}, cors=cors)
            except (UnicodeDecodeError, json.JSONDecodeError):
                await self._respond_auth(send, 400, {"error": "invalid_json"}, cors=cors)
            except FiscalMCPError as error:
                await self._respond_auth(
                    send, self._auth_status(error), {"error": error.as_dict()}, cors=cors
                )
            return

        await self._respond_auth(send, 404, {"error": "not_found"}, cors=cors)

    async def _read_json(self, receive: Receive, content_length: str | None) -> dict[str, Any]:
        raw_body = await self._read_body(receive, content_length)
        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            raise FiscalMCPError("invalid_json", "The JSON body must be an object.")
        return payload

    @staticmethod
    def _auth_status(error: FiscalMCPError) -> int:
        if error.code in {"unauthorized", "session_required", "session_expired"}:
            return 401
        if error.code == "insufficient_scope":
            return 403
        if error.code in {"auth_rate_limited", "too_many_pending", "challenge_locked"}:
            return 429
        if error.code == "totp_reused":
            return 409
        if error.code == "totp_unconfigured":
            return 503
        return 400

    async def _read_body(self, receive: Receive, content_length: str | None) -> bytes:
        if content_length is not None:
            try:
                if int(content_length) > self.max_body_bytes:
                    raise BodyTooLarge
            except ValueError:
                raise BodyTooLarge from None
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                break
            if message.get("type") != "http.request":
                continue
            chunk = message.get("body", b"")
            if not isinstance(chunk, bytes):
                raise BodyTooLarge
            size += len(chunk)
            if size > self.max_body_bytes:
                raise BodyTooLarge
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        return b"".join(chunks)

    @staticmethod
    async def _drain(receive: Receive) -> None:
        while True:
            message = await receive()
            if message.get("type") != "http.request" or not message.get("more_body", False):
                return

    def _session_header(self, payload: Any, request_headers: dict[str, str]) -> str | None:
        existing = request_headers.get("mcp-session-id")
        if existing:
            return existing[:128]
        messages = payload if isinstance(payload, list) else [payload]
        if any(
            isinstance(message, dict) and message.get("method") == "initialize"
            for message in messages
        ):
            return secrets.token_urlsafe(24)
        return None

    def _cors_headers(self, origin: str | None) -> tuple[tuple[str, str], ...]:
        if not origin or origin not in self.allowed_origins:
            return ()
        return (
            ("access-control-allow-origin", origin),
            (
                "access-control-allow-headers",
                "Authorization, Content-Type, MCP-Protocol-Version, Mcp-Session-Id, X-Fiscal-Poll-Token",
            ),
            ("access-control-allow-methods", "GET, POST, OPTIONS"),
            ("vary", "Origin"),
        )

    async def _respond(
        self,
        send: Send,
        status: int,
        value: Any,
        *,
        cors: tuple[tuple[str, str], ...],
        allow_options: bool = False,
        extra_headers: Iterable[tuple[str, str]] = (),
    ) -> None:
        body = (
            b""
            if value is None
            else json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        headers = [
            ("content-type", "application/json; charset=utf-8"),
            ("content-length", str(len(body))),
        ]
        headers.extend(cors)
        headers.extend(extra_headers)
        if allow_options:
            headers.append(("access-control-max-age", "600"))
        await send(
            {"type": "http.response.start", "status": status, "headers": _header_bytes(headers)}
        )
        await send({"type": "http.response.body", "body": body})


class BodyTooLarge(Exception):
    pass


def build_http_app() -> MCPHTTPApplication:
    raw_origins = os.environ.get("FISCAL_MCP_ALLOWED_ORIGINS", "")
    return MCPHTTPApplication(
        build_default_server(),
        path=os.environ.get("FISCAL_MCP_HTTP_PATH", DEFAULT_PATH),
        health_path=os.environ.get("FISCAL_MCP_HEALTH_PATH", DEFAULT_HEALTH_PATH),
        allowed_origins=raw_origins.split(","),
        approval_url=os.environ.get("FISCAL_MCP_APPROVAL_URL", DEFAULT_APPROVAL_URL),
    )


app = build_http_app()


def main() -> None:
    uvicorn: Any = importlib.import_module("uvicorn")

    uvicorn.run(
        "fiscal_mcp.http_server:app",
        host=os.environ.get("FISCAL_MCP_BIND_HOST", "127.0.0.1"),
        port=int(os.environ.get("FISCAL_MCP_BIND_PORT", "8050")),
        proxy_headers=False,
        server_header=False,
        log_level=os.environ.get("FISCAL_MCP_LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    main()
