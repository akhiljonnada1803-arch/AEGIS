"""
tests/test_intel_mcp.py — Unit tests for the Incident Intel Guardrail MCP Server.

Validates:
1. recall_similar_incidents:
   - Valid scenario recall
   - Unknown incident handling
   - Ambiguous service error
2. validate_proposal:
   - Valid proposal passing all checks
   - Missing change_id on config/deploy action
   - Inconsistent proposal (e.g. revert_config for NullPointerException deploy incident)
   - Change ID not found in deploys.json
   - Ambiguous service error
3. get_runbook:
   - Valid runbook retrieval
   - Path-traversal rejection
   - Unknown pattern error
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from incident_intel_server import (
    recall_similar_incidents,
    validate_proposal,
    rank_root_causes,
    get_runbook,
    verify_fix,
)
from state import (
    get_causality_window_seconds,
    ONSET_WINDOW_DEPLOY_EXCEPTION_SECONDS,
    ONSET_WINDOW_CONFIG_POOL_SECONDS,
    ONSET_WINDOW_CONFIG_MEMORY_SECONDS,
    ONSET_WINDOW_DEFAULT_SECONDS,
)


class TestIncidentIntelServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.mkdtemp(prefix="intel_test_")
        cls.test_mem_file = Path(cls.temp_dir) / "test_memory.json"
        test_records = [
            {
                "signature": "db_conn_leak registration-api error_rate_pct",
                "incident_id": "IR-001",
                "top_cause": "Config change reduced connection pool",
                "fix_applied": "revert_config",
                "approver_edit": "Approved with rolling restart constraint",
                "outcome": "recovered",
                "service": "registration-api",
                "timestamp": "2026-11-22T07:39:53.308414+00:00",
            }
        ]
        with open(cls.test_mem_file, "w", encoding="utf-8") as f:
            json.dump(test_records, f)
        os.environ["MEMORY_STORE_PATH"] = str(cls.test_mem_file)

        cls.test_fixes_file = Path(cls.temp_dir) / "test_applied_fixes.jsonl"
        test_applied = [
            {
                "operation_id": "op-correct-deploy",
                "execution_id": "op-correct-deploy",
                "incident_id": "bad_deploy",
                "proposal_id": "PROP-TEST-1",
                "service": "checkout-api",
                "action": "rollback_deploy",
                "target": "checkout-api",
                "change_id": "DEPLOY-087",
                "mode": "SIMULATION",
            },
            {
                "operation_id": "op-wrong-deploy",
                "execution_id": "op-wrong-deploy",
                "incident_id": "bad_deploy",
                "proposal_id": "PROP-TEST-2",
                "service": "checkout-api",
                "action": "scale_down",
                "target": "checkout-api",
                "change_id": "",
                "mode": "SIMULATION",
            },
            {
                "operation_id": "op-partial-deploy",
                "execution_id": "op-partial-deploy",
                "incident_id": "bad_deploy",
                "proposal_id": "PROP-TEST-3",
                "service": "checkout-api",
                "action": "restart_service",
                "target": "checkout-api",
                "change_id": "",
                "mode": "SIMULATION",
            },
            {
                "operation_id": "op-correct-config",
                "execution_id": "op-correct-config",
                "incident_id": "db_conn_leak",
                "proposal_id": "PROP-TEST-4",
                "service": "registration-api",
                "action": "revert_config",
                "target": "registration-api",
                "change_id": "CFG-204",
                "mode": "SIMULATION",
            },
            {
                "operation_id": "op-missing-outcomes",
                "execution_id": "op-missing-outcomes",
                "incident_id": "empty_scenario",
                "proposal_id": "PROP-TEST-5",
                "service": "checkout-api",
                "action": "rollback_deploy",
                "target": "checkout-api",
                "change_id": "DEPLOY-087",
                "mode": "SIMULATION",
            },
        ]
        with open(cls.test_fixes_file, "w", encoding="utf-8") as f:
            for item in test_applied:
                f.write(json.dumps(item) + "\n")
        os.environ["APPLIED_FIXES_PATH"] = str(cls.test_fixes_file)

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("MEMORY_STORE_PATH", None)
        os.environ.pop("APPLIED_FIXES_PATH", None)
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    # 1. recall_similar_incidents tests
    def test_recall_valid_scenario(self):
        res = recall_similar_incidents("db_conn_leak")
        self.assertTrue(res.get("success"), f"Expected success: {res}")
        self.assertTrue(res.get("match_found"))
        self.assertIn("fix_applied", res)
        self.assertIn("similarity_score", res)
        self.assertGreaterEqual(res["similarity_score"], 0.45)

    def test_recall_unknown_incident(self):
        res = recall_similar_incidents("non_existent_incident_xyz")
        self.assertFalse(res.get("success"))
        self.assertIn("Incident not found", res.get("error", ""))

    def test_recall_ambiguous_service(self):
        res = recall_similar_incidents("registration-api")
        self.assertFalse(res.get("success"))
        self.assertIn("Ambiguous service", res.get("error", ""))

    # 2. validate_proposal tests
    def test_validate_proposal_valid_bad_deploy(self):
        res = validate_proposal(
            incident_id="bad_deploy",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )
        self.assertTrue(res.get("success"), f"Validation failed: {res}")
        self.assertEqual(res.get("status"), "passed")
        self.assertEqual(res.get("derived_dominant_error"), "NullPointerException")
        self.assertIsNotNone(res.get("delta_seconds"))

    def test_validate_proposal_valid_db_conn_leak(self):
        res = validate_proposal(
            incident_id="db_conn_leak",
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
        )
        self.assertTrue(res.get("success"), f"Validation failed: {res}")
        self.assertEqual(res.get("status"), "passed")
        self.assertEqual(res.get("derived_dominant_error"), "HikariPool")

    def test_validate_proposal_missing_change_id(self):
        res = validate_proposal(
            incident_id="bad_deploy",
            action="rollback_deploy",
            target="checkout-api",
            change_id="",  # missing
        )
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("status"), "failed")
        self.assertTrue(
            any("requires a change_id" in r for r in res.get("failed_reasons", []))
        )

    def test_validate_proposal_change_id_not_found(self):
        res = validate_proposal(
            incident_id="bad_deploy",
            action="rollback_deploy",
            target="checkout-api",
            change_id="NON_EXISTENT_DEPLOY_999",
        )
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("status"), "failed")
        self.assertTrue(
            any("not found in incident" in r for r in res.get("failed_reasons", []))
        )

    def test_validate_proposal_inconsistent_action(self):
        # Proposing revert_config for a NullPointerException deploy outage
        res = validate_proposal(
            incident_id="bad_deploy",
            action="revert_config",
            target="checkout-api",
            change_id="DEPLOY-087",
        )
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("status"), "failed")
        self.assertTrue(
            any("Pattern mismatch" in r for r in res.get("failed_reasons", []))
        )

    def test_validate_proposal_ambiguous_service(self):
        res = validate_proposal(
            incident_id="registration-api",
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
        )
        self.assertFalse(res.get("success"))
        self.assertIn("Ambiguous service", res.get("error", ""))

    def test_validate_proposal_action_specifications(self):
        # 1. rollback_deploy
        res_rb = validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087")
        self.assertTrue(res_rb.get("success"))
        self.assertEqual(res_rb.get("risk"), "high")
        self.assertIn("Rolling deployment termination", res_rb.get("blast_radius", ""))
        self.assertIn("Re-deploy target release artifact", res_rb.get("rollback_plan", [])[0])
        self.assertIsInstance(res_rb.get("preconditions"), list)

        # 2. revert_config
        res_rc = validate_proposal("db_conn_leak", "revert_config", "registration-api", "CFG-204")
        self.assertTrue(res_rc.get("success"))
        self.assertEqual(res_rc.get("risk"), "medium")
        self.assertIn("Brief connection reset", res_rc.get("blast_radius", ""))
        self.assertIn("Re-apply previous configuration", res_rc.get("rollback_plan", [])[0])
        self.assertIsInstance(res_rc.get("preconditions"), list)

        # 3. restart_service
        res_rs = validate_proposal("bad_deploy", "restart_service", "checkout-api")
        self.assertTrue(res_rs.get("success"))
        self.assertEqual(res_rs.get("risk"), "medium")
        self.assertIn("Transient restart disruption", res_rs.get("blast_radius", ""))
        self.assertIn("No rollback necessary", res_rs.get("rollback_plan", [])[0])
        self.assertIsInstance(res_rs.get("preconditions"), list)

        # 4. scale_down
        res_sd = validate_proposal("bad_deploy", "scale_down", "checkout-api")
        self.assertTrue(res_sd.get("success"))
        self.assertEqual(res_sd.get("risk"), "high")
        self.assertIn("Reduced processing capacity", res_sd.get("blast_radius", ""))
        self.assertIn("Restore replica count", res_sd.get("rollback_plan", [])[0])
        self.assertIsInstance(res_sd.get("preconditions"), list)

        # 5. unknown_action
        res_uk = validate_proposal("bad_deploy", "unknown_arbitrary_action", "checkout-api")
        self.assertTrue(res_uk.get("success"))
        self.assertIsNone(res_uk.get("risk"))
        self.assertIsNone(res_uk.get("blast_radius"))
        self.assertIsNone(res_uk.get("rollback_plan"))
        self.assertIsNone(res_uk.get("preconditions"))

    # 3. rank_root_causes tests for all 6 scenarios
    def test_rank_root_causes_all_scenarios(self):
        # Families with templates
        # (a) db_conn_leak
        r_db = rank_root_causes("db_conn_leak")
        self.assertTrue(r_db.get("success"))
        self.assertTrue(r_db.get("templates_available"))
        self.assertIsNotNone(r_db.get("leading_cause"))
        self.assertGreater(r_db.get("leading_confidence", 0), 0.5)
        self.assertTrue(len(r_db.get("ranked_hypotheses", [])) > 0)
        self.assertTrue(len(r_db.get("eliminated_hypotheses", [])) > 0)
        self.assertIn("supporting_evidence", r_db["ranked_hypotheses"][0])
        self.assertIn("elimination_reason", r_db["eliminated_hypotheses"][0])

        # (b) db_conn_leak_repeat
        r_dbr = rank_root_causes("db_conn_leak_repeat")
        self.assertTrue(r_dbr.get("success"))
        self.assertTrue(r_dbr.get("templates_available"))
        self.assertIsNotNone(r_dbr.get("leading_cause"))

        # (c) bad_deploy
        r_bd = rank_root_causes("bad_deploy")
        self.assertTrue(r_bd.get("success"))
        self.assertTrue(r_bd.get("templates_available"))
        self.assertIsNotNone(r_bd.get("leading_cause"))
        self.assertTrue(len(r_bd.get("ranked_hypotheses", [])) > 0)

        # (d) memory_leak
        r_ml = rank_root_causes("memory_leak")
        self.assertTrue(r_ml.get("success"))
        self.assertTrue(r_ml.get("templates_available"))
        self.assertIsNotNone(r_ml.get("leading_cause"))
        self.assertTrue(len(r_ml.get("ranked_hypotheses", [])) > 0)

        # Families without templates
        # (e) decoy_deploy
        r_dd = rank_root_causes("decoy_deploy")
        self.assertTrue(r_dd.get("success"))
        self.assertFalse(r_dd.get("templates_available"))
        self.assertIn("No diagnostic hypothesis templates available", r_dd.get("message", ""))
        self.assertEqual(r_dd.get("decision"), "evaluate_directly")
        self.assertEqual(r_dd.get("ranked_hypotheses"), [])
        self.assertEqual(r_dd.get("eliminated_hypotheses"), [])

        # (f) retry_path
        r_rp = rank_root_causes("retry_path")
        self.assertTrue(r_rp.get("success"))
        self.assertFalse(r_rp.get("templates_available"))
        self.assertIn("No diagnostic hypothesis templates available", r_rp.get("message", ""))
        self.assertEqual(r_rp.get("decision"), "evaluate_directly")
        self.assertEqual(r_rp.get("ranked_hypotheses"), [])
        self.assertEqual(r_rp.get("eliminated_hypotheses"), [])

    # 3. get_runbook tests
    def test_get_runbook_valid(self):
        res = get_runbook("bad_deploy")
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("runbook"), "SKILL_bad_deploy.md")
        self.assertIn("# Runbook: Bad Code Deploy", res.get("content", ""))

        res_npe = get_runbook("NullPointerException")
        self.assertTrue(res_npe.get("success"))
        self.assertEqual(res_npe.get("runbook"), "SKILL_bad_deploy.md")

    def test_get_runbook_path_traversal(self):
        res = get_runbook("../../etc/passwd")
        self.assertFalse(res.get("success"))
        self.assertIn("Path traversal rejected", res.get("error", ""))

        res_win = get_runbook("..\\..\\Windows\\System32")
        self.assertFalse(res_win.get("success"))
        self.assertIn("Path traversal rejected", res_win.get("error", ""))

    def test_resolve_incident_path_traversal(self):
        from evidence_mcp_server import _resolve_incident_path, search_logs
        p, err = _resolve_incident_path("../../etc/passwd")
        self.assertIsNone(p)
        self.assertIn("Security violation", str(err))

        res = search_logs("../../Windows/System32")
        self.assertFalse(res.get("success"))
        self.assertIn("Security violation", str(res.get("error")))

    def test_get_runbook_unknown(self):
        res = get_runbook("completely_unknown_pattern_12345")
        self.assertFalse(res.get("success"))
        self.assertIn("No runbook found", res.get("error", ""))

    # 4. verify_fix tests (Part B)
    def test_verify_fix_unknown_operation_id(self):
        res = verify_fix("bad_deploy", "non_existent_op_uuid_12345")
        self.assertFalse(res.get("success"))
        self.assertIn("Operation ID not found", res.get("error", ""))

    def test_verify_fix_correct(self):
        res = verify_fix("bad_deploy", "op-correct-deploy")
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("verdict"), "recovered")
        self.assertEqual(res.get("post_fix_value"), 0.35)
        self.assertLess(res.get("post_fix_value"), res.get("threshold"))

    def test_verify_fix_wrong(self):
        res = verify_fix("bad_deploy", "op-wrong-deploy")
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("verdict"), "still_failing")
        self.assertGreater(res.get("post_fix_value"), res.get("threshold"))

    def test_verify_fix_partial(self):
        res = verify_fix("bad_deploy", "op-partial-deploy")
        self.assertTrue(res.get("success"))
        self.assertEqual(res.get("verdict"), "partially_recovered")

    def test_verify_fix_missing_outcomes(self):
        import evidence_mcp_server
        from unittest.mock import patch

        # Point to a temporary contained scenario directory without outcomes.json
        empty_dir = Path(self.temp_dir) / "empty_scenario"
        empty_dir.mkdir(parents=True, exist_ok=True)
        with open(empty_dir / "alert.json", "w", encoding="utf-8") as f:
            json.dump({"incident_id": "TEST-NO-OUTCOMES", "service": "checkout-api"}, f)
        with patch.object(evidence_mcp_server, "DATA_DIR", Path(self.temp_dir)):
            res = verify_fix("empty_scenario", "op-missing-outcomes")
        self.assertFalse(res.get("success"))
        self.assertIn("Outcomes model file missing", res.get("error", ""))

    def test_verify_fix_no_file_written(self):
        # Ensure verify_fix is strictly read-only: records file hashes before and after
        outcomes_p = Path("data/incidents/bad_deploy/outcomes.json")
        h_before = outcomes_p.read_bytes()
        fixes_before = self.test_fixes_file.read_bytes()

        res = verify_fix("bad_deploy", "op-correct-deploy")
        self.assertTrue(res.get("success"))

        self.assertEqual(outcomes_p.read_bytes(), h_before)
        self.assertEqual(self.test_fixes_file.read_bytes(), fixes_before)

    # 5. Onset Window Heuristics Boundary Tests (Part D)
    def test_window_heuristic_boundaries(self):
        # (a) deploy + exception: 300s
        self.assertEqual(
            get_causality_window_seconds("deploy", "NullPointerException"),
            ONSET_WINDOW_DEPLOY_EXCEPTION_SECONDS
        )
        self.assertEqual(
            get_causality_window_seconds("code_deploy", "5xx_server_error"),
            300
        )

        # (b) config change + pool/timeout: 900s
        self.assertEqual(
            get_causality_window_seconds("config_change", "HikariPool-1 connection timeout"),
            ONSET_WINDOW_CONFIG_POOL_SECONDS
        )
        self.assertEqual(
            get_causality_window_seconds("config", "connection pool exhausted"),
            900
        )

        # (c) config change + OOM/memory: 14400s
        self.assertEqual(
            get_causality_window_seconds("config_change", "OutOfMemoryError: GC overhead limit"),
            ONSET_WINDOW_CONFIG_MEMORY_SECONDS
        )
        self.assertEqual(
            get_causality_window_seconds("config", "heap memory leak"),
            14400
        )

        # (d) default fallback: 600s
        self.assertEqual(
            get_causality_window_seconds("unknown_type", "generic error"),
            ONSET_WINDOW_DEFAULT_SECONDS
        )
        self.assertEqual(
            get_causality_window_seconds(None, None),
            600
        )

    def test_record_incident_resolution_and_evidence_hooks(self):
        from incident_intel_server import record_incident_resolution
        from evidence_mcp_server import search_logs, query_metrics
        import apply_fix_server

        bad_rec = record_incident_resolution("IR-999", "checkout-api", "Bad deploy", "rollback_deploy", outcome="still_failing")
        self.assertFalse(bad_rec["success"])

        to_res = query_metrics("db_conn_leak", inject_timeout=True)
        self.assertFalse(to_res["success"])
        self.assertEqual(to_res["status"], "timeout")

        raw_res = search_logs("bad_deploy", raw_window=True)
        self.assertTrue(raw_res["success"])
        self.assertIn("raw_window_lines", raw_res)
        self.assertGreater(raw_res["raw_line_count"], 0)

        # Stateful synthetic runtime transition via apply_fix -> verify_fix -> record_incident_resolution & post_fix query_metrics
        from unittest import mock
        with mock.patch.dict(os.environ, {
            "VALIDATIONS_PATH": str(Path(self.temp_dir) / "test_validations.jsonl"),
            "APPROVAL_STORE_PATH": str(Path(self.temp_dir) / "test_approvals.db"),
        }):
            val = validate_proposal("bad_deploy", action="rollback_deploy", target="checkout-api", change_id="DEPLOY-087", proposal_id="PROP-STATE-1")
            self.assertEqual(val["status"], "passed")
            from state import issue_approval_token
            tok = issue_approval_token("bad_deploy", "PROP-STATE-1", "rollback_deploy", "checkout-api", "DEPLOY-087", approval_id="APR-STATE-1")
            app_res = apply_fix_server.apply_fix(
                action="rollback_deploy",
                target="checkout-api",
                change_id="DEPLOY-087",
                incident_id="bad_deploy",
                proposal_id="PROP-STATE-1",
                approval_token=tok,
            )
            self.assertEqual(app_res["status"], "simulated_applied", app_res)
            ver_res = verify_fix("bad_deploy", app_res["operation_id"])
            self.assertEqual(ver_res["verification_source"], "stateful_synthetic_telemetry")

            ok_rec = record_incident_resolution(
                "bad_deploy",
                "checkout-api",
                "Bad code deploy",
                "rollback_deploy",
                approver_edit="Canary first",
                operation_id=app_res["operation_id"],
                proposal_id="PROP-STATE-1",
            )
            self.assertTrue(ok_rec["success"])
            self.assertTrue(ok_rec["saved"])

            recalled = recall_similar_incidents("bad_deploy")
            self.assertTrue(recalled["match_found"])
            self.assertIsNotNone(recalled.get("fast_path_hint"))

            post_m = query_metrics("bad_deploy", post_fix=True)
            self.assertTrue(post_m["post_fix"])
            self.assertEqual(post_m["verdict"], "recovered")


if __name__ == "__main__":
    unittest.main()

