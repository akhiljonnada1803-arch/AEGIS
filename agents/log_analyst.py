"""Log Analyst: finds error patterns in application logs using sandbox scripts or MCP tools."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("LogAnalyst")


@dataclass
class LogFindings:
    patterns: list[dict] = field(default_factory=list)  # [{error, count, first_seen, last_seen}]
    top_error: str = ""
    total_errors: int = 0
    success: bool = True
    failure_reason: str = ""


def analyze_logs(
    log_path: str,
    mcp_client: Optional[Any] = None,
    incident_id: str = "",
) -> LogFindings:
    """
    Reads a log file or invokes the MCP search_logs tool to extract error patterns.
    Returns structured findings. Falls back gracefully to direct file analysis if MCP is unavailable.
    """
    # 1. Try MCP tool invocation if available
    if mcp_client and hasattr(mcp_client, "invoke_tool"):
        target_id = incident_id or Path(log_path).parent.name
        try:
            res = mcp_client.invoke_tool(
                "search_logs",
                {"incident_id": target_id},
                caller="log_analyst",
            )
            if res.get("success") is True and "patterns" in res:
                return LogFindings(
                    patterns=res.get("patterns", []),
                    top_error=res.get("top_error", ""),
                    total_errors=res.get("total_errors", 0),
                    success=True,
                )
            elif res.get("status") in ("blocked", "timeout"):
                return LogFindings(
                    success=False,
                    failure_reason=res.get("error", f"MCP tool {res.get('status')}"),
                )
            elif res.get("success") is False:
                logger.warning(f"search_logs MCP returned error for '{target_id}': {res.get('error')}")
        except Exception as e:
            logger.warning(f"search_logs MCP invocation failed for '{target_id}': {e}; falling back to local file")

    # 2. Local file analysis fallback
    path = Path(log_path)
    if not path.exists():
        return LogFindings(success=False, failure_reason=f"Log file not found: {log_path}")

    error_counts: Dict[str, int] = {}
    first_seen: Dict[str, str] = {}
    last_seen: Dict[str, str] = {}

    with open(path, encoding="utf-8") as f:
        for line in f:
            if "[ERROR]" in line or "[WARN]" in line:
                for pattern in [
                    "connection pool exhausted",
                    "NullPointerException",
                    "OutOfMemoryError",
                    "timeout connecting",
                    "HikariPool",
                    "Directory index forbidden by rule",
                    "POSSIBLE BREAK-IN ATTEMPT",
                    "Failed password for invalid user",
                    "Invalid user",
                ]:
                    if pattern.lower() in line.lower():
                        key = pattern
                        error_counts[key] = error_counts.get(key, 0) + 1
                        ts_match = re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", line)
                        ts = ts_match.group() if ts_match else ""
                        if key not in first_seen or ts < first_seen[key]:
                            first_seen[key] = ts
                        if key not in last_seen or ts > last_seen[key]:
                            last_seen[key] = ts
                        break

    patterns = [
        {"error": k, "count": v, "first_seen": first_seen.get(k, ""), "last_seen": last_seen.get(k, "")}
        for k, v in sorted(error_counts.items(), key=lambda x: -x[1])
    ]
    top_error = patterns[0]["error"] if patterns else ""
    total = sum(p["count"] for p in patterns)
    return LogFindings(patterns=patterns, top_error=top_error, total_errors=total)


if __name__ == "__main__":
    log_path = sys.argv[1] if len(sys.argv) > 1 else "data/incidents/db_conn_leak/app.log"
    result = analyze_logs(log_path)
    print(json.dumps(result.__dict__, indent=2))
