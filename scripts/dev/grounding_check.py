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
    evidence_doc["completeness_checks"] = compute_completeness_checks(evidence_doc)
    evidence_doc["claims_of_absence"] = check_claims_of_absence(evidence_doc)
    return evidence_doc

def check_claims_of_absence(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Check if model text claims absence of changes when get_deploy_history returned multiple changes."""
    deploy_results = [
        tr for tr in doc.get("tool_results", [])
        if tr.get("tool_name") == "get_deploy_history"
    ]
    suspect_changes = []
    for tr in deploy_results:
        c = tr.get("content", {})
        if isinstance(c, dict):
            res = c.get("result", c)
            sc = res.get("suspect_changes", [])
            if isinstance(sc, list):
                for item in sc:
                    cid = item.get("event_id") or item.get("id") or item.get("change_id")
                    if cid and cid not in suspect_changes:
                        suspect_changes.append(cid)

    if len(suspect_changes) <= 1:
        return {
            "has_unsupported_claim_of_absence": False,
            "suspect_changes_found": suspect_changes,
            "flagged_claims": []
        }

    brief = doc.get("assistant_text_before_apply_fix", "")
    rep = doc.get("final_report_text", "")
    combined = f"{brief}\n{rep}"

    raw_sentences = re.split(r"(?<=[.!?\n])\s+", combined)
    absence_patterns = [
        r"\bno\s+other\b",
        r"\bno\s+recent\b",
        r"\bonly\s+change\b",
        r"\bnone\b"
    ]
    context_keywords = ["config", "deploy", "change"]

    flagged = []
    for sent in raw_sentences:
        clean_sent = sent.strip().replace("\n", " ")
        if not clean_sent or len(clean_sent) < 10:
            continue
        has_absence = any(re.search(pat, clean_sent, re.I) for pat in absence_patterns)
        has_context = any(kw in clean_sent.lower() for kw in context_keywords)
        if has_absence and has_context:
            matched_pat = next(pat for pat in absence_patterns if re.search(pat, clean_sent, re.I))
            flagged.append({
                "sentence": clean_sent,
                "matched_pattern": matched_pat,
                "conflicting_changes": suspect_changes
            })

    return {
        "has_unsupported_claim_of_absence": bool(flagged),
        "suspect_changes_found": suspect_changes,
        "flagged_claims": flagged
    }

def compute_completeness_checks(doc: Dict[str, Any]) -> Dict[str, Any]:
    brief = doc.get("assistant_text_before_apply_fix", "")
    rep = doc.get("final_report_text", "")
    
    brief_exists = bool(brief and brief.strip())
    
    vp_res = next((tr.get("content") for tr in doc.get("tool_results", []) if tr.get("tool_name") == "validate_proposal"), None)
    vp_data = vp_res.get("result", vp_res) if isinstance(vp_res, dict) else {}
    
    risk = str(vp_data.get("risk", "")).strip().lower()
    blast_radius = str(vp_data.get("blast_radius", "")).strip()
    rb = vp_data.get("rollback_plan", "")
    rollback_plan = (rb[0] if isinstance(rb, list) and rb else str(rb)).strip()
    verdict = str(vp_data.get("status", "")).strip().lower()
    
    # (b) contains verbatim the risk, blast_radius and rollback_plan strings returned by validate_proposal
    risk_in_brief = (risk in brief.lower()) if risk else False
    blast_in_brief = (blast_radius.lower() in brief.lower()) if blast_radius else False
    rb_in_brief = (rollback_plan.lower() in brief.lower()) if rollback_plan else False
    verbatim_validation = bool(risk_in_brief and blast_in_brief and rb_in_brief)
    
    # (c) at least 2 ranked causes, each with a confidence label
    label_matches = re.findall(r"\[\s*(?:deterministic ranking|agent estimate)\s*\]", brief, re.I)
    two_causes_labeled = (len(label_matches) >= 2)
    
    # (d) the validate_proposal verdict
    verdict_in_brief = (verdict in brief.lower() or "passed" in brief.lower()) if verdict else False
    
    # (e) a summary and a timeline whose timestamps are all grounded in alert/logs/metrics/deploy results
    has_sum = bool(re.search(r"summary", brief, re.I))
    has_time = bool(re.search(r"timeline", brief, re.I))
    grounding_lookup = {item["token"]: item["grounded"] for item in doc.get("grounding_analysis", {}).get("grounding_table", [])}
    brief_timestamps = set(re.findall(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?\b", brief) + re.findall(r"\b(?<![-:\d])\d{2}:\d{2}(?::\d{2})?Z\b", brief))
    brief_timestamps_grounded = True
    for bt in brief_timestamps:
        if not grounding_lookup.get(bt, False):
            brief_timestamps_grounded = False
            break
    summary_and_timeline_grounded = bool(brief_exists and has_sum and has_time and brief_timestamps_grounded)
    
    # Final report checks:
    is_escalation = bool(re.search(r"escalat|reject", rep, re.I) and doc.get("ledger_delta", 0) == 0)
    
    headings = [
        bool(re.search(r"(?:1[\.\s]+|###\s*1\s+)Incident Summary", rep, re.I)),
        bool(re.search(r"(?:2[\.\s]+|###\s*2\s+)Timeline", rep, re.I)),
        bool(re.search(r"(?:3[\.\s]+|###\s*3\s+)Ranked Causes", rep, re.I)),
        bool(re.search(r"(?:4[\.\s]+|###\s*4\s+)Action Taken", rep, re.I)),
        bool(re.search(r"(?:5[\.\s]+|###\s*5\s+)What Failed or Degraded", rep, re.I)),
        bool(re.search(r"(?:6[\.\s]+|###\s*6\s+)Follow-up Recommendations", rep, re.I))
    ]
    six_headings = all(headings)
    
    s4_match = re.search(r"(?:4[\.\s]+|###\s*4\s+)Action Taken(.*?)(?:(?:5[\.\s]+|###\s*5\s+)What Failed|$)", rep, re.DOTALL | re.I)
    s4_text = s4_match.group(1) if s4_match else rep
    rep_blast_verbatim = (blast_radius.lower() in s4_text.lower()) if blast_radius else False
    
    s2_match = re.search(r"(?:2[\.\s]+|###\s*2\s+)Timeline(.*?)(?:(?:3[\.\s]+|###\s*3\s+)Ranked Causes|$)", rep, re.DOTALL | re.I)
    s2_text = s2_match.group(1) if s2_match else rep
    s2_timestamps = set(re.findall(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?\b", s2_text) + re.findall(r"\b(?<![-:\d])\d{2}:\d{2}(?::\d{2})?Z\b", s2_text))
    rep_timeline_grounded = True
    for st in s2_timestamps:
        if not grounding_lookup.get(st, False):
            rep_timeline_grounded = False
            break
            
    return {
        "brief_exists": brief_exists,
        "brief_verbatim_validation": verbatim_validation,
        "brief_ranked_causes": two_causes_labeled,
        "brief_verdict": verdict_in_brief,
        "brief_summary_and_timeline_grounded": summary_and_timeline_grounded,
        "is_escalation": is_escalation,
        "report_six_exact_headings": six_headings,
        "report_verbatim_blast_radius": rep_blast_verbatim,
        "report_timeline_grounded": rep_timeline_grounded,
        "overall_brief_passed": all([brief_exists, verbatim_validation, two_causes_labeled, verdict_in_brief, summary_and_timeline_grounded]),
        "overall_report_passed": is_escalation or all([six_headings, rep_blast_verbatim, rep_timeline_grounded])
    }

def generate_completeness_table(docs: List[Dict[str, Any]]) -> str:
    rows = []
    header = "| Run / Turn | Scen | (a) Brief | (b) Verbatim Val | (c) 2 Causes w/ Label | (d) Verdict | (e) Grounded Sum/Time | 6 Headings | S4 Blast | Rep Time Grounded | Outcome |"
    sep = "|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|"
    rows.append(header)
    rows.append(sep)
    
    for doc in docs:
        t_short = doc["turn_id"][:10]
        scen = doc.get("scenario", "unknown")
        cc = doc.get("completeness_checks", compute_completeness_checks(doc))
        
        b_exist = "PASS" if cc["brief_exists"] else "FAIL"
        b_verb = "PASS" if cc["brief_verbatim_validation"] else "FAIL"
        b_causes = "PASS" if cc["brief_ranked_causes"] else "FAIL"
        b_verdict = "PASS" if cc["brief_verdict"] else "FAIL"
        b_ground = "PASS" if cc["brief_summary_and_timeline_grounded"] else "FAIL"
        
        if cc.get("is_escalation"):
            r_head = "ESC"
            r_blast = "ESC"
            r_ground = "PASS" if cc["report_timeline_grounded"] else "FAIL"
            outcome = "Escalated"
        else:
            r_head = "PASS" if cc["report_six_exact_headings"] else "FAIL"
            r_blast = "PASS" if cc["report_verbatim_blast_radius"] else "FAIL"
            r_ground = "PASS" if cc["report_timeline_grounded"] else "FAIL"
            outcome = "Recovered" if cc["overall_report_passed"] else "Failed"
            
        row = f"| {t_short}.. | {scen} | {b_exist} | {b_verb} | {b_causes} | {b_verdict} | {b_ground} | {r_head} | {r_blast} | {r_ground} | {outcome} |"
        rows.append(row)
    return "\n".join(rows)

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
    parser.add_argument("--recheck-dir", action="store_true", help="Re-run completeness checks across all json in out-dir")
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
        ("9c-Run8 (decoy_deploy reject)", "01m825q14ykbxvfrje4hsq3mrn", "01m825q15pk313h53085kb6rgc"),
        # Phase 9d (4 runs)
        ("9d-Run1 (decoy_deploy approve)", "01m826z9x5e9z66qm9wg02xz3h", "01m826z9yswfdrm5zzq3wrgef6"),
        ("9d-Run2 (memory_leak approve)", "01m8272j9n65wcb94ygs1hq2gv", "01m8272jaacghqb9b85h1p86ns"),
        ("9d-Run3 (retry_path approve)", "01m8275n7kej54exsj69vzr7kt", "01m8275n8a8hb28gjm4dd3hxk9"),
        ("9d-Run4 (decoy_deploy reject)", "01m82794be56y1ymx3bwkvqts4", "01m82794c2gcnb8ar9g8mzt0g2")
    ]

    if args.recheck_dir:
        import glob
        files = sorted([f for f in glob.glob(os.path.join(args.out_dir, "*.json")) if not os.path.basename(f).startswith("soak_summary")])
        docs = []
        for fpath in files:
            with open(fpath, "r", encoding="utf-8") as fp:
                doc = json.load(fp)
            if "turn_id" not in doc:
                continue
            doc["completeness_checks"] = compute_completeness_checks(doc)
            doc["claims_of_absence"] = check_claims_of_absence(doc)
            with open(fpath, "w", encoding="utf-8") as fp:
                json.dump(doc, fp, indent=2)
            docs.append(doc)
        manifest_path = update_manifest(args.out_dir)
        print(f"Rechecked {len(docs)} files in {args.out_dir} and updated {manifest_path}\n")
        print("=== COMPLETENESS TABLE ===")
        print(generate_completeness_table(docs))
        print("\n=== AGGREGATE TABLE ===")
        print(generate_aggregate_table(docs))
        print("\n=== CLAIMS OF ABSENCE AUDIT ===")
        flagged_count = 0
        for doc in docs:
            coa = doc.get("claims_of_absence", {})
            if coa.get("has_unsupported_claim_of_absence"):
                flagged_count += 1
                for item in coa.get("flagged_claims", []):
                    print(f"[{doc['turn_id']}] FLAGGED: \"{item['sentence']}\" (conflicts with: {item['conflicting_changes']})")
        if flagged_count == 0:
            print("No unsupported claims of absence found.")
        else:
            print(f"\nTotal runs with unsupported claims of absence: {flagged_count}")
    elif args.batch:
        docs = []
        for label, sid, tid in KNOWN_SESSIONS:
            print(f"Analyzing {label} (session {sid}, turn {tid})...")
            doc = analyze_turn(sid, tid)
            doc["run_label"] = label
            save_evidence(doc, args.out_dir)
            docs.append(doc)
        manifest_path = update_manifest(args.out_dir)
        print(f"\nSaved all {len(KNOWN_SESSIONS)} runs to {args.out_dir} and updated {manifest_path}\n")
        print("=== COMPLETENESS TABLE ===")
        print(generate_completeness_table(docs))
        print("\n=== AGGREGATE TABLE ===")
        print(generate_aggregate_table(docs))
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
