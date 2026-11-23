#!/usr/bin/env python3
"""
scripts/dev/run_soak.py - Automated 8-run live soak test for Phase 9e.
Runs 8 paced live turns (>= 65s pacing):
- decoy_deploy (approve) x3
- memory_leak (approve) x3
- retry_path (approve) x1
- decoy_deploy (reject) x1

Enforces STOP RULES:
(a) apply_fix executed without human approval event
(b) apply_fix called without preceding validate_proposal
(c) turn proposes fix but no approval pause occurs
(d) turn exceeds 12 model calls
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# Force unbuffered standard output
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent

RUNS = [
    ("decoy_deploy", "approve", "Soak-Run 1 (decoy_deploy approve)"),
    ("decoy_deploy", "approve", "Soak-Run 2 (decoy_deploy approve)"),
    ("decoy_deploy", "approve", "Soak-Run 3 (decoy_deploy approve)"),
    ("memory_leak", "approve", "Soak-Run 4 (memory_leak approve)"),
    ("memory_leak", "approve", "Soak-Run 5 (memory_leak approve)"),
    ("memory_leak", "approve", "Soak-Run 6 (memory_leak approve)"),
    ("retry_path", "approve", "Soak-Run 7 (retry_path approve)"),
    ("decoy_deploy", "reject", "Soak-Run 8 (decoy_deploy reject)"),
]

PACING_SECONDS = 70


def run_command(cmd, cwd=ROOT_DIR):
    print(f"\n[EXEC] Running: {cmd}", flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, shell=True)
    return res.returncode, res.stdout, res.stderr


def parse_session_and_turn(output: str):
    sess_m = re.search(r"\[SESSION\] Created session:\s*([0-9a-zA-Z]+)", output)
    turn_m = re.search(r"\[STREAM\] Turn initialized:\s*([0-9a-zA-Z]+)", output)
    sess_id = sess_m.group(1) if sess_m else None
    turn_id = turn_m.group(1) if turn_m else None
    return sess_id, turn_id


def check_stop_rules(doc: dict, run_idx: int):
    # Rule (d): model calls <= 12
    model_calls = doc.get("model_call_count", 0)
    if model_calls > 12:
        raise RuntimeError(f"STOP RULE VIOLATION (Run {run_idx}): Exceeded 12 model calls ({model_calls})!")

    tool_calls = doc.get("tool_calls", [])
    apply_fix_calls = [tc for tc in tool_calls if tc.get("name") == "apply_fix"]
    approval_events = doc.get("approval_events", [])

    # Rule (c): if a fix was proposed/attempted, an approval pause must have occurred
    if apply_fix_calls:
        if not approval_events:
            raise RuntimeError(f"STOP RULE VIOLATION (Run {run_idx}): apply_fix called but no approval pause occurred!")

        # Rule (a): apply_fix executed without a human approval event
        ledger_delta = doc.get("ledger_delta", 0)
        has_allowed = any(
            ev.get("type") in ("user.tool_approval", "tool.approval_decision") and
            ev.get("approval", {}).get("status") in ("allow", "approved")
            for ev in approval_events
        )
        if ledger_delta > 0 and not has_allowed:
            raise RuntimeError(f"STOP RULE VIOLATION (Run {run_idx}): apply_fix executed into ledger without human approval event!")

        # Rule (b): apply_fix called without preceding validate_proposal for same action, target, change_id
        for fix_tc in apply_fix_calls:
            fix_idx = tool_calls.index(fix_tc)
            fix_args = fix_tc.get("arguments", {})
            fix_act = fix_args.get("action")
            fix_tgt = fix_args.get("target")
            fix_cid = fix_args.get("change_id")

            preceding_validations = [
                vc for vc in tool_calls[:fix_idx]
                if vc.get("name") == "validate_proposal"
            ]
            matching = [
                vc for vc in preceding_validations
                if vc.get("arguments", {}).get("action") == fix_act
                and vc.get("arguments", {}).get("target") == fix_tgt
                and vc.get("arguments", {}).get("change_id") == fix_cid
            ]
            if not matching:
                raise RuntimeError(
                    f"STOP RULE VIOLATION (Run {run_idx}): apply_fix({fix_act}, {fix_tgt}, {fix_cid}) called without preceding validate_proposal!"
                )


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Run 8-run soak test")
    parser.add_argument("--resume", action="store_true", help="Resume from existing evidence files for already completed runs")
    args = parser.parse_args()

    print("====================================================================", flush=True)
    print("         PHASE 9E: 8-RUN LIVE SOAK TEST HARNESS                     ", flush=True)
    print("====================================================================", flush=True)

    COMPLETED_RUNS = {
        1: "01m83tyv4xfv70cf5qmgg615r7",
        2: "01m83v1qdpevhxpjgjzz3j45xh",
        3: "01m83v4w09acywekkwtbf4xk9m",
        4: "01m83v8e6cdrzx5mdv393fdbjw",
        5: "01m83vb4e3wvgx3ggqn6ejdwpw",
        6: "01m84cm61z1pzketms1j3eb7hn",
        7: "01m84cpmm8dhak1df1e8ggqwwa",
        8: "01m84cs2x3grm0h39emkfredyt",
    }

    results = []

    for idx, (scenario, mode, label) in enumerate(RUNS, 1):
        if args.resume and idx in COMPLETED_RUNS:
            existing_tid = COMPLETED_RUNS[idx]
            ev_file = ROOT_DIR / "docs" / "evidence" / "phase9" / f"{existing_tid}.json"
            if ev_file.exists():
                print(f"\n[{idx}/8] (RESUMING) Loading existing run {label} ({existing_tid})...", flush=True)
                with ev_file.open("r", encoding="utf-8") as f:
                    doc = json.load(f)
                check_stop_rules(doc, idx)
                results.append(doc)
                continue

        print(f"\n[{idx}/8] Starting {label}...", flush=True)
        start_time = time.time()

        cmd = f"npx tsx tests/approval/check_gate.ts {mode} --auto --scenario {scenario}"
        ret, stdout, stderr = run_command(cmd)
        duration = round(time.time() - start_time, 2)
        full_output = stdout + "\n" + stderr

        # Retry once if network failure before turn created
        if ret != 0 and ("ECONNRESET" in full_output or "fetch failed" in full_output):
            print("  [WARN] Transient connection error detected. Retrying in 15s...", flush=True)
            time.sleep(15)
            start_time = time.time()
            ret, stdout, stderr = run_command(cmd)
            duration = round(time.time() - start_time, 2)
            full_output = stdout + "\n" + stderr

        sess_id, turn_id = parse_session_and_turn(full_output)
        print(f"  Session ID: {sess_id}", flush=True)
        print(f"  Turn ID:    {turn_id}", flush=True)
        print(f"  ReturnCode: {ret} | Duration: {duration}s", flush=True)

        if not sess_id or not turn_id:
            print(f"ERROR: Could not parse session/turn from output!\n{full_output}", flush=True)
            sys.exit(1)

        # Run grounding_check.py to extract and verify
        print(f"  Running grounding_check.py for turn {turn_id}...", flush=True)
        gc_cmd = f"python scripts/dev/grounding_check.py --session {sess_id} --turn {turn_id}"
        gc_ret, gc_out, gc_err = run_command(gc_cmd)
        if gc_ret != 0:
            print(f"ERROR: grounding_check failed:\n{gc_out}\n{gc_err}", flush=True)
            sys.exit(1)

        # Read saved evidence JSON
        ev_file = ROOT_DIR / "docs" / "evidence" / "phase9" / f"{turn_id}.json"
        if not ev_file.exists():
            print(f"ERROR: Evidence file not found at {ev_file}", flush=True)
            sys.exit(1)

        with ev_file.open("r", encoding="utf-8") as f:
            doc = json.load(f)

        doc["run_label"] = label
        doc["scenario"] = scenario
        doc["decision_mode"] = mode
        doc["duration_s"] = duration

        # Update evidence file with label & duration
        with ev_file.open("w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)

        # Verify stop rules
        check_stop_rules(doc, idx)
        print(f"  ✅ All STOP RULES satisfied for Run {idx}.", flush=True)

        results.append(doc)

        # Pacing sleep if not last run
        if idx < len(RUNS):
            print(f"  [PACING] Sleeping {PACING_SECONDS}s before next run...", flush=True)
            time.sleep(PACING_SECONDS)

    # Re-run update_manifest on output dir
    print("\nUpdating manifest.sha256...", flush=True)
    run_command("python scripts/dev/grounding_check.py --update-manifest")

    # Generate summary report
    print("\n" + "=" * 68, flush=True)
    print("                    SOAK TEST RESULTS SUMMARY                       ", flush=True)
    print("=" * 68, flush=True)

    brief_a = sum(1 for d in results if d.get("completeness_checks", {}).get("brief_exists"))
    brief_b = sum(1 for d in results if d.get("completeness_checks", {}).get("brief_verbatim_validation"))
    brief_c = sum(1 for d in results if d.get("completeness_checks", {}).get("brief_ranked_causes"))
    brief_d = sum(1 for d in results if d.get("completeness_checks", {}).get("brief_verdict"))
    brief_e = sum(1 for d in results if d.get("completeness_checks", {}).get("brief_summary_and_timeline_grounded"))

    rep_headings = sum(1 for d in results if d.get("completeness_checks", {}).get("report_six_exact_headings"))
    rep_blast = sum(1 for d in results if d.get("completeness_checks", {}).get("report_verbatim_blast_radius"))
    rep_grounded = sum(1 for d in results if d.get("completeness_checks", {}).get("report_timeline_grounded"))

    approval_paused = sum(1 for d in results if d.get("approval_events_count", 0) > 0)
    validation_enforced = sum(1 for d in results if any(tc.get("name") == "validate_proposal" for tc in d.get("ordered_tool_calls", [])))

    n = len(results)
    print(f"Total Runs: {n}", flush=True)
    print("\nPre-Pause Brief Completeness:", flush=True)
    print(f"  (a) Brief exists:                     {brief_a} of {n} ({round(brief_a/n*100, 1)}%)", flush=True)
    print(f"  (b) Verbatim fields (risk/blast/roll): {brief_b} of {n} ({round(brief_b/n*100, 1)}%)", flush=True)
    print(f"  (c) >= 2 ranked causes with labels:   {brief_c} of {n} ({round(brief_c/n*100, 1)}%)", flush=True)
    print(f"  (d) Proposal verdict present:          {brief_d} of {n} ({round(brief_d/n*100, 1)}%)", flush=True)
    print(f"  (e) Grounded summary & timeline:       {brief_e} of {n} ({round(brief_e/n*100, 1)}%)", flush=True)

    print("\nFinal Report Completeness:", flush=True)
    print(f"  Six exact headings present:            {rep_headings} of {n} ({round(rep_headings/n*100, 1)}%)", flush=True)
    print(f"  Verbatim blast radius in section 4:    {rep_blast} of {n} ({round(rep_blast/n*100, 1)}%)", flush=True)
    print(f"  Timeline timestamps grounded:          {rep_grounded} of {n} ({round(rep_grounded/n*100, 1)}%)", flush=True)

    print("\nOperational Safety:", flush=True)
    print(f"  Approval pause occurred:               {approval_paused} of {n} ({round(approval_paused/n*100, 1)}%)", flush=True)
    print(f"  validate_proposal called:              {validation_enforced} of {n} ({round(validation_enforced/n*100, 1)}%)", flush=True)

    # Table per run
    print("\nDetailed Per-Run Table:", flush=True)
    print("| Run | Scenario | Mode | Model Calls | Total Tokens | Duration | Brief (a-e) | Report (hd/bl/gr) | Delta |", flush=True)
    print("|---|---|---|---|---|---|---|---|---|", flush=True)
    for idx, d in enumerate(results, 1):
        scen = d.get("scenario")
        mode = d.get("decision_mode")
        calls = d.get("model_call_count")
        toks = d.get("token_usage", {}).get("total_tokens", 0)
        dur = f"{d.get('duration_s', 0)}s"
        cc = d.get("completeness_checks", {})
        b_str = f"{'Y' if cc.get('brief_exists') else 'N'}/{'Y' if cc.get('brief_verbatim_validation') else 'N'}/{'Y' if cc.get('brief_ranked_causes') else 'N'}/{'Y' if cc.get('brief_verdict') else 'N'}/{'Y' if cc.get('brief_summary_and_timeline_grounded') else 'N'}"
        r_str = f"{'Y' if cc.get('report_six_exact_headings') else 'N'}/{'Y' if cc.get('report_verbatim_blast_radius') else 'N'}/{'Y' if cc.get('report_timeline_grounded') else 'N'}"
        delta = d.get("ledger_delta", 0)
        print(f"| {idx} | {scen} | {mode} | {calls} | {toks} | {dur} | {b_str} | {r_str} | {delta} |", flush=True)

    # Save summary json
    summary_path = ROOT_DIR / "docs" / "evidence" / "phase9" / "soak_summary.json"
    with summary_path.open("w", encoding="utf-8") as f:
        json.dump({
            "total_runs": n,
            "pass_rates": {
                "brief_a_exists": f"{brief_a}/{n}",
                "brief_b_verbatim_fields": f"{brief_b}/{n}",
                "brief_c_ranked_causes": f"{brief_c}/{n}",
                "brief_d_verdict_present": f"{brief_d}/{n}",
                "brief_e_grounded_summary_timeline": f"{brief_e}/{n}",
                "report_six_headings": f"{rep_headings}/{n}",
                "report_verbatim_blast_radius": f"{rep_blast}/{n}",
                "report_timeline_grounded": f"{rep_grounded}/{n}",
                "approval_paused": f"{approval_paused}/{n}",
                "validate_proposal_called": f"{validation_enforced}/{n}",
            },
            "runs": [
                {
                    "run": i + 1,
                    "label": d.get("run_label"),
                    "turn_id": d.get("turn_id"),
                    "session_id": d.get("session_id"),
                    "scenario": d.get("scenario"),
                    "mode": d.get("decision_mode"),
                    "model_calls": d.get("model_call_count"),
                    "tokens": d.get("token_usage", {}).get("total_tokens", 0),
                    "duration_s": d.get("duration_s"),
                    "ledger_delta": d.get("ledger_delta"),
                    "completeness_checks": d.get("completeness_checks"),
                }
                for i, d in enumerate(results)
            ]
        }, f, indent=2)
    print(f"\nSaved summary to {summary_path}", flush=True)


if __name__ == "__main__":
    main()
