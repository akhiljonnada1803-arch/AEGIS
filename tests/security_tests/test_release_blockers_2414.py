from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import pytest

import apply_fix_server
import incident_intel_server
from gateway.app import GatewayController, LedgerRecoveryError, create_app
from gateway.services.trueforge_adapter import (
    TrueForgeAdapter,
    TrueForgeAdapterError,
    TrueForgePausedProposal,
)
from security.key_manager import KeyManagementError, validate_production_encryption_preflight
from security.operator_auth import OperatorAuth
from state import (
    issue_approval_token,
    resolve_production_mode,
)
from storage.approval_store import SQLiteApprovalStore


def _setup_isolated_fix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    inc_dir = tmp_path / "incidents" / "pool_case"
    inc_dir.mkdir(parents=True, exist_ok=True)
    (inc_dir / "alert.json").write_text(
        json.dumps(
            {
                "incident_id": "IR-2414-1",
                "service": "registration-api",
                "severity": "P1",
                "triggered_at": "2026-11-20T09:02:00Z",
                "metric": "error_rate_pct",
                "value": 21.3,
                "threshold": 1.0,
            }
        ),
        encoding="utf-8",
    )
    (inc_dir / "app.log").write_text(
        "2026-11-20T08:59:05Z [ERROR] HikariPool-1 - Connection is not available (connection pool exhausted)\n",
        encoding="utf-8",
    )
    (inc_dir / "metrics.csv").write_text(
        "timestamp,metric,value\n2026-11-20T09:00:00Z,error_rate_pct,21.3\n",
        encoding="utf-8",
    )
    (inc_dir / "deploys.json").write_text(
        json.dumps(
            [
                {
                    "event_id": "CFG-204",
                    "event_type": "config_change",
                    "service": "registration-api",
                    "environment": "production",
                    "timestamp": "2026-11-20T08:58:00Z",
                    "changes": {"db.pool.max_connections": {"old": 50, "new": 10}},
                }
            ]
        ),
        encoding="utf-8",
    )

    val_path = tmp_path / "validations.jsonl"
    fixes_path = tmp_path / "applied_fixes.jsonl"
    appr_db = tmp_path / "consumed_approvals.db"

    monkeypatch.setenv("VALIDATIONS_PATH", str(val_path))
    monkeypatch.setenv("APPLIED_FIXES_PATH", str(fixes_path))
    monkeypatch.setenv("APPROVAL_STORE_PATH", str(appr_db))
    monkeypatch.setenv("APPROVAL_SIGNING_SECRET", "test-phase-2414-signing-secret")
    monkeypatch.setenv("ENFORCE_VALIDATION", "1")
    monkeypatch.setenv("ENFORCE_APPROVAL", "1")
    monkeypatch.delenv("PRODUCTION_MODE", raising=False)
    monkeypatch.delenv("AEGIS_ENV", raising=False)
    monkeypatch.delenv("ALLOW_UNENFORCED_DEV", raising=False)

    import evidence_mcp_server

    monkeypatch.setattr(evidence_mcp_server, "DATA_DIR", tmp_path / "incidents")

    vres = incident_intel_server.validate_proposal(
        incident_id="IR-2414-1",
        action="revert_config",
        target="registration-api",
        change_id="CFG-204",
        proposal_id="PROP-IR-2414-1",
    )
    assert vres["status"] == "passed"
    tok = issue_approval_token(
        incident_id="IR-2414-1",
        proposal_id="PROP-IR-2414-1",
        action="revert_config",
        target_service="registration-api",
        change_id="CFG-204",
        approval_id="APR-IR-2414-1",
        action_payload_hash=vres["action_payload_hash"],
    )
    return {
        "val_path": val_path,
        "fixes_path": fixes_path,
        "state_path": fixes_path.with_suffix(".state.json"),
        "appr_db": appr_db,
        "tok": tok,
        "hash": vres["action_payload_hash"],
    }


def test_p0_state_transition_failure_does_not_report_success_or_allow_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _setup_isolated_fix(tmp_path, monkeypatch)
    with mock.patch("outcome_model.record_synthetic_state_transition", side_effect=OSError("disk full")):
        res = apply_fix_server.apply_fix(
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            reason="Test state transition failure",
            incident_id="IR-2414-1",
            proposal_id="PROP-IR-2414-1",
            approval_token=ctx["tok"],
            environment="production",
            config_key="db.pool.max_connections",
            expected_current_value=10,
            proposed_value=50,
            action_payload_hash=ctx["hash"],
        )
    assert res["status"] == "rejected"
    assert res.get("state_transition_failed") is True
    assert res.get("reconciliation_required") is True
    assert res.get("operation_id")
    assert ctx["fixes_path"].exists()
    assert not ctx["state_path"].exists()

    # Consumed approval cannot be replayed
    replay = apply_fix_server.apply_fix(
        action="revert_config",
        target="registration-api",
        change_id="CFG-204",
        reason="Retry after state failure",
        incident_id="IR-2414-1",
        proposal_id="PROP-IR-2414-1",
        approval_token=ctx["tok"],
        environment="production",
        config_key="db.pool.max_connections",
        expected_current_value=10,
        proposed_value=50,
        action_payload_hash=ctx["hash"],
    )
    assert replay["status"] == "rejected"
    assert "replay" in replay["reason"].lower() or "already" in replay["reason"].lower()


def test_p0_ledger_append_failure_leaves_state_untouched_and_approval_consumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _setup_isolated_fix(tmp_path, monkeypatch)
    with mock.patch("apply_fix_server.append_jsonl_record", side_effect=RuntimeError("encryption failed")):
        res = apply_fix_server.apply_fix(
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            reason="Test ledger append failure",
            incident_id="IR-2414-1",
            proposal_id="PROP-IR-2414-1",
            approval_token=ctx["tok"],
            environment="production",
            config_key="db.pool.max_connections",
            expected_current_value=10,
            proposed_value=50,
            action_payload_hash=ctx["hash"],
        )
    assert res["status"] == "rejected"
    assert "persistence failed closed" in res["reason"].lower()
    assert not ctx["fixes_path"].exists()
    assert not ctx["state_path"].exists()
    # Approval remains consumed (no unsafe rollback)
    ok_again, _ = SQLiteApprovalStore(ctx["appr_db"]).consume_approval(
        approval_id="APR-IR-2414-1", proposal_id="PROP-IR-2414-1", incident_id="IR-2414-1"
    )
    assert ok_again is False


def test_p1_production_mode_contradictory_and_invalid_flags_fail_closed(tmp_path: Path) -> None:
    is_prod, err = resolve_production_mode({"PRODUCTION_MODE": "1", "AEGIS_ENV": "development"})
    assert is_prod is True and err is not None

    is_prod2, err2 = resolve_production_mode({"PRODUCTION_MODE": "0", "AEGIS_ENV": "production"})
    assert is_prod2 is True and err2 is not None

    is_prod3, err3 = resolve_production_mode({"PRODUCTION_MODE": "maybe"})
    assert is_prod3 is True and err3 is not None

    is_prod4, err4 = resolve_production_mode({"PRODUCTION_MODE": "0", "AEGIS_ENV": "development"})
    assert is_prod4 is False and err4 is None

    e_val, e_appr, pol_err = apply_fix_server.resolve_enforcement_policy(
        {"PRODUCTION_MODE": "1", "AEGIS_ENV": "development", "ALLOW_UNENFORCED_DEV": "1", "ENFORCE_APPROVAL": "0"}
    )
    assert e_val is True and e_appr is True and pol_err is not None

    with pytest.raises(KeyManagementError):
        validate_production_encryption_preflight({"PRODUCTION_MODE": "1", "AEGIS_ENV": "development"})

    with mock.patch.dict(os.environ, {"PRODUCTION_MODE": "1", "AEGIS_ENV": "development"}, clear=False):
        with pytest.raises(RuntimeError):
            OperatorAuth(db_path=str(tmp_path / "auth.db"), username="", password="")

    with mock.patch.dict(os.environ, {"PRODUCTION_MODE": "1"}, clear=False):
        os.environ.pop("AEGIS_ENV", None)
        mgr = OperatorAuth(db_path=str(tmp_path / "auth2.db"), username="", password="")
        assert mgr.secure_cookie is True


def test_p1_trueforge_adapter_timeout_and_cancellation_never_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTIONS_MCP_TOKEN", "test-actions-token-2414")
    monkeypatch.setenv("AEGIS_ACTIONS_MCP_TIMEOUT_S", "1.0")
    adapter = TrueForgeAdapter(
        base_url="http://localhost:8790",
        actions_mcp_url="http://127.0.0.1:8792/sse",
    )
    paused = TrueForgePausedProposal(
        session_id="s1",
        turn_id="t1",
        agent_id="a1",
        tool_call_id="tc1",
        thread_id="main",
        tool_name="apply_fix",
        proposal_id="PROP-IR-2414-1",
        incident_id="IR-2414-1",
        action="revert_config",
        target="registration-api",
        change_id="CFG-204",
        reason="Timeout test",
    )

    calls = 0

    async def _slow_wait_for(coro: Any, timeout: float) -> Any:
        nonlocal calls
        calls += 1
        coro.close()
        raise asyncio.TimeoutError()

    with mock.patch("gateway.services.trueforge_adapter.asyncio.wait_for", side_effect=_slow_wait_for):
        with pytest.raises(TrueForgeAdapterError, match="before tool invocation"):
            adapter.execute_approved_fix_via_mcp(paused, "tok.sig")
    assert calls == 1

    # Cancelled during execution must fail closed and never retry
    async def _cancel_wait_for(coro: Any, timeout: float) -> Any:
        coro.close()
        raise asyncio.CancelledError()

    with mock.patch("gateway.services.trueforge_adapter.asyncio.wait_for", side_effect=_cancel_wait_for):
        with pytest.raises(TrueForgeAdapterError, match="was cancelled"):
            adapter.execute_approved_fix_via_mcp(paused, "tok.sig")


def test_p1_gateway_module_import_has_no_startup_side_effects_and_create_app_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    # Subprocess with encrypted applied_fixes.jsonl in CWD and NO AEGIS_DATA_ENCRYPTION_KEY:
    # importing gateway.app must succeed, while create_app() must fail closed!
    code = (
        "import sys; sys.path.insert(0, r'" + str(repo_root) + "'); "
        "import gateway.app as g; "
        "assert g.app._app is None; "
        "print('IMPORT_OK')"
    )
    env = {k: v for k, v in os.environ.items() if k != "AEGIS_DATA_ENCRYPTION_KEY"}
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr
    assert "IMPORT_OK" in proc.stdout

    # Explicit create_app() in production without key fails closed
    monkeypatch.setenv("PRODUCTION_MODE", "1")
    monkeypatch.delenv("AEGIS_DATA_ENCRYPTION_KEY", raising=False)
    with pytest.raises(KeyManagementError):
        create_app()

    # Tampered encrypted applied_fixes.jsonl fails closed on GatewayController startup reconciliation
    from storage.gateway_store import SQLiteGatewayStore

    monkeypatch.delenv("PRODUCTION_MODE", raising=False)
    monkeypatch.setenv("AEGIS_ENV", "development")
    monkeypatch.setenv("AEGIS_STRICT_ENCRYPTED_READ", "1")
    gw_db_path = tmp_path / "gw.db"
    SQLiteGatewayStore(gw_db_path).save_incident(
        incident_id="IR-2414-RECON",
        scenario="db_conn_leak",
        status="AWAITING_HUMAN_APPROVAL",
        alert_json=json.dumps(
            {
                "incident_id": "IR-2414-RECON",
                "alert_name": "a",
                "service": "registration-api",
                "severity": "P1",
                "triggered_at": "2026-11-20T09:02:00Z",
                "metric": "error_rate_pct",
                "value": 21.3,
                "threshold": 1.0,
                "description": "d",
            }
        ),
        proposal_json=None,
        execution_json=None,
        verification_json=None,
        reconciliation_required=False,
        created_at="2026-12-06T16:00:00Z",
        updated_at="2026-12-06T16:00:00Z",
    )
    monkeypatch.setenv("GATEWAY_DB_PATH", str(gw_db_path))
    bad_fixes = tmp_path / "applied_fixes.jsonl"
    bad_fixes.write_text('{"v":2,"alg":"AES-256-GCM","key_id":"aegis-kek-v1","aad":"applied_fixes","nonce":"AA==","wrapped_dek":"AA==","ciphertext":"AA=="}\n', encoding="utf-8")
    monkeypatch.setenv("APPLIED_FIXES_PATH", str(bad_fixes))
    with pytest.raises(LedgerRecoveryError):
        GatewayController()
