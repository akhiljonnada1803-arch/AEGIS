"""Shared ASGI bearer-auth middleware and transport runner for AEGIS MCP servers."""

from __future__ import annotations

import hmac
import json
import logging
import sys
from typing import Any, Optional

from security.structured_logging import get_structured_logger, log_event

_default_logger = get_structured_logger("mcp-http", "aegis.mcp_http")


class BearerAuthMiddleware:
    """Lightweight ASGI middleware enforcing Authorization: Bearer <token> on HTTP requests."""

    def __init__(self, app: Any, token: str, logger: Optional[logging.Logger] = None):
        self.app = app
        self.token = token.strip()
        self._logger = logger or _default_logger

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            auth_header = headers.get(b"authorization", b"").decode("utf-8", errors="replace").strip()
            expected = f"Bearer {self.token}" if self.token else ""
            is_valid = bool(self.token and hmac.compare_digest(auth_header, expected))
            if not is_valid:
                log_event(self._logger, logging.WARNING, "mcp.auth.failed", outcome="unauthorized", path=scope.get("path"))
                body = json.dumps({"error": "Unauthorized: invalid or missing bearer token"}).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        [b"content-type", b"application/json"],
                        [b"content-length", str(len(body)).encode("ascii")],
                    ],
                })
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def serve_mcp_transport(
    mcp: Any,
    transport: str,
    token: str,
    default_port: int,
    logger: Optional[logging.Logger] = None,
) -> None:
    """Serve an MCPServer instance over sse, streamable-http, or stdio."""
    log = logger or _default_logger
    host = "127.0.0.1"
    if transport in ("sse", "--sse", "streamable-http", "--streamable-http"):
        norm_transport = "sse" if transport in ("sse", "--sse") else "streamable-http"
        port = int(sys.argv[2]) if len(sys.argv) > 2 else default_port
        log_event(log, logging.INFO, "mcp.server.starting", outcome="starting", transport=norm_transport, port=port)
        if token:
            log_event(log, logging.INFO, "mcp.auth.enabled", outcome="enabled", transport=norm_transport, port=port)
            import anyio
            import uvicorn

            starlette_app = mcp.sse_app(host=host) if norm_transport == "sse" else mcp.streamable_http_app()
            authed_app = BearerAuthMiddleware(starlette_app, token, logger=log)
            config = uvicorn.Config(authed_app, host=host, port=port, log_level="info")
            server = uvicorn.Server(config)
            anyio.run(server.serve)
        else:
            mcp.run(transport=norm_transport, host=host, port=port)
    else:
        mcp.run(transport="stdio")
