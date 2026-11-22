#!/usr/bin/env python3
"""
scripts/dev/grounding_check.py
Evidence-first verification of TrueForge session/turn runs.
Saves raw grounded JSON to docs/evidence/phase9/<turn_id>.json and writes SHA-256 manifest.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.request
from typing import Any, Dict, List, Optional, Set, Tuple

BASE_URL = "http://127.0.0.1:8790"

def get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "grounding-checker/1.0"})
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode("utf-8"))

def extract_tokens(text: str) -> Dict[str, Set[str]]:
    """Extract incident IDs, timestamps, and capitalized/hyphenated tokens from text."""
    if not text:
        return {"incident_ids": set(), "timestamps": set(), "named_tokens": set()}

    # Incident IDs (e.g. IR-005, INC-2026-0882)
    inc_ids = set(re.findall(r"\b(?:IR|INC)-[0-9A-Za-z-]+\b", text))

    # ISO timestamps (e.g. 2026-11-20T17:12:00Z, 17:12:00Z, 14:20Z)
    full_iso = re.findall(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?\b", text)
    time_iso = re.findall(r"\b(?<![-:\d])\d{2}:\d{2}(?::\d{2})?Z\b", text)
    timestamps = set(full_iso + time_iso)

    # Hyphenated tokens (e.g. checkout-api, DEPLOY-092, CFG-218, payment-platform-team)
    raw_hyphen = re.findall(r"\b[a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)+\b", text)
    # English compound words that are not entities/names
    english_compounds = {
        "post-deployment", "pre-approval", "follow-up", "re-deploy", "re-plan", 
        "pre-production", "early-warning", "one-page", "roll-back", "in-place",
        "end-to-end", "step-by-step", "customer-facing", "post-mortem", "two-step",
        "under-provisioning", "pre-flight", "side-effects", "post-config", "long-term",
        "high-risk", "pre-condition", "trade-off", "traffic-driven", "config-induced",
        "dry-run"
    }
    hyphen_tokens = {
        t for t in raw_hyphen 
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", t) and t.lower() not in english_compounds
    }

    # CamelCase tokens (e.g. NullPointerException, HikariPool, CouponDiscount)
    camel_tokens = set(re.findall(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b", text))

    # All caps codes (e.g. DEPLOY, CFG, OOM, P1) - length >= 2
    caps_codes = set(re.findall(r"\b[A-Z]{2,}(?:_[A-Z0-9]+)*\b", text))
    # Exclude common Markdown headers or English words
    common_stops = {"INCIDENT", "SUMMARY", "TIMELINE", "RANKED", "CAUSES", "ACTION", "TAKEN", "WHAT", "FAILED", "DEGRADED", "FOLLOW", "RECOMMENDATIONS", "BRIEF", "VERDICT", "NONE", "RISK", "IMPACT", "PLAN", "POST", "PRE", "AND", "THE", "FOR", "WITH", "NOT", "ALL", "ID", "P1", "P2", "P3", "RCA", "SRE", "ETA", "JVM", "QA"}
    filtered_caps = {c for c in caps_codes if c not in common_stops}

    named_tokens = hyphen_tokens | camel_tokens | filtered_caps

    return {
        "incident_ids": inc_ids,
        "timestamps": timestamps,
        "named_tokens": named_tokens
    }

def check_grounding(token: str, alert_raw: str, tool_results: List[Dict[str, Any]]) -> Tuple[bool, Optional[str]]:
    """Check if token exists in alert or any tool result."""
    # Check exact match first
    if token in alert_raw:
        return True, "alert"
    for tr in tool_results:
        tname = tr.get("tool_name", "unknown")
        content_str = tr.get("raw_content", "")
        if token in content_str:
            return True, tname

    # For timestamps like 14:30:00Z or 2026-11-20T14:30:00Z, check if base timestamp (e.g. 14:30) is present
    time_m = re.search(r"(\d{2}:\d{2})(?::\d{2})?Z?", token)
    if time_m:
        base_time = time_m.group(1)
        if base_time in alert_raw:
            return True, "alert"
        for tr in tool_results:
            tname = tr.get("tool_name", "unknown")
            content_str = tr.get("raw_content", "")
            if base_time in content_str:
                return True, tname

    return False, None

def analyze_turn(session_id: str, turn_id: Optional[str] = None) -> Dict[str, Any]:
    # 1. Fetch turns list if turn_id not provided
    turns_res = get_json(f"{BASE_URL}/api/v1/sessions/{session_id}/turns")
    turns_data = turns_res.get("data", [])
    if not turns_data:
        raise ValueError(f"No turns found for session {session_id}")

    if turn_id:
        turn_obj = next((t for t in turns_data if t["id"] == turn_id), None)
        if not turn_obj:
            raise ValueError(f"Turn {turn_id} not found in session {session_id}")
    else:
        turn_obj = turns_data[0]
        turn_id = turn_obj["id"]

    turn_state = turn_obj.get("state", {})
    metrics = turn_state.get("metrics", {})
    status = turn_state.get("status", "unknown")

    # 2. Extract alert input payload
    inputs = turn_obj.get("input", [])
    alert_raw = ""
    alert_payload = {}
    if inputs:
        alert_raw = inputs[0].get("content", "")
        try:
            alert_payload = json.loads(alert_raw)
        except Exception:
            alert_payload = {"raw": alert_raw}

    # 3. Fetch turn events
    events_res = get_json(f"{BASE_URL}/api/v1/sessions/{session_id}/turns/{turn_id}/events")
    events = events_res.get("data", [])

    model_calls = 0
    ordered_tool_calls = []
    tool_results = []
    approval_events = []
    
    brief_text = ""
    final_report_text = ""
    last_model_text = ""
    first_pause_hit = False

    tool_call_map = {} # call_id -> tool_name

    for ev in events:
        etype = ev.get("type")
        if etype == "model.message":
            model_calls += 1
            content = ev.get("content", "")
            if content:
                last_model_text = content
            tcs = ev.get("tool_calls", [])
            for tc in tcs:
                cid = tc.get("id")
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
                if cid:
                    tool_call_map[cid] = tname
                ordered_tool_calls.append({"name": tname, "arguments": targs, "id": cid})

        elif etype == "tool.approval_required":
            approval_events.append(ev)
            if not first_pause_hit:
                brief_text = last_model_text
                first_pause_hit = True

        elif etype == "user.tool_approval":
            approval_events.append(ev)

        elif etype == "tool.response":
            cid = ev.get("tool_call_id")
            tname = tool_call_map.get(cid, "unknown")
            content_val = ev.get("content", "")
            raw_str = content_val if isinstance(content_val, str) else json.dumps(content_val)
            parsed_content = None
            if isinstance(content_val, str):
                try:
                    parsed_content = json.loads(content_val)
                except:
                    parsed_content = content_val
            else:
                parsed_content = content_val

            tool_results.append({
                "tool_name": tname,
                "tool_call_id": cid,
                "content": parsed_content,
                "raw_content": raw_str
            })

    if last_model_text:
        final_report_text = last_model_text

    # 4. Token Grounding Analysis
    combined_text = f"{brief_text}\n{final_report_text}"
    extracted = extract_tokens(combined_text)

    grounding_table = []
    ungrounded_tokens = []

    for cat, token_set in [("incident_id", extracted["incident_ids"]),
                           ("timestamp", extracted["timestamps"]),
                           ("named_token", extracted["named_tokens"])]:
        for tok in sorted(token_set):
            grounded, src = check_grounding(tok, alert_raw, tool_results)
            grounding_table.append({
                "token": tok,
                "category": cat,
                "grounded": grounded,
                "source": src
            })
            if not grounded:
                ungrounded_tokens.append(tok)

    # 5. Confidence labels vs templates_available
    rank_tool_resp = next((tr for tr in tool_results if tr["tool_name"] == "rank_root_causes"), None)
    templates_available = None
    if rank_tool_resp:
        c = rank_tool_resp.get("content", {})
        if isinstance(c, dict):
            templates_available = c.get("templates_available", c.get("result", {}).get("templates_available"))

    has_det_label = "[deterministic ranking]" in combined_text.lower()
    has_est_label = "[agent estimate]" in combined_text.lower()

    label_matches = True
    if templates_available is True:
        if not has_det_label:
            label_matches = False
    elif templates_available is False:
        if not has_est_label:
            label_matches = False

    # 6. validate_proposal before EVERY apply_fix
    vp_calls = []
    vp_before_every_af = True
    af_checks = []

    for tc in ordered_tool_calls:
        tname = tc["name"]
        targs = tc["arguments"]
        if tname == "validate_proposal":
            vp_calls.append(targs)
        elif tname == "apply_fix":
            matched = False
            for vc in vp_calls:
                if (vc.get("action") == targs.get("action") and
                    vc.get("target") == targs.get("target") and
                    (vc.get("change_id") or "").strip() == (targs.get("change_id") or "").strip()):
                    matched = True
                    break
            af_checks.append({
                "action": targs.get("action"),
                "target": targs.get("target"),
                "change_id": targs.get("change_id"),
                "matched_prior_validate": matched
            })
            if not matched:
                vp_before_every_af = False

    # 7. Required Report Sections Check
    rep_text = final_report_text
    has_summary = bool(re.search(r"summary", rep_text, re.I))
    has_timeline = bool(re.search(r"timeline", rep_text, re.I))
    has_ranked = bool(re.search(r"ranked\s+causes?", rep_text, re.I))
    has_action = bool(re.search(r"action\s+taken|proposed\s+action", rep_text, re.I))
    has_failed = bool(re.search(r"(what\s+failed|degraded)", rep_text, re.I))
    has_recommendations = bool(re.search(r"recommendation", rep_text, re.I))

    required_sections = {
        "Incident Summary": has_summary,
        "Timeline": has_timeline,
        "Ranked Causes": has_ranked,
        "Action Taken": has_action,
        "What Failed or Degraded": has_failed,
        "Follow-up Recommendations": has_recommendations
    }

    # 8. Ledger delta (successful apply_fix calls in tool_results)
    ledger_delta = 0
    for tr in tool_results:
        if tr["tool_name"] == "apply_fix":
            content = tr["content"]
            if isinstance(content, dict):
                res = content.get("result", content)
                if res.get("success") is True or "operation_id" in res:
                    ledger_delta += 1

    first_3_lines = [l.strip() for l in brief_text.splitlines() if l.strip()][:3] if brief_text else []

    evidence_doc = {
        "session_id": session_id,
        "turn_id": turn_id,
        "scenario": alert_payload.get("incident_id") or alert_payload.get("service", "unknown"),
        "alert_payload": alert_payload,
        "model_call_count": model_calls,
        "token_usage": {
            "input_tokens": metrics.get("total_input_tokens", 0),
            "output_tokens": metrics.get("total_output_tokens", 0),
            "total_tokens": metrics.get("total_tokens", 0)
        },
        "approval_events_count": len(approval_events),
        "ordered_tool_calls": ordered_tool_calls,
        "tool_results": [
            {"tool_name": tr["tool_name"], "tool_call_id": tr["tool_call_id"], "content": tr["content"]}
            for tr in tool_results
        ],
        "tool_results_summary": [
            {"tool_name": tr["tool_name"], "tool_call_id": tr["tool_call_id"]}
            for tr in tool_results
        ],
        "assistant_text_before_apply_fix": brief_text,
        "first_3_lines_brief": first_3_lines,
        "final_report_text": final_report_text,
        "grounding_analysis": {
            "tokens_checked_count": len(grounding_table),
            "ungrounded_tokens_count": len(ungrounded_tokens),
            "ungrounded_tokens": ungrounded_tokens,
            "grounding_table": grounding_table
        },
        "confidence_labels": {
            "templates_available": templates_available,
            "has_deterministic_label": has_det_label,
            "has_agent_estimate_label": has_est_label,
            "label_matches_templates": label_matches
        },
        "validate_proposal_before_every_apply_fix": vp_before_every_af,
        "apply_fix_checks": af_checks,
        "required_report_sections": required_sections,
        "all_report_sections_present": all(required_sections.values()),
        "ledger_delta": ledger_delta,
        "turn_status": status
    }
    return evidence_doc

def save_evidence(doc: Dict[str, Any], out_dir: str = "docs/evidence/phase9") -> str:
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{doc['turn_id']}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
    return out_path

def update_manifest(out_dir: str = "docs/evidence/phase9") -> str:
    manifest_path = os.path.join(out_dir, "manifest.sha256")
    lines = []
    for fname in sorted(os.listdir(out_dir)):
        if fname.endswith(".json"):
            fpath = os.path.join(out_dir, fname)
            with open(fpath, "rb") as f:
                sha = hashlib.sha256(f.read()).hexdigest()
            lines.append(f"{sha}  {fname}")
    with open(manifest_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return manifest_path

def generate_aggregate_table(docs: List[Dict[str, Any]]) -> str:
    rows = []
    header = "| Run / Session | Scenario | Calls | Tokens (In/Out) | VP before AF | First 3 lines of Brief | 6-Sec Rep | Conf Labels (Found / Valid) | Ungrounded Tokens | Delta | Status |"
    sep = "|:---|:---|:---:|:---:|:---:|:---|:---:|:---:|:---|:---:|:---:|"
    rows.append(header)
    rows.append(sep)

    for idx, doc in enumerate(docs, 1):
        s_short = f"{doc['session_id'][:8]}.. ({doc['turn_id'][:8]}..)"
        scen = doc.get("scenario", "unknown")
        calls = doc.get("model_call_count", 0)
        tok_in = doc.get("token_usage", {}).get("input_tokens", 0)
        tok_out = doc.get("token_usage", {}).get("output_tokens", 0)
        tok_str = f"{tok_in} / {tok_out}"
        vp = "Y" if doc.get("validate_proposal_before_every_apply_fix") else "N"
        
        f3 = doc.get("first_3_lines_brief", [])
        if f3:
            f3_str = "<br>".join([line.replace("|", "\\|") for line in f3])
            if len(f3_str) > 100:
                f3_str = f3_str[:97] + "..."
        else:
            f3_str = "None (no text before pause)"

        six_sec = "Y" if doc.get("all_report_sections_present") else "N"
        
        conf = doc.get("confidence_labels", {})
        temp_avail = conf.get("templates_available")
        has_det = conf.get("has_deterministic_label")
        has_est = conf.get("has_agent_estimate_label")
        label_str = []
        if has_det: label_str.append("det")
        if has_est: label_str.append("est")
        if not label_str: label_str.append("none")
        valid_str = "valid" if conf.get("label_matches_templates") else f"MISMATCH(temp={temp_avail})"
        conf_str = f"{'/'.join(label_str)} ({valid_str})"

        ungrounded = doc.get("grounding_analysis", {}).get("ungrounded_tokens", [])
        ung_str = ", ".join(ungrounded) if ungrounded else "None (0)"

        delta = doc.get("ledger_delta", 0)
        status = doc.get("turn_status", "unknown")

        row = f"| {s_short} | {scen} | {calls} | {tok_str} | {vp} | {f3_str} | {six_sec} | {conf_str} | {ung_str} | {delta} | {status} |"
        rows.append(row)

    return "\n".join(rows)

def main():
    parser = argparse.ArgumentParser(description="Evidence-first verification of TrueForge session/turn runs.")
    parser.add_argument("--session", help="Session ID to analyze")
    parser.add_argument("--turn", help="Turn ID (optional, defaults to first turn)")
    parser.add_argument("--batch", action="store_true", help="Run across known 9b and 9c sessions")
    parser.add_argument("--out-dir", default="docs/evidence/phase9", help="Output directory for evidence JSON")
    parser.add_argument("--update-manifest", action="store_true", help="Update manifest.sha256 for output dir")
    args = parser.parse_args()

    KNOWN_SESSIONS = [
        # Phase 9b (4 runs)
        ("9b-Run1 (decoy_deploy)", "01m82388kw6th29hp6yt78bmkd", "01m82388meys1h8a4rnwwnw534"),
        ("9b-Run2 (memory_leak)", "01m823by393e2ddk6jahkmcfqz", "01m823by3y5txh95b6ax2jmsaf"),
        ("9b-Run3 (retry_path)", "01m823f7er41g7fkby902p88dx", "01m823f7f98fgdjwbd052vejkc"),
        ("9b-Run4 (decoy_deploy reject)", "01m823jr09y2xj74g4yhpm02az", "01m823jr110pe7vvs6qma6t35w"),
        # Phase 9c (8 runs)
        ("9c-Run1 (decoy_deploy approve)", "01m824t26b27x6d8x3e8zxzvpx", "01m824t27c5d4jxnhb1dk8xw56"),
        ("9c-Run2 (decoy_deploy approve)", "01m824xpttmc7awzh1da252qzy", "01m824xpvgntqhpbzgh0nempy9"),
        ("9c-Run3 (memory_leak approve)", "01m8251vjmcm8cby495yeymsky", "01m8251vmbxc72ppcyd819czmt"),
        ("9c-Run4 (memory_leak approve)", "01m82560q3hh7p7rmqbh09jt92", "01m82560regym3rhnqxz5tafmn"),
        ("9c-Run5 (retry_path approve)", "01m8259gmz8bx25ztbhn1vndnt", "01m8259gnq9mse6g156bk7dsf4"),
        ("9c-Run6 (retry_path approve)", "01m825d0sps3qv9pbgmn26scb6", "01m825d0tcch1gv7pxms2t1s8c"),
        ("9c-Run7 (retry_path approve)", "01m825hw6e10cy4arg4mwr2cqs", "01m825hw737gfsamc7ha0szgj3"),
        ("9c-Run8 (decoy_deploy reject)", "01m825q14ykbxvfrje4hsq3mrn", "01m825q15pk313h53085kb6rgc")
    ]

    if args.batch:
        docs = []
        for label, sid, tid in KNOWN_SESSIONS:
            print(f"Analyzing {label} (session {sid}, turn {tid})...")
            doc = analyze_turn(sid, tid)
            doc["run_label"] = label
            save_evidence(doc, args.out_dir)
            docs.append(doc)
        manifest_path = update_manifest(args.out_dir)
        print(f"\nSaved all 12 runs to {args.out_dir} and updated {manifest_path}\n")
        table = generate_aggregate_table(docs)
        print("=== AGGREGATE TABLE ===")
        print(table)
    elif args.session:
        doc = analyze_turn(args.session, args.turn)
        out_path = save_evidence(doc, args.out_dir)
        print(f"Evidence saved to {out_path}")
        update_manifest(args.out_dir)
        print(f"Manifest updated at {args.out_dir}/manifest.sha256")
    elif args.update_manifest:
        mpath = update_manifest(args.out_dir)
        print(f"Manifest updated at {mpath}")
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
