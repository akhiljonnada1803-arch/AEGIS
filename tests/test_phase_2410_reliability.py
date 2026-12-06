"""Phase 2.4.10 regression tests for production encryption preflight and mandatory TrueForge workflow progression."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gateway.app import create_app
from gateway.services.trueforge_adapter import TrueForgeAdapter, TrueForgeAdapterError
from security.key_manager import KeyManagementError, KeyManager, validate_production_encryption_preflight
from security.process_isolation import build_subprocess_env
from storage.encrypted_records import append_jsonl_record, read_jsonl_records


class TestPhase2410Reliability(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis_2410_")
        self.tmp_dir = Path(self._tmp.name)
        self.valid_key_b64 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # --- Workstream A: Production Encryption Preflight & Env Propagation ---

    def test_a1_missing_key_in_production_fails_preflight_and_gateway_startup(self) -> None:
        for prod_env in ({"PRODUCTION_MODE": "1"}, {"AEGIS_ENV": "production"}):
            with self.assertRaises(KeyManagementError):
                validate_production_encryption_preflight({**prod_env, "AEGIS_DATA_ENCRYPTION_KEY": ""})

        with mock.patch.dict(os.environ, {"PRODUCTION_MODE": "1"}, clear=False):
            os.environ.pop("AEGIS_DATA_ENCRYPTION_KEY", None)
            with self.assertRaises(KeyManagementError):
                create_app()

    def test_a2_valid_key_in_production_passes_preflight_without_exposing_key(self) -> None:
        try:
            validate_production_encryption_preflight(
                {
                    "PRODUCTION_MODE": "1",
                    "AEGIS_DATA_ENCRYPTION_KEY": self.valid_key_b64,
                    "APPROVAL_SIGNING_SECRET": "distinct-signing-secret-32chars!",
                }
            )
        except Exception as exc:
            self.fail(f"Valid production encryption preflight unexpectedly failed: {exc}")

    def test_a3_invalid_key_length_format_placeholder_or_reuse_rejected(self) -> None:
        bad_keys = (
            "replace_with_base64_32_byte_key_from_secret_manager",
            "short-key",
            "not!valid!base64!",
            base64.urlsafe_b64encode(b"only-16-bytes!!!").decode("ascii"),
        )
        for bad in bad_keys:
            with self.assertRaises(KeyManagementError) as ctx:
                validate_production_encryption_preflight(
                    {"PRODUCTION_MODE": "1", "AEGIS_DATA_ENCRYPTION_KEY": bad}
                )
            self.assertNotIn(bad, str(ctx.exception))

        # Key reuse with APPROVAL_SIGNING_SECRET must fail
        with self.assertRaises(KeyManagementError):
            validate_production_encryption_preflight(
                {
                    "PRODUCTION_MODE": "1",
                    "AEGIS_DATA_ENCRYPTION_KEY": self.valid_key_b64,
                    "APPROVAL_SIGNING_SECRET": self.valid_key_b64,
                }
            )

    def test_a4_development_mode_allows_unset_key_when_encryption_disabled(self) -> None:
        validate_production_encryption_preflight(
            {"PRODUCTION_MODE": "0", "AEGIS_ENV": "development", "AEGIS_ENCRYPT_AT_REST": "0"}
        )

    def test_a5_env_propagation_to_mcp_processes(self) -> None:
        src = {
            "PATH": os.environ.get("PATH", ""),
            "PRODUCTION_MODE": "1",
            "AEGIS_DATA_ENCRYPTION_KEY": self.valid_key_b64,
            "APPROVAL_SIGNING_SECRET": "signing-secret-xyz",
            "GROQ_API_KEY": "gsk_secret_should_not_leak",
        }
        actions_env = build_subprocess_env(purpose="mcp", server_name="incident-actions", source_env=src)
        intel_env = build_subprocess_env(purpose="mcp", server_name="incident-intel", source_env=src)
        self.assertEqual(actions_env.get("AEGIS_DATA_ENCRYPTION_KEY"), self.valid_key_b64)
        self.assertEqual(intel_env.get("AEGIS_DATA_ENCRYPTION_KEY"), self.valid_key_b64)
        self.assertNotIn("GROQ_API_KEY", actions_env)
        self.assertNotIn("GROQ_API_KEY", intel_env)

        ps1 = (Path(__file__).resolve().parents[1] / "start_mcp_servers.ps1").read_text(encoding="utf-8")
        self.assertIn("validate_production_encryption_preflight", ps1)
        self.assertIn("AEGIS_DATA_ENCRYPTION_KEY", ps1)

    def test_a6_restart_compatibility_with_previously_encrypted_records(self) -> None:
        ledger = self.tmp_dir / "validations.jsonl"
        rec = {"incident_id": "IR-001", "proposal_id": "PROP-IR-001-1", "status": "passed"}
        with mock.patch.dict(
            os.environ,
            {"PRODUCTION_MODE": "1", "AEGIS_DATA_ENCRYPTION_KEY": self.valid_key_b64},
            clear=False,
        ):
            append_jsonl_record(ledger, rec, aad="validations")
            raw_line = ledger.read_text(encoding="utf-8").strip()
            self.assertNotIn("PROP-IR-001-1", raw_line)

        # Simulate restart with fresh KeyManager reading same persistent key
        with mock.patch.dict(
            os.environ,
            {"PRODUCTION_MODE": "1", "AEGIS_DATA_ENCRYPTION_KEY": self.valid_key_b64},
            clear=False,
        ):
            loaded = read_jsonl_records(ledger)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["proposal_id"], "PROP-IR-001-1")

    # --- Workstream B: Mandatory TrueForge Workflow Progression ---

    def _run_progression_sim(self, turn_script: list[dict]) -> tuple[str, list[str], list[dict]]:
        adapter = TrueForgeAdapter(base_url="http://localhost:8790", timeout_s=120.0)
        turn_posts: list[dict] = []
        turn_idx = {"i": 0}

        def fake_request(method, path, body=None, timeout_s=None):
            if method == "GET" and path == "/api/v1/agents":
                return {"data": [{"id": "agent-1", "name": "incident-orchestrator"}]}
            if method == "POST" and path == "/api/v1/sessions":
                return {"data": {"id": "sess-prog"}}
            if method == "POST" and path.endswith("/turns"):
                turn_posts.append(body or {})
                idx = turn_idx["i"]
                turn_idx["i"] += 1
                return {"data": {"id": f"turn-{idx}"}}
            if method == "GET" and path.endswith("/events"):
                tid = int(path.split("/turns/")[1].split("/")[0].split("-")[1])
                return {"data": turn_script[tid]["events"]}
            if method == "GET" and "/turns/" in path:
                tid = int(path.split("/turns/")[1].split("-")[1])
                return {"data": {"state": turn_script[tid]["state"]}}
            raise AssertionError(f"Unexpected request: {method} {path}")

        with (
            mock.patch.object(adapter, "_request", side_effect=fake_request),
            mock.patch("gateway.services.trueforge_adapter.time.sleep"),
        ):
            paused = adapter.start_incident_turn({"incident_id": "IR-001-TEST", "service": "registration-api"})
        return paused.proposal_id, paused.executed_tools, turn_posts

    def test_b1_model_ends_after_rank_root_causes_progresses_to_validate_and_apply_fix(self) -> None:
        script = [
            {
                "state": {"status": "done"},
                "events": [
                    {
                        "type": "model.message",
                        "tool_calls": [{"id": "tc1", "function": {"name": "rank_root_causes", "arguments": '{"incident_id":"IR-001-TEST"}'}}],
                    },
                    {"type": "tool.response", "tool_call_id": "tc1", "tool_name": "rank_root_causes", "content": '{"success":true}'},
                ],
            },
            {
                "state": {"status": "paused", "required_actions": [{"type": "tool.approval_required"}]},
                "events": [
                    {
                        "type": "model.message",
                        "tool_calls": [{"id": "tc2", "function": {"name": "validate_proposal", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"CFG-204"}'}}],
                    },
                    {"type": "tool.response", "tool_call_id": "tc2", "tool_name": "validate_proposal", "content": '{"success":true,"status":"passed"}'},
                    {
                        "type": "model.message",
                        "tool_calls": [{"id": "tc3", "function": {"name": "apply_fix", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"CFG-204","reason":"Revert CFG-204"}'}}],
                    },
                    {"type": "tool.approval_required", "tool_calls": [{"id": "tc3", "function": {"name": "apply_fix", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"CFG-204","reason":"Revert CFG-204"}'}}], "thread_id": "main"},
                ],
            },
        ]
        prop_id, tools, posts = self._run_progression_sim(script)
        self.assertEqual(prop_id, "PROP-IR-001-TEST-1")
        self.assertEqual(tools[:2], ["rank_root_causes", "validate_proposal"])
        self.assertIn("apply_fix", tools)
        self.assertEqual(len(posts), 2)
        self.assertIn("validate_proposal", posts[1]["input"][0]["content"])

    def test_b2_model_ends_after_validate_proposal_progresses_without_duplicate_validation(self) -> None:
        script = [
            {
                "state": {"status": "done"},
                "events": [
                    {
                        "type": "model.message",
                        "tool_calls": [{"id": "tc1", "function": {"name": "validate_proposal", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"CFG-204"}'}}],
                    },
                    {"type": "tool.response", "tool_call_id": "tc1", "tool_name": "validate_proposal", "content": '{"success":true,"status":"passed"}'},
                ],
            },
            {
                "state": {"status": "paused", "required_actions": [{"type": "tool.approval_required"}]},
                "events": [
                    {
                        "type": "model.message",
                        "tool_calls": [{"id": "tc2", "function": {"name": "apply_fix", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"CFG-204","reason":"Revert CFG-204"}'}}],
                    },
                    {"type": "tool.approval_required", "tool_calls": [{"id": "tc2", "function": {"name": "apply_fix", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"CFG-204","reason":"Revert CFG-204"}'}}], "thread_id": "main"},
                ],
            },
        ]
        prop_id, tools, posts = self._run_progression_sim(script)
        self.assertEqual(prop_id, "PROP-IR-001-TEST-1")
        self.assertEqual(tools.count("validate_proposal"), 1)
        self.assertIn("Do NOT re-run validate_proposal", posts[1]["input"][0]["content"])

    def test_b3_text_only_without_mandatory_tools_fails_closed(self) -> None:
        script = [
            {"state": {"status": "done"}, "events": [{"type": "agent.message", "content": "Summary only"}]},
            {"state": {"status": "done"}, "events": [{"type": "agent.message", "content": "Still summary only"}]},
            {"state": {"status": "done"}, "events": [{"type": "agent.message", "content": "No tools called"}]},
        ]
        with self.assertRaises(TrueForgeAdapterError):
            self._run_progression_sim(script)

    def test_b4_rate_limit_429_during_progression_resumes_cleanly(self) -> None:
        script = [
            {"state": {"status": "done"}, "events": []},
            {"state": {"status": "error", "message": "429 Rate limit reached. Please try again in 3.2s."}, "events": []},
            {
                "state": {"status": "paused", "required_actions": [{"type": "tool.approval_required"}]},
                "events": [
                    {
                        "type": "model.message",
                        "tool_calls": [{"id": "tc1", "function": {"name": "apply_fix", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"CFG-204","reason":"Revert"}'}}],
                    },
                    {"type": "tool.approval_required", "tool_calls": [{"id": "tc1", "function": {"name": "apply_fix", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"CFG-204","reason":"Revert"}'}}], "thread_id": "main"},
                ],
            },
        ]
        prop_id, tools, posts = self._run_progression_sim(script)
        self.assertEqual(prop_id, "PROP-IR-001-TEST-1")
        self.assertIn("apply_fix", tools)
        for p in posts:
            self.assertNotIn("model", p)

    def test_b5_validation_failure_aborts_without_calling_apply_fix(self) -> None:
        script = [
            {
                "state": {"status": "done"},
                "events": [
                    {
                        "type": "model.message",
                        "tool_calls": [{"id": "tc1", "function": {"name": "validate_proposal", "arguments": '{"incident_id":"IR-001-TEST","proposal_id":"PROP-IR-001-TEST-1","action":"revert_config","target":"registration-api","change_id":"BAD"}'}}],
                    },
                    {"type": "tool.response", "tool_call_id": "tc1", "tool_name": "validate_proposal", "content": '{"success":true,"status":"failed"}'},
                ],
            }
        ]
        with self.assertRaises(TrueForgeAdapterError) as ctx:
            self._run_progression_sim(script)
        self.assertIn("validation failed", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
