"""Phase 2.4.7 regression tests for Transport & Process Isolation (AEGIS-AUD-007)."""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from unittest import mock

from agents.sandbox_runner import run_onset_check, run_pattern_check
from gateway.services.trueforge_adapter import TrueForgeAdapter
from mcp_client import MCPClientManager
from mcp_client.connection import MCPConnection, MCPConnectionConfig
from security.transport_policy import TransportSecurityError


class TestTransportAndProcessIsolation(unittest.TestCase):
    def test_a_production_and_non_loopback_reject_insecure_trueforge_and_actions_mcp_urls(self) -> None:
        """(a) Production rejects http:// and dev rejects non-loopback http:// for TrueForge and Actions MCP URLs."""
        with mock.patch.dict(os.environ, {"AEGIS_ENV": "production"}, clear=False):
            with self.assertRaises(TransportSecurityError):
                TrueForgeAdapter(base_url="http://localhost:8790", actions_mcp_url="https://actions.internal:8792/sse")
            with self.assertRaises(TransportSecurityError):
                TrueForgeAdapter(base_url="https://trueforge.internal:8790", actions_mcp_url="http://127.0.0.1:8792/sse")
            # HTTPS passes in production
            ok = TrueForgeAdapter(
                base_url="https://trueforge.internal:8790",
                actions_mcp_url="https://actions.internal:8792/sse",
            )
            self.assertEqual(ok.base_url, "https://trueforge.internal:8790")

        with mock.patch.dict(os.environ, {"AEGIS_ENV": "development"}, clear=False):
            with self.assertRaises(TransportSecurityError):
                TrueForgeAdapter(base_url="http://evil.example:8790", actions_mcp_url="http://127.0.0.1:8792/sse")
            with self.assertRaises(TransportSecurityError):
                TrueForgeAdapter(base_url="http://localhost:8790", actions_mcp_url="http://10.0.0.5:8792/sse")

    def test_b_mcp_stdio_subprocesses_do_not_inherit_unrelated_secrets(self) -> None:
        """(b) MCP stdio subprocesses receive only allowlisted env vars, never unrelated secrets."""
        captured: dict[str, dict[str, str]] = {}

        async def _check_server(server_name: str, script_name: str) -> None:
            cfg = MCPConnectionConfig(
                name=server_name,
                command="python",
                args=[script_name],
                transport="stdio",
            )
            conn = MCPConnection(cfg, asyncio.get_running_loop())

            class _FakeCM:
                async def __aenter__(self):
                    return (mock.AsyncMock(), mock.AsyncMock())

                async def __aexit__(self, *a):
                    return False

            def _fake_stdio_client(params):
                captured[server_name] = dict(params.env or {})
                return _FakeCM()

            fake_session = mock.AsyncMock()
            fake_session.__aenter__ = mock.AsyncMock(return_value=fake_session)
            fake_session.__aexit__ = mock.AsyncMock(return_value=False)
            fake_session.initialize = mock.AsyncMock(return_value=mock.Mock(server_info="ok"))

            with (
                mock.patch("mcp_client.connection.stdio_client", side_effect=_fake_stdio_client),
                mock.patch("mcp_client.connection.ClientSession", return_value=fake_session),
            ):
                await conn.connect()

        fake_env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", "C:\\Windows"),
            "TEMP": os.environ.get("TEMP", ""),
            "APPROVAL_SIGNING_SECRET": "super-secret-signing-key",
            "ACTIONS_MCP_TOKEN": "super-secret-actions-token",
            "GROQ_API_KEY": "gsk_secret_test",
            "GOOGLE_API_KEY": "aiza_secret_test",
            "GEMINI_API_KEY": "gemini_secret_test",
            "AEGIS_OPERATOR_PASSWORD": "OperatorSecretPassword!1",
        }
        with mock.patch.dict(os.environ, fake_env, clear=False):
            asyncio.run(_check_server("evidence", "evidence_mcp_server.py"))
            asyncio.run(_check_server("intel", "incident_intel_server.py"))
            asyncio.run(_check_server("actions", "apply_fix_server.py"))

        for non_action in ("evidence", "intel"):
            env = captured[non_action]
            self.assertNotIn("APPROVAL_SIGNING_SECRET", env)
            self.assertNotIn("ACTIONS_MCP_TOKEN", env)
            self.assertNotIn("GROQ_API_KEY", env)
            self.assertNotIn("GOOGLE_API_KEY", env)
            self.assertNotIn("GEMINI_API_KEY", env)
            self.assertNotIn("AEGIS_OPERATOR_PASSWORD", env)
            self.assertIn("PATH", env)

        act_env = captured["actions"]
        self.assertEqual(act_env.get("APPROVAL_SIGNING_SECRET"), "super-secret-signing-key")
        self.assertEqual(act_env.get("ACTIONS_MCP_TOKEN"), "super-secret-actions-token")
        self.assertNotIn("GROQ_API_KEY", act_env)
        self.assertNotIn("GOOGLE_API_KEY", act_env)
        self.assertNotIn("GEMINI_API_KEY", act_env)
        self.assertNotIn("AEGIS_OPERATOR_PASSWORD", act_env)

    def test_c_sandbox_subprocesses_do_not_inherit_full_environment(self) -> None:
        """(c) Sandbox subprocesses receive an explicit minimal env allowlist with zero secrets."""
        captured_envs: list[dict[str, str] | None] = []

        def _fake_run(*args, **kwargs):
            captured_envs.append(kwargs.get("env"))
            return mock.Mock(stdout=json.dumps({"passes": True}), returncode=0)

        fake_env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", "C:\\Windows"),
            "TEMP": os.environ.get("TEMP", ""),
            "APPROVAL_SIGNING_SECRET": "super-secret-signing-key",
            "ACTIONS_MCP_TOKEN": "super-secret-actions-token",
            "GROQ_API_KEY": "gsk_secret_test",
            "AEGIS_OPERATOR_PASSWORD": "OperatorSecretPassword!1",
        }
        with (
            mock.patch.dict(os.environ, fake_env, clear=False),
            mock.patch("agents.sandbox_runner.subprocess.run", side_effect=_fake_run),
        ):
            run_onset_check("2026-01-01T00:01:00Z", "2026-01-01T00:00:00Z")
            run_pattern_check("OutOfMemoryError", "restart_service")

        self.assertEqual(len(captured_envs), 2)
        for env in captured_envs:
            self.assertIsNotNone(env, "subprocess.run must pass explicit env= allowlist, not inherit os.environ")
            assert env is not None
            self.assertIn("PATH", env)
            self.assertNotIn("APPROVAL_SIGNING_SECRET", env)
            self.assertNotIn("ACTIONS_MCP_TOKEN", env)
            self.assertNotIn("GROQ_API_KEY", env)
            self.assertNotIn("AEGIS_OPERATOR_PASSWORD", env)

    def test_d_all_mcp_servers_start_and_sandbox_runs_with_allowlisted_env(self) -> None:
        """All MCP servers start in stdio mode and sandbox checks succeed under the minimal env allowlist."""
        mgr = MCPClientManager()
        try:
            mgr.initialize()
            tools = mgr.list_all_tools()
            self.assertGreater(len(tools), 0, "Expected MCP tools after stdio startup under env allowlist")
        finally:
            mgr.close()

        onset = run_onset_check("2026-01-01T00:01:00Z", "2026-01-01T00:00:00Z")
        self.assertTrue(onset.get("passes"), f"Sandbox onset check failed under env allowlist: {onset}")
        pat = run_pattern_check("OutOfMemoryError", "restart_service")
        self.assertTrue(pat.get("passes"), f"Sandbox pattern check failed under env allowlist: {pat}")


if __name__ == "__main__":
    unittest.main()
