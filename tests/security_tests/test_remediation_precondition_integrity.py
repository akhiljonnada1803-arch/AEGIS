from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict

import pytest

import apply_fix_server
import incident_intel_server
import outcome_model
from state import (
    build_canonical_action_payload,
    compute_action_payload_hash,
    issue_approval_token,
)
from storage.gateway_store import SQLiteGatewayStore


def _seed_scenario(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, current_val: Any = 12, prior_val: Any = 64, env: str = "production", service: str = "registration-api", config_key: str = "db.pool.max_connections", change_id: str = "CFG-777", incident_id: str = "IR-TEST-777") -> Dict[str, Any]:
    inc_dir = tmp_path / "incidents" / "custom_pool"
    inc_dir.mkdir(parents=True, exist_ok=True)
    (inc_dir / "alert.json").write_text(
        json.dumps(
            {
                "incident_id": incident_id,
                "service": service,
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
                    "event_id": change_id,
                    "event_type": "config_change",
                    "service": service,
                    "environment": env,
                    "timestamp": "2026-11-20T08:58:00Z",
                    "changes": {config_key: {"old": prior_val, "new": current_val}},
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
    monkeypatch.setenv("APPROVAL_SIGNING_SECRET", "test-phase-2412b-signing-secret-only")
    monkeypatch.setenv("ENFORCE_VALIDATION", "1")
    monkeypatch.setenv("ENFORCE_APPROVAL", "1")
    monkeypatch.delenv("PRODUCTION_MODE", raising=False)
    monkeypatch.delenv("ALLOW_UNENFORCED_DEV", raising=False)

    # Point both evidence_mcp_server and incident_intel_server scenario lookup to tmp_path/incidents
    import evidence_mcp_server

    monkeypatch.setattr(evidence_mcp_server, "DATA_DIR", tmp_path / "incidents")

    return {
        "inc_dir": inc_dir,
        "val_path": val_path,
        "fixes_path": fixes_path,
        "state_path": fixes_path.with_suffix(".state.json"),
        "appr_db": appr_db,
        "incident_id": incident_id,
        "service": service,
        "environment": env,
        "config_key": config_key,
        "change_id": change_id,
        "current_val": current_val,
        "prior_val": prior_val,
    }


def _validate_and_issue_token(
    env_ctx: Dict[str, Any],
    *,
    proposal_id: str = "PROP-IR-TEST-777-1",
    approval_id: str = "APR-IR-TEST-777-PROP-IR-TEST-777-1",
    ttl_seconds: int = 300,
    rollback_params: Dict[str, Any] | None = None,
) -> tuple[Dict[str, Any], str]:
    rb = rollback_params or {}
    vres = incident_intel_server.validate_proposal(
        incident_id=env_ctx["incident_id"],
        action="revert_config",
        target=env_ctx["service"],
        change_id=env_ctx["change_id"],
        proposal_id=proposal_id,
        environment=env_ctx["environment"],
        config_key=env_ctx["config_key"],
        expected_current_value=env_ctx["current_val"],
        proposed_value=env_ctx["prior_val"],
        rollback_params=rb,
    )
    assert vres["status"] == "passed", vres
    tok = issue_approval_token(
        incident_id=env_ctx["incident_id"],
        proposal_id=proposal_id,
        action="revert_config",
        target_service=env_ctx["service"],
        change_id=env_ctx["change_id"],
        approval_id=approval_id,
        ttl_seconds=ttl_seconds,
        action_payload_hash=vres["action_payload_hash"],
    )
    return vres, tok


def test_01_expected_current_value_matches_succeeds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=15, prior_val=80)
    rb = {"environment": "production", "service": "registration-api", "config_key": "db.pool.max_connections", "target_value": 15}
    vres, tok = _validate_and_issue_token(ctx, rollback_params=rb)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Revert pool reduction",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=15,
        proposed_value=80,
        rollback_params=rb,
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res["status"] == "simulated_applied"
    assert res["before_value"] == 15
    assert res["after_value"] == 80
    state = outcome_model.load_runtime_state(ctx["state_path"])
    rstate = state["incidents"][ctx["incident_id"]]["resources"]["registration-api:production"]
    assert rstate["config"]["db.pool.max_connections"] == 80
    assert ctx["change_id"] in rstate["reverted_changes"]


def test_02_expected_current_value_differs_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=15, prior_val=80)
    vres, tok = _validate_and_issue_token(ctx)
    # Simulate config drift in authoritative resource state (25 instead of 15)
    ctx["state_path"].write_text(
        json.dumps(
            {
                "incidents": {
                    ctx["incident_id"]: {
                        "services": {},
                        "operations": {},
                        "resources": {
                            "registration-api:production": {
                                "service": "registration-api",
                                "environment": "production",
                                "active_change_id": "CFG-777",
                                "config": {"db.pool.max_connections": 25},
                                "change_history": {
                                    "CFG-777": {
                                        "change_id": "CFG-777",
                                        "service": "registration-api",
                                        "environment": "production",
                                        "changes": {"db.pool.max_connections": {"old": 80, "new": 15}},
                                    }
                                },
                                "reverted_changes": [],
                            }
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Revert pool reduction",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=15,
        proposed_value=80,
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res["status"] == "rejected"
    assert "Precondition failed" in res["reason"]
    assert not ctx["fixes_path"].exists()
    state = outcome_model.load_runtime_state(ctx["state_path"])
    assert state["incidents"][ctx["incident_id"]]["resources"]["registration-api:production"]["config"]["db.pool.max_connections"] == 25
    assert len(state["incidents"][ctx["incident_id"]]["failed_preconditions"]) == 1


def test_03_wrong_service_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch)
    vres, tok = _validate_and_issue_token(ctx)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target="checkout-api",
        change_id=ctx["change_id"],
        reason="Wrong service",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res["status"] == "rejected"
    assert not ctx["fixes_path"].exists()


def test_04_wrong_environment_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, env="production")
    vres, tok = _validate_and_issue_token(ctx)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Wrong environment",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment="staging",
        config_key=ctx["config_key"],
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
    )
    assert res["status"] == "rejected"
    assert "action_payload_hash" in res["reason"]


def test_05_wrong_configuration_key_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch)
    vres, tok = _validate_and_issue_token(ctx)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Wrong key",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key="db.pool.idle_timeout_ms",
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
    )
    assert res["status"] == "rejected"
    assert "action_payload_hash" in res["reason"]


def test_06_modified_proposed_value_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=12, prior_val=64)
    vres, tok = _validate_and_issue_token(ctx)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Modified proposed value",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=999,
    )
    assert res["status"] == "rejected"
    assert "action_payload_hash" in res["reason"]


def test_07_modified_rollback_params_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=12, prior_val=64)
    rb = {"environment": "production", "config_key": "db.pool.max_connections", "target_value": 12}
    vres, tok = _validate_and_issue_token(ctx, rollback_params=rb)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Tampered rollback params",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        rollback_params={"environment": "production", "config_key": "db.pool.max_connections", "target_value": 99},
    )
    assert res["status"] == "rejected"
    assert "action_payload_hash" in res["reason"]


def test_08_changed_change_reference_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, change_id="CFG-777")
    vres, tok = _validate_and_issue_token(ctx)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id="CFG-999",
        reason="Wrong change_id",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
    )
    assert res["status"] == "rejected"


def test_09_concurrent_execution_single_winner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch)
    vres, tok = _validate_and_issue_token(ctx)
    results: list[Dict[str, Any]] = []
    barrier = threading.Barrier(4)

    def _worker() -> None:
        barrier.wait()
        out = apply_fix_server.apply_fix(
            action="revert_config",
            target=ctx["service"],
            change_id=ctx["change_id"],
            reason="Concurrent test",
            incident_id=ctx["incident_id"],
            proposal_id="PROP-IR-TEST-777-1",
            approval_token=tok,
            environment=ctx["environment"],
            config_key=ctx["config_key"],
            expected_current_value=ctx["current_val"],
            proposed_value=ctx["prior_val"],
            action_payload_hash=vres["action_payload_hash"],
        )
        results.append(out)

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    applied = [r for r in results if r.get("status") == "simulated_applied"]
    rejected = [r for r in results if r.get("status") == "rejected"]
    assert len(applied) == 1
    assert len(rejected) == 3


def test_10_replay_after_successful_consumption_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch)
    vres, tok = _validate_and_issue_token(ctx)
    kwargs = dict(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="First execution",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
        action_payload_hash=vres["action_payload_hash"],
    )
    first = apply_fix_server.apply_fix(**kwargs)
    second = apply_fix_server.apply_fix(**kwargs)
    assert first["status"] == "simulated_applied"
    assert second["status"] == "rejected"


def test_11_expired_validation_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch)
    vres, tok = _validate_and_issue_token(ctx)
    # Rewrite validations.jsonl entry with an old timestamp (>600s ago)
    lines = ctx["val_path"].read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[-1])
    rec["timestamp"] = time.time() - 700
    rec["utc_time"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(rec["timestamp"]))
    ctx["val_path"].write_text(json.dumps(rec) + "\n", encoding="utf-8")

    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Stale validation",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res["status"] == "rejected"
    assert "stale" in res["reason"].lower()


def test_12_expired_approval_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch)
    vres, tok = _validate_and_issue_token(ctx, ttl_seconds=-10)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Expired approval",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res["status"] == "rejected"
    assert "expired" in res["reason"].lower()


def test_13_failed_validation_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch)
    vres = incident_intel_server.validate_proposal(
        incident_id=ctx["incident_id"],
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        proposal_id="PROP-IR-TEST-777-1",
        environment="staging",  # mismatches deploys.json production
        config_key=ctx["config_key"],
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
    )
    assert vres["status"] == "failed"
    tok = issue_approval_token(
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        action="revert_config",
        target_service=ctx["service"],
        change_id=ctx["change_id"],
        approval_id="APR-IR-TEST-777-PROP-IR-TEST-777-1",
        action_payload_hash=vres["action_payload_hash"],
    )
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Failed validation",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment="staging",
        config_key=ctx["config_key"],
        expected_current_value=ctx["current_val"],
        proposed_value=ctx["prior_val"],
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res["status"] == "rejected"
    assert "failed" in res["reason"].lower()


def test_14_persisted_state_after_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=12, prior_val=64)
    vres, tok = _validate_and_issue_token(ctx)
    res = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Persist across restart",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res["status"] == "simulated_applied"

    # Simulate process restart: fresh load of runtime state + Gateway store
    reloaded = outcome_model.load_runtime_state(ctx["state_path"])
    rstate = reloaded["incidents"][ctx["incident_id"]]["resources"]["registration-api:production"]
    assert rstate["config"]["db.pool.max_connections"] == 64
    assert rstate["active_change_id"] == "REVERTED:CFG-777"

    # Also verify SQLiteGatewayStore persists RemediationProposal payload fields across restart
    gw_db = tmp_path / "gateway_state.db"
    store1 = SQLiteGatewayStore(gw_db)
    store1.save_incident_and_approval(
        incident_kwargs={
            "incident_id": ctx["incident_id"],
            "scenario": "custom_pool",
            "status": "AWAITING_HUMAN_APPROVAL",
            "alert_json": "{}",
            "proposal_json": json.dumps(
                {
                    "action_id": "PROP-IR-TEST-777-1",
                    "action": "revert_config",
                    "target": ctx["service"],
                    "change_id": ctx["change_id"],
                    "description": "d",
                    "reason": "r",
                    "risk": "medium",
                    "environment": ctx["environment"],
                    "config_key": ctx["config_key"],
                    "expected_current_value": 12,
                    "proposed_value": 64,
                    "action_payload_hash": vres["action_payload_hash"],
                }
            ),
            "created_at": "2026-12-06T16:00:00Z",
            "updated_at": "2026-12-06T16:00:00Z",
            "execution_json": None,
            "verification_json": None,
            "reconciliation_required": False,
        },
        approval={
            "approval_id": "APR-IR-TEST-777-PROP-IR-TEST-777-1",
            "incident_id": ctx["incident_id"],
            "proposal_id": "PROP-IR-TEST-777-1",
            "action": "revert_config",
            "target": ctx["service"],
            "change_id": ctx["change_id"],
            "risk": "medium",
            "blast_radius": [],
            "status": "pending",
            "execution_mode": "trueforge",
            "created_at": "2026-12-06T16:00:00Z",
        },
    )
    store2 = SQLiteGatewayStore(gw_db)
    rows = store2.load_all_incidents()
    loaded_prop = json.loads(rows[0]["proposal_json"])
    assert loaded_prop["action_payload_hash"] == vres["action_payload_hash"]
    assert loaded_prop["expected_current_value"] == 12
    assert loaded_prop["proposed_value"] == 64


def test_15_type_sensitive_payload_and_precondition_rejects_str_and_bool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=1, prior_val=64)
    vres, tok = _validate_and_issue_token(ctx)
    # String "1" instead of int 1
    res_str = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Type tamper str",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value="1",
        proposed_value=64,
    )
    assert res_str["status"] == "rejected"
    assert "action_payload_hash" in res_str["reason"]

    # Bool True instead of int 1
    res_bool = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Type tamper bool",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=True,
        proposed_value=64,
    )
    assert res_bool["status"] == "rejected"
    assert "action_payload_hash" in res_bool["reason"]

    # Direct precondition check also rejects True vs 1
    ok, reason, _ = outcome_model.check_revert_config_preconditions(
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        target=ctx["service"],
        service=ctx["service"],
        change_id=ctx["change_id"],
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=True,
        proposed_value=64,
        state_path=ctx["state_path"],
        incidents_dir=tmp_path / "incidents",
    )
    assert not ok
    assert "Precondition failed" in reason


def test_16_payload_tampering_action_additional_and_missing_fields_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=12, prior_val=64)
    rb = {"environment": "production", "config_key": "db.pool.max_connections", "target_value": 12}
    vres, tok = _validate_and_issue_token(ctx, rollback_params=rb)

    # 1. Tampered action name
    res_act = apply_fix_server.apply_fix(
        action="restart_service",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Action tamper",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        rollback_params=rb,
    )
    assert res_act["status"] == "rejected"

    # 2. Additional field in rollback_params
    res_extra = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Extra field tamper",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        rollback_params={**rb, "extra_override": True},
    )
    assert res_extra["status"] == "rejected"
    assert "action_payload_hash" in res_extra["reason"]

    # 3. Missing payload fields when token is payload-bound
    res_missing = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Missing fields",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
    )
    assert res_missing["status"] == "rejected"
    assert "action_payload_hash" in res_missing["reason"]


def test_17_concurrent_distinct_proposals_same_initial_resource_only_one_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=12, prior_val=64)
    _, tok1 = _validate_and_issue_token(
        ctx, proposal_id="PROP-IR-TEST-777-A", approval_id="APR-IR-TEST-777-A"
    )
    _, tok2 = _validate_and_issue_token(
        ctx, proposal_id="PROP-IR-TEST-777-B", approval_id="APR-IR-TEST-777-B"
    )

    results: list[Dict[str, Any]] = []
    barrier = threading.Barrier(2)

    def _run(prop_id: str, tok: str) -> None:
        barrier.wait()
        out = apply_fix_server.apply_fix(
            action="revert_config",
            target=ctx["service"],
            change_id=ctx["change_id"],
            reason="Concurrent distinct proposals",
            incident_id=ctx["incident_id"],
            proposal_id=prop_id,
            approval_token=tok,
            environment=ctx["environment"],
            config_key=ctx["config_key"],
            expected_current_value=12,
            proposed_value=64,
        )
        results.append(out)

    t1 = threading.Thread(target=_run, args=("PROP-IR-TEST-777-A", tok1))
    t2 = threading.Thread(target=_run, args=("PROP-IR-TEST-777-B", tok2))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    applied = [r for r in results if r.get("status") == "simulated_applied"]
    rejected = [r for r in results if r.get("status") == "rejected"]
    assert len(applied) == 1
    assert len(rejected) == 1
    assert "already reverted" in rejected[0]["reason"].lower() or "precondition" in rejected[0]["reason"].lower()


def test_18_restart_between_validation_and_execution_and_after_consumption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=12, prior_val=64)
    vres, tok = _validate_and_issue_token(ctx)

    # Simulate process restart between validation and execution: clear in-memory caches if any, re-read disk
    state_before = outcome_model.load_runtime_state(ctx["state_path"])
    assert state_before == {"incidents": {}}

    res1 = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Post-restart execution",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res1["status"] == "simulated_applied"

    # Simulate restart after approval consumption: replay must still be rejected via consumed_approvals.db
    res2 = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Replay after restart",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        action_payload_hash=vres["action_payload_hash"],
    )
    assert res2["status"] == "rejected"


def test_19_restart_after_failed_precondition_cannot_retry_same_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=12, prior_val=64)
    vres, tok = _validate_and_issue_token(ctx)
    # Induce drift to 99 so precondition fails
    ctx["state_path"].write_text(
        json.dumps(
            {
                "incidents": {
                    ctx["incident_id"]: {
                        "services": {},
                        "operations": {},
                        "resources": {
                            "registration-api:production": {
                                "service": "registration-api",
                                "environment": "production",
                                "active_change_id": "CFG-777",
                                "config": {"db.pool.max_connections": 99},
                                "change_history": {
                                    "CFG-777": {
                                        "change_id": "CFG-777",
                                        "service": "registration-api",
                                        "environment": "production",
                                        "changes": {"db.pool.max_connections": {"old": 64, "new": 12}},
                                    }
                                },
                                "reverted_changes": [],
                            }
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    fail1 = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Drift failure",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        action_payload_hash=vres["action_payload_hash"],
    )
    assert fail1["status"] == "rejected"
    assert "Precondition failed" in fail1["reason"]

    # Even if drift were later corrected, retrying with the SAME consumed approval must be rejected
    retry = apply_fix_server.apply_fix(
        action="revert_config",
        target=ctx["service"],
        change_id=ctx["change_id"],
        reason="Retry same approval",
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        approval_token=tok,
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        action_payload_hash=vres["action_payload_hash"],
    )
    assert retry["status"] == "rejected"
    assert "already consumed" in retry["reason"].lower() or "replay" in retry["reason"].lower()


def test_20_missing_and_malformed_authoritative_state_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _seed_scenario(tmp_path, monkeypatch, current_val=12, prior_val=64)
    # 1. Malformed runtime state JSON + missing deploys.json
    ctx["state_path"].write_text("{corrupt json", encoding="utf-8")
    (ctx["inc_dir"] / "deploys.json").unlink()

    ok, reason, _ = outcome_model.check_revert_config_preconditions(
        incident_id=ctx["incident_id"],
        proposal_id="PROP-IR-TEST-777-1",
        target=ctx["service"],
        service=ctx["service"],
        change_id=ctx["change_id"],
        environment=ctx["environment"],
        config_key=ctx["config_key"],
        expected_current_value=12,
        proposed_value=64,
        state_path=ctx["state_path"],
        incidents_dir=tmp_path / "incidents",
    )
    assert not ok
    assert "authoritative simulated resource state unavailable" in reason.lower()
