#!/usr/bin/env python3
"""
scripts/dev/run_stability.py - TrueForge Approval Gate Stability Test Harness

Runs sequential approval and rejection turns across multiple cycles, logging:
- Tool call sequence and ordering
- Remediation proposal (action, target, change_id)
- Final turn completion status
- Applied fixes line count delta
- Configurable inter-turn pacing to prevent 429 quota exhaustion
"""

import argparse
import json
import re
import subprocess
import time
from typing import Any, Dict, List, Optional


def run_single_turn(
    mode: str,
    scenario: str = "bad_deploy",
    pacing_s: int = 45,
    auto: bool = True
) -> Dict[str, Any]:
    print(f"\n================ Running mode: {mode} (scenario: {scenario}, pacing: {pacing_s}s) ================")
    start_time = time.time()
    
    cmd = [
        "npx", "tsx", "tests/approval/check_gate.ts",
        mode,
        "--scenario", scenario,
        "--pacing", str(pacing_s)
    ]
    if auto:
        cmd.append("--auto")

    res = subprocess.run(cmd, capture_output=True, text=True, shell=True)
    duration = time.time() - start_time
    out = res.stdout + "\n" + res.stderr

    # Extract details
    tool_calls = re.findall(r"Tool call requested:\s*(\w+)", out)
    if not tool_calls:
        tool_match = re.search(r"\[APPROVAL REQUIRED\] Tool:\s*(\w+)", out)
        if tool_match:
            tool_calls = ["(read tools via SSE)", tool_match.group(1)]

    # Extract proposed arguments
    args_match = re.search(r"\[APPROVAL REQUIRED\] Arguments:\s*(\{.*\})", out)
    action: Optional[str] = None
    target: Optional[str] = None
    change_id: Optional[str] = None
    if args_match:
        try:
            args_json = json.loads(args_match.group(1))
            inp = args_json.get("input", args_json)
            action = inp.get("action")
            target = inp.get("target")
            change_id = inp.get("change_id")
        except Exception:
            pass

    status_match = re.search(r"\[STATUS\] Turn completed with final status:\s*(\w+)", out)
    final_status = status_match.group(1) if status_match else ("done" if res.returncode == 0 else "error")

    # Extract fixes log delta
    delta: Optional[int] = None
    pre_match = re.search(r"Pre-run lines:\s*(\d+)", out)
    post_match = re.search(r"Post-(?:approval|rejection) lines:\s*(\d+)", out)
    if pre_match and post_match:
        delta = int(post_match.group(1)) - int(pre_match.group(1))
    elif "remained strictly unchanged" in out or "remained unchanged" in out:
        delta = 0

    return {
        "mode": mode,
        "scenario": scenario,
        "returncode": res.returncode,
        "action": action,
        "target": target,
        "change_id": change_id,
        "final_status": final_status,
        "delta": delta,
        "duration_s": round(duration, 1),
        "raw_stdout": out,
    }


def main():
    parser = argparse.ArgumentParser(description="Run stability test suite against TrueForge")
    parser.add_argument("--approve-runs", type=int, default=5, help="Number of approve turns to run (default: 5)")
    parser.add_argument("--reject-runs", type=int, default=3, help="Number of reject turns to run (default: 3)")
    parser.add_argument("--scenario", type=str, default="bad_deploy", help="Scenario to test (default: bad_deploy)")
    parser.add_argument("--pacing", type=int, default=45, help="Pacing delay in seconds between turns (default: 45)")
    parser.add_argument("--output", type=str, default="stability_results.json", help="Path to write JSON results")
    args = parser.parse_args()

    results: List[Dict[str, Any]] = []

    # 1. Run approve turns
    for i in range(1, args.approve_runs + 1):
        print(f"--- Approve Run {i}/{args.approve_runs} ---")
        pacing = 0 if i == 1 else args.pacing
        res = run_single_turn("approve", scenario=args.scenario, pacing_s=pacing)
        res["run"] = f"approve-{i}"
        results.append(res)

    # 2. Run reject turns
    for i in range(1, args.reject_runs + 1):
        print(f"--- Reject Run {i}/{args.reject_runs} ---")
        res = run_single_turn("reject", scenario=args.scenario, pacing_s=args.pacing)
        res["run"] = f"reject-{i}"
        results.append(res)

    # Write results
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    # Print summary table
    print("\n=== SUMMARY TABLE ===")
    print(f"{'Run':<12} | {'Scenario':<14} | {'Action':<16} | {'Target':<16} | {'Change ID':<12} | {'Status':<8} | {'Delta':<5}")
    print("-" * 90)
    for r in results:
        print(
            f"{r['run']:<12} | "
            f"{r.get('scenario', '-'):<14} | "
            f"{str(r['action']):<16} | "
            f"{str(r['target']):<16} | "
            f"{str(r['change_id']):<12} | "
            f"{r['final_status']:<8} | "
            f"{str(r['delta']):<5}"
        )


if __name__ == "__main__":
    main()

