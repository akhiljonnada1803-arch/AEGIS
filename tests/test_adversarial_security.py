#!/usr/bin/env python3
"""
tests/test_adversarial_security.py
Independent adversarial verification of AEGIS Backend & AI Agents:
1. Approval security
2. Validation integrity
3. Verification reliability
4. Authentication
5. Privacy & redaction
6. Failure handling
7. Dashboard integration
"""

import asyncio
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from state import (
    AlertDetails,
    ApprovalDecision,
    HumanApprovalRecord,
    IncidentState,
    IncidentStatus,
    RemediationProposal,
    VerificationVerdict,
    sanitize_evidence_text,
)
from agents.orchestrator import IncidentOrchestrator
from agents.remediation_executor import execute_approved_remediation
from agents.verifier import verify_remediation
from agents.report_writer import write_report_from_state
from apply_fix_server import BearerAuthMiddleware as ActionsBearer, apply_fix
from evidence_mcp_server import BearerAuthMiddleware as EvidenceBearer, search_logs
from incident_intel_server import BearerAuthMiddleware as IntelBearer, validate_proposal, verify_fix
from mcp_client import MCPClientConfig, MCPClientManager, MCPConnectionConfig
from memory.memory_store import MemoryStore
from web.server import BackendSessionManager


class TestAdversarialSecurity(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.fixes_path = self.temp_path / "applied_fixes.jsonl"
        self.validations_path = self.temp_path / "validations.jsonl"
        self.memory_path = self.temp_path / "memory.json"
        self.memory_path.write_text("[]", encoding="utf-8")

        self._orig_env = {
            k: os.environ.get(k)
            for k in ("ENFORCE_VALIDATION", "APPLIED_FIXES_PATH", "VALIDATIONS_PATH", "MEMORY_STORE_PATH")
        }
        os.environ["ENFORCE_VALIDATION"] = "1"
        os.environ["APPLIED_FIXES_PATH"] = str(self.fixes_path)
        os.environ["VALIDATIONS_PATH"] = str(self.validations_path)
        os.environ["MEMORY_STORE_PATH"] = str(self.memory_path)

        self.alert = AlertDetails(
            incident_id="IR-003",
            alert_name="checkout-api-5xx-error-rate-high",
            service="checkout-api",
            severity="P1",
            triggered_at="2026-11-20T11:30:00Z",
            metric="5xx_rate_pct",
            value=15.2,
            threshold=1.0,
            description="5xx spike",
        )
        self.proposal = RemediationProposal(
            action_id="FIX-ADV-001",
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
            description="Rollback DEPLOY-087",
            reason="NPE after deploy",
            risk="high",
        )

    def tearDown(self):
        for k, v in self._orig_env.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        self.temp_dir.cleanup()

    # 1. Approval Security
    def test_01_approval_security_blocks_unapproved_and_rejected(self):
        # Pending
        st_pending = IncidentState("IR-003", self.alert, "P1", status=IncidentStatus.AWAITING_HUMAN_APPROVAL)
        ok_p, rec_p = execute_approved_remediation(st_pending, self.proposal)
        self.assertFalse(ok_p)
        self.assertEqual(rec_p.status, "blocked")

        # Rejected
        st_rej = IncidentState("IR-003", self.alert, "P1", status=IncidentStatus.REJECTED)
        st_rej.approval_status = HumanApprovalRecord(decision=ApprovalDecision.REJECTED, approver="SRE", decision_reason="No")
        ok_r, rec_r = execute_approved_remediation(st_rej, self.proposal)
        self.assertFalse(ok_r)
        self.assertEqual(rec_r.status, "blocked")
        self.assertFalse(self.fixes_path.exists())

    def test_02_web_cannot_bypass_approval_via_set_step(self):
        mgr = BackendSessionManager()
        mgr.set_step(5)
        res = mgr.submit_decision("approve")
        self.assertFalse(res["ok"])
        self.assertFalse(self.fixes_path.exists())

    def test_03_direct_apply_fix_blocked_without_validation_under_enforce(self):
        res = apply_fix(action="rollback_deploy", target="checkout-api", change_id="DEPLOY-087", reason="direct call")
        self.assertEqual(res["status"], "rejected")
        self.assertFalse(self.fixes_path.exists())

    # 2. Validation Integrity
    def test_04_validation_sha256_rejects_missing_corrupt_stale_and_wrong_action(self):
        # Missing
        r1 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "no val")
        self.assertEqual(r1["status"], "rejected")

        # Corrupt/invalid JSONL line
        self.validations_path.write_text("{corrupt_json\n", encoding="utf-8")
        r2 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "corrupt val")
        self.assertEqual(r2["status"], "rejected")

        # Valid for rollback_deploy, attempt different action restart_service
        v = validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087")
        self.assertEqual(v["status"], "passed")
        r3 = apply_fix("restart_service", "checkout-api", "DEPLOY-087", "wrong action")
        self.assertEqual(r3["status"], "rejected")

        # Stale (>600s)
        key_sha = hashlib.sha256(b"bad_deploy|PROP-STALE|restart_service|checkout-api|").hexdigest()
        stale_rec = {
            "sha256": key_sha,
            "incident_id": "bad_deploy",
            "proposal_id": "PROP-STALE",
            "status": "passed",
            "timestamp": time.time() - 700,
            "action": "restart_service",
            "target": "checkout-api",
            "change_id": "",
        }
        self.validations_path.write_text(json.dumps(stale_rec) + "\n", encoding="utf-8")
        r4 = apply_fix("restart_service", "checkout-api", "", "stale", incident_id="bad_deploy", proposal_id="PROP-STALE")
        self.assertEqual(r4["status"], "rejected")
        self.assertIn("stale", r4["reason"].lower())

    # 3. Verification Reliability
    def test_05_verification_outcomes_and_missing_outcomes_behavior(self):
        # Recovered (bad_deploy)
        v_rec = verify_remediation(self.proposal, incident_dir="data/incidents/bad_deploy")
        self.assertEqual(v_rec.verdict, VerificationVerdict.RECOVERED)

        # Partially recovered (retry_path revert_config)
        p_cfg = RemediationProposal("F-2", "revert_config", "registration-api", "CFG-221", "revert", "pool", "medium")
        v_part = verify_remediation(p_cfg, incident_dir="data/incidents/retry_path")
        self.assertEqual(v_part.verdict, VerificationVerdict.PARTIALLY_RECOVERED)

        # Still failing (default outcome on unknown action)
        p_unk = RemediationProposal("F-3", "scale_down", "checkout-api", "DEPLOY-087", "scale", "test", "high")
        v_fail = verify_remediation(p_unk, incident_dir="data/incidents/bad_deploy")
        self.assertEqual(v_fail.verdict, VerificationVerdict.STILL_FAILING)

        # Missing outcomes.json (stress_test_10k): MUST fail closed (VERIFICATION_FAILED, never RECOVERED)
        v_miss = verify_remediation(self.proposal, incident_dir="data/incidents/stress_test_10k")
        self.assertEqual(v_miss.verdict, VerificationVerdict.VERIFICATION_FAILED)
        self.assertNotEqual(v_miss.verdict, VerificationVerdict.RECOVERED)

        # verify_fix MCP tool rejects missing operation_id or unknown operation_id
        vf_missing = verify_fix("bad_deploy", "nonexistent-op-id")
        self.assertFalse(vf_missing["success"])

    def test_10_cross_incident_and_cross_proposal_validation_reuse_blocked(self):
        """Fix 1 regression: validation records cannot be reused across incidents or proposals."""
        v = validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id="PROP-A")
        self.assertEqual(v["status"], "passed")

        # Cross-incident reuse blocked
        r_inc = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "reuse", incident_id="decoy_deploy", proposal_id="PROP-A")
        self.assertEqual(r_inc["status"], "rejected")

        # Cross-proposal reuse blocked
        r_prop = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "reuse", incident_id="bad_deploy", proposal_id="PROP-B")
        self.assertEqual(r_prop["status"], "rejected")

        # Duplicate/replayed proposal_id blocked after first execution
        from state import issue_approval_token
        tok = issue_approval_token("bad_deploy", "PROP-A", "rollback_deploy", "checkout-api", "DEPLOY-087")
        r_ok = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "valid", incident_id="bad_deploy", proposal_id="PROP-A", approval_token=tok)
        self.assertEqual(r_ok["status"], "simulated_applied")
        r_dup = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "replay", incident_id="bad_deploy", proposal_id="PROP-A", approval_token=tok)
        self.assertEqual(r_dup["status"], "rejected")
        self.assertIn("Duplicate/replayed", r_dup["reason"])

    def test_11_strict_approval_binding_replay_and_replanning(self):
        """Fix 2 regression: approval ID mismatch, cross-incident approval, replay, and replanning."""
        # Approval ID mismatch
        st1 = IncidentState("IR-003", self.alert, "P1", status=IncidentStatus.APPROVED)
        st1.approval_status = HumanApprovalRecord(
            decision=ApprovalDecision.APPROVED, approver="SRE", original_action_id="FIX-OTHER", incident_id="IR-003"
        )
        ok1, rec1 = execute_approved_remediation(st1, self.proposal)
        self.assertFalse(ok1)
        self.assertEqual(rec1.status, "blocked")
        self.assertIn("action_id mismatch", rec1.error)

        # Cross-incident approval
        st2 = IncidentState("IR-003", self.alert, "P1", status=IncidentStatus.APPROVED)
        st2.approval_status = HumanApprovalRecord(
            decision=ApprovalDecision.APPROVED, approver="SRE", original_action_id=self.proposal.action_id, incident_id="IR-999"
        )
        ok2, rec2 = execute_approved_remediation(st2, self.proposal)
        self.assertFalse(ok2)
        self.assertEqual(rec2.status, "blocked")
        self.assertIn("Cross-incident", rec2.error)

        # Approval replay blocked after first use
        validate_proposal("IR-003", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id=self.proposal.action_id)
        st3 = IncidentState("IR-003", self.alert, "P1", status=IncidentStatus.APPROVED)
        st3.approval_status = HumanApprovalRecord(
            decision=ApprovalDecision.APPROVED, approver="SRE", original_action_id=self.proposal.action_id, incident_id="IR-003"
        )
        ok3a, _ = execute_approved_remediation(st3, self.proposal)
        self.assertTrue(ok3a)
        ok3b, rec3b = execute_approved_remediation(st3, self.proposal)
        self.assertFalse(ok3b)
        self.assertEqual(rec3b.status, "blocked")
        self.assertIn("replay", rec3b.error.lower())

        # Replanning invalidates previous approval (requires 2nd approval call on retry)
        approvals = []
        def approve_cb(prop, state):
            approvals.append(prop.action_id)
            return ApprovalDecision.APPROVED, "SRE", "ok", None

        orch = IncidentOrchestrator(
            incident_dir="data/incidents/retry_path",
            incident_type="db_conn_leak",
            approval_callback=approve_cb,
            max_retries=1,
        )
        st_retry = orch.run()
        self.assertEqual(st_retry.status, IncidentStatus.CLOSED)
        self.assertEqual(len(approvals), 2)
        self.assertNotEqual(approvals[0], approvals[1])

    def test_12_fail_closed_verification_malformed_and_contradictory(self):
        """Fix 3 regression: malformed outcomes.json, contradictory evidence, and tool success with failure."""
        inc = self.temp_path / "inc_bad_out"
        inc.mkdir()

        # Malformed JSON
        (inc / "outcomes.json").write_text("{not_valid_json", encoding="utf-8")
        v_mal = verify_remediation(self.proposal, incident_dir=str(inc))
        self.assertEqual(v_mal.verdict, VerificationVerdict.VERIFICATION_FAILED)

        # Contradictory: verdict='recovered' but post_fix_value >= threshold
        (inc / "outcomes.json").write_text(json.dumps({
            "metric": "5xx_rate_pct",
            "threshold": 2.0,
            "outcomes": [{"action": "rollback_deploy", "change_id": "DEPLOY-087", "post_fix_value": 18.5, "verdict": "recovered"}],
        }), encoding="utf-8")
        v_contra = verify_remediation(self.proposal, incident_dir=str(inc))
        self.assertEqual(v_contra.verdict, VerificationVerdict.VERIFICATION_FAILED)
        self.assertIn("Contradictory", v_contra.details)

        # Tool success with actual service failure -> orchestrator must NOT close as RESOLVED/CLOSED
        orch = IncidentOrchestrator(
            incident_dir="data/incidents/bad_deploy",
            incident_type="bad_deploy",
            approval_callback=lambda p, s: (ApprovalDecision.APPROVED, "SRE", "ok", None),
            force_verification_verdict=VerificationVerdict.STILL_FAILING,
            max_retries=0,
        )
        st_fail = orch.run()
        self.assertEqual(st_fail.status, IncidentStatus.ESCALATED)

    def test_13_trueforge_contract_and_schema_compatibility(self):
        """Verify TrueForge manifest and MCP tool schemas support incident_id, proposal_id, and target_service."""
        import inspect
        manifest = json.loads(Path("config/trueforge/agent_manifest.json").read_text(encoding="utf-8"))
        instr = manifest["manifest"]["instructions"]
        for req in ("proposal_id", "incident_id", "validate_proposal", "apply_fix", "verify_fix", "UNTRUSTED DATA"):
            self.assertIn(req, instr)

        vp_params = set(inspect.signature(validate_proposal).parameters.keys())
        af_params = set(inspect.signature(apply_fix).parameters.keys())
        for p in ("incident_id", "proposal_id", "action", "target", "target_service", "change_id"):
            self.assertIn(p, vp_params)
            self.assertIn(p, af_params)

        # Legitimate call using target_service alias passes validation and execution
        from state import issue_approval_token
        v = validate_proposal(
            incident_id="bad_deploy",
            proposal_id="PROP-TF-1",
            action="rollback_deploy",
            target_service="checkout-api",
            change_id="DEPLOY-087",
        )
        self.assertEqual(v["status"], "passed")
        tok = issue_approval_token("bad_deploy", "PROP-TF-1", "rollback_deploy", "checkout-api", "DEPLOY-087")
        r = apply_fix(
            incident_id="bad_deploy",
            proposal_id="PROP-TF-1",
            action="rollback_deploy",
            target_service="checkout-api",
            change_id="DEPLOY-087",
            reason="TrueForge contract test",
            approval_token=tok,
        )
        self.assertEqual(r["status"], "simulated_applied")

    def test_14_apply_fix_server_approval_enforcement_all_7_cases(self):
        """All 7 server-side approval enforcement cases on apply_fix_server."""
        from state import issue_approval_token
        v1 = validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id="PROP-7A")
        self.assertEqual(v1["status"], "passed")

        # 1. Valid validation, no approval
        r1 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "no appr", incident_id="bad_deploy", proposal_id="PROP-7A")
        self.assertEqual(r1["status"], "rejected")

        # 2. Valid validation, rejected approval
        t_rej = issue_approval_token("bad_deploy", "PROP-7A", "rollback_deploy", "checkout-api", "DEPLOY-087", decision="REJECTED")
        r2 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "rej", incident_id="bad_deploy", proposal_id="PROP-7A", approval_token=t_rej)
        self.assertEqual(r2["status"], "rejected")

        # 3. Valid validation, expired approval
        t_exp = issue_approval_token("bad_deploy", "PROP-7A", "rollback_deploy", "checkout-api", "DEPLOY-087", ttl_seconds=-10)
        r3 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "exp", incident_id="bad_deploy", proposal_id="PROP-7A", approval_token=t_exp)
        self.assertEqual(r3["status"], "rejected")

        # 4. Approval for another incident
        t_inc = issue_approval_token("decoy_deploy", "PROP-7A", "rollback_deploy", "checkout-api", "DEPLOY-087")
        r4 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "other inc", incident_id="bad_deploy", proposal_id="PROP-7A", approval_token=t_inc)
        self.assertEqual(r4["status"], "rejected")

        # 5. Approval for another proposal
        t_prop = issue_approval_token("bad_deploy", "PROP-OTHER", "rollback_deploy", "checkout-api", "DEPLOY-087")
        r5 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "other prop", incident_id="bad_deploy", proposal_id="PROP-7A", approval_token=t_prop)
        self.assertEqual(r5["status"], "rejected")

        # 7. Valid validation and valid approval -> executes
        t_ok = issue_approval_token("bad_deploy", "PROP-7A", "rollback_deploy", "checkout-api", "DEPLOY-087")
        r7 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "valid", incident_id="bad_deploy", proposal_id="PROP-7A", approval_token=t_ok)
        self.assertEqual(r7["status"], "simulated_applied")

        # 6. Replayed approval (even on a newly validated proposal) -> rejected
        validate_proposal("bad_deploy", "rollback_deploy", "checkout-api", "DEPLOY-087", proposal_id="PROP-7B")
        # Reuse same approval_id as t_ok on PROP-7A (different proposal already rejected, plus same approval_id rejected)
        r6 = apply_fix("rollback_deploy", "checkout-api", "DEPLOY-087", "replay", incident_id="bad_deploy", proposal_id="PROP-7A", approval_token=t_ok)
        self.assertEqual(r6["status"], "rejected")

    # 4. Authentication
    def test_06_auth_middleware_empty_missing_invalid_tokens(self):
        async def ok_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def req(mw, hdrs):
            sent = []
            async def send(msg):
                sent.append(msg)
            await mw({"type": "http", "headers": hdrs}, None, send)
            return sent[0]["status"]

        for cls in (ActionsBearer, IntelBearer, EvidenceBearer):
            # Configured secret: reject missing, wrong, empty bearer
            mw = cls(ok_app, "real-secret-123")
            self.assertEqual(asyncio.run(req(mw, [])), 401)
            self.assertEqual(asyncio.run(req(mw, [(b"authorization", b"Bearer wrong")])), 401)
            self.assertEqual(asyncio.run(req(mw, [(b"authorization", b"Bearer ")])), 401)
            self.assertEqual(asyncio.run(req(mw, [(b"authorization", b"Basic real-secret-123")])), 401)
            self.assertEqual(asyncio.run(req(mw, [(b"authorization", b"Bearer real-secret-123")])), 200)

            # Empty secret configured: must fail closed (401)
            mw_empty = cls(ok_app, "")
            self.assertEqual(asyncio.run(req(mw_empty, [])), 401)
            self.assertEqual(asyncio.run(req(mw_empty, [(b"authorization", b"Bearer ")])), 401)

    # 5. Privacy & Redaction
    def test_07_privacy_redaction_patterns(self):
        sample = (
            "Bearer eyJhbGciOiJIUzI1NiJ9.abc "
            "api_key=sk-1234567890abcdef1234 "
            "password=MySecretPass99 "
            "user=jane.doe@university.edu "
            "ssn=123-45-6789 "
            "db=postgresql://dbadmin:DbPass123!@pg.internal:5432/prod"
        )
        red = sanitize_evidence_text(sample)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", red)
        self.assertNotIn("sk-1234567890abcdef1234", red)
        self.assertNotIn("MySecretPass99", red)
        self.assertNotIn("jane.doe@university.edu", red)
        self.assertNotIn("123-45-6789", red)
        # Check DB connection string password specifically!
        self.assertNotIn("DbPass123!", red, "DB connection string password leaked!")

    # 6. Failure Handling
    def test_08_failure_modes_degrade_safely(self):
        # Metrics timeout -> still resolves via logs/deploys with degraded timeline
        orch = IncidentOrchestrator(
            incident_dir="data/incidents/db_conn_leak",
            incident_type="db_conn_leak",
            inject_metrics_timeout=True,
            approval_callback=lambda p, s: (ApprovalDecision.APPROVED, "SRE", "ok", None),
        )
        st = orch.run()
        self.assertEqual(st.status, IncidentStatus.CLOSED)
        self.assertTrue(any("failed or degraded" in e for e in st.errors))

        # Corrupt memory.json -> MemoryStore recovers gracefully without crashing
        self.memory_path.write_text("{corrupt", encoding="utf-8")
        mem = MemoryStore(self.memory_path)
        self.assertEqual(mem.load_all(), [])
        self.assertIsNone(mem.find_similar("db_conn_leak"))

        # Unavailable MCP server -> graceful failure
        cfg = MCPClientConfig(servers=[
            MCPConnectionConfig(name="bad-srv", transport="stdio", command="nonexistent_bin_xyz", args=[], retry_count=0)
        ])
        mgr = MCPClientManager(config=cfg)
        init_res = mgr.initialize()
        self.assertFalse(init_res["bad-srv"])
        mgr.close()

        # Execution failure on unrecognized target
        st_bad = IncidentState("IR-003", self.alert, "P1", status=IncidentStatus.APPROVED)
        bad_prop = RemediationProposal("F-9", "rollback_deploy", "evil-service", "DEPLOY-087", "bad", "bad", "high")
        st_bad.approval_status = HumanApprovalRecord(
            decision=ApprovalDecision.APPROVED,
            approver="SRE",
            original_action_id=bad_prop.action_id,
            incident_id="IR-003",
        )
        ok_exec, rec_exec = execute_approved_remediation(st_bad, bad_prop)
        self.assertFalse(ok_exec)
        self.assertEqual(rec_exec.status, "failed")

    # 7. Dashboard Integration
    def test_09_dashboard_reflects_real_backend_state(self):
        mgr = BackendSessionManager()
        trig = mgr.trigger("bad_deploy")
        self.assertTrue(trig["ok"])
        st = trig["status"]["incident_state"]
        self.assertEqual(st["incident_id"], "IR-003")
        self.assertEqual(st["status"], "AWAITING_HUMAN_APPROVAL")
        self.assertEqual(st["proposal"]["change_id"], "DEPLOY-087")
        self.assertGreater(len(st["hypotheses"]), 0)
        # Real port probes (none running in unit test)
        self.assertFalse(trig["status"]["mcp_status"]["actions"]["online"])


if __name__ == "__main__":
    unittest.main()

