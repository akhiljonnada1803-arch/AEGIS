"""
remediation_executor.py — Enforces approval gating, validates preconditions,
and invokes the simulated MCP apply_fix server (directly or via MCP client manager).
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Tuple

from state import (
    ApprovalDecision,
    IncidentState,
    IncidentStatus,
    RemediationExecutionRecord,
    RemediationProposal,
)
from apply_fix_server import apply_fix


def execute_approved_remediation(
    state: IncidentState,
    proposal: RemediationProposal,
    mcp_client: Optional[Any] = None,
) -> Tuple[bool, RemediationExecutionRecord]:
    """
    Executes an approved remediation through the simulated MCP server.
    Enforces that execution is BLOCKED if not explicitly approved.
    Can execute via MCPClientManager tool invocation or direct fallback.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    op_id = str(uuid.uuid4())

    # 1. State Gating Validation: Must have explicit human approval
    if state.approval_status.decision != ApprovalDecision.APPROVED or state.status not in (IncidentStatus.APPROVED, IncidentStatus.SIMULATED_EXECUTION):
        record = RemediationExecutionRecord(
            operation_id=op_id,
            action=proposal.action,
            target=proposal.target,
            change_id=proposal.change_id,
            status="blocked",
            executed_at=now_iso,
            error="BLOCKED: Remediation attempted without explicit human approval.",
        )
        state.errors.append("Blocked execution: Incident state is not APPROVED.")
        return False, record

    # 2. Precondition Verification
    recognized_services = {
        "checkout-api",
        "registration-api",
        "notification-service",
        "apache-service",
        "ssh-service",
    }
    if proposal.target not in recognized_services:
        record = RemediationExecutionRecord(
            operation_id=op_id,
            action=proposal.action,
            target=proposal.target,
            change_id=proposal.change_id,
            status="failed",
            executed_at=now_iso,
            error=f"Precondition failed: Target service '{proposal.target}' is not recognized.",
        )
        return False, record

    # 3. Simulated Execution via MCP Client or FastMCP direct call
    try:
        if mcp_client and hasattr(mcp_client, "invoke_tool"):
            fix_response = mcp_client.invoke_tool(
                "apply_fix",
                {
                    "action": proposal.action,
                    "target": proposal.target,
                    "change_id": proposal.change_id or "",
                    "reason": proposal.reason,
                },
                caller="remediation_executor",
                incident_state=state,
            )
        else:
            fix_response = apply_fix(
                action=proposal.action,
                target=proposal.target,
                change_id=proposal.change_id or "",
                reason=proposal.reason,
            )

        status = fix_response.get("status")
        if status in ("simulated_applied", "success"):
            record = RemediationExecutionRecord(
                operation_id=fix_response.get("operation_id", op_id),
                action=proposal.action,
                target=proposal.target,
                change_id=proposal.change_id,
                status="simulated_applied",
                executed_at=now_iso,
                details=fix_response,
            )
            state.execution_result = record
            state.remediation_history.append(proposal)
            state.add_timeline_event(
                f"Simulated remediation applied: {proposal.action} on {proposal.target} ({proposal.change_id or 'none'})",
                actor="mcp_remediation_executor",
            )
            return True, record
        else:
            record = RemediationExecutionRecord(
                operation_id=op_id,
                action=proposal.action,
                target=proposal.target,
                change_id=proposal.change_id,
                status="failed",
                executed_at=now_iso,
                details=fix_response,
                error=fix_response.get("reason") or fix_response.get("error", "Unknown MCP execution failure"),
            )
            state.execution_result = record
            state.errors.append(f"MCP tool rejected execution: {record.error}")
            return False, record

    except Exception as e:
        record = RemediationExecutionRecord(
            operation_id=op_id,
            action=proposal.action,
            target=proposal.target,
            change_id=proposal.change_id,
            status="failed",
            executed_at=now_iso,
            error=f"Exception during MCP execution: {str(e)}",
        )
        state.execution_result = record
        state.errors.append(record.error)
        return False, record
