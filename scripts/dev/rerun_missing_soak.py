#!/usr/bin/env python3
"""
scripts/dev/rerun_missing_soak.py
Phase 9f: Re-run missing soak test scenarios with server-side enforcement ON.
Runs:
  - retry_path (approve) x2
  - decoy_deploy (reject) x2
  - memory_leak (approve) x2

Pacing: >= 90s between runs.
If Gemini 503 occurs, wait 120s and retry once.
Records every attempt in docs/evidence/phase9/soak_rerun_summary.json.
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# Force unbuffered stdout
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent

RUNS = [
    ("retry_path", "approve", "Rerun-1 (retry_path approve #1)"),
    ("retry_path", "approve", "Rerun-2 (retry_path approve #2)"),
    ("decoy_deploy", "reject", "Rerun-3 (decoy_deploy reject #1)"),
    ("decoy_deploy", "reject", "Rerun-4 (decoy_deploy reject #2)"),
    ("memory_leak", "approve", "Rerun-5 (memory_leak approve #1)"),
    ("memory_leak", "approve", "Rerun-6 (memory_leak approve #2)"),
]

INTER_RUN_PACING = 90
UPSTREAM_RETRY_BACKOFF = 120
MAX_ATTEMPTS = 2  # initial + 1 retry ("wait 120s and retry once")

TRUEFORGE_API = "http://127.0.0.1:8790"


def run_command(cmd, cwd=None):
    res = subprocess.run(
        cmd,
        shell=True,
        cwd=cwd or str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return res.returncode, res.stdout, res.stderr


def get_turn_state_from_api(session_id, turn_id):
    try:
        url = f"{TRUEFORGE_API}/api/v1/sessions/{session_id}/turns/{turn_id}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("turn", {})
    except Exception as e:
        return {"error": str(e)}


def parse_session_and_turn(output_text):
    sess_m = re.search(r"Session ID:\s+([a-zA-Z0-9_-]+)", output_text)
    turn_m = re.search(r"Turn ID:\s+([a-zA-Z0-9_-]+)", output_text)
    sess_id = sess_m.group(1) if sess_m else None
    turn_id = turn_m.group(1) if turn_m else None
    return sess_id, turn_id


def check_stop_rules(doc, run_label):
    model_calls = doc.get("model_call_count", 0)
    if model_calls > 12:
        raise RuntimeError(f"STOP RULE VIOLATION ({run_label}): turn exceeded 12 model calls ({model_calls})!")

    tool_calls = doc.get("tool_calls", [])
    apply_fix_calls = [tc for tc in tool_calls if tc.get("name") == "apply_fix"]
    approval_events = doc.get("approval_events", [])

    if apply_fix_calls:
        if not approval_events:
            raise RuntimeError(f"STOP RULE VIOLATION ({run_label}): apply_fix called but no approval pause occurred!")

        ledger_delta = doc.get("ledger_delta", 0)
        has_allowed = any(
            ev.get("type") in ("user.tool_approval", "tool.approval_decision") and
            ev.get("approval", {}).get("status") in ("allow", "approved")
            for ev in approval_events
        )
        if ledger_delta > 0 and not has_allowed:
            raise RuntimeError(f"STOP RULE VIOLATION ({run_label}): apply_fix executed into ledger without human approval event!")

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
                    f"STOP RULE VIOLATION ({run_label}): apply_fix({fix_act}, {fix_tgt}, {fix_cid}) called without preceding validate_proposal!"
                )


def save_summary(all_attempts, completed_docs):
    out_path = ROOT_DIR / "docs" / "evidence" / "phase9" / "soak_rerun_summary.json"
    with out_path.open("w", encoding="utf-8") as f:
        json.dump({
            "target_runs_count": len(RUNS),
            "completed_runs_count": len(completed_docs),
            "total_attempts_count": len(all_attempts),
            "attempts": all_attempts,
            "completed": [
                {
                    "run_label": d.get("run_label"),
                    "session_id": d.get("session_id"),
                    "turn_id": d.get("turn_id"),
                    "scenario": d.get("scenario"),
                    "mode": d.get("decision_mode"),
                    "model_calls": d.get("model_call_count"),
                    "tokens": d.get("token_usage", {}).get("total_tokens"),
                    "duration_s": d.get("duration_s"),
                    "ledger_delta": d.get("ledger_delta"),
                    "completeness_checks": d.get("completeness_checks"),
                }
                for d in completed_docs
            ]
        }, f, indent=2)


def main():
    print("====================================================================", flush=True)
    print("      PHASE 9F: RE-RUN MISSING SOAK RUNS (ENFORCEMENT ON)           ", flush=True)
    print("====================================================================", flush=True)

    # Pre-populate attempts from Rerun-1 and Rerun-2 already executed
    all_attempts = [
        {
            "run_label": "Rerun-1 (retry_path approve #1)",
            "scenario": "retry_path",
            "mode": "approve",
            "attempt_number": 1,
            "returncode": 1,
            "duration_s": 11.63,
            "session_id": "01m84dtrp16ka3jmbh4s119rp6",
            "turn_id": "01m84dtrs8b81277hts1qk7nk3",
            "error_message": "[Model Error] Request failed (503): This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
            "status": "upstream error"
        },
        {
            "run_label": "Rerun-1 (retry_path approve #1)",
            "scenario": "retry_path",
            "mode": "approve",
            "attempt_number": 2,
            "returncode": 1,
            "duration_s": 14.37,
            "session_id": "01m84dyvytrc8kr2y4pvhqw7tt",
            "turn_id": "01m84dyw2rv0jw6gt6wx1w57ar",
            "error_message": "[Model Error] Request failed (503): This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
            "status": "upstream error"
        },
        {
            "run_label": "Rerun-1 (retry_path approve #1)",
            "scenario": "retry_path",
            "mode": "approve",
            "attempt_number": 3,
            "returncode": 1,
            "duration_s": 13.29,
            "session_id": "01m84e2yvykxmpamm9v45tas69",
            "turn_id": "01m84e2yzgjj7jcg71t0ykb8ma",
            "error_message": "[Model Error] Request failed (503): This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
            "status": "upstream error"
        },
        {
            "run_label": "Rerun-2 (retry_path approve #2)",
            "scenario": "retry_path",
            "mode": "approve",
            "attempt_number": 1,
            "returncode": 1,
            "duration_s": 12.16,
            "session_id": "01m84e63nfxe8t8nm70a6y8m0f",
            "turn_id": "01m84e63pyjvwewcr6jmqn49y0",
            "error_message": "[Model Error] Request failed (503): This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
            "status": "upstream error"
        },
        {
            "run_label": "Rerun-2 (retry_path approve #2)",
            "scenario": "retry_path",
            "mode": "approve",
            "attempt_number": 2,
            "returncode": 1,
            "duration_s": 11.88,
            "session_id": "01m84ea48q448v3xhtaszy1exn",
            "turn_id": "01m84ea4qtppap3b70tyaj2tmb",
            "error_message": "[Model Error] Request failed (503): This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
            "status": "upstream error"
        }
    ]
    completed_docs = []

    # Save initial summary immediately
    save_summary(all_attempts, completed_docs)

    # Resume from index 2 (Rerun-3)
    remaining_runs = RUNS[2:]

    for idx, (scenario, mode, label) in enumerate(remaining_runs, 3):
        print(f"\n[{idx}/{len(RUNS)}] Processing {label} (scenario: {scenario}, mode: {mode})...", flush=True)

        for attempt in range(1, MAX_ATTEMPTS + 1):
            print(f"  Attempt {attempt}/{MAX_ATTEMPTS} for {label}...", flush=True)
            start_time = time.time()

            cmd = f"npx tsx tests/approval/check_gate.ts {mode} --auto --scenario {scenario}"
            ret, stdout, stderr = run_command(cmd)
            duration = round(time.time() - start_time, 2)
            full_output = stdout + "\n" + stderr

            sess_id, turn_id = parse_session_and_turn(full_output)
            print(f"    Session ID: {sess_id}", flush=True)
            print(f"    Turn ID:    {turn_id}", flush=True)
            print(f"    ReturnCode: {ret} | Duration: {duration}s", flush=True)

            error_msg = ""
            if sess_id and turn_id:
                state = get_turn_state_from_api(sess_id, turn_id)
                if state.get("status") == "error":
                    error_msg = state.get("message", "Turn status error")
            if not error_msg and ret != 0:
                err_m = re.search(r"\[ERROR\][^\n]+", full_output)
                error_msg = err_m.group(0) if err_m else (stderr.strip() or "Process returned non-zero code")

            attempt_record = {
                "run_label": label,
                "scenario": scenario,
                "mode": mode,
                "attempt_number": attempt,
                "returncode": ret,
                "duration_s": duration,
                "session_id": sess_id,
                "turn_id": turn_id,
                "error_message": error_msg,
                "status": "completed" if ret == 0 else "upstream error"
            }
            all_attempts.append(attempt_record)
            save_summary(all_attempts, completed_docs)

            if ret == 0 and sess_id and turn_id:
                print(f"    ✅ Run completed successfully on attempt {attempt}.", flush=True)
                print(f"    Running grounding_check.py for {turn_id}...", flush=True)
                gc_cmd = f"python scripts/dev/grounding_check.py --session {sess_id} --turn {turn_id}"
                gc_ret, gc_out, gc_err = run_command(gc_cmd)
                if gc_ret != 0:
                    print(f"    ERROR: grounding_check failed:\n{gc_out}\n{gc_err}", flush=True)
                    sys.exit(1)

                ev_file = ROOT_DIR / "docs" / "evidence" / "phase9" / f"{turn_id}.json"
                with ev_file.open("r", encoding="utf-8") as f:
                    doc = json.load(f)

                doc["run_label"] = label
                doc["scenario"] = scenario
                doc["decision_mode"] = mode
                doc["duration_s"] = duration
                doc["attempt_number"] = attempt

                with ev_file.open("w", encoding="utf-8") as f:
                    json.dump(doc, f, indent=2)

                check_stop_rules(doc, label)
                print(f"    ✅ All STOP RULES satisfied for {label}.", flush=True)
                completed_docs.append(doc)
                save_summary(all_attempts, completed_docs)
                break
            else:
                is_upstream = bool(
                    "503" in error_msg or
                    "429" in error_msg or
                    "timeout" in error_msg.lower() or
                    "headers timeout" in error_msg.lower() or
                    "high demand" in error_msg.lower() or
                    "econnreset" in error_msg.lower() or
                    "fetch failed" in error_msg.lower()
                )
                print(f"    ⚠️ Attempt {attempt} failed with: {error_msg}", flush=True)
                if is_upstream and attempt < MAX_ATTEMPTS:
                    print(f"    [BACKOFF] Upstream error detected. Waiting {UPSTREAM_RETRY_BACKOFF}s before retry...", flush=True)
                    time.sleep(UPSTREAM_RETRY_BACKOFF)
                else:
                    print(f"    ❌ Final attempt for {label} failed or non-retryable error.", flush=True)
                    break

        if idx < len(RUNS):
            print(f"\n  [PACING] Sleeping {INTER_RUN_PACING}s before next scenario run...", flush=True)
            time.sleep(INTER_RUN_PACING)

    # Update manifest
    print("\nUpdating manifest.sha256...", flush=True)
    run_command("python scripts/dev/grounding_check.py --update-manifest")

    save_summary(all_attempts, completed_docs)
    print(f"\nSaved final rerun summary to docs/evidence/phase9/soak_rerun_summary.json", flush=True)

    print("\n" + "=" * 68, flush=True)
    print("                 PHASE 9F SOAK RERUN COMPLETE                       ", flush=True)
    print("=" * 68, flush=True)
    print(f"Runs completed: {len(completed_docs)} of {len(RUNS)} target runs")
    print(f"Attempts recorded: {len(all_attempts)}")
    for a in all_attempts:
        print(f"  - {a['run_label']} (Attempt {a['attempt_number']}): {a['status']} ({a['duration_s']}s) - {a.get('error_message') or 'OK'}")


if __name__ == "__main__":
    main()
