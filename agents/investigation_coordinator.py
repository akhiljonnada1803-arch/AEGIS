"""
investigation_coordinator.py — Dispatches investigation agents in parallel with
bounded timeouts, duration tracking, partial results capture, fault isolation,
and optional MCP tool routing.
"""

from __future__ import annotations

import concurrent.futures
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from state import AlertDetails, AnalystExecutionResult, DEFAULT_INVESTIGATION_WINDOW_MINUTES
from agents.log_analyst import analyze_logs
from agents.metrics_analyst import analyze_metrics
from agents.deploy_analyst import analyze_deploys


def run_parallel_investigation(
    incident_dir: str,
    alert: AlertDetails,
    inject_metrics_timeout: bool = False,
    timeout_per_agent_s: float = 5.0,
    mcp_client: Optional[Any] = None,
    custom_tasks: Optional[Dict[str, Tuple[str, Callable[..., Any], tuple]]] = None,
) -> Dict[str, AnalystExecutionResult]:
    """
    Executes Log, Metrics, and Deploy analysts concurrently within a ThreadPoolExecutor.
    Guarantees that a failure or timeout in one analyst does not crash or block the others.
    """
    incident_path = Path(incident_dir)
    log_file = incident_path / "app.log"
    metrics_file = incident_path / "metrics.csv"
    deploys_file = incident_path / "deploys.json"

    if custom_tasks is not None:
        tasks = custom_tasks
    else:
        tasks = {
            "logs": (
                "log_analyst",
                analyze_logs,
                (str(log_file), mcp_client, alert.incident_id),
            ),
            "metrics": (
                "metrics_analyst",
                analyze_metrics,
                (str(metrics_file), inject_metrics_timeout, mcp_client, alert.incident_id),
            ),
            "deploys": (
                "deploy_analyst",
                analyze_deploys,
                (str(deploys_file), alert.triggered_at, DEFAULT_INVESTIGATION_WINDOW_MINUTES, mcp_client, alert.incident_id, alert.service),
            ),
        }

    results: Dict[str, AnalystExecutionResult] = {}
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(tasks)))
    start_time = time.perf_counter()

    try:
        future_to_info = {
            executor.submit(fn, *args): (key, name)
            for key, (name, fn, args) in tasks.items()
        }

        try:
            for future in concurrent.futures.as_completed(future_to_info, timeout=timeout_per_agent_s):
                key, name = future_to_info[future]
                elapsed_ms = (time.perf_counter() - start_time) * 1000.0
                try:
                    res = future.result()
                    success = getattr(res, "success", True)
                    failure_reason = getattr(res, "failure_reason", None)
                    data = getattr(res, "__dict__", {})
                    timeout_occ = "TIMEOUT" in (failure_reason or "").upper()
                    results[key] = AnalystExecutionResult(
                        analyst_name=name,
                        success=success,
                        duration_ms=round(elapsed_ms, 2),
                        data=data,
                        error=failure_reason if not success else None,
                        timeout_occurred=timeout_occ,
                        is_partial=bool(not success and data),
                    )
                except Exception as e:
                    # One analyst raising an exception never affects the others
                    results[key] = AnalystExecutionResult(
                        analyst_name=name,
                        success=False,
                        duration_ms=round(elapsed_ms, 2),
                        data={},
                        error=f"Analyst '{name}' encountered fatal error: {str(e)}",
                        timeout_occurred=False,
                        is_partial=False,
                    )
        except concurrent.futures.TimeoutError:
            pass

        # After the loop (or on timeout), process any future not yet in results
        elapsed_ms = (time.perf_counter() - start_time) * 1000.0
        for future, (key, name) in future_to_info.items():
            if key not in results:
                # If finished just as timeout was hit, keep result
                if future.done() and not future.cancelled():
                    try:
                        res = future.result()
                        success = getattr(res, "success", True)
                        failure_reason = getattr(res, "failure_reason", None)
                        data = getattr(res, "__dict__", {})
                        timeout_occ = "TIMEOUT" in (failure_reason or "").upper()
                        results[key] = AnalystExecutionResult(
                            analyst_name=name,
                            success=success,
                            duration_ms=round(elapsed_ms, 2),
                            data=data,
                            error=failure_reason if not success else None,
                            timeout_occurred=timeout_occ,
                            is_partial=bool(not success and data),
                        )
                        continue
                    except Exception as e:
                        results[key] = AnalystExecutionResult(
                            analyst_name=name,
                            success=False,
                            duration_ms=round(elapsed_ms, 2),
                            data={},
                            error=f"Analyst '{name}' encountered fatal error: {str(e)}",
                            timeout_occurred=False,
                            is_partial=False,
                        )
                        continue

                # Unfinished future: cancel and record timeout
                future.cancel()
                results[key] = AnalystExecutionResult(
                    analyst_name=name,
                    success=False,
                    duration_ms=round(elapsed_ms, 2),
                    data={},
                    error=f"Analyst '{name}' timed out after {timeout_per_agent_s}s",
                    timeout_occurred=True,
                    is_partial=False,
                )
    finally:
        # Cancel any pending futures and shutdown immediately without blocking on hung threads
        for future in future_to_info:
            if not future.done():
                future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)

    return results
