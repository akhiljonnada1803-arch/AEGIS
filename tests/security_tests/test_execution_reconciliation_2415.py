from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import pytest
from fastapi.testclient import TestClient

import apply_fix_server
import incident_intel_server
import outcome_model
from gateway.app import GatewayController, create_app
from gateway.services.trueforge_adapter import (
    TrueForgeAdapter,
    TrueForgeAdapterError,
    TrueForgePausedProposal,
    TrueForgeVerificationResult,
    VerificationOutcome,
)
from security.key_manager import KeyManagementError, validate_production_encryption_preflight
from security.operator_auth import OperatorAuth
from state import (
    ApprovalDecision,
    issue_approval_token,
    resolve_production_mode,
)
from storage.approval_store import SQLiteApprovalStore
from storage.encrypted_records import encryption_at_rest_enabled


def _seed_isolated_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, inc_id: str = "IR-2415-1") -> Dict[str, Any]:
    inc_dir = tmp_path / "incidents" / "pool_2415"
    inc_dir.mkdir(parents=True, exist_ok=True)
    (inc_dir / "alert.json").write_text(
        json.dumps(
            {
                "incident_id": inc_id,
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
    (inc_dir / "outcomes.json").write_text(
        json.dumps(
            {
                "service": "registration-api",
                "metric": "error_rate_pct",
                "threshold": 2.0,
                "outcomes": [
                    {
                        "action": "revert_config",
                        "change_id": "CFG-204",
                        "post_fix_value": 0.35,
                        "verdict": "recovered",
                        "reasoning": "Recovered",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    import evidence_mcp_server

    monkeypatch.setattr(evidence_mcp_server, "DATA_DIR", tmp_path / "incidents")
    monkeypatch.setenv("APPROVAL_SIGNING_SECRET", "phase-2415-signing-secret")
    monkeypatch.setenv("ENFORCE_VALIDATION", "1")
    monkeypatch.setenv("ENFORCE_APPROVAL", "1")
    monkeypatch.setenv("AEGIS_OPERATOR_USERNAME", "op2415")
    monkeypatch.setenv("AEGIS_OPERATOR_PASSWORD", "phase-2415-strong-password")

    prop_id = f"PROP-{inc_id}-1"
    apr_id = f"APR-{inc_id}-{prop_id}"
    vres = incident_intel_server.validate_proposal(
        incident_id=inc_id,
        action="revert_config",
        target="registration-api",
        change_id="CFG-204",
        proposal_id=prop_id,
    )
    assert vres["status"] == "passed"
    tok = issue_approval_token(
        incident_id=inc_id,
        proposal_id=prop_id,
        action="revert_config",
        target_service="registration-api",
        change_id="CFG-204",
        approval_id=apr_id,
        action_payload_hash=vres["action_payload_hash"],
    )
    return {
        "inc_id": inc_id,
        "prop_id": prop_id,
        "apr_id": apr_id,
        "tok": tok,
        "hash": vres["action_payload_hash"],
        "fixes_path": Path(os.environ["APPLIED_FIXES_PATH"]),
        "state_path": Path(os.environ["APPLIED_FIXES_PATH"]).with_suffix(".state.json"),
        "appr_db": Path(os.environ["APPROVAL_STORE_PATH"]),
    }


def test_isolation_uses_tmp_paths_independent_of_repo_root() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    for env_key in ("VALIDATIONS_PATH", "APPLIED_FIXES_PATH", "APPROVAL_STORE_PATH", "GATEWAY_DB_PATH"):
        p = Path(os.environ[env_key]).resolve()
        assert repo_root not in p.parents, f"{env_key} should be isolated from repo root: {p}"


def test_partial_execution_4a_4b_4c_4d_recovery_and_idempotency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 4A: Ledger append succeeds, state transition fails -> no false success, approval consumed, retry blocked
    ctx = _seed_isolated_case(tmp_path, monkeypatch, inc_id="IR-2415-4A")
    with mock.patch("outcome_model.record_synthetic_state_transition", side_effect=OSError("io error")):
        res_4a = apply_fix_server.apply_fix(
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            incident_id=ctx["inc_id"],
            proposal_id=ctx["prop_id"],
            approval_token=ctx["tok"],
            environment="production",
            config_key="db.pool.max_connections",
            expected_current_value=10,
            proposed_value=50,
            action_payload_hash=ctx["hash"],
        )
    assert res_4a["status"] == "rejected"
    assert res_4a["state_transition_failed"] is True
    assert res_4a["reconciliation_required"] is True
    assert res_4a["operation_id"]
    assert not ctx["state_path"].exists()
    # 4D: Duplicate submission after partial/uncertain outcome is rejected
    dup_4a = apply_fix_server.apply_fix(
        action="revert_config",
        target="registration-api",
        change_id="CFG-204",
        incident_id=ctx["inc_id"],
        proposal_id=ctx["prop_id"],
        approval_token=ctx["tok"],
        environment="production",
        config_key="db.pool.max_connections",
        expected_current_value=10,
        proposed_value=50,
        action_payload_hash=ctx["hash"],
    )
    assert dup_4a["status"] == "rejected"

    # 4B & 4C: Resource-state transition succeeds, Gateway persistence fails/crashes -> restart recovers & reconciles idempotently
    ctx_b = _seed_isolated_case(tmp_path, monkeypatch, inc_id="IR-2415-4B")
    monkeypatch.setenv("AEGIS_EXECUTION_MODE", "trueforge")
    monkeypatch.setenv("AEGIS_ENV", "development")

    def _mk_paused(alert_dict: Dict[str, Any]) -> TrueForgePausedProposal:
        inc_run = alert_dict["incident_id"]
        return TrueForgePausedProposal(
            session_id="sess-4b",
            turn_id="turn-4b",
            agent_id="agent-4b",
            tool_call_id="tc-4b",
            thread_id="main",
            tool_name="apply_fix",
            proposal_id=f"PROP-{inc_run}-1",
            incident_id=inc_run,
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            reason="Test 4B/4C",
        )

    with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused):
        app1 = create_app()
        c1 = TestClient(app1)
        lr = c1.post("/api/auth/login", json={"username": "op2415", "password": "phase-2415-strong-password"})
        assert lr.status_code == 200
        csrf = {"X-CSRF-Token": c1.cookies.get("aegis_csrf")}
        # Trigger creates incident with paused proposal
        with mock.patch("gateway.app._resolve_scenario_dir", return_value=tmp_path / "incidents" / "pool_2415"):
            trig = c1.post("/api/incidents/trigger", json={"scenario": "pool_2415"}, headers=csrf)
            assert trig.status_code == 200
        run_id = trig.json()["id"]
        prop_id = trig.json()["proposal"]["proposal_id"]
        apr_id = trig.json()["approval"]["approval_id"]

    # Validate & execute apply_fix directly (simulating MCP completing while Gateway crashed before persisting execution)
    incident_intel_server.validate_proposal(
        incident_id=run_id,
        action="revert_config",
        target="registration-api",
        change_id="CFG-204",
        proposal_id=prop_id,
    )
    tok_b = issue_approval_token(
        incident_id=run_id,
        proposal_id=prop_id,
        action="revert_config",
        target_service="registration-api",
        change_id="CFG-204",
        approval_id=apr_id,
    )
    res_b = apply_fix_server.apply_fix(
        action="revert_config",
        target="registration-api",
        change_id="CFG-204",
        incident_id=run_id,
        proposal_id=prop_id,
        approval_token=tok_b,
    )
    assert res_b["status"] == "simulated_applied"
    op_id = res_b["operation_id"]

    # Restart Gateway: _reconcile_on_startup recovers operation_id and escalates with reconciliation_required=True
    monkeypatch.setenv("AEGIS_OPERATOR_PASSWORD", "phase-2415-strong-password")
    app2 = create_app()
    detail2 = app2.state.controller.get_incident_detail(run_id)
    assert detail2["raw_status"] == "ESCALATED"
    assert detail2["execution"]["operation_id"] == op_id

    # Reconcile is safe, verifies recovery, and is idempotent on repeat
    c2 = TestClient(app2)
    lr2 = c2.post("/api/auth/login", json={"username": "op2415", "password": "phase-2415-strong-password"})
    assert lr2.status_code == 200
    csrf2 = {"X-CSRF-Token": c2.cookies.get("aegis_csrf")}
    with mock.patch.object(
        TrueForgeAdapter,
        "run_verification_followup_turn",
        return_value=TrueForgeVerificationResult(
            outcome=VerificationOutcome.VERIFIED_RECOVERED,
            turn_id="v-turn-1",
            turn_status="done",
            verdict="recovered",
            metric_checked="error_rate_pct",
            post_fix_value=0.35,
            threshold=2.0,
            reasoning="Recovered",
        ),
    ):
        r1 = c2.post(f"/api/incidents/{run_id}/reconcile", headers=csrf2)
        assert r1.status_code == 200
        assert r1.json()["reconciliation"]["outcome"] == "VERIFIED_RECOVERED"
        r2 = c2.post(f"/api/incidents/{run_id}/reconcile", headers=csrf2)
        assert r2.status_code == 200
        assert r2.json()["idempotent_replay"] is True


def test_trueforge_adapter_timeout_and_cancellation_stages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACTIONS_MCP_TOKEN", "tok-2415")
    monkeypatch.setenv("AEGIS_ACTIONS_MCP_TIMEOUT_S", "1.0")
    adapter = TrueForgeAdapter(base_url="http://localhost:8790", actions_mcp_url="http://127.0.0.1:8792/sse")
    paused = TrueForgePausedProposal(
        session_id="s1",
        turn_id="t1",
        agent_id="a1",
        tool_call_id="tc1",
        thread_id="main",
        tool_name="apply_fix",
        proposal_id="PROP-IR-2415-TO",
        incident_id="IR-2415-TO",
        action="revert_config",
        target="registration-api",
        change_id="CFG-204",
        reason="Timeout stage test",
    )

    class _FakeSession:
        def __init__(self, exc_to_raise: BaseException) -> None:
            self.exc_to_raise = exc_to_raise

        async def __aenter__(self) -> "_FakeSession":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def initialize(self) -> None:
            return None

        async def call_tool(self, name: str, args: Dict[str, Any]) -> Any:
            raise self.exc_to_raise

    class _FakeSSE:
        def __init__(self, exc_to_raise: BaseException) -> None:
            self.exc_to_raise = exc_to_raise

        async def __aenter__(self) -> tuple[None, None]:
            return None, None

        async def __aexit__(self, *args: Any) -> None:
            return None

    # Timeout during call_tool -> uncertain outcome
    with mock.patch("mcp.client.sse.sse_client", return_value=_FakeSSE(asyncio.TimeoutError())), mock.patch(
        "mcp.ClientSession", return_value=_FakeSession(asyncio.TimeoutError())
    ):
        with pytest.raises(TrueForgeAdapterError, match="outcome is uncertain and requires reconciliation"):
            adapter.execute_approved_fix_via_mcp(paused, "tok.sig")

    # Cancellation during call_tool -> uncertain outcome
    with mock.patch("mcp.client.sse.sse_client", return_value=_FakeSSE(asyncio.CancelledError())), mock.patch(
        "mcp.ClientSession", return_value=_FakeSession(asyncio.CancelledError())
    ):
        with pytest.raises(TrueForgeAdapterError, match="was cancelled.*outcome is uncertain"):
            adapter.execute_approved_fix_via_mcp(paused, "tok.sig")


@pytest.mark.parametrize(
    "pm,ae,enc,expect_prod,expect_err",
    [
        ("0", "development", "0", False, False),
        ("1", "production", "1", True, False),
        ("1", "", "0", True, False),
        ("", "production", "0", True, False),
        ("1", "development", "0", True, True),
        ("0", "production", "0", True, True),
        ("invalid", "development", "0", True, True),
        ("0", "staging", "0", True, True),
    ],
)
def test_production_mode_matrix_consistency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pm: str,
    ae: str,
    enc: str,
    expect_prod: bool,
    expect_err: bool,
) -> None:
    test_kek = base64.urlsafe_b64encode(b"matrix-test-kek-32-bytes-0000001").decode("ascii")
    env: Dict[str, str] = {}
    if pm:
        env["PRODUCTION_MODE"] = pm
    if ae:
        env["AEGIS_ENV"] = ae
    if enc:
        env["AEGIS_ENCRYPT_AT_REST"] = enc

    is_prod, err = resolve_production_mode(env)
    assert is_prod is expect_prod
    assert (err is not None) is expect_err

    monkeypatch.delenv("PRODUCTION_MODE", raising=False)
    monkeypatch.delenv("AEGIS_ENV", raising=False)
    monkeypatch.delenv("AEGIS_ENCRYPT_AT_REST", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("AEGIS_DATA_ENCRYPTION_KEY", test_kek)
    monkeypatch.setenv("APPROVAL_SIGNING_SECRET", "matrix-signing-secret-2026")

    if expect_err:
        with pytest.raises(KeyManagementError):
            validate_production_encryption_preflight()
        with pytest.raises(RuntimeError):
            OperatorAuth(db_path=str(tmp_path / "auth.db"), username="", password="")
        with pytest.raises(TrueForgeAdapterError):
            TrueForgeAdapter(base_url="https://tf.internal:8790", actions_mcp_url="https://act.internal:8792/sse")
        _, _, pol_err = apply_fix_server.resolve_enforcement_policy()
        assert pol_err is not None
    else:
        validate_production_encryption_preflight()
        mgr = OperatorAuth(db_path=str(tmp_path / "auth.db"), username="", password="")
        assert mgr.secure_cookie is expect_prod
        assert encryption_at_rest_enabled() is (expect_prod or enc == "1")
        _, _, pol_err = apply_fix_server.resolve_enforcement_policy()
        assert pol_err is None
