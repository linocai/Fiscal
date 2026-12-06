from __future__ import annotations

import base64
import hashlib
import hmac
from os import environ
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from fiscal_api.core.config import Settings
from fiscal_api.main import create_app

TEST_DATABASE_URL = environ.get("FISCAL_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(TEST_DATABASE_URL is None, reason="requires PostgreSQL")

CONFIRMATION_SECRET = f"v250-import-batch-{uuid4().hex}"


async def _ready() -> None:
    return None


def _client() -> TestClient:
    assert TEST_DATABASE_URL is not None
    return TestClient(
        create_app(
            settings=Settings(
                environment="test",
                database_url=TEST_DATABASE_URL,
                import_confirmation_secret=SecretStr(CONFIRMATION_SECRET),
            ),
            readiness_check=_ready,
        )
    )


def _confirmation_token(batch_id: str, expected_version: int) -> str:
    body = f"v1.{batch_id}.{expected_version}"
    digest = hmac.new(
        CONFIRMATION_SECRET.encode(),
        body.encode(),
        hashlib.sha256,
    ).digest()
    signature = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return f"{body}.{signature}"


def _setup_ledger_targets(client: TestClient, auth: dict[str, str]) -> tuple[str, str, int]:
    account = client.post(
        "/api/v1/accounts",
        headers=auth,
        json={
            "name": f"V250 debit {uuid4().hex[:8]}",
            "kind": "debit",
            "opening_balance_minor": 100_000,
        },
    )
    assert account.status_code == 201, account.text
    category = client.post(
        "/api/v1/categories",
        headers=auth,
        json={
            "name": f"V250 expense {uuid4().hex[:8]}",
            "direction": "expense",
            "icon": "tag",
            "color_hex": "#16654A",
        },
    )
    assert category.status_code == 201, category.text
    revision = client.get("/api/v1/data-revision", headers=auth)
    assert revision.status_code == 200, revision.text
    return account.json()["id"], category.json()["id"], revision.json()["revision"]


def _batch_payload(
    *, account_id: str, category_id: str, idempotency_key: str, title: str
) -> dict[str, object]:
    return {
        "source": "text",
        "original_content_sha256": hashlib.sha256(idempotency_key.encode()).hexdigest(),
        "idempotency_key": idempotency_key,
        "candidates": [
            {
                "client_id": "row-1",
                "kind": "expense",
                "amount_minor": 2_580,
                "occurred_at": "2026-07-15T12:00:00+08:00",
                "title": title,
                "account_id": account_id,
                "category_id": category_id,
            }
        ],
    }


def test_v250_import_batch_create_validate_ignore_do_not_advance_data_revision() -> None:
    auth = {"Authorization": "Bearer v250-staging-token"}
    with _client() as client:
        account_id, category_id, baseline = _setup_ledger_targets(client, auth)
        payload = _batch_payload(
            account_id=account_id,
            category_id=category_id,
            idempotency_key=f"v250-ignore-{uuid4().hex}",
            title="V250 staging ignore",
        )

        created = client.post("/api/v1/import-batches", headers=auth, json=payload)
        assert created.status_code == 201, created.text
        assert "X-Fiscal-Data-Revision" not in created.headers
        assert "X-Fiscal-Affected-Scopes" not in created.headers
        assert client.get("/api/v1/data-revision", headers=auth).json()["revision"] == baseline

        replayed_create = client.post("/api/v1/import-batches", headers=auth, json=payload)
        assert replayed_create.status_code == 200, replayed_create.text
        assert "X-Fiscal-Data-Revision" not in replayed_create.headers
        assert client.get("/api/v1/data-revision", headers=auth).json()["revision"] == baseline

        batch_id = created.json()["id"]
        validated = client.post(
            f"/api/v1/import-batches/{batch_id}/validate",
            headers=auth,
            json={"expected_version": created.json()["version"]},
        )
        assert validated.status_code == 200, validated.text
        assert validated.json()["status"] == "validated"
        assert "X-Fiscal-Data-Revision" not in validated.headers
        assert "X-Fiscal-Affected-Scopes" not in validated.headers
        assert client.get("/api/v1/data-revision", headers=auth).json()["revision"] == baseline

        ignored = client.post(
            f"/api/v1/import-batches/{batch_id}/ignore",
            headers=auth,
            json={"expected_version": validated.json()["version"], "reason": "discard test"},
        )
        assert ignored.status_code == 200, ignored.text
        assert ignored.json()["status"] == "ignored"
        assert "X-Fiscal-Data-Revision" not in ignored.headers
        assert "X-Fiscal-Affected-Scopes" not in ignored.headers
        assert client.get("/api/v1/data-revision", headers=auth).json()["revision"] == baseline


def test_v250_import_batch_commit_advances_data_revision_once_and_replay_is_noop() -> None:
    auth = {"Authorization": "Bearer v250-commit-token"}
    with _client() as client:
        account_id, category_id, baseline = _setup_ledger_targets(client, auth)
        payload = _batch_payload(
            account_id=account_id,
            category_id=category_id,
            idempotency_key=f"v250-commit-{uuid4().hex}",
            title="V250 formal commit",
        )

        created = client.post("/api/v1/import-batches", headers=auth, json=payload)
        assert created.status_code == 201, created.text
        assert "X-Fiscal-Data-Revision" not in created.headers
        assert client.get("/api/v1/data-revision", headers=auth).json()["revision"] == baseline

        batch_id = created.json()["id"]
        validated = client.post(
            f"/api/v1/import-batches/{batch_id}/validate",
            headers=auth,
            json={"expected_version": created.json()["version"]},
        )
        assert validated.status_code == 200, validated.text
        assert validated.json()["status"] == "validated"
        assert "X-Fiscal-Data-Revision" not in validated.headers
        assert client.get("/api/v1/data-revision", headers=auth).json()["revision"] == baseline

        validated_version = validated.json()["version"]
        commit_payload = {
            "expected_version": validated_version,
            "confirmation_token": _confirmation_token(batch_id, validated_version),
            "idempotency_key": f"v250-commit-replay-{uuid4().hex}",
        }
        committed = client.post(
            f"/api/v1/import-batches/{batch_id}/commit",
            headers=auth,
            json=commit_payload,
        )
        assert committed.status_code == 200, committed.text
        assert committed.json()["status"] == "committed"
        assert len(committed.json()["transaction_receipts"]) == 1
        assert committed.headers["X-Fiscal-Data-Revision"] == str(baseline + 1)
        assert "ledger" in committed.headers["X-Fiscal-Affected-Scopes"].split(",")
        assert client.get("/api/v1/data-revision", headers=auth).json()["revision"] == baseline + 1

        replayed_commit = client.post(
            f"/api/v1/import-batches/{batch_id}/commit",
            headers=auth,
            json=commit_payload,
        )
        assert replayed_commit.status_code == 200, replayed_commit.text
        assert replayed_commit.json()["status"] == "committed"
        assert (
            replayed_commit.json()["transaction_receipts"]
            == committed.json()["transaction_receipts"]
        )
        assert "X-Fiscal-Data-Revision" not in replayed_commit.headers
        assert "X-Fiscal-Affected-Scopes" not in replayed_commit.headers
        assert client.get("/api/v1/data-revision", headers=auth).json()["revision"] == baseline + 1
