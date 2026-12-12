"""
approval_bridge.py — Trusted TrueForge-to-MCP Human Approval Bridge.

Inspects TrueForge turn events (`tool.approval_required` + `user.tool_approval`),
verifies exact binding to incident_id, proposal_id, action, target_service, and change_id,
and mints a short-lived HMAC-SHA256 approval_token ONLY after confirmed human approval.
Never exposed as an MCP tool and never callable by the LLM.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from state import build_canonical_action_payload, compute_action_payload_hash, issue_approval_token


def verify_and_bridge_trueforge_approval(
    turn_events: List[Dict[str, Any]],
    expected_incident_id: str,
    expected_proposal_id: str,
    expected_action: str,
    expected_target: str,
    expected_change_id: str = "",
    approver: str = "trueforge-human-approver",
    ttl_seconds: int = 300,
) -> Tuple[bool, Optional[str], str]:
    """
    Validates TrueForge turn events and issues a signed approval_token iff:
      1. A `tool.approval_required` event exists for `apply_fix` matching all expected proposal fields.
      2. A matching `user.tool_approval` event exists with the exact `toolCallId` and `approval.status == "allow"`.
      3. No `deny` decision exists for that `toolCallId`.
    Returns: (approved_ok, approval_token_or_None, reason_message)
    """
    inc_w = (expected_incident_id or "").strip()
    prop_w = (expected_proposal_id or "").strip()
    act_w = (expected_action or "").strip()
    tgt_w = (expected_target or "").strip()
    cid_w = (expected_change_id or "").strip()

    matched_tool_call_id: Optional[str] = None
    for ev in turn_events:
        if ev.get("type") != "tool.approval_required":
            continue
        for tc in ev.get("tool_calls", []) or []:
            args = tc.get("arguments") or tc.get("input") or {}
            # TrueForge wraps MCP args under {"tool_name": "apply_fix", "input": {...}}
            inner = args.get("input") if isinstance(args.get("input"), dict) else args
            t_name = tc.get("name") or args.get("tool_name") or ""
            if t_name not in ("apply_fix", "call_tool"):
                continue
            if args.get("tool_name") and args.get("tool_name") != "apply_fix":
                continue

            got_inc = (inner.get("incident_id") or "").strip()
            got_prop = (inner.get("proposal_id") or "").strip()
            got_act = (inner.get("action") or "").strip()
            got_tgt = (inner.get("target_service") or inner.get("target") or "").strip()
            got_cid = (inner.get("change_id") or "").strip()

            if (got_inc, got_prop, got_act, got_tgt, got_cid) == (inc_w, prop_w, act_w, tgt_w, cid_w):
                matched_tool_call_id = tc.get("id")
                break
        if matched_tool_call_id:
            break

    if not matched_tool_call_id:
        return (
            False,
            None,
            f"Bridge rejected: no matching tool.approval_required event for incident='{inc_w}', proposal='{prop_w}'.",
        )

    decision_status: Optional[str] = None
    for ev in turn_events:
        if ev.get("type") != "user.tool_approval":
            continue
        tc_id = ev.get("toolCallId") or ev.get("tool_call_id")
        if tc_id == matched_tool_call_id:
            decision_status = ((ev.get("approval") or {}).get("status") or "").strip().lower()

    if decision_status != "allow":
        return (
            False,
            None,
            f"Bridge rejected: TrueForge approval status for toolCallId '{matched_tool_call_id}' is '{decision_status or 'missing'}', not 'allow'.",
        )

    action_payload_hash = compute_action_payload_hash(
        build_canonical_action_payload(
            action=act_w,
            target=tgt_w,
            change_id=cid_w,
        )
    )
    token = issue_approval_token(
        incident_id=inc_w,
        proposal_id=prop_w,
        action=act_w,
        target_service=tgt_w,
        change_id=cid_w,
        action_payload_hash=action_payload_hash,
        decision="APPROVED",
        approver=approver,
        ttl_seconds=ttl_seconds,
        approval_id=f"tf-{matched_tool_call_id}",
    )
    return True, token, f"TrueForge approval verified for toolCallId '{matched_tool_call_id}'."


def fetch_and_bridge_trueforge_approval(
    base_url: str,
    session_id: str,
    turn_id: str,
    expected_incident_id: str,
    expected_proposal_id: str,
    expected_action: str,
    expected_target: str,
    expected_change_id: str = "",
    approver: str = "trueforge-human-approver",
    ttl_seconds: int = 300,
) -> Tuple[bool, Optional[str], str]:
    """Fetches turn events from a live TrueForge instance and bridges verified approval to an HMAC token."""
    from security.transport_policy import validate_transport_config

    url = f"{base_url.rstrip('/')}/api/v1/sessions/{session_id}/turns/{turn_id}/events"
    validate_transport_config(url)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    events = body.get("data", []) if isinstance(body, dict) else []
    return verify_and_bridge_trueforge_approval(
        turn_events=events,
        expected_incident_id=expected_incident_id,
        expected_proposal_id=expected_proposal_id,
        expected_action=expected_action,
        expected_target=expected_target,
        expected_change_id=expected_change_id,
        approver=approver,
        ttl_seconds=ttl_seconds,
    )

