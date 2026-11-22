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
import sys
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
}


def make_demo_approval_callback(edit_first: bool = False, reject: bool = False):
    """Generates an approval callback for automated demos."""
    has_edited = [False]

    def callback(
        proposal: RemediationProposal,
        state: IncidentState
    ) -> Tuple[ApprovalDecision, str, Optional[str], Optional[RemediationProposal]]:
        print("\n" + "╔" + "═" * 58 + "╗")
        print(f"║  🔴 APPROVAL CHECKPOINT — {state.incident_id:<30} ║")
        print("╠" + "═" * 58 + "╣")
        print(f"║  Service:     {state.alert.service}")
        print(f"║  Alert:       {state.alert.alert_name}")
        top = state.selected_root_cause
        print(f"║  Root Cause:  {top.label if top else 'Unknown'} ({int(state.confidence*100)}% conf)")
        print(f"║  Action:      {proposal.action} (Risk: {proposal.risk.upper()})")
        if proposal.change_id:
            print(f"║  Change ID:   {proposal.change_id}")
        print(f"║  Description: {proposal.description[:44]}")
        print(f"║  Blast:       {proposal.blast_radius[:44]}")
        if state.memory_context:
            pref = state.memory_context.get("approver_edit")
            if pref:
                print(f"║  💡 Memory:   Approver previously preferred: '{pref[:24]}'")
        print("╠" + "═" * 58 + "╣")
        print("║  [A]pprove   [E]dit   [R]eject" + " " * 28 + "║")
        print("╚" + "═" * 58 + "╝")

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
