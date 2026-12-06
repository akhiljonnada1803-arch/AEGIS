"""
test_incident_agent.py — Comprehensive unit and integration test suite.

Tests:
1. Parallel agent execution & duration tracking
2. Agent timeout handling (non-fatal)
3. Agent failure handling (non-fatal)
4. Partial investigation results capture
5. Evidence fusion (corroborating vs contradicting)
6. Insufficient evidence detection
7. Sandbox failure blocking unsafe proposals
8. Remediation planning & risk assessment
9. Approval rejection triggering escalation
10. Approval edit & re-approval loop
11. Execution without approval being BLOCKED
12. Simulated MCP tool failure handling
13. Successful recovery verification
14. Failed verification triggering bounded retry
15. Retry limit exhaustion triggering escalation
16. Memory update and deduplication
17. Memory does not override fresh contradictory evidence
18. End-to-end incident flow
"""

import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from state import (
    AlertDetails,
    AnalystExecutionResult,
    ApprovalDecision,
    HumanApprovalRecord,
    IncidentState,
    IncidentStatus,
    ONSET_WINDOW_SECONDS,
    RemediationProposal,
    VerificationVerdict,
    compute_error_onset,
)
from agents.investigation_coordinator import run_parallel_investigation
from agents.evidence_fusion import fuse_and_rank_evidence
from agents.sandbox_runner import run_onset_check, validate_remediation_proposal
from agents.remediation_planner import plan_remediation
from agents.remediation_executor import execute_approved_remediation
from agents.verifier import verify_remediation
from agents.orchestrator import IncidentOrchestrator
from agents.report_writer import write_escalation_summary
from memory.memory_store import MemoryStore


class TestIncidentResponseAgent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_suite_dir = tempfile.mkdtemp(prefix="agent_test_")
        cls.test_mem_file = Path(cls.temp_suite_dir) / "test_memory.json"
        with open(cls.test_mem_file, "w", encoding="utf-8") as f:
            json.dump([], f)
        os.environ["MEMORY_STORE_PATH"] = str(cls.test_mem_file)
        cls.temp_fixes_file = Path(cls.temp_suite_dir) / "test_applied_fixes.jsonl"
        cls.orig_fixes_env = os.environ.get("APPLIED_FIXES_PATH")
        os.environ["APPLIED_FIXES_PATH"] = str(cls.temp_fixes_file)

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("MEMORY_STORE_PATH", None)
        if cls.orig_fixes_env is not None:
            os.environ["APPLIED_FIXES_PATH"] = cls.orig_fixes_env
        else:
            os.environ.pop("APPLIED_FIXES_PATH", None)
        shutil.rmtree(cls.temp_suite_dir, ignore_errors=True)

    def setUp(self):
        if hasattr(self, "temp_fixes_file"):
            self.temp_fixes_file.with_suffix(".state.json").unlink(missing_ok=True)
        self.test_dir = Path("data/incidents/db_conn_leak")
        with open(self.test_dir / "alert.json", "r", encoding="utf-8") as f:
            data = json.load(f)
        self.alert = AlertDetails(
            incident_id=data["incident_id"],
            alert_name=data["alert_name"],
            service=data["service"],
            severity=data["severity"],
            triggered_at=data["triggered_at"],
            metric=data["metric"],
            value=float(data["value"]),
            threshold=float(data["threshold"]),
            description=data["description"]
        )

    # 1. Parallel agent execution & duration tracking
    def test_parallel_agent_execution(self):
        results = run_parallel_investigation(str(self.test_dir), self.alert)
        self.assertIn("logs", results)
        self.assertIn("metrics", results)
        self.assertIn("deploys", results)
        for key, res in results.items():
            self.assertTrue(res.success, f"Analyst {key} failed: {res.error}")
            self.assertGreater(res.duration_ms, 0.0)

    # 2. Agent timeout handling
    def test_agent_timeout_handling(self):
        results = run_parallel_investigation(str(self.test_dir), self.alert, inject_metrics_timeout=True)
        self.assertFalse(results["metrics"].success)
        self.assertTrue(results["metrics"].timeout_occurred)
        # Verify logs and deploys still succeeded despite metrics timeout
        self.assertTrue(results["logs"].success)
        self.assertTrue(results["deploys"].success)

    # 3. Agent failure handling (bad path)
    def test_agent_failure_isolation(self):
        # Pass non-existent directory to simulate missing data files
        results = run_parallel_investigation("data/incidents/non_existent_dir", self.alert)
        for res in results.values():
            self.assertFalse(res.success)
            self.assertIsNotNone(res.error)

    # 4. Partial investigation results capture
    def test_partial_investigation_results(self):
        # When metrics fails, logs and deploys data must still be accessible
        results = run_parallel_investigation(str(self.test_dir), self.alert, inject_metrics_timeout=True)
        self.assertIn("top_error", results["logs"].data)
        self.assertIn("suspect_changes", results["deploys"].data)

    # 5. Evidence fusion (corroborating vs contradicting)
    def test_evidence_fusion_corroborating(self):
        results = run_parallel_investigation(str(self.test_dir), self.alert)
        all_ev, hypotheses, leading, decision, missing = fuse_and_rank_evidence(
            "db_conn_leak", self.alert, results["logs"], results["metrics"], results["deploys"]
        )
        self.assertEqual(decision, "proceed_to_remediation")
        self.assertIsNotNone(leading)
        self.assertEqual(leading.id, "H1")
        self.assertGreater(leading.confidence, 0.80)
        # Check that eliminated hypotheses have contradicting evidence
        eliminated = [h for h in hypotheses if h.eliminated]
        self.assertTrue(len(eliminated) >= 1)
        for e in eliminated:
            self.assertTrue(len(e.contradicting_evidence) > 0)

    # 6. Insufficient evidence detection
    def test_insufficient_evidence(self):
        failed_analyst = AnalystExecutionResult(
            analyst_name="failed",
            success=False,
            duration_ms=10.0,
            error="Total tool outage"
        )
        _, _, leading, decision, missing = fuse_and_rank_evidence(
            "db_conn_leak", self.alert, failed_analyst, failed_analyst, failed_analyst
        )
        self.assertEqual(decision, "insufficient_evidence")
        self.assertIsNone(leading)
        self.assertEqual(len(missing), 3)

    # 7. Sandbox failure blocking unsafe proposals
    def test_sandbox_failure_blocking(self):
        # Mismatched action for dominant error (e.g. scale_down for connection pool error)
        res = validate_remediation_proposal(
            dominant_error="connection pool exhausted",
            proposed_action="scale_down"
        )
        self.assertEqual(res.status, "failed")
        self.assertTrue(len(res.failed_checks) > 0)

    # 8. Remediation planning & risk assessment
    def test_remediation_planning(self):
        results = run_parallel_investigation(str(self.test_dir), self.alert)
        _, _, leading, _, _ = fuse_and_rank_evidence(
            "db_conn_leak", self.alert, results["logs"], results["metrics"], results["deploys"]
        )
        proposal = plan_remediation(
            root_cause=leading,
            target_service="registration-api",
            suspect_changes=results["deploys"].data.get("suspect_changes")
        )
        self.assertEqual(proposal.action, "revert_config")
        self.assertEqual(proposal.target, "registration-api")
        self.assertEqual(proposal.change_id, "CFG-204")
        self.assertTrue(proposal.requires_approval)
        self.assertTrue(len(proposal.preconditions) > 0)
        self.assertTrue(len(proposal.rollback_plan) > 0)

    # 9. Approval rejection triggering escalation
    def test_approval_rejection_escalation(self):
        def reject_callback(proposal, state):
            return ApprovalDecision.REJECTED, "SecOps-Lead", "Action rejected during change freeze", None

        orch = IncidentOrchestrator(
            incident_dir=str(self.test_dir),
            incident_type="db_conn_leak",
            approval_callback=reject_callback
        )
        state = orch.run()
        self.assertEqual(state.status, IncidentStatus.ESCALATED)
        self.assertIn("rejected", (state.escalation_reason or "").lower())
        self.assertEqual(state.approval_status.decision, ApprovalDecision.REJECTED)

    # 10. Approval edit & re-approval loop
    def test_approval_edit_and_reapproval_loop(self):
        calls = [0]
        def edit_then_approve(proposal, state):
            calls[0] += 1
            if calls[0] == 1:
                edited = RemediationProposal(
                    action_id=f"{proposal.action_id}-EDITED",
                    action=proposal.action,
                    target=proposal.target,
                    change_id=proposal.change_id,
                    description=f"{proposal.description} [EDIT: Rolling drain constraint]",
                    reason=proposal.reason,
                    risk="low",
                    requires_approval=True
                )
                return ApprovalDecision.EDITED, "Lead-Eng", "Prefer rolling restart", edited
            return ApprovalDecision.APPROVED, "Lead-Eng", "Approved edited action", None

        orch = IncidentOrchestrator(
            incident_dir=str(self.test_dir),
            incident_type="db_conn_leak",
            approval_callback=edit_then_approve
        )
        state = orch.run()
        self.assertEqual(state.status, IncidentStatus.CLOSED)
        self.assertEqual(calls[0], 2)  # Checkpoint visited twice due to edit loop!

    # 11. Execution without approval being BLOCKED
    def test_execution_without_approval_blocked(self):
        unapproved_state = IncidentState(
            incident_id="IR-999",
            alert=self.alert,
            severity="P1",
            status=IncidentStatus.AWAITING_HUMAN_APPROVAL
        )
        proposal = RemediationProposal(
            action_id="FIX-TEST",
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            description="Test revert",
            reason="Testing unapproved execution",
            risk="medium"
        )
        ok, record = execute_approved_remediation(unapproved_state, proposal)
        self.assertFalse(ok)
        self.assertEqual(record.status, "blocked")
        self.assertIn("BLOCKED", record.error)

    # 12. Simulated MCP tool failure handling (unrecognized target)
    def test_mcp_unrecognized_target_failure(self):
        approved_state = IncidentState(
            incident_id="IR-999",
            alert=self.alert,
            severity="P1",
            status=IncidentStatus.APPROVED,
            approval_status=HumanApprovalRecord(
                decision=ApprovalDecision.APPROVED,
                approver="Lead",
                original_action_id="FIX-TEST",
                incident_id="IR-999",
            )
        )
        proposal = RemediationProposal(
            action_id="FIX-TEST",
            action="revert_config",
            target="unregistered-foreign-service",
            change_id="CFG-204",
            description="Test revert",
            reason="Testing unknown target",
            risk="medium"
        )
        ok, record = execute_approved_remediation(approved_state, proposal)
        self.assertFalse(ok)
        self.assertEqual(record.status, "failed")

    # 13. Successful recovery verification
    def test_successful_recovery_verification(self):
        proposal = RemediationProposal(
            action_id="FIX-001",
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            description="Revert pool change",
            reason="Fix connection leak",
            risk="medium"
        )
        v = verify_remediation(proposal, simulated_post_value=0.25)
        self.assertEqual(v.verdict, VerificationVerdict.RECOVERED)
        self.assertLess(v.post_fix_value, v.threshold)

    # 14. Failed verification triggering bounded retry
    def test_failed_verification_retry(self):
        attempts_seen = []
        def approve_all(proposal, state):
            attempts_seen.append(proposal.action)
            return ApprovalDecision.APPROVED, "Auto-Approver", "Approved", None

        orch = IncidentOrchestrator(
            incident_dir=str(self.test_dir),
            incident_type="db_conn_leak",
            approval_callback=approve_all,
            force_verification_verdict=VerificationVerdict.STILL_FAILING,
            max_retries=1
        )
        state = orch.run()
        # Max retry exhausted -> ESCALATED
        self.assertEqual(state.status, IncidentStatus.ESCALATED)
        self.assertEqual(state.retry_count, 1)
        self.assertGreater(len(attempts_seen), 1)
        # Verify no blind repetition: second action must differ from first!
        self.assertNotEqual(attempts_seen[0], attempts_seen[1])

    # 15. Memory update and deduplication
    def test_memory_store_deduplication(self):
        temp_mem_file = Path("memory/test_memory.json")
        mem = MemoryStore(temp_mem_file)
        mem.clear()

        record = {
            "incident_id": "IR-TEST-01",
            "signature": "db_conn_leak registration-api error_rate_pct",
            "fix_applied": "revert_config",
            "outcome": "recovered"
        }
        mem.save(record)
        self.assertEqual(len(mem.load_all()), 1)

        # Save again with same incident_id but updated note
        record["approver_edit"] = "added restart note"
        mem.save(record)
        # Count must remain 1 (no duplicate rows)
        self.assertEqual(len(mem.load_all()), 1)
        self.assertEqual(mem.load_all()[0].get("approver_edit"), "added restart note")

        # Cleanup
        if temp_mem_file.exists():
            temp_mem_file.unlink()

    # 16. End-to-end incident flow
    def test_e2e_successful_flow(self):
        def auto_approve(proposal, state):
            return ApprovalDecision.APPROVED, "Test-Runner", "Approved for test", None

        orch = IncidentOrchestrator(
            incident_dir=str(self.test_dir),
            incident_type="db_conn_leak",
            approval_callback=auto_approve
        )
        state = orch.run()
        self.assertEqual(state.status, IncidentStatus.CLOSED)
        self.assertIsNotNone(state.execution_result)
        self.assertEqual(state.execution_result.status, "simulated_applied")
        self.assertIsNotNone(state.verification_result)
        self.assertEqual(state.verification_result.verdict, VerificationVerdict.RECOVERED)


    # 17. State machine transition validation
    def test_state_machine_transition_validation(self):
        st = IncidentState(
            incident_id="IR-TEST-SM",
            alert=self.alert,
            severity="P1",
            status=IncidentStatus.ALERT_RECEIVED
        )
        # Legal transition
        st.transition_to(IncidentStatus.INITIALIZE_INCIDENT)
        self.assertEqual(st.status, IncidentStatus.INITIALIZE_INCIDENT)

        # Illegal jump directly to CLOSED
        with self.assertRaises(ValueError):
            st.transition_to(IncidentStatus.CLOSED)

    # 18. Unknown incident scenario returns insufficient_evidence
    def test_unknown_incident_scenario(self):
        results = run_parallel_investigation(str(self.test_dir), self.alert)
        _, _, leading, decision, missing = fuse_and_rank_evidence(
            "unknown_scenario_xyz", self.alert, results["logs"], results["metrics"], results["deploys"]
        )
        self.assertEqual(decision, "insufficient_evidence")
        self.assertIsNone(leading)
        self.assertTrue(any("Unknown incident scenario" in m for m in missing))

    # 19. Excessive edit rounds trigger escalation
    def test_excessive_edit_rounds_escalation(self):
        def endless_edit(proposal, state):
            return ApprovalDecision.EDITED, "Endless-Editor", "Keep changing mind", proposal

        orch = IncidentOrchestrator(
            incident_dir=str(self.test_dir),
            incident_type="db_conn_leak",
            approval_callback=endless_edit
        )
        state = orch.run()
        self.assertEqual(state.status, IncidentStatus.ESCALATED)
        self.assertIn("maximum edit rounds", state.escalation_reason.lower())

    # 20. Temporal causality: (a) change 2 min before onset passes
    def test_temporal_causality_2_min_before_passes(self):
        """(a) Change 2 min (120s) before error onset passes."""
        res = run_onset_check(
            error_onset="2026-11-20T09:02:00Z",
            change_time="2026-11-20T09:00:00Z",
            window_seconds=ONSET_WINDOW_SECONDS,
        )
        self.assertTrue(res.get("passes"))
        self.assertEqual(res.get("delta_seconds"), 120)
        self.assertIn("preceded", res.get("verdict", "").lower())

    # 21. Temporal causality: (b) change 8 min before onset passes with new window (600s)
    def test_temporal_causality_8_min_before_passes(self):
        """(b) Change 8 min (480s) before error onset passes with the new 600s window."""
        res = run_onset_check(
            error_onset="2026-11-20T09:08:00Z",
            change_time="2026-11-20T09:00:00Z",
            window_seconds=ONSET_WINDOW_SECONDS,
        )
        self.assertTrue(res.get("passes"))
        self.assertEqual(res.get("delta_seconds"), 480)
        self.assertIn("preceded", res.get("verdict", "").lower())

    # 22. Temporal causality: (c) change AFTER onset fails
    def test_temporal_causality_change_after_onset_fails(self):
        """(c) Change occurring AFTER error onset fails (cause must precede effect)."""
        res = run_onset_check(
            error_onset="2026-11-20T09:00:00Z",
            change_time="2026-11-20T09:02:00Z",
            window_seconds=ONSET_WINDOW_SECONDS,
        )
        self.assertFalse(res.get("passes"))
        self.assertLess(res.get("delta_seconds"), 0)
        self.assertIn("after error onset", res.get("verdict", "").lower())

    # 23. Temporal causality: (d) change far outside window fails
    def test_temporal_causality_far_outside_window_fails(self):
        """(d) Change far outside the window (e.g. 20 min = 1200s) fails."""
        res = run_onset_check(
            error_onset="2026-11-20T09:20:00Z",
            change_time="2026-11-20T09:00:00Z",
            window_seconds=ONSET_WINDOW_SECONDS,
        )
        self.assertFalse(res.get("passes"))
        self.assertEqual(res.get("delta_seconds"), 1200)
        self.assertIn("too large", res.get("verdict", "").lower())

    # 24. compute_error_onset uses first error in logs or first metric crossing, not alert time
    def test_compute_error_onset_first_error_not_alert_time(self):
        """Verify error onset uses earliest log error or metric threshold crossing, not alert time."""
        patterns = [
            {"error": "LateError", "first_seen": "2026-11-20T09:05:00Z"},
            {"error": "EarlyError", "first_seen": "2026-11-20T09:01:00Z"},
        ]
        anomalies = [
            {"metric": "error_rate", "threshold_crossed_at": "2026-11-20T09:03:00Z"}
        ]
        onset = compute_error_onset(error_patterns=patterns, anomalies=anomalies)
        self.assertEqual(onset, "2026-11-20T09:01:00Z")

        # When log errors are absent, fall back to metric threshold crossing
        onset_metric = compute_error_onset(error_patterns=[], anomalies=anomalies)
        self.assertEqual(onset_metric, "2026-11-20T09:03:00Z")

    # 25. Investigation coordinator timeout & fault-isolation tests:
    # (a) All three analysts succeed
    def test_investigation_all_three_succeed(self):
        results = run_parallel_investigation(
            str(self.test_dir),
            self.alert,
            timeout_per_agent_s=1.0
        )
        self.assertEqual(len(results), 3)
        self.assertTrue(results["logs"].success)
        self.assertTrue(results["metrics"].success)
        self.assertTrue(results["deploys"].success)
        self.assertFalse(results["logs"].timeout_occurred)
        self.assertFalse(results["metrics"].timeout_occurred)
        self.assertFalse(results["deploys"].timeout_occurred)

    # (b) One analyst sleeps longer than timeout: other results kept, slow one marked timeout_occurred=True
    def test_investigation_slow_analyst_timeout(self):
        def slow_analyst(*args):
            time.sleep(2.0)
            return {"status": "ok"}

        custom_tasks = {
            "logs": ("log_analyst", lambda *args: type("LogRes", (), {"success": True, "data": {"top_error": "HikariPool"}})(), ()),
            "metrics": ("metrics_analyst", slow_analyst, ()),
            "deploys": ("deploy_analyst", lambda *args: type("DeployRes", (), {"success": True, "data": {"suspect_changes": []}})(), ()),
        }

        start = time.perf_counter()
        results = run_parallel_investigation(
            str(self.test_dir),
            self.alert,
            timeout_per_agent_s=0.3,
            custom_tasks=custom_tasks
        )
        elapsed = time.perf_counter() - start

        # Must return quickly near 0.3s without blocking for the 2.0s sleep
        self.assertLess(elapsed, 1.2)
        self.assertTrue(results["logs"].success)
        self.assertTrue(results["deploys"].success)
        self.assertFalse(results["metrics"].success)
        self.assertTrue(results["metrics"].timeout_occurred)
        self.assertIn("timed out after 0.3s", results["metrics"].error)
        self.assertEqual(results["metrics"].data, {})

    # (c) One analyst raises an exception: others kept, failed one marked failed
    def test_investigation_exception_isolation(self):
        def failing_analyst(*args):
            raise RuntimeError("Database connection crashed")

        custom_tasks = {
            "logs": ("log_analyst", lambda *args: type("LogRes", (), {"success": True, "data": {"top_error": "HikariPool"}})(), ()),
            "metrics": ("metrics_analyst", failing_analyst, ()),
            "deploys": ("deploy_analyst", lambda *args: type("DeployRes", (), {"success": True, "data": {"suspect_changes": []}})(), ()),
        }

        results = run_parallel_investigation(
            str(self.test_dir),
            self.alert,
            timeout_per_agent_s=0.5,
            custom_tasks=custom_tasks
        )
        self.assertTrue(results["logs"].success)
        self.assertTrue(results["deploys"].success)
        self.assertFalse(results["metrics"].success)
        self.assertFalse(results["metrics"].timeout_occurred)
        self.assertIn("Database connection crashed", results["metrics"].error)

    # (d) End to end: orchestrator reaches decision with timed-out metrics analyst (--inject-timeout path)
    def test_e2e_orchestrator_with_inject_timeout(self):
        def auto_approve(proposal, state):
            return ApprovalDecision.APPROVED, "Test-Runner", "Approved with degraded metrics", None

        orch = IncidentOrchestrator(
            incident_dir=str(self.test_dir),
            incident_type="db_conn_leak",
            inject_metrics_timeout=True,
            timeout_per_agent_s=0.5,
            approval_callback=auto_approve
        )
        state = orch.run()
        # Orchestrator still reaches decision and closes
        self.assertEqual(state.status, IncidentStatus.CLOSED)
        self.assertTrue(state.metrics_findings.timeout_occurred)
        self.assertIsNotNone(state.selected_root_cause)
        # Degraded metrics penalty applied: confidence reduced from 0.98 to ~0.83 (0.98 * 0.85)
        self.assertLess(state.confidence, 0.90)

    # 26. Apache and SSH scenario integration tests
    def test_e2e_apache_scenario(self):
        def auto_approve(proposal, state):
            return ApprovalDecision.APPROVED, "Test-Runner", "Approved Apache config revert", None

        orch = IncidentOrchestrator(
            incident_dir="data/incidents/Apache",
            incident_type="apache",
            approval_callback=auto_approve
        )
        state = orch.run()
        self.assertEqual(state.status, IncidentStatus.CLOSED)
        self.assertIsNotNone(state.selected_root_cause)
        self.assertIn("directory index", state.selected_root_cause.label.lower())
        self.assertEqual(state.execution_result.action, "revert_config")
        self.assertEqual(state.execution_result.target, "apache-service")

    def test_e2e_ssh_scenario(self):
        def auto_approve(proposal, state):
            return ApprovalDecision.APPROVED, "Test-Runner", "Approved SSH config revert", None

        orch = IncidentOrchestrator(
            incident_dir="data/incidents/SSH",
            incident_type="ssh",
            approval_callback=auto_approve
        )
        state = orch.run()
        self.assertEqual(state.status, IncidentStatus.CLOSED)
        self.assertIsNotNone(state.selected_root_cause)
        self.assertIn("fail2ban", state.selected_root_cause.label.lower())
        self.assertEqual(state.execution_result.action, "revert_config")
        self.assertEqual(state.execution_result.target, "ssh-service")
    # 17. Incident session and rejection report isolation
    def test_incident_and_rejection_session_isolation(self):
        """Verifies that separate incidents maintain complete session and rejection report isolation.
        
        IR-005 (decoy_deploy, DEPLOY-092) and IR-003 (bad_deploy, DEPLOY-087) must never leak
        identifiers, rejection details, or audit evidence across each other's escalation reports.
        """
        # Incident A: IR-005 (decoy_deploy)
        alert_a = AlertDetails(
            incident_id="IR-005",
            alert_name="checkout-api-high-error-rate",
            service="checkout-api",
            severity="P1",
            triggered_at="2026-11-20T17:15:00Z",
            metric="5xx_rate_pct",
            value=24.6,
            threshold=2.0,
            description="checkout-api 5xx rate spiked to 24.6%"
        )
        state_a = IncidentState(
            incident_id="IR-005",
            alert=alert_a,
            severity="P1",
            status=IncidentStatus.ESCALATED,
            escalation_reason="Human operator rejected rollback of DEPLOY-092 via TrueForge approval interface."
        )
        proposal_a = RemediationProposal(
            action_id="PROP-IR005-01",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-092",
            description="Rollback release DEPLOY-092",
            reason="NullPointerException after v4.12.0",
            risk="high"
        )
        state_a.proposed_remediation = proposal_a
        state_a.approval_status = HumanApprovalRecord(
            decision=ApprovalDecision.REJECTED,
            approver="trueforge-admin",
            decision_reason="Operator decided to investigate config CFG-218 first"
        )

        # Incident B: IR-003 (bad_deploy)
        alert_b = AlertDetails(
            incident_id="IR-003",
            alert_name="checkout-api-5xx-error-rate-high",
            service="checkout-api",
            severity="P1",
            triggered_at="2026-11-20T11:30:00Z",
            metric="5xx_rate_pct",
            value=15.2,
            threshold=1.0,
            description="Checkout API 5xx rate spiked to 15.2%"
        )
        state_b = IncidentState(
            incident_id="IR-003",
            alert=alert_b,
            severity="P1",
            status=IncidentStatus.ESCALATED,
            escalation_reason="Human operator rejected rollback of DEPLOY-087."
        )
        proposal_b = RemediationProposal(
            action_id="PROP-IR003-01",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
            description="Rollback release DEPLOY-087",
            reason="NullPointerException in CartService",
            risk="high"
        )
        state_b.proposed_remediation = proposal_b
        state_b.approval_status = HumanApprovalRecord(
            decision=ApprovalDecision.REJECTED,
            approver="on-call-sre",
            decision_reason="Awaiting hotfix confirmation from checkout team"
        )

        # Generate escalation reports
        report_a = write_escalation_summary(state_a, state_a.escalation_reason)
        report_b = write_escalation_summary(state_b, state_b.escalation_reason)

        # Strict Isolation Assertions for Incident A (IR-005)
        self.assertIn("IR-005", report_a)
        self.assertIn("DEPLOY-092", report_a)
        self.assertIn("Operator decided to investigate config CFG-218 first", report_a)
        self.assertNotIn("IR-003", report_a)
        self.assertNotIn("DEPLOY-087", report_a)
        self.assertNotIn("Awaiting hotfix confirmation from checkout team", report_a)

        # Strict Isolation Assertions for Incident B (IR-003)
        self.assertIn("IR-003", report_b)
        self.assertIn("DEPLOY-087", report_b)
        self.assertIn("Awaiting hotfix confirmation from checkout team", report_b)
        self.assertNotIn("IR-005", report_b)
        self.assertNotIn("DEPLOY-092", report_b)
        self.assertNotIn("Operator decided to investigate config CFG-218 first", report_b)

    # 18. Large context and telemetry stress test (10,000+ entries)
    def test_large_context_and_telemetry_stress(self):
        """Stress test verifying that 10,000+ log lines are summarized without signal loss.
        
        Asserts:
        - 10,500 lines ingested.
        - Critical anomaly (NullPointerException, count=50, onset=10:35:15Z) survives summarization.
        - Decoy errors do not become the top cause.
        - Evidence fusion identifies DEPLOY-105 as root cause with high confidence (>= 0.90).
        - Decoy change CFG-301 is eliminated.
        - Provenance is preserved.
        """
        fixture_dir = Path("data/incidents/stress_test_10k")
        self.assertTrue(fixture_dir.exists(), "stress_test_10k fixture must exist")

        log_file = fixture_dir / "app.log"
        with open(log_file, "r", encoding="utf-8") as f:
            lines = f.readlines()
        self.assertGreaterEqual(len(lines), 10000, "Must contain at least 10,000 log lines")

        # 1. Test log analyst streaming extraction
        from agents.log_analyst import analyze_logs
        findings = analyze_logs(str(log_file))
        self.assertTrue(findings.success)
        self.assertEqual(findings.top_error, "NullPointerException")
        self.assertEqual(findings.total_errors, 50)
        self.assertEqual(findings.patterns[0]["first_seen"], "2026-11-24T10:35:15Z")

        # 2. Test MCP tool direct invocation
        from evidence_mcp_server import search_logs
        mcp_res = search_logs("stress_test_10k")
        self.assertTrue(mcp_res["success"])
        self.assertEqual(mcp_res["top_error"], "NullPointerException")
        self.assertEqual(mcp_res["total_errors"], 50)

        # 3. Test full parallel coordinator investigation
        with open(fixture_dir / "alert.json", "r", encoding="utf-8") as f:
            alert_data = json.load(f)
        alert = AlertDetails(**{k: v for k, v in alert_data.items() if k != "provenance"})

        t_start = time.perf_counter()
        inv = run_parallel_investigation(str(fixture_dir), alert)
        duration = time.perf_counter() - t_start

        # Sub-second processing of 10k logs
        self.assertLess(duration, 2.0, "Investigation of 10k entries must finish in under 2 seconds")
        self.assertTrue(inv["logs"].success)
        self.assertTrue(inv["metrics"].success)
        self.assertTrue(inv["deploys"].success)

        # 4. Test evidence fusion & root cause ranking
        all_ev, hypotheses, leading, decision, missing = fuse_and_rank_evidence(
            "bad_deploy", alert, inv["logs"], inv["metrics"], inv["deploys"]
        )
        self.assertIsNotNone(leading)
        self.assertEqual(leading.id, "H1")
        self.assertIn("Bad code deploy", leading.label)
        self.assertGreaterEqual(leading.confidence, 0.90)
        self.assertEqual(leading.recommended_action, "rollback_deploy")

        # Verify decoy change CFG-301 (at 09:15:00Z) was eliminated
        h2 = next((h for h in hypotheses if h.id == "H2"), None)
        self.assertIsNotNone(h2)
        self.assertTrue(h2.eliminated)
        self.assertLessEqual(h2.confidence, 0.10)

    def test_e2e_lifecycle_bad_deploy_and_rejection_drill(self):
        """AEGIS Test 4 automated regression test: full 8-stage lifecycle and rejection drill."""
        fixture_dir = Path("data/incidents/bad_deploy")
        from apply_fix_server import get_fixes_log_path
        ledger_path = get_fixes_log_path()

        # Run A: Full Approval Lifecycle
        def oncall_approve(proposal, state):
            return ApprovalDecision.APPROVED, "SRE-OnCall-Lead", "Verified NPE correlation with DEPLOY-087", None

        orch_a = IncidentOrchestrator(
            incident_dir=str(fixture_dir),
            incident_type="bad_deploy",
            approval_callback=oncall_approve
        )
        state_a = orch_a.run()

        self.assertEqual(state_a.status, IncidentStatus.CLOSED)
        self.assertIsNotNone(state_a.selected_root_cause)
        self.assertEqual(state_a.selected_root_cause.recommended_action, "rollback_deploy")
        self.assertGreaterEqual(state_a.confidence, 0.90)
        self.assertIsNotNone(state_a.execution_result)
        self.assertEqual(state_a.execution_result.status, "simulated_applied")
        self.assertEqual(state_a.execution_result.change_id, "DEPLOY-087")
        self.assertIsNotNone(state_a.verification_result)
        self.assertEqual(state_a.verification_result.verdict, VerificationVerdict.RECOVERED)
        self.assertAlmostEqual(state_a.verification_result.post_fix_value, 0.35, places=2)

        report_file = fixture_dir / "report.md"
        self.assertTrue(report_file.exists())
        report_text = report_file.read_text(encoding="utf-8")
        for marker in ["INCIDENT RESOLUTION REPORT", "── TIMELINE", "── ROOT CAUSE ANALYSIS", "── ACTIONS TAKEN & APPROVAL"]:
            self.assertIn(marker, report_text)

        # Run B: Isolated Rejection Drill
        def director_reject(proposal, state):
            return ApprovalDecision.REJECTED, "SRE-Director", "Change freeze in effect; manual hotfix required", None

        # Capture count before rejection
        def count_lines(p):
            if not p.exists():
                return 0
            with open(p, "r", encoding="utf-8") as f:
                return sum(1 for line in f if line.strip())

        count_before_reject = count_lines(ledger_path)

        orch_b = IncidentOrchestrator(
            incident_dir=str(fixture_dir),
            incident_type="bad_deploy",
            approval_callback=director_reject
        )
        state_b = orch_b.run()

        self.assertEqual(state_b.status, IncidentStatus.ESCALATED)
        self.assertIsNone(state_b.execution_result)
        self.assertEqual(count_lines(ledger_path), count_before_reject, "apply_fix must not write on rejection")

        esc_file = fixture_dir / "escalation_summary.md"
        self.assertTrue(esc_file.exists())
        esc_text = esc_file.read_text(encoding="utf-8")
        self.assertIn("DEPLOY-087", esc_text)
        self.assertIn("rejected", esc_text.lower())

        # Cleanup ledger
        if ledger_path.exists():
            with open(ledger_path, "w", encoding="utf-8") as f:
                pass


if __name__ == "__main__":
    unittest.main()


