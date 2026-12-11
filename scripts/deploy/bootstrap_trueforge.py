"""Idempotent bootstrap for TrueForge model provider, MCP servers, and agent manifest.

Uses verified @truefoundry/trueforge v0.188.0 HTTP API routes:
- GET  /healthz
- PUT  /api/v1/settings/model-providers
- PUT  /api/v1/settings/mcp-servers
- GET  /api/v1/agents
- POST /api/v1/agents
- PUT  /api/v1/agents/{agent_id}
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

ROOT_DIR = Path(__file__).resolve().parents[2]
AGENT_MANIFEST_PATH = ROOT_DIR / "config" / "trueforge" / "agent_manifest.json"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL_NAME = "gemini-3-1-flash-lite"
DEFAULT_GEMINI_MODEL_ID = "gemini-3.1-flash-lite-preview"


class BootstrapError(RuntimeError):
    """Raised when TrueForge bootstrap fails closed."""


def _http_json(
    method: str,
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise BootstrapError(f"{method} {url} failed with HTTP {exc.code}: {body[:400]}") from exc
    except urllib.error.URLError as exc:
        raise BootstrapError(f"{method} {url} connection error: {exc.reason}") from exc


def _auth_headers(trueforge_api_key: Optional[str]) -> Dict[str, str]:
    if trueforge_api_key:
        return {"Authorization": f"Bearer {trueforge_api_key}"}
    return {}


def register_gemini_provider(
    base_url: str,
    gemini_api_key: str,
    model_short_name: str = DEFAULT_GEMINI_MODEL_NAME,
    model_id: str = DEFAULT_GEMINI_MODEL_ID,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    if not gemini_api_key.strip():
        raise BootstrapError("GEMINI_API_KEY is required to register the google-gemini provider in TrueForge.")
    payload = {
        "manifest": {
            "type": "google-gemini",
            "base_url": DEFAULT_GEMINI_BASE_URL,
            "auth": {"api_key": gemini_api_key.strip()},
            "models": [
                {
                    "name": model_short_name,
                    "model_id": model_id,
                    "properties": {},
                }
            ],
        }
    }
    return _http_json(
        "PUT",
        f"{base_url.rstrip('/')}/api/v1/settings/model-providers",
        payload=payload,
        headers=headers,
    )


def register_mcp_servers(
    base_url: str,
    tokens: Dict[str, str],
    headers: Optional[Dict[str, str]] = None,
) -> None:
    servers = [
        (
            "incident-evidence",
            "http://127.0.0.1:8791/sse",
            "AEGIS Evidence MCP Server (logs, metrics, deployment history)",
            tokens.get("EVIDENCE_MCP_TOKEN", ""),
        ),
        (
            "incident-actions",
            "http://127.0.0.1:8792/sse",
            "AEGIS Actions MCP Server (approval-gated simulated remediation)",
            tokens.get("ACTIONS_MCP_TOKEN", ""),
        ),
        (
            "incident-intel",
            "http://127.0.0.1:8793/sse",
            "AEGIS Incident Intelligence MCP Server (root cause, validation, verification)",
            tokens.get("INTEL_MCP_TOKEN", ""),
        ),
    ]
    for name, sse_url, description, token in servers:
        if not token.strip():
            raise BootstrapError(f"Missing MCP bearer token for '{name}'.")
        payload = {
            "manifest": {
                "type": "remote",
                "name": name,
                "url": sse_url,
                "description": description,
                "auth": {
                    "type": "header",
                    "headers": {"Authorization": f"Bearer {token.strip()}"},
                },
            }
        }
        _http_json(
            "PUT",
            f"{base_url.rstrip('/')}/api/v1/settings/mcp-servers",
            payload=payload,
            headers=headers,
        )


def upsert_incident_orchestrator_agent(
    base_url: str,
    model_short_name: str = DEFAULT_GEMINI_MODEL_NAME,
    manifest_path: Path = AGENT_MANIFEST_PATH,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    if not manifest_path.exists():
        raise BootstrapError(f"Agent manifest not found at {manifest_path}")
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    agent_name = raw["name"]
    description = raw["description"]
    manifest = raw["manifest"]
    manifest.setdefault("model", {})["name"] = f"google-gemini/{model_short_name}"

    query = urllib.parse.urlencode({"agent_name": agent_name})
    listing = _http_json(
        "GET",
        f"{base_url.rstrip('/')}/api/v1/agents?{query}",
        headers=headers,
    )
    existing = next((a for a in listing.get("data", []) if a.get("name") == agent_name), None)
    if existing and existing.get("id"):
        agent_id = existing["id"]
        return _http_json(
            "PUT",
            f"{base_url.rstrip('/')}/api/v1/agents/{agent_id}",
            payload={"description": description, "manifest": manifest},
            headers=headers,
        )
    return _http_json(
        "POST",
        f"{base_url.rstrip('/')}/api/v1/agents",
        payload={"name": agent_name, "description": description, "manifest": manifest},
        headers=headers,
    )


def bootstrap_all(env: Optional[Dict[str, str]] = None) -> None:
    cfg = env if env is not None else os.environ
    base_url = cfg.get("TRUEFORGE_URL", "http://127.0.0.1:8790").strip().rstrip("/")
    api_key = cfg.get("TRUEFORGE_API_KEY", "").strip() or None
    headers = _auth_headers(api_key)

    gemini_key = cfg.get("GEMINI_API_KEY", "").strip()
    model_short = cfg.get("AEGIS_GEMINI_MODEL_NAME", DEFAULT_GEMINI_MODEL_NAME).strip() or DEFAULT_GEMINI_MODEL_NAME
    model_id = cfg.get("AEGIS_GEMINI_MODEL_ID", DEFAULT_GEMINI_MODEL_ID).strip() or DEFAULT_GEMINI_MODEL_ID

    health = _http_json("GET", f"{base_url}/healthz", headers=headers)
    if health.get("status") != "ok":
        raise BootstrapError(f"TrueForge /healthz returned unexpected payload: {health}")

    register_gemini_provider(
        base_url=base_url,
        gemini_api_key=gemini_key,
        model_short_name=model_short,
        model_id=model_id,
        headers=headers,
    )
    register_mcp_servers(
        base_url=base_url,
        tokens={
            "EVIDENCE_MCP_TOKEN": cfg.get("EVIDENCE_MCP_TOKEN", ""),
            "ACTIONS_MCP_TOKEN": cfg.get("ACTIONS_MCP_TOKEN", ""),
            "INTEL_MCP_TOKEN": cfg.get("INTEL_MCP_TOKEN", ""),
        },
        headers=headers,
    )
    upsert_incident_orchestrator_agent(
        base_url=base_url,
        model_short_name=model_short,
        headers=headers,
    )


def main() -> int:
    try:
        bootstrap_all()
        print("TrueForge bootstrap completed successfully.")
        return 0
    except BootstrapError as exc:
        print(f"TrueForge bootstrap failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
