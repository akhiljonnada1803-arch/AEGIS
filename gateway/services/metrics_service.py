"""Thread-safe, bounded-label process-local operational metrics for AEGIS Gateway."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any, Dict, Tuple

_ALLOWED_SERVICES = frozenset({"evidence-mcp", "actions-mcp", "intel-mcp", "trueforge", "gateway"})
_ALLOWED_OUTCOMES = frozenset(
    {
        "success",
        "failure",
        "timeout",
        "rate_limited",
        "simulated_applied",
        "rejected",
        "error",
        "still_failing",
        "partially_recovered",
        "inconclusive",
        "split_failure",
        "verification_failed",
    }
)
_ALLOWED_DBS = frozenset({"gateway_db", "approvals_db", "auth_db"})


def _bound(val: str, allowed: frozenset[str], fallback: str = "other") -> str:
    v = (val or "").strip().lower()
    return v if v in allowed else fallback


class OperationalMetrics:
    """Process-local operational counters and latency summaries with strictly bounded labels."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: Dict[str, Dict[Tuple[str, ...], int]] = {
            "mcp_requests_total": {},
            "mcp_tool_failures_total": {},
            "trueforge_turns_total": {},
            "gemini_rate_limits_total": {},
            "actions_mcp_executions_total": {},
            "verification_failures_total": {},
            "reconciliations_total": {},
            "incident_escalations_total": {},
            "db_health_degradations_total": {},
        }
        self._latencies: Dict[str, Dict[str, float]] = {}

    def _inc(self, metric: str, labels: Tuple[str, ...], amount: int = 1) -> None:
        with self._lock:
            bucket = self._counters[metric]
            bucket[labels] = bucket.get(labels, 0) + amount

    def record_mcp_request(self, service: str, outcome: str) -> None:
        self._inc("mcp_requests_total", (_bound(service, _ALLOWED_SERVICES), _bound(outcome, _ALLOWED_OUTCOMES)))

    def record_mcp_tool_failure(self, service: str, tool: str) -> None:
        safe_tool = (tool or "unknown").strip()[:32]
        if safe_tool not in ("apply_fix", "verify_fix", "validate_proposal", "search_logs", "query_metrics", "get_deploy_history"):
            safe_tool = "other"
        self._inc("mcp_tool_failures_total", (_bound(service, _ALLOWED_SERVICES), safe_tool))

    def record_trueforge_turn(self, outcome: str) -> None:
        self._inc("trueforge_turns_total", (_bound(outcome, _ALLOWED_OUTCOMES),))

    def record_gemini_rate_limit(self) -> None:
        self._inc("gemini_rate_limits_total", ("google-gemini",))

    def record_actions_execution(self, outcome: str) -> None:
        self._inc("actions_mcp_executions_total", (_bound(outcome, _ALLOWED_OUTCOMES),))

    def record_verification_failure(self, outcome: str) -> None:
        self._inc("verification_failures_total", (_bound(outcome, _ALLOWED_OUTCOMES),))

    def record_reconciliation(self, success: bool) -> None:
        self._inc("reconciliations_total", ("success" if success else "failure",))

    def record_escalation(self, reason: str) -> None:
        self._inc("incident_escalations_total", (_bound(reason, _ALLOWED_OUTCOMES),))

    def record_db_degradation(self, db_name: str) -> None:
        self._inc("db_health_degradations_total", (_bound(db_name, _ALLOWED_DBS),))

    def observe_latency(self, operation: str, duration_ms: float) -> None:
        op = operation if operation in ("trueforge_turn", "actions_mcp_execute", "trueforge_verification", "reconciliation") else "other"
        val = max(0.0, float(duration_ms))
        with self._lock:
            stat = self._latencies.get(op)
            if stat is None:
                self._latencies[op] = {"count": 1, "total_ms": val, "min_ms": val, "max_ms": val}
            else:
                stat["count"] += 1
                stat["total_ms"] += val
                stat["min_ms"] = min(stat["min_ms"], val)
                stat["max_ms"] = max(stat["max_ms"], val)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            counters_out: Dict[str, Dict[str, int]] = {}
            for name, bucket in self._counters.items():
                counters_out[name] = {",".join(labels): count for labels, count in sorted(bucket.items())}
            lat_out: Dict[str, Dict[str, Any]] = {}
            for op, st in self._latencies.items():
                cnt = int(st["count"])
                lat_out[op] = {
                    "count": cnt,
                    "total_ms": round(st["total_ms"], 2),
                    "min_ms": round(st["min_ms"], 2),
                    "max_ms": round(st["max_ms"], 2),
                    "avg_ms": round(st["total_ms"] / cnt, 2) if cnt else 0.0,
                }
        return {
            "scope": "process_local",
            "counters": counters_out,
            "latencies_ms": lat_out,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
