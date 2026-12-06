"""Application service that binds public MCP tools to a backend adapter."""

from __future__ import annotations

import asyncio
import copy
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Mapping

from .adapter import (
    FiscalBackendAdapter,
    backend_idempotency_uuid,
    backend_outcome_known,
    shanghai_now,
)
from .auth import ApiKeyRecord, ApiKeyRegistry, TotpSessionRegistry
from .confirmation import ConfirmationVerifier
from .contracts import Scope, ToolDefinition, tool_definitions, validate_tool_arguments
from .errors import FiscalMCPError, invalid_params, missing_scope


@dataclass(slots=True)
class AuditEvent:
    action: str
    tool: str
    key_fingerprint: str | None
    outcome: str
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "tool": self.tool,
            "key_fingerprint": self.key_fingerprint,
            "outcome": self.outcome,
            "at": self.at.isoformat(),
            "details": copy.deepcopy(self.details),
        }


class AuditLog:
    """Bounded in-memory audit sink for the independent MCP process.

    Production deployment can replace this sink with the existing backend's
    audit service once the corresponding endpoint is available.
    """

    def __init__(self, *, max_events: int = 2_000) -> None:
        self.max_events = max_events
        self.events: list[AuditEvent] = []

    def append(self, event: AuditEvent) -> None:
        self.events.append(event)
        if len(self.events) > self.max_events:
            del self.events[: len(self.events) - self.max_events]


@dataclass(slots=True)
class FiscalMCPService:
    adapter: FiscalBackendAdapter
    key_registry: ApiKeyRegistry
    confirmation_verifier: ConfirmationVerifier
    sessions: TotpSessionRegistry | None = None
    audit: AuditLog = field(default_factory=AuditLog)
    definitions: tuple[ToolDefinition, ...] = field(default_factory=tool_definitions)

    def definition(self, name: str) -> ToolDefinition:
        for definition in self.definitions:
            if definition.name == name:
                return definition
        raise FiscalMCPError("unknown_tool", f"Unknown Fiscal MCP tool {name!r}.")

    def list_tools(self) -> list[dict[str, Any]]:
        return [definition.as_dict() for definition in self.definitions]

    def _record(
        self,
        *,
        action: str,
        tool: str,
        principal: ApiKeyRecord | None,
        outcome: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.audit.append(
            AuditEvent(
                action=action,
                tool=tool,
                key_fingerprint=principal.fingerprint if principal else None,
                outcome=outcome,
                details=dict(details or {}),
            )
        )

    async def invoke(
        self,
        name: str,
        arguments: Any,
        *,
        api_key: str | None,
        session_token: str | None = None,
    ) -> dict[str, Any]:
        definition = self.definition(name)
        principal: ApiKeyRecord | None = None
        try:
            session_based = session_token is not None
            agent_key_based = False
            if session_based:
                if self.sessions is None:
                    raise FiscalMCPError("unauthorized", "Authenticator sessions are not configured.")
                # Panel sessions are strictly read-only and never open write windows.
                session = self.sessions.resolve_panel_session(
                    session_token, required_scope=definition.scope
                )
                principal = ApiKeyRecord(
                    session.token_fingerprint,
                    session.scopes,
                    label=session.label,
                    key_kind="panel",
                    expires_at=session.absolute_expires_at,
                    created_at=session.issued_at,
                )
            else:
                principal = self.key_registry.resolve(api_key)
                agent_key_based = principal.key_kind == "agent"
                if agent_key_based:
                    if definition.scope is not Scope.COMMIT_IMPORTS and definition.scope not in principal.scopes:
                        raise missing_scope(definition.scope.value)
                elif definition.scope not in principal.scopes:
                    raise missing_scope(definition.scope.value)
            values = validate_tool_arguments(name, arguments)
            if agent_key_based and definition.scope is Scope.COMMIT_IMPORTS:
                if self.sessions is None:
                    raise FiscalMCPError(
                        "totp_unconfigured",
                        "Authenticator approval is not configured for write operations.",
                    )
                assert principal is not None
                self.sessions.require_write_window(principal.fingerprint)
            if name == "fiscal_commit_import_batch":
                if agent_key_based:
                    values = dict(values)
                    values["confirmation_token"] = self.confirmation_verifier.mint(
                        batch_id=values["batch_id"], expected_version=values["expected_version"]
                    )
                elif "confirmation_token" not in values:
                    if principal is not None and (
                        principal.key_kind == "break_glass" or principal.label == "owner-break-glass"
                    ):
                        values = dict(values)
                        values["confirmation_token"] = self.confirmation_verifier.mint(
                            batch_id=values["batch_id"], expected_version=values["expected_version"]
                        )
                    else:
                        raise FiscalMCPError("confirmation_required", "A confirmation credential is required for this commit.")
            result = await self._invoke_adapter(name, values)
            details: dict[str, Any] = {}
            if name == "fiscal_create_import_batch":
                details = {"batch_id": result.get("batch_id"), "candidate_count": len(values["candidates"])}
            elif name in {"fiscal_create_account", "fiscal_create_category"}:
                details = {"created_id": result.get("id")}
            elif name in {"fiscal_confirm_cash_flow_item", "fiscal_settle_cash_flow_item", "fiscal_cancel_cash_flow_item"}:
                details = {"item_id": values["item_id"]}
            elif name in {"fiscal_update_transaction", "fiscal_void_transaction"}:
                details = {"transaction_id": values["transaction_id"]}
            elif name == "fiscal_convert_to_installment":
                details = {"transaction_id": values["transaction_id"], "plan_id": result.get("id")}
            elif name == "fiscal_create_reimbursement":
                details = {"claim_id": result.get("id"), "expense_count": len(values["expenses"])}
            elif "claim_id" in values:
                details = {"claim_id": values["claim_id"]}
            elif "batch_id" in values:
                details = {"batch_id": values["batch_id"]}
            self._record(action=name, tool=name, principal=principal, outcome="success", details=details)
            return result
        except FiscalMCPError as error:
            details = {"error_code": error.code}
            if "batch_id" in (arguments if isinstance(arguments, Mapping) else {}):
                details["batch_id"] = arguments["batch_id"]
            self._record(action=name, tool=name, principal=principal, outcome="error", details=details)
            raise
        except Exception as error:  # Adapter exceptions must not leak internals.
            self._record(action=name, tool=name, principal=principal, outcome="error", details={"error_code": "backend_error"})
            raise FiscalMCPError("backend_error", "Fiscal backend request failed.") from error

    async def _invoke_adapter(self, name: str, values: Mapping[str, Any]) -> dict[str, Any]:
        if name == "fiscal_get_monthly_report":
            return await self.adapter.get_monthly_report(values["period"])
        if name == "fiscal_get_yearly_report":
            return await self.adapter.get_yearly_report(values["year"])
        if name == "fiscal_list_accounts":
            return await self._list_accounts(values["include_archived"])
        if name == "fiscal_list_categories":
            return await self._list_categories(values.get("direction"), values["include_archived"])
        if name == "fiscal_list_cash_flow_items":
            result = await self.adapter.list_cash_flow_items(values.get("account_id"), values.get("month"))
            account_id = values.get("account_id")
            if account_id and values.get("month") and isinstance(result.get("items"), list):
                # The backend history route has no account filter; apply it here.
                result = {
                    **result,
                    "items": [
                        item for item in result["items"]
                        if isinstance(item, Mapping) and account_id in {str(item.get("account_id")), str(item.get("destination_account_id"))}
                    ],
                }
            return result
        if name == "fiscal_get_cash_flow_outlook":
            return await self.adapter.get_cash_flow_outlook(values["window_days"])
        if name == "fiscal_create_cash_flow_item":
            payload = {key: value for key, value in values.items() if key != "idempotency_key"}
            key = backend_idempotency_uuid(name, values["idempotency_key"])
            return await self.adapter.create_cash_flow_item(payload, key)
        if name == "fiscal_settle_cash_flow_item":
            payload = {key: value for key, value in values.items() if key not in {"idempotency_key", "item_id"}}
            key = backend_idempotency_uuid(name, values["idempotency_key"])
            return await self.adapter.settle_cash_flow_item(values["item_id"], payload, key)
        if name == "fiscal_confirm_cash_flow_item":
            return await self.adapter.confirm_cash_flow_item(values["item_id"], values["expected_version"], values["scope"])
        if name == "fiscal_cancel_cash_flow_item":
            return await self.adapter.cancel_cash_flow_item(values["item_id"], values["expected_version"], values["scope"])
        if name == "fiscal_list_reimbursements":
            return await self.adapter.list_reimbursements(values)
        if name == "fiscal_list_reimbursable_expenses":
            return await self.adapter.list_reimbursable_expenses(values)
        if name == "fiscal_create_reimbursement":
            return await self._create_reimbursement(values)
        if name == "fiscal_update_transaction":
            return await self._update_transaction(values)
        if name == "fiscal_update_reimbursement":
            return await self._update_reimbursement(values)
        if name == "fiscal_submit_reimbursement":
            return await self.adapter.submit_reimbursement(values["claim_id"], values["expected_version"])
        if name == "fiscal_record_reimbursement_receipt":
            draft = {key: value for key, value in values.items() if key not in {"claim_id", "idempotency_key"}}
            key = backend_idempotency_uuid(name, values["idempotency_key"])

            async def commit_receipt(token: str) -> dict[str, Any]:
                return await self.adapter.create_reimbursement_receipt(values["claim_id"], {**draft, "preview_token": token}, key)

            return await self._preview_then_commit(
                lambda: self.adapter.preview_reimbursement_receipt(values["claim_id"], draft), commit_receipt
            )
        if name == "fiscal_cancel_reimbursement_outstanding":
            key = backend_idempotency_uuid(name, values["idempotency_key"])

            async def commit_cancel(token: str) -> dict[str, Any]:
                return await self.adapter.cancel_reimbursement_outstanding(values["claim_id"], values["expected_version"], token, key)

            return await self._preview_then_commit(
                lambda: self.adapter.preview_reimbursement_cancel(values["claim_id"], values["expected_version"]), commit_cancel
            )
        if name == "fiscal_list_installment_plans":
            if "plan_id" in values:
                return await self.adapter.get_installment_plan(values["plan_id"])
            return await self.adapter.list_installment_plans(values)
        if name == "fiscal_check_installment":
            return await self.adapter.installment_eligibility(values["transaction_id"])
        if name == "fiscal_convert_to_installment":
            payload = {
                "purchase_transaction_id": values["transaction_id"],
                "installment_count": values["installment_count"],
                "total_fee_minor": values["total_fee_minor"],
                "start_statement_date": values["start_statement_date"],
            }
            if values["total_fee_minor"] > 0:
                payload["fee_category_id"] = values["fee_category_id"]
                payload["fee_occurred_at"] = values["fee_occurred_at"]
            return await self.adapter.create_installment_plan(
                payload, backend_idempotency_uuid(name, values["idempotency_key"])
            )
        if name == "fiscal_create_account":
            account = await self.adapter.create_account(values)
            return {key: account.get(key) for key in ACCOUNT_FIELDS}
        if name == "fiscal_create_category":
            category = await self.adapter.create_category(values)
            return {key: category.get(key) for key in CATEGORY_FIELDS}
        if name == "fiscal_search_ledger":
            return await self.adapter.search_ledger(values)
        if name == "fiscal_create_import_batch":
            return await self.adapter.create_import_batch(values)
        if name == "fiscal_get_import_batch":
            return await self.adapter.get_import_batch(values["batch_id"])
        if name == "fiscal_validate_import_batch":
            return await self.adapter.validate_import_batch(values["batch_id"], values["expected_version"])
        if name == "fiscal_commit_import_batch":
            self.confirmation_verifier.verify(
                values["confirmation_token"],
                batch_id=values["batch_id"],
                expected_version=values["expected_version"],
            )
            return await self.adapter.commit_import_batch(
                values["batch_id"],
                values["expected_version"],
                values["confirmation_token"],
                values["idempotency_key"],
            )
        if name == "fiscal_ignore_import_batch":
            return await self.adapter.ignore_import_batch(
                values["batch_id"], values["expected_version"], values.get("reason")
            )
        if name == "fiscal_export_report":
            return await self.adapter.export_report(values["period_kind"], values["period"], values["format"])
        if name == "fiscal_void_transaction":
            return await self.adapter.void_transaction(values["transaction_id"], values["expected_version"])
        if name == "fiscal_get_period_drill_down":
            return await self.adapter.get_period_drill_down(values)
        if name == "fiscal_list_credit_cycle_transactions":
            return await self.adapter.list_credit_cycle_transactions(
                values["cycle_id"],
                cursor=values.get("cursor"),
                limit=values["limit"],
            )
        if name == "fiscal_get_spending_report":
            return await self.adapter.get_spending_report(
                date_from=values.get("date_from"),
                date_to=values.get("date_to"),
            )
        if name == "fiscal_get_installment_liabilities":
            return await self._get_installment_liabilities(values.get("account_id"))
        if name == "fiscal_export_transactions":
            return await self.adapter.export_transactions(values)
        if name == "fiscal_get_monthly_trend":
            return await self._get_monthly_trend(values["months"], values.get("end_month"))
        raise FiscalMCPError("unknown_tool", f"Unknown Fiscal MCP tool {name!r}.")


    @staticmethod
    async def _preview_then_commit(
        preview: Callable[[], Awaitable[dict[str, Any]]],
        commit: Callable[[str], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Run the backend preview/commit pair so an identical retry is safe.

        After a first attempt committed, its preview is stale (409). The backend
        replays a commit by Idempotency-Key and payload regardless of the
        single-use preview token, so a commit with a throwaway token returns the
        original result; without a prior commit it fails harmlessly and the
        original preview error is reported.
        """
        try:
            previewed = await preview()
        except FiscalMCPError as error:
            if not backend_outcome_known(error):
                raise
            try:
                return await commit(str(uuid.uuid4()))
            except FiscalMCPError:
                raise error from None
        return await commit(str(previewed["preview_token"]))

    async def _update_transaction(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Merge edited fields onto the current transaction and clean kind-incompatible references.

        The backend replaces a transaction as a whole via ``PUT /transactions/{id}``
        and rejects ``credit_cycle_id`` on non-repayment transactions (even though
        ``GET /transactions/{id}`` returns an assigned ``credit_cycle_id`` for
        ``credit_purchase``). Clearing incompatible references here keeps edits
        consistent while delegating balance/limit/cycle/reimbursement/installment
        invariants to the backend.
        """
        current = await self.adapter.get_transaction(values["transaction_id"])
        if current.get("version") != values["expected_version"]:
            raise FiscalMCPError(
                "resource_version_conflict",
                "The transaction changed; reload it before editing.",
                {"current_version": current.get("version"), "expected_version": values["expected_version"]},
            )
        old_kind = str(current.get("kind") or "")
        payload = {key: current.get(key) for key in TRANSACTION_DRAFT_FIELDS}
        for key in TRANSACTION_DRAFT_FIELDS:
            if key in values:
                payload[key] = values[key]
        target_kind = str(payload.get("kind") or "")

        if target_kind != "repayment":
            if "credit_cycle_id" in values and values["credit_cycle_id"] is not None:
                raise invalid_params(
                    "credit_cycle_id is only allowed when kind is repayment",
                    field="credit_cycle_id",
                )
            payload["credit_cycle_id"] = None

        if target_kind in {"income", "expense", "credit_purchase"}:
            if "destination_account_id" in values and values["destination_account_id"] is not None:
                raise invalid_params(
                    "destination_account_id is not allowed for this transaction kind",
                    field="destination_account_id",
                )
            payload["destination_account_id"] = None
            old_dir = (
                "income"
                if old_kind == "income"
                else ("expense" if old_kind in {"expense", "credit_purchase"} else None)
            )
            new_dir = "income" if target_kind == "income" else "expense"
            if old_kind != target_kind and old_dir != new_dir and "category_id" not in values:
                payload["category_id"] = None
        elif target_kind in {"transfer", "repayment", "borrowing"}:
            if "category_id" in values and values["category_id"] is not None:
                raise invalid_params(
                    "category_id is not allowed for transfer, repayment or borrowing",
                    field="category_id",
                )
            payload["category_id"] = None
            if target_kind == "repayment":
                if old_kind != "repayment" and "credit_cycle_id" not in values:
                    payload["credit_cycle_id"] = None
                elif (
                    old_kind == "repayment"
                    and "destination_account_id" in values
                    and values["destination_account_id"] != current.get("destination_account_id")
                    and "credit_cycle_id" not in values
                ):
                    payload["credit_cycle_id"] = None

        payload["expected_version"] = values["expected_version"]
        return await self.adapter.replace_transaction(values["transaction_id"], payload)

    async def _get_installment_liabilities(self, account_id: str | None) -> dict[str, Any]:
        if account_id:
            raw = await self.adapter.get_installment_liabilities(account_id)
            groups = raw.get("groups") if isinstance(raw.get("groups"), list) else []
            result: dict[str, Any] = {
                "account_id": raw.get("account_id", account_id),
                "total_future_scheduled_gross_minor": int(
                    raw.get("total_future_scheduled_gross_minor", 0)
                ),
                "groups": groups,
            }
            if "data_revision" in raw:
                result["data_revision"] = raw["data_revision"]
            return result
        debt = await self.adapter.get_debt_report()
        groups = debt.get("installments") if isinstance(debt.get("installments"), list) else []
        total = sum(
            int(group.get("total_scheduled_gross_minor", 0))
            for group in groups
            if isinstance(group, Mapping)
        )
        result = {
            "account_id": None,
            "total_future_scheduled_gross_minor": total,
            "groups": groups,
        }
        if "as_of" in debt:
            result["as_of"] = debt["as_of"]
        if "data_revision" in debt:
            result["data_revision"] = debt["data_revision"]
        return result

    async def _get_monthly_trend(self, months: int, end_month: str | None) -> dict[str, Any]:
        resolved_end = end_month or shanghai_now().strftime("%Y-%m")
        end_year, end_mon = (int(part) for part in resolved_end.split("-"))
        end_index = end_year * 12 + (end_mon - 1)
        periods: list[str] = []
        for offset in range(months - 1, -1, -1):
            idx = end_index - offset
            year, mon0 = divmod(idx, 12)
            if year < 2:
                raise invalid_params(
                    "requested month range falls before supported report years",
                    field="end_month",
                )
            periods.append(f"{year:04d}-{mon0 + 1:02d}")

        semaphore = asyncio.Semaphore(MONTHLY_TREND_CONCURRENCY)

        async def fetch(period: str) -> tuple[str, dict[str, Any]]:
            async with semaphore:
                return period, await self.adapter.get_monthly_report(period)

        fetched = await asyncio.gather(*(fetch(period) for period in periods))
        items: list[dict[str, Any]] = []
        revisions: list[int] = []
        for period, report in fetched:
            meta = report.get("meta") if isinstance(report.get("meta"), Mapping) else {}
            rev = meta.get("data_revision")
            if rev is None:
                rev = report.get("data_revision")
            if isinstance(rev, int) and not isinstance(rev, bool):
                revisions.append(rev)
            summary = report.get("summary") if isinstance(report.get("summary"), Mapping) else {}
            items.append(
                {
                    "period": period,
                    **{
                        key: (int(summary[key]) if summary.get(key) is not None else 0)
                        for key in MONTHLY_TREND_SUMMARY_FIELDS
                    },
                }
            )
        unique_revisions = set(revisions)
        return {
            "months": months,
            "start_month": periods[0],
            "end_month": periods[-1],
            "data_revision": max(revisions) if revisions else None,
            "revision_consistent": len(unique_revisions) <= 1,
            "items": items,
        }

    async def _update_reimbursement(self, values: Mapping[str, Any]) -> dict[str, Any]:
        current = await self.adapter.get_reimbursement(values["claim_id"])
        existing = {str(row.get("transaction_id")): row for row in current.get("expenses") or [] if isinstance(row, Mapping)}
        expenses = values.get("expenses")
        if expenses is None:
            expenses = [{"transaction_id": key, "amount_minor": row.get("amount_minor")} for key, row in existing.items()]
        draft: dict[str, Any] = {
            "title": values.get("title", current.get("title")),
            "note": values["note"] if "note" in values else current.get("note"),
            "counterparty_name": values.get("counterparty_name", current.get("counterparty_name")),
            "expected_date": values["expected_date"] if "expected_date" in values else current.get("expected_date"),
            # Keep allocation ids so received amounts stay attached to their expense.
            "expenses": [
                {**({"id": existing[str(item["transaction_id"])]["id"]} if existing.get(str(item["transaction_id"]), {}).get("id") else {}), **item}
                for item in expenses
            ],
            "expected_version": values["expected_version"],
        }
        key = backend_idempotency_uuid("fiscal_update_reimbursement", values["idempotency_key"])

        async def commit(token: str) -> dict[str, Any]:
            return await self.adapter.update_reimbursement(values["claim_id"], {**draft, "preview_token": token}, key)

        return await self._preview_then_commit(lambda: self.adapter.preview_reimbursement_update(values["claim_id"], draft), commit)

    async def _create_reimbursement(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Create the claim and, unless asked for a draft, submit it so it enters planned cash flow.

        An idempotent replay returns the original draft response, so the current claim
        is re-read before submitting; a claim that is already submitted is returned as is.
        """
        payload = {key: value for key, value in values.items() if key not in {"submit", "idempotency_key"}}
        created = await self.adapter.create_reimbursement(
            payload, backend_idempotency_uuid("fiscal_create_reimbursement", values["idempotency_key"])
        )
        if not values["submit"]:
            return created
        current = await self.adapter.get_reimbursement(str(created["id"]))
        if current.get("status") != "draft":
            return current
        try:
            return await self.adapter.submit_reimbursement(str(current["id"]), int(current["version"]))
        except FiscalMCPError as error:
            raise FiscalMCPError(
                error.code,
                f"The claim was created as a draft but not submitted: {error.message}",
                {**(error.details or {}), "claim_id": current["id"], "claim_version": current["version"]},
            ) from error

    async def _list_accounts(self, include_archived: bool) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for account in await self.adapter.list_accounts(include_archived):
            item = {key: account.get(key) for key in ACCOUNT_FIELDS}
            if account.get("kind") == "credit" and account.get("cycle_mode") not in (None, "on_demand"):
                item["open_cycles"] = await self._open_cycles(str(account["id"]))
            items.append(item)
        return {"items": items}

    async def _open_cycles(self, account_id: str) -> list[dict[str, Any]]:
        """Unsettled cycles a repayment can target, oldest due date first."""

        cycles: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_CYCLE_PAGES):
            page = await self.adapter.list_credit_cycles(account_id, cursor)
            for cycle in page.get("items") or []:
                if isinstance(cycle, Mapping) and cycle.get("status") != "settled":
                    entry = {key: cycle.get(key) for key in CYCLE_FIELDS}
                    entry["cycle_id"] = str(cycle.get("id"))
                    cycles.append(entry)
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return sorted(cycles, key=lambda entry: str(entry.get("due_date") or ""))

    async def _list_categories(self, direction: str | None, include_archived: bool) -> dict[str, Any]:
        items: list[dict[str, Any]] = []

        def flatten(nodes: Any) -> None:
            for node in nodes or []:
                if isinstance(node, Mapping):
                    items.append({key: node.get(key) for key in CATEGORY_FIELDS})
                    flatten(node.get("children"))

        flatten(await self.adapter.list_categories(direction, include_archived))
        return {"items": items}


ACCOUNT_FIELDS = (
    "id",
    "name",
    "kind",
    "institution",
    "last_four",
    "cycle_mode",
    "statement_day",
    "due_day",
    "opening_balance_as_of_date",
    "current_balance_minor",
    "credit_limit_minor",
    "archived_at",
)
CYCLE_FIELDS = (
    "period_start",
    "period_end",
    "statement_date",
    "due_date",
    "purchase_minor",
    "opening_minor",
    "installment_principal_minor",
    "installment_fee_minor",
    "amount_due_minor",
    "repaid_minor",
    "remaining_minor",
    "status",
    "is_overdue",
)
CATEGORY_FIELDS = (
    "id",
    "name",
    "direction",
    "parent_id",
    "icon",
    "color_hex",
    "aliases",
    "examples",
    "is_balance_adjustment",
    "sort_order",
    "archived_at",
)
MAX_CYCLE_PAGES = 10
MONTHLY_TREND_CONCURRENCY = 4
MONTHLY_TREND_SUMMARY_FIELDS = (
    "income_minor",
    "gross_consumption_minor",
    "merchant_refund_minor",
    "net_consumption_minor",
    "expected_reimbursement_minor",
    "received_reimbursement_minor",
    "personal_expected_minor",
    "personal_realized_minor",
    "net_income_expense_minor",
    "cash_inflow_minor",
    "cash_outflow_minor",
    "cash_net_minor",
)
TRANSACTION_DRAFT_FIELDS = (
    "kind",
    "amount_minor",
    "occurred_at",
    "title",
    "note",
    "account_id",
    "category_id",
    "destination_account_id",
    "credit_cycle_id",
)
