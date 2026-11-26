#!/usr/bin/env python3
"""
tests/test_backend_hardening.py
Regression tests for AEGIS Backend & AI Agents hardening:
- IncidentOrchestrator verification against outcomes.json (including retry_path)
- End-to-end IncidentOrchestrator with ENFORCE_VALIDATION=1
- Web dashboard security (no direct ledger bypass; real orchestrator approve/reject)
- Web telemetry metric filtering
- BearerAuthMiddleware constant-time auth on intel & evidence servers
- PII & secret redaction in search_logs and MemoryStore
- Investigation window consistency (240m default)
"""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from state import (
    ApprovalDecision,
    DEFAULT_INVESTIGATION_WINDOW_MINUTES,
    IncidentStatus,
    VerificationVerdict,
    sanitize_evidence_text,
)
from agents.orchestrator import IncidentOrchestrator
from agents.deploy_analyst import analyze_deploys
from memory.memory_store import MemoryStore
from evidence_mcp_server import BearerAuthMiddleware as EvidenceBearer, search_logs
from incident_intel_server import BearerAuthMiddleware as IntelBearer
from web.server import BackendSessionManager, get_scenario_telemetry


class TestBackendHardening(unittest.TestCase):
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

    def tearDown(self):
        for k, v in self._orig_env.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        self.temp_dir.cleanup()

    def test_orchestrator_uses_outcomes_json_on_retry_path(self):
        """IncidentOrchestrator passes incident_dir to verify_remediation, triggering outcomes.json retry."""
        actions_approved = []

        def approve_all(proposal, state):
            actions_approved.append(proposal.action)
            return ApprovalDecision.APPROVED, "SRE-Lead", "Approved", None

        orch = IncidentOrchestrator(
            incident_dir="data/incidents/retry_path",
            incident_type="db_conn_leak",
            approval_callback=approve_all,
            max_retries=1,
        )
        state = orch.run()

        self.assertEqual(state.status, IncidentStatus.CLOSED)
        self.assertEqual(state.retry_count, 1)
        self.assertEqual(actions_approved, ["revert_config", "restart_service"])
        self.assertIsNotNone(state.verification_result)
        self.assertEqual(state.verification_result.verdict, VerificationVerdict.RECOVERED)
        self.assertAlmostEqual(state.verification_result.post_fix_value, 0.38, places=2)

    def test_web_approval_cannot_bypass_orchestrator(self):
        """Submitting approve without an active paused incident must fail and write 0 ledger lines."""
        mgr = BackendSessionManager()
        res = mgr.submit_decision("approve")
        self.assertFalse(res["ok"])
        self.assertIn("No incident", res["error"])
        self.assertFalse(self.fixes_path.exists())

    def test_web_session_reject_writes_zero_fixes(self):
        """Web BackendSessionManager reject transitions to ESCALATED with 0 ledger writes."""
        mgr = BackendSessionManager()
        trig = mgr.trigger("bad_deploy")
        self.assertTrue(trig["ok"])
        self.assertEqual(trig["status"]["status"], "AWAITING_HUMAN_APPROVAL")

        rej = mgr.submit_decision("reject", approver="Web-Admin", reason="Change freeze")
        self.assertTrue(rej["ok"])
        self.assertEqual(rej["status"]["status"], "ESCALATED")
        self.assertFalse(self.fixes_path.exists())

    def test_web_session_approve_executes_through_enforced_mcp(self):
        """Web BackendSessionManager approve runs real IncidentOrchestrator under ENFORCE_VALIDATION=1."""
        mgr = BackendSessionManager()
        trig = mgr.trigger("bad_deploy")
        self.assertTrue(trig["ok"])

        app = mgr.submit_decision("approve", approver="Web-Admin", reason="Verified DEPLOY-087")
        self.assertTrue(app["ok"])
        self.assertEqual(app["status"]["status"], "CLOSED")
        self.assertTrue(self.fixes_path.exists())
        lines = [l for l in self.fixes_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual(rec["action"], "rollback_deploy")
        self.assertEqual(rec["change_id"], "DEPLOY-087")
        self.assertEqual(rec["mode"], "SIMULATION")

    def test_web_telemetry_filters_primary_metric(self):
        """get_scenario_telemetry must only return points for the scenario's primary metric."""
        pts = get_scenario_telemetry("bad_deploy")
        self.assertGreater(len(pts), 0)
        # bad_deploy primary metric is 5xx_rate_pct (values 0.2..16.0); latency_p99_ms (2400) must be excluded
        self.assertTrue(all(p["value"] < 100.0 for p in pts), f"Unexpected mixed metric values: {pts}")

    def test_secret_and_pii_redaction(self):
        """sanitize_evidence_text and MemoryStore.save redact secrets, tokens, and emails."""
        raw = "User alice@example.com failed auth with Bearer secret_tok_123 and api_key=sk-1234567890abcdef1234"
        cleaned = sanitize_evidence_text(raw)
        self.assertNotIn("alice@example.com", cleaned)
        self.assertNotIn("secret_tok_123", cleaned)
        self.assertNotIn("sk-1234567890abcdef1234", cleaned)
        self.assertIn("[REDACTED_EMAIL]", cleaned)

        mem = MemoryStore(self.memory_path)
        mem.save({
            "incident_id": "IR-SEC-1",
            "signature": "leak password=supersecretvalue",
            "top_cause": "token leaked by bob@corp.com",
            "fix_applied": "revert_config",
        })
        saved = mem.load_all()[0]
        self.assertNotIn("supersecretvalue", saved["signature"])
        self.assertNotIn("bob@corp.com", saved["top_cause"])

    def test_bearer_auth_middleware_rejects_invalid_and_allows_valid(self):
        """Both IntelBearer and EvidenceBearer enforce Bearer token authentication."""
        async def dummy_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        async def call_mw(mw, auth_val):
            sent = []
            async def send(msg):
                sent.append(msg)
            headers = [(b"authorization", auth_val.encode("utf-8"))] if auth_val else []
            await mw({"type": "http", "headers": headers}, None, send)
            return sent[0]["status"]

        for cls in (IntelBearer, EvidenceBearer):
            mw = cls(dummy_app, "top-secret-token")
            self.assertEqual(asyncio.run(call_mw(mw, "")), 401)
            self.assertEqual(asyncio.run(call_mw(mw, "Bearer wrong")), 401)
            self.assertEqual(asyncio.run(call_mw(mw, "Bearer top-secret-token")), 200)

    def test_investigation_window_consistency(self):
        """Python deploy_analyst defaults to the same 240m window as Evidence MCP."""
        self.assertEqual(DEFAULT_INVESTIGATION_WINDOW_MINUTES, 240)
        findings = analyze_deploys(
            "data/incidents/decoy_deploy/deploys.json",
            "2026-11-20T17:15:00Z",
            service="checkout-api",
        )
        ids = [c["event_id"] for c in findings.suspect_changes]
        self.assertIn("CFG-218", ids)
        self.assertIn("DEPLOY-092", ids)


if __name__ == "__main__":
    unittest.main()

