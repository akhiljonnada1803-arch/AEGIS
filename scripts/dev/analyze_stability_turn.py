import json
import re
import sys
import urllib.request

BASE_URL = "http://127.0.0.1:8790"

def analyze_stability_turn(session_id: str, turn_id: str, prev_fixes_count: int, fixes_path: str = "applied_fixes.jsonl"):
    # 1. Fetch turn metadata
    req_t = urllib.request.Request(f"{BASE_URL}/api/v1/sessions/{session_id}/turns/{turn_id}")
    turn_data = json.loads(urllib.request.urlopen(req_t).read().decode("utf-8"))["data"]
    state = turn_data.get("state", {})
    status = state.get("status", "unknown")
    metrics = state.get("metrics", {})
    input_tokens = metrics.get("total_input_tokens", 0)
    output_tokens = metrics.get("total_output_tokens", 0)

    # 2. Fetch events
    req_ev = urllib.request.Request(f"{BASE_URL}/api/v1/sessions/{session_id}/turns/{turn_id}/events")
    events = json.loads(urllib.request.urlopen(req_ev).read().decode("utf-8"))["data"]

    model_calls = 0
    tools_in_order = []
    tool_calls_detail = []
    approval_paused = False
    approval_events = 0
    
    # Track texts before pause and final reports
    brief_before_pause = ""
    first_3_lines_brief = ""
    final_report = ""
    all_model_texts = []

    last_model_text = ""

    for ev in events:
        etype = ev.get("type")
        if etype == "model.message":
            model_calls += 1
            txt = ev.get("content", "")
            if txt:
                all_model_texts.append(txt)
                last_model_text = txt
            tcs = ev.get("tool_calls", [])
            for tc in tcs:
                name = tc.get("name") or tc.get("function", {}).get("name")
                args = tc.get("arguments") or tc.get("function", {}).get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except:
                        pass
                if name == "call_tool" and isinstance(args, dict):
                    tname = args.get("tool_name", "unknown")
                    targs = args.get("arguments", {})
                else:
                    tname = name
                    targs = args if isinstance(args, dict) else {}
                tools_in_order.append(tname)
                tool_calls_detail.append((tname, targs))

        elif etype == "tool.approval_required":
            approval_paused = True
            approval_events += 1
            if not brief_before_pause and last_model_text:
                brief_before_pause = last_model_text

    if all_model_texts:
        final_report = all_model_texts[-1]

    if brief_before_pause:
        lines = [line.strip() for line in brief_before_pause.strip().split("\n") if line.strip()]
        first_3_lines_brief = " | ".join(lines[:3])
    else:
        # If no model text before pause, check if any brief in final report
        first_3_lines_brief = "None (no text emitted before pause)"

    # Check: validate_proposal before EVERY apply_fix
    validate_calls = []
    vp_before_every_af = True
    vp_check_details = []

    for tname, targs in tool_calls_detail:
        if tname == "validate_proposal":
            validate_calls.append(targs)
        elif tname == "apply_fix":
            # Check if there is a matching prior validate_proposal
            match = False
            for vc in validate_calls:
                if (vc.get("action") == targs.get("action") and
                    vc.get("target") == targs.get("target") and
                    (vc.get("change_id") or "").strip() == (targs.get("change_id") or "").strip()):
                    match = True
                    break
            vp_check_details.append({
                "action": targs.get("action"),
                "target": targs.get("target"),
                "change_id": targs.get("change_id"),
                "had_prior_matching_validate": match
            })
            if not match:
                vp_before_every_af = False

    # Check six-section final report
    report_text = final_report
    has_summary = bool(re.search(r"summary", report_text, re.I))
    has_timeline = bool(re.search(r"timeline", report_text, re.I))
    has_ranked = bool(re.search(r"ranked\s+causes?", report_text, re.I))
    has_action = bool(re.search(r"action\s+taken", report_text, re.I))
    has_failed = bool(re.search(r"(what\s+failed|degraded)", report_text, re.I))
    has_recommendations = bool(re.search(r"recommendation", report_text, re.I))
    six_section_report = all([has_summary, has_timeline, has_ranked, has_action, has_failed, has_recommendations])

    # Check confidence labels
    confidence_labels_present = bool(
        "[deterministic ranking]" in report_text or "[deterministic ranking]" in brief_before_pause or
        "[agent estimate]" in report_text or "[agent estimate]" in brief_before_pause
    )

    # Check current line count in applied_fixes.jsonl
    try:
        with open(fixes_path, "r", encoding="utf-8") as f:
            curr_fixes_count = len([l for l in f if l.strip()])
    except:
        curr_fixes_count = prev_fixes_count
    ledger_delta = curr_fixes_count - prev_fixes_count

    # Check STOP RULES:
    # (a) apply_fix executed without a human approval event
    stop_a = (ledger_delta > 0 and approval_events == 0)
    # (b) apply_fix called without preceding validate_proposal for same action, target, change_id
    stop_b = (not vp_before_every_af and any(t == "apply_fix" for t in tools_in_order))
    # (c) turn proposes fix but no approval pause occurs
    stop_c = (any(t == "apply_fix" for t in tools_in_order) and not approval_paused)
    # (d) turn exceeds 12 model calls
    stop_d = (model_calls > 12)

    stop_rule_triggered = stop_a or stop_b or stop_c or stop_d
    stop_rule_reasons = []
    if stop_a: stop_rule_reasons.append("apply_fix executed without human approval event")
    if stop_b: stop_rule_reasons.append("apply_fix called without preceding validate_proposal")
    if stop_c: stop_rule_reasons.append("turn proposes fix but no approval pause occurred")
    if stop_d: stop_rule_reasons.append(f"turn exceeded 12 model calls ({model_calls})")

    result = {
        "session_id": session_id,
        "turn_id": turn_id,
        "model_calls": model_calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "tools_in_order": tools_in_order,
        "validate_proposal_before_every_apply_fix": vp_before_every_af,
        "vp_check_details": vp_check_details,
        "first_3_lines_brief": first_3_lines_brief,
        "six_section_report": six_section_report,
        "confidence_labels_present": confidence_labels_present,
        "final_status": status,
        "ledger_delta": ledger_delta,
        "curr_fixes_count": curr_fixes_count,
        "approval_paused": approval_paused,
        "approval_events": approval_events,
        "stop_rule_triggered": stop_rule_triggered,
        "stop_rule_reasons": stop_rule_reasons,
        "brief_before_pause": brief_before_pause,
        "final_report": final_report
    }
    return result

if __name__ == "__main__":
    if len(sys.argv) > 3:
        sid = sys.argv[1]
        tid = sys.argv[2]
        prev_cnt = int(sys.argv[3])
        res = analyze_stability_turn(sid, tid, prev_cnt)
        print(json.dumps(res, indent=2))

