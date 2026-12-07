"""Regression tests for post-PR #6 backend audit fixes."""

from __future__ import annotations

import asyncio
import base64
import os
import sqlite3
import time
from pathlib import Path

import pytest

from cost_intelligence.budget_controller import BudgetConfig, BudgetController, BudgetExhaustedError
from cost_intelligence.cost_tracker import CostTracker
from gateway.services.health_service import DependencyHealthService
from mcp_http_common import BearerAuthMiddleware
from storage.approval_store import SQLiteApprovalStore
from storage.budget_store import SQLiteBudgetStore
from storage.encrypted_records import append_jsonl_record


def test_get_applied_fixes_decrypts_encrypted_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixes_path = tmp_path / "applied_fixes.jsonl"
    key = base64.b64encode(os.urandom(32)).decode("ascii")
    monkeypatch.setenv("AEGIS_DATA_ENCRYPTION_KEY", key)
    monkeypatch.setenv("AEGIS_ENCRYPT_AT_REST", "1")
    monkeypatch.setenv("APPLIED_FIXES_PATH", str(fixes_path))

    append_jsonl_record(
        fixes_path,
        {"operation_id": "op-enc-1", "action": "revert_config", "target": "checkout", "status": "simulated_applied"},
        aad="applied_fixes",
    )

    from web.server import get_applied_fixes

    rows = get_applied_fixes()
    assert len(rows) == 1
    assert rows[0]["operation_id"] == "op-enc-1"
    assert "ciphertext" not in rows[0]


def test_apply_fix_respects_legacy_consumed_approvals_db_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import apply_fix_server
    import state

    fixes_path = tmp_path / "applied_fixes.jsonl"
    vals_path = tmp_path / "validations.jsonl"
    appr_db = tmp_path / "custom_consumed.db"
    secret = "test-approval-secret-32bytes-minimum!"

    monkeypatch.setenv("APPLIED_FIXES_PATH", str(fixes_path))
    monkeypatch.setenv("AEGIS_CONSUMED_APPROVALS_DB", str(appr_db))
    monkeypatch.delenv("APPROVAL_STORE_PATH", raising=False)
    monkeypatch.setenv("APPROVAL_SIGNING_SECRET", secret)
    monkeypatch.setenv("ALLOW_UNENFORCED_DEV", "1")
    monkeypatch.setenv("ENFORCE_VALIDATION", "0")
    monkeypatch.setenv("ENFORCE_APPROVAL", "1")

    payload = state.build_canonical_action_payload(
        action="restart_service",
        target="checkout-api",
        change_id="chg-901",
    )
    payload_hash = state.compute_action_payload_hash(payload)
    token = state.issue_approval_token(
        approval_id="APR-901",
        proposal_id="PROP-901",
        incident_id="IR-901",
        action="restart_service",
        target_service="checkout-api",
        change_id="chg-901",
        action_payload_hash=payload_hash,
    )

    res = apply_fix_server.apply_fix(
        action="restart_service",
        target="checkout-api",
        change_id="chg-901",
        incident_id="IR-901",
        proposal_id="PROP-901",
        approval_token=token,
        action_payload_hash=payload_hash,
    )
    assert res["status"] == "simulated_applied", res
    assert appr_db.exists()
    replay = apply_fix_server.apply_fix(
        action="restart_service",
        target="checkout-api",
        change_id="chg-901",
        incident_id="IR-901",
        proposal_id="PROP-901",
        approval_token=token,
        action_payload_hash=payload_hash,
    )
    assert replay["status"] == "rejected"


def test_budget_controller_checks_sqlite_store_and_filters_monthly_spend(tmp_path: Path) -> None:
    db_path = tmp_path / "budget.sqlite3"
    store = SQLiteBudgetStore(db_path)

    # Seed an old spend row from 45 days ago that exceeds monthly_usd ($5), plus a fresh tracker.
    old_ts = time.time() - (45 * 86400)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO budget_ledger (incident_id, cost_usd, is_llm, recorded_at) VALUES (?, ?, ?, ?);",
        ("IR-OLD", 10.0, 1, old_ts),
    )
    conn.commit()
    conn.close()

    cfg = BudgetConfig(per_incident_usd=2.0, monthly_usd=5.0, max_llm_calls=5, max_reasoning_rounds=5)
    ctrl = BudgetController(cfg, db_path=db_path)
    fresh_tracker = CostTracker()

    # Old month spend must NOT block current month.
    ctrl.check_budget("IR-NEW", fresh_tracker)

    # Current month spend in SQLite MUST block a fresh tracker after restart.
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO budget_ledger (incident_id, cost_usd, is_llm, recorded_at) VALUES (?, ?, ?, ?);",
        ("IR-OTHER", 5.5, 1, time.time()),
    )
    conn.commit()
    conn.close()
    with pytest.raises(BudgetExhaustedError):
        ctrl.check_budget("IR-NEW", fresh_tracker)


def test_security_status_reports_enforce_validation_enabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ENFORCE_VALIDATION", raising=False)
    monkeypatch.delenv("ALLOW_UNENFORCED_DEV", raising=False)
    monkeypatch.delenv("AEGIS_ENV", raising=False)
    monkeypatch.delenv("PRODUCTION_MODE", raising=False)
    status = DependencyHealthService(lambda *_: False, lambda *_: False).get_security_status()
    assert status["enforce_validation"] is True


def test_health_service_exposes_orchestrator_mode_and_preserves_execution_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc = DependencyHealthService(lambda *_: False, lambda *_: "unavailable")
    monkeypatch.setenv("AEGIS_EXECUTION_MODE", "stdio")
    h1 = svc.get_health()
    assert h1["execution_mode"] == "simulated"
    assert h1["orchestrator_mode"] == "stdio"

    monkeypatch.setenv("AEGIS_EXECUTION_MODE", "trueforge")
    h2 = svc.get_health()
    assert h2["execution_mode"] == "simulated"
    assert h2["orchestrator_mode"] == "trueforge"


def test_bearer_auth_middleware_rejects_invalid_and_allows_valid() -> None:
    called = False

    async def dummy_app(scope, receive, send):
        nonlocal called
        called = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = BearerAuthMiddleware(dummy_app, "secret-token")

    async def _run(auth_header: bytes | None):
        sent = []
        headers = [(b"authorization", auth_header)] if auth_header is not None else []
        scope = {"type": "http", "path": "/sse", "headers": headers}

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(msg):
            sent.append(msg)

        await mw(scope, receive, send)
        return sent

    unauth = asyncio.run(_run(None))
    assert unauth[0]["status"] == 401
    assert called is False

    authed = asyncio.run(_run(b"Bearer secret-token"))
    assert authed[0]["status"] == 200
    assert called is True
