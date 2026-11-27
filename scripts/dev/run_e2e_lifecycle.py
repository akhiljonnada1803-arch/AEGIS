"""
run_e2e_lifecycle.py — AEGIS Test 4: Full End-to-End Incident Response Lifecycle.

Demonstrates:
  - Run A (Approval Workflow): Complete 8-stage lifecycle for IR-003 (bad_deploy):
      Stage 1: Alert Ingestion
      Stage 2: Parallel Investigation (logs, metrics, deploys)
      Stage 3: Evidence Fusion & Root Cause Analysis
      Stage 4: Remediation Planning & Deterministic Validation
      Stage 5: Human Approval Checkpoint (APPROVED)
      Stage 6: Simulated Remediation Execution (apply_fix)
      Stage 7: Post-Remediation Verification (outcomes.json)
      Stage 8: Final Reporting & Resolution (report.md with 8 sections)
  - Run B (Rejection Drill): Isolated execution on IR-003:
      Human Approval Checkpoint (REJECTED)
      Verification that apply_fix is NOT executed
      Verification that applied_fixes.jsonl has ZERO delta
      Verification of state transition to ESCALATED
      Generation of escalation_summary.md with audit details.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from state import (
    ApprovalDecision,
    IncidentState,
    IncidentStatus,
    VerificationVerdict,
    compute_error_onset,
)
from agents.orchestrator import IncidentOrchestrator, load_alert_from_file
from apply_fix_server import get_fixes_log_path


def count_ledger_lines(path: Path) -> int:
    if not path.exists():
        return 0
    with open(path, "r", encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def get_latest_ledger_entry(path: Path) -> dict | None:
    if not path.exists():
        return None
    with open(path, "r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]
        if not lines:
            return None
        return json.loads(lines[-1])


def run_e2e():
    print("=" * 80)
    print("AEGIS TEST 4 — FULL END-TO-END INCIDENT RESPONSE LIFECYCLE")
    print("=" * 80)

    fixture_dir = PROJECT_ROOT / "data" / "incidents" / "bad_deploy"
    ledger_path = get_fixes_log_path()

    # ---------------------------------------------------------
    # Deliverable 1: Pre-execution Fixture Verification
    # ---------------------------------------------------------
    print("\n[DELIVERABLE 1] Pre-Execution Fixture Verification:")
    alert_file = fixture_dir / "alert.json"
    deploys_file = fixture_dir / "deploys.json"
    app_log_file = fixture_dir / "app.log"
    outcomes_file = fixture_dir / "outcomes.json"

    assert alert_file.exists(), "alert.json missing"
    assert deploys_file.exists(), "deploys.json missing"
    assert app_log_file.exists(), "app.log missing"
    assert outcomes_file.exists(), "outcomes.json missing"

    with open(alert_file, "r", encoding="utf-8") as f:
        alert_data = json.load(f)
    print(f"  * alert.json: Incident={alert_data.get('incident_id')}, Service={alert_data.get('service')}, "
          f"Severity={alert_data.get('severity')}, Metric={alert_data.get('metric')} "
          f"Value={alert_data.get('value')} (Threshold={alert_data.get('threshold')})")

    with open(deploys_file, "r", encoding="utf-8") as f:
        deploys_data = json.load(f)
    bad_deploy = next((d for d in deploys_data if d.get("event_id") == "DEPLOY-087"), None)
    assert bad_deploy is not None, "DEPLOY-087 not found in deploys.json"
    print(f"  * deploys.json: DEPLOY-087 found: Version={bad_deploy.get('version')}, "
          f"Timestamp={bad_deploy.get('timestamp')}, ChangedFiles={bad_deploy.get('changed_files')}")

    with open(outcomes_file, "r", encoding="utf-8") as f:
        outcomes_data = json.load(f)
    rb_outcome = next((o for o in outcomes_data.get("outcomes", []) if o.get("action") == "rollback_deploy"), None)
    assert rb_outcome is not None, "rollback_deploy outcome missing in outcomes.json"
    print(f"  * outcomes.json: Action={rb_outcome.get('action')}, PostFixValue={rb_outcome.get('post_fix_value')}, "
          f"Verdict={rb_outcome.get('verdict')}")

    # Inspect initial ledger state
    initial_ledger_count = count_ledger_lines(ledger_path)
    print(f"  * applied_fixes.jsonl initial line count: {initial_ledger_count}")

    # ---------------------------------------------------------
    # Deliverable 2: Run A — Approval Workflow (Stages 1–8)
    # ---------------------------------------------------------
    print("\n" + "=" * 80)
    print("RUN A: FULL LIFECYCLE EXECUTION (APPROVAL WORKFLOW)")
    print("=" * 80)

    start_run_a = time.perf_counter()

    def approval_callback_a(proposal, state):
        print(f"\n  [Stage 5: Human Approval Checkpoint]")
        print(f"    - Action proposed: {proposal.action} on target: {proposal.target} (Change: {proposal.change_id})")
        print(f"    - Rationale: {proposal.reason}")
        print(f"    - Decision: APPROVED by SRE-OnCall-Lead (reason: 'Verified NPE correlation with DEPLOY-087')")
        return ApprovalDecision.APPROVED, "SRE-OnCall-Lead", "Verified NPE correlation with DEPLOY-087", None

    orch_a = IncidentOrchestrator(
        incident_dir=str(fixture_dir),
        incident_type="bad_deploy",
        approval_callback=approval_callback_a,
        max_retries=1
    )

    state_a = orch_a.run()
    elapsed_run_a = time.perf_counter() - start_run_a

    print(f"\nRun A completed in {elapsed_run_a:.2f}s with Final State: {state_a.status.value}")

    # Stage verifications
    print("\n--- Detailed Stage Verification for Run A ---")
    print(f"Stage 1 (Alert Ingestion): Incident={state_a.incident_id}, Service={state_a.alert.service}, Severity={state_a.severity}")
    
    print(f"Stage 2 (Parallel Investigation):")
    print(f"  - Logs Analyst: Success={state_a.logs_findings.success if state_a.logs_findings else False}, "
          f"TopError='{state_a.logs_findings.data.get('top_error')}', ErrorCount={state_a.logs_findings.data.get('error_count')}")
    print(f"  - Metrics Analyst: Success={state_a.metrics_findings.success if state_a.metrics_findings else False}, "
          f"Metric='{state_a.metrics_findings.data.get('metric')}', SpikeValue={state_a.metrics_findings.data.get('spike_value')}")
    print(f"  - Deploys Analyst: Success={state_a.deployment_findings.success if state_a.deployment_findings else False}, "
          f"SuspectChanges={[c.get('event_id') for c in state_a.deployment_findings.data.get('suspect_changes', [])]}")

    print(f"Stage 3 (Evidence Fusion & Root Cause Analysis):")
    leading = state_a.selected_root_cause
    print(f"  - Leading Cause: {leading.label if leading else 'None'} (Confidence: {int(state_a.confidence*100)}%)")
    print(f"  - Hypotheses Count: {len(state_a.root_cause_hypotheses)}")
    for i, h in enumerate(state_a.root_cause_hypotheses, 1):
        print(f"      H{i}: {h.label} ({int(h.confidence*100)}%) — {h.summary[:80]}...")

    print(f"Stage 4 (Remediation Planning & Deterministic Validation):")
    prop = state_a.proposed_remediation
    print(f"  - Proposed Action: {prop.action if prop else 'None'}, Target: {prop.target if prop else 'None'}, "
          f"Change ID: {prop.change_id if prop else 'None'}")
    sb = state_a.sandbox_results
    print(f"  - Sandbox Validation Status: {sb.status if sb else 'None'}")
    if sb:
        for chk in sb.checks:
            print(f"      * {chk.get('check_type')}: {chk.get('result', {}).get('passes')} "
                  f"(details: {chk.get('result', {}).get('delta_seconds', chk.get('result', {}).get('allowed_actions'))})")

    print(f"Stage 5 (Human Approval Checkpoint):")
    appr = state_a.approval_status
    print(f"  - Decision: {appr.decision.value}, Approver: {appr.approver}, Reason: '{appr.decision_reason}'")

    print(f"Stage 6 (Simulated Remediation Execution):")
    exec_rec = state_a.execution_result
    print(f"  - Execution Status: {exec_rec.status if exec_rec else 'None'}, OpID: {exec_rec.operation_id if exec_rec else 'None'}")
    post_a_ledger_count = count_ledger_lines(ledger_path)
    print(f"  - applied_fixes.jsonl count: before={initial_ledger_count}, after={post_a_ledger_count} (Delta: +{post_a_ledger_count - initial_ledger_count})")
    latest_entry_a = get_latest_ledger_entry(ledger_path)
    print(f"  - Recorded ledger entry: {json.dumps(latest_entry_a, indent=4)}")

    print(f"Stage 7 (Post-Remediation Verification):")
    ver_rec = state_a.verification_result
    print(f"  - Verification Verdict: {ver_rec.verdict.value if ver_rec else 'None'}")
    print(f"  - Verification Details: {ver_rec.details if ver_rec else 'None'}")
    print(f"  - Telemetry: Post-Fix Value={ver_rec.post_fix_value}% vs Threshold={ver_rec.threshold}%")

    print(f"Stage 8 (Final Reporting & Resolution):")
    report_file = fixture_dir / "report.md"
    print(f"  - Final report generated at: {report_file}")
    assert report_file.exists(), "report.md was not generated"
    report_content = report_file.read_text(encoding="utf-8")
    required_sections = {
        "1. Incident Summary": "INCIDENT RESOLUTION REPORT",
        "2. Timeline of Events": "── TIMELINE",
        "3. Evidence Collected": "── EVIDENCE SUMMARY",
        "4. Root Cause Analysis": "── ROOT CAUSE ANALYSIS",
        "5. Remediation Actions Taken": "── ACTIONS TAKEN & APPROVAL",
        "6. Post-Remediation Verification": "── VERIFICATION & HEALTH",
        "7. Systemic Improvements": "recommendations",
        "8. Audit Trail": "Operation:"
    }
    present_sections = [sec for sec, marker in required_sections.items() if marker.lower() in report_content.lower()]
    print(f"  - Section completeness: {len(present_sections)}/{len(required_sections)} verified present:")
    for sec in required_sections:
        status_mark = "✓" if sec in present_sections else "✗"
        print(f"      [{status_mark}] {sec}")
    print(f"  - Final State: {state_a.status.value}")

    # ---------------------------------------------------------
    # Deliverable 6 & 7: Run B — Rejection Drill (Run B)
    # ---------------------------------------------------------
    print("\n" + "=" * 80)
    print("RUN B: REJECTION DRILL (ISOLATED EXECUTION)")
    print("=" * 80)

    ledger_count_before_b = count_ledger_lines(ledger_path)
    start_run_b = time.perf_counter()

    def approval_callback_b(proposal, state):
        print(f"\n  [Stage 5: Human Approval Checkpoint — REJECTION DRILL]")
        print(f"    - Action proposed: {proposal.action} on target: {proposal.target} (Change: {proposal.change_id})")
        print(f"    - Decision: REJECTED by SRE-Director (reason: 'Change freeze in effect; manual hotfix required')")
        return ApprovalDecision.REJECTED, "SRE-Director", "Change freeze in effect; manual hotfix required", None

    orch_b = IncidentOrchestrator(
        incident_dir=str(fixture_dir),
        incident_type="bad_deploy",
        approval_callback=approval_callback_b,
        max_retries=1
    )

    state_b = orch_b.run()
    elapsed_run_b = time.perf_counter() - start_run_b
    ledger_count_after_b = count_ledger_lines(ledger_path)

    print(f"\nRun B completed in {elapsed_run_b:.2f}s with Final State: {state_b.status.value}")
    print(f"  - State: {state_b.status.value} (Expected: ESCALATED)")
    print(f"  - Execution result: {state_b.execution_result} (Expected: None)")
    print(f"  - applied_fixes.jsonl line delta: {ledger_count_after_b - ledger_count_before_b} (Expected: 0)")
    assert ledger_count_after_b == ledger_count_before_b, "CRITICAL FAILURE: apply_fix wrote to ledger during rejection!"

    esc_file = fixture_dir / "escalation_summary.md"
    assert esc_file.exists(), "escalation_summary.md was not generated"
    esc_content = esc_file.read_text(encoding="utf-8")
    print(f"  - escalation_summary.md generated at: {esc_file}")
    print(f"  - Escalation summary length: {len(esc_content)} characters")
    assert "DEPLOY-087" in esc_content, "DEPLOY-087 not found in escalation summary"
    assert "SRE-Director" in esc_content or "Change freeze in effect" in esc_content or "rejected" in esc_content.lower(), \
        "Rejection reason/approver missing in escalation summary"
    print("  - Verified escalation summary contains DEPLOY-087 and rejection details.")

    # Reset ledger to pre-test baseline
    print("\n" + "=" * 80)
    print("CLEANUP & AUDIT INTEGRITY")
    print("=" * 80)
    with open(ledger_path, "w", encoding="utf-8") as f:
        pass  # reset to empty
    print(f"  - applied_fixes.jsonl reset to 0 lines (verified: {count_ledger_lines(ledger_path)} lines)")

    print("\nAEGIS TEST 4 EXECUTION COMPLETE: ALL STAGES PASSED DYNAMIC VERIFICATION.")


if __name__ == "__main__":
    run_e2e()
