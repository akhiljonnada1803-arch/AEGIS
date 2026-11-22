#!/usr/bin/env python3
"""
demo_mcp_integration.py — Live End-to-End Demonstration of MCP Integration.

Demonstrates:
1. Connection to configured MCP servers (incident-evidence, incident-actions).
2. Dynamic discovery of MCP tools with schemas and permissions.
3. Orchestrator selecting relevant tools for the incident scenario.
4. Investigation agent executing MCP tool (search_logs, query_metrics).
5. Tool execution result reaching orchestrator.
6. Safety controls: RBAC blocking analyst from write tools.
7. Approval Gate: Remediation tool pausing for human decision.
8. Approved simulated execution via MCP apply_fix tool.
"""

from __future__ import annotations

import json
import sys
import time

from mcp_client import MCPClientManager, ToolPermission
from state import (
    AlertDetails,
    ApprovalDecision,
    HumanApprovalRecord,
    IncidentState,
    IncidentStatus,
    RemediationProposal,
)
from agents.orchestrator import IncidentOrchestrator


def main():
    print("\n" + "═" * 70)
    print("  🚀 INCIDENT RESPONSE AGENT — MCP INTEGRATION LIVE DEMONSTRATION")
    print("═" * 70)

    # Step 1: Initialize MCP Client & Connect to Servers
    print("\n[Step 1] Connecting to MCP servers configured in config/mcp_config.json...")
    client = MCPClientManager()
    init_results = client.initialize()
    for s_name, ok in init_results.items():
        status_sym = "✅ CONNECTED" if ok else "❌ FAILED"
        print(f"  • Server '{s_name}': {status_sym}")

    # Step 2: Dynamic Tool Discovery
    print("\n[Step 2] Discovering available MCP tools dynamically...")
    discovered = client.list_all_tools()
    print(f"  Discovered {len(discovered)} tools across connected servers:\n")
    for tool in discovered:
        perm_badge = "🔒 READ" if tool.permission == ToolPermission.READ else "⚠️ ACTION (GATED)"
        req_fields = tool.input_schema.get("required", [])
        print(f"  ▸ {tool.name:<20} | {perm_badge:<16} | Source: {tool.server_source}")
        print(f"    Description: {tool.description}")
        print(f"    Required Args: {req_fields}")
        print()

    # Step 3: Incident-Aware Tool Selection
    print("[Step 3] Selecting relevant tools for incident 'db_conn_leak'...")
    selected = client.select_tools_for_incident("db_conn_leak", "registration-api")
    print(f"  Selected {len(selected)} relevant tools: {[t.name for t in selected]}")

    # Step 4: Tool Invocation (Log Analyst -> search_logs)
    print("\n[Step 4] Executing investigation tool 'search_logs' via MCP...")
    log_args = {"incident_id": "db_conn_leak", "limit": 3}
    t0 = time.perf_counter()
    res_logs = client.invoke_tool("search_logs", log_args, caller="log_analyst")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    print(f"  • Invocation duration: {elapsed_ms:.2f} ms")
    print(f"  • Status: {'SUCCESS' if res_logs.get('success') else 'FAILED'}")
    print(f"  • Top Error Detected: '{res_logs.get('top_error')}' (Total errors: {res_logs.get('total_errors')})")
    print(f"  • Sample patterns found: {json.dumps(res_logs.get('patterns', [])[:2], indent=4)}")

    # Step 5: Safety Control Check (Analyst forbidden from ACTION tools)
    print("\n[Step 5] Safety Check: Analyst attempting to call write tool 'apply_fix'...")
    analyst_action_call = client.invoke_tool(
        "apply_fix",
        {"action": "restart_service", "target": "checkout-api"},
        caller="log_analyst"
    )
    print(f"  • Invocation status: {analyst_action_call.get('status').upper()}")
    print(f"  • Security message: {analyst_action_call.get('error')}")

    # Step 6: Approval Gate Pause Check
    print("\n[Step 6] Safety Check: Action tool without human approval...")
    unapproved_call = client.invoke_tool(
        "apply_fix",
        {"action": "revert_config", "target": "registration-api", "change_id": "CFG-204"},
        caller="remediation_executor",
        incident_state=None
    )
    print(f"  • Invocation status: {unapproved_call.get('status').upper()}")
    print(f"  • Safety gate message: {unapproved_call.get('error')}")

    # Step 7: Approved Execution via Orchestrator
    print("\n[Step 7] Running full end-to-end incident investigation with MCP integration...")
    def demo_approval(proposal: RemediationProposal, state: IncidentState):
        print(f"\n  [HUMAN APPROVAL CHECKPOINT]")
        print(f"  Approving remediation proposal: {proposal.action} on {proposal.target} ({proposal.change_id})")
        return ApprovalDecision.APPROVED, "SiteReliabilityLead", "Approved via MCP live demo", None

    orchestrator = IncidentOrchestrator(
        incident_dir="data/incidents/db_conn_leak",
        incident_type="db_conn_leak",
        approval_callback=demo_approval,
        enable_mcp=True,
        mcp_client=client,
    )
    final_state = orchestrator.run()

    print("\n" + "═" * 70)
    print(f"  ORCHESTRATOR COMPLETED — Status: {final_state.status.value}")
    print("═" * 70)
    print(f"  • Selected Root Cause: {final_state.selected_root_cause.label if final_state.selected_root_cause else 'None'}")
    print(f"  • Confidence: {int(final_state.confidence * 100)}%")
    print(f"  • MCP Tools Discovered: {final_state.discovered_mcp_tools}")
    print(f"  • MCP Tools Selected:   {final_state.selected_mcp_tools}")
    print(f"  • MCP Execution History: {len(final_state.mcp_execution_history)} tool calls recorded")
    print(f"  • Action Executed:       {final_state.execution_result.action} ({final_state.execution_result.status})")
    print(f"  • Recovery Verdict:      {final_state.verification_result.verdict.value}")

    client.close()
    print("\n[Demo Complete] Cleaned up MCP client sessions.")


if __name__ == "__main__":
    main()

