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
                    action="restart_service",
                    target=proposal.target,
                    change_id=proposal.change_id,
                    description="Restart service instead of config revert",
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
            approval_status=HumanApprovalRecord(decision=ApprovalDecision.APPROVED, approver="Lead")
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


if __name__ == "__main__":
    unittest.main()


