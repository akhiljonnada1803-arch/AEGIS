"""
sandbox_runner.py — Sandboxed code execution gatekeeper.

Invokes isolated sandbox scripts (onset_check.py and pattern_check.py)
to validate causality, temporal alignment, and remediation pattern safety.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from security.process_isolation import build_subprocess_env
from state import ONSET_WINDOW_SECONDS, SandboxValidationResult
from storage.encrypted_records import append_jsonl_record

SANDBOX_DIR = Path(__file__).resolve().parent.parent / "sandbox"
ROOT_DIR = Path(__file__).resolve().parent.parent


def _get_validations_path() -> Path:
    env_path = os.environ.get("VALIDATIONS_PATH", "").strip()
    if env_path:
        return Path(env_path).resolve()
    return ROOT_DIR / "validations.jsonl"


def record_validation_result(
    action: str,
    target: str,
    change_id: str,
    status: str,
    incident_id: str = "",
    proposal_id: str = "",
) -> None:
    """Persists a deterministic validation record to VALIDATIONS_PATH for server-side enforcement."""
    vpath = _get_validations_path()
    vpath.parent.mkdir(parents=True, exist_ok=True)
    inc_s = (incident_id or "").strip()
    prop_s = (proposal_id or "").strip()
    act_s = action.strip()
    tgt_s = target.strip()
    cid_s = (change_id or "").strip()
    prop_key = f"{inc_s}|{prop_s}|{act_s}|{tgt_s}|{cid_s}"
    key_sha = hashlib.sha256(prop_key.encode("utf-8")).hexdigest()
    now_ts = time.time()
    utc_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ts))
    val_entry = {
        "sha256": key_sha,
        "incident_id": inc_s,
        "proposal_id": prop_s,
        "action_id": prop_s,
        "action": act_s,
        "target_service": tgt_s,
        "target": tgt_s,
        "change_id": cid_s,
        "status": status,
        "utc_time": utc_str,
        "timestamp": now_ts,
    }
    append_jsonl_record(vpath, val_entry, aad="validations")


def run_onset_check(
    error_onset: str,
    change_time: str,
    window_seconds: int = ONSET_WINDOW_SECONDS,
    window_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    """Runs sandbox/onset_check.py in an isolated subprocess."""
    script = SANDBOX_DIR / "onset_check.py"
    if not script.exists():
        return {"passes": False, "error": f"Sandbox script not found: {script}"}

    effective_window_seconds = window_minutes * 60 if window_minutes is not None else window_seconds

    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--error-onset", error_onset,
                "--change-time", change_time,
                "--window-seconds", str(effective_window_seconds),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            env=build_subprocess_env(purpose="sandbox"),
        )
        return json.loads(proc.stdout.strip())
    except Exception as e:
        return {"passes": False, "error": f"Onset check invocation error: {str(e)}"}


def run_pattern_check(dominant_error: str, proposed_action: str) -> Dict[str, Any]:
    """Runs sandbox/pattern_check.py in an isolated subprocess."""
    script = SANDBOX_DIR / "pattern_check.py"
    if not script.exists():
        return {"passes": False, "error": f"Sandbox script not found: {script}"}

    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--dominant-error", dominant_error,
                "--proposed-action", proposed_action,
            ],
            capture_output=True,
            text=True,
            timeout=10,
            env=build_subprocess_env(purpose="sandbox"),
        )
        return json.loads(proc.stdout.strip())
    except Exception as e:
        return {"passes": False, "error": f"Pattern check invocation error: {str(e)}"}


def validate_remediation_proposal(
    dominant_error: str,
    proposed_action: str,
    error_onset: Optional[str] = None,
    suspect_change_time: Optional[str] = None,
    window_seconds: int = ONSET_WINDOW_SECONDS,
    window_minutes: Optional[int] = None,
    requires_change_onset: bool = False,
    target_service: Optional[str] = None,
    change_id: Optional[str] = None,
    incident_id: Optional[str] = None,
    proposal_id: Optional[str] = None,
    record_validation: bool = False,
) -> SandboxValidationResult:
    """
    Performs comprehensive sandbox verification before allowing a remediation
    proposal to proceed to human approval or execution.
    """
    effective_window_seconds = window_minutes * 60 if window_minutes is not None else window_seconds

    checks: List[Dict[str, Any]] = []
    warnings: List[str] = []
    failed_checks: List[str] = []

    # 1. Pattern Safety Check
    p_check = run_pattern_check(dominant_error or "generic error", proposed_action)
    checks.append({"check_type": "pattern_to_action", "result": p_check})
    if not p_check.get("passes", False):
        failed_checks.append(
            f"Pattern mismatch: action '{proposed_action}' is not sanctioned for dominant error '{dominant_error}'. "
            f"Allowed actions: {p_check.get('allowed_actions', [])}"
        )

    # 2. Temporal Causality Check (if change exists)
    if error_onset and suspect_change_time:
        o_check = run_onset_check(error_onset, suspect_change_time, window_seconds=effective_window_seconds)
        checks.append({"check_type": "temporal_causality", "result": o_check})
        if not o_check.get("passes", False):
            msg = f"Temporal mismatch: delta {o_check.get('delta_seconds')}s outside allowable window of {effective_window_seconds}s."
            if requires_change_onset:
                failed_checks.append(msg)
            else:
                warnings.append(msg)
    elif requires_change_onset:
        failed_checks.append("Missing change time or error onset for required causal check.")

    status = "failed" if failed_checks else ("warning" if warnings else "passed")
    if (record_validation or target_service) and target_service:
        try:
            record_validation_result(
                action=proposed_action,
                target=target_service,
                change_id=change_id or "",
                status=status,
                incident_id=incident_id or "",
                proposal_id=proposal_id or "",
            )
        except Exception as rec_err:
            warnings.append(f"Could not persist validation record: {rec_err}")

    return SandboxValidationResult(
        status=status,
        checks=checks,
        warnings=warnings,
        failed_checks=failed_checks
    )
