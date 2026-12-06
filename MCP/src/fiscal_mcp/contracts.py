"""Public Fiscal MCP tool contracts.

This module is intentionally independent of the Fiscal backend's Pydantic
models.  The backend may evolve internally while the Agent-facing contract
stays stable.  Inputs are validated at the MCP boundary and only JSON-safe
objects leave this package.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any, Mapping

from .errors import FiscalMCPError, invalid_params

PERIOD_RE = re.compile(r"^[0-9]{4}-(?:0[1-9]|1[0-2])$")
YEAR_RE = re.compile(r"^[0-9]{4}$")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
MAX_CANDIDATES = 500
MAX_TEXT_LENGTH = 2_000

CANDIDATE_PROPERTIES: dict[str, Any] = {
    "client_id": {"type": "string", "minLength": 1, "maxLength": 120},
    "kind": {"type": "string", "minLength": 1, "maxLength": 32},
    "amount_minor": {"type": "integer", "minimum": 1},
    "occurred_at": {"type": "string", "format": "date-time"},
    "title": {"type": "string", "minLength": 1, "maxLength": 120},
    "note": {"type": ["string", "null"], "maxLength": 500},
    "account_id": {"type": ["string", "null"], "format": "uuid"},
    "category_id": {"type": ["string", "null"], "format": "uuid"},
    "destination_account_id": {"type": ["string", "null"], "format": "uuid"},
    "credit_cycle_id": {
        "type": ["string", "null"],
        "format": "uuid",
        "description": "Required for repayments to fixed-cycle credit accounts; pick from fiscal_list_accounts open_cycles.",
    },
    "field_confidences": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 10000}},
    "overall_confidence_bps": {"type": "integer", "minimum": 0, "maximum": 10000},
    "missing_fields": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
    "source_text": {"type": "string", "maxLength": MAX_TEXT_LENGTH},
}


ACCOUNT_PROPERTIES: dict[str, Any] = {
    "name": {"type": "string", "minLength": 1, "maxLength": 80},
    "kind": {"type": "string", "enum": ["cash", "debit", "credit"], "description": "cash for wallets such as WeChat/Alipay balance, debit for bank cards, credit for credit cards/loans."},
    "opening_balance_minor": {"type": "integer", "description": "Integer fen. Positive debt for credit accounts."},
    "institution": {"type": ["string", "null"], "maxLength": 80},
    "last_four": {"type": ["string", "null"], "pattern": r"^[0-9]{4}$"},
    "credit_limit_minor": {"type": ["integer", "null"], "minimum": 1},
    "statement_day": {"type": ["integer", "null"], "minimum": 1, "maximum": 28},
    "due_day": {"type": ["integer", "null"], "minimum": 1, "maximum": 28},
    "cycle_mode": {"type": ["string", "null"], "enum": ["statement_day_cutoff", "previous_calendar_month", "on_demand", None]},
    "opening_balance_as_of_date": {"type": ["string", "null"], "format": "date"},
    "opening_due_date": {"type": ["string", "null"], "format": "date"},
}
CATEGORY_PROPERTIES: dict[str, Any] = {
    "name": {"type": "string", "minLength": 1, "maxLength": 80},
    "direction": {"type": "string", "enum": ["income", "expense"]},
    "parent_id": {"type": ["string", "null"], "format": "uuid"},
    "icon": {"type": "string", "maxLength": 80, "default": "tag"},
    "color_hex": {"type": "string", "pattern": r"^#[0-9A-Fa-f]{6}$", "default": "#6B7280"},
    "aliases": {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 20},
    "examples": {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 20},
    "is_balance_adjustment": {
        "type": "boolean",
        "default": False,
        "description": "True for balance-adjustment categories excluded from income/expense reports.",
    },
}


CASH_FLOW_CREATE_PROPERTIES: dict[str, Any] = {
    "title": {"type": "string", "minLength": 1, "maxLength": 120},
    "note": {"type": ["string", "null"], "maxLength": 500},
    "direction": {"type": "string", "enum": ["inflow", "outflow", "transfer"]},
    "planned_amount_minor": {"type": "integer", "minimum": 1, "description": "Integer fen."},
    "expected_date": {"type": "string", "format": "date", "description": "Asia/Shanghai business date."},
    "account_id": {"type": ["string", "null"], "format": "uuid"},
    "destination_account_id": {"type": ["string", "null"], "format": "uuid", "description": "Transfers only."},
    "category_id": {"type": ["string", "null"], "format": "uuid", "description": "Not allowed for transfers."},
    "recurrence": {"type": ["string", "null"], "enum": ["monthly", None]},
    "recurrence_end_date": {"type": ["string", "null"], "format": "date"},
    "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
}
CASH_FLOW_SETTLE_PROPERTIES: dict[str, Any] = {
    "item_id": {"type": "string", "format": "uuid"},
    "expected_version": {"type": "integer", "minimum": 1},
    "actual_amount_minor": {"type": "integer", "minimum": 1, "description": "Integer fen actually received or paid."},
    "occurred_at": {"type": "string", "format": "date-time"},
    "account_id": {"type": "string", "format": "uuid"},
    "destination_account_id": {"type": ["string", "null"], "format": "uuid"},
    "category_id": {"type": ["string", "null"], "format": "uuid"},
    "title": {"type": ["string", "null"], "maxLength": 120},
    "note": {"type": ["string", "null"], "maxLength": 500},
    "complete_remaining": {"type": "boolean", "default": True, "description": "False keeps the rest of a partially settled plan open."},
    "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
}
CASH_FLOW_CONFIRM_PROPERTIES: dict[str, Any] = {
    "item_id": {"type": "string", "format": "uuid"},
    "expected_version": {"type": "integer", "minimum": 1},
}
CASH_FLOW_CANCEL_PROPERTIES: dict[str, Any] = {
    "item_id": {"type": "string", "format": "uuid"},
    "expected_version": {"type": "integer", "minimum": 1},
    "scope": {"type": "string", "enum": ["occurrence", "this_and_future"], "default": "occurrence"},
}


REIMBURSEMENT_CREATE_PROPERTIES: dict[str, Any] = {
    "title": {"type": "string", "minLength": 1, "maxLength": 120},
    "counterparty_name": {"type": "string", "minLength": 1, "maxLength": 120, "description": "Who pays you back, e.g. the company."},
    "expected_date": {"type": ["string", "null"], "format": "date"},
    "note": {"type": ["string", "null"], "maxLength": 500},
    "expenses": {
        "type": "array",
        "minItems": 1,
        "maxItems": 100,
        "items": {
            "type": "object",
            "properties": {
                "transaction_id": {"type": "string", "format": "uuid"},
                "amount_minor": {"type": "integer", "minimum": 1, "description": "Reimbursable fen for this expense; at most its available_minor."},
            },
            "required": ["transaction_id", "amount_minor"],
            "additionalProperties": False,
        },
    },
    "submit": {"type": "boolean", "default": True, "description": "Submit at once so the expected refund appears in planned cash flow; false keeps a draft."},
    "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
}
REIMBURSEMENT_RECEIPT_PROPERTIES: dict[str, Any] = {
    "claim_id": {"type": "string", "format": "uuid"},
    "expected_claim_version": {"type": "integer", "minimum": 1},
    "amount_minor": {"type": "integer", "minimum": 1, "description": "Integer fen actually received."},
    "received_at": {"type": "string", "format": "date-time"},
    "destination_account_id": {"type": "string", "format": "uuid"},
    "title": {"type": "string", "minLength": 1, "maxLength": 120},
    "note": {"type": ["string", "null"], "maxLength": 500},
    "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
}


MANUAL_TRANSACTION_KINDS = (
    "income",
    "expense",
    "transfer",
    "credit_purchase",
    "repayment",
    "borrowing",
)
ALL_TRANSACTION_KINDS = (
    *MANUAL_TRANSACTION_KINDS,
    "loan_principal",
    "credit_principal_waiver",
    "credit_fee_refund",
    "credit_settlement_fee",
    "installment_fee",
    "installment_refund",
    "reimbursement_receipt",
)
TRANSACTION_SOURCES = (
    "manual",
    "system",
    "ai_text",
    "ocr",
    "legacy_import",
    "cash_flow",
    "statement_import",
)
TRANSACTION_CLASSIFICATIONS = ("all", "categorized", "uncategorized")

LEDGER_FILTER_PROPERTIES: dict[str, Any] = {
    "date_from": {"type": "string", "format": "date"},
    "date_to": {"type": "string", "format": "date"},
    "amount_min_minor": {"type": "integer", "minimum": 1},
    "amount_max_minor": {"type": "integer", "minimum": 1},
    "category_id": {"type": "string", "format": "uuid"},
    "account_id": {"type": "string", "format": "uuid"},
    "query": {"type": "string", "maxLength": 120},
    "kind": {"type": "string", "enum": list(ALL_TRANSACTION_KINDS)},
    "source": {"type": "string", "enum": list(TRANSACTION_SOURCES)},
    "include_voided": {"type": "boolean", "default": False},
    "classification": {
        "type": "string",
        "enum": list(TRANSACTION_CLASSIFICATIONS),
        "default": "all",
    },
}

TRANSACTION_UPDATE_PROPERTIES: dict[str, Any] = {
    "transaction_id": {"type": "string", "format": "uuid"},
    "expected_version": {"type": "integer", "minimum": 1},
    "kind": {"type": "string", "enum": list(MANUAL_TRANSACTION_KINDS)},
    "amount_minor": {"type": "integer", "minimum": 1},
    "occurred_at": {
        "type": "string",
        "format": "date-time",
        "description": "Timezone-aware ISO date-time.",
    },
    "title": {"type": "string", "minLength": 1, "maxLength": 120},
    "note": {"type": ["string", "null"], "maxLength": 500, "description": "null clears the note."},
    "account_id": {"type": "string", "format": "uuid"},
    "category_id": {"type": ["string", "null"], "format": "uuid"},
    "destination_account_id": {"type": ["string", "null"], "format": "uuid"},
    "credit_cycle_id": {"type": ["string", "null"], "format": "uuid"},
}
TRANSACTION_VOID_PROPERTIES: dict[str, Any] = {
    "transaction_id": {"type": "string", "format": "uuid"},
    "expected_version": {"type": "integer", "minimum": 1},
}
REIMBURSEMENT_LIST_PROPERTIES: dict[str, Any] = {
    "status": {
        "type": "string",
        "enum": [
            "draft",
            "pending",
            "partial_received",
            "received",
            "cancelled",
            "partially_received_cancelled",
        ],
    },
    "query": {"type": "string", "maxLength": 120},
    "expense_transaction_id": {"type": "string", "format": "uuid"},
    "include_archived": {"type": "boolean", "default": False},
    "include_voided": {"type": "boolean", "default": False},
    "cursor": {"type": ["string", "null"], "minLength": 1},
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
}
PERIOD_DRILL_DOWN_PROPERTIES: dict[str, Any] = {
    "period_kind": {"type": "string", "enum": ["month", "year"]},
    "period": {"type": "string", "description": "YYYY-MM for month, YYYY for year."},
    "expected_data_revision": {"type": "integer", "minimum": 0},
    "category_id": {"type": ["string", "null"], "format": "uuid"},
    "account_id": {"type": ["string", "null"], "format": "uuid"},
    "merchant_id": {"type": ["string", "null"], "format": "uuid"},
    "source": {"type": ["string", "null"], "enum": [*TRANSACTION_SOURCES, None]},
    "cursor": {"type": ["string", "null"], "minLength": 1},
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
}
CREDIT_CYCLE_TRANSACTIONS_PROPERTIES: dict[str, Any] = {
    "cycle_id": {"type": "string", "format": "uuid"},
    "cursor": {"type": ["string", "null"], "minLength": 1},
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
}
SPENDING_REPORT_PROPERTIES: dict[str, Any] = {
    "date_from": {"type": "string", "format": "date"},
    "date_to": {"type": "string", "format": "date"},
}
INSTALLMENT_LIABILITIES_PROPERTIES: dict[str, Any] = {
    "account_id": {
        "type": ["string", "null"],
        "format": "uuid",
        "description": "Optional credit account ID; omit to aggregate across all credit accounts.",
    },
}
MONTHLY_TREND_PROPERTIES: dict[str, Any] = {
    "months": {"type": "integer", "minimum": 1, "maximum": 24, "default": 12},
    "end_month": {
        "type": "string",
        "pattern": r"^\d{4}-(0[1-9]|1[0-2])$",
        "description": "Ending YYYY-MM month (inclusive); defaults to current Asia/Shanghai month.",
    },
}
REIMBURSEMENT_UPDATE_PROPERTIES: dict[str, Any] = {
    "claim_id": {"type": "string", "format": "uuid"},
    "expected_version": {"type": "integer", "minimum": 1},
    "title": {"type": "string", "minLength": 1, "maxLength": 120},
    "counterparty_name": {"type": "string", "minLength": 1, "maxLength": 120},
    "expected_date": {"type": ["string", "null"], "format": "date", "description": "null clears the date."},
    "note": {"type": ["string", "null"], "maxLength": 500},
    "expenses": {
        "type": "array",
        "minItems": 1,
        "maxItems": 100,
        "description": "Full replacement of the claimed expenses; omit to keep them unchanged.",
        "items": REIMBURSEMENT_CREATE_PROPERTIES["expenses"]["items"],
    },
    "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
}

# Copied from Backend InstallmentPlanStatus. The gateway does not interpret them.
INSTALLMENT_PLAN_STATUSES = ("active", "completed", "settled_early", "partially_cancelled", "cancelled")
INSTALLMENT_LIST_PROPERTIES: dict[str, Any] = {
    "plan_id": {"type": "string", "format": "uuid", "description": "Return this plan, including its periods, instead of a page."},
    "account_id": {"type": "string", "format": "uuid"},
    "status": {"type": "string", "enum": list(INSTALLMENT_PLAN_STATUSES)},
    "cursor": {"type": "string", "minLength": 1},
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
}
INSTALLMENT_CONVERT_PROPERTIES: dict[str, Any] = {
    "transaction_id": {"type": "string", "format": "uuid", "description": "Posted credit purchase to convert."},
    "installment_count": {"type": "integer", "minimum": 2, "maximum": 60},
    "start_statement_date": {
        "type": "string",
        "format": "date",
        "description": "statement_date of a fiscal_check_installment start_option with eligible=true.",
    },
    "total_fee_minor": {
        "type": "integer",
        "minimum": 0,
        "default": 0,
        "description": "Integer fen. Zero forbids fee fields; a positive fee requires fee_category_id and fee_occurred_at.",
    },
    "fee_category_id": {"type": "string", "format": "uuid"},
    "fee_occurred_at": {"type": "string", "format": "date-time", "description": "Timezone-aware time the fee occurred."},
    "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
}


class Scope(str, Enum):
    READ_REPORTS = "read:reports"
    READ_LEDGER = "read:ledger"
    STAGE_IMPORTS = "stage:imports"
    COMMIT_IMPORTS = "commit:imports"
    EXPORT_REPORTS = "export:reports"


class ImportSource(str, Enum):
    TEXT = "text"
    STRUCTURED = "structured"
    OCR = "ocr"
    SHORTCUT_TEXT = "shortcut_text"


class BatchStatus(str, Enum):
    PENDING = "pending"
    VALIDATED = "validated"
    IGNORED = "ignored"
    COMMITTED = "committed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    scope: Scope
    input_schema: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


def _object_schema(
    properties: dict[str, Any],
    required: list[str],
    *,
    additional_properties: bool = False,
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": additional_properties,
    }


def tool_definitions() -> tuple[ToolDefinition, ...]:
    """Return the versioned first-stage tool list in stable display order."""

    return (
        ToolDefinition(
            "fiscal_get_monthly_report",
            "Read the Fiscal monthly report for a YYYY-MM period.",
            Scope.READ_REPORTS,
            _object_schema(
                {"period": {"type": "string", "pattern": r"^\d{4}-(0[1-9]|1[0-2])$"}},
                ["period"],
            ),
        ),
        ToolDefinition(
            "fiscal_get_yearly_report",
            "Read the Fiscal yearly report for a YYYY period.",
            Scope.READ_REPORTS,
            _object_schema(
                {"year": {"type": "string", "pattern": r"^\d{4}$"}},
                ["year"],
            ),
        ),
        ToolDefinition(
            "fiscal_list_accounts",
            "List Fiscal accounts with IDs, kind and cycle mode; fixed-cycle credit accounts include unsettled cycles.",
            Scope.READ_LEDGER,
            _object_schema({"include_archived": {"type": "boolean", "default": False}}, []),
        ),
        ToolDefinition(
            "fiscal_list_categories",
            "List Fiscal categories with IDs, direction, parent and aliases for classifying candidates.",
            Scope.READ_LEDGER,
            _object_schema(
                {
                    "direction": {"type": "string", "enum": ["income", "expense"]},
                    "include_archived": {"type": "boolean", "default": False},
                },
                [],
            ),
        ),
        ToolDefinition(
            "fiscal_create_account",
            "Create a Fiscal account (wallet, bank card or credit account); requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(ACCOUNT_PROPERTIES, ["name", "kind", "opening_balance_minor"]),
        ),
        ToolDefinition(
            "fiscal_create_category",
            "Create an income or expense category; aliases/examples improve classification. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(CATEGORY_PROPERTIES, ["name", "direction"]),
        ),
        ToolDefinition(
            "fiscal_list_cash_flow_items",
            "List planned future cash flows (manual plans, credit-cycle dues, reimbursements). Pass month=YYYY-MM for settled/cancelled history.",
            Scope.READ_LEDGER,
            _object_schema(
                {
                    "account_id": {"type": "string", "format": "uuid"},
                    "month": {"type": "string", "pattern": r"^\d{4}-(0[1-9]|1[0-2])$"},
                },
                [],
            ),
        ),
        ToolDefinition(
            "fiscal_get_cash_flow_outlook",
            "Read the next N days (default 30) of cash: current cash, expected inflow/outflow, projected balance and known future events.",
            Scope.READ_REPORTS,
            _object_schema({"window_days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 30}}, []),
        ),
        ToolDefinition(
            "fiscal_create_cash_flow_item",
            "Create a planned future inflow/outflow/transfer (optionally monthly until an end date); requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(CASH_FLOW_CREATE_PROPERTIES, ["title", "direction", "planned_amount_minor", "expected_date", "idempotency_key"]),
        ),
        ToolDefinition(
            "fiscal_confirm_cash_flow_item",
            "Mark one expected plan occurrence as confirmed (it will happen); a plan must be confirmed before it can be settled. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(CASH_FLOW_CONFIRM_PROPERTIES, ["item_id", "expected_version"]),
        ),
        ToolDefinition(
            "fiscal_settle_cash_flow_item",
            "Post a confirmed planned cash flow to the ledger once money actually moved; requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(CASH_FLOW_SETTLE_PROPERTIES, ["item_id", "expected_version", "actual_amount_minor", "occurred_at", "account_id", "idempotency_key"]),
        ),
        ToolDefinition(
            "fiscal_cancel_cash_flow_item",
            "Cancel a planned cash flow that will not happen (this occurrence or this and future ones); requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(CASH_FLOW_CANCEL_PROPERTIES, ["item_id", "expected_version"]),
        ),
        ToolDefinition(
            "fiscal_list_reimbursements",
            "List reimbursement claims with counterparty, claimed/received/outstanding amounts, expenses and status.",
            Scope.READ_LEDGER,
            _object_schema(REIMBURSEMENT_LIST_PROPERTIES, []),
        ),
        ToolDefinition(
            "fiscal_list_reimbursable_expenses",
            "List posted expenses that can still be reimbursed, with available_minor per transaction.",
            Scope.READ_LEDGER,
            _object_schema(
                {
                    "query": {"type": "string", "maxLength": 120},
                    "date_from": {"type": "string", "format": "date"},
                    "date_to": {"type": "string", "format": "date"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                },
                [],
            ),
        ),
        ToolDefinition(
            "fiscal_create_reimbursement",
            "Mark one or more expenses as reimbursable by one counterparty; submitted claims appear as expected inflow. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(REIMBURSEMENT_CREATE_PROPERTIES, ["title", "counterparty_name", "expenses", "idempotency_key"]),
        ),
        ToolDefinition(
            "fiscal_submit_reimbursement",
            "Submit a draft reimbursement so its outstanding refund appears in planned cash flow. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema({"claim_id": {"type": "string", "format": "uuid"}, "expected_version": {"type": "integer", "minimum": 1}}, ["claim_id", "expected_version"]),
        ),
        ToolDefinition(
            "fiscal_record_reimbursement_receipt",
            "Record money actually paid back for a claim (partial receipts allowed); posts an inflow to the destination account. If the outcome is unknown, retry with exactly the same arguments and idempotency_key; never retry with a new key before checking fiscal_list_reimbursements. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(REIMBURSEMENT_RECEIPT_PROPERTIES, ["claim_id", "expected_claim_version", "amount_minor", "received_at", "destination_account_id", "title", "idempotency_key"]),
        ),
        ToolDefinition(
            "fiscal_cancel_reimbursement_outstanding",
            "Give up the unpaid remainder of a claim; amounts already received stay. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(
                {"claim_id": {"type": "string", "format": "uuid"}, "expected_version": {"type": "integer", "minimum": 1}, "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128}},
                ["claim_id", "expected_version", "idempotency_key"],
            ),
        ),
        ToolDefinition(
            "fiscal_update_transaction",
            "Edit a posted manual transaction (kind, amount_minor, occurred_at, title, note, account_id, category_id, destination_account_id, credit_cycle_id); incompatible references are cleared automatically on kind switches and backend invariants apply. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(TRANSACTION_UPDATE_PROPERTIES, ["transaction_id", "expected_version"]),
        ),
        ToolDefinition(
            "fiscal_update_reimbursement",
            "Edit a reimbursement claim (title, counterparty, expected date, note, or its full expense list) without creating a new claim. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(REIMBURSEMENT_UPDATE_PROPERTIES, ["claim_id", "expected_version", "idempotency_key"]),
        ),
        ToolDefinition(
            "fiscal_list_installment_plans",
            "List installment plans, or return one plan including its periods when plan_id is set.",
            Scope.READ_LEDGER,
            _object_schema(INSTALLMENT_LIST_PROPERTIES, []),
        ),
        ToolDefinition(
            "fiscal_check_installment",
            "Check whether a posted credit purchase can be converted to installments. Eligible only when that purchase's statement date has not arrived and the cycle has no repayment or waiver after the purchase. Only a start_options entry with eligible=true may be used as start_statement_date.",
            Scope.READ_LEDGER,
            _object_schema({"transaction_id": {"type": "string", "format": "uuid"}}, ["transaction_id"]),
        ),
        ToolDefinition(
            "fiscal_convert_to_installment",
            "Convert a posted credit purchase into an installment plan. The whole purchase still counts as spending on its purchase date; installments only decide the amount due on each statement. If the outcome is unknown, retry with exactly the same arguments and idempotency_key; never retry with a new key before checking fiscal_list_installment_plans. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(
                INSTALLMENT_CONVERT_PROPERTIES,
                ["transaction_id", "installment_count", "start_statement_date", "idempotency_key"],
            ),
        ),
        ToolDefinition(
            "fiscal_search_ledger",
            "Search posted Fiscal ledger transactions with cursor pagination and kind/source/classification/voided filters.",
            Scope.READ_LEDGER,
            _object_schema(
                {
                    **LEDGER_FILTER_PROPERTIES,
                    "cursor": {"type": ["string", "null"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                },
                [],
            ),
        ),
        ToolDefinition(
            "fiscal_create_import_batch",
            "Stage a batch of candidate entries for confirmation; this never posts to the ledger.",
            Scope.STAGE_IMPORTS,
            _object_schema(
                {
                    "source": {"type": "string", "enum": [value.value for value in ImportSource]},
                    "original_content_sha256": {"type": "string", "pattern": r"^[0-9a-fA-F]{64}$"},
                    "candidates": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_CANDIDATES,
                        "items": _object_schema(
                            CANDIDATE_PROPERTIES,
                            ["client_id", "kind", "amount_minor", "occurred_at", "title"],
                        ),
                    },
                    "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
                },
                ["source", "original_content_sha256", "candidates", "idempotency_key"],
            ),
        ),
        ToolDefinition(
            "fiscal_get_import_batch",
            "Read a staged import batch, its candidates, validation and available actions.",
            Scope.STAGE_IMPORTS,
            _object_schema({"batch_id": {"type": "string", "format": "uuid"}}, ["batch_id"]),
        ),
        ToolDefinition(
            "fiscal_validate_import_batch",
            "Validate a staged batch against current accounts, categories and duplicate rules.",
            Scope.STAGE_IMPORTS,
            _object_schema(
                {
                    "batch_id": {"type": "string", "format": "uuid"},
                    "expected_version": {"type": "integer", "minimum": 1},
                },
                ["batch_id", "expected_version"],
            ),
        ),
        ToolDefinition(
            "fiscal_commit_import_batch",
            "Commit a validated batch after a fresh user-approved write operation.",
            Scope.COMMIT_IMPORTS,
            _object_schema(
                {
                    "batch_id": {"type": "string", "format": "uuid"},
                    "expected_version": {"type": "integer", "minimum": 1},
                    "confirmation_token": {"type": "string", "minLength": 16, "maxLength": 512, "description": "Legacy manual credential; TOTP sessions leave this out."},
                    "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
                },
                ["batch_id", "expected_version", "idempotency_key"],
            ),
        ),
        ToolDefinition(
            "fiscal_ignore_import_batch",
            "Ignore a staged batch while retaining its source fingerprint and audit history.",
            Scope.STAGE_IMPORTS,
            _object_schema(
                {
                    "batch_id": {"type": "string", "format": "uuid"},
                    "expected_version": {"type": "integer", "minimum": 1},
                    "reason": {"type": "string", "maxLength": 240},
                },
                ["batch_id", "expected_version"],
            ),
        ),
        ToolDefinition(
            "fiscal_export_report",
            "Export a monthly or yearly Fiscal report as CSV and return a short-lived reference.",
            Scope.EXPORT_REPORTS,
            _object_schema(
                {
                    "period_kind": {"type": "string", "enum": ["month", "year"]},
                    "period": {"type": "string"},
                    "format": {"type": "string", "enum": ["csv"]},
                },
                ["period_kind", "period", "format"],
            ),
        ),
        ToolDefinition(
            "fiscal_void_transaction",
            "Void a posted transaction (soft delete) with expected_version optimistic locking; backend enforces reimbursement, installment and balance invariants. Requires an open write window.",
            Scope.COMMIT_IMPORTS,
            _object_schema(TRANSACTION_VOID_PROPERTIES, ["transaction_id", "expected_version"]),
        ),
        ToolDefinition(
            "fiscal_get_period_drill_down",
            "Drill down into transactions behind a monthly or yearly report at a pinned expected_data_revision, optionally filtered by category, account, merchant or source.",
            Scope.READ_REPORTS,
            _object_schema(
                PERIOD_DRILL_DOWN_PROPERTIES,
                ["period_kind", "period", "expected_data_revision"],
            ),
        ),
        ToolDefinition(
            "fiscal_list_credit_cycle_transactions",
            "List transactions belonging to one credit card billing cycle with cursor pagination.",
            Scope.READ_LEDGER,
            _object_schema(CREDIT_CYCLE_TRANSACTIONS_PROPERTIES, ["cycle_id"]),
        ),
        ToolDefinition(
            "fiscal_get_spending_report",
            "Read hierarchical category spending breakdown (with parent/child categories, real color_hex and icons) and dual-basis daily spending trend for an optional date range.",
            Scope.READ_REPORTS,
            _object_schema(SPENDING_REPORT_PROPERTIES, []),
        ),
        ToolDefinition(
            "fiscal_get_installment_liabilities",
            "Read future scheduled monthly installment principal and fee liabilities for one credit account or aggregated across all credit accounts.",
            Scope.READ_LEDGER,
            _object_schema(INSTALLMENT_LIABILITIES_PROPERTIES, []),
        ),
        ToolDefinition(
            "fiscal_export_transactions",
            "Export filtered ledger transactions as base64-encoded CSV with an Asia/Shanghai filename and data_revision.",
            Scope.EXPORT_REPORTS,
            _object_schema(LEDGER_FILTER_PROPERTIES, []),
        ),
        ToolDefinition(
            "fiscal_get_monthly_trend",
            "Read the last N monthly report summaries (default 12, max 24) in chronological order without recomputing figures.",
            Scope.READ_REPORTS,
            _object_schema(MONTHLY_TREND_PROPERTIES, []),
        ),
    )


def _require_mapping(value: Any, *, field: str = "arguments") -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise invalid_params(f"{field} must be an object", field=field)
    return value


def _required_str(values: Mapping[str, Any], key: str, *, max_length: int = 512) -> str:
    value = values.get(key)
    if not isinstance(value, str) or not value.strip():
        raise invalid_params(f"{key} must be a non-empty string", field=key)
    value = value.strip()
    if len(value) > max_length:
        raise invalid_params(f"{key} exceeds {max_length} characters", field=key)
    return value


def parse_uuid(value: Any, *, field: str) -> str:
    """Strictly parse a canonical 8-4-4-4-12 UUID string and return lowercase str."""
    if not isinstance(value, str) or not value.isascii():
        raise invalid_params(f"{field} must be a valid UUID", field=field)
    try:
        parsed = uuid.UUID(value)
    except ValueError as exc:
        raise invalid_params(f"{field} must be a valid UUID", field=field) from exc
    normalized = str(parsed)
    if value.lower() != normalized:
        raise invalid_params(f"{field} must be a valid UUID", field=field)
    return normalized


def _required_uuid(values: Mapping[str, Any], field: str, *, error_field: str | None = None) -> str:
    return parse_uuid(values.get(field), field=error_field or field)


def _optional_uuid(values: Mapping[str, Any], field: str, *, error_field: str | None = None) -> str | None:
    value = values.get(field)
    if value is None:
        return None
    return parse_uuid(value, field=error_field or field)


def _positive_int(values: Mapping[str, Any], key: str, *, required: bool = False) -> int | None:
    value = values.get(key)
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise invalid_params(f"{key} must be a positive integer", field=key)
    return value


def _optional_date(values: Mapping[str, Any], key: str) -> str | None:
    value = values.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid_params(f"{key} must be an ISO date", field=key)
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise invalid_params(f"{key} must be an ISO date", field=key) from exc
    return value


def _validate_candidate(value: Any, index: int) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise invalid_params("each candidate must be an object", field=f"candidates[{index}]")
    candidate = dict(value)
    unknown = sorted(set(candidate) - set(CANDIDATE_PROPERTIES))
    if unknown:
        raise invalid_params(
            f"candidate contains unsupported fields: {', '.join(unknown)}",
            field=f"candidates[{index}]",
        )
    for key in ("client_id", "kind", "occurred_at", "title"):
        _required_str(candidate, key, max_length=120)
    amount = candidate.get("amount_minor")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise invalid_params("amount_minor must be a positive integer", field=f"candidates[{index}].amount_minor")
    if len(candidate["title"]) > 120:
        raise invalid_params("title exceeds 120 characters", field=f"candidates[{index}].title")
    occurred_at = candidate["occurred_at"]
    try:
        parsed_occurred_at = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise invalid_params("occurred_at must be an ISO date-time", field=f"candidates[{index}].occurred_at") from exc
    if parsed_occurred_at.tzinfo is None or parsed_occurred_at.utcoffset() is None:
        raise invalid_params("occurred_at must include a timezone", field=f"candidates[{index}].occurred_at")
    for key in ("account_id", "category_id", "destination_account_id", "credit_cycle_id"):
        if (parsed_id := _optional_uuid(candidate, key, error_field=f"candidates[{index}].{key}")) is not None:
            candidate[key] = parsed_id
    if candidate.get("note") is not None:
        _required_str(candidate, "note", max_length=500)
    confidences = candidate.get("field_confidences")
    if confidences is not None:
        if not isinstance(confidences, Mapping):
            raise invalid_params("field_confidences must be an object", field=f"candidates[{index}].field_confidences")
        for key, confidence in confidences.items():
            if isinstance(confidence, bool) or not isinstance(confidence, int) or not 0 <= confidence <= 10_000:
                raise invalid_params("confidence must be 0..10000", field=f"candidates[{index}].field_confidences.{key}")
    return candidate


def _reject_unknown(values: Mapping[str, Any], allowed: Mapping[str, Any]) -> None:
    unknown = sorted(set(values) - set(allowed))
    if unknown:
        raise invalid_params(f"unsupported fields: {', '.join(unknown)}", field="arguments")


def _optional_int(values: Mapping[str, Any], key: str, *, low: int, high: int | None = None) -> None:
    value = values.get(key)
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < low or (high is not None and value > high):
        raise invalid_params(f"{key} is out of range", field=key)


def _validate_account(values: Mapping[str, Any]) -> dict[str, Any]:
    """Shape checks only; the backend owns account rules such as credit opening dates."""
    _reject_unknown(values, ACCOUNT_PROPERTIES)
    result = {key: values[key] for key in ACCOUNT_PROPERTIES if values.get(key) is not None}
    result["name"] = _required_str(values, "name", max_length=80)
    if values.get("kind") not in {"cash", "debit", "credit"}:
        raise invalid_params("kind must be cash, debit or credit", field="kind")
    opening = values.get("opening_balance_minor")
    if isinstance(opening, bool) or not isinstance(opening, int):
        raise invalid_params("opening_balance_minor must be an integer amount in fen", field="opening_balance_minor")
    _optional_int(values, "credit_limit_minor", low=1)
    _optional_int(values, "statement_day", low=1, high=28)
    _optional_int(values, "due_day", low=1, high=28)
    for key in ("opening_balance_as_of_date", "opening_due_date"):
        _optional_date(values, key)
    for key in ("institution", "last_four", "cycle_mode"):
        if values.get(key) is not None:
            _required_str(values, key, max_length=80)
    return result


def _validate_category(values: Mapping[str, Any]) -> dict[str, Any]:
    _reject_unknown(values, CATEGORY_PROPERTIES)
    is_balance_adjustment = values.get("is_balance_adjustment", False)
    if not isinstance(is_balance_adjustment, bool):
        raise invalid_params(
            "is_balance_adjustment must be a boolean", field="is_balance_adjustment"
        )
    result: dict[str, Any] = {
        "name": _required_str(values, "name", max_length=80),
        "icon": values.get("icon") or "tag",
        "color_hex": values.get("color_hex") or "#6B7280",
        "aliases": values.get("aliases") or [],
        "examples": values.get("examples") or [],
        "is_balance_adjustment": is_balance_adjustment,
    }
    if values.get("direction") not in {"income", "expense"}:
        raise invalid_params("direction must be income or expense", field="direction")
    result["direction"] = values["direction"]
    if (parent_id := _optional_uuid(values, "parent_id")) is not None:
        result["parent_id"] = parent_id
    if not isinstance(result["icon"], str) or len(result["icon"]) > 80:
        raise invalid_params("icon must be at most 80 characters", field="icon")
    if not isinstance(result["color_hex"], str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", result["color_hex"]):
        raise invalid_params("color_hex must look like #RRGGBB", field="color_hex")
    for key in ("aliases", "examples"):
        items = result[key]
        if not isinstance(items, list) or len(items) > 20 or not all(isinstance(item, str) and 0 < len(item.strip()) <= 40 for item in items):
            raise invalid_params(f"{key} must be up to 20 non-empty strings of at most 40 characters", field=key)
    return result


def _idempotency_key(values: Mapping[str, Any]) -> str:
    key = _required_str(values, "idempotency_key", max_length=128)
    if len(key) < 8:
        raise invalid_params("idempotency_key must be at least 8 characters", field="idempotency_key")
    return key


def _validate_cash_flow_create(values: Mapping[str, Any]) -> dict[str, Any]:
    """Shape checks only; the backend owns transfer/category/recurrence rules."""
    _reject_unknown(values, CASH_FLOW_CREATE_PROPERTIES)
    result = {key: values[key] for key in CASH_FLOW_CREATE_PROPERTIES if values.get(key) is not None}
    result["title"] = _required_str(values, "title", max_length=120)
    if values.get("direction") not in {"inflow", "outflow", "transfer"}:
        raise invalid_params("direction must be inflow, outflow or transfer", field="direction")
    _positive_int(values, "planned_amount_minor", required=True)
    if values.get("expected_date") is None:
        raise invalid_params("expected_date is required", field="expected_date")
    _optional_date(values, "expected_date")
    _optional_date(values, "recurrence_end_date")
    if values.get("recurrence") not in {None, "monthly"}:
        raise invalid_params("recurrence must be monthly", field="recurrence")
    for key in ("account_id", "destination_account_id", "category_id"):
        if (parsed_id := _optional_uuid(values, key)) is not None:
            result[key] = parsed_id
    if values.get("note") is not None:
        result["note"] = _required_str(values, "note", max_length=500)
    result["idempotency_key"] = _idempotency_key(values)
    return result


def _validate_cash_flow_settle(values: Mapping[str, Any]) -> dict[str, Any]:
    _reject_unknown(values, CASH_FLOW_SETTLE_PROPERTIES)
    result = {key: values[key] for key in CASH_FLOW_SETTLE_PROPERTIES if values.get(key) is not None}
    result["item_id"] = _required_uuid(values, "item_id")
    _positive_int(values, "expected_version", required=True)
    _positive_int(values, "actual_amount_minor", required=True)
    result["account_id"] = _required_uuid(values, "account_id")
    occurred_at = _required_str(values, "occurred_at", max_length=64)
    try:
        parsed = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise invalid_params("occurred_at must be an ISO date-time", field="occurred_at") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise invalid_params("occurred_at must include a timezone", field="occurred_at")
    if "complete_remaining" in values and not isinstance(values["complete_remaining"], bool):
        raise invalid_params("complete_remaining must be a boolean", field="complete_remaining")
    for key in ("destination_account_id", "category_id"):
        if (parsed_id := _optional_uuid(values, key)) is not None:
            result[key] = parsed_id
    for key in ("title", "note"):
        if values.get(key) is not None:
            result[key] = _required_str(values, key, max_length=500 if key == "note" else 120)
    result["idempotency_key"] = _idempotency_key(values)
    return result


def _bounded_limit(values: Mapping[str, Any], *, default: int = 50) -> int:
    limit = values.get("limit", default)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise invalid_params("limit must be between 1 and 100", field="limit")
    return limit


def _aware_datetime(values: Mapping[str, Any], key: str) -> str:
    text = _required_str(values, key, max_length=64)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise invalid_params(f"{key} must be an ISO date-time", field=key) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise invalid_params(f"{key} must include a timezone", field=key)
    return text


def _validate_reimbursement_create(values: Mapping[str, Any]) -> dict[str, Any]:
    _reject_unknown(values, REIMBURSEMENT_CREATE_PROPERTIES)
    expenses = values.get("expenses")
    if not isinstance(expenses, list) or not 1 <= len(expenses) <= 100:
        raise invalid_params("expenses must contain 1..100 entries", field="expenses")
    normalized: list[dict[str, Any]] = []
    for index, expense in enumerate(expenses):
        if not isinstance(expense, Mapping) or set(expense) - {"transaction_id", "amount_minor"}:
            raise invalid_params("each expense needs only transaction_id and amount_minor", field=f"expenses[{index}]")
        amount = expense.get("amount_minor")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1:
            raise invalid_params("amount_minor must be a positive integer in fen", field=f"expenses[{index}].amount_minor")
        normalized.append(
            {
                "transaction_id": _required_uuid(
                    expense, "transaction_id", error_field=f"expenses[{index}].transaction_id"
                ),
                "amount_minor": amount,
            }
        )
    submit = values.get("submit", True)
    if not isinstance(submit, bool):
        raise invalid_params("submit must be a boolean", field="submit")
    result: dict[str, Any] = {
        "title": _required_str(values, "title", max_length=120),
        "counterparty_name": _required_str(values, "counterparty_name", max_length=120),
        "expenses": normalized,
        "submit": submit,
        "idempotency_key": _idempotency_key(values),
    }
    if (expected := _optional_date(values, "expected_date")) is not None:
        result["expected_date"] = expected
    if values.get("note") is not None:
        result["note"] = _required_str(values, "note", max_length=500)
    return result


def _validate_reimbursement_receipt(values: Mapping[str, Any]) -> dict[str, Any]:
    _reject_unknown(values, REIMBURSEMENT_RECEIPT_PROPERTIES)
    result: dict[str, Any] = {
        "claim_id": _required_uuid(values, "claim_id"),
        "expected_claim_version": _positive_int(values, "expected_claim_version", required=True),
        "amount_minor": _positive_int(values, "amount_minor", required=True),
        "received_at": _aware_datetime(values, "received_at"),
        "destination_account_id": _required_uuid(values, "destination_account_id"),
        "title": _required_str(values, "title", max_length=120),
        "idempotency_key": _idempotency_key(values),
    }
    if values.get("note") is not None:
        result["note"] = _required_str(values, "note", max_length=500)
    return result


def _validate_installment_convert(values: Mapping[str, Any]) -> dict[str, Any]:
    """Shape checks only; the backend decides eligibility and the schedule."""

    _reject_unknown(values, INSTALLMENT_CONVERT_PROPERTIES)
    count = values.get("installment_count")
    if isinstance(count, bool) or not isinstance(count, int) or not 2 <= count <= 60:
        raise invalid_params("installment_count must be an integer from 2 to 60", field="installment_count")
    if values.get("start_statement_date") is None:
        raise invalid_params("start_statement_date is required", field="start_statement_date")
    start = _optional_date(values, "start_statement_date")
    assert start is not None
    fee = values.get("total_fee_minor", 0)
    if isinstance(fee, bool) or not isinstance(fee, int) or fee < 0:
        raise invalid_params("total_fee_minor must be an integer >= 0", field="total_fee_minor")
    category = _optional_uuid(values, "fee_category_id")
    occurred = _aware_datetime(values, "fee_occurred_at") if values.get("fee_occurred_at") is not None else None
    if fee > 0 and (category is None or occurred is None):
        raise invalid_params(
            "positive total_fee_minor requires fee_category_id and fee_occurred_at",
            field="total_fee_minor",
        )
    if fee == 0 and (category is not None or occurred is not None):
        raise invalid_params(
            "zero total_fee_minor forbids fee_category_id and fee_occurred_at",
            field="total_fee_minor",
        )
    result: dict[str, Any] = {
        "transaction_id": _required_uuid(values, "transaction_id"),
        "installment_count": count,
        "start_statement_date": start,
        "total_fee_minor": fee,
        "idempotency_key": _idempotency_key(values),
    }
    if fee > 0:
        result["fee_category_id"] = category
        result["fee_occurred_at"] = occurred
    return result


def _validate_ledger_filters(values: Mapping[str, Any], *, allow_pagination: bool) -> dict[str, Any]:
    allowed: dict[str, Any] = dict(LEDGER_FILTER_PROPERTIES)
    if allow_pagination:
        allowed["cursor"] = {"type": ["string", "null"]}
        allowed["limit"] = {"type": "integer"}
    _reject_unknown(values, allowed)
    result: dict[str, Any] = {}
    for key in ("date_from", "date_to"):
        if (value := _optional_date(values, key)) is not None:
            result[key] = value
    if "date_from" in result and "date_to" in result and result["date_from"] > result["date_to"]:
        raise invalid_params("date_from must not be after date_to", field="date_from")
    for key in ("amount_min_minor", "amount_max_minor"):
        value = _positive_int(values, key)
        if value is not None:
            result[key] = value
    if (
        "amount_min_minor" in result
        and "amount_max_minor" in result
        and result["amount_min_minor"] > result["amount_max_minor"]
    ):
        raise invalid_params(
            "amount_min_minor must not exceed amount_max_minor", field="amount_min_minor"
        )
    for key in ("category_id", "account_id"):
        if (parsed_id := _optional_uuid(values, key)) is not None:
            result[key] = parsed_id
    if values.get("query") is not None:
        query = values["query"]
        if not isinstance(query, str):
            raise invalid_params("query must be a string", field="query")
        if len(query) > 120:
            raise invalid_params("query exceeds 120 characters", field="query")
        result["query"] = query
    if values.get("kind") is not None:
        if values["kind"] not in ALL_TRANSACTION_KINDS:
            raise invalid_params("kind is unsupported", field="kind")
        result["kind"] = values["kind"]
    if values.get("source") is not None:
        if values["source"] not in TRANSACTION_SOURCES:
            raise invalid_params("source is unsupported", field="source")
        result["source"] = values["source"]
    if "include_voided" in values and values["include_voided"] is not None:
        if not isinstance(values["include_voided"], bool):
            raise invalid_params("include_voided must be a boolean", field="include_voided")
        result["include_voided"] = values["include_voided"]
    if values.get("classification") is not None:
        if values["classification"] not in TRANSACTION_CLASSIFICATIONS:
            raise invalid_params(
                "classification must be all, categorized or uncategorized",
                field="classification",
            )
        result["classification"] = values["classification"]
    if allow_pagination:
        if values.get("cursor") is not None:
            if not isinstance(values["cursor"], str):
                raise invalid_params("cursor must be a string", field="cursor")
            result["cursor"] = values["cursor"]
        limit = values.get("limit", 50)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise invalid_params("limit must be between 1 and 100", field="limit")
        result["limit"] = limit
    return result


def validate_tool_arguments(name: str, arguments: Any) -> dict[str, Any]:
    """Validate and normalise arguments for one public tool."""

    values = _require_mapping(arguments)
    if name == "fiscal_get_monthly_report":
        period = _required_str(values, "period", max_length=7)
        if not PERIOD_RE.fullmatch(period):
            raise invalid_params("period must use YYYY-MM", field="period")
        return {"period": period}
    if name == "fiscal_get_yearly_report":
        year = _required_str(values, "year", max_length=4)
        if not YEAR_RE.fullmatch(year):
            raise invalid_params("year must use YYYY", field="year")
        return {"year": year}
    if name in {"fiscal_list_accounts", "fiscal_list_categories"}:
        include_archived = values.get("include_archived", False)
        if not isinstance(include_archived, bool):
            raise invalid_params("include_archived must be a boolean", field="include_archived")
        listing: dict[str, Any] = {"include_archived": include_archived}
        if name == "fiscal_list_categories" and values.get("direction") is not None:
            direction = values["direction"]
            if direction not in {"income", "expense"}:
                raise invalid_params("direction must be income or expense", field="direction")
            listing["direction"] = direction
        return listing
    if name == "fiscal_list_cash_flow_items":
        listing: dict[str, Any] = {}
        if (account_id := _optional_uuid(values, "account_id")) is not None:
            listing["account_id"] = account_id
        if values.get("month") is not None:
            month = _required_str(values, "month", max_length=7)
            if not PERIOD_RE.fullmatch(month):
                raise invalid_params("month must use YYYY-MM", field="month")
            listing["month"] = month
        return listing
    if name == "fiscal_get_cash_flow_outlook":
        window = values.get("window_days", 30)
        if isinstance(window, bool) or not isinstance(window, int) or not 1 <= window <= 90:
            raise invalid_params("window_days must be between 1 and 90", field="window_days")
        return {"window_days": window}
    if name == "fiscal_create_cash_flow_item":
        return _validate_cash_flow_create(values)
    if name == "fiscal_settle_cash_flow_item":
        return _validate_cash_flow_settle(values)
    if name == "fiscal_confirm_cash_flow_item":
        # The backend confirms one occurrence only; there is no series scope.
        _reject_unknown(values, CASH_FLOW_CONFIRM_PROPERTIES)
        expected = _positive_int(values, "expected_version", required=True)
        return {"item_id": _required_uuid(values, "item_id"), "expected_version": expected, "scope": "occurrence"}
    if name == "fiscal_cancel_cash_flow_item":
        _reject_unknown(values, CASH_FLOW_CANCEL_PROPERTIES)
        scope = values.get("scope", "occurrence")
        if scope not in {"occurrence", "this_and_future"}:
            raise invalid_params("scope must be occurrence or this_and_future", field="scope")
        expected = _positive_int(values, "expected_version", required=True)
        return {"item_id": _required_uuid(values, "item_id"), "expected_version": expected, "scope": scope}
    if name == "fiscal_list_reimbursements":
        _reject_unknown(values, REIMBURSEMENT_LIST_PROPERTIES)
        listing: dict[str, Any] = {
            "limit": _bounded_limit(values),
            "include_archived": values.get("include_archived", False),
        }
        if not isinstance(listing["include_archived"], bool):
            raise invalid_params("include_archived must be a boolean", field="include_archived")
        if "include_voided" in values and values["include_voided"] is not None:
            if not isinstance(values["include_voided"], bool):
                raise invalid_params("include_voided must be a boolean", field="include_voided")
            listing["include_voided"] = values["include_voided"]
        if values.get("status") is not None:
            if values["status"] not in {"draft", "pending", "partial_received", "received", "cancelled", "partially_received_cancelled"}:
                raise invalid_params("status is unsupported", field="status")
            listing["status"] = values["status"]
        if values.get("query") is not None:
            listing["query"] = _required_str(values, "query", max_length=120)
        if (expense_tx_id := _optional_uuid(values, "expense_transaction_id")) is not None:
            listing["expense_transaction_id"] = expense_tx_id
        if values.get("cursor") is not None:
            listing["cursor"] = _required_str(values, "cursor", max_length=512)
        return listing
    if name == "fiscal_list_reimbursable_expenses":
        listing = {"limit": _bounded_limit(values)}
        if values.get("query") is not None:
            listing["query"] = _required_str(values, "query", max_length=120)
        for key in ("date_from", "date_to"):
            if (value := _optional_date(values, key)) is not None:
                listing[key] = value
        return listing
    if name == "fiscal_create_reimbursement":
        return _validate_reimbursement_create(values)
    if name == "fiscal_update_transaction":
        _reject_unknown(values, TRANSACTION_UPDATE_PROPERTIES)
        changes: dict[str, Any] = {
            "transaction_id": _required_uuid(values, "transaction_id"),
            "expected_version": _positive_int(values, "expected_version", required=True),
        }
        if "kind" in values:
            if values["kind"] not in MANUAL_TRANSACTION_KINDS:
                raise invalid_params(
                    "kind must be one of income, expense, transfer, credit_purchase, repayment or borrowing",
                    field="kind",
                )
            changes["kind"] = values["kind"]
        if "amount_minor" in values:
            changes["amount_minor"] = _positive_int(values, "amount_minor", required=True)
        if "occurred_at" in values:
            changes["occurred_at"] = _aware_datetime(values, "occurred_at")
        if "title" in values:
            changes["title"] = _required_str(values, "title", max_length=120)
        if "note" in values:
            changes["note"] = None if values["note"] is None else _required_str(values, "note", max_length=500)
        if "account_id" in values:
            changes["account_id"] = _required_uuid(values, "account_id")
        for key in ("category_id", "destination_account_id", "credit_cycle_id"):
            if key in values:
                changes[key] = _optional_uuid(values, key)
        if len(changes) == 2:
            raise invalid_params("give at least one editable transaction field", field="arguments")
        return changes
    if name == "fiscal_update_reimbursement":
        _reject_unknown(values, REIMBURSEMENT_UPDATE_PROPERTIES)
        update: dict[str, Any] = {
            "claim_id": _required_uuid(values, "claim_id"),
            "expected_version": _positive_int(values, "expected_version", required=True),
            "idempotency_key": _idempotency_key(values),
        }
        for key in ("title", "counterparty_name"):
            if key in values:
                update[key] = _required_str(values, key, max_length=120)
        if "note" in values:
            update["note"] = None if values["note"] is None else _required_str(values, "note", max_length=500)
        if "expected_date" in values:
            update["expected_date"] = None if values["expected_date"] is None else _optional_date(values, "expected_date")
        if "expenses" in values:
            update["expenses"] = _validate_reimbursement_create(
                {"title": "x", "counterparty_name": "x", "expenses": values["expenses"], "idempotency_key": "unused-key"}
            )["expenses"]
        if len(update) == 3:
            raise invalid_params("give at least one field to change", field="arguments")
        return update
    if name == "fiscal_submit_reimbursement":
        return {"claim_id": _required_uuid(values, "claim_id"), "expected_version": _positive_int(values, "expected_version", required=True)}
    if name == "fiscal_record_reimbursement_receipt":
        return _validate_reimbursement_receipt(values)
    if name == "fiscal_cancel_reimbursement_outstanding":
        return {
            "claim_id": _required_uuid(values, "claim_id"),
            "expected_version": _positive_int(values, "expected_version", required=True),
            "idempotency_key": _idempotency_key(values),
        }
    if name == "fiscal_list_installment_plans":
        _reject_unknown(values, INSTALLMENT_LIST_PROPERTIES)
        if values.get("plan_id") is not None:
            if set(values) - {"plan_id"}:
                raise invalid_params("plan_id cannot be combined with list filters", field="plan_id")
            return {"plan_id": _required_uuid(values, "plan_id")}
        listing: dict[str, Any] = {"limit": _bounded_limit(values, default=20)}
        if (account_id := _optional_uuid(values, "account_id")) is not None:
            listing["account_id"] = account_id
        if values.get("status") is not None:
            if values["status"] not in INSTALLMENT_PLAN_STATUSES:
                raise invalid_params("status is unsupported", field="status")
            listing["status"] = values["status"]
        if values.get("cursor") is not None:
            listing["cursor"] = _required_str(values, "cursor", max_length=512)
        return listing
    if name == "fiscal_check_installment":
        _reject_unknown(values, {"transaction_id": {"type": "string", "format": "uuid"}})
        return {"transaction_id": _required_uuid(values, "transaction_id")}
    if name == "fiscal_convert_to_installment":
        return _validate_installment_convert(values)
    if name == "fiscal_create_account":
        return _validate_account(values)
    if name == "fiscal_create_category":
        return _validate_category(values)
    if name == "fiscal_search_ledger":
        return _validate_ledger_filters(values, allow_pagination=True)
    if name == "fiscal_create_import_batch":
        source = _required_str(values, "source", max_length=32)
        if source not in {member.value for member in ImportSource}:
            raise invalid_params("source is unsupported", field="source")
        fingerprint = _required_str(values, "original_content_sha256", max_length=64)
        if not SHA256_RE.fullmatch(fingerprint):
            raise invalid_params("original_content_sha256 must be a SHA-256 hex digest", field="original_content_sha256")
        candidates = values.get("candidates")
        if not isinstance(candidates, list) or not candidates or len(candidates) > MAX_CANDIDATES:
            raise invalid_params(f"candidates must contain 1..{MAX_CANDIDATES} entries", field="candidates")
        idempotency_key = _required_str(values, "idempotency_key", max_length=128)
        if len(idempotency_key) < 8:
            raise invalid_params("idempotency_key must be at least 8 characters", field="idempotency_key")
        return {
            "source": source,
            "original_content_sha256": fingerprint.lower(),
            "candidates": [_validate_candidate(item, index) for index, item in enumerate(candidates)],
            "idempotency_key": idempotency_key,
        }
    if name in {"fiscal_get_import_batch", "fiscal_validate_import_batch", "fiscal_commit_import_batch", "fiscal_ignore_import_batch"}:
        batch_id = _required_uuid(values, "batch_id")
        result = {"batch_id": batch_id}
        if name != "fiscal_get_import_batch":
            expected = _positive_int(values, "expected_version", required=True)
            assert expected is not None
            result["expected_version"] = expected
        if name == "fiscal_commit_import_batch":
            token = values.get("confirmation_token")
            if token is not None:
                if not isinstance(token, str) or len(token.strip()) < 16 or len(token) > 512:
                    raise invalid_params("confirmation_token must be at least 16 characters", field="confirmation_token")
                token = token.strip()
            key = _required_str(values, "idempotency_key", max_length=128)
            if len(key) < 8:
                raise invalid_params("idempotency_key must be at least 8 characters", field="idempotency_key")
            result["idempotency_key"] = key
            if token is not None:
                result["confirmation_token"] = token
        if name == "fiscal_ignore_import_batch" and values.get("reason") is not None:
            reason = values["reason"]
            if not isinstance(reason, str) or len(reason) > 240:
                raise invalid_params("reason must be at most 240 characters", field="reason")
            result["reason"] = reason.strip()
        return result
    if name == "fiscal_export_report":
        period_kind = _required_str(values, "period_kind", max_length=5)
        if period_kind not in {"month", "year"}:
            raise invalid_params("period_kind must be month or year", field="period_kind")
        period = _required_str(values, "period", max_length=7)
        if period_kind == "month" and not PERIOD_RE.fullmatch(period):
            raise invalid_params("period must use YYYY-MM for a month export", field="period")
        if period_kind == "year" and not YEAR_RE.fullmatch(period):
            raise invalid_params("period must use YYYY for a year export", field="period")
        fmt = _required_str(values, "format", max_length=3)
        if fmt != "csv":
            raise invalid_params("only csv export is supported in phase one", field="format")
        return {"period_kind": period_kind, "period": period, "format": fmt}
    if name == "fiscal_void_transaction":
        _reject_unknown(values, TRANSACTION_VOID_PROPERTIES)
        return {
            "transaction_id": _required_uuid(values, "transaction_id"),
            "expected_version": _positive_int(values, "expected_version", required=True),
        }
    if name == "fiscal_get_period_drill_down":
        _reject_unknown(values, PERIOD_DRILL_DOWN_PROPERTIES)
        period_kind = _required_str(values, "period_kind", max_length=5)
        if period_kind not in {"month", "year"}:
            raise invalid_params("period_kind must be month or year", field="period_kind")
        period = _required_str(values, "period", max_length=7)
        if period_kind == "month" and not PERIOD_RE.fullmatch(period):
            raise invalid_params("period must use YYYY-MM for month drill-down", field="period")
        if period_kind == "year" and not YEAR_RE.fullmatch(period):
            raise invalid_params("period must use YYYY for year drill-down", field="period")
        expected_rev = values.get("expected_data_revision")
        if isinstance(expected_rev, bool) or not isinstance(expected_rev, int) or expected_rev < 0:
            raise invalid_params(
                "expected_data_revision must be an integer >= 0",
                field="expected_data_revision",
            )
        result = {
            "period_kind": period_kind,
            "period": period,
            "expected_data_revision": expected_rev,
            "limit": _bounded_limit(values),
        }
        for key in ("category_id", "account_id", "merchant_id"):
            if (parsed_id := _optional_uuid(values, key)) is not None:
                result[key] = parsed_id
        if values.get("source") is not None:
            if values["source"] not in TRANSACTION_SOURCES:
                raise invalid_params("source is unsupported", field="source")
            result["source"] = values["source"]
        if values.get("cursor") is not None:
            result["cursor"] = _required_str(values, "cursor", max_length=512)
        return result
    if name == "fiscal_list_credit_cycle_transactions":
        _reject_unknown(values, CREDIT_CYCLE_TRANSACTIONS_PROPERTIES)
        result = {
            "cycle_id": _required_uuid(values, "cycle_id"),
            "limit": _bounded_limit(values),
        }
        if values.get("cursor") is not None:
            result["cursor"] = _required_str(values, "cursor", max_length=512)
        return result
    if name == "fiscal_get_spending_report":
        _reject_unknown(values, SPENDING_REPORT_PROPERTIES)
        result = {}
        for key in ("date_from", "date_to"):
            if (value := _optional_date(values, key)) is not None:
                result[key] = value
        if "date_from" in result and "date_to" in result and result["date_from"] > result["date_to"]:
            raise invalid_params("date_from must not be after date_to", field="date_from")
        return result
    if name == "fiscal_get_installment_liabilities":
        _reject_unknown(values, INSTALLMENT_LIABILITIES_PROPERTIES)
        result = {}
        if (account_id := _optional_uuid(values, "account_id")) is not None:
            result["account_id"] = account_id
        return result
    if name == "fiscal_export_transactions":
        return _validate_ledger_filters(values, allow_pagination=False)
    if name == "fiscal_get_monthly_trend":
        _reject_unknown(values, MONTHLY_TREND_PROPERTIES)
        months = values.get("months", 12)
        if isinstance(months, bool) or not isinstance(months, int) or not 1 <= months <= 24:
            raise invalid_params("months must be an integer between 1 and 24", field="months")
        result = {"months": months}
        if values.get("end_month") is not None:
            end_month = _required_str(values, "end_month", max_length=7)
            if not PERIOD_RE.fullmatch(end_month):
                raise invalid_params("end_month must use YYYY-MM", field="end_month")
            result["end_month"] = end_month
        return result
    raise FiscalMCPError("unknown_tool", f"Unknown Fiscal MCP tool {name!r}.")


def content_fingerprint(content: str) -> str:
    """Hash text before it can enter an audit record or request log."""

    return hashlib.sha256(content.encode("utf-8")).hexdigest()

