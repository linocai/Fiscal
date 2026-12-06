"""Backend adapters used by the MCP service.

The HTTP adapter talks to existing Fiscal routes for read/export operations.
Batch endpoints are configurable because Build51 does not yet expose a batch
resource.  Until that backend contract exists, the mock adapter provides a
complete deterministic fixture for local MCP/Web work.
"""

from __future__ import annotations

import asyncio
import base64
import calendar
import copy
import csv
import hashlib
import io
import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:  # httpx is the only runtime dependency beyond Python's stdlib.
    import httpx as _httpx
except ImportError:  # pragma: no cover - exercised only in dependency-less installs
    httpx: Any = None
else:
    httpx: Any = _httpx

from .contracts import PERIOD_RE, YEAR_RE, BatchStatus, parse_uuid
from .errors import FiscalMCPError, invalid_params


class FiscalBackendAdapter(Protocol):
    async def get_monthly_report(self, period: str) -> dict[str, Any]: ...

    async def get_yearly_report(self, year: str) -> dict[str, Any]: ...

    async def list_accounts(self, include_archived: bool) -> list[dict[str, Any]]: ...

    async def list_categories(self, direction: str | None, include_archived: bool) -> list[dict[str, Any]]: ...

    async def list_credit_cycles(self, account_id: str, cursor: str | None) -> dict[str, Any]: ...

    async def create_account(self, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    async def list_cash_flow_items(self, account_id: str | None, month: str | None) -> dict[str, Any]: ...

    async def get_cash_flow_outlook(self, window_days: int) -> dict[str, Any]: ...

    async def create_cash_flow_item(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]: ...

    async def settle_cash_flow_item(self, item_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]: ...

    async def cancel_cash_flow_item(self, item_id: str, expected_version: int, scope: str) -> dict[str, Any]: ...

    async def confirm_cash_flow_item(self, item_id: str, expected_version: int, scope: str) -> dict[str, Any]: ...

    async def list_reimbursements(self, params: Mapping[str, Any]) -> dict[str, Any]: ...

    async def list_reimbursable_expenses(self, params: Mapping[str, Any]) -> dict[str, Any]: ...

    async def get_reimbursement(self, claim_id: str) -> dict[str, Any]: ...

    async def get_transaction(self, transaction_id: str) -> dict[str, Any]: ...

    async def replace_transaction(self, transaction_id: str, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    async def void_transaction(self, transaction_id: str, expected_version: int) -> dict[str, Any]: ...

    async def get_period_drill_down(self, params: Mapping[str, Any]) -> dict[str, Any]: ...

    async def list_credit_cycle_transactions(
        self, cycle_id: str, *, cursor: str | None = None, limit: int = 50
    ) -> dict[str, Any]: ...

    async def get_spending_report(
        self, *, date_from: str | None = None, date_to: str | None = None
    ) -> dict[str, Any]: ...

    async def get_installment_liabilities(self, account_id: str) -> dict[str, Any]: ...

    async def get_debt_report(self) -> dict[str, Any]: ...

    async def export_transactions(self, filters: Mapping[str, Any]) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...

    async def preview_reimbursement_update(self, claim_id: str, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    async def update_reimbursement(self, claim_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]: ...

    async def create_reimbursement(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]: ...

    async def submit_reimbursement(self, claim_id: str, expected_version: int) -> dict[str, Any]: ...

    async def preview_reimbursement_receipt(self, claim_id: str, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    async def create_reimbursement_receipt(self, claim_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]: ...

    async def preview_reimbursement_cancel(self, claim_id: str, expected_version: int) -> dict[str, Any]: ...

    async def cancel_reimbursement_outstanding(
        self, claim_id: str, expected_version: int, preview_token: str, idempotency_key: str
    ) -> dict[str, Any]: ...

    async def create_category(self, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    async def search_ledger(self, filters: Mapping[str, Any]) -> dict[str, Any]: ...

    async def list_installment_plans(self, params: Mapping[str, Any]) -> dict[str, Any]: ...

    async def get_installment_plan(self, plan_id: str) -> dict[str, Any]: ...

    async def installment_eligibility(self, transaction_id: str) -> dict[str, Any]: ...

    async def create_installment_plan(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]: ...

    async def list_import_batches(self, filters: Mapping[str, Any] | None = None) -> dict[str, Any]: ...

    async def create_import_batch(self, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    async def get_import_batch(self, batch_id: str) -> dict[str, Any]: ...

    async def validate_import_batch(self, batch_id: str, expected_version: int) -> dict[str, Any]: ...

    async def commit_import_batch(
        self, batch_id: str, expected_version: int, confirmation_token: str, idempotency_key: str
    ) -> dict[str, Any]: ...

    async def ignore_import_batch(
        self, batch_id: str, expected_version: int, reason: str | None
    ) -> dict[str, Any]: ...

    async def export_report(
        self, period_kind: str, period: str, export_format: str
    ) -> dict[str, Any]: ...


class BackendAdapterError(FiscalMCPError):
    """A safe error returned when the configured backend cannot be reached."""


# Reports use as-of balances so a ledger that starts mid-year returns data plus
# per-account balance status instead of a 409.
REPORT_HEADERS = {"X-Fiscal-Report-Balance-Semantics": "as-of-v1"}
MAX_ERROR_DETAILS_BYTES = 4_096


def shanghai_now() -> datetime:
    try:
        tz: Any = ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError:
        tz = timezone(timedelta(hours=8))
    return datetime.now(tz)


def _transactions_export_filename(filters: Mapping[str, Any]) -> str:
    date_from = filters.get("date_from")
    date_to = filters.get("date_to")
    if date_from and date_to:
        return f"fiscal-transactions-{date_from}-to-{date_to}.csv"
    if date_from:
        return f"fiscal-transactions-from-{date_from}.csv"
    if date_to:
        return f"fiscal-transactions-to-{date_to}.csv"
    return f"fiscal-transactions-{shanghai_now().date().isoformat()}.csv"


def _path_segment_uuid(value: Any, field: str) -> str:
    """Strictly parse a backend resource UUID before interpolating it into a request path."""
    return parse_uuid(value, field=field)


def _path_segment_period(value: Any, field: str = "period") -> str:
    if not isinstance(value, str) or not value.isascii() or not PERIOD_RE.fullmatch(value):
        raise invalid_params(f"{field} must use YYYY-MM", field=field)
    return value


def _path_segment_year(value: Any, field: str = "year") -> str:
    if not isinstance(value, str) or not value.isascii() or not YEAR_RE.fullmatch(value):
        raise invalid_params(f"{field} must use YYYY", field=field)
    return value


def _validate_request_path(path: str) -> None:
    """Defense-in-depth guard ensuring no request path can traverse or inject query/fragment."""
    if not isinstance(path, str) or not path or not path.isascii():
        raise invalid_params("request path must be a non-empty ASCII path", field="path")
    if any(ch in "?#\\%" or ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in path):
        raise invalid_params("request path contains forbidden characters", field="path")
    if any(segment in {".", ".."} for segment in path.split("/")):
        raise invalid_params("request path contains forbidden traversal segments", field="path")


def _query_params(params: Mapping[str, Any] | None) -> dict[str, Any]:
    if not params:
        return {}
    return {
        key: (str(value).lower() if isinstance(value, bool) else value)
        for key, value in params.items()
        if value is not None
    }


def backend_idempotency_uuid(tool: str, key: str) -> str:
    """Backend mutation routes need a UUID Idempotency-Key; derive it deterministically."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fiscal-mcp:{tool}:{key}"))


def backend_outcome_known(error: FiscalMCPError) -> bool:
    """True when the backend answered with a definite 4xx rejection."""

    status = (error.details or {}).get("http_status")
    return isinstance(status, int) and 400 <= status < 500


def _backend_error(status_code: int, body: Any) -> BackendAdapterError:
    """Translate a backend error envelope into a public MCP error.

    4xx responses are business rejections whose message and details are part
    of the backend's public API, so they pass through (size-capped).  5xx keeps
    a generic message so internals never leak.
    """

    error_body = body.get("error") if isinstance(body, dict) else None
    source = error_body if isinstance(error_body, dict) else body if isinstance(body, dict) else {}
    code = source.get("code") if isinstance(source.get("code"), str) else "backend_error"
    details: dict[str, Any] = {"http_status": status_code}
    if status_code >= 500:
        return BackendAdapterError(code, f"Fiscal backend request failed ({status_code}).", details)
    message = source.get("message")
    if not isinstance(message, str) or not message.strip():
        message = f"Fiscal backend request failed ({status_code})."
    backend_details = source.get("details")
    if backend_details is not None:
        encoded = json.dumps(backend_details, ensure_ascii=False, default=str)
        if len(encoded.encode("utf-8")) <= MAX_ERROR_DETAILS_BYTES:
            details["backend_details"] = backend_details
        else:
            details["backend_details_truncated"] = True
    if isinstance(source.get("request_id"), str):
        details["request_id"] = source["request_id"]
    return BackendAdapterError(code, message[:500], details)


class HttpFiscalBackendAdapter:
    """Translate stable MCP calls to existing Fiscal HTTP routes.

    ``batch_path`` is intentionally opt-in.  Build51 has proposal endpoints,
    but no atomic import-batch endpoint.  Calling a proposal endpoint once per
    row would break batch idempotency, so this adapter fails clearly until a
    backend batch route is available.
    """

    def __init__(
        self,
        base_url: str,
        *,
        backend_token: str | None = None,
        timeout_seconds: float = 15.0,
        batch_path: str | None = None,
        client: Any | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.backend_token = backend_token
        self.batch_path = batch_path
        self._client = client
        self._owned_client: Any | None = None
        self._owned_client_loop: asyncio.AbstractEventLoop | None = None
        self.timeout_seconds = timeout_seconds

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if httpx is None:
            raise BackendAdapterError("backend_dependency_missing", "Install MCP runtime dependencies first.")
        loop = asyncio.get_running_loop()
        if (
            self._owned_client is None
            or getattr(self._owned_client, "is_closed", False)
            or self._owned_client_loop is not loop
        ):
            self._owned_client = httpx.AsyncClient(
                timeout=self.timeout_seconds,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            )
            self._owned_client_loop = loop
        return self._owned_client

    async def aclose(self) -> None:
        client = self._owned_client
        self._owned_client = None
        self._owned_client_loop = None
        if client is not None and not getattr(client, "is_closed", False):
            await client.aclose()

    @staticmethod
    def _revision_from(value: Any) -> int | None:
        """Read a revision only when the backend explicitly supplies one.

        Build51 responses use ``meta.data_revision`` while a future batch
        endpoint may put it at the top level or in a response header.  The
        adapter accepts all of those shapes without inventing a revision.
        """

        candidates: list[Any] = []
        if isinstance(value, Mapping):
            candidates.extend(
                (
                    value.get("data_revision"),
                    value.get("dataRevision"),
                    value.get("revision"),
                )
            )
            meta = value.get("meta")
            if isinstance(meta, Mapping):
                candidates.extend((meta.get("data_revision"), meta.get("dataRevision"), meta.get("revision")))
        for candidate in candidates:
            if isinstance(candidate, bool):
                continue
            if isinstance(candidate, int) and candidate >= 0:
                return candidate
            if isinstance(candidate, str) and candidate.isdigit():
                return int(candidate)
        return None

    @classmethod
    def _attach_header_revision(cls, body: Any, headers: Mapping[str, Any]) -> Any:
        """Expose an explicit revision header without changing other fields."""

        if not isinstance(body, dict) or cls._revision_from(body) is not None:
            return body
        revision: int | None = None
        for name, value in headers.items():
            if name.lower() in {"x-fiscal-data-revision", "x-data-revision", "x-fiscal-revision"}:
                revision = cls._revision_from({"data_revision": value})
                if revision is not None:
                    break
        if revision is None:
            return body
        result = dict(body)
        meta = result.get("meta")
        if isinstance(meta, dict):
            result["meta"] = {**meta, "data_revision": revision}
        else:
            result["data_revision"] = revision
        return result

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.backend_token:
            headers["Authorization"] = f"Bearer {self.backend_token}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        _validate_request_path(path)
        url = f"{self.base_url}/{path.lstrip('/')}"
        client = self._get_client()
        try:
            response = await client.request(
                method,
                url,
                headers={**self._headers(), **dict(headers or {})},
                params=dict(params or {}),
                json=json_body,
            )
            if response.status_code >= 400:
                body: Any = None
                try:
                    body = response.json()
                except (ValueError, json.JSONDecodeError):
                    pass
                raise _backend_error(response.status_code, body)
            if response.headers.get("content-type", "").startswith("text/csv"):
                return {
                    "_csv_content": response.content,
                    "_headers": {key.lower(): value for key, value in response.headers.items()},
                }
            return self._attach_header_revision(response.json(), response.headers)
        except BackendAdapterError:
            raise
        except Exception as exc:
            raise BackendAdapterError("backend_unavailable", "Fiscal backend is unavailable.") from exc

    async def get_monthly_report(self, period: str) -> dict[str, Any]:
        safe_period = _path_segment_period(period, "period")
        return await self._request("GET", f"/reports/v2/monthly/{safe_period}", headers=REPORT_HEADERS)

    async def get_yearly_report(self, year: str) -> dict[str, Any]:
        safe_year = _path_segment_year(year, "year")
        return await self._request("GET", f"/reports/v2/yearly/{safe_year}", headers=REPORT_HEADERS)

    async def list_accounts(self, include_archived: bool) -> list[dict[str, Any]]:
        result = await self._request("GET", "/accounts", params={"include_archived": str(include_archived).lower()})
        if not isinstance(result, list):
            raise BackendAdapterError("backend_contract_mismatch", "Fiscal accounts API returned an invalid list.")
        return result

    async def list_categories(self, direction: str | None, include_archived: bool) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"include_archived": str(include_archived).lower()}
        if direction:
            params["direction"] = direction
        result = await self._request("GET", "/categories", params=params)
        if not isinstance(result, list):
            raise BackendAdapterError("backend_contract_mismatch", "Fiscal categories API returned an invalid list.")
        return result

    async def create_account(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/accounts", json_body=payload)

    async def list_cash_flow_items(self, account_id: str | None, month: str | None) -> dict[str, Any]:
        if month:
            return await self._request("GET", "/cash-flow-items/history", params={"month": month})
        return await self._request("GET", "/cash-flow-items", params={"account_id": account_id} if account_id else None)

    async def get_cash_flow_outlook(self, window_days: int) -> dict[str, Any]:
        return await self._request("GET", "/reports/facts", params={"window_days": window_days}, headers=REPORT_HEADERS)

    async def create_cash_flow_item(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        return await self._request("POST", "/cash-flow-items", json_body=payload, headers={"Idempotency-Key": idempotency_key})

    async def settle_cash_flow_item(self, item_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        safe_item_id = _path_segment_uuid(item_id, "item_id")
        return await self._request(
            "POST", f"/cash-flow-items/{safe_item_id}/settle", json_body=payload, headers={"Idempotency-Key": idempotency_key}
        )

    async def confirm_cash_flow_item(self, item_id: str, expected_version: int, scope: str) -> dict[str, Any]:
        safe_item_id = _path_segment_uuid(item_id, "item_id")
        return await self._request(
            "POST", f"/cash-flow-items/{safe_item_id}/confirm", json_body={"expected_version": expected_version, "scope": scope}
        )

    async def cancel_cash_flow_item(self, item_id: str, expected_version: int, scope: str) -> dict[str, Any]:
        safe_item_id = _path_segment_uuid(item_id, "item_id")
        return await self._request(
            "POST", f"/cash-flow-items/{safe_item_id}/cancel", json_body={"expected_version": expected_version, "scope": scope}
        )

    async def list_reimbursements(self, params: Mapping[str, Any]) -> dict[str, Any]:
        query = {key: (str(value).lower() if isinstance(value, bool) else value) for key, value in params.items()}
        return await self._request("GET", "/reimbursement-claims", params=query)

    async def list_reimbursable_expenses(self, params: Mapping[str, Any]) -> dict[str, Any]:
        return await self._request("GET", "/reimbursement-expense-candidates", params=params)

    async def list_installment_plans(self, params: Mapping[str, Any]) -> dict[str, Any]:
        return await self._request("GET", "/installment-plans", params=params)

    async def get_installment_plan(self, plan_id: str) -> dict[str, Any]:
        safe_plan_id = _path_segment_uuid(plan_id, "plan_id")
        return await self._request("GET", f"/installment-plans/{safe_plan_id}")

    async def installment_eligibility(self, transaction_id: str) -> dict[str, Any]:
        safe_tx_id = _path_segment_uuid(transaction_id, "transaction_id")
        return await self._request("GET", f"/transactions/{safe_tx_id}/installment-eligibility")

    async def create_installment_plan(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        return await self._request(
            "POST", "/installment-plans", json_body=payload, headers={"Idempotency-Key": idempotency_key}
        )

    async def get_reimbursement(self, claim_id: str) -> dict[str, Any]:
        safe_claim_id = _path_segment_uuid(claim_id, "claim_id")
        return await self._request("GET", f"/reimbursement-claims/{safe_claim_id}")

    async def get_transaction(self, transaction_id: str) -> dict[str, Any]:
        safe_tx_id = _path_segment_uuid(transaction_id, "transaction_id")
        return await self._request("GET", f"/transactions/{safe_tx_id}")

    async def replace_transaction(self, transaction_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        safe_tx_id = _path_segment_uuid(transaction_id, "transaction_id")
        return await self._request("PUT", f"/transactions/{safe_tx_id}", json_body=payload)

    async def void_transaction(self, transaction_id: str, expected_version: int) -> dict[str, Any]:
        safe_tx_id = _path_segment_uuid(transaction_id, "transaction_id")
        return await self._request(
            "POST",
            f"/transactions/{safe_tx_id}/void",
            json_body={"expected_version": expected_version},
        )

    async def get_period_drill_down(self, params: Mapping[str, Any]) -> dict[str, Any]:
        return await self._request(
            "GET",
            "/reports/v2/period-drill-down",
            params=_query_params(params),
            headers=REPORT_HEADERS,
        )

    async def list_credit_cycle_transactions(
        self, cycle_id: str, *, cursor: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        safe_cycle_id = _path_segment_uuid(cycle_id, "cycle_id")
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        return await self._request("GET", f"/credit-cycles/{safe_cycle_id}/transactions", params=params)

    async def get_spending_report(
        self, *, date_from: str | None = None, date_to: str | None = None
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            "/reports/spending",
            params=_query_params({"date_from": date_from, "date_to": date_to}),
        )

    async def get_installment_liabilities(self, account_id: str) -> dict[str, Any]:
        safe_account_id = _path_segment_uuid(account_id, "account_id")
        return await self._request(
            "GET", "/installment-liabilities", params={"account_id": safe_account_id}
        )

    async def get_debt_report(self) -> dict[str, Any]:
        return await self._request("GET", "/reports/debt")

    async def export_transactions(self, filters: Mapping[str, Any]) -> dict[str, Any]:
        response = await self._request(
            "GET", "/transactions/export.csv", params=_query_params(filters)
        )
        if not isinstance(response, dict) or not isinstance(response.get("_csv_content"), bytes):
            raise BackendAdapterError("backend_error", "Fiscal backend returned an invalid export.")
        headers = response.get("_headers", {})
        revision = headers.get("x-fiscal-data-revision") if isinstance(headers, dict) else None
        try:
            data_revision = int(revision) if revision is not None else None
        except (TypeError, ValueError):
            data_revision = None
        return {
            "format": "csv",
            "filename": _transactions_export_filename(filters),
            "data_revision": data_revision,
            "content_base64": base64.b64encode(response["_csv_content"]).decode("ascii"),
        }

    async def preview_reimbursement_update(self, claim_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        safe_claim_id = _path_segment_uuid(claim_id, "claim_id")
        return await self._request("POST", f"/reimbursement-claims/{safe_claim_id}/preview", json_body=payload)

    async def update_reimbursement(self, claim_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        safe_claim_id = _path_segment_uuid(claim_id, "claim_id")
        return await self._request(
            "PUT", f"/reimbursement-claims/{safe_claim_id}", json_body=payload, headers={"Idempotency-Key": idempotency_key}
        )

    async def create_reimbursement(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        return await self._request("POST", "/reimbursement-claims", json_body=payload, headers={"Idempotency-Key": idempotency_key})

    async def submit_reimbursement(self, claim_id: str, expected_version: int) -> dict[str, Any]:
        safe_claim_id = _path_segment_uuid(claim_id, "claim_id")
        return await self._request("POST", f"/reimbursement-claims/{safe_claim_id}/submit", json_body={"expected_version": expected_version})

    async def preview_reimbursement_receipt(self, claim_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        safe_claim_id = _path_segment_uuid(claim_id, "claim_id")
        return await self._request("POST", f"/reimbursement-claims/{safe_claim_id}/receipt-preview", json_body=payload)

    async def create_reimbursement_receipt(self, claim_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        safe_claim_id = _path_segment_uuid(claim_id, "claim_id")
        return await self._request(
            "POST", f"/reimbursement-claims/{safe_claim_id}/receipts", json_body=payload, headers={"Idempotency-Key": idempotency_key}
        )

    async def preview_reimbursement_cancel(self, claim_id: str, expected_version: int) -> dict[str, Any]:
        safe_claim_id = _path_segment_uuid(claim_id, "claim_id")
        return await self._request("POST", f"/reimbursement-claims/{safe_claim_id}/cancel-preview", json_body={"expected_version": expected_version})

    async def cancel_reimbursement_outstanding(
        self, claim_id: str, expected_version: int, preview_token: str, idempotency_key: str
    ) -> dict[str, Any]:
        safe_claim_id = _path_segment_uuid(claim_id, "claim_id")
        return await self._request(
            "POST",
            f"/reimbursement-claims/{safe_claim_id}/cancel-outstanding",
            json_body={"expected_version": expected_version, "preview_token": preview_token},
            headers={"Idempotency-Key": idempotency_key},
        )

    async def create_category(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/categories", json_body=payload)

    async def list_credit_cycles(self, account_id: str, cursor: str | None) -> dict[str, Any]:
        safe_account_id = _path_segment_uuid(account_id, "account_id")
        params: dict[str, Any] = {"limit": 100}
        if cursor:
            params["cursor"] = cursor
        result = await self._request("GET", f"/credit-accounts/{safe_account_id}/cycles", params=params)
        if not isinstance(result, dict):
            raise BackendAdapterError("backend_contract_mismatch", "Fiscal credit cycle API returned an invalid page.")
        return result

    async def search_ledger(self, filters: Mapping[str, Any]) -> dict[str, Any]:
        return await self._request("GET", "/transactions", params=_query_params(filters))

    async def list_import_batches(self, filters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """List import batches when the optional batch API is enabled.

        A backend may return either an object envelope or a bare JSON array;
        preserving the envelope while wrapping an array in ``items`` gives Web
        a stable collection boundary without guessing any candidate fields.
        """

        result = await self._request("GET", self._require_batch_path(), params=filters)
        if isinstance(result, list):
            return {"items": result}
        if not isinstance(result, dict):
            raise BackendAdapterError("backend_contract_mismatch", "Fiscal batch API returned an invalid collection.")
        return result

    def _require_batch_path(self) -> str:
        if not self.batch_path:
            raise BackendAdapterError(
                "batch_api_unavailable",
                "Fiscal Build51 has no import-batch API; configure a compatible batch_path first.",
            )
        normalized = self.batch_path.rstrip("/")
        _validate_request_path(normalized)
        return normalized

    @staticmethod
    def _batch_contract(value: Any) -> dict[str, Any]:
        """Adapt the backend's UUID ``id`` to the stable MCP ``batch_id`` field."""
        if not isinstance(value, dict):
            raise BackendAdapterError("backend_contract_mismatch", "Fiscal batch API returned an invalid object.")
        result = dict(value)
        if "batch_id" not in result and isinstance(result.get("id"), (str, int)):
            result["batch_id"] = str(result["id"])
        return result

    async def create_import_batch(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._batch_contract(await self._request("POST", self._require_batch_path(), json_body=payload))

    async def get_import_batch(self, batch_id: str) -> dict[str, Any]:
        safe_batch_id = _path_segment_uuid(batch_id, "batch_id")
        return self._batch_contract(await self._request("GET", f"{self._require_batch_path()}/{safe_batch_id}"))

    async def validate_import_batch(self, batch_id: str, expected_version: int) -> dict[str, Any]:
        safe_batch_id = _path_segment_uuid(batch_id, "batch_id")
        return self._batch_contract(await self._request(
            "POST",
            f"{self._require_batch_path()}/{safe_batch_id}/validate",
            json_body={"expected_version": expected_version},
        ))

    async def commit_import_batch(
        self, batch_id: str, expected_version: int, confirmation_token: str, idempotency_key: str
    ) -> dict[str, Any]:
        safe_batch_id = _path_segment_uuid(batch_id, "batch_id")
        return self._batch_contract(await self._request(
            "POST",
            f"{self._require_batch_path()}/{safe_batch_id}/commit",
            json_body={
                "expected_version": expected_version,
                "confirmation_token": confirmation_token,
                "idempotency_key": idempotency_key,
            },
            headers={"Idempotency-Key": idempotency_key},
        ))

    async def ignore_import_batch(
        self, batch_id: str, expected_version: int, reason: str | None
    ) -> dict[str, Any]:
        safe_batch_id = _path_segment_uuid(batch_id, "batch_id")
        return self._batch_contract(await self._request(
            "POST",
            f"{self._require_batch_path()}/{safe_batch_id}/ignore",
            json_body={"expected_version": expected_version, "reason": reason},
        ))

    async def export_report(self, period_kind: str, period: str, export_format: str) -> dict[str, Any]:
        if export_format != "csv":
            raise BackendAdapterError("unsupported_export", "Only CSV export is supported in phase one.")
        if period_kind == "month":
            safe_period = _path_segment_period(period, "period")
            segment = "monthly"
        elif period_kind == "year":
            safe_period = _path_segment_year(period, "period")
            segment = "yearly"
        else:
            raise invalid_params("period_kind must be month or year", field="period_kind")
        path = f"/reports/v2/{segment}/{safe_period}/export.csv"
        response = await self._request("GET", path, headers=REPORT_HEADERS)
        if not isinstance(response, dict) or not isinstance(response.get("_csv_content"), bytes):
            raise BackendAdapterError("backend_error", "Fiscal backend returned an invalid export.")
        # A short-lived URL is a later web concern; MCP returns an inline
        # base64-safe text reference so no large content is placed in logs.
        headers = response.get("_headers", {})
        revision = headers.get("x-fiscal-data-revision") if isinstance(headers, dict) else None
        try:
            data_revision = int(revision) if revision is not None else None
        except (TypeError, ValueError):
            data_revision = None
        return {
            "format": "csv",
            "period": safe_period,
            "data_revision": data_revision,
            "content_base64": base64.b64encode(response["_csv_content"]).decode("ascii"),
        }


MOCK_ELIGIBLE_TRANSACTION_ID = "11111111-1111-4111-8111-111111111101"
MOCK_INELIGIBLE_TRANSACTION_ID = "11111111-1111-4111-8111-111111111102"
MOCK_CREDIT_ACCOUNT_ID = "22222222-2222-4222-8222-222222222201"
MOCK_CYCLE_2026_10_ID = "33333333-3333-4333-8333-333333333310"
MOCK_CYCLE_2026_11_ID = "33333333-3333-4333-8333-333333333311"
MOCK_CYCLE_2026_12_ID = "33333333-3333-4333-8333-333333333312"


def _mock_installment_purchase(transaction_id: str) -> dict[str, Any] | None:
    """Fixed credit purchases for the mock adapter. Not used by the HTTP adapter."""

    purchases = {
        MOCK_ELIGIBLE_TRANSACTION_ID: {
            "eligible": True,
            "reason_code": None,
            "credit_account_id": MOCK_CREDIT_ACCOUNT_ID,
            "principal_minor": 300_000,
            "natural_statement_date": "2026-11-08",
            "title": "手机",
            "start_options": [
                {"cycle_id": MOCK_CYCLE_2026_10_ID, "statement_date": "2026-10-08", "due_date": "2026-10-28", "existing": True, "eligible": False},
                {"cycle_id": MOCK_CYCLE_2026_11_ID, "statement_date": "2026-11-08", "due_date": "2026-11-28", "existing": True, "eligible": True},
                {"cycle_id": MOCK_CYCLE_2026_12_ID, "statement_date": "2026-12-08", "due_date": "2026-12-28", "existing": False, "eligible": True},
            ],
        },
        MOCK_INELIGIBLE_TRANSACTION_ID: {
            "eligible": False,
            "reason_code": "purchase_cycle_repaid_after_purchase",
            "credit_account_id": MOCK_CREDIT_ACCOUNT_ID,
            "principal_minor": 80_000,
            "natural_statement_date": "2026-10-08",
            "title": "已还款消费",
            "start_options": [
                {"cycle_id": MOCK_CYCLE_2026_10_ID, "statement_date": "2026-10-08", "due_date": "2026-10-28", "existing": True, "eligible": False},
            ],
        },
    }
    purchase = purchases.get(transaction_id)
    return copy.deepcopy(purchase) if purchase is not None else None


def _split_minor(total: int, count: int) -> list[int]:
    """Fixture-only split. Production schedules are calculated by the backend."""

    base, extra = divmod(total, count)
    return [base + (1 if index < extra else 0) for index in range(count)]


def _add_months(iso_date: str, months: int) -> str:
    parsed = date.fromisoformat(iso_date)
    index = parsed.month - 1 + months
    year, month = divmod(index, 12)
    year += parsed.year
    month += 1
    day = min(parsed.day, calendar.monthrange(year, month)[1])
    return date(year, month, day).isoformat()


@dataclass(slots=True)
class MockFiscalBackendAdapter:
    """Deterministic fixture adapter for tests and local MCP development."""

    monthly_reports: dict[str, dict[str, Any]] = field(default_factory=dict)
    yearly_reports: dict[str, dict[str, Any]] = field(default_factory=dict)
    ledger_items: list[dict[str, Any]] = field(default_factory=list)
    accounts: list[dict[str, Any]] = field(default_factory=list)
    categories: list[dict[str, Any]] = field(default_factory=list)
    credit_cycles: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    cash_flow_items: list[dict[str, Any]] = field(default_factory=list)
    reimbursements: dict[str, dict[str, Any]] = field(default_factory=dict)
    reimbursable_expenses: list[dict[str, Any]] = field(default_factory=list)
    installment_plans: list[dict[str, Any]] = field(default_factory=list)
    spending_report: dict[str, Any] | None = None
    debt_report: dict[str, Any] | None = None
    installment_liabilities: dict[str, dict[str, Any]] = field(default_factory=dict)
    period_drill_down_items: list[dict[str, Any]] = field(default_factory=list)
    data_revision: int = 1
    _batches: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _batch_idempotency: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    _batch_idempotency_payloads: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    _commit_idempotency: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _commit_idempotency_context: dict[str, tuple[str, int]] = field(default_factory=dict, init=False, repr=False)
    _cash_flow_idempotency: dict[str, Any] = field(default_factory=dict, init=False, repr=False)
    _installment_idempotency: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict, init=False, repr=False)
    _previews: dict[str, tuple[str, str, dict[str, Any]]] = field(default_factory=dict, init=False, repr=False)

    async def get_monthly_report(self, period: str) -> dict[str, Any]:
        return copy.deepcopy(self.monthly_reports.get(period, {"meta": {"period": period, "data_revision": self.data_revision}, "summary": {}, "categories": []}))

    async def get_yearly_report(self, year: str) -> dict[str, Any]:
        return copy.deepcopy(self.yearly_reports.get(year, {"meta": {"period": year, "data_revision": self.data_revision}, "summary": {}, "categories": []}))

    async def list_accounts(self, include_archived: bool) -> list[dict[str, Any]]:
        return copy.deepcopy([item for item in self.accounts if include_archived or not item.get("archived_at")])

    async def list_categories(self, direction: str | None, include_archived: bool) -> list[dict[str, Any]]:
        return copy.deepcopy(
            [
                item
                for item in self.categories
                if (include_archived or not item.get("archived_at")) and (direction is None or item.get("direction") == direction)
            ]
        )

    async def list_credit_cycles(self, account_id: str, cursor: str | None) -> dict[str, Any]:
        return {"items": copy.deepcopy(self.credit_cycles.get(account_id, [])), "next_cursor": None}

    def _create_named(self, rows: list[dict[str, Any]], payload: Mapping[str, Any], code: str) -> dict[str, Any]:
        if any(row.get("name", "").casefold() == str(payload["name"]).casefold() and not row.get("archived_at") for row in rows):
            raise FiscalMCPError(code, "A record with this name already exists.", {"http_status": 409})
        row = {"id": str(uuid.uuid4()), "archived_at": None, **copy.deepcopy(dict(payload))}
        rows.append(row)
        return copy.deepcopy(row)

    async def create_account(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._create_named(self.accounts, payload, "account_name_conflict")

    async def list_cash_flow_items(self, account_id: str | None, month: str | None) -> dict[str, Any]:
        items = [
            item for item in self.cash_flow_items
            if (account_id is None or item.get("account_id") == account_id)
            and (item["status"] in {"settled", "cancelled"}) == (month is not None)
        ]
        return {"items": copy.deepcopy(items), "summary": {"inflow_minor": 0, "outflow_minor": 0, "net_minor": 0}}

    async def get_cash_flow_outlook(self, window_days: int) -> dict[str, Any]:
        return {"meta": {"data_revision": self.data_revision}, "window_days": window_days, "known_future_events": []}

    async def create_cash_flow_item(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        if idempotency_key in self._cash_flow_idempotency:
            return copy.deepcopy(self._cash_flow_idempotency[idempotency_key])
        item = {"id": str(uuid.uuid4()), "status": "expected", "version": 1, "remaining_amount_minor": payload["planned_amount_minor"], **copy.deepcopy(dict(payload))}
        self.cash_flow_items.append(item)
        result = {"items": [copy.deepcopy(item)]}
        self._cash_flow_idempotency[idempotency_key] = result
        return copy.deepcopy(result)

    def _cash_flow(self, item_id: str, expected_version: int) -> dict[str, Any]:
        item = next((row for row in self.cash_flow_items if row["id"] == item_id), None)
        if item is None:
            raise FiscalMCPError("cash_flow_item_not_found", "Cash flow item was not found.", {"http_status": 404})
        if item["version"] != expected_version:
            raise FiscalMCPError("resource_version_conflict", "Cash flow item changed.", {"http_status": 409})
        return item

    async def confirm_cash_flow_item(self, item_id: str, expected_version: int, scope: str) -> dict[str, Any]:
        item = self._cash_flow(item_id, expected_version)
        item.update(status="confirmed", version=item["version"] + 1)
        return copy.deepcopy(item)

    async def settle_cash_flow_item(self, item_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        if idempotency_key in self._cash_flow_idempotency:
            return copy.deepcopy(self._cash_flow_idempotency[idempotency_key])
        item = self._cash_flow(item_id, int(payload["expected_version"]))
        if item["status"] != "confirmed":
            raise FiscalMCPError("cash_flow_not_confirmed", "Only confirmed cash flow items can be settled", {"http_status": 409})
        transaction = {"id": str(uuid.uuid4()), "title": item["title"], "amount_minor": payload["actual_amount_minor"]}
        self.ledger_items.append(transaction)
        item.update(status="settled", version=item["version"] + 1, remaining_amount_minor=0, linked_transaction_id=transaction["id"])
        self._cash_flow_idempotency[idempotency_key] = copy.deepcopy(item)
        return copy.deepcopy(item)

    def _claim(self, claim_id: str, expected_version: int | None = None) -> dict[str, Any]:
        claim = self.reimbursements.get(claim_id)
        if claim is None:
            raise FiscalMCPError("reimbursement_claim_not_found", "Reimbursement claim was not found.", {"http_status": 404})
        if expected_version is not None and claim["version"] != expected_version:
            raise FiscalMCPError("resource_version_conflict", "Reimbursement claim changed.", {"http_status": 409})
        return claim

    @staticmethod
    def _claim_status(claim: dict[str, Any]) -> None:
        received, total = claim["received_minor"], claim["total_claimed_minor"]
        claim["outstanding_minor"] = 0 if claim.get("cancelled_at") else total - received
        claim["status"] = (
            ("partially_received_cancelled" if received else "cancelled") if claim.get("cancelled_at")
            else "received" if received == total
            else "partial_received" if received
            else "pending" if claim.get("submitted_at")
            else "draft"
        )

    async def aclose(self) -> None:
        return None

    async def list_reimbursements(self, params: Mapping[str, Any]) -> dict[str, Any]:
        items = [
            claim
            for claim in self.reimbursements.values()
            if params.get("status") in (None, claim["status"])
            and (params.get("include_voided") or not claim.get("voided_at"))
            and (params.get("include_archived") or not claim.get("archived_at"))
        ]
        query = params.get("query")
        if isinstance(query, str) and query:
            items = [
                claim
                for claim in items
                if query.casefold() in json.dumps(claim, ensure_ascii=False).casefold()
            ]
        start = 0
        cursor = params.get("cursor")
        if cursor is not None:
            try:
                start = int(cursor)
            except (TypeError, ValueError):
                start = len(items)
        limit = int(params.get("limit", 50))
        page = items[start : start + limit]
        next_cursor = str(start + limit) if start + limit < len(items) else None
        return {"items": copy.deepcopy(page), "next_cursor": next_cursor}

    async def list_reimbursable_expenses(self, params: Mapping[str, Any]) -> dict[str, Any]:
        return {"items": copy.deepcopy(self.reimbursable_expenses), "next_cursor": None}

    async def get_reimbursement(self, claim_id: str) -> dict[str, Any]:
        return copy.deepcopy(self._claim(claim_id))

    async def get_transaction(self, transaction_id: str) -> dict[str, Any]:
        item = next((row for row in self.ledger_items if row.get("id") == transaction_id), None)
        if item is None:
            raise FiscalMCPError("transaction_not_found", "Transaction was not found.", {"http_status": 404})
        return copy.deepcopy(item)

    async def replace_transaction(self, transaction_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        item = next((row for row in self.ledger_items if row.get("id") == transaction_id), None)
        if item is None:
            raise FiscalMCPError("transaction_not_found", "Transaction was not found.", {"http_status": 404})
        if item.get("voided_at") is not None:
            raise FiscalMCPError("transaction_voided", "Restore the transaction before editing it", {"http_status": 409})
        if item.get("version", 1) != payload["expected_version"]:
            raise FiscalMCPError("resource_version_conflict", "Transaction changed.", {"http_status": 409})
        kind = str(payload.get("kind") or item.get("kind") or "")
        if kind != "repayment" and payload.get("credit_cycle_id") is not None:
            raise FiscalMCPError(
                "invalid_transaction_configuration",
                "credit_cycle_id is only allowed for repayments.",
                {"http_status": 422},
            )
        if kind in {"income", "expense", "credit_purchase"} and payload.get("destination_account_id") is not None:
            raise FiscalMCPError(
                "invalid_transaction_configuration",
                "destination_account_id is not allowed for this kind.",
                {"http_status": 422},
            )
        if kind in {"transfer", "repayment", "borrowing"} and payload.get("category_id") is not None:
            raise FiscalMCPError(
                "invalid_transaction_configuration",
                "category_id is not allowed for transfer, repayment or borrowing.",
                {"http_status": 422},
            )
        previous_cycle = item.get("credit_cycle_id")
        updates = {key: value for key, value in payload.items() if key != "expected_version"}
        if kind == "credit_purchase" and previous_cycle is not None:
            # Mirror real backend assigning a cycle on credit_purchase save.
            updates["credit_cycle_id"] = previous_cycle
        item.update(updates, version=item.get("version", 1) + 1)
        self.data_revision += 1
        return copy.deepcopy(item)

    async def void_transaction(self, transaction_id: str, expected_version: int) -> dict[str, Any]:
        item = next((row for row in self.ledger_items if row.get("id") == transaction_id), None)
        if item is None:
            raise FiscalMCPError("transaction_not_found", "Transaction was not found.", {"http_status": 404})
        if item.get("version", 1) != expected_version:
            raise FiscalMCPError("resource_version_conflict", "Transaction changed.", {"http_status": 409})
        if item.get("voided_at") is None:
            item["voided_at"] = "2026-12-06T00:00:00+00:00"
            item["version"] = item.get("version", 1) + 1
            self.data_revision += 1
        return copy.deepcopy(item)

    async def get_period_drill_down(self, params: Mapping[str, Any]) -> dict[str, Any]:
        expected = int(params["expected_data_revision"])
        if expected != self.data_revision:
            raise FiscalMCPError(
                "stale_report_revision",
                "Report revision changed; reload the report.",
                {"http_status": 409},
            )
        items = copy.deepcopy(self.period_drill_down_items)
        for key in ("category_id", "account_id", "merchant_id", "source"):
            if params.get(key) is not None:
                items = [item for item in items if item.get(key) == params[key]]
        limit = int(params.get("limit", 50))
        return {
            "meta": {
                "period_kind": params["period_kind"],
                "period": params["period"],
                "data_revision": self.data_revision,
            },
            "dimension": "ledger",
            "category_id": params.get("category_id"),
            "account_id": params.get("account_id"),
            "merchant_id": params.get("merchant_id"),
            "source": params.get("source"),
            "items": items[:limit],
            "next_cursor": None,
        }

    async def list_credit_cycle_transactions(
        self, cycle_id: str, *, cursor: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        items = [
            copy.deepcopy(item)
            for item in self.ledger_items
            if item.get("credit_cycle_id") == cycle_id and not item.get("voided_at")
        ]
        start = int(cursor) if cursor and cursor.isdigit() else 0
        page = items[start : start + limit]
        next_cursor = str(start + limit) if start + limit < len(items) else None
        return {"items": page, "next_cursor": next_cursor, "data_revision": self.data_revision}

    async def get_spending_report(
        self, *, date_from: str | None = None, date_to: str | None = None
    ) -> dict[str, Any]:
        if self.spending_report is not None:
            return copy.deepcopy(self.spending_report)
        return {
            "meta": {
                "timezone": "Asia/Shanghai",
                "currency": "CNY",
                "date_from": date_from or "2026-12-01",
                "date_to": date_to or "2026-12-31",
            },
            "gross_consumption_minor": 0,
            "merchant_refund_minor": 0,
            "net_consumption_minor": 0,
            "expected_reimbursement_minor": 0,
            "received_reimbursement_minor": 0,
            "personal_expected_minor": 0,
            "personal_realized_minor": 0,
            "uncategorized": {"category_id": None, "name": "未分类", "net_consumption_minor": 0, "transaction_count": 0},
            "categories": [],
            "trend": [],
        }

    async def get_installment_liabilities(self, account_id: str) -> dict[str, Any]:
        if account_id in self.installment_liabilities:
            return copy.deepcopy(self.installment_liabilities[account_id])
        return {
            "account_id": account_id,
            "total_future_scheduled_gross_minor": 0,
            "groups": [],
        }

    async def get_debt_report(self) -> dict[str, Any]:
        if self.debt_report is not None:
            return copy.deepcopy(self.debt_report)
        return {
            "timezone": "Asia/Shanghai",
            "currency": "CNY",
            "as_of": "2026-12-06",
            "current_credit_debt_minor": 0,
            "total_available_credit_minor": 0,
            "overdue_minor": 0,
            "accounts": [],
            "cycles": [],
            "installments": [],
        }

    def _filter_ledger(self, filters: Mapping[str, Any]) -> list[dict[str, Any]]:
        items = copy.deepcopy(self.ledger_items)
        if not filters.get("include_voided", False):
            items = [item for item in items if not item.get("voided_at")]
        if filters.get("kind") is not None:
            items = [item for item in items if item.get("kind") == filters["kind"]]
        if filters.get("source") is not None:
            items = [item for item in items if item.get("source") == filters["source"]]
        classification = filters.get("classification")
        if classification == "categorized":
            items = [item for item in items if item.get("category_id") is not None]
        elif classification == "uncategorized":
            items = [item for item in items if item.get("category_id") is None]
        if filters.get("category_id") is not None:
            items = [item for item in items if item.get("category_id") == filters["category_id"]]
        if filters.get("account_id") is not None:
            account_id = filters["account_id"]
            items = [
                item
                for item in items
                if item.get("account_id") == account_id
                or item.get("destination_account_id") == account_id
            ]
        date_from = filters.get("date_from")
        date_to = filters.get("date_to")
        if date_from is not None or date_to is not None:
            filtered = []
            for item in items:
                bdate = str(item.get("business_date") or str(item.get("occurred_at") or "")[:10])
                if date_from is not None and bdate < date_from:
                    continue
                if date_to is not None and bdate > date_to:
                    continue
                filtered.append(item)
            items = filtered
        if filters.get("amount_min_minor") is not None:
            items = [item for item in items if int(item.get("amount_minor", 0)) >= int(filters["amount_min_minor"])]
        if filters.get("amount_max_minor") is not None:
            items = [item for item in items if int(item.get("amount_minor", 0)) <= int(filters["amount_max_minor"])]
        query = filters.get("query")
        if isinstance(query, str) and query:
            items = [
                item
                for item in items
                if query.casefold() in json.dumps(item, ensure_ascii=False).casefold()
            ]
        return items

    async def export_transactions(self, filters: Mapping[str, Any]) -> dict[str, Any]:
        items = self._filter_ledger(filters)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "kind", "amount_minor", "occurred_at", "title", "account_id", "category_id"])
        for item in items:
            writer.writerow([
                item.get("id", ""),
                item.get("kind", ""),
                item.get("amount_minor", ""),
                item.get("occurred_at", ""),
                item.get("title", ""),
                item.get("account_id", ""),
                item.get("category_id", ""),
            ])
        raw = buf.getvalue().encode("utf-8")
        return {
            "format": "csv",
            "filename": _transactions_export_filename(filters),
            "data_revision": self.data_revision,
            "content_base64": base64.b64encode(raw).decode("ascii"),
        }

    async def preview_reimbursement_update(self, claim_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        self._claim(claim_id, int(payload["expected_version"]))
        token = str(uuid.uuid4())
        self._previews[token] = ("update", claim_id, dict(payload))
        return {"preview_token": token}

    async def update_reimbursement(self, claim_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        if idempotency_key in self._cash_flow_idempotency:
            return copy.deepcopy(self._cash_flow_idempotency[idempotency_key])
        kind, previewed_claim, _ = self._previews.pop(str(payload["preview_token"]), (None, None, None))
        if kind != "update" or previewed_claim != claim_id:
            raise FiscalMCPError("reimbursement_preview_not_found", "The preview token is invalid", {"http_status": 422})
        claim = self._claim(claim_id, int(payload["expected_version"]))
        claim.update({key: value for key, value in payload.items() if key not in {"preview_token", "expected_version"}}, version=claim["version"] + 1)
        claim["total_claimed_minor"] = sum(int(expense["amount_minor"]) for expense in claim["expenses"])
        self._claim_status(claim)
        self._cash_flow_idempotency[idempotency_key] = copy.deepcopy(claim)
        return copy.deepcopy(claim)

    async def create_reimbursement(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        if idempotency_key in self._cash_flow_idempotency:
            return copy.deepcopy(self._cash_flow_idempotency[idempotency_key])
        total = sum(int(expense["amount_minor"]) for expense in payload["expenses"])
        claim = {"id": str(uuid.uuid4()), **copy.deepcopy(dict(payload)), "total_claimed_minor": total, "received_minor": 0, "version": 1, "submitted_at": None, "cancelled_at": None}
        self._claim_status(claim)
        self.reimbursements[claim["id"]] = claim
        self._cash_flow_idempotency[idempotency_key] = copy.deepcopy(claim)
        return copy.deepcopy(claim)

    async def submit_reimbursement(self, claim_id: str, expected_version: int) -> dict[str, Any]:
        claim = self._claim(claim_id, expected_version)
        if claim["status"] != "draft":
            raise FiscalMCPError("reimbursement_action_unavailable", "Only drafts can be submitted.", {"http_status": 409})
        claim.update(submitted_at="2026-10-16T00:00:00+00:00", version=claim["version"] + 1)
        self._claim_status(claim)
        return copy.deepcopy(claim)

    async def preview_reimbursement_receipt(self, claim_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        claim = self._claim(claim_id, int(payload["expected_claim_version"]))
        if int(payload["amount_minor"]) > claim["outstanding_minor"]:
            raise FiscalMCPError("reimbursement_receipt_exceeds_outstanding", "Receipt exceeds the outstanding amount.", {"http_status": 422})
        token = str(uuid.uuid4())
        self._previews[token] = ("receipt", claim_id, dict(payload))
        return {"preview_token": token, "claim_version": claim["version"]}

    async def create_reimbursement_receipt(self, claim_id: str, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        if idempotency_key in self._cash_flow_idempotency:
            return copy.deepcopy(self._cash_flow_idempotency[idempotency_key])
        kind, previewed_claim, _ = self._previews.pop(str(payload["preview_token"]), (None, None, None))
        if kind is None:
            raise FiscalMCPError("reimbursement_preview_not_found", "The preview token is invalid", {"http_status": 422})
        if kind != "receipt" or previewed_claim != claim_id:
            raise FiscalMCPError("preview_token_invalid", "Preview is missing or stale.", {"http_status": 409})
        claim = self._claim(claim_id, int(payload["expected_claim_version"]))
        claim.update(received_minor=claim["received_minor"] + int(payload["amount_minor"]), version=claim["version"] + 1)
        self._claim_status(claim)
        receipt = {"id": str(uuid.uuid4()), "claim_id": claim_id, "amount_minor": payload["amount_minor"], "transaction": {"id": str(uuid.uuid4())}}
        self.ledger_items.append(receipt["transaction"])
        self._cash_flow_idempotency[idempotency_key] = copy.deepcopy(receipt)
        return copy.deepcopy(receipt)

    async def preview_reimbursement_cancel(self, claim_id: str, expected_version: int) -> dict[str, Any]:
        claim = self._claim(claim_id, expected_version)
        token = str(uuid.uuid4())
        self._previews[token] = ("cancel", claim_id, {})
        return {"preview_token": token, "released_minor": claim["outstanding_minor"]}

    async def cancel_reimbursement_outstanding(
        self, claim_id: str, expected_version: int, preview_token: str, idempotency_key: str
    ) -> dict[str, Any]:
        if idempotency_key in self._cash_flow_idempotency:
            return copy.deepcopy(self._cash_flow_idempotency[idempotency_key])
        kind, previewed_claim, _ = self._previews.pop(preview_token, (None, None, None))
        if kind != "cancel" or previewed_claim != claim_id:
            raise FiscalMCPError("preview_token_invalid", "Preview is missing or stale.", {"http_status": 409})
        claim = self._claim(claim_id, expected_version)
        claim.update(cancelled_at="2026-10-16T00:00:00+00:00", version=claim["version"] + 1)
        self._claim_status(claim)
        self._cash_flow_idempotency[idempotency_key] = copy.deepcopy(claim)
        return copy.deepcopy(claim)

    async def cancel_cash_flow_item(self, item_id: str, expected_version: int, scope: str) -> dict[str, Any]:
        item = self._cash_flow(item_id, expected_version)
        item.update(status="cancelled", version=item["version"] + 1)
        return {"items": [copy.deepcopy(item)]}

    async def create_category(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._create_named(self.categories, payload, "category_name_conflict")

    async def list_installment_plans(self, params: Mapping[str, Any]) -> dict[str, Any]:
        items = [
            plan
            for plan in self.installment_plans
            if params.get("account_id") in (None, plan["credit_account_id"]) and params.get("status") in (None, plan["status"])
        ]
        start = 0
        cursor = params.get("cursor")
        if cursor is not None:
            try:
                start = int(cursor)
            except (TypeError, ValueError):
                start = len(items)
        limit = int(params.get("limit", 20))
        page = items[start : start + limit]
        next_cursor = str(start + limit) if start + limit < len(items) else None
        return {"items": copy.deepcopy(page), "next_cursor": next_cursor}

    async def get_installment_plan(self, plan_id: str) -> dict[str, Any]:
        plan = next((item for item in self.installment_plans if item["id"] == plan_id), None)
        if plan is None:
            raise FiscalMCPError("installment_plan_not_found", "The installment plan does not exist.", {"http_status": 404})
        return copy.deepcopy(plan)

    async def installment_eligibility(self, transaction_id: str) -> dict[str, Any]:
        purchase = _mock_installment_purchase(transaction_id)
        if purchase is None:
            raise FiscalMCPError("transaction_not_found", "The transaction does not exist.", {"http_status": 404})
        planned = any(plan["purchase_transaction_id"] == transaction_id for plan in self.installment_plans)
        return {
            "purchase_transaction_id": transaction_id,
            "eligible": purchase["eligible"] and not planned,
            "reason_code": "purchase_not_eligible" if planned else purchase["reason_code"],
            "credit_account_id": purchase["credit_account_id"],
            "principal_minor": purchase["principal_minor"],
            "natural_statement_date": purchase["natural_statement_date"],
            "start_options": [] if planned else copy.deepcopy(purchase["start_options"]),
        }

    async def create_installment_plan(self, payload: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        # Period amounts below are a fixture split for tests. The HTTP adapter never allocates them.
        fingerprint = hashlib.sha256(
            json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        previous = self._installment_idempotency.get(idempotency_key)
        if previous is not None:
            stored_fingerprint, stored_plan = previous
            if stored_fingerprint != fingerprint:
                raise FiscalMCPError(
                    "idempotency_key_reused",
                    "The idempotency key has different input.",
                    {"http_status": 409},
                )
            return copy.deepcopy(stored_plan)
        transaction_id = str(payload["purchase_transaction_id"])
        purchase = _mock_installment_purchase(transaction_id)
        if purchase is None:
            raise FiscalMCPError("transaction_not_found", "The transaction does not exist.", {"http_status": 404})
        if not purchase["eligible"]:
            raise FiscalMCPError(
                "purchase_not_eligible",
                "The purchase cannot be converted to installments.",
                {"http_status": 422, "reason_code": purchase["reason_code"]},
            )
        allowed = {option["statement_date"] for option in purchase["start_options"] if option["eligible"]}
        if payload["start_statement_date"] not in allowed:
            raise FiscalMCPError(
                "invalid_installment_schedule",
                "start_statement_date is not an eligible option.",
                {"http_status": 422},
            )
        if any(plan["purchase_transaction_id"] == transaction_id for plan in self.installment_plans):
            raise FiscalMCPError(
                "installment_plan_in_use",
                "The purchase already has an installment plan.",
                {"http_status": 409},
            )
        count = int(payload["installment_count"])
        fee = int(payload["total_fee_minor"])
        principal_parts = _split_minor(int(purchase["principal_minor"]), count)
        fee_parts = _split_minor(fee, count)
        periods = []
        for index, (principal_minor, fee_minor) in enumerate(zip(principal_parts, fee_parts, strict=True)):
            statement = _add_months(str(payload["start_statement_date"]), index)
            periods.append(
                {
                    "sequence": index + 1,
                    "scheduled_statement_date": statement,
                    "due_date": f"{statement[:8]}28",
                    "principal_minor": principal_minor,
                    "fee_minor": fee_minor,
                    "amount_due_minor": principal_minor + fee_minor,
                    "status": "scheduled",
                }
            )
        plan = {
            "id": str(uuid.uuid4()),
            "purchase_transaction_id": transaction_id,
            "credit_account_id": purchase["credit_account_id"],
            "fee_category_id": payload.get("fee_category_id"),
            "fee_occurred_at": payload.get("fee_occurred_at"),
            "title": purchase["title"],
            "status": "active",
            "principal_minor": purchase["principal_minor"],
            "fee_minor": fee,
            "total_financed_minor": int(purchase["principal_minor"]) + fee,
            "installment_count": count,
            "start_statement_date": payload["start_statement_date"],
            "periods": periods,
            "next_period": periods[0],
            "version": 1,
        }
        self.installment_plans.append(plan)
        self._installment_idempotency[idempotency_key] = (fingerprint, copy.deepcopy(plan))
        return copy.deepcopy(plan)

    async def search_ledger(self, filters: Mapping[str, Any]) -> dict[str, Any]:
        items = self._filter_ledger(filters)
        start = 0
        cursor = filters.get("cursor")
        if cursor is not None:
            try:
                start = int(cursor)
            except (TypeError, ValueError):
                start = len(items)
        limit = int(filters.get("limit", 50))
        page = items[start : start + limit]
        next_cursor = str(start + limit) if start + limit < len(items) else None
        return {"items": page, "next_cursor": next_cursor, "data_revision": self.data_revision}

    async def list_import_batches(self, filters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        statuses = filters.get("status") if isinstance(filters, Mapping) else None
        allowed = {str(status) for status in statuses} if isinstance(statuses, (list, tuple, set)) else None
        items = [batch for batch in self._batches.values() if allowed is None or batch["status"] in allowed]
        return {"items": copy.deepcopy(items), "data_revision": self.data_revision}

    async def create_import_batch(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        idem = str(payload["idempotency_key"])
        request_fingerprint = hashlib.sha256(
            json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        existing_id = self._batch_idempotency.get(idem)
        if existing_id:
            if self._batch_idempotency_payloads.get(idem) != request_fingerprint:
                raise FiscalMCPError("idempotency_conflict", "The batch idempotency key was already used with different input.")
            return copy.deepcopy(self._batches[existing_id])
        batch_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"fiscal-mock-batch:{idem}"))
        batch = {
            "batch_id": batch_id,
            "status": BatchStatus.PENDING.value,
            "source": payload["source"],
            "original_content_sha256": payload["original_content_sha256"],
            "candidates": copy.deepcopy(payload["candidates"]),
            "validation": None,
            "version": 1,
            "data_revision": self.data_revision,
            "audit": [{"action": "created", "version": 1}],
        }
        self._batch_idempotency[idem] = batch_id
        self._batch_idempotency_payloads[idem] = request_fingerprint
        self._batches[batch_id] = batch
        return copy.deepcopy(batch)

    def _batch(self, batch_id: str) -> dict[str, Any]:
        batch = self._batches.get(batch_id)
        if batch is None:
            raise FiscalMCPError("batch_not_found", "Import batch was not found.")
        return batch

    def _check_version(self, batch: dict[str, Any], expected_version: int) -> None:
        if batch["version"] != expected_version:
            raise FiscalMCPError(
                "stale_batch_version",
                "Import batch changed; reload it before retrying.",
                {"expected_version": expected_version, "current_version": batch["version"]},
            )

    async def get_import_batch(self, batch_id: str) -> dict[str, Any]:
        return copy.deepcopy(self._batch(batch_id))

    async def validate_import_batch(self, batch_id: str, expected_version: int) -> dict[str, Any]:
        batch = self._batch(batch_id)
        self._check_version(batch, expected_version)
        seen: set[tuple[Any, ...]] = set()
        duplicates: list[str] = []
        missing: list[dict[str, Any]] = []
        for candidate in batch["candidates"]:
            key = (candidate.get("occurred_at"), candidate.get("amount_minor"), candidate.get("title"))
            if key in seen:
                duplicates.append(candidate["client_id"])
            seen.add(key)
            fields = [field for field in ("account_id", "category_id") if not candidate.get(field)]
            if fields:
                missing.append({"client_id": candidate["client_id"], "fields": fields})
        validation = {"duplicates": duplicates, "missing_fields": missing, "writable_count": len(batch["candidates"]) - len(duplicates) - len(missing), "validated_at": "fixture"}
        batch["validation"] = validation
        batch["status"] = BatchStatus.VALIDATED.value
        batch["version"] += 1
        batch["audit"].append({"action": "validated", "version": batch["version"]})
        return copy.deepcopy(batch)

    async def commit_import_batch(
        self, batch_id: str, expected_version: int, confirmation_token: str, idempotency_key: str
    ) -> dict[str, Any]:
        replay = self._commit_idempotency.get(idempotency_key)
        if replay is not None:
            if self._commit_idempotency_context.get(idempotency_key) != (batch_id, expected_version):
                raise FiscalMCPError("idempotency_conflict", "The commit idempotency key was already used for another batch.")
            return copy.deepcopy(replay)
        batch = self._batch(batch_id)
        self._check_version(batch, expected_version)
        if batch["status"] != BatchStatus.VALIDATED.value:
            raise FiscalMCPError("batch_not_validated", "Validate the import batch before committing it.")
        validation = batch["validation"] or {}
        if validation.get("missing_fields") or validation.get("duplicates"):
            raise FiscalMCPError("batch_has_conflicts", "Resolve missing fields and duplicates before committing.")
        self.data_revision += 1
        transactions = []
        for candidate in batch["candidates"]:
            transaction_key = f"{batch_id}:{candidate['client_id']}"
            transaction = {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"fiscal-mock-tx:{transaction_key}")), **copy.deepcopy(candidate)}
            transactions.append(transaction)
            self.ledger_items.append(transaction)
        batch["status"] = BatchStatus.COMMITTED.value
        batch["version"] += 1
        batch["data_revision"] = self.data_revision
        batch["audit"].append({"action": "committed", "version": batch["version"], "data_revision": self.data_revision})
        result = {"batch": copy.deepcopy(batch), "transactions": transactions, "skipped": [], "data_revision": self.data_revision}
        self._commit_idempotency[idempotency_key] = copy.deepcopy(result)
        self._commit_idempotency_context[idempotency_key] = (batch_id, expected_version)
        return result

    async def ignore_import_batch(self, batch_id: str, expected_version: int, reason: str | None) -> dict[str, Any]:
        batch = self._batch(batch_id)
        self._check_version(batch, expected_version)
        if batch["status"] in {BatchStatus.COMMITTED.value, BatchStatus.IGNORED.value}:
            return copy.deepcopy(batch)
        batch["status"] = BatchStatus.IGNORED.value
        batch["version"] += 1
        batch["audit"].append({"action": "ignored", "version": batch["version"], "reason": reason})
        return copy.deepcopy(batch)

    async def export_report(self, period_kind: str, period: str, export_format: str) -> dict[str, Any]:
        report = self.monthly_reports.get(period) if period_kind == "month" else self.yearly_reports.get(period)
        return {"format": export_format, "period": period, "data_revision": self.data_revision, "content": json.dumps(report or {}, ensure_ascii=False)}

