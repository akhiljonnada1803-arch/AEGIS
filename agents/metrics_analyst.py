"""Metrics Analyst: detects anomaly onset times from metric time series or MCP tools."""
from __future__ import annotations

import csv
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("MetricsAnalyst")


@dataclass
class MetricsFindings:
    anomalies: list[dict] = field(default_factory=list)  # [{metric, threshold_crossed_at, peak_value, normal_range}]
    success: bool = True
    failure_reason: str = ""


THRESHOLDS = {
    "error_rate_pct": 2.0,
    "5xx_rate_pct": 2.0,
    "db_connections_active": 9,  # near pool max of 10
    "mem_used_pct": 85.0,
    "latency_p99_ms": 500,
}


def analyze_metrics(
    metrics_path: str,
    inject_timeout: bool = False,
    mcp_client: Optional[Any] = None,
    incident_id: str = "",
) -> MetricsFindings:
    """
    Reads metrics CSV or queries the MCP query_metrics tool to detect anomalies.
    inject_timeout simulates a tool failure.
    """
    if inject_timeout:
        time.sleep(0.3)  # brief pause
        return MetricsFindings(success=False, failure_reason="TIMEOUT: metrics tool did not respond within 30s")

    # 1. Try MCP tool invocation if available
    if mcp_client and hasattr(mcp_client, "invoke_tool"):
        target_id = incident_id or Path(metrics_path).parent.name
        try:
            res = mcp_client.invoke_tool(
                "query_metrics",
                {"incident_id": target_id},
                caller="metrics_analyst",
            )
            if res.get("success") is True and "anomalies" in res:
                return MetricsFindings(
                    anomalies=res.get("anomalies", []),
                    success=True,
                )
            elif res.get("status") in ("blocked", "timeout"):
                return MetricsFindings(
                    success=False,
                    failure_reason=res.get("error", f"MCP tool {res.get('status')}"),
                )
            elif res.get("success") is False:
                logger.warning(f"query_metrics MCP returned error for '{target_id}': {res.get('error')}")
        except Exception as e:
            logger.warning(f"query_metrics MCP invocation failed for '{target_id}': {e}; falling back to local file")

    # 2. Local file analysis fallback
    path = Path(metrics_path)
    if not path.exists():
        return MetricsFindings(success=False, failure_reason=f"Metrics file not found: {metrics_path}")

    series: Dict[str, List[tuple]] = {}  # metric -> [(timestamp, value)]
    with open(path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            m = row["metric"]
            if m not in series:
                series[m] = []
            series[m].append((row["timestamp"], float(row["value"])))

    anomalies = []
    for metric, threshold in THRESHOLDS.items():
        if metric not in series:
            continue
        values = series[metric]
        crossed_at = None
        peak = max(v for _, v in values)
        for ts, val in sorted(values):
            if val > threshold and crossed_at is None:
                crossed_at = ts
        if crossed_at:
            anomalies.append({
                "metric": metric,
                "threshold_crossed_at": crossed_at,
                "peak_value": peak,
                "threshold": threshold,
            })

    return MetricsFindings(anomalies=anomalies)


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "data/incidents/db_conn_leak/metrics.csv"
    inject = "--timeout" in sys.argv
    result = analyze_metrics(path, inject_timeout=inject)
    print(json.dumps(result.__dict__, indent=2))
