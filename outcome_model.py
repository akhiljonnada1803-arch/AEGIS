"""
outcome_model.py — Shared Post-Remediation Outcome & Stateful Synthetic Simulation Engine.

Evaluates post-fix telemetry and verification verdicts against runtime state transitions
recorded by apply_fix alongside scenario baseline models (data/incidents/<scenario>/outcomes.json).
Used jointly by apply_fix_server.py, evidence_mcp_server.py, agents/verifier.py, and incident_intel_server.py.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

_IDENTITY_REJECT_MSG = (
    "Verification rejected: applied operation is not bound to this incident "
    "or lacks complete execution identity."
)


def _norm_str(val: Any) -> str:
    return val.strip() if isinstance(val, str) else ""


def validate_execution_identity(
    record: Any,
    *,
    expected_incident_id: str,
    expected_operation_id: str = "",
    expected_execution_id: str = "",
    expected_proposal_id: str = "",
    expected_service: str = "",
    expected_target: str = "",
) -> Tuple[bool, str]:
    """Validate complete non-empty execution identity without leaking foreign record fields."""
    if not isinstance(record, dict):
        return False, _IDENTITY_REJECT_MSG

    rec_inc = _norm_str(record.get("incident_id"))
    rec_prop = _norm_str(record.get("proposal_id"))
    rec_svc = _norm_str(record.get("service"))
    rec_tgt = _norm_str(record.get("target"))
    rec_exec = _norm_str(record.get("execution_id"))

    if not (rec_inc and rec_prop and rec_svc and rec_tgt and rec_exec):
        return False, _IDENTITY_REJECT_MSG
    if rec_svc != rec_tgt:
        return False, _IDENTITY_REJECT_MSG

    if "operation_id" in record:
        rec_op = _norm_str(record.get("operation_id"))
        if not rec_op or rec_op != rec_exec:
            return False, _IDENTITY_REJECT_MSG

    exp_inc = _norm_str(expected_incident_id)
    if not exp_inc or rec_inc != exp_inc:
        return False, _IDENTITY_REJECT_MSG

    exp_op = _norm_str(expected_operation_id)
    if exp_op and rec_exec != exp_op:
        return False, _IDENTITY_REJECT_MSG

    exp_exec = _norm_str(expected_execution_id)
    if exp_exec and rec_exec != exp_exec:
        return False, _IDENTITY_REJECT_MSG

    exp_prop = _norm_str(expected_proposal_id)
    if exp_prop and rec_prop != exp_prop:
        return False, _IDENTITY_REJECT_MSG

    exp_svc = _norm_str(expected_service)
    if exp_svc and rec_svc != exp_svc:
        return False, _IDENTITY_REJECT_MSG

    exp_tgt = _norm_str(expected_target)
    if exp_tgt and rec_tgt != exp_tgt:
        return False, _IDENTITY_REJECT_MSG

    return True, ""


def resolve_runtime_state_path(fixes_log_path: Optional[Union[str, Path]] = None) -> Path:
    """Resolve the run-scoped synthetic infrastructure state file next to APPLIED_FIXES_PATH."""
    if fixes_log_path is not None:
        return Path(fixes_log_path).with_suffix(".state.json")
    env_path = os.environ.get("APPLIED_FIXES_PATH", "").strip()
    if env_path:
        return Path(env_path).resolve().with_suffix(".state.json")
    return Path(__file__).resolve().parent / "applied_fixes.state.json"


def load_runtime_state(state_path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Load per-incident partitioned synthetic state cleanly (empty state if none exist)."""
    path = Path(state_path) if state_path else resolve_runtime_state_path()
    if not path.exists():
        return {"incidents": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            incidents = data.get("incidents")
            if not isinstance(incidents, dict):
                return {"incidents": {}}
            return {"incidents": incidents}
    except Exception:
        pass
    return {"incidents": {}}


def get_incident_operations(
    runtime_state: Dict[str, Any],
    *,
    incident_id: str,
    expected_service: str = "",
    expected_target: str = "",
    expected_proposal_id: str = "",
    expected_execution_id: str = "",
) -> List[Dict[str, Any]]:
    """Return validated operation entries belonging strictly to incident_id."""
    inc_s = _norm_str(incident_id)
    if not inc_s or not isinstance(runtime_state, dict):
        return []
    inc_bucket = runtime_state.get("incidents", {}).get(inc_s)
    if not isinstance(inc_bucket, dict):
        return []
    raw_ops = inc_bucket.get("operations")
    if not isinstance(raw_ops, dict):
        return []

    verified: List[Dict[str, Any]] = []
    for op_entry in raw_ops.values():
        ok, _ = validate_execution_identity(
            op_entry,
            expected_incident_id=inc_s,
            expected_execution_id=expected_execution_id,
            expected_proposal_id=expected_proposal_id,
            expected_service=expected_service,
            expected_target=expected_target,
        )
        if ok:
            verified.append(op_entry)
    return verified


def record_synthetic_state_transition(
    *,
    incident_id: str,
    action: str,
    target: str,
    change_id: str,
    operation_id: str,
    proposal_id: str = "",
    service: str = "",
    execution_id: str = "",
    state_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Persist a synthetic service config/deploy/restart state transition partitioned strictly per incident_id."""
    inc_s = _norm_str(incident_id)
    prop_s = _norm_str(proposal_id)
    tgt_s = _norm_str(target)
    svc_s = _norm_str(service) or tgt_s
    op_s = _norm_str(operation_id)
    exec_s = _norm_str(execution_id) or op_s

    if not (inc_s and prop_s and svc_s and tgt_s and op_s and exec_s):
        raise ValueError("Complete execution identity required to record synthetic state transition.")
    if svc_s != tgt_s or op_s != exec_s:
        raise ValueError("Inconsistent execution identity fields for synthetic state transition.")

    path = Path(state_path) if state_path else resolve_runtime_state_path()
    state = load_runtime_state(path)
    inc_bucket = state.setdefault("incidents", {}).setdefault(
        inc_s,
        {"services": {}, "operations": {}},
    )
    svc = inc_bucket.setdefault("services", {}).setdefault(
        tgt_s,
        {"reverted_changes": [], "rolled_back_deploys": [], "restarted_count": 0, "scaled_down": False},
    )
    act = (action or "").strip().lower()
    cid = (change_id or "").strip().upper()
    if act == "revert_config" and cid and cid not in svc["reverted_changes"]:
        svc["reverted_changes"].append(cid)
    elif act == "rollback_deploy" and cid and cid not in svc["rolled_back_deploys"]:
        svc["rolled_back_deploys"].append(cid)
    elif act == "restart_service":
        svc["restarted_count"] = int(svc.get("restarted_count", 0)) + 1
    elif act == "scale_down":
        svc["scaled_down"] = True

    entry = {
        "incident_id": inc_s,
        "proposal_id": prop_s,
        "service": svc_s,
        "target": tgt_s,
        "execution_id": exec_s,
        "operation_id": op_s,
        "action": act,
        "change_id": cid,
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "service_state": dict(svc),
    }
    inc_bucket.setdefault("operations", {})[exec_s] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    return entry


def evaluate_outcome(
    inc_dir: Union[str, Path],
    action: str,
    change_id: str = "",
    target: str = "",
    operation_id: str = "",
    incident_id: str = "",
    proposal_id: str = "",
    service: str = "",
    execution_id: str = "",
    runtime_state_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Evaluate post-remediation metric reading and verdict based on per-incident synthetic transitions + outcomes.json."""
    p = Path(inc_dir)
    outcomes_file = p / "outcomes.json"
    if not outcomes_file.exists():
        raise FileNotFoundError(f"Outcomes model file missing at: {outcomes_file}")

    with open(outcomes_file, "r", encoding="utf-8") as f:
        model = json.load(f)

    metric = model.get("metric", "error_rate_pct")
    threshold = float(model.get("threshold", 2.0))
    outcomes_list = model.get("outcomes", [])
    default_outcome = model.get("default_outcome", {})

    act_norm = (action or "").strip().lower()
    cid_norm = (change_id or "").strip().upper()

    runtime_state = load_runtime_state(runtime_state_path)
    inc_s = _norm_str(incident_id)
    op_key = _norm_str(execution_id) or _norm_str(operation_id)
    op_entry: Optional[Dict[str, Any]] = None
    if inc_s and op_key:
        candidate = (
            runtime_state.get("incidents", {})
            .get(inc_s, {})
            .get("operations", {})
            .get(op_key)
        )
        ok, _ = validate_execution_identity(
            candidate,
            expected_incident_id=inc_s,
            expected_operation_id=_norm_str(operation_id),
            expected_execution_id=_norm_str(execution_id),
            expected_proposal_id=_norm_str(proposal_id),
            expected_service=_norm_str(service),
            expected_target=_norm_str(target),
        )
        if ok and isinstance(candidate, dict):
            op_entry = candidate
    verification_source = "stateful_synthetic_telemetry" if op_entry else "scenario_outcome_model"

    matched_item = None

    # 1. Exact match on both action and change_id
    if cid_norm:
        for item in outcomes_list:
            item_act = item.get("action", "").strip().lower()
            item_cid = item.get("change_id", "").strip().upper()
            if item_act == act_norm and item_cid == cid_norm:
                matched_item = item
                break

    # 2. Match on action with empty change_id in outcome definition (e.g. restart_service)
    if not matched_item:
        for item in outcomes_list:
            item_act = item.get("action", "").strip().lower()
            item_cid = item.get("change_id", "").strip().upper()
            if item_act == act_norm and not item_cid:
                matched_item = item
                break

    # 3. Match on action alone if no change_id was specified
    if not matched_item and not cid_norm:
        for item in outcomes_list:
            item_act = item.get("action", "").strip().lower()
            if item_act == act_norm:
                matched_item = item
                break

    if matched_item:
        post_val = float(matched_item.get("post_fix_value", 0.35))
        verdict = matched_item.get("verdict", "recovered")
        reasoning = matched_item.get("reasoning", "Remediation successfully resolved the incident.")
    else:
        post_val = float(default_outcome.get("post_fix_value", 15.0))
        verdict = default_outcome.get("verdict", "still_failing")
        reasoning = default_outcome.get(
            "reasoning",
            "Applied remediation did not resolve the incident; service remains in degraded state.",
        )

    return {
        "success": True,
        "metric_checked": metric,
        "post_fix_value": post_val,
        "threshold": threshold,
        "verdict": verdict,
        "reasoning": reasoning,
        "verification_source": verification_source,
        "service_state": (op_entry or {}).get("service_state"),
    }

