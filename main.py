#!/usr/bin/env python3
"""
Incident Response Agent — Main Entry Point

Usage:
  python main.py --incident db_conn_leak --demo
  python main.py --incident db_conn_leak --inject-timeout --demo
  python main.py --incident db_conn_leak_repeat --demo
  python main.py --incident bad_deploy --demo
  python main.py --incident memory_leak --demo
  python main.py --incident db_conn_leak --demo-edit
  python main.py --incident db_conn_leak --demo-reject
  python main.py --incident db_conn_leak  # Interactive approval
"""

from __future__ import annotations

import argparse
import logging
import sys
import textwrap
import time
from pathlib import Path
from typing import Optional, Tuple

from state import (
    ApprovalDecision,
    IncidentState,
    IncidentStatus,
    RemediationProposal,
)
from agents.orchestrator import IncidentOrchestrator


INCIDENT_DIR_MAP = {
    "db_conn_leak": "data/incidents/db_conn_leak",
    "db_conn_leak_repeat": "data/incidents/db_conn_leak_repeat",
    "bad_deploy": "data/incidents/bad_deploy",
    "memory_leak": "data/incidents/memory_leak",
    "decoy_deploy": "data/incidents/decoy_deploy",
    "retry_path": "data/incidents/retry_path",
    "apache": "data/incidents/Apache",
    "ssh": "data/incidents/SSH",
}


def render_approval_panel(
    incident_id: str,
    service: str,
    alert_name: str,
    root_cause: str,
    action: str,
    risk: str,
    change_id: Optional[str],
    description: str,
    blast_radius: str,
    memory_pref: Optional[str] = None,
) -> str:
    """Renders a fully aligned, untruncated approval checkpoint panel."""
    inner = 68

    def fmt(label: str, val: str) -> list[str]:
        avail = inner - len(label)
        wrapped = textwrap.wrap(str(val), width=avail) or [""]
        indent = " " * len(label)
        res = [f"║  {label}{wrapped[0]:<{avail}}  ║"]
        for w in wrapped[1:]:
            res.append(f"║  {indent}{w:<{avail}}  ║")
        return res

    lines = []
    lines.append("╔" + "═" * (inner + 4) + "╗")
    title = f"🔴 APPROVAL CHECKPOINT — {incident_id}"
    lines.append(f"║  {title:<{inner}}  ║")
    lines.append("╠" + "═" * (inner + 4) + "╣")
    lines.extend(fmt("Service:     ", service))
    lines.extend(fmt("Alert:       ", alert_name))
    lines.extend(fmt("Root Cause:  ", root_cause))
    lines.extend(fmt("Action:      ", f"{action} (Risk: {risk.upper()})"))
    if change_id:
        lines.extend(fmt("Change ID:   ", change_id))
    lines.extend(fmt("Description: ", description))
    lines.extend(fmt("Blast:       ", blast_radius))
    if memory_pref:
        lines.extend(fmt("Memory:      ", f"Approver previously preferred: '{memory_pref}'"))
    lines.append("╠" + "═" * (inner + 4) + "╣")
    actions = "[A]pprove   [E]dit   [R]eject"
    lines.append(f"║  {actions:<{inner}}  ║")
    lines.append("╚" + "═" * (inner + 4) + "╝")
    return "\n".join(lines)


def make_demo_approval_callback(edit_first: bool = False, reject: bool = False):
    """Generates an approval callback for automated demos."""
    has_edited = [False]

    def callback(
        proposal: RemediationProposal,
        state: IncidentState
    ) -> Tuple[ApprovalDecision, str, Optional[str], Optional[RemediationProposal]]:
        top = state.selected_root_cause
        rc_str = f"{top.label if top else 'Unknown'} ({int(state.confidence*100)}% conf)"
        pref = state.memory_context.get("approver_edit") if state.memory_context else None

        panel = render_approval_panel(
            incident_id=state.incident_id,
            service=state.alert.service,
            alert_name=state.alert.alert_name,
            root_cause=rc_str,
            action=proposal.action,
            risk=proposal.risk,
            change_id=proposal.change_id,
            description=proposal.description,
            blast_radius=proposal.blast_radius,
            memory_pref=pref,
        )
        print("\n" + panel)

        time.sleep(0.5)

        if reject:
            print("\n[DEMO] Decision: REJECT remediation proposal.")
            return ApprovalDecision.REJECTED, "On-Call-Lead", "Action risk exceeds change freeze policy", None

        if edit_first and not has_edited[0]:
            has_edited[0] = True
            print("\n[DEMO] Decision: EDIT proposal (adding rolling restart constraint).")
            edited = RemediationProposal(
                action_id=f"{proposal.action_id}-EDITED",
                action=proposal.action,
                target=proposal.target,
                change_id=proposal.change_id,
                description=f"{proposal.description} [EDIT: Scheduled during low-traffic window]",
                reason=proposal.reason,
                risk="low",
                expected_outcome=proposal.expected_outcome,
                preconditions=proposal.preconditions,
                verification_criteria=proposal.verification_criteria,
                rollback_plan=proposal.rollback_plan,
                blast_radius="Zero downtime rolling restart window",
                requires_approval=True
            )
            return ApprovalDecision.EDITED, "Senior-Engineer", "Require rolling restart constraint", edited

        print("\n[DEMO] Decision: APPROVE proposed remediation.")
        return ApprovalDecision.APPROVED, "Senior-Engineer", "Approved with rolling restart constraint", None

    return callback


def main():
    parser = argparse.ArgumentParser(description="Incident Response Agent — Architecture Refinement")
    parser.add_argument(
        "--incident",
        default="db_conn_leak",
        choices=list(INCIDENT_DIR_MAP.keys()),
        help="Target synthetic incident scenario"
    )
    parser.add_argument(
        "--inject-timeout",
        action="store_true",
        help="Simulate metrics analyst timeout to demonstrate degraded tool recovery"
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run in automated demo mode with simulated approval"
    )
    parser.add_argument(
        "--demo-edit",
        action="store_true",
        help="Run demo demonstrating human approval pause, edit, and re-approval loop"
    )
    parser.add_argument(
        "--demo-reject",
        action="store_true",
        help="Run demo demonstrating human approval rejection and automatic escalation"
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        default=True,
        help="Enable dynamic Model Context Protocol (MCP) tool discovery, RBAC, and execution (default: enabled)"
    )
    parser.add_argument(
        "--no-mcp",
        dest="mcp",
        action="store_false",
        help="Disable MCP integration and use local file analysis fallback"
    )

    args = parser.parse_args()

    # In demo mode, suppress verbose MCP connection info logs
    if args.demo or args.demo_edit or args.demo_reject:
        logging.getLogger("MCPConnection").setLevel(logging.WARNING)

    incident_dir = INCIDENT_DIR_MAP[args.incident]
    incident_type = args.incident.replace("_repeat", "")

    print("\n" + "=" * 65)
    print("  🚨 INCIDENT RESPONSE AGENT — Starting Lifecycle")
    print(f"  Scenario: {args.incident} ({incident_dir})")
    print("=" * 65 + "\n")

    # Determine approval callback
    callback = None
    if args.demo_reject:
        callback = make_demo_approval_callback(reject=True)
    elif args.demo_edit:
        callback = make_demo_approval_callback(edit_first=True)
    elif args.demo:
        callback = make_demo_approval_callback(edit_first=False)

    orchestrator = IncidentOrchestrator(
        incident_dir=incident_dir,
        incident_type=incident_type,
        inject_metrics_timeout=args.inject_timeout,
        approval_callback=callback,
        enable_mcp=args.mcp
    )

    state = orchestrator.run()

    print("\n" + "=" * 65)
    print(f"  INCIDENT LIFECYCLE COMPLETED — Status: {state.status.value}")
    print("=" * 65)

    if state.status == IncidentStatus.CLOSED:
        report_file = Path(incident_dir) / "report.md"
        print(f"\n[OK] Final Incident Report written to {report_file}")
        print("\n" + report_file.read_text(encoding="utf-8"))
    elif state.status == IncidentStatus.ESCALATED:
        escalation_file = Path(incident_dir) / "escalation_summary.md"
        print(f"\n[ESCALATED] Escalation Brief written to {escalation_file}")
        print("\n" + escalation_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
