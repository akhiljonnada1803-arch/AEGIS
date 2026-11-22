import hmac
import json
import os
import sys
import time
import uuid
from pathlib import Path

try:
    from mcp.server import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

try:
    from mcp.types import ToolAnnotations
except ImportError:
    class ToolAnnotations:  # type: ignore
        def __init__(self, **kwargs):
            self.kwargs = kwargs

mcp = MCPServer("incident-actions")

ALLOWED_ACTIONS = {"revert_config", "rollback_deploy", "restart_service", "scale_down"}
ALLOWED_TARGETS = {"checkout-api", "registration-api", "notification-service"}


def get_fixes_log_path() -> Path:
    env_path = os.environ.get("APPLIED_FIXES_PATH", "").strip()
    if env_path:
        return Path(env_path).resolve()
    return Path(__file__).resolve().parent / "applied_fixes.jsonl"


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True))
def apply_fix(action: str, target: str, change_id: str = "", reason: str = "") -> dict:
    """Apply an approved remediation (SIMULATED: only writes a record, changes nothing real).
    action: one of revert_config, rollback_deploy, restart_service, scale_down.
    target: the service name, for example checkout-api.
    change_id: the config change or deploy being reverted, for example CFG-204.
    reason: one sentence of evidence for the fix.
    """
    if action not in ALLOWED_ACTIONS:
        return {"status": "rejected", "reason": f"Unknown action: {action}"}
    if target not in ALLOWED_TARGETS:
        return {"status": "rejected", "reason": f"Unknown target: {target}"}

    record = {
        "operation_id": str(uuid.uuid4()),
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "action": action,
        "target": target,
        "change_id": change_id,
        "reason": (reason or "")[:256],
        "mode": "SIMULATION",
    }
    target_log = get_fixes_log_path()
    target_log.parent.mkdir(parents=True, exist_ok=True)
    with target_log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    return {"status": "simulated_applied", **record}


class BearerAuthMiddleware:
    """Lightweight ASGI middleware enforcing Authorization: Bearer <token> on all incoming HTTP requests."""
    def __init__(self, app, token: str):
        self.app = app
        self.token = token.strip()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            auth_header = headers.get(b"authorization", b"").decode("utf-8", errors="replace").strip()
            expected = f"Bearer {self.token}" if self.token else ""
            is_valid = bool(self.token and hmac.compare_digest(auth_header, expected))
            if not is_valid:
                body = json.dumps({"error": "Unauthorized: invalid or missing bearer token"}).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        [b"content-type", b"application/json"],
                        [b"content-length", str(len(body)).encode("ascii")],
                    ],
                })
                await send({
                    "type": "http.response.body",
                    "body": body,
                })
                return
        await self.app(scope, receive, send)


if __name__ == "__main__":
    transport = sys.argv[1] if len(sys.argv) > 1 else "stdio"
    token = os.environ.get("ACTIONS_MCP_TOKEN", "").strip()

    if transport in ("sse", "--sse"):
        port = int(sys.argv[2]) if len(sys.argv) > 2 else 8792
        host = "127.0.0.1"
        print(f"Starting apply_fix_server on {host}:{port} via SSE...", flush=True)
        if token:
            print("[AUTH] Bearer token protection enabled for incident-actions SSE transport.", flush=True)
            import anyio
            import uvicorn

            starlette_app = mcp.sse_app(host=host)
            authed_app = BearerAuthMiddleware(starlette_app, token)
            config = uvicorn.Config(authed_app, host=host, port=port, log_level="info")
            server = uvicorn.Server(config)
            anyio.run(server.serve)
        else:
            mcp.run(transport="sse", host=host, port=port)
    elif transport in ("streamable-http", "--streamable-http"):
        port = int(sys.argv[2]) if len(sys.argv) > 2 else 8792
        host = "127.0.0.1"
        print(f"Starting apply_fix_server on {host}:{port} via streamable-http...", flush=True)
        mcp.run(transport="streamable-http", host=host, port=port)
    else:
        mcp.run(transport="stdio")
