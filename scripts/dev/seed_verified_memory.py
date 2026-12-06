"""Seed a provenance-bearing simulated demo memory store via real verified runs.

Runs the full simulation guardrail pipeline (validate_proposal -> issue_approval_token ->
apply_fix -> verify_fix -> record_incident_resolution) without bypassing trust checks.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import apply_fix_server
from incident_intel_server import record_incident_resolution, validate_proposal, verify_fix
from state import issue_approval_token

DEMO_SEED_SCENARIOS = (
    ("db_conn_leak", "IR-001", "registration-api", "revert_config", "CFG-204", "Config change reduced connection pool"),
    ("bad_deploy", "IR-003", "checkout-api", "rollback_deploy", "DEPLOY-087", "Bad code deploy DEPLOY-087"),
    ("memory_leak", "IR-004", "notification-service", "restart_service", "", "Gradual heap memory leak"),
    ("Apache", "IR-007", "apache-service", "revert_config", "CFG-301", "Apache directory index forbidden rule"),
    ("SSH", "IR-008", "ssh-service", "revert_config", "CFG-302", "SSH auth saturation config change"),
)


def seed_verified_demo_memory(output_path: Path) -> int:
    """Populate output_path with server-verified simulated resolutions."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    saved_count = 0
    with tempfile.TemporaryDirectory(prefix="aegis_seed_") as td:
        td_p = Path(td)
        with mock.patch.dict(
            os.environ,
            {
                "MEMORY_STORE_PATH": str(output_path),
                "APPLIED_FIXES_PATH": str(td_p / "applied_fixes.jsonl"),
                "VALIDATIONS_PATH": str(td_p / "validations.jsonl"),
                "APPROVAL_STORE_PATH": str(td_p / "approvals.db"),
                "ENFORCE_VALIDATION": "1",
                "ENFORCE_APPROVAL": "1",
                "PRODUCTION_MODE": "0",
            },
        ):
            for scenario, inc_id, service, action, change_id, cause in DEMO_SEED_SCENARIOS:
                prop_id = f"PROP-SEED-{inc_id}"
                val = validate_proposal(
                    incident_id=scenario,
                    action=action,
                    target=service,
                    change_id=change_id,
                    proposal_id=prop_id,
                )
                if val.get("status") != "passed":
                    continue
                tok = issue_approval_token(
                    scenario,
                    prop_id,
                    action,
                    service,
                    change_id,
                    approval_id=f"APR-SEED-{inc_id}",
                )
                app_res = apply_fix_server.apply_fix(
                    action=action,
                    target=service,
                    change_id=change_id,
                    reason="verified simulation seed",
                    incident_id=scenario,
                    proposal_id=prop_id,
                    approval_token=tok,
                )
                if app_res.get("status") != "simulated_applied":
                    continue
                op_id = str(app_res["operation_id"])
                vf = verify_fix(scenario, op_id)
                if not vf.get("success") or vf.get("verdict") != "recovered":
                    continue
                rec = record_incident_resolution(
                    incident_id=scenario,
                    service=service,
                    top_cause=cause,
                    fix_applied=action,
                    operation_id=op_id,
                    proposal_id=prop_id,
                    execution_id=op_id,
                )
                if rec.get("saved"):
                    saved_count += 1
    return saved_count


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Seed provenance-bearing simulated demo memory.")
    parser.add_argument(
        "--output",
        default=str(Path(__file__).resolve().parents[2] / "memory" / "verified_demo_memory.json"),
        help="Target memory.json path to overwrite with verified simulated resolutions.",
    )
    args = parser.parse_args()
    target = Path(args.output).resolve()
    target.write_text("[]", encoding="utf-8")
    count = seed_verified_demo_memory(target)
    print(f"Seeded {count} verified simulated resolutions to {target}")
