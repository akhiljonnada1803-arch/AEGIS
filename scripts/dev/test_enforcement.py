#!/usr/bin/env python3
"""
scripts/dev/test_enforcement.py - Direct SSE Server-Side Validation Enforcement Test

Tests whether the live SSE actions server on port 8792 rejects an unvalidated
apply_fix call when ENFORCE_VALIDATION=1 is active, and verifies that the ledger
remains unmodified.
Tokens are loaded securely from .env and NEVER printed.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from mcp import ClientSession
from mcp.client.sse import sse_client

ROOT_DIR = Path(__file__).resolve().parent.parent.parent


def load_env_token(token_key: str) -> str:
    env_file = ROOT_DIR / ".env"
    if env_file.exists():
        with env_file.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith(f"{token_key}="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.environ.get(token_key, "").strip()


async def run_enforcement_test():
    token = load_env_token("ACTIONS_MCP_TOKEN")
    url = "http://127.0.0.1:8792/sse"
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        print(f"Connecting to actions server at {url} (Bearer auth configured)...")
    else:
        print(f"Connecting to actions server at {url} without auth token...")

    fixes_file = ROOT_DIR / "applied_fixes.jsonl"
    initial_line_count = len(fixes_file.read_text(encoding="utf-8").strip().splitlines()) if fixes_file.exists() else 0

    print("\n--- Test 1: Calling apply_fix without prior validate_proposal ---")
    async with sse_client(url, headers=headers) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            print("Connected to MCP session. Calling apply_fix with unvalidated change_id='DEPLOY-UNVALIDATED-999'...")
            
            result = await session.call_tool("apply_fix", {
                "action": "rollback_deploy",
                "target": "checkout-api",
                "change_id": "DEPLOY-UNVALIDATED-999",
                "reason": "Test server-side enforcement rejection",
            })
            
            raw_text = result.content[0].text if result.content else ""
            print("\n[RAW SERVER RESPONSE]:")
            print(raw_text)

            try:
                parsed = json.loads(raw_text)
                if parsed.get("status") == "rejected" and parsed.get("error") == "validation_required":
                    print("\n[SUCCESS] Server properly rejected unvalidated proposal with structured error!")
                    print(f"  status: {parsed.get('status')}")
                    print(f"  error: {parsed.get('error')}")
                    print(f"  enforced: {parsed.get('enforced')}")
                else:
                    print(f"\n[UNEXPECTED RESULT]: Response did not have expected rejection: {parsed}")
            except Exception as e:
                print(f"\n[ERROR] Failed to parse JSON response: {e}")

    final_line_count = len(fixes_file.read_text(encoding="utf-8").strip().splitlines()) if fixes_file.exists() else 0
    print(f"\nLedger check: initial lines = {initial_line_count}, final lines = {final_line_count}")
    if initial_line_count == final_line_count:
        print("[SUCCESS] applied_fixes.jsonl remained unmodified (zero writes).")
    else:
        print("[FAIL] applied_fixes.jsonl was modified!")


if __name__ == "__main__":
    asyncio.run(run_enforcement_test())

