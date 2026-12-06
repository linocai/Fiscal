from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "preflight.py"
SPEC = importlib.util.spec_from_file_location("fiscal_mcp_preflight", SCRIPT)
assert SPEC and SPEC.loader
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)


def valid_values() -> dict[str, str]:
    return {
        "FISCAL_BACKEND_URL": "https://fiscal.invalid/api/v1",
        "FISCAL_BACKEND_TOKEN": "backend-token-0123456789-abcdef0123456789",
        "FISCAL_BATCH_API_PATH": "/import-batches",
        "FISCAL_MCP_AGENT_KEY": "agent-dedicated-key-0123456789abcdef",
        "FISCAL_MCP_BREAK_GLASS_KEY": "break-glass-key-0123456789abcdef",
        "FISCAL_MCP_STATE_DB": "/var/lib/fiscal-mcp/auth.sqlite3",
        "FISCAL_MCP_TOTP_SECRET": "JBSWY3DPEHPK3PXP",
        "FISCAL_MCP_CONFIRMATION_SECRET": "confirmation-secret-0123456789-0123456789",
        "FISCAL_MCP_APPROVAL_URL": "https://console.fiscal.invalid/agent/approve",
        "FISCAL_MCP_PANEL_IDLE_SECONDS": "604800",
        "FISCAL_MCP_PANEL_MAX_SECONDS": "2592000",
        "FISCAL_MCP_WRITE_WINDOW_SECONDS": "3600",
        "FISCAL_MCP_CHALLENGE_SECONDS": "600",
        "FISCAL_MCP_USE_MOCK": "0",
        "FISCAL_MCP_HTTP_PATH": "/mcp",
        "FISCAL_MCP_HEALTH_PATH": "/health",
        "FISCAL_MCP_BIND_HOST": "127.0.0.1",
        "FISCAL_MCP_BIND_PORT": "8050",
        "FISCAL_MCP_ALLOWED_ORIGINS": "https://console.fiscal.invalid",
    }


class PreflightTests(unittest.TestCase):
    def test_valid_production_configuration_has_secret_free_summary(self) -> None:
        summary = preflight.validate(valid_values(), target="production")
        self.assertEqual(summary["backend_url"], "https://fiscal.invalid/api/v1")
        self.assertEqual(summary["agent_key"], "configured")
        self.assertEqual(summary["state_db"], "/var/lib/fiscal-mcp/auth.sqlite3")
        self.assertEqual(summary["panel_ttl"], "idle=604800s absolute=2592000s")
        self.assertEqual(summary["write_window"], "window=3600s challenge=600s")
        self.assertEqual(summary["commit_confirmation"], "configured")
        self.assertEqual(summary["bind"], "127.0.0.1:8050")
        self.assertNotIn("backend-token", repr(summary))
        self.assertNotIn("agent-dedicated-key", repr(summary))

    def test_production_requires_agent_key_and_absolute_state_db(self) -> None:
        missing_agent = valid_values()
        missing_agent.pop("FISCAL_MCP_AGENT_KEY")
        with self.assertRaisesRegex(preflight.ConfigError, "FISCAL_MCP_AGENT_KEY"):
            preflight.validate(missing_agent, target="production")

        for bad_db in ("", ":memory:", "auth.sqlite3", "/var/lib/fiscal-mcp/", "CHANGE_ME"):
            values = valid_values()
            values["FISCAL_MCP_STATE_DB"] = bad_db
            with self.assertRaisesRegex(preflight.ConfigError, "FISCAL_MCP_STATE_DB"):
                preflight.validate(values, target="production")

    def test_secret_deduplication_rejects_reused_keys(self) -> None:
        pairs = (
            ("FISCAL_MCP_AGENT_KEY", "FISCAL_BACKEND_TOKEN"),
            ("FISCAL_MCP_AGENT_KEY", "FISCAL_MCP_BREAK_GLASS_KEY"),
            ("FISCAL_MCP_CONFIRMATION_SECRET", "FISCAL_BACKEND_TOKEN"),
            ("FISCAL_MCP_API_KEY", "FISCAL_MCP_AGENT_KEY"),
        )
        for key_a, key_b in pairs:
            values = valid_values()
            values["FISCAL_MCP_API_KEY"] = "legacy-local-key-0123456789abcdef"
            values["FISCAL_MCP_API_SCOPES"] = "read:reports"
            values[key_a] = values[key_b]
            with self.assertRaisesRegex(preflight.ConfigError, "independent"):
                preflight.validate(values, target="production")

    def test_production_rejects_http(self) -> None:
        values = valid_values()
        values["FISCAL_BACKEND_URL"] = "http://fiscal.invalid/api/v1"
        with self.assertRaisesRegex(preflight.ConfigError, "HTTPS"):
            preflight.validate(values, target="production")

    def test_panel_and_write_window_duration_bounds(self) -> None:
        bad_max = valid_values()
        bad_max["FISCAL_MCP_PANEL_MAX_SECONDS"] = "3000000"
        with self.assertRaisesRegex(preflight.ConfigError, "Panel session"):
            preflight.validate(bad_max, target="production")

        bad_order = valid_values()
        bad_order["FISCAL_MCP_PANEL_IDLE_SECONDS"] = "2592000"
        with self.assertRaisesRegex(preflight.ConfigError, "Panel session"):
            preflight.validate(bad_order, target="production")

        bad_window = valid_values()
        bad_window["FISCAL_MCP_WRITE_WINDOW_SECONDS"] = "8000"
        with self.assertRaisesRegex(preflight.ConfigError, "FISCAL_MCP_WRITE_WINDOW_SECONDS"):
            preflight.validate(bad_window, target="production")

    def test_mock_mode_is_local_only(self) -> None:
        values = valid_values()
        values["FISCAL_MCP_USE_MOCK"] = "1"
        values.pop("FISCAL_BACKEND_URL")
        values.pop("FISCAL_BACKEND_TOKEN")
        values.pop("FISCAL_BATCH_API_PATH")
        values.pop("FISCAL_MCP_AGENT_KEY")
        values.pop("FISCAL_MCP_STATE_DB")
        summary = preflight.validate(values, target="local")
        self.assertEqual(summary["backend_url"], "mock adapter")
        self.assertEqual(summary["state_db"], ":memory:")
        with self.assertRaisesRegex(preflight.ConfigError, "FISCAL_MCP_USE_MOCK"):
            preflight.validate(
                {**values, "FISCAL_BACKEND_URL": "https://fiscal.invalid/api/v1"},
                target="staging",
            )

    def test_deployed_gateway_must_remain_loopback(self) -> None:
        values = valid_values()
        values["FISCAL_MCP_BIND_HOST"] = "0.0.0.0"
        with self.assertRaisesRegex(preflight.ConfigError, "loopback"):
            preflight.validate(values, target="production")

    def test_cors_does_not_allow_wildcard(self) -> None:
        values = valid_values()
        values["FISCAL_MCP_ALLOWED_ORIGINS"] = "*"
        with self.assertRaisesRegex(preflight.ConfigError, "exact origins"):
            preflight.validate(values, target="production")

    def test_env_file_parser_handles_comments_and_quotes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mcp.env"
            path.write_text(
                "# comment\nFISCAL_BACKEND_URL='https://fiscal.invalid/api/v1'\n",
                encoding="utf-8",
            )
            values = preflight.read_env_file(path)
        self.assertEqual(values["FISCAL_BACKEND_URL"], "https://fiscal.invalid/api/v1")


if __name__ == "__main__":
    unittest.main()
