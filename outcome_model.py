"""
outcome_model.py — Shared Post-Remediation Outcome & Stateful Synthetic Simulation Engine.

Evaluates post-fix telemetry and verification verdicts against runtime state transitions
recorded by apply_fix alongside scenario baseline models (data/incidents/<scenario>/outcomes.json).
Used jointly by apply_fix_server.py, evidence_mcp_server.py, agents/verifier.py, and incident_intel_server.py.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

from state import sanitize_evidence_text

_STATE_THREAD_LOCK = threading.Lock()


@contextmanager
def runtime_state_lock(state_path: Optional[Union[str, Path]] = None, timeout_s: float = 10.0) -> Iterator[None]:
    """Acquire an intra-process and cross-process advisory/range lock for runtime state."""
    path = Path(state_path) if state_path else resolve_runtime_state_path()
    lock_path = Path(f"{path}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _STATE_THREAD_LOCK:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        locked = False
        try:
            deadline = time.monotonic() + timeout_s
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for runtime state lock on {path.name}")
                    time.sleep(0.01)
            yield
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    """Atomically persist JSON via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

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


def _strict_config_equal(a: Any, b: Any) -> bool:
    """Compare config values strictly without Python bool/int or int/float equivalence."""
    if isinstance(a, (bool, int, float)) or isinstance(b, (bool, int, float)):
        return type(a) is type(b) and a == b
    return a == b


def _resolve_deploys_file(incident_id: str, incidents_dir: Optional[Union[str, Path]] = None) -> Optional[Path]:
    """Resolve deploys.json for an incident_id using explicit dir or evidence_mcp_server resolver."""
    inc_s = _norm_str(incident_id)
    if not inc_s:
        return None
    if incidents_dir is not None:
        base = Path(incidents_dir)
        cand = base / inc_s / "deploys.json"
        if cand.exists():
            return cand
        # Support run IDs like IR-001-<hex> matching alert.json
        for d in sorted(base.iterdir()) if base.is_dir() else []:
            if not d.is_dir():
                continue
            af = d / "alert.json"
            df = d / "deploys.json"
            if af.exists() and df.exists():
                try:
                    adata = json.loads(af.read_text(encoding="utf-8"))
                    aid = str(adata.get("incident_id") or "")
                    if aid and (inc_s == aid or inc_s.startswith(f"{aid}-")):
                        return df
                except Exception:
                    continue
        return None
    try:
        from evidence_mcp_server import _resolve_incident_path

        inc_dir, err = _resolve_incident_path(inc_s)
        if not err and inc_dir is not None:
            df = inc_dir / "deploys.json"
            if df.exists():
                return df
    except Exception:
        pass
    return None


def _build_resources_from_deploys(deploys_file: Path) -> Dict[str, Any]:
    """Materialize authoritative simulated config resources from a scenario's deploys.json."""
    try:
        items = json.loads(deploys_file.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(items, list):
        return {}

    resources: Dict[str, Any] = {}
    for item in sorted(items, key=lambda x: str(x.get("timestamp") or "")):
        if not isinstance(item, dict):
            continue
        if str(item.get("event_type") or "").strip().lower() != "config_change":
            continue
        svc = _norm_str(item.get("service"))
        env = _norm_str(item.get("environment")).lower()
        cid = _norm_str(item.get("change_id") or item.get("event_id")).upper()
        changes = item.get("changes")
        if not (svc and env and cid and isinstance(changes, dict) and changes):
            continue
        rkey = f"{svc}:{env}"
        res = resources.setdefault(
            rkey,
            {
                "service": svc,
                "environment": env,
                "active_change_id": cid,
                "config": {},
                "change_history": {},
                "reverted_changes": [],
            },
        )
        res["active_change_id"] = cid
        res["change_history"][cid] = {
            "change_id": cid,
            "service": svc,
            "environment": env,
            "changes": changes,
        }
        for k, delta in changes.items():
            if isinstance(delta, dict) and "new" in delta:
                res["config"][k] = delta["new"]
    return resources


def _persist_failed_precondition(
    *,
    path: Path,
    incident_id: str,
    proposal_id: str,
    action: str,
    target: str,
    change_id: str,
    reason: str,
) -> str:
    """Persist a sanitized precondition failure audit entry without mutating resource config."""
    safe_reason = sanitize_evidence_text(reason)[:512]
    state = load_runtime_state(path)
    inc_bucket = state.setdefault("incidents", {}).setdefault(
        incident_id,
        {"services": {}, "operations": {}, "resources": {}},
    )
    failures = inc_bucket.setdefault("failed_preconditions", [])
    failures.append(
        {
            "incident_id": incident_id,
            "proposal_id": proposal_id,
            "action": action,
            "target": target,
            "change_id": change_id,
            "status": "rejected",
            "reason": safe_reason,
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(path, state)
    return safe_reason


def check_revert_config_preconditions(
    *,
    incident_id: str,
    proposal_id: str,
    target: str,
    service: str = "",
    change_id: str = "",
    environment: str = "",
    config_key: str = "",
    expected_current_value: Any = None,
    proposed_value: Any = None,
    rollback_params: Optional[Dict[str, Any]] = None,
    state_path: Optional[Union[str, Path]] = None,
    incidents_dir: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Verify authoritative simulated resource state and proposal parameters before revert_config."""
    inc_s = _norm_str(incident_id)
    prop_s = _norm_str(proposal_id)
    tgt_s = _norm_str(target)
    svc_s = _norm_str(service) or tgt_s
    cid_s = _norm_str(change_id).upper()
    env_s = _norm_str(environment).lower()
    key_s = _norm_str(config_key)
    path = Path(state_path) if state_path else resolve_runtime_state_path()

    def _fail(msg: str) -> Tuple[bool, str, Dict[str, Any]]:
        safe_msg = _persist_failed_precondition(
            path=path,
            incident_id=inc_s or "unknown",
            proposal_id=prop_s or "unknown",
            action="revert_config",
            target=tgt_s,
            change_id=cid_s,
            reason=msg,
        )
        return False, safe_msg, {}

    if not (inc_s and prop_s and tgt_s and svc_s and cid_s):
        return _fail("Precondition failed: incomplete execution identity for revert_config.")
    if svc_s != tgt_s:
        return _fail(f"Precondition failed: service '{svc_s}' does not match target '{tgt_s}'.")

    state = load_runtime_state(path)
    inc_bucket = state.get("incidents", {}).get(inc_s, {})
    resources = inc_bucket.get("resources") if isinstance(inc_bucket, dict) else None
    if not isinstance(resources, dict) or not resources:
        df = _resolve_deploys_file(inc_s, incidents_dir=incidents_dir)
        if df is not None:
            resources = _build_resources_from_deploys(df)

    if not isinstance(resources, dict) or not resources:
        return _fail(
            f"Precondition failed: authoritative simulated resource state unavailable for incident '{inc_s}'."
        )

    # Match resource by service + environment (or unambiguous service match if environment omitted)
    matched_res: Optional[Dict[str, Any]] = None
    matched_rkey: str = ""
    if env_s:
        cand_key = f"{svc_s}:{env_s}"
        if isinstance(resources.get(cand_key), dict):
            matched_res = resources[cand_key]
            matched_rkey = cand_key
    else:
        svc_matches = [
            (rk, rv)
            for rk, rv in resources.items()
            if isinstance(rv, dict) and _norm_str(rv.get("service")) == svc_s
        ]
        if len(svc_matches) == 1:
            matched_rkey, matched_res = svc_matches[0]
            env_s = _norm_str(matched_res.get("environment")).lower()
        elif len(svc_matches) > 1:
            return _fail(
                f"Precondition failed: ambiguous environments for service '{svc_s}'; explicit environment required."
            )

    if matched_res is None:
        return _fail(
            f"Precondition failed: no authoritative resource found for service='{svc_s}', environment='{env_s or 'unspecified'}'."
        )

    auth_svc = _norm_str(matched_res.get("service"))
    auth_env = _norm_str(matched_res.get("environment")).lower()
    if auth_svc != svc_s:
        return _fail(f"Precondition failed: resource service mismatch (expected '{auth_svc}', got '{svc_s}').")
    if env_s and auth_env != env_s:
        return _fail(f"Precondition failed: environment mismatch (expected '{auth_env}', got '{env_s}').")

    reverted_list = matched_res.get("reverted_changes") or []
    if cid_s in reverted_list:
        return _fail(f"Precondition failed: change_id '{cid_s}' was already reverted on '{svc_s}:{auth_env}'.")

    change_history = matched_res.get("change_history") or {}
    change_meta = change_history.get(cid_s)
    if not isinstance(change_meta, dict):
        return _fail(
            f"Precondition failed: change_id '{cid_s}' is not consistent with authoritative history for '{svc_s}:{auth_env}'."
        )

    changes_map = change_meta.get("changes") or {}
    if not isinstance(changes_map, dict) or not changes_map:
        return _fail(f"Precondition failed: change_id '{cid_s}' has no authoritative config delta.")

    if key_s:
        if key_s not in changes_map:
            return _fail(
                f"Precondition failed: configuration key '{key_s}' is not part of change_id '{cid_s}'."
            )
        target_keys = [key_s]
    elif len(changes_map) == 1:
        target_keys = [next(iter(changes_map.keys()))]
    elif expected_current_value is None and proposed_value is None:
        target_keys = list(changes_map.keys())
    else:
        return _fail(
            f"Precondition failed: change_id '{cid_s}' modifies multiple keys; explicit config_key is required."
        )

    auth_config = matched_res.get("config") or {}
    multi_updates: Dict[str, Dict[str, Any]] = {}
    for k in target_keys:
        if k not in auth_config:
            return _fail(f"Precondition failed: configuration key '{k}' missing from simulated resource state.")
        delta = changes_map[k]
        if not isinstance(delta, dict) or "old" not in delta or "new" not in delta:
            return _fail(f"Precondition failed: malformed change delta for '{k}' in '{cid_s}'.")
        cur_v = auth_config[k]
        exp_new = delta["new"]
        prior_old = delta["old"]
        if not _strict_config_equal(cur_v, exp_new):
            return _fail(
                f"Precondition failed: authoritative current value for '{k}' is {cur_v!r}, "
                f"expected post-change value {exp_new!r} from '{cid_s}'."
            )
        if expected_current_value is not None and not _strict_config_equal(cur_v, expected_current_value):
            return _fail(
                f"Precondition failed: current value for '{k}' is {cur_v!r}, "
                f"does not match proposal expected_current_value {expected_current_value!r}."
            )
        eff_prop_v = prior_old if proposed_value is None else proposed_value
        if proposed_value is not None and not _strict_config_equal(proposed_value, prior_old):
            return _fail(
                f"Precondition failed: proposed_value {proposed_value!r} for '{k}' "
                f"does not match authoritative prior value {prior_old!r} for '{cid_s}'."
            )
        multi_updates[k] = {"before": cur_v, "after": eff_prop_v}

    eff_key = target_keys[0] if len(target_keys) == 1 else ",".join(target_keys)
    auth_current = multi_updates[eff_key]["before"] if len(target_keys) == 1 else {k: v["before"] for k, v in multi_updates.items()}
    eff_proposed = multi_updates[eff_key]["after"] if len(target_keys) == 1 else {k: v["after"] for k, v in multi_updates.items()}

    if isinstance(rollback_params, dict) and rollback_params:
        rb_env = _norm_str(rollback_params.get("environment")).lower()
        rb_svc = _norm_str(rollback_params.get("service"))
        rb_key = _norm_str(rollback_params.get("config_key"))
        if rb_env and rb_env != auth_env:
            return _fail(f"Precondition failed: rollback_params environment '{rb_env}' != '{auth_env}'.")
        if rb_svc and rb_svc != auth_svc:
            return _fail(f"Precondition failed: rollback_params service '{rb_svc}' != '{auth_svc}'.")
        if rb_key and rb_key != eff_key:
            return _fail(f"Precondition failed: rollback_params config_key '{rb_key}' != '{eff_key}'.")
        if "target_value" in rollback_params and not _strict_config_equal(rollback_params["target_value"], auth_current):
            return _fail(
                f"Precondition failed: rollback_params target_value {rollback_params['target_value']!r} "
                f"does not match authoritative current value {auth_current!r}."
            )

    return True, "", {
        "resource_key": matched_rkey,
        "service": auth_svc,
        "environment": auth_env,
        "change_id": cid_s,
        "config_key": eff_key,
        "before_value": auth_current,
        "after_value": eff_proposed,
        "multi_updates": multi_updates,
        "initialized_resources": resources,
    }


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
    environment: str = "",
    config_key: str = "",
    before_value: Any = None,
    after_value: Any = None,
    multi_updates: Optional[Dict[str, Dict[str, Any]]] = None,
    initialized_resources: Optional[Dict[str, Any]] = None,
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
    if isinstance(initialized_resources, dict) and initialized_resources and not inc_bucket.get("resources"):
        inc_bucket["resources"] = initialized_resources
    svc = inc_bucket.setdefault("services", {}).setdefault(
        tgt_s,
        {"reverted_changes": [], "rolled_back_deploys": [], "restarted_count": 0, "scaled_down": False},
    )
    act = (action or "").strip().lower()
    cid = (change_id or "").strip().upper()
    env_s = _norm_str(environment).lower()
    key_s = _norm_str(config_key)
    if act == "revert_config" and cid:
        if cid not in svc["reverted_changes"]:
            svc["reverted_changes"].append(cid)
        if env_s and (key_s or multi_updates):
            rkey = f"{svc_s}:{env_s}"
            res = inc_bucket.setdefault("resources", {}).get(rkey)
            if isinstance(res, dict):
                if isinstance(multi_updates, dict) and multi_updates:
                    for mk, mv in multi_updates.items():
                        res.setdefault("config", {})[mk] = mv.get("after")
                elif key_s:
                    res.setdefault("config", {})[key_s] = after_value
                res.setdefault("reverted_changes", [])
                if cid not in res["reverted_changes"]:
                    res["reverted_changes"].append(cid)
                res["active_change_id"] = f"REVERTED:{cid}"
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
        "environment": env_s,
        "config_key": key_s,
        "before_value": before_value,
        "after_value": after_value,
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "service_state": dict(svc),
    }
    inc_bucket.setdefault("operations", {})[exec_s] = entry
    _atomic_write_json(path, state)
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

