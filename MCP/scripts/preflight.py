#!/usr/bin/env python3
"""Check an MCP runtime environment without contacting Fiscal or printing secrets.

This is a shape and boundary check for an operator's local environment file.
It deliberately does not call the backend, create a key, run a migration, or
prove that an access token is valid. Those are the operator's acceptance steps.
"""

from __future__ import annotations

import argparse
import base64
import os
import sys
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

ALLOWED_SCOPES = {
    "read:reports",
    "read:ledger",
    "stage:imports",
    "commit:imports",
    "export:reports",
}
PLACEHOLDER_MARKERS = ("change_me", "replace-with", "example", "your_", "<", ">")
SECRET_KEYS_TO_DEDUP = (
    "FISCAL_BACKEND_TOKEN",
    "FISCAL_MCP_AGENT_KEY",
    "FISCAL_MCP_BREAK_GLASS_KEY",
    "FISCAL_MCP_API_KEY",
    "FISCAL_MCP_CONFIRMATION_SECRET",
    "FISCAL_MCP_TOTP_SECRET",
)


class ConfigError(ValueError):
    """A configuration value is missing, unsafe, or inconsistent."""


def read_env_file(path: Path) -> dict[str, str]:
    """Read the simple KEY=VALUE subset used by the checked-in examples."""

    values: dict[str, str] = {}
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigError(f"{path}:{line_number}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or any(character.isspace() for character in key):
            raise ConfigError(f"{path}:{line_number}: invalid variable name")
        if value and value[0] in {"'", '"'}:
            quote = value[0]
            if len(value) < 2 or value[-1] != quote:
                raise ConfigError(f"{path}:{line_number}: unterminated quoted value")
            value = value[1:-1]
        values[key] = value
    return values


def _is_placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    return not lowered or any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def _required(values: Mapping[str, str], key: str, *, minimum: int = 1) -> str:
    value = values.get(key, "").strip()
    if len(value) < minimum or _is_placeholder(value):
        raise ConfigError(
            f"{key} must be set to a non-placeholder value (minimum {minimum} characters)"
        )
    return value


def _check_secret_uniqueness(values: Mapping[str, str]) -> None:
    seen: dict[str, str] = {}
    for key in SECRET_KEYS_TO_DEDUP:
        value = values.get(key, "").strip()
        if not value:
            continue
        if value in seen:
            raise ConfigError(f"{key} must be independent from {seen[value]}")
        seen[value] = key


def _parse_int(values: Mapping[str, str], primary: str, default: str, *, fallback: str | None = None) -> int:
    raw = values.get(primary, "").strip()
    if not raw and fallback:
        raw = values.get(fallback, "").strip()
    if not raw:
        raw = default
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{primary} must be an integer") from None


def validate(values: Mapping[str, str], *, target: str) -> dict[str, str]:
    """Validate values and return a secret-free summary."""

    mock_enabled = values.get("FISCAL_MCP_USE_MOCK", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if mock_enabled and target in {"staging", "production"}:
        raise ConfigError("FISCAL_MCP_USE_MOCK must be disabled for staging/production")

    parsed = None
    if not mock_enabled:
        raw_url = _required(values, "FISCAL_BACKEND_URL")
        parsed = urlparse(raw_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ConfigError("FISCAL_BACKEND_URL must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ConfigError("FISCAL_BACKEND_URL must not contain credentials, query, or fragment")
        if target in {"staging", "production"} and parsed.scheme != "https":
            raise ConfigError("FISCAL_BACKEND_URL must use HTTPS for staging/production")
        if parsed.path.rstrip("/") != "/api/v1":
            raise ConfigError("FISCAL_BACKEND_URL must point at the /api/v1 API root")
        _required(values, "FISCAL_BACKEND_TOKEN", minimum=16)

    agent_key = values.get("FISCAL_MCP_AGENT_KEY", "").strip()
    if target in {"staging", "production"}:
        _required(values, "FISCAL_MCP_AGENT_KEY", minimum=16)
    elif agent_key and (len(agent_key) < 16 or _is_placeholder(agent_key)):
        raise ConfigError(
            "FISCAL_MCP_AGENT_KEY must be a non-placeholder value of at least 16 characters when configured"
        )

    legacy_key = values.get("FISCAL_MCP_API_KEY", "").strip()
    if legacy_key and (len(legacy_key) < 16 or _is_placeholder(legacy_key)):
        raise ConfigError(
            "FISCAL_MCP_API_KEY must be a non-placeholder value of at least 16 characters when configured"
        )
    break_glass = values.get("FISCAL_MCP_BREAK_GLASS_KEY", "").strip()
    if break_glass and (len(break_glass) < 16 or _is_placeholder(break_glass)):
        raise ConfigError(
            "FISCAL_MCP_BREAK_GLASS_KEY must be a non-placeholder value of at least 16 characters when configured"
        )

    state_db = values.get("FISCAL_MCP_STATE_DB", "").strip()
    if target in {"staging", "production"}:
        if not state_db or _is_placeholder(state_db):
            raise ConfigError(
                "FISCAL_MCP_STATE_DB must be set to an absolute file path for staging/production"
            )
        if state_db == ":memory:" or state_db.startswith("file::memory:") or not state_db.startswith("/") or state_db.endswith("/"):
            raise ConfigError(
                "FISCAL_MCP_STATE_DB must be an absolute SQLite file path for staging/production"
            )
    elif state_db and state_db != ":memory:" and (state_db.endswith("/") or _is_placeholder(state_db)):
        raise ConfigError("FISCAL_MCP_STATE_DB must be :memory: or a valid file path")

    batch_path = values.get("FISCAL_BATCH_API_PATH", "").strip()
    if not mock_enabled and batch_path != "/import-batches":
        raise ConfigError("FISCAL_BATCH_API_PATH must be /import-batches")

    http_path = values.get("FISCAL_MCP_HTTP_PATH", "/mcp").strip()
    if http_path != "/mcp":
        raise ConfigError("FISCAL_MCP_HTTP_PATH must be /mcp for the HZ Nginx contract")
    health_path = values.get("FISCAL_MCP_HEALTH_PATH", "/health").strip()
    if health_path != "/health":
        raise ConfigError("FISCAL_MCP_HEALTH_PATH must be /health for the HZ Nginx contract")
    bind_host = values.get("FISCAL_MCP_BIND_HOST", "127.0.0.1").strip()
    if target in {"staging", "production"} and bind_host not in {"127.0.0.1", "::1", "localhost"}:
        raise ConfigError("FISCAL_MCP_BIND_HOST must remain loopback for staging/production")
    try:
        bind_port = int(values.get("FISCAL_MCP_BIND_PORT", "8050"))
    except ValueError:
        raise ConfigError("FISCAL_MCP_BIND_PORT must be an integer") from None
    if not 1 <= bind_port <= 65535:
        raise ConfigError("FISCAL_MCP_BIND_PORT must be between 1 and 65535")
    if target in {"staging", "production"} and bind_port != 8050:
        raise ConfigError("FISCAL_MCP_BIND_PORT must be 8050 for the HZ Nginx contract")
    origins = [
        origin.strip()
        for origin in values.get("FISCAL_MCP_ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    ]
    if "*" in origins:
        raise ConfigError("FISCAL_MCP_ALLOWED_ORIGINS must use exact origins, not *")

    raw_scopes = values.get("FISCAL_MCP_API_SCOPES", "").strip()
    scopes = [scope.strip() for scope in raw_scopes.split(",") if scope.strip()]
    if legacy_key and not scopes:
        raise ConfigError("FISCAL_MCP_API_SCOPES must explicitly list at least one scope when FISCAL_MCP_API_KEY is set")
    if scopes:
        unknown = sorted(set(scopes) - ALLOWED_SCOPES)
        if unknown:
            raise ConfigError(
                f"FISCAL_MCP_API_SCOPES contains unsupported scopes: {', '.join(unknown)}"
            )
        if len(scopes) != len(set(scopes)):
            raise ConfigError("FISCAL_MCP_API_SCOPES must not contain duplicates")

    raw_session_scopes = values.get("FISCAL_MCP_SESSION_SCOPES", "").strip()
    if raw_session_scopes:
        session_scopes = [scope.strip() for scope in raw_session_scopes.split(",") if scope.strip()]
        unknown_session = sorted(set(session_scopes) - (ALLOWED_SCOPES - {"commit:imports"}))
        if unknown_session:
            raise ConfigError(
                f"FISCAL_MCP_SESSION_SCOPES contains unsupported scopes: {', '.join(unknown_session)}"
            )
        if len(session_scopes) != len(set(session_scopes)):
            raise ConfigError("FISCAL_MCP_SESSION_SCOPES must not contain duplicates")

    totp_secret = _required(values, "FISCAL_MCP_TOTP_SECRET", minimum=16)
    try:
        compact = "".join(totp_secret.split()).upper()
        base64.b32decode(compact + "=" * (-len(compact) % 8), casefold=True)
    except (ValueError, base64.binascii.Error):
        raise ConfigError("FISCAL_MCP_TOTP_SECRET must be base32") from None

    _required(values, "FISCAL_MCP_CONFIRMATION_SECRET", minimum=32)
    _check_secret_uniqueness(values)

    approval_url = values.get(
        "FISCAL_MCP_APPROVAL_URL", "https://console.fiscal.linotsai.top/agent/approve"
    ).strip()
    parsed_approval = urlparse(approval_url)
    if (
        parsed_approval.scheme != "https"
        or not parsed_approval.netloc
        or parsed_approval.query
        or parsed_approval.fragment
    ):
        raise ConfigError("FISCAL_MCP_APPROVAL_URL must be an HTTPS URL without query or fragment")

    panel_idle_seconds = _parse_int(
        values, "FISCAL_MCP_PANEL_IDLE_SECONDS", "604800", fallback="FISCAL_MCP_SESSION_IDLE_SECONDS"
    )
    panel_max_seconds = _parse_int(
        values, "FISCAL_MCP_PANEL_MAX_SECONDS", "2592000", fallback="FISCAL_MCP_SESSION_MAX_SECONDS"
    )
    write_window_seconds = _parse_int(
        values, "FISCAL_MCP_WRITE_WINDOW_SECONDS", "3600", fallback="FISCAL_MCP_OPERATION_SECONDS"
    )
    challenge_seconds = _parse_int(values, "FISCAL_MCP_CHALLENGE_SECONDS", "600")

    if not 60 <= panel_idle_seconds < panel_max_seconds <= 2_592_000:
        raise ConfigError(
            "Panel session idle/max durations must satisfy 60 <= idle < max <= 2592000"
        )
    if not 60 <= write_window_seconds <= 7_200:
        raise ConfigError("FISCAL_MCP_WRITE_WINDOW_SECONDS must be between 60 and 7200")
    if not 60 <= challenge_seconds <= 3_600:
        raise ConfigError("FISCAL_MCP_CHALLENGE_SECONDS must be between 60 and 3600")

    return {
        "target": target,
        "backend_url": (
            "mock adapter"
            if parsed is None
            else f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
        ),
        "batch_api_path": batch_path or "not used by mock adapter",
        "bind": f"{bind_host}:{bind_port}",
        "agent_key": "configured" if agent_key else "unset",
        "break_glass_key": "configured" if break_glass else "unset",
        "legacy_api_key": "configured" if legacy_key else "unset",
        "state_db": state_db or ":memory:",
        "mock": "enabled" if mock_enabled else "disabled",
        "totp": "configured",
        "panel_ttl": f"idle={panel_idle_seconds}s absolute={panel_max_seconds}s",
        "write_window": f"window={write_window_seconds}s challenge={challenge_seconds}s",
        "commit_confirmation": "configured",
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env-file", type=Path, help="path to an untracked KEY=VALUE environment file"
    )
    parser.add_argument(
        "--target",
        choices=("local", "staging", "production"),
        default="staging",
        help="deployment target used for HTTPS/mock policy (default: staging)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        values = read_env_file(args.env_file) if args.env_file else dict(os.environ)
        summary = validate(values, target=args.target)
    except (ConfigError, OSError) as error:
        print(f"MCP preflight failed: {error}", file=sys.stderr)
        return 1
    print("MCP preflight passed (configuration shape only; no network call made).")
    for key in (
        "target",
        "backend_url",
        "batch_api_path",
        "bind",
        "agent_key",
        "break_glass_key",
        "legacy_api_key",
        "state_db",
        "mock",
        "totp",
        "panel_ttl",
        "write_window",
        "commit_confirmation",
    ):
        print(f"{key}={summary[key]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
