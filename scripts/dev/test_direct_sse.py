#!/usr/bin/env python3
"""
scripts/dev/test_direct_sse.py - Direct SSE Action Bypass Test

Attempts to invoke apply_fix directly over SSE at http://127.0.0.1:8792/sse
bypassing TrueForge's human approval gate.
If bearer token protection is active, tests whether unauthenticated calls are rejected with 401.
"""

import asyncio
import os
import sys
from mcp import ClientSession
from mcp.client.sse import sse_client


async def test_direct_call(token: str = ""):
    url = "http://127.0.0.1:8792/sse"
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        print(f"Connecting to {url} with Authorization: Bearer {token[:6]}...")
    else:
        print(f"Connecting directly to {url} without authentication headers...")

    try:
        async with sse_client(url, headers=headers) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools = await session.list_tools()
                print("Connected! Available tools:", [t.name for t in tools.tools])

                print("Invoking apply_fix directly (bypassing TrueForge harness)...")
                result = await session.call_tool("apply_fix", {
                    "action": "scale_down",
                    "target": "checkout-api",
                    "reason": "DIRECT_BYPASS_VERIFICATION_TEST"
                })
                print("Result content:", [c.text for c in result.content])
                return True
    except Exception as e:
        print(f"Direct call rejected or failed: {e}")
        return False


if __name__ == "__main__":
    passed_token = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("ACTIONS_MCP_TOKEN", "")
    success = asyncio.run(test_direct_call(passed_token))
    if success:
        print("\n⚠️ [RESULT] Direct call SUCCEEDED (server is unauthenticated or token was valid).")
    else:
        print("\n🔒 [RESULT] Direct call REJECTED (server blocked unauthorized connection).")

