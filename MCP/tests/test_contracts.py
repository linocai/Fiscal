from __future__ import annotations

import asyncio
import base64
import json
import unittest
from pathlib import Path

from fiscal_mcp.adapter import (
    MOCK_CREDIT_ACCOUNT_ID,
    MOCK_CYCLE_2026_10_ID,
    MOCK_ELIGIBLE_TRANSACTION_ID,
    MOCK_INELIGIBLE_TRANSACTION_ID,
    HttpFiscalBackendAdapter,
    MockFiscalBackendAdapter,
)
from fiscal_mcp.auth import ApiKeyRegistry, TotpSessionRegistry, _fingerprint
from fiscal_mcp.confirmation import HMACConfirmationVerifier
from fiscal_mcp.contracts import Scope, content_fingerprint
from fiscal_mcp.errors import FiscalMCPError
from fiscal_mcp.server import MCPServer
from fiscal_mcp.service import FiscalMCPService


KEY = "local-test-key-0123456789abcdef"

ACC_1_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
ACC_DEBIT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
ACC_OTHER_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3"
ACC_CARD_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4"
ACC_CASH_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa5"
CAT_1_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
CAT_PET_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
CAT_GROCERY_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb3"
CAT_SALARY_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb4"
CAT_FOOD_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb5"
CAT_FEE_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb6"
CYCLE_OLD_ID = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"
CYCLE_1_ID = "cccccccc-cccc-4ccc-8ccc-ccccccccccc2"
CYCLE_12_ID = "cccccccc-cccc-4ccc-8ccc-ccccccccccc3"
TX_1_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd1"
TX_2_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd2"
TX_3_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd3"
TX_FLIGHT_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd4"
TX_HOTEL_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd5"
TX_TAXI_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd6"
TX_DOUDOU_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd7"
TX_CARD_ID = "dddddddd-dddd-4ddd-8ddd-ddddddddddd8"
BATCH_1_ID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1"
ITEM_1_ID = "ffffffff-ffff-4fff-8fff-fffffffffff1"
PLAN_1_ID = "12121212-1212-4121-8121-121212121201"
PLAN_9_ID = "12121212-1212-4121-8121-121212121209"
CLAIM_1_ID = "34343434-3434-4343-8343-343434343401"
MERCHANT_1_ID = "56565656-5656-4565-8565-565656565601"


def run(coro):
    return asyncio.run(coro)


class FiscalMCPContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ApiKeyRegistry()
        self.registry.register(KEY, list(Scope), label="test")
        self.adapter = MockFiscalBackendAdapter()
        self.verifier = HMACConfirmationVerifier("test-confirmation-secret")
        self.service = FiscalMCPService(self.adapter, self.registry, self.verifier)

    def invoke(self, tool: str, args: dict, key: str = KEY):
        return run(self.service.invoke(tool, args, api_key=key))

    def candidate(self, client_id: str = "row-1") -> dict:
        return {
            "client_id": client_id,
            "kind": "expense",
            "amount_minor": 1234,
            "occurred_at": "2026-10-01T12:00:00+08:00",
            "title": "Coffee",
            "account_id": ACC_1_ID,
            "category_id": CAT_1_ID,
        }

    def test_tool_contract_is_stable(self) -> None:
        names = [item["name"] for item in self.service.list_tools()]
        self.assertEqual(
            names,
            [
                "fiscal_get_monthly_report",
                "fiscal_get_yearly_report",
                "fiscal_list_accounts",
                "fiscal_list_categories",
                "fiscal_create_account",
                "fiscal_create_category",
                "fiscal_list_cash_flow_items",
                "fiscal_get_cash_flow_outlook",
                "fiscal_create_cash_flow_item",
                "fiscal_confirm_cash_flow_item",
                "fiscal_settle_cash_flow_item",
                "fiscal_cancel_cash_flow_item",
                "fiscal_list_reimbursements",
                "fiscal_list_reimbursable_expenses",
                "fiscal_create_reimbursement",
                "fiscal_submit_reimbursement",
                "fiscal_record_reimbursement_receipt",
                "fiscal_cancel_reimbursement_outstanding",
                "fiscal_update_transaction",
                "fiscal_update_reimbursement",
                "fiscal_list_installment_plans",
                "fiscal_check_installment",
                "fiscal_convert_to_installment",
                "fiscal_search_ledger",
                "fiscal_create_import_batch",
                "fiscal_get_import_batch",
                "fiscal_validate_import_batch",
                "fiscal_commit_import_batch",
                "fiscal_ignore_import_batch",
                "fiscal_export_report",
                "fiscal_void_transaction",
                "fiscal_get_period_drill_down",
                "fiscal_list_credit_cycle_transactions",
                "fiscal_get_spending_report",
                "fiscal_get_installment_liabilities",
                "fiscal_export_transactions",
                "fiscal_get_monthly_trend",
            ],
        )
        self.assertEqual(len(names), 37)
        write_tools = [item.name for item in self.service.definitions if item.scope is Scope.COMMIT_IMPORTS]
        self.assertEqual(
            write_tools,
            [
                "fiscal_create_account",
                "fiscal_create_category",
                "fiscal_create_cash_flow_item",
                "fiscal_confirm_cash_flow_item",
                "fiscal_settle_cash_flow_item",
                "fiscal_cancel_cash_flow_item",
                "fiscal_create_reimbursement",
                "fiscal_submit_reimbursement",
                "fiscal_record_reimbursement_receipt",
                "fiscal_cancel_reimbursement_outstanding",
                "fiscal_update_transaction",
                "fiscal_update_reimbursement",
                "fiscal_convert_to_installment",
                "fiscal_commit_import_batch",
                "fiscal_void_transaction",
            ],
        )
        self.assertEqual(len(write_tools), 15)
        self.assertIs(self.service.definition("fiscal_list_installment_plans").scope, Scope.READ_LEDGER)
        self.assertIs(self.service.definition("fiscal_check_installment").scope, Scope.READ_LEDGER)
        self.assertIs(self.service.definition("fiscal_void_transaction").scope, Scope.COMMIT_IMPORTS)
        self.assertIs(self.service.definition("fiscal_get_period_drill_down").scope, Scope.READ_REPORTS)
        self.assertIs(self.service.definition("fiscal_list_credit_cycle_transactions").scope, Scope.READ_LEDGER)
        self.assertIs(self.service.definition("fiscal_get_spending_report").scope, Scope.READ_REPORTS)
        self.assertIs(self.service.definition("fiscal_get_installment_liabilities").scope, Scope.READ_LEDGER)
        self.assertIs(self.service.definition("fiscal_export_transactions").scope, Scope.EXPORT_REPORTS)
        self.assertIs(self.service.definition("fiscal_get_monthly_trend").scope, Scope.READ_REPORTS)
        document = json.loads((Path(__file__).resolve().parents[2] / "Web/public/.well-known/fiscal-agent.json").read_text())
        self.assertEqual(document["tools"], names)
        self.assertEqual(len(document["auth"]["write_window"]["covers"]), 15)
        self.assertEqual(set(document["auth"]["write_window"]["covers"]), set(write_tools))
        self.assertEqual(document["auth"]["write_window"]["seconds"], 3600)
        self.assertFalse(document["auth"]["anonymous_session_challenge_enabled"])
        self.assertIn("required", self.service.list_tools()[0]["inputSchema"])

    def test_read_scope_and_report(self) -> None:
        result = self.invoke("fiscal_get_monthly_report", {"period": "2026-10"})
        self.assertEqual(result["meta"]["data_revision"], 1)
        read_registry = ApiKeyRegistry()
        read_registry.register(KEY, [Scope.STAGE_IMPORTS])
        service = FiscalMCPService(self.adapter, read_registry, self.verifier)
        with self.assertRaises(FiscalMCPError) as caught:
            run(service.invoke("fiscal_get_monthly_report", {"period": "2026-10"}, api_key=KEY))
        self.assertEqual(caught.exception.code, "insufficient_scope")

    def test_batch_idempotency_validation_and_commit_replay(self) -> None:
        source = "2026-10-01 coffee 12.34"
        args = {
            "source": "text",
            "original_content_sha256": content_fingerprint(source),
            "candidates": [self.candidate()],
            "idempotency_key": "import-week-0001",
        }
        first = self.invoke("fiscal_create_import_batch", args)
        replay = self.invoke("fiscal_create_import_batch", args)
        self.assertEqual(first["batch_id"], replay["batch_id"])
        self.assertEqual(first["version"], 1)
        conflicting = {**args, "candidates": [self.candidate("row-2")]}
        with self.assertRaises(FiscalMCPError) as caught:
            self.invoke("fiscal_create_import_batch", conflicting)
        self.assertEqual(caught.exception.code, "idempotency_conflict")
        validated = self.invoke(
            "fiscal_validate_import_batch",
            {"batch_id": first["batch_id"], "expected_version": 1},
        )
        self.assertEqual(validated["status"], "validated")
        token = self.verifier.mint(batch_id=first["batch_id"], expected_version=2)
        commit_args = {
            "batch_id": first["batch_id"],
            "expected_version": 2,
            "confirmation_token": token,
            "idempotency_key": "commit-week-0001",
        }
        committed = self.invoke("fiscal_commit_import_batch", commit_args)
        replayed = self.invoke("fiscal_commit_import_batch", commit_args)
        self.assertEqual(committed, replayed)
        self.assertEqual(len(self.adapter.ledger_items), 1)
        self.assertEqual(committed["data_revision"], 2)

    def test_commit_rejects_bad_confirmation(self) -> None:
        batch = self.invoke(
            "fiscal_create_import_batch",
            {
                "source": "structured",
                "original_content_sha256": "a" * 64,
                "candidates": [self.candidate()],
                "idempotency_key": "import-week-0002",
            },
        )
        self.invoke("fiscal_validate_import_batch", {"batch_id": batch["batch_id"], "expected_version": 1})
        with self.assertRaises(FiscalMCPError) as caught:
            self.invoke(
                "fiscal_commit_import_batch",
                {
                    "batch_id": batch["batch_id"],
                    "expected_version": 2,
                    "confirmation_token": "invalid-confirmation-token",
                    "idempotency_key": "commit-week-0002",
                },
            )
        self.assertEqual(caught.exception.code, "invalid_confirmation")

    def test_owner_break_glass_key_can_commit_without_totp_operation(self) -> None:
        break_glass = "owner-break-glass-key-0123456789"
        self.registry.register(break_glass, list(Scope), label="owner-break-glass")
        batch = self.invoke(
            "fiscal_create_import_batch",
            {
                "source": "structured",
                "original_content_sha256": "c" * 64,
                "candidates": [self.candidate("break-glass-row")],
                "idempotency_key": "import-break-glass",
            },
            key=break_glass,
        )
        self.invoke("fiscal_validate_import_batch", {"batch_id": batch["batch_id"], "expected_version": 1}, key=break_glass)
        committed = self.invoke(
            "fiscal_commit_import_batch",
            {"batch_id": batch["batch_id"], "expected_version": 2, "idempotency_key": "commit-break-glass"},
            key=break_glass,
        )
        self.assertEqual(committed["batch"]["status"], "committed")

    def test_candidate_contract_rejects_unknown_or_naive_datetime(self) -> None:
        base = {
            "source": "text",
            "original_content_sha256": "b" * 64,
            "candidates": [self.candidate()],
            "idempotency_key": "import-week-0003",
        }
        unknown = dict(base)
        unknown["candidates"] = [{**self.candidate(), "unexpected": True}]
        with self.assertRaises(FiscalMCPError) as caught:
            self.invoke("fiscal_create_import_batch", unknown)
        self.assertEqual(caught.exception.code, "invalid_params")
        naive = dict(base)
        naive["candidates"] = [{**self.candidate(), "occurred_at": "2026-10-01T12:00:00"}]
        with self.assertRaises(FiscalMCPError) as caught:
            self.invoke("fiscal_create_import_batch", naive)
        self.assertEqual(caught.exception.code, "invalid_params")

    def test_list_accounts_includes_open_cycles_and_categories_flatten(self) -> None:
        self.adapter.accounts = [
            {"id": "cash-1", "name": "钱包", "kind": "cash", "cycle_mode": None, "usage_count": 3},
            {"id": "card-1", "name": "信用卡", "kind": "credit", "cycle_mode": "statement_day_cutoff"},
            {"id": "flex-1", "name": "随借随还", "kind": "credit", "cycle_mode": "on_demand"},
            {"id": "old-1", "name": "旧卡", "kind": "debit", "archived_at": "2026-01-01T00:00:00Z"},
        ]
        self.adapter.credit_cycles["card-1"] = [
            {
                "id": "cycle-new",
                "due_date": "2026-11-22",
                "status": "open",
                "purchase_minor": 300,
                "opening_minor": 0,
                "installment_principal_minor": 180,
                "installment_fee_minor": 20,
                "remaining_minor": 500,
            },
            {
                "id": "cycle-old",
                "due_date": "2026-10-22",
                "status": "unpaid",
                "purchase_minor": 800,
                "opening_minor": 200,
                "installment_principal_minor": 0,
                "installment_fee_minor": 0,
                "remaining_minor": 1000,
            },
            {"id": "cycle-done", "due_date": "2026-09-22", "status": "settled", "remaining_minor": 0},
        ]
        self.adapter.categories = [
            {
                "id": "food",
                "name": "餐饮",
                "direction": "expense",
                "color_hex": "#E67E22",
                "icon": "utensils",
                "examples": ["午饭"],
                "sort_order": 1,
                "children": [
                    {
                        "id": "coffee",
                        "name": "咖啡",
                        "direction": "expense",
                        "parent_id": "food",
                        "color_hex": "#6F4E37",
                        "icon": "coffee",
                        "examples": ["瑞幸"],
                        "sort_order": 2,
                    }
                ],
            },
        ]
        accounts = self.invoke("fiscal_list_accounts", {})["items"]
        self.assertEqual([item["id"] for item in accounts], ["cash-1", "card-1", "flex-1"])
        self.assertNotIn("usage_count", accounts[0])
        self.assertNotIn("open_cycles", accounts[0])
        self.assertNotIn("open_cycles", accounts[2])
        self.assertEqual([cycle["cycle_id"] for cycle in accounts[1]["open_cycles"]], ["cycle-old", "cycle-new"])
        self.assertEqual(
            (
                accounts[1]["open_cycles"][1]["purchase_minor"],
                accounts[1]["open_cycles"][1]["opening_minor"],
                accounts[1]["open_cycles"][1]["installment_principal_minor"],
                accounts[1]["open_cycles"][1]["installment_fee_minor"],
            ),
            (300, 0, 180, 20),
        )
        self.assertEqual(len(self.invoke("fiscal_list_accounts", {"include_archived": True})["items"]), 4)
        categories = self.invoke("fiscal_list_categories", {"direction": "expense"})["items"]
        self.assertEqual([(item["id"], item["parent_id"]) for item in categories], [("food", None), ("coffee", "food")])
        self.assertEqual(
            (categories[0]["color_hex"], categories[0]["icon"], categories[0]["examples"], categories[0]["sort_order"]),
            ("#E67E22", "utensils", ["午饭"], 1),
        )
        self.assertEqual(
            (categories[1]["color_hex"], categories[1]["icon"], categories[1]["examples"], categories[1]["sort_order"]),
            ("#6F4E37", "coffee", ["瑞幸"], 2),
        )
        with self.assertRaises(FiscalMCPError) as caught:
            self.invoke("fiscal_list_categories", {"direction": "transfer"})
        self.assertEqual(caught.exception.code, "invalid_params")

    def test_candidate_accepts_credit_cycle_id(self) -> None:
        repayment = {
            **self.candidate("repay-1"),
            "kind": "repayment",
            "category_id": None,
            "destination_account_id": ACC_CARD_ID,
            "credit_cycle_id": CYCLE_OLD_ID,
        }
        batch = self.invoke(
            "fiscal_create_import_batch",
            {"source": "structured", "original_content_sha256": "d" * 64, "candidates": [repayment], "idempotency_key": "import-repay-01"},
        )
        self.assertEqual(batch["candidates"][0]["credit_cycle_id"], CYCLE_OLD_ID)

    def test_mcp_stdio_message_shape(self) -> None:
        server = MCPServer(self.service, static_api_key=KEY)
        initialized = run(server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}))
        self.assertEqual(initialized["result"]["serverInfo"]["name"], "fiscal-ledger-mcp")
        self.assertEqual(initialized["result"]["serverInfo"]["version"], "2.5.0+build61")
        result = run(
            server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "fiscal_get_yearly_report", "arguments": {"year": "2026"}},
                }
            )
        )
        self.assertEqual(result["result"]["structuredContent"]["meta"]["period"], "2026")


class SessionCommitTests(unittest.TestCase):
    SECRET = "JBSWY3DPEHPK3PXP"
    AGENT_KEY = "agent-key-for-contracts-0123456789"

    def setUp(self) -> None:
        from test_auth import totp

        self.totp = totp
        self.adapter = MockFiscalBackendAdapter()
        self.registry = ApiKeyRegistry()
        self.registry.register_agent_key(self.AGENT_KEY, label="test-agent")
        self.sessions = TotpSessionRegistry(self.SECRET)
        self.addCleanup(self.sessions.close)
        self.service = FiscalMCPService(
            self.adapter,
            self.registry,
            HMACConfirmationVerifier("test-confirmation-secret"),
            sessions=self.sessions,
        )

    def call(self, tool, args):
        return run(self.service.invoke(tool, args, api_key=self.AGENT_KEY))

    def validated_batch(self, key: str) -> dict:
        candidate = {"client_id": "row-1", "kind": "expense", "amount_minor": 1234, "occurred_at": "2026-10-01T12:00:00+08:00", "title": f"Coffee {key}", "account_id": ACC_1_ID, "category_id": CAT_1_ID}
        batch = self.call("fiscal_create_import_batch", {"source": "structured", "original_content_sha256": "e" * 64, "candidates": [candidate], "idempotency_key": f"import-{key}"})
        return self.call("fiscal_validate_import_batch", {"batch_id": batch["batch_id"], "expected_version": 1})

    def open_window(self) -> None:
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        challenge, _ = self.sessions.create_write_window_challenge(
            principal_fingerprint=_fingerprint(self.AGENT_KEY),
            kind="write_window",
            now=now,
        )
        self.sessions.approve(challenge.challenge_id, self.totp(self.SECRET, now), now=now)

    def test_commit_requires_an_open_write_window(self) -> None:
        batch = self.validated_batch("closed-01")
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_commit_import_batch", {"batch_id": batch["batch_id"], "expected_version": 2, "idempotency_key": "commit-closed-01"})
        self.assertEqual(caught.exception.code, "write_window_required")

    def test_master_data_creation_requires_window_and_validates_shape(self) -> None:
        account = {"name": "微信零钱", "kind": "cash", "opening_balance_minor": 12_345}
        category = {"name": "咖啡", "direction": "expense", "aliases": ["瑞幸", "星巴克"]}
        for tool, args in (("fiscal_create_account", account), ("fiscal_create_category", category)):
            with self.assertRaises(FiscalMCPError) as caught:
                self.call(tool, args)
            self.assertEqual(caught.exception.code, "write_window_required")
        self.open_window()
        created = self.call("fiscal_create_account", account)
        self.assertEqual((created["name"], created["kind"]), ("微信零钱", "cash"))
        self.assertIn("id", created)
        self.assertEqual(self.adapter.accounts[0]["opening_balance_minor"], 12_345)
        created_category = self.call("fiscal_create_category", category)
        self.assertEqual(created_category["aliases"], ["瑞幸", "星巴克"])
        self.assertFalse(created_category["is_balance_adjustment"])
        self.assertEqual((self.adapter.categories[0]["icon"], self.adapter.categories[0]["color_hex"]), ("tag", "#6B7280"))
        adj_income = self.call(
            "fiscal_create_category",
            {"name": "正向平账", "direction": "income", "is_balance_adjustment": True},
        )
        self.assertTrue(adj_income["is_balance_adjustment"])
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_create_category", {"name": "错类型", "direction": "income", "is_balance_adjustment": "yes"})
        self.assertEqual(caught.exception.code, "invalid_params")
        listed = self.call("fiscal_list_accounts", {})["items"]
        self.assertEqual([item["name"] for item in listed], ["微信零钱"])
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_create_account", account)
        self.assertEqual(caught.exception.code, "account_name_conflict")
        for tool, bad in (
            ("fiscal_create_account", {**account, "name": "x", "opening_balance_minor": "12.34"}),
            ("fiscal_create_account", {**account, "name": "y", "kind": "wallet"}),
            ("fiscal_create_account", {**account, "name": "z", "statement_day": 31}),
            ("fiscal_create_account", {**account, "name": "w", "balance": 1}),
            ("fiscal_create_category", {**category, "name": "k", "color_hex": "red"}),
            ("fiscal_create_category", {**category, "name": "m", "direction": "transfer"}),
        ):
            with self.assertRaises(FiscalMCPError) as caught:
                self.call(tool, bad)
            self.assertEqual(caught.exception.code, "invalid_params", bad)

    def test_cash_flow_plan_create_settle_cancel_through_window(self) -> None:
        plan = {"title": "工资", "direction": "inflow", "planned_amount_minor": 1_500_000, "expected_date": "2026-10-25", "account_id": ACC_DEBIT_ID, "idempotency_key": "plan-salary-2610"}
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_create_cash_flow_item", plan)
        self.assertEqual(caught.exception.code, "write_window_required")
        self.assertEqual(self.call("fiscal_list_cash_flow_items", {})["items"], [])
        self.open_window()
        created = self.call("fiscal_create_cash_flow_item", plan)
        self.assertEqual(self.call("fiscal_create_cash_flow_item", plan), created)
        [item] = created["items"]
        rent = self.call("fiscal_create_cash_flow_item", {**plan, "title": "房租", "direction": "outflow", "idempotency_key": "plan-rent-2610"})["items"][0]
        self.assertEqual(len(self.call("fiscal_list_cash_flow_items", {})["items"]), 2)
        settle = {"item_id": item["id"], "expected_version": 2, "actual_amount_minor": 1_480_000, "occurred_at": "2026-10-25T10:00:00+08:00", "account_id": ACC_DEBIT_ID, "idempotency_key": "settle-salary-2610"}
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_settle_cash_flow_item", {**settle, "expected_version": 1, "idempotency_key": "settle-too-early"})
        self.assertEqual(caught.exception.code, "cash_flow_not_confirmed")
        self.assertEqual(self.call("fiscal_confirm_cash_flow_item", {"item_id": item["id"], "expected_version": 1})["status"], "confirmed")
        settled = self.call("fiscal_settle_cash_flow_item", settle)
        self.assertEqual(settled["status"], "settled")
        self.assertEqual(self.call("fiscal_settle_cash_flow_item", settle), settled)
        self.assertEqual(len(self.adapter.ledger_items), 1)
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_confirm_cash_flow_item", {"item_id": rent["id"], "expected_version": 1, "scope": "this_and_future"})
        self.assertEqual(caught.exception.code, "invalid_params")
        cancelled = self.call("fiscal_cancel_cash_flow_item", {"item_id": rent["id"], "expected_version": 1})
        self.assertEqual(cancelled["items"][0]["status"], "cancelled")
        self.assertEqual(self.call("fiscal_list_cash_flow_items", {})["items"], [])
        self.assertEqual(len(self.call("fiscal_list_cash_flow_items", {"month": "2026-10"})["items"]), 2)
        self.assertEqual(self.call("fiscal_list_cash_flow_items", {"month": "2026-10", "account_id": ACC_OTHER_ID})["items"], [])
        self.assertEqual(len(self.call("fiscal_list_cash_flow_items", {"month": "2026-10", "account_id": ACC_DEBIT_ID})["items"]), 2)
        self.assertIn("known_future_events", self.call("fiscal_get_cash_flow_outlook", {}))
        for tool, bad in (
            ("fiscal_create_cash_flow_item", {**plan, "planned_amount_minor": "15000.00"}),
            ("fiscal_create_cash_flow_item", {**plan, "direction": "income"}),
            ("fiscal_create_cash_flow_item", {**plan, "expected_date": "10/25"}),
            ("fiscal_settle_cash_flow_item", {**settle, "occurred_at": "2026-10-25T10:00:00"}),
            ("fiscal_settle_cash_flow_item", {**settle, "amount": 1}),
            ("fiscal_cancel_cash_flow_item", {"item_id": rent["id"], "expected_version": 2, "scope": "all"}),
            ("fiscal_get_cash_flow_outlook", {"window_days": 365}),
        ):
            with self.assertRaises(FiscalMCPError) as caught:
                self.call(tool, bad)
            self.assertEqual(caught.exception.code, "invalid_params", bad)

    def test_reimbursement_mark_submit_receive_and_cancel(self) -> None:
        trip = {
            "title": "上海出差",
            "counterparty_name": "公司",
            "expected_date": "2026-10-31",
            "expenses": [{"transaction_id": TX_FLIGHT_ID, "amount_minor": 120_000}, {"transaction_id": TX_HOTEL_ID, "amount_minor": 80_000}],
            "idempotency_key": "claim-shanghai-01",
        }
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_create_reimbursement", trip)
        self.assertEqual(caught.exception.code, "write_window_required")
        self.open_window()
        claim = self.call("fiscal_create_reimbursement", trip)
        self.assertEqual((claim["status"], claim["total_claimed_minor"], claim["outstanding_minor"]), ("pending", 200_000, 200_000))
        self.assertEqual(self.call("fiscal_create_reimbursement", trip)["id"], claim["id"])
        draft = self.call("fiscal_create_reimbursement", {**trip, "title": "打车", "expenses": [{"transaction_id": TX_TAXI_ID, "amount_minor": 4_500}], "submit": False, "idempotency_key": "claim-taxi-01"})
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(self.call("fiscal_submit_reimbursement", {"claim_id": draft["id"], "expected_version": 1})["status"], "pending")
        receipt = {"claim_id": claim["id"], "expected_claim_version": claim["version"], "amount_minor": 150_000, "received_at": "2026-10-30T15:00:00+08:00", "destination_account_id": ACC_DEBIT_ID, "title": "公司报销到账", "idempotency_key": "receipt-shanghai-01"}
        recorded = self.call("fiscal_record_reimbursement_receipt", receipt)
        # Response lost: an identical retry returns the original receipt instead of
        # failing on the now-stale preview or recording the money twice.
        self.assertEqual(self.call("fiscal_record_reimbursement_receipt", receipt)["id"], recorded["id"])
        partial = self.call("fiscal_list_reimbursements", {"status": "partial_received"})["items"]
        self.assertEqual([(item["id"], item["outstanding_minor"]) for item in partial], [(claim["id"], 50_000)])
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_record_reimbursement_receipt", {**receipt, "expected_claim_version": partial[0]["version"], "amount_minor": 60_000, "idempotency_key": "receipt-too-much"})
        self.assertEqual(caught.exception.code, "reimbursement_receipt_exceeds_outstanding")
        cancel = {"claim_id": claim["id"], "expected_version": partial[0]["version"], "idempotency_key": "cancel-shanghai-01"}
        cancelled = self.call("fiscal_cancel_reimbursement_outstanding", cancel)
        self.assertEqual((cancelled["status"], cancelled["outstanding_minor"]), ("partially_received_cancelled", 0))
        self.assertEqual(self.call("fiscal_cancel_reimbursement_outstanding", cancel)["version"], cancelled["version"])
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_cancel_reimbursement_outstanding", {**cancel, "idempotency_key": "cancel-other-key"})
        self.assertEqual(caught.exception.code, "resource_version_conflict")
        for bad in (
            {**trip, "expenses": []},
            {**trip, "expenses": [{"transaction_id": TX_FLIGHT_ID, "amount_minor": "12.00"}]},
            {**trip, "expenses": [{"transaction_id": TX_FLIGHT_ID, "amount_minor": 1, "note": "x"}]},
            {**trip, "expected_date": "10/31"},
        ):
            with self.assertRaises(FiscalMCPError) as caught:
                self.call("fiscal_create_reimbursement", bad)
            self.assertEqual(caught.exception.code, "invalid_params", bad)
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_record_reimbursement_receipt", {**receipt, "received_at": "2026-10-30T15:00:00"})
        self.assertEqual(caught.exception.code, "invalid_params")

    def test_edit_transaction_full_fields_credit_purchase_fix_void_and_reimbursement(self) -> None:
        self.adapter.ledger_items.append({
            "id": TX_DOUDOU_ID, "kind": "expense", "amount_minor": 140_000, "occurred_at": "2026-09-12T10:00:00+08:00",
            "title": "豆豆", "note": None, "account_id": ACC_DEBIT_ID, "category_id": CAT_PET_ID, "destination_account_id": None,
            "credit_cycle_id": None, "version": 3, "postings": [],
        })
        self.adapter.ledger_items.append({
            "id": TX_CARD_ID, "kind": "credit_purchase", "amount_minor": 50_000, "occurred_at": "2026-10-02T12:00:00+08:00",
            "title": "超市", "note": None, "account_id": ACC_CARD_ID, "category_id": CAT_GROCERY_ID, "destination_account_id": None,
            "credit_cycle_id": MOCK_CYCLE_2026_10_ID, "version": 1, "postings": [],
        })
        # Both update and void require open write window.
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_void_transaction", {"transaction_id": TX_CARD_ID, "expected_version": 1})
        self.assertEqual(caught.exception.code, "write_window_required")

        self.open_window()
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_update_transaction", {"transaction_id": TX_DOUDOU_ID, "expected_version": 3})
        self.assertEqual(caught.exception.code, "invalid_params")
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_update_transaction", {"transaction_id": TX_DOUDOU_ID, "expected_version": 2, "title": "豆豆（可报销）"})
        self.assertEqual(caught.exception.code, "resource_version_conflict")

        # Edit title, amount_minor, occurred_at and note.
        edited = self.call(
            "fiscal_update_transaction",
            {
                "transaction_id": TX_DOUDOU_ID,
                "expected_version": 3,
                "title": "豆豆（可报销）",
                "amount_minor": 145_000,
                "occurred_at": "2026-09-12T11:30:00+08:00",
                "note": "含挂号费",
            },
        )
        self.assertEqual(
            (edited["title"], edited["amount_minor"], edited["note"], edited["account_id"], edited["category_id"], edited["version"]),
            ("豆豆（可报销）", 145_000, "含挂号费", ACC_DEBIT_ID, CAT_PET_ID, 4),
        )

        # Critical fix: editing credit_purchase must strip credit_cycle_id before PUT (no 422!).
        edited_card = self.call(
            "fiscal_update_transaction",
            {"transaction_id": TX_CARD_ID, "expected_version": 1, "title": "山姆超市", "amount_minor": 52_000},
        )
        self.assertEqual((edited_card["title"], edited_card["amount_minor"], edited_card["version"]), ("山姆超市", 52_000, 2))
        self.assertEqual(edited_card["credit_cycle_id"], MOCK_CYCLE_2026_10_ID)

        # Switching credit_purchase -> transfer auto-clears category_id and credit_cycle_id.
        switched_transfer = self.call(
            "fiscal_update_transaction",
            {
                "transaction_id": TX_CARD_ID,
                "expected_version": 2,
                "kind": "transfer",
                "account_id": ACC_DEBIT_ID,
                "destination_account_id": ACC_CASH_ID,
            },
        )
        self.assertEqual(
            (switched_transfer["kind"], switched_transfer["category_id"], switched_transfer["credit_cycle_id"], switched_transfer["destination_account_id"]),
            ("transfer", None, None, ACC_CASH_ID),
        )

        # Switching transfer -> income auto-clears destination_account_id.
        switched_income = self.call(
            "fiscal_update_transaction",
            {"transaction_id": TX_CARD_ID, "expected_version": 3, "kind": "income", "category_id": CAT_SALARY_ID},
        )
        self.assertEqual(
            (switched_income["kind"], switched_income["destination_account_id"], switched_income["category_id"]),
            ("income", None, CAT_SALARY_ID),
        )

        # Switching income -> expense without explicit category_id auto-clears the income category.
        switched_expense = self.call(
            "fiscal_update_transaction",
            {"transaction_id": TX_CARD_ID, "expected_version": 4, "kind": "expense"},
        )
        self.assertEqual((switched_expense["kind"], switched_expense["category_id"]), ("expense", None))

        # Explicitly passing incompatible field fails with invalid_params.
        with self.assertRaises(FiscalMCPError) as caught:
            self.call(
                "fiscal_update_transaction",
                {"transaction_id": TX_CARD_ID, "expected_version": 5, "credit_cycle_id": CYCLE_1_ID},
            )
        self.assertEqual(caught.exception.code, "invalid_params")

        # Void transaction with version check & audit log.
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_void_transaction", {"transaction_id": TX_CARD_ID, "expected_version": 1})
        self.assertEqual(caught.exception.code, "resource_version_conflict")
        voided = self.call("fiscal_void_transaction", {"transaction_id": TX_CARD_ID, "expected_version": 5})
        self.assertIsNotNone(voided["voided_at"])
        self.assertEqual(voided["version"], 6)
        void_events = [e for e in self.service.audit.events if e.tool == "fiscal_void_transaction" and e.outcome == "success"]
        self.assertEqual(void_events[-1].details, {"transaction_id": TX_CARD_ID})

        claim = self.call("fiscal_create_reimbursement", {"title": "豆豆", "counterparty_name": "我", "expenses": [{"transaction_id": TX_DOUDOU_ID, "amount_minor": 140_000}], "idempotency_key": "claim-doudou-01"})
        update = {"claim_id": claim["id"], "expected_version": claim["version"], "counterparty_name": "公司", "idempotency_key": "claim-doudou-cp-01"}
        updated = self.call("fiscal_update_reimbursement", update)
        self.assertEqual((updated["counterparty_name"], updated["total_claimed_minor"], updated["outstanding_minor"], updated["status"]), ("公司", 140_000, 140_000, "pending"))
        self.assertEqual(updated["expenses"], [{"transaction_id": TX_DOUDOU_ID, "amount_minor": 140_000}])
        self.assertEqual(self.call("fiscal_update_reimbursement", update)["version"], updated["version"])
        self.assertEqual(len(self.call("fiscal_list_reimbursements", {})["items"]), 1)

    def test_v250_readonly_and_export_tools_with_mock_adapter(self) -> None:
        self.adapter.ledger_items = [
            {"id": TX_1_ID, "kind": "expense", "source": "manual", "amount_minor": 1000, "occurred_at": "2026-12-01T10:00:00+08:00", "title": "咖啡", "account_id": ACC_DEBIT_ID, "category_id": CAT_FOOD_ID, "credit_cycle_id": None, "voided_at": None},
            {"id": TX_2_ID, "kind": "credit_purchase", "source": "ai_text", "amount_minor": 2500, "occurred_at": "2026-12-02T10:00:00+08:00", "title": "未归类", "account_id": ACC_CARD_ID, "category_id": None, "credit_cycle_id": CYCLE_12_ID, "voided_at": None},
            {"id": TX_3_ID, "kind": "expense", "source": "manual", "amount_minor": 900, "occurred_at": "2026-12-03T10:00:00+08:00", "title": "已作废", "account_id": ACC_DEBIT_ID, "category_id": None, "credit_cycle_id": None, "voided_at": "2026-12-03T11:00:00+00:00"},
        ]
        # fiscal_search_ledger filters: classification, kind, source, include_voided
        uncat = self.call("fiscal_search_ledger", {"classification": "uncategorized"})["items"]
        self.assertEqual([item["id"] for item in uncat], [TX_2_ID])
        with_voided = self.call("fiscal_search_ledger", {"include_voided": True})["items"]
        self.assertEqual(len(with_voided), 3)
        ai_credit = self.call("fiscal_search_ledger", {"kind": "credit_purchase", "source": "ai_text"})["items"]
        self.assertEqual([item["id"] for item in ai_credit], [TX_2_ID])

        # fiscal_list_reimbursements cursor pagination
        self.adapter.reimbursements = {
            f"34343434-3434-4343-8343-34343434340{i}": {"id": f"34343434-3434-4343-8343-34343434340{i}", "status": "pending", "version": 1}
            for i in range(3)
        }
        page1 = self.call("fiscal_list_reimbursements", {"limit": 2})
        self.assertEqual(len(page1["items"]), 2)
        self.assertEqual(page1["next_cursor"], "2")
        page2 = self.call("fiscal_list_reimbursements", {"limit": 2, "cursor": page1["next_cursor"]})
        self.assertEqual(len(page2["items"]), 1)
        self.assertIsNone(page2["next_cursor"])

        # fiscal_list_credit_cycle_transactions
        cycle_txs = self.call("fiscal_list_credit_cycle_transactions", {"cycle_id": CYCLE_12_ID})
        self.assertEqual([item["id"] for item in cycle_txs["items"]], [TX_2_ID])

        # fiscal_get_period_drill_down
        self.adapter.period_drill_down_items = [
            {"transaction_id": TX_1_ID, "category_id": CAT_FOOD_ID, "source": "manual"},
            {"transaction_id": TX_2_ID, "category_id": None, "source": "ai_text"},
        ]
        dd = self.call(
            "fiscal_get_period_drill_down",
            {"period_kind": "month", "period": "2026-12", "expected_data_revision": 1, "category_id": CAT_FOOD_ID},
        )
        self.assertEqual([item["transaction_id"] for item in dd["items"]], [TX_1_ID])
        with self.assertRaises(FiscalMCPError) as caught:
            self.call(
                "fiscal_get_period_drill_down",
                {"period_kind": "month", "period": "2026-12", "expected_data_revision": 99},
            )
        self.assertEqual(caught.exception.code, "stale_report_revision")

        # fiscal_get_spending_report
        spending = self.call("fiscal_get_spending_report", {"date_from": "2026-12-01", "date_to": "2026-12-31"})
        self.assertEqual(spending["meta"]["date_from"], "2026-12-01")
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_get_spending_report", {"date_from": "2026-12-31", "date_to": "2026-12-01"})
        self.assertEqual(caught.exception.code, "invalid_params")

        # fiscal_get_installment_liabilities (per-account and all-accounts unified shape)
        self.adapter.installment_liabilities[ACC_CARD_ID] = {
            "account_id": ACC_CARD_ID,
            "total_future_scheduled_gross_minor": 60_000,
            "groups": [{"month": "2027-01", "principal_scheduled_gross_minor": 30_000, "fee_scheduled_gross_minor": 0, "total_scheduled_gross_minor": 30_000, "period_count": 1, "plans": []}],
        }
        self.adapter.debt_report = {
            "as_of": "2026-12-06",
            "installments": [
                {"month": "2027-01", "principal_scheduled_gross_minor": 50_000, "fee_scheduled_gross_minor": 500, "total_scheduled_gross_minor": 50_500, "period_count": 2, "plans": []},
                {"month": "2027-02", "principal_scheduled_gross_minor": 50_000, "fee_scheduled_gross_minor": 500, "total_scheduled_gross_minor": 50_500, "period_count": 2, "plans": []},
            ],
        }
        single = self.call("fiscal_get_installment_liabilities", {"account_id": ACC_CARD_ID})
        self.assertEqual((single["account_id"], single["total_future_scheduled_gross_minor"]), (ACC_CARD_ID, 60_000))
        all_cards = self.call("fiscal_get_installment_liabilities", {})
        self.assertIsNone(all_cards["account_id"])
        self.assertEqual(all_cards["total_future_scheduled_gross_minor"], 101_000)
        self.assertEqual(len(all_cards["groups"]), 2)

        # fiscal_export_transactions
        exported = self.call("fiscal_export_transactions", {"classification": "uncategorized", "date_from": "2026-12-01", "date_to": "2026-12-31"})
        self.assertEqual(exported["format"], "csv")
        self.assertEqual(exported["filename"], "fiscal-transactions-2026-12-01-to-2026-12-31.csv")
        self.assertEqual(exported["data_revision"], self.adapter.data_revision)
        decoded = base64.b64decode(exported["content_base64"]).decode("utf-8")
        self.assertIn(TX_2_ID, decoded)
        self.assertNotIn(TX_1_ID, decoded)

        # fiscal_get_monthly_trend
        self.adapter.monthly_reports["2026-10"] = {"meta": {"period": "2026-10", "data_revision": 7}, "summary": {"income_minor": 1000, "net_consumption_minor": 400, "personal_expected_minor": 350, "net_income_expense_minor": 600}}
        self.adapter.monthly_reports["2026-11"] = {"meta": {"period": "2026-11", "data_revision": 7}, "summary": {"income_minor": 2000, "net_consumption_minor": 500, "personal_expected_minor": 500, "net_income_expense_minor": 1500}}
        self.adapter.monthly_reports["2026-12"] = {"meta": {"period": "2026-12", "data_revision": 7}, "summary": {"income_minor": 1500, "net_consumption_minor": 300, "personal_expected_minor": 250, "net_income_expense_minor": 1200}}
        trend = self.call("fiscal_get_monthly_trend", {"months": 3, "end_month": "2026-12"})
        self.assertEqual((trend["start_month"], trend["end_month"], trend["months"]), ("2026-10", "2026-12", 3))
        self.assertEqual(trend["data_revision"], 7)
        self.assertTrue(trend["revision_consistent"])
        self.assertEqual([row["period"] for row in trend["items"]], ["2026-10", "2026-11", "2026-12"])
        self.assertEqual([row["income_minor"] for row in trend["items"]], [1000, 2000, 1500])
        self.assertEqual([row["personal_expected_minor"] for row in trend["items"]], [350, 500, 250])

    def test_installment_convert_rejects_closed_window_and_bad_shape_without_calling_adapter(self) -> None:
        recorder = _CallRecorder()
        self.service.adapter = recorder
        base = {
            "transaction_id": MOCK_ELIGIBLE_TRANSACTION_ID,
            "installment_count": 3,
            "start_statement_date": "2026-11-08",
            "idempotency_key": "convert-shape-01",
        }
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_convert_to_installment", base)
        self.assertEqual(caught.exception.code, "write_window_required")
        for bad in (
            {**base, "installment_count": 1},
            {**base, "installment_count": 61},
            {**base, "start_statement_date": "2026/11/08"},
            {**base, "total_fee_minor": 100},
            {**base, "total_fee_minor": 0, "fee_category_id": CAT_FEE_ID},
        ):
            with self.assertRaises(FiscalMCPError) as caught:
                self.call("fiscal_convert_to_installment", bad)
            self.assertEqual(caught.exception.code, "invalid_params", bad)
        self.assertEqual(recorder.calls, [])

    def test_installment_check_convert_list_and_replay(self) -> None:
        eligible = self.call("fiscal_check_installment", {"transaction_id": MOCK_ELIGIBLE_TRANSACTION_ID})
        self.assertTrue(eligible["eligible"])
        self.assertEqual(
            [option["statement_date"] for option in eligible["start_options"] if option["eligible"]],
            ["2026-11-08", "2026-12-08"],
        )
        blocked = self.call("fiscal_check_installment", {"transaction_id": MOCK_INELIGIBLE_TRANSACTION_ID})
        self.assertEqual((blocked["eligible"], blocked["reason_code"]), (False, "purchase_cycle_repaid_after_purchase"))
        self.assertEqual(self.call("fiscal_list_installment_plans", {})["items"], [])
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_list_installment_plans", {"status": "draft"})
        self.assertEqual(caught.exception.code, "invalid_params")
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_list_installment_plans", {"plan_id": PLAN_1_ID, "account_id": MOCK_CREDIT_ACCOUNT_ID})
        self.assertEqual(caught.exception.code, "invalid_params")
        convert = {
            "transaction_id": MOCK_ELIGIBLE_TRANSACTION_ID,
            "installment_count": 3,
            "start_statement_date": "2026-11-08",
            "idempotency_key": "convert-phone-01",
        }
        self.open_window()
        plan = self.call("fiscal_convert_to_installment", convert)
        self.assertEqual(plan["installment_count"], 3)
        self.assertEqual(plan["principal_minor"], 300_000)
        self.assertEqual(plan["fee_minor"], 0)
        self.assertIsNone(plan["fee_category_id"])
        self.assertEqual(sum(period["principal_minor"] for period in plan["periods"]), 300_000)
        self.assertEqual(sum(period["fee_minor"] for period in plan["periods"]), 0)
        self.assertEqual(self.call("fiscal_convert_to_installment", convert), plan)
        listed = self.call("fiscal_list_installment_plans", {"account_id": MOCK_CREDIT_ACCOUNT_ID, "status": "active"})
        self.assertEqual([item["id"] for item in listed["items"]], [plan["id"]])
        self.assertEqual(self.call("fiscal_list_installment_plans", {"status": "cancelled"})["items"], [])
        loaded = self.call("fiscal_list_installment_plans", {"plan_id": plan["id"]})
        self.assertEqual(loaded["id"], plan["id"])
        self.assertEqual(len(loaded["periods"]), 3)
        with self.assertRaises(FiscalMCPError) as caught:
            self.call("fiscal_convert_to_installment", {**convert, "installment_count": 6})
        self.assertEqual(caught.exception.code, "idempotency_key_reused")
        with self.assertRaises(FiscalMCPError) as caught:
            self.call(
                "fiscal_convert_to_installment",
                {**convert, "transaction_id": MOCK_INELIGIBLE_TRANSACTION_ID, "idempotency_key": "convert-closed-01"},
            )
        self.assertEqual(caught.exception.code, "purchase_not_eligible")
        self.assertEqual([item["id"] for item in self.call("fiscal_list_installment_plans", {})["items"]], [plan["id"]])
        recorded = [
            event
            for event in self.service.audit.events
            if event.tool == "fiscal_convert_to_installment" and event.outcome == "success"
        ]
        self.assertEqual(recorded[0].details, {"transaction_id": MOCK_ELIGIBLE_TRANSACTION_ID, "plan_id": plan["id"]})

    def test_one_window_covers_several_commits_and_retries(self) -> None:
        self.open_window()
        for key in ("window-01", "window-02"):
            batch = self.validated_batch(key)
            args = {"batch_id": batch["batch_id"], "expected_version": 2, "idempotency_key": f"commit-{key}"}
            committed = self.call("fiscal_commit_import_batch", args)
            self.assertEqual(committed["batch"]["status"], "committed")
            self.assertEqual(self.call("fiscal_commit_import_batch", args), committed)
        self.assertEqual(len(self.adapter.ledger_items), 2)


class _CallRecorder:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        async def called(*_args, **_kwargs):
            self.calls.append(name)
            return {"id": "unexpected", "items": []}

        return called


class RecordingClient:
    def __init__(self, status_code=200, body=None, content_type="application/json", content=b""):
        self.calls = []
        self.status_code = status_code
        self.body = body if body is not None else {"meta": {"data_revision": 3}}
        self.content_type = content_type
        self.content = content

    async def request(self, method, url, *, headers, params, json):
        self.calls.append((method, url, headers, params, json))
        outer = self

        class Response:
            status_code = outer.status_code
            headers = {"content-type": outer.content_type, "x-fiscal-data-revision": "3"}
            content = outer.content

            def json(self):
                return outer.body

        return Response()

    async def aclose(self):
        return None


class HttpAdapterTests(unittest.TestCase):
    def test_reports_and_exports_request_as_of_balances(self) -> None:
        client = RecordingClient()
        adapter = HttpFiscalBackendAdapter("https://example.test", client=client)
        run(adapter.get_monthly_report("2026-10"))
        run(adapter.get_yearly_report("2026"))
        client.content_type, client.content = "text/csv", b"a,b\n"
        exported = run(adapter.export_report("year", "2026", "csv"))
        self.assertEqual(exported["data_revision"], 3)
        self.assertEqual(
            [url for _, url, *_ in client.calls],
            [
                "https://example.test/reports/v2/monthly/2026-10",
                "https://example.test/reports/v2/yearly/2026",
                "https://example.test/reports/v2/yearly/2026/export.csv",
            ],
        )
        for _, _, headers, _, _ in client.calls:
            self.assertEqual(headers["X-Fiscal-Report-Balance-Semantics"], "as-of-v1")

    def test_backend_4xx_passes_message_and_details_but_5xx_stays_generic(self) -> None:
        envelope = {
            "error": {
                "code": "historical_balance_unavailable",
                "message": "Opening balance is unknown for one or more accounts",
                "request_id": "req-1",
                "details": {"unknown_balance_account_ids": ["acc-1"]},
            }
        }
        adapter = HttpFiscalBackendAdapter("https://example.test", client=RecordingClient(409, envelope))
        with self.assertRaises(FiscalMCPError) as caught:
            run(adapter.get_yearly_report("2026"))
        error = caught.exception
        self.assertEqual(error.code, "historical_balance_unavailable")
        self.assertEqual(error.message, "Opening balance is unknown for one or more accounts")
        self.assertEqual(error.details["http_status"], 409)
        self.assertEqual(error.details["backend_details"], {"unknown_balance_account_ids": ["acc-1"]})
        self.assertEqual(error.details["request_id"], "req-1")
        internal = {"error": {"code": "internal_error", "message": "database exploded", "details": {"sql": "secret"}}}
        adapter = HttpFiscalBackendAdapter("https://example.test", client=RecordingClient(500, internal))
        with self.assertRaises(FiscalMCPError) as caught:
            run(adapter.get_yearly_report("2026"))
        self.assertEqual(caught.exception.message, "Fiscal backend request failed (500).")
        self.assertEqual(caught.exception.details, {"http_status": 500})

    def test_cash_flow_routes_use_uuid_idempotency_and_report_headers(self) -> None:
        from fiscal_mcp.adapter import backend_idempotency_uuid

        client = RecordingClient(body={"items": []})
        adapter = HttpFiscalBackendAdapter("https://example.test", client=client)
        key = backend_idempotency_uuid("fiscal_settle_cash_flow_item", "settle-1")
        self.assertEqual(key, backend_idempotency_uuid("fiscal_settle_cash_flow_item", "settle-1"))
        run(adapter.list_cash_flow_items(None, None))
        run(adapter.list_cash_flow_items(ACC_1_ID, None))
        run(adapter.list_cash_flow_items(None, "2026-10"))
        run(adapter.get_cash_flow_outlook(30))
        run(adapter.settle_cash_flow_item(ITEM_1_ID, {"expected_version": 1}, key))
        urls = [(method, url, params) for method, url, _, params, _ in client.calls]
        self.assertEqual(urls[0], ("GET", "https://example.test/cash-flow-items", {}))
        self.assertEqual(urls[1][2], {"account_id": ACC_1_ID})
        self.assertEqual(urls[2][1:], ("https://example.test/cash-flow-items/history", {"month": "2026-10"}))
        self.assertEqual(client.calls[3][2]["X-Fiscal-Report-Balance-Semantics"], "as-of-v1")
        self.assertEqual(client.calls[4][2]["Idempotency-Key"], key)
        self.assertEqual(client.calls[4][1], f"https://example.test/cash-flow-items/{ITEM_1_ID}/settle")

    def test_list_routes(self) -> None:
        client = RecordingClient(body=[])
        adapter = HttpFiscalBackendAdapter("https://example.test", client=client)
        run(adapter.list_accounts(False))
        run(adapter.list_categories("expense", True))
        client.body = {"items": [], "next_cursor": None}
        run(adapter.list_credit_cycles(ACC_CARD_ID, "cursor-1"))
        self.assertEqual(
            [(url, params) for _, url, _, params, _ in client.calls],
            [
                ("https://example.test/accounts", {"include_archived": "false"}),
                ("https://example.test/categories", {"include_archived": "true", "direction": "expense"}),
                (f"https://example.test/credit-accounts/{ACC_CARD_ID}/cycles", {"limit": 100, "cursor": "cursor-1"}),
            ],
        )

    def test_existing_read_route_and_batch_boundary(self) -> None:
        class Response:
            status_code = 200
            headers = {"content-type": "application/json", "x-fiscal-data-revision": "8"}
            content = b""

            def json(self):
                return {"meta": {"period": "2026-10", "data_revision": 8}}

        class Client:
            async def request(self, method, url, *, headers, params, json):
                self.request_url = url
                return Response()

            async def aclose(self):
                return None

        client = Client()
        adapter = HttpFiscalBackendAdapter("https://example.test", client=client)
        result = run(adapter.get_monthly_report("2026-10"))
        self.assertEqual(result["meta"]["data_revision"], 8)
        with self.assertRaises(FiscalMCPError) as caught:
            run(adapter.create_import_batch({}))
        self.assertEqual(caught.exception.code, "batch_api_unavailable")
        self.assertEqual(client.request_url, "https://example.test/reports/v2/monthly/2026-10")

    def test_batch_http_routes_forward_versions_and_commit_idempotency(self) -> None:
        class Response:
            status_code = 200
            headers = {"content-type": "application/json"}
            content = b""

            def __init__(self, body):
                self.body = body

            def json(self):
                return self.body

        class Client:
            def __init__(self):
                self.calls = []

            async def request(self, method, url, *, headers, params, json):
                self.calls.append((method, url, headers, params, json))
                if method == "GET":
                    return Response({"items": [{"batch_id": BATCH_1_ID, "version": 1}]})
                return Response({"batch_id": BATCH_1_ID, "status": "committed", "data_revision": 9})

            async def aclose(self):
                return None

        client = Client()
        adapter = HttpFiscalBackendAdapter("https://example.test", batch_path="/import-batches", client=client)
        listed = run(adapter.list_import_batches({"status": "pending"}))
        self.assertEqual(listed["items"][0]["batch_id"], BATCH_1_ID)
        committed = run(adapter.commit_import_batch(BATCH_1_ID, 2, "v1.token", "commit-1234"))
        self.assertEqual(committed["data_revision"], 9)
        method, url, headers, params, body = client.calls[-1]
        self.assertEqual((method, url), ("POST", f"https://example.test/import-batches/{BATCH_1_ID}/commit"))
        self.assertEqual(headers["Idempotency-Key"], "commit-1234")
        self.assertEqual(body["expected_version"], 2)
        self.assertEqual(body["confirmation_token"], "v1.token")

    def test_installment_routes_forward_path_method_and_idempotency(self) -> None:
        from fiscal_mcp.adapter import backend_idempotency_uuid

        client = RecordingClient(body={"id": PLAN_1_ID, "items": [], "next_cursor": None, "eligible": True})
        adapter = HttpFiscalBackendAdapter("https://example.test", client=client)
        registry = ApiKeyRegistry()
        registry.register(KEY, list(Scope), label="test")
        service = FiscalMCPService(adapter, registry, HMACConfirmationVerifier("test-confirmation-secret"))

        def invoke(tool: str, args: dict):
            return run(service.invoke(tool, args, api_key=KEY))

        invoke("fiscal_list_installment_plans", {"account_id": MOCK_CREDIT_ACCOUNT_ID, "status": "active", "cursor": "cur-1", "limit": 20})
        invoke("fiscal_list_installment_plans", {"plan_id": PLAN_9_ID})
        invoke("fiscal_check_installment", {"transaction_id": TX_1_ID})
        invoke(
            "fiscal_convert_to_installment",
            {
                "transaction_id": TX_1_ID,
                "installment_count": 3,
                "start_statement_date": "2026-11-08",
                "idempotency_key": "convert-phone-01",
            },
        )
        invoke(
            "fiscal_convert_to_installment",
            {
                "transaction_id": TX_2_ID,
                "installment_count": 6,
                "start_statement_date": "2026-12-08",
                "total_fee_minor": 500,
                "fee_category_id": CAT_FEE_ID,
                "fee_occurred_at": "2026-10-31T12:00:00+08:00",
                "idempotency_key": "convert-phone-fee",
            },
        )
        listed, loaded, checked, zero_fee, with_fee = client.calls
        self.assertEqual(listed[0], "GET")
        self.assertEqual(listed[1], "https://example.test/installment-plans")
        self.assertEqual(listed[3], {"account_id": MOCK_CREDIT_ACCOUNT_ID, "status": "active", "cursor": "cur-1", "limit": 20})
        self.assertEqual((loaded[0], loaded[1]), ("GET", f"https://example.test/installment-plans/{PLAN_9_ID}"))
        self.assertEqual((checked[0], checked[1]), ("GET", f"https://example.test/transactions/{TX_1_ID}/installment-eligibility"))
        self.assertEqual((zero_fee[0], zero_fee[1]), ("POST", "https://example.test/installment-plans"))
        self.assertEqual(zero_fee[2]["Idempotency-Key"], backend_idempotency_uuid("fiscal_convert_to_installment", "convert-phone-01"))
        self.assertEqual(
            zero_fee[4],
            {
                "purchase_transaction_id": TX_1_ID,
                "installment_count": 3,
                "total_fee_minor": 0,
                "start_statement_date": "2026-11-08",
            },
        )
        self.assertNotIn("transaction_id", zero_fee[4])
        self.assertNotIn("idempotency_key", zero_fee[4])
        self.assertEqual((with_fee[0], with_fee[1]), ("POST", "https://example.test/installment-plans"))
        self.assertEqual(with_fee[2]["Idempotency-Key"], backend_idempotency_uuid("fiscal_convert_to_installment", "convert-phone-fee"))
        self.assertEqual(
            with_fee[4],
            {
                "purchase_transaction_id": TX_2_ID,
                "installment_count": 6,
                "total_fee_minor": 500,
                "start_statement_date": "2026-12-08",
                "fee_category_id": CAT_FEE_ID,
                "fee_occurred_at": "2026-10-31T12:00:00+08:00",
            },
        )

    def test_v250_http_routes_concurrency_and_persistent_client_reuse(self) -> None:
        client = RecordingClient(body={"id": TX_1_ID, "items": [], "installments": [], "groups": [], "meta": {"data_revision": 3}})
        adapter = HttpFiscalBackendAdapter("https://example.test", client=client)
        registry = ApiKeyRegistry()
        registry.register(KEY, list(Scope), label="test")
        service = FiscalMCPService(adapter, registry, HMACConfirmationVerifier("test-confirmation-secret"))

        def invoke(tool: str, args: dict):
            return run(service.invoke(tool, args, api_key=KEY))

        invoke("fiscal_void_transaction", {"transaction_id": TX_1_ID, "expected_version": 2})
        invoke(
            "fiscal_get_period_drill_down",
            {"period_kind": "month", "period": "2026-12", "expected_data_revision": 3, "category_id": CAT_1_ID, "source": "manual"},
        )
        invoke("fiscal_list_credit_cycle_transactions", {"cycle_id": CYCLE_1_ID, "cursor": "cur-2", "limit": 25})
        invoke("fiscal_get_spending_report", {"date_from": "2026-12-01", "date_to": "2026-12-31"})
        invoke("fiscal_get_installment_liabilities", {"account_id": ACC_CARD_ID})
        invoke("fiscal_get_installment_liabilities", {})
        invoke("fiscal_search_ledger", {"kind": "expense", "source": "manual", "include_voided": True, "classification": "uncategorized"})
        client.content_type, client.content = "text/csv; charset=utf-8", f"id,title\n{TX_1_ID},Coffee\n".encode("utf-8")
        exported = invoke("fiscal_export_transactions", {"classification": "uncategorized", "include_voided": False})
        self.assertEqual(exported["format"], "csv")
        self.assertEqual(exported["data_revision"], 3)
        self.assertEqual(base64.b64decode(exported["content_base64"]), f"id,title\n{TX_1_ID},Coffee\n".encode("utf-8"))

        urls = [(method, url, params, body) for method, url, _, params, body in client.calls]
        self.assertEqual(urls[0], ("POST", f"https://example.test/transactions/{TX_1_ID}/void", {}, {"expected_version": 2}))
        self.assertEqual(urls[1][0:2], ("GET", "https://example.test/reports/v2/period-drill-down"))
        self.assertEqual(urls[1][2]["expected_data_revision"], 3)
        self.assertEqual(client.calls[1][2]["X-Fiscal-Report-Balance-Semantics"], "as-of-v1")
        self.assertEqual(urls[2][0:3], ("GET", f"https://example.test/credit-cycles/{CYCLE_1_ID}/transactions", {"limit": 25, "cursor": "cur-2"}))
        self.assertEqual(urls[3][0:3], ("GET", "https://example.test/reports/spending", {"date_from": "2026-12-01", "date_to": "2026-12-31"}))
        self.assertEqual(urls[4][0:3], ("GET", "https://example.test/installment-liabilities", {"account_id": ACC_CARD_ID}))
        self.assertEqual(urls[5][0:3], ("GET", "https://example.test/reports/debt", {}))
        self.assertEqual(urls[6][2]["include_voided"], "true")
        self.assertEqual(urls[6][2]["classification"], "uncategorized")
        self.assertEqual(urls[7][0:2], ("GET", "https://example.test/transactions/export.csv"))
        self.assertEqual(urls[7][2]["include_voided"], "false")

        # Verify fiscal_get_monthly_trend caps concurrency at <= 4.
        in_flight = 0
        peak_in_flight = 0

        class SlowTrendClient:
            async def request(self, method, url, *, headers, params, json):
                nonlocal in_flight, peak_in_flight
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
                await asyncio.sleep(0.01)
                in_flight -= 1
                period = url.rsplit("/", 1)[-1]

                class Response:
                    status_code = 200
                    headers = {"content-type": "application/json"}
                    content = b""

                    def json(self):
                        return {"meta": {"period": period, "data_revision": 5}, "summary": {"income_minor": 100}}

                return Response()

        trend_adapter = HttpFiscalBackendAdapter("https://example.test", client=SlowTrendClient())
        trend_service = FiscalMCPService(trend_adapter, registry, HMACConfirmationVerifier("test-confirmation-secret"))
        trend = run(trend_service.invoke("fiscal_get_monthly_trend", {"months": 12, "end_month": "2026-12"}, api_key=KEY))
        self.assertEqual(len(trend["items"]), 12)
        self.assertLessEqual(peak_in_flight, 4)
        self.assertGreaterEqual(peak_in_flight, 2)

        # Verify persistent owned httpx.AsyncClient reuse on the same event loop + aclose().
        async def check_reuse() -> None:
            owned_adapter = HttpFiscalBackendAdapter("https://example.test")
            c1 = owned_adapter._get_client()
            c2 = owned_adapter._get_client()
            self.assertIs(c1, c2)
            await owned_adapter.aclose()
            self.assertTrue(c1.is_closed)

        run(check_reuse())

    def test_path_injection_and_non_uuid_ids_rejected_before_any_http_request(self) -> None:
        client = RecordingClient(body={"id": BATCH_1_ID, "items": [], "meta": {"data_revision": 1}})
        adapter = HttpFiscalBackendAdapter("https://example.test", batch_path="/import-batches", client=client)
        registry = ApiKeyRegistry()
        registry.register(KEY, list(Scope), label="test")
        service = FiscalMCPService(adapter, registry, HMACConfirmationVerifier("test-confirmation-secret"))

        bad_ids = (
            f"../transactions/{TX_1_ID}/void",
            f"../transactions/{TX_1_ID}/void#",
            "foo/bar",
            f"{BATCH_1_ID}?x=1",
            f"{BATCH_1_ID}#frag",
            f" {BATCH_1_ID} ",
            f"{{{BATCH_1_ID}}}",
            f"urn:uuid:{BATCH_1_ID}",
            "batch-1",
            "%2e%2e%2ftransactions",
        )

        # Every path-interpolated tool must reject all injection payloads before emitting any HTTP request.
        for bad in bad_ids:
            for tool, args, expected_field in (
                ("fiscal_get_import_batch", {"batch_id": bad}, "batch_id"),
                ("fiscal_validate_import_batch", {"batch_id": bad, "expected_version": 1}, "batch_id"),
                ("fiscal_ignore_import_batch", {"batch_id": bad, "expected_version": 1}, "batch_id"),
                (
                    "fiscal_commit_import_batch",
                    {"batch_id": bad, "expected_version": 1, "idempotency_key": "commit-bad-01"},
                    "batch_id",
                ),
                ("fiscal_check_installment", {"transaction_id": bad}, "transaction_id"),
                ("fiscal_list_installment_plans", {"plan_id": bad}, "plan_id"),
                ("fiscal_list_credit_cycle_transactions", {"cycle_id": bad}, "cycle_id"),
                ("fiscal_void_transaction", {"transaction_id": bad, "expected_version": 1}, "transaction_id"),
                (
                    "fiscal_update_transaction",
                    {"transaction_id": bad, "expected_version": 1, "title": "x"},
                    "transaction_id",
                ),
                ("fiscal_confirm_cash_flow_item", {"item_id": bad, "expected_version": 1}, "item_id"),
                ("fiscal_cancel_cash_flow_item", {"item_id": bad, "expected_version": 1}, "item_id"),
                (
                    "fiscal_settle_cash_flow_item",
                    {
                        "item_id": bad,
                        "expected_version": 1,
                        "actual_amount_minor": 100,
                        "occurred_at": "2026-10-01T10:00:00+08:00",
                        "account_id": ACC_1_ID,
                        "idempotency_key": "settle-bad-01",
                    },
                    "item_id",
                ),
                ("fiscal_submit_reimbursement", {"claim_id": bad, "expected_version": 1}, "claim_id"),
                (
                    "fiscal_update_reimbursement",
                    {"claim_id": bad, "expected_version": 1, "title": "x", "idempotency_key": "update-bad-01"},
                    "claim_id",
                ),
                (
                    "fiscal_record_reimbursement_receipt",
                    {
                        "claim_id": bad,
                        "expected_claim_version": 1,
                        "amount_minor": 100,
                        "received_at": "2026-10-01T10:00:00+08:00",
                        "destination_account_id": ACC_1_ID,
                        "title": "x",
                        "idempotency_key": "receipt-bad-01",
                    },
                    "claim_id",
                ),
                (
                    "fiscal_cancel_reimbursement_outstanding",
                    {"claim_id": bad, "expected_version": 1, "idempotency_key": "cancel-bad-01"},
                    "claim_id",
                ),
            ):
                with self.assertRaises(FiscalMCPError) as caught:
                    run(service.invoke(tool, args, api_key=KEY))
                self.assertEqual(caught.exception.code, "invalid_params", (tool, bad))
                self.assertEqual((caught.exception.details or {}).get("field"), expected_field, (tool, bad))

        # Every non-path resource UUID field (query params & nested bodies) must also reject invalid UUIDs.
        non_path_cases = (
            ("fiscal_create_category", {"name": "x", "direction": "expense", "parent_id": "cat-parent"}, "parent_id"),
            ("fiscal_list_cash_flow_items", {"account_id": "acc-1"}, "account_id"),
            (
                "fiscal_create_cash_flow_item",
                {
                    "title": "x",
                    "direction": "transfer",
                    "planned_amount_minor": 100,
                    "expected_date": "2026-10-01",
                    "account_id": "acc-1",
                    "idempotency_key": "cf-bad-acc-01",
                },
                "account_id",
            ),
            (
                "fiscal_create_cash_flow_item",
                {
                    "title": "x",
                    "direction": "transfer",
                    "planned_amount_minor": 100,
                    "expected_date": "2026-10-01",
                    "account_id": ACC_1_ID,
                    "destination_account_id": "acc-2",
                    "idempotency_key": "cf-bad-dst-01",
                },
                "destination_account_id",
            ),
            (
                "fiscal_create_cash_flow_item",
                {
                    "title": "x",
                    "direction": "outflow",
                    "planned_amount_minor": 100,
                    "expected_date": "2026-10-01",
                    "category_id": "cat-1",
                    "idempotency_key": "cf-bad-cat-01",
                },
                "category_id",
            ),
            (
                "fiscal_settle_cash_flow_item",
                {
                    "item_id": ITEM_1_ID,
                    "expected_version": 1,
                    "actual_amount_minor": 100,
                    "occurred_at": "2026-10-01T10:00:00+08:00",
                    "account_id": "acc-1",
                    "idempotency_key": "settle-bad-acc",
                },
                "account_id",
            ),
            (
                "fiscal_settle_cash_flow_item",
                {
                    "item_id": ITEM_1_ID,
                    "expected_version": 1,
                    "actual_amount_minor": 100,
                    "occurred_at": "2026-10-01T10:00:00+08:00",
                    "account_id": ACC_1_ID,
                    "destination_account_id": "acc-2",
                    "idempotency_key": "settle-bad-dst",
                },
                "destination_account_id",
            ),
            (
                "fiscal_settle_cash_flow_item",
                {
                    "item_id": ITEM_1_ID,
                    "expected_version": 1,
                    "actual_amount_minor": 100,
                    "occurred_at": "2026-10-01T10:00:00+08:00",
                    "account_id": ACC_1_ID,
                    "category_id": "cat-1",
                    "idempotency_key": "settle-bad-cat",
                },
                "category_id",
            ),
            ("fiscal_list_reimbursements", {"expense_transaction_id": "tx-1"}, "expense_transaction_id"),
            (
                "fiscal_create_reimbursement",
                {
                    "title": "x",
                    "counterparty_name": "co",
                    "expenses": [{"transaction_id": "tx-1", "amount_minor": 100}],
                    "idempotency_key": "reimb-bad-01",
                },
                "expenses[0].transaction_id",
            ),
            (
                "fiscal_update_reimbursement",
                {
                    "claim_id": CLAIM_1_ID,
                    "expected_version": 1,
                    "expenses": [{"transaction_id": "tx-1", "amount_minor": 100}],
                    "idempotency_key": "reimb-upd-bad",
                },
                "expenses[0].transaction_id",
            ),
            (
                "fiscal_record_reimbursement_receipt",
                {
                    "claim_id": CLAIM_1_ID,
                    "expected_claim_version": 1,
                    "amount_minor": 100,
                    "received_at": "2026-10-01T10:00:00+08:00",
                    "destination_account_id": "acc-1",
                    "title": "x",
                    "idempotency_key": "receipt-bad-dst",
                },
                "destination_account_id",
            ),
            (
                "fiscal_update_transaction",
                {"transaction_id": TX_1_ID, "expected_version": 1, "account_id": "acc-1"},
                "account_id",
            ),
            (
                "fiscal_update_transaction",
                {"transaction_id": TX_1_ID, "expected_version": 1, "category_id": "cat-1"},
                "category_id",
            ),
            (
                "fiscal_update_transaction",
                {"transaction_id": TX_1_ID, "expected_version": 1, "destination_account_id": "acc-2"},
                "destination_account_id",
            ),
            (
                "fiscal_update_transaction",
                {"transaction_id": TX_1_ID, "expected_version": 1, "credit_cycle_id": "cyc-1"},
                "credit_cycle_id",
            ),
            ("fiscal_list_installment_plans", {"account_id": "acc-1"}, "account_id"),
            (
                "fiscal_convert_to_installment",
                {
                    "transaction_id": "tx-1",
                    "installment_count": 3,
                    "start_statement_date": "2026-11-08",
                    "idempotency_key": "conv-bad-tx-01",
                },
                "transaction_id",
            ),
            (
                "fiscal_convert_to_installment",
                {
                    "transaction_id": TX_1_ID,
                    "installment_count": 3,
                    "start_statement_date": "2026-11-08",
                    "total_fee_minor": 100,
                    "fee_category_id": "cat-fee",
                    "fee_occurred_at": "2026-11-01T10:00:00+08:00",
                    "idempotency_key": "conv-bad-fee-01",
                },
                "fee_category_id",
            ),
            ("fiscal_search_ledger", {"account_id": "acc-1"}, "account_id"),
            ("fiscal_search_ledger", {"category_id": "cat-1"}, "category_id"),
            ("fiscal_export_transactions", {"account_id": "acc-1"}, "account_id"),
            ("fiscal_export_transactions", {"category_id": "cat-1"}, "category_id"),
            (
                "fiscal_create_import_batch",
                {
                    "source": "structured",
                    "original_content_sha256": "a" * 64,
                    "candidates": [
                        {
                            "client_id": "row-1",
                            "kind": "expense",
                            "amount_minor": 100,
                            "occurred_at": "2026-10-01T10:00:00+08:00",
                            "title": "Coffee",
                            "account_id": "acc-1",
                        }
                    ],
                    "idempotency_key": "batch-bad-acc-01",
                },
                "candidates[0].account_id",
            ),
            (
                "fiscal_create_import_batch",
                {
                    "source": "structured",
                    "original_content_sha256": "a" * 64,
                    "candidates": [
                        {
                            "client_id": "row-1",
                            "kind": "repayment",
                            "amount_minor": 100,
                            "occurred_at": "2026-10-01T10:00:00+08:00",
                            "title": "Repay",
                            "account_id": ACC_1_ID,
                            "destination_account_id": ACC_CARD_ID,
                            "credit_cycle_id": "cyc-1",
                        }
                    ],
                    "idempotency_key": "batch-bad-cyc-01",
                },
                "candidates[0].credit_cycle_id",
            ),
            (
                "fiscal_get_period_drill_down",
                {"period_kind": "month", "period": "2026-12", "expected_data_revision": 1, "category_id": "cat-1"},
                "category_id",
            ),
            (
                "fiscal_get_period_drill_down",
                {"period_kind": "month", "period": "2026-12", "expected_data_revision": 1, "account_id": "acc-1"},
                "account_id",
            ),
            (
                "fiscal_get_period_drill_down",
                {"period_kind": "month", "period": "2026-12", "expected_data_revision": 1, "merchant_id": "merch-1"},
                "merchant_id",
            ),
            ("fiscal_get_installment_liabilities", {"account_id": "acc-1"}, "account_id"),
        )
        for tool, args, expected_field in non_path_cases:
            with self.assertRaises(FiscalMCPError) as caught:
                run(service.invoke(tool, args, api_key=KEY))
            self.assertEqual(caught.exception.code, "invalid_params", (tool, expected_field))
            self.assertEqual((caught.exception.details or {}).get("field"), expected_field, (tool, expected_field))

        self.assertEqual(len(client.calls), 0)

        # Valid uppercase UUIDs are accepted and normalized to canonical lowercase in backend requests.
        run(service.invoke("fiscal_get_import_batch", {"batch_id": BATCH_1_ID.upper()}, api_key=KEY))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0][1], f"https://example.test/import-batches/{BATCH_1_ID}")

    def test_http_adapter_direct_calls_reject_path_injection_without_request(self) -> None:
        client = RecordingClient(body={"id": BATCH_1_ID, "items": []})
        adapter = HttpFiscalBackendAdapter("https://example.test", batch_path="/import-batches", client=client)
        bad_id = f"../transactions/{TX_1_ID}/void#"

        direct_calls = (
            lambda: adapter.get_import_batch(bad_id),
            lambda: adapter.validate_import_batch(bad_id, 1),
            lambda: adapter.commit_import_batch(bad_id, 1, "v1.tok", "idem-1234"),
            lambda: adapter.ignore_import_batch(bad_id, 1, "nope"),
            lambda: adapter.get_transaction(bad_id),
            lambda: adapter.replace_transaction(bad_id, {"expected_version": 1}),
            lambda: adapter.void_transaction(bad_id, 1),
            lambda: adapter.installment_eligibility(bad_id),
            lambda: adapter.settle_cash_flow_item(bad_id, {"expected_version": 1}, "idem-1234"),
            lambda: adapter.confirm_cash_flow_item(bad_id, 1, "occurrence"),
            lambda: adapter.cancel_cash_flow_item(bad_id, 1, "occurrence"),
            lambda: adapter.get_reimbursement(bad_id),
            lambda: adapter.preview_reimbursement_update(bad_id, {}),
            lambda: adapter.update_reimbursement(bad_id, {}, "idem-1234"),
            lambda: adapter.submit_reimbursement(bad_id, 1),
            lambda: adapter.preview_reimbursement_receipt(bad_id, {}),
            lambda: adapter.create_reimbursement_receipt(bad_id, {}, "idem-1234"),
            lambda: adapter.preview_reimbursement_cancel(bad_id, 1),
            lambda: adapter.cancel_reimbursement_outstanding(bad_id, 1, "tok", "idem-1234"),
            lambda: adapter.get_installment_plan(bad_id),
            lambda: adapter.list_credit_cycles(bad_id, None),
            lambda: adapter.list_credit_cycle_transactions(bad_id),
            lambda: adapter.get_installment_liabilities(bad_id),
            lambda: adapter.get_monthly_report("../transactions"),
            lambda: adapter.get_yearly_report("2026?x=1"),
            lambda: adapter.export_report("month", "2026-10#frag", "csv"),
            lambda: adapter.export_report("other", "2026", "csv"),
        )
        for call in direct_calls:
            with self.assertRaises(FiscalMCPError) as caught:
                run(call())
            self.assertEqual(caught.exception.code, "invalid_params")
        self.assertEqual(len(client.calls), 0)


if __name__ == "__main__":
    unittest.main()

