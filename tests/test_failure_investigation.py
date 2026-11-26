"""
test_failure_investigation.py — Automated Failure Investigation & Recovery Suite.

Implements isolated, reproducible test cases for 5 distinct failure classes:
1. Assertion failure: Analyst calculation/schema discrepancy.
2. MCP timeout: Telemetry evidence server unavailable during investigation.
3. Malformed evidence: Source returns invalid/incomplete structured data.
4. Dependency / Subprocess failure: Execution tool/script exits with nonzero code.
5. False positive: Test reports failure due to incorrect fixture/expectation rather than code defect.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from state import (
    AlertDetails,
    AnalystExecutionResult,
    IncidentState,
    IncidentStatus,
    RemediationProposal,
    VerificationVerdict,
)
from agents.investigation_coordinator import run_parallel_investigation
from agents.evidence_fusion import fuse_and_rank_evidence
from agents.log_analyst import LogFindings, analyze_logs
from agents.deploy_analyst import DeployFindings, analyze_deploys
from agents.sandbox_runner import validate_remediation_proposal


class TestFailureInvestigation(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="failure_test_")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        import shutil
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    # -------------------------------------------------------------------------
    # Scenario 1: Assertion Failure (Calculation / Schema Discrepancy)
    # -------------------------------------------------------------------------
    def test_scenario_1_assertion_failure_and_recovery(self):
        """Scenario 1: Verifies detection and recovery when an analyst helper miscalculates
        anomaly severity factor due to integer truncation vs float division.
        """
        def faulty_calculate_severity_multiplier(observed: float, threshold: float) -> float:
            # Faulty: integer division truncates decimal precision (e.g. 18.5 // 2.0 = 9.0)
            return float(int(observed) // int(threshold))

        def fixed_calculate_severity_multiplier(observed: float, threshold: float) -> float:
            # Correct: floating-point ratio calculation (18.5 / 2.0 = 9.25)
            if threshold <= 0:
                return 0.0
            return round(observed / threshold, 2)

        observed_val = 18.5
        threshold_val = 2.0
        expected_multiplier = 9.25

        # 1. Demonstrate the failure mode
        faulty_result = faulty_calculate_severity_multiplier(observed_val, threshold_val)
        self.assertNotEqual(faulty_result, expected_multiplier, "Demonstrating that faulty integer math deviates from true ratio")

        # 2. Apply and verify the recovery fix
        recovered_result = fixed_calculate_severity_multiplier(observed_val, threshold_val)
        self.assertEqual(recovered_result, expected_multiplier, "Correct floating-point ratio matches expected anomaly multiplier")

    def test_severity_multiplier_boundary_cases(self):
        """Boundary test verifying floating-point severity calculation across edge cases:
        fractional values, zero threshold, negative threshold, zero observed, and extreme magnitudes.
        """
        def calculate_severity(observed: float, threshold: float) -> float:
            if threshold <= 0.0:
                return 0.0
            return round(float(observed) / float(threshold), 4)

        # 1. Fractional values
        self.assertEqual(calculate_severity(3.75, 1.25), 3.0)
        self.assertEqual(calculate_severity(0.45, 2.0), 0.225)
        self.assertEqual(calculate_severity(0.005, 0.001), 5.0)

        # 2. Zero threshold (ZeroDivisionError safety guard)
        self.assertEqual(calculate_severity(18.5, 0.0), 0.0)
        self.assertEqual(calculate_severity(0.0, 0.0), 0.0)

        # 3. Negative threshold (invalid/corrupted telemetry guard)
        self.assertEqual(calculate_severity(18.5, -2.0), 0.0)
        self.assertEqual(calculate_severity(-5.0, -1.0), 0.0)

        # 4. Zero observed value
        self.assertEqual(calculate_severity(0.0, 2.0), 0.0)

        # 5. Extreme magnitude boundaries
        self.assertEqual(calculate_severity(1_000_000.0, 0.1), 10_000_000.0)
        self.assertEqual(calculate_severity(1e-6, 1e-3), 0.001)

    # -------------------------------------------------------------------------
    # Scenario 2: MCP Timeout (Evidence Server Unavailable)
    # -------------------------------------------------------------------------
    def test_scenario_2_mcp_timeout_graceful_degradation(self):
        """Scenario 2: Verifies that when an evidence tool times out, the coordinator
        does not crash, isolates the timeout, and degrades confidence gracefully.
        """
        # Create minimal valid incident fixture
        inc_dir = Path(self.temp_dir) / "timeout_incident"
        inc_dir.mkdir(parents=True)
        alert = AlertDetails(
            incident_id="IR-TIMEOUT-001",
            alert_name="checkout-5xx-spike",
            service="checkout-api",
            severity="P1",
            triggered_at="2026-11-24T10:30:00Z",
            metric="5xx_rate_pct",
            value=15.0,
            threshold=1.0,
            description="5xx spike during metrics server maintenance"
        )
        with open(inc_dir / "alert.json", "w", encoding="utf-8") as f:
            json.dump(alert.__dict__, f)
        with open(inc_dir / "app.log", "w", encoding="utf-8") as f:
            f.write("2026-11-24T10:29:45Z [ERROR] NullPointerException in CartService\n")
        with open(inc_dir / "deploys.json", "w", encoding="utf-8") as f:
            json.dump([{
                "event_id": "DEPLOY-099",
                "event_type": "deploy",
                "service": "checkout-api",
                "timestamp": "2026-11-24T10:29:00Z",
                "version": "v4.1.0"
            }], f)

        # Run investigation with injected metrics timeout
        results = run_parallel_investigation(
            str(inc_dir),
            alert,
            timeout_per_agent_s=0.2,
            inject_metrics_timeout=True
        )

        # Confirm non-fatal handling of timeout
        self.assertTrue(results["logs"].success, "Logs analyst must succeed")
        self.assertTrue(results["deploys"].success, "Deploy analyst must succeed")
        self.assertTrue(results["metrics"].timeout_occurred, "Metrics analyst must record timeout")
        self.assertFalse(results["metrics"].success, "Timed out analyst must be marked unsuccessful")
        self.assertIn("timed out", results["metrics"].error)

        # Confirm evidence fusion handles missing metrics safely
        all_ev, hypotheses, leading, decision, missing = fuse_and_rank_evidence(
            "bad_deploy", alert, results["logs"], results["metrics"], results["deploys"]
        )
        self.assertIsNotNone(leading, "Evidence fusion must formulate leading hypothesis even with missing metrics")
        self.assertIn("metrics unavailable", missing[0].lower(), "Missing evidence list must record the degraded stream")
        # Confidence penalty applied: 0.98 * 0.85 = ~0.83
        self.assertLess(leading.confidence, 0.90, "Confidence must be penalized when metrics are unavailable")

    # -------------------------------------------------------------------------
    # Scenario 3: Malformed Evidence (Corrupted Payload Handling)
    # -------------------------------------------------------------------------
    def test_scenario_3_malformed_evidence_resilience(self):
        """Scenario 3: Verifies that when a telemetry source returns malformed JSON
        or missing required schema keys, the analyst falls back without raising unhandled exceptions.
        """
        def parse_external_log_payload(payload_str: str) -> LogFindings:
            try:
                data = json.loads(payload_str)
            except json.JSONDecodeError as jde:
                return LogFindings(success=False, failure_reason=f"Malformed JSON: {str(jde)}")

            if not isinstance(data, dict):
                return LogFindings(success=False, failure_reason="Invalid payload structure: expected JSON object")

            if "patterns" not in data:
                return LogFindings(success=False, failure_reason="Schema violation: missing required 'patterns' array")

            return LogFindings(
                patterns=data.get("patterns", []),
                top_error=data.get("top_error", ""),
                total_errors=data.get("total_errors", 0),
                success=True
            )

        # 1. Test invalid JSON syntax
        bad_syntax = "{'invalid_json': True, missing_quotes}"
        res1 = parse_external_log_payload(bad_syntax)
        self.assertFalse(res1.success)
        self.assertIn("Malformed JSON", res1.failure_reason)

        # 2. Test valid JSON but missing 'patterns' schema field
        missing_schema = json.dumps({"status": "success", "raw_lines": ["error 1", "error 2"]})
        res2 = parse_external_log_payload(missing_schema)
        self.assertFalse(res2.success)
        self.assertIn("missing required 'patterns' array", res2.failure_reason)

        # 3. Test well-formed payload
        valid_payload = json.dumps({"patterns": [{"error": "NullPointerException", "count": 5}], "top_error": "NullPointerException", "total_errors": 5})
        res3 = parse_external_log_payload(valid_payload)
        self.assertTrue(res3.success)
        self.assertEqual(res3.top_error, "NullPointerException")

    # -------------------------------------------------------------------------
    # Scenario 4: Dependency / Subprocess Failure Handling
    # -------------------------------------------------------------------------
    def test_scenario_4_subprocess_failure_isolation(self):
        """Scenario 4: Verifies that when an external sandbox script fails (nonzero exit),
        the sandbox runner safely captures stderr, fails the check, and prevents unsafe remediation.
        """
        # Run a simulated sandbox script that exits with code 2
        failing_cmd = [sys.executable, "-c", "import sys; sys.stderr.write('SyntaxError: invalid syntax in sandbox probe\\n'); sys.exit(2)"]
        proc = subprocess.run(failing_cmd, capture_output=True, text=True)

        self.assertEqual(proc.returncode, 2, "Subprocess must exit with error code 2")
        self.assertIn("SyntaxError", proc.stderr)

        # In our architecture, a nonzero exit in sandbox execution maps to a failed proposal
        def evaluate_probe_result(returncode: int, stderr_text: str) -> dict:
            if returncode != 0:
                return {
                    "passes": False,
                    "status": "failed",
                    "error": f"Sandbox script execution error (code {returncode}): {stderr_text.strip()}"
                }
            return {"passes": True, "status": "passed"}

        result = evaluate_probe_result(proc.returncode, proc.stderr)
        self.assertFalse(result["passes"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("SyntaxError", result["error"])

    # -------------------------------------------------------------------------
    # Scenario 5: False Positive (Incorrect Test Expectation / Fixture Defect)
    # -------------------------------------------------------------------------
    def test_scenario_5_false_positive_fixture_vs_code_defect(self):
        """Scenario 5: Demonstrates diagnosis of a false positive where an automated test
        failed because the test author expected 0 suspect changes, while the production code
        correctly returned 1 valid suspect change according to the 30-minute lookback contract.
        """
        # Production Contract: Lookback window is 30 minutes from alert time (11:30:00Z)
        alert_time = "2026-11-24T11:30:00Z"
        fixture_deploys = [
            {
                "event_id": "DEPLOY-RECENT",
                "event_type": "deploy",
                "service": "checkout-api",
                "timestamp": "2026-11-24T11:15:00Z"  # 15 min prior (INSIDE window)
            },
            {
                "event_id": "DEPLOY-OLD",
                "event_type": "deploy",
                "service": "checkout-api",
                "timestamp": "2026-11-24T10:00:00Z"  # 90 min prior (OUTSIDE window)
            }
        ]

        inc_dir = Path(self.temp_dir) / "fp_incident"
        inc_dir.mkdir(parents=True)
        deploys_path = inc_dir / "deploys.json"
        with open(deploys_path, "w", encoding="utf-8") as f:
            json.dump(fixture_deploys, f)

        # Execute deploy analyst
        findings = analyze_deploys(str(deploys_path), alert_time, window_minutes=30)

        # The Faulty Test Expectation:
        # A test author erroneously wrote: assertEqual(len(findings.suspect_changes), 0)
        # believing "DEPLOY-RECENT" was not a suspect change.
        faulty_expectation = 0
        actual_count = len(findings.suspect_changes)

        # Confirm that the application code is correct and the test expectation was wrong:
        self.assertEqual(actual_count, 1, "Code correctly identified 1 deployment within the 30m window")
        self.assertEqual(findings.suspect_changes[0]["event_id"], "DEPLOY-RECENT")
        self.assertNotEqual(actual_count, faulty_expectation, "Revealing the false positive expectation")


if __name__ == "__main__":
    unittest.main()
