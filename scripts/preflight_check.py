#!/usr/bin/env python3
"""
scripts/preflight_check.py — Live TrueForge & MCP Security Preflight Verification.

Checks (without ever printing secret values):
  1. Required security secrets in .env / environment:
     - ACTIONS_MCP_TOKEN
     - INTEL_MCP_TOKEN
     - APPROVAL_SIGNING_SECRET
  2. Gemini provider configuration (TrueForge /api/v1/settings/model-providers or GEMINI_API_KEY)
  3. TrueForge runtime availability (http://localhost:8790 or http://127.0.0.1:8790)
  4. MCP SSE server availability (8791, 8792, 8793)
  5. Agent manifest (config/trueforge/agent_manifest.json) & TrueForge registration status.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

ROOT_DIR = Path(__file__).resolve().parent.parent

PLACEHOLDERS = {
    "your_actions_mcp_token_here",
    "your_intel_mcp_token_here",
    "your_dedicated_approval_signing_secret_here",
    "your-gemini-api-key",
}


def load_env_map() -> Dict[str, str]:
    merged: Dict[str, str] = {}
    env_file = ROOT_DIR / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            merged[k.strip()] = v.strip()
    for k in ("ACTIONS_MCP_TOKEN", "INTEL_MCP_TOKEN", "APPROVAL_SIGNING_SECRET", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = os.environ.get(k, "").strip()
        if val:
            merged[k] = val
    return merged


def is_secret_valid(env_map: Dict[str, str], key: str) -> bool:
    val = env_map.get(key, "").strip()
    return bool(val and val not in PLACEHOLDERS)


def check_port(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_json(url: str, timeout: float = 1.5) -> Optional[Any]:
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def main() -> int:
    env_map = load_env_map()

    print("=" * 72)
    print("  AEGIS LIVE TRUEFORGE PREFLIGHT CHECK")
    print("=" * 72)

    # 1. Secrets check (booleans only, never print values)
    sec_actions = is_secret_valid(env_map, "ACTIONS_MCP_TOKEN")
    sec_intel = is_secret_valid(env_map, "INTEL_MCP_TOKEN")
    sec_approval = is_secret_valid(env_map, "APPROVAL_SIGNING_SECRET")

    print("\n[1] Security Secrets & Enforcement:")
    print(f"  - ACTIONS_MCP_TOKEN:       {'PRESENT' if sec_actions else 'MISSING/PLACEHOLDER'}")
    print(f"  - INTEL_MCP_TOKEN:         {'PRESENT' if sec_intel else 'MISSING/PLACEHOLDER'}")
    print(f"  - APPROVAL_SIGNING_SECRET: {'PRESENT' if sec_approval else 'MISSING/PLACEHOLDER'}")

    # 2. MCP SSE Servers
    p8791 = check_port(8791)
    p8792 = check_port(8792)
    p8793 = check_port(8793)
    print("\n[2] MCP SSE Servers:")
    print(f"  - Evidence MCP (8791):       {'AVAILABLE' if p8791 else 'UNAVAILABLE'}")
    print(f"  - Apply-Fix MCP (8792):      {'AVAILABLE' if p8792 else 'UNAVAILABLE'}")
    print(f"  - Incident-Intel MCP (8793): {'AVAILABLE' if p8793 else 'UNAVAILABLE'}")

    # 3. TrueForge Runtime & Gemini Provider
    tf_url = None
    tf_agents = None
    for candidate in ("http://localhost:8790", "http://127.0.0.1:8790"):
        data = get_json(f"{candidate}/api/v1/agents")
        if data is not None:
            tf_url = candidate
            tf_agents = data.get("data", [])
            break

    gemini_configured = is_secret_valid(env_map, "GEMINI_API_KEY") or is_secret_valid(env_map, "GOOGLE_API_KEY")
    tf_mcp_count = 0
    if tf_url:
        prov_data = get_json(f"{tf_url}/api/v1/settings/model-providers") or {}
        if prov_data.get("data"):
            gemini_configured = True
        mcp_data = get_json(f"{tf_url}/api/v1/mcp-servers") or {}
        tf_mcp_count = len(mcp_data.get("data", []))

    print("\n[3] TrueForge & Gemini Provider:")
    print(f"  - TrueForge Runtime (8790):  {'AVAILABLE (' + tf_url + ')' if tf_url else 'UNAVAILABLE'}")
    print(f"  - Gemini Provider:           {'CONFIGURED' if gemini_configured else 'MISSING'}")
    if tf_url:
        print(f"  - Registered Agents:         {len(tf_agents or [])}")
        print(f"  - Registered MCP Servers:    {tf_mcp_count}")

    # 4. Local Manifest Check
    manifest_ok = False
    manifest_path = ROOT_DIR / "config" / "trueforge" / "agent_manifest.json"
    if manifest_path.exists():
        try:
            m = json.loads(manifest_path.read_text(encoding="utf-8"))
            instr = m.get("manifest", {}).get("instructions", "")
            manifest_ok = all(tok in instr for tok in ("proposal_id", "validate_proposal", "apply_fix", "verify_fix"))
        except Exception:
            manifest_ok = False
    print("\n[4] Agent Manifest & Contract:")
    print(f"  - agent_manifest.json:       {'VALID' if manifest_ok else 'INVALID/MISSING'}")

    all_ready = sec_actions and sec_intel and sec_approval and p8791 and p8792 and p8793 and bool(tf_url) and gemini_configured and manifest_ok
    print("\n" + "=" * 72)
    print(f"  OVERALL LIVE READINESS: {'READY' if all_ready else 'NOT READY (see MISSING/UNAVAILABLE items above)'}")
    print("=" * 72)
    return 0 if all_ready else 1


if __name__ == "__main__":
    sys.exit(main())

