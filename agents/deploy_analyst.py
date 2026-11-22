"""Deploy Analyst: finds recent deploys and config changes near the alert time using sandbox or MCP tools."""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class DeployFindings:
    suspect_changes: list[dict] = field(default_factory=list)
    all_recent: list[dict] = field(default_factory=list)
    success: bool = True
    failure_reason: str = ""


def analyze_deploys(
    deploys_path: str,
    alert_time: str,
    window_minutes: int = 30,
    mcp_client: Optional[Any] = None,
    incident_id: str = "",
) -> DeployFindings:
    """
    Reads deploys JSON or invokes the MCP get_deploy_history tool to find suspect changes.
    """
    # 1. Try MCP tool invocation if available
    if mcp_client and hasattr(mcp_client, "invoke_tool"):
        target_id = incident_id or Path(deploys_path).parent.name
        try:
            res = mcp_client.invoke_tool(
                "get_deploy_history",
                {"incident_id": target_id, "window_minutes": window_minutes},
                caller="deploy_analyst",
            )
            if res.get("success") is True and "suspect_changes" in res:
                return DeployFindings(
                    suspect_changes=res.get("suspect_changes", []),
                    all_recent=res.get("all_recent", []),
                    success=True,
                )
            elif res.get("status") == "blocked":
                return DeployFindings(
                    success=False,
                    failure_reason=res.get("error", "MCP tool blocked by security gate"),
                )
        except Exception:
            pass

    # 2. Local file analysis fallback
    path = Path(deploys_path)
    if not path.exists():
        return DeployFindings(success=False, failure_reason=f"Deploys file not found: {deploys_path}")

    with open(path, encoding="utf-8") as f:
        deploys = json.load(f)

    alert_dt = datetime.fromisoformat(alert_time.replace("Z", "+00:00"))
    window_start = alert_dt - timedelta(minutes=window_minutes)

    suspects = []
    recent = []
    for d in deploys:
        # Support both "timestamp" and "time" field names
        ts = d.get("timestamp") or d.get("time", "")
        if not ts:
            continue
        d_dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if window_start <= d_dt <= alert_dt:
            recent.append(d)
            # Support both "event_type" and "type" field names
            etype = d.get("event_type") or d.get("type", "")
            if etype in ("config_change", "deploy"):
                suspects.append(d)

    return DeployFindings(suspect_changes=suspects, all_recent=recent)


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "data/incidents/db_conn_leak/deploys.json"
    alert_t = sys.argv[2] if len(sys.argv) > 2 else "2026-11-20T09:02:00Z"
    result = analyze_deploys(path, alert_t)
    print(json.dumps(result.__dict__, indent=2))
