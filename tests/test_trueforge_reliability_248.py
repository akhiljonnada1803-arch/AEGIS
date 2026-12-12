"""Phase 2.4.8 regression tests for TrueForge MCP tool discovery, rate-limit handling, and approval safety."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import apply_fix_server
from cost_intelligence.budget_controller import BudgetConfig, BudgetController, BudgetExhaustedError
from cost_intelligence.cost_tracker import CostTracker
from gateway.services.trueforge_adapter import TrueForgeAdapter, TrueForgeAdapterError
from incident_intel_server import (
    get_runbook,
    rank_root_causes,
    recall_similar_incidents,
    record_incident_resolution,
    validate_proposal,
    verify_fix,
)


class TestTrueForgeReliability248(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis_tf248_")
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_required_tool_arguments_and_mcp_schemas(self) -> None:
        """All 6 incident-intel tools must be callable with valid schemas and reject missing required args."""
        with self.assertRaises(TypeError):
            recall_similar_incidents()  # type: ignore[call-arg]

        with mock.patch.dict(
            os.environ,
            {
                "MEMORY_STORE_PATH": str(self.tmp_dir / "mem.json"),
                "VALIDATIONS_PATH": str(self.tmp_dir / "vals.jsonl"),
                "APPLIED_FIXES_PATH": str(self.tmp_dir / "fixes.jsonl"),
                "APPROVAL_STORE_PATH": str(self.tmp_dir / "approvals.db"),
                "ENFORCE_VALIDATION": "1",
                "ENFORCE_APPROVAL": "1",
                "PRODUCTION_MODE": "0",
            },
            clear=False,
        ):
            (self.tmp_dir / "mem.json").write_text("[]", encoding="utf-8")
            rec = recall_similar_incidents(incident_id="db_conn_leak", service="registration-api", symptoms="HikariPool timeout")
            self.assertTrue(rec.get("success"))
            ranked = rank_root_causes(incident_id="db_conn_leak", metrics_available=True)
            self.assertTrue(ranked.get("success"))
            rb = get_runbook(incident_type_or_error_pattern="db_conn_leak")
            self.assertTrue(rb.get("success"))
            val = validate_proposal(
                incident_id="db_conn_leak",
                proposal_id="PROP-db_conn_leak-1",
                action="revert_config",
                target="registration-api",
                change_id="CFG-204",
            )
            self.assertTrue(val.get("success"))
            vf = verify_fix(incident_id="db_conn_leak", operation_id="op-missing")
            self.assertFalse(vf.get("success"))
            res = record_incident_resolution(
                incident_id="db_conn_leak",
                service="registration-api",
                top_cause="Pool reduced",
                fix_applied="revert_config",
                operation_id="op-missing",
            )
            self.assertFalse(res.get("saved"))

    def test_manifest_defers_incident_intel_and_preserves_approval_gate(self) -> None:
        """Manifest must defer incident-intel for Context Engineering and keep apply_fix approval gate."""
        manifest_path = Path(__file__).resolve().parents[1] / "config" / "trueforge" / "agent_manifest.json"
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest = data["manifest"]
        servers = {s["name"]: s for s in manifest["mcp_servers"]}

        self.assertEqual(data.get("name"), "incident-orchestrator")
        self.assertEqual(
            set(servers.keys()),
            {"incident-evidence", "incident-intel", "incident-actions"},
        )
        self.assertTrue(manifest["config"]["dynamic_sub_agents"]["enabled"])

        intel = servers["incident-intel"]
        self.assertIs(intel.get("preload"), False, "incident-intel must defer tools for TrueForge Deferred Tools")
        self.assertEqual(intel.get("preload_tools"), [], "incident-intel preload_tools must be empty when deferred")
        for tool in (
            "recall_similar_incidents",
            "rank_root_causes",
            "validate_proposal",
            "get_runbook",
            "verify_fix",
            "record_incident_resolution",
        ):
            self.assertIn(tool, intel["enable_tools"])

        actions = servers["incident-actions"]
        self.assertIn("apply_fix", actions["require_approval_for_tools"])
        self.assertNotIn("deferred-tools", manifest.get("instructions", ""))

    def test_deferred_envelope_and_mcp_failure_handling(self) -> None:
        """Adapter unwraps call_tool envelopes and handles tool errors without crashing."""
        tc = {
            "function": {
                "name": "call_tool",
                "arguments": json.dumps({"mcp_server": "incident-intel", "tool_name": "rank_root_causes", "input": {"incident_id": "IR-1"}}),
            }
        }
        self.assertEqual(TrueForgeAdapter._resolve_tool_call_name(tc), "rank_root_causes")

        bad_events = [
            {"type": "tool.response", "tool_name": "recall_similar_incidents", "content": '{"error": "validation error"}'},
            {"type": "agent.message", "content": "Failed to call tool"},
        ]
        artifacts = TrueForgeAdapter._extract_investigation_artifacts(bad_events)
        self.assertIsInstance(artifacts, dict)
        with self.assertRaises(TrueForgeAdapterError):
            TrueForgeAdapter._extract_paused_proposal("sess-1", "turn-1", "agent-1", bad_events, ["recall_similar_incidents"])

    def test_rate_limit_retry_uses_retry_after_bounded_backoff_and_respects_budget(self) -> None:
        """429 retries must honor Retry-After + bounded backoff/jitter, stop at retry budget, and never switch models."""
        adapter = TrueForgeAdapter(base_url="http://localhost:8790", timeout_s=120.0)
        sleep_calls: list[float] = []
        turn_posts: list[dict] = []

        def fake_request(method, path, body=None, timeout_s=None):
            if method == "POST" and path.endswith("/turns"):
                turn_posts.append(body or {})
                return {"data": {"id": f"turn-{len(turn_posts)}"}}
            if method == "GET" and path.endswith("/events"):
                return {"data": []}
            if method == "GET" and "/turns/" in path:
                return {
                    "data": {
                        "state": {
                            "status": "error",
                            "message": "Request failed (429): Rate limit reached. Please try again in 5.3s.",
                        }
                    }
                }
            raise AssertionError(f"Unexpected request: {method} {path}")

        with (
            mock.patch.object(adapter, "_request", side_effect=fake_request),
            mock.patch("gateway.services.trueforge_adapter.time.sleep", side_effect=lambda s: sleep_calls.append(float(s))),
        ):
            status, _, _, _, _ = adapter._poll_with_rate_limit_resume(
                session_id="sess-1",
                turn_id="turn-0",
                t0=1e12,  # ensure deadline doesn't mask retry budget
                incident_id="IR-429",
                resume_prompt="resume",
                max_rl_retries=3,
            )

        self.assertEqual(status, "error")
        self.assertEqual(len(sleep_calls), 3)
        self.assertEqual(len(turn_posts), 3)
        # Should honor ~5.3s Retry-After instead of hardcoded 52.0s on first retry
        self.assertLess(sleep_calls[0], 20.0, f"Expected Retry-After-guided wait <20s, got {sleep_calls[0]}")
        for payload in turn_posts:
            self.assertNotIn("model", payload, "Must never silently switch models on 429")

    def test_rate_limit_does_not_retry_past_apply_fix(self) -> None:
        """Once apply_fix appears in accumulated tools, 429 retry must not re-run the turn."""
        adapter = TrueForgeAdapter(base_url="http://localhost:8790", timeout_s=120.0)
        sleep_calls: list[float] = []

        def fake_request(method, path, body=None, timeout_s=None):
            if method == "GET" and path.endswith("/events"):
                return {"data": [{"tool_calls": [{"function": {"name": "apply_fix", "arguments": "{}"}}]}]}
            if method == "GET" and "/turns/" in path:
                return {"data": {"state": {"status": "error", "message": "HTTP 429 rate limit"}}}
            raise AssertionError(f"Unexpected request: {method} {path}")

        with (
            mock.patch.object(adapter, "_request", side_effect=fake_request),
            mock.patch("gateway.services.trueforge_adapter.time.sleep", side_effect=lambda s: sleep_calls.append(float(s))),
        ):
            status, _, _, _, tools = adapter._poll_with_rate_limit_resume(
                session_id="sess-1",
                turn_id="turn-0",
                t0=1e12,
                incident_id="IR-DUP",
                resume_prompt="resume",
                max_rl_retries=3,
            )
        self.assertEqual(status, "error")
        self.assertEqual(sleep_calls, [])
        self.assertIn("apply_fix", tools)

    def test_token_budget_exhaustion_and_approval_gate_preserved(self) -> None:
        """LLM call/token budget exhaustion must fail closed, and apply_fix must still block unapproved calls."""
        ctrl = BudgetController(BudgetConfig(max_llm_calls=2, per_incident_usd=1.0, monthly_usd=10.0))
        tracker = CostTracker()
        r1 = ctrl.reserve("IR-BUD", estimated_cost_usd=0.02, tracker=tracker, reasoning_round=1)
        tracker.record_usage({"incident_id": "IR-BUD", "provider": "alibaba", "model": "alibaba/gpt-oss-120b", "input_tokens": 100, "output_tokens": 50})
        ctrl.reconcile(r1)
        r2 = ctrl.reserve("IR-BUD", estimated_cost_usd=0.02, tracker=tracker, reasoning_round=2)
        tracker.record_usage({"incident_id": "IR-BUD", "provider": "alibaba", "model": "alibaba/gpt-oss-120b", "input_tokens": 100, "output_tokens": 50})
        ctrl.reconcile(r2)
        with self.assertRaises(BudgetExhaustedError):
            ctrl.reserve("IR-BUD", estimated_cost_usd=0.02, tracker=tracker, reasoning_round=3)

        with mock.patch.dict(
            os.environ,
            {
                "ENFORCE_VALIDATION": "1",
                "ENFORCE_APPROVAL": "1",
                "PRODUCTION_MODE": "0",
                "APPLIED_FIXES_PATH": str(self.tmp_dir / "fixes.jsonl"),
                "VALIDATIONS_PATH": str(self.tmp_dir / "vals.jsonl"),
                "APPROVAL_STORE_PATH": str(self.tmp_dir / "approvals.db"),
            },
            clear=False,
        ):
            out = apply_fix_server.apply_fix(
                incident_id="db_conn_leak",
                proposal_id="PROP-NO-APPROVAL",
                action="revert_config",
                target="registration-api",
                change_id="CFG-204",
                reason="Bypass attempt",
            )
            self.assertEqual(out.get("status"), "rejected")


if __name__ == "__main__":
    unittest.main()
