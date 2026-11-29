"""Deterministic security tests for Actions MCP, Intel MCP, WSL/PS launchers, and production-mode consistency."""
from __future__ import annotations

import os
import pathlib
import unittest
from unittest import mock

from fastapi.testclient import TestClient

import apply_fix_server
import evidence_mcp_server
import incident_intel_server
import state


class TestMcpSecurityHardening(unittest.TestCase):
    def test_actions_mcp_sse_and_streamable_http_auth(self):
        tok = "act_test_secret_token_2026"
        sse_app = apply_fix_server.BearerAuthMiddleware(apply_fix_server.mcp.sse_app(host="127.0.0.1"), tok)
        sh_app = apply_fix_server.BearerAuthMiddleware(apply_fix_server.mcp.streamable_http_app(), tok)

        with TestClient(sse_app) as c:
            self.assertEqual(c.post("/messages", json={}).status_code, 401)
            self.assertEqual(c.post("/messages", headers={"Authorization": "Bearer wrong"}, json={}).status_code, 401)
            res = c.post("/messages", headers={"Authorization": f"Bearer {tok}"}, json={})
            self.assertNotEqual(res.status_code, 401)

        with TestClient(sh_app) as c:
            self.assertEqual(c.post("/mcp", json={}).status_code, 401)
            self.assertEqual(c.post("/mcp", headers={"Authorization": "Bearer wrong"}, json={}).status_code, 401)
            res = c.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            )
            self.assertNotEqual(res.status_code, 401)

    def test_intel_mcp_sse_and_streamable_http_auth(self):
        tok = "int_test_secret_token_2026"
        sse_app = incident_intel_server.BearerAuthMiddleware(incident_intel_server.mcp.sse_app(host="127.0.0.1"), tok)
        sh_app = incident_intel_server.BearerAuthMiddleware(incident_intel_server.mcp.streamable_http_app(), tok)

        with TestClient(sse_app) as c:
            self.assertEqual(c.post("/messages", json={}).status_code, 401)
            self.assertEqual(c.post("/messages", headers={"Authorization": "Bearer wrong"}, json={}).status_code, 401)
            res = c.post("/messages", headers={"Authorization": f"Bearer {tok}"}, json={})
            self.assertNotEqual(res.status_code, 401)

        with TestClient(sh_app) as c:
            self.assertEqual(c.post("/mcp", json={}).status_code, 401)
            self.assertEqual(c.post("/mcp", headers={"Authorization": "Bearer wrong"}, json={}).status_code, 401)
            res = c.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            )
            self.assertNotEqual(res.status_code, 401)

    def test_production_mode_consistency_across_mcp_and_state(self):
        validators = [
            evidence_mcp_server.validate_evidence_mcp_startup,
            apply_fix_server.validate_actions_mcp_startup,
            incident_intel_server.validate_intel_mcp_startup,
        ]
        for fn in validators:
            # Missing token in dev without explicit override -> fail closed
            with self.assertRaises(RuntimeError):
                fn("sse", "", {})
            # Dev opt-in works only outside production
            fn("sse", "", {"ALLOW_INSECURE_MCP_DEV": "1"})
            # PRODUCTION_MODE=1 fails closed even with ALLOW_INSECURE_MCP_DEV=1
            with self.assertRaises(RuntimeError):
                fn("sse", "", {"PRODUCTION_MODE": "1", "ALLOW_INSECURE_MCP_DEV": "1"})
            # AEGIS_ENV=production fails closed even with ALLOW_INSECURE_MCP_DEV=1
            with self.assertRaises(RuntimeError):
                fn("streamable-http", "", {"AEGIS_ENV": "production", "ALLOW_INSECURE_MCP_DEV": "1"})
            # Conflicting flags (PRODUCTION_MODE=1 + AEGIS_ENV=development) -> still production, fail closed
            with self.assertRaises(RuntimeError):
                fn("sse", "", {"PRODUCTION_MODE": "1", "AEGIS_ENV": "development", "ALLOW_INSECURE_MCP_DEV": "1"})
            # stdio preserved
            fn("stdio", "", {"PRODUCTION_MODE": "1", "AEGIS_ENV": "production"})
            # Valid token succeeds
            fn("sse", "valid_tok_123", {"PRODUCTION_MODE": "1", "AEGIS_ENV": "production"})

        # state.get_approval_signing_secret consistency
        with mock.patch.dict(os.environ, {"APPROVAL_SIGNING_SECRET": "", "PRODUCTION_MODE": "1", "AEGIS_ENV": "development"}):
            with self.assertRaises(RuntimeError):
                state.get_approval_signing_secret()
        with mock.patch.dict(os.environ, {"APPROVAL_SIGNING_SECRET": "", "PRODUCTION_MODE": "0", "AEGIS_ENV": "production"}):
            with self.assertRaises(RuntimeError):
                state.get_approval_signing_secret()

    def test_launchers_validate_all_tokens_placeholders_and_isolate_children(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        sh_text = (root / "start_mcp.sh").read_text(encoding="utf-8")
        self.assertNotIn("\r", (root / "start_mcp.sh").read_bytes().decode("utf-8"))
        for tok_var in ("EVIDENCE_MCP_TOKEN", "ACTIONS_MCP_TOKEN", "INTEL_MCP_TOKEN"):
            self.assertIn(tok_var, sh_text)
        for ph in ("your_evidence_mcp_token_here", "your_actions_mcp_token_here", "your_intel_mcp_token_here"):
            self.assertIn(ph, sh_text)
        self.assertIn("unset EVIDENCE_MCP_TOKEN ACTIONS_MCP_TOKEN INTEL_MCP_TOKEN APPROVAL_SIGNING_SECRET", sh_text)
        self.assertIn('setsid env EVIDENCE_MCP_TOKEN="$_EV_TOK" python3 evidence_mcp_server.py', sh_text)
        self.assertIn('setsid env ACTIONS_MCP_TOKEN="$_ACT_TOK" APPROVAL_SIGNING_SECRET="$_APPR_SECRET" python3 apply_fix_server.py', sh_text)
        self.assertIn('setsid env INTEL_MCP_TOKEN="$_INT_TOK" python3 incident_intel_server.py', sh_text)

        ps_text = (root / "start_mcp_servers.ps1").read_text(encoding="utf-8")
        self.assertIn("EVIDENCE_MCP_TOKEN", ps_text)
        self.assertIn("Remove-Item Env:ACTIONS_MCP_TOKEN, Env:INTEL_MCP_TOKEN, Env:APPROVAL_SIGNING_SECRET", ps_text)
        self.assertIn("Remove-Item Env:EVIDENCE_MCP_TOKEN, Env:INTEL_MCP_TOKEN", ps_text)
        self.assertIn("Remove-Item Env:EVIDENCE_MCP_TOKEN, Env:ACTIONS_MCP_TOKEN, Env:APPROVAL_SIGNING_SECRET", ps_text)


if __name__ == "__main__":
    unittest.main()
