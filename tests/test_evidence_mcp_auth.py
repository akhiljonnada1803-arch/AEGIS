"""Deterministic security tests for Evidence MCP Bearer auth, startup fail-closed, and MCP auth parity."""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest import mock

import apply_fix_server
import evidence_mcp_server
import incident_intel_server


async def _invoke_asgi(app, auth_header: str | None) -> tuple[int, dict]:
    headers = []
    if auth_header is not None:
        headers.append((b"authorization", auth_header.encode("utf-8")))
    scope = {"type": "http", "method": "GET", "path": "/sse", "headers": headers}
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    await app(scope, receive, send)
    status = sent[0]["status"]
    body = json.loads(sent[1]["body"].decode("utf-8"))
    return status, body


class TestEvidenceMcpAuth(unittest.TestCase):
    def test_missing_invalid_malformed_and_valid_bearer_token(self):
        async def ok_app(scope, receive, send):
            body = json.dumps({"ok": True}).encode("utf-8")
            await send({"type": "http.response.start", "status": 200, "headers": [[b"content-type", b"application/json"]]})
            await send({"type": "http.response.body", "body": body})

        secret = "ev_test_secret_token_987654321"
        mw = evidence_mcp_server.BearerAuthMiddleware(ok_app, secret)

        # Missing header -> 401
        st, body = asyncio.run(_invoke_asgi(mw, None))
        self.assertEqual(st, 401)
        self.assertNotIn(secret, json.dumps(body))

        # Invalid token -> 401
        st, body = asyncio.run(_invoke_asgi(mw, "Bearer wrong-token"))
        self.assertEqual(st, 401)
        self.assertNotIn(secret, json.dumps(body))

        # Malformed Authorization headers -> 401
        for bad in ("", "Basic dXNlcjpwYXNz", "Bearer", "Token " + secret, secret):
            st, body = asyncio.run(_invoke_asgi(mw, bad))
            self.assertEqual(st, 401, f"Expected 401 for {bad!r}")
            self.assertNotIn(secret, json.dumps(body))

        # Valid token -> 200
        st, body = asyncio.run(_invoke_asgi(mw, f"Bearer {secret}"))
        self.assertEqual(st, 200)
        self.assertEqual(body, {"ok": True})

    def test_constant_time_compare_digest_used(self):
        async def ok_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})

        mw = evidence_mcp_server.BearerAuthMiddleware(ok_app, "ev_secret_123")
        with mock.patch("evidence_mcp_server.hmac.compare_digest", return_value=True) as mock_cmp:
            st, _ = asyncio.run(_invoke_asgi(mw, "Bearer ev_secret_123"))
            self.assertEqual(st, 200)
            mock_cmp.assert_called_once()

    def test_missing_production_token_fails_closed(self):
        # Default dev mode without token now fails closed
        with self.assertRaises(RuntimeError):
            evidence_mcp_server.validate_evidence_mcp_startup("sse", "", {})
        with self.assertRaises(RuntimeError):
            evidence_mcp_server.validate_evidence_mcp_startup("streamable-http", "", {})
        # Explicit dev opt-in allows local dev without token
        evidence_mcp_server.validate_evidence_mcp_startup("sse", "", {"ALLOW_INSECURE_MCP_DEV": "1"})
        # Production NEVER permits ALLOW_INSECURE_MCP_DEV=1
        with self.assertRaises(RuntimeError):
            evidence_mcp_server.validate_evidence_mcp_startup(
                "sse", "", {"PRODUCTION_MODE": "1", "ALLOW_INSECURE_MCP_DEV": "1"}
            )
        with self.assertRaises(RuntimeError):
            evidence_mcp_server.validate_evidence_mcp_startup(
                "streamable-http", "", {"AEGIS_ENV": "production", "ALLOW_INSECURE_MCP_DEV": "1"}
            )
        # stdio does not require network token
        evidence_mcp_server.validate_evidence_mcp_startup("stdio", "", {"PRODUCTION_MODE": "1"})
        # valid token in production passes
        evidence_mcp_server.validate_evidence_mcp_startup("sse", "ev_valid_token", {"PRODUCTION_MODE": "1"})

    def test_real_starlette_sse_and_streamable_http_transports(self):
        import socket
        import threading
        import time
        import httpx
        import uvicorn
        from fastapi.testclient import TestClient
        from mcp import ClientSession
        from mcp.client.sse import sse_client

        tok = "ev_integration_test_token_2026"
        sse_app = evidence_mcp_server.BearerAuthMiddleware(
            evidence_mcp_server.mcp.sse_app(host="127.0.0.1"), tok
        )
        sh_app = evidence_mcp_server.BearerAuthMiddleware(
            evidence_mcp_server.mcp.streamable_http_app(), tok
        )

        # 1. ASGI-level /messages & /mcp auth checks
        with TestClient(sse_app) as sse_client_sync:
            self.assertEqual(sse_client_sync.post("/messages", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code, 401)
            self.assertEqual(
                sse_client_sync.post("/messages", headers={"Authorization": "Bearer wrong"}, json={}).status_code, 401
            )
            self.assertEqual(
                sse_client_sync.post("/messages", headers={"Authorization": "Basic abc"}, json={}).status_code, 401
            )

        with TestClient(sh_app) as sh_client:
            self.assertEqual(sh_client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}).status_code, 401)
            self.assertEqual(
                sh_client.post("/mcp", headers={"Authorization": "Bearer wrong"}, json={}).status_code, 401
            )
            self.assertEqual(
                sh_client.post("/mcp", headers={"Authorization": "Token " + tok}, json={}).status_code, 401
            )
            authed_sh = sh_client.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {tok}",
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1.0"},
                    },
                },
            )
            self.assertNotEqual(authed_sh.status_code, 401)

        # 2. Live ephemeral-port Uvicorn SSE server: unauth 401 + authenticated tool discovery & call_tool
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()

        config = uvicorn.Config(sse_app, host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        try:
            for _ in range(30):
                try:
                    r = httpx.get(f"http://127.0.0.1:{port}/sse", timeout=1.0)
                    if r.status_code == 401:
                        break
                except Exception:
                    time.sleep(0.1)

            self.assertEqual(httpx.get(f"http://127.0.0.1:{port}/sse", timeout=2.0).status_code, 401)
            self.assertEqual(
                httpx.get(
                    f"http://127.0.0.1:{port}/sse",
                    headers={"Authorization": "Bearer wrong"},
                    timeout=2.0,
                ).status_code,
                401,
            )

            async def _run_sse():
                async with sse_client(
                    f"http://127.0.0.1:{port}/sse",
                    headers={"Authorization": f"Bearer {tok}"},
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as sess:
                        await sess.initialize()
                        tools = [tool.name for tool in (await sess.list_tools()).tools]
                        self.assertEqual(sorted(tools), ["get_deploy_history", "query_metrics", "search_logs"])
                        res = await sess.call_tool("search_logs", {"incident_id": "IR-001"})
                        payload = json.loads(res.content[0].text)
                        self.assertTrue(payload.get("success"))

            asyncio.run(_run_sse())
        finally:
            server.should_exit = True
            t.join(timeout=3.0)

    def test_actions_and_intel_mcp_auth_no_regression(self):
        async def ok_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b'{"ok":true}'})

        for mod, tok in ((apply_fix_server, "act_tok_123"), (incident_intel_server, "intel_tok_123")):
            mw = mod.BearerAuthMiddleware(ok_app, tok)
            st_bad, _ = asyncio.run(_invoke_asgi(mw, "Bearer wrong"))
            st_ok, _ = asyncio.run(_invoke_asgi(mw, f"Bearer {tok}"))
            self.assertEqual(st_bad, 401)
            self.assertEqual(st_ok, 200)


if __name__ == "__main__":
    unittest.main()
