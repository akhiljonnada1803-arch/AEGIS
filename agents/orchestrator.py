"""
orchestrator.py — Core incident response state machine orchestrator.

Coordinates end-to-end incident lifecycle:
  Alert -> Parallel Investigation -> Evidence Fusion -> Sandbox Validation ->
  Remediation Planning -> Human Approval Checkpoint -> MCP Execution ->
  Verification -> Bounded Retry / Escalation -> Final Report & Memory.
"""

from __future__ import annotations

import json
import logging
import textwrap
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from state import (
    AlertDetails,
    ApprovalDecision,
    HumanApprovalRecord,
    IncidentState,
    IncidentStatus,
    ONSET_WINDOW_SECONDS,
    RemediationProposal,
    VerificationVerdict,
    compute_error_onset,
    issue_approval_token,
)
from agents.investigation_coordinator import run_parallel_investigation
from agents.evidence_fusion import fuse_and_rank_evidence
from agents.sandbox_runner import validate_remediation_proposal
from agents.remediation_planner import plan_remediation
from agents.remediation_executor import execute_approved_remediation
from agents.verifier import verify_remediation
from agents.report_writer import write_escalation_summary, write_report_from_state
from core.interfaces import (
    CostRecorderProtocol,
    MCPClientProtocol,
    MemoryRepositoryProtocol,
    PrivacyGatewayProtocol,
)
from memory.memory_store import MemoryStore

logger = logging.getLogger("IncidentOrchestrator")


def load_alert_from_file(alert_path: Path | str) -> AlertDetails:
    path = Path(alert_path)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return AlertDetails(
        incident_id=data.get("incident_id", "IR-000"),
        alert_name=data.get("alert_name", "unknown_alert"),
        service=data.get("service", "unknown_service"),
        severity=data.get("severity", "P2"),
        triggered_at=data.get("triggered_at", ""),
        metric=data.get("metric", ""),
        value=float(data.get("value", 0.0)),
        threshold=float(data.get("threshold", 0.0)),
        description=data.get("description", "")
    )


class IncidentOrchestrator:
    """Manages the lifecycle and explicit state transitions for an incident."""

    def __init__(
        self,
        incident_dir: str,
        incident_type: str,
        inject_metrics_timeout: bool = False,
        approval_callback: Optional[Callable[[RemediationProposal, IncidentState], Tuple[ApprovalDecision, str, Optional[str], Optional[RemediationProposal]]]] = None,
        force_verification_verdict: Optional[VerificationVerdict] = None,
        max_retries: int = 1,
        enable_mcp: bool = False,
        mcp_client: Optional[MCPClientProtocol | Any] = None,
        timeout_per_agent_s: float = 5.0,
        memory_store: Optional[MemoryRepositoryProtocol] = None,
        cost_tracker: Optional[CostRecorderProtocol] = None,
        privacy_gateway: Optional[PrivacyGatewayProtocol] = None,
        incident_id: Optional[str] = None,
        persist_scenario_reports: bool = True,
    ) -> None:
        self.incident_dir = Path(incident_dir)
        self.incident_type = incident_type
        self.inject_metrics_timeout = inject_metrics_timeout
        self.approval_callback = approval_callback
        self.force_verification_verdict = force_verification_verdict
        self.max_retries = max_retries
        self.enable_mcp = enable_mcp or (mcp_client is not None)
        self.mcp_client = mcp_client
        self._owned_mcp_client = False
        self.timeout_per_agent_s = timeout_per_agent_s
        self.memory_store = memory_store
        self.cost_tracker = cost_tracker
        self.privacy_gateway = privacy_gateway
        self.incident_id = incident_id
        self.persist_scenario_reports = persist_scenario_reports

    def _record_report(self, state: IncidentState, filename: str, content: str) -> None:
        """Stores the report on IncidentState and optionally writes to the scenario directory."""
        state.report_text = content
        if self.persist_scenario_reports:
            (self.incident_dir / filename).write_text(content, encoding="utf-8")

    def run(self) -> IncidentState:
        # Initialize MCP if enabled
        if self.enable_mcp and self.mcp_client is None:
            try:
                from mcp_client import MCPClientManager
                self.mcp_client = MCPClientManager()
                self.mcp_client.initialize()
                self._owned_mcp_client = True
            except Exception as e:
                logger.warning(f"Could not initialize MCPClientManager: {e}")
                self.mcp_client = None

        try:
            return self._run_pipeline()
        finally:
            if self._owned_mcp_client and self.mcp_client:
                try:
                    self.mcp_client.close()
                except Exception:
                    pass

    def _run_pipeline(self) -> IncidentState:
        # 1. ALERT_RECEIVED
        alert_file = self.incident_dir / "alert.json"
        alert = load_alert_from_file(alert_file)
        if self.incident_id:
            alert.incident_id = self.incident_id
        
        state = IncidentState(
            incident_id=alert.incident_id,
            alert=alert,
            severity=alert.severity,
            status=IncidentStatus.ALERT_RECEIVED,
            max_retries=self.max_retries
        )
        state.add_timeline_event(f"Alert received: {alert.alert_name} on {alert.service}")

        if self.mcp_client:
            all_tools = self.mcp_client.list_all_tools()
            state.discovered_mcp_tools = [t.name for t in all_tools]
            selected_tools = self.mcp_client.select_tools_for_incident(self.incident_type, alert.service)
            state.selected_mcp_tools = [t.name for t in selected_tools]
            state.add_timeline_event(f"MCP client active: {len(all_tools)} external tools discovered")
            state.add_timeline_event(f"MCP tools selected for incident: {state.selected_mcp_tools}")

        # 2. INITIALIZE_INCIDENT & Memory Recall
        state.transition_to(IncidentStatus.INITIALIZE_INCIDENT)
        mem_store = self.memory_store or MemoryStore()
        signature = f"{self.incident_type} {alert.service} {alert.metric}"
        mem_match = mem_store.find_similar(signature)
        if self.cost_tracker is not None:
            self.cost_tracker.record_usage({
                "incident_id": alert.incident_id,
                "provider": "deterministic",
                "model": "deterministic/python",
                "input_tokens": 0,
                "output_tokens": 0,
                "tool_calls": 1,
                "duration_ms": 0.0,
            })
        if mem_match:
            state.memory_context = mem_match
            state.add_timeline_event(
                f"Memory recall: Matched historical incident {mem_match.get('incident_id')} "
                f"({mem_match.get('fix_applied', 'none')})"
            )

        # 3. PARALLEL_INVESTIGATION
        state.transition_to(IncidentStatus.PARALLEL_INVESTIGATION)
        investigation_results = run_parallel_investigation(
            incident_dir=str(self.incident_dir),
            alert=alert,
            inject_metrics_timeout=self.inject_metrics_timeout,
            timeout_per_agent_s=self.timeout_per_agent_s,
            mcp_client=self.mcp_client,
        )
        state.logs_findings = investigation_results.get("logs")
        state.metrics_findings = investigation_results.get("metrics")
        state.deployment_findings = investigation_results.get("deploys")

        state.add_timeline_event(
            f"Investigation completed: logs={state.logs_findings.success if state.logs_findings else False}, "
            f"metrics={state.metrics_findings.success if state.metrics_findings else False}, "
            f"deploys={state.deployment_findings.success if state.deployment_findings else False}"
        )

        failed_analysts = []
        for label, finding in (
            ("logs", state.logs_findings),
            ("metrics", state.metrics_findings),
            ("deploys", state.deployment_findings),
        ):
            if not finding or not finding.success:
                err_detail = finding.error if (finding and finding.error) else "unknown failure"
                failed_analysts.append(f"{label} ({err_detail})")
                state.errors.append(f"Analyst '{label}' failed or degraded: {err_detail}")
        if failed_analysts:
            state.add_timeline_event(
                f"Investigation degraded — unavailable signals: {'; '.join(failed_analysts)}",
                actor="investigation_coordinator",
            )

        # 4. EVIDENCE_FUSION & ROOT_CAUSE_ANALYSIS
        state.transition_to(IncidentStatus.EVIDENCE_FUSION)
        all_ev, hypotheses, leading_cause, decision, missing = fuse_and_rank_evidence(
            incident_type=self.incident_type,
            alert=alert,
            logs=state.logs_findings,
            metrics=state.metrics_findings,
            deploys=state.deployment_findings
        )
        state.all_evidence = all_ev
        state.root_cause_hypotheses = hypotheses
        state.selected_root_cause = leading_cause
        state.confidence = leading_cause.confidence if leading_cause else 0.0
        state.fusion_decision = decision
        state.missing_evidence = missing

        if decision == "insufficient_evidence" or not leading_cause:
            reason = "Insufficient evidence to determine causal root cause safely."
            state.escalation_reason = reason
            state.transition_to(IncidentStatus.ESCALATED, reason=reason)
            self._record_report(state, "escalation_summary.md", write_escalation_summary(state, reason))
            return state

        state.transition_to(IncidentStatus.ROOT_CAUSE_ANALYSIS)
        state.add_timeline_event(f"Leading root cause selected: {leading_cause.label} (confidence {int(leading_cause.confidence*100)}%)")

        # Loop for Bounded Retry
        attempt = 1
        previous_attempted_actions: List[str] = []

        while True:
            # 5. REMEDIATION_PLANNING
            state.transition_to(IncidentStatus.REMEDIATION_PLANNING, f"Planning attempt #{attempt}")
            suspects = state.deployment_findings.data.get("suspect_changes", []) if state.deployment_findings else []
            proposal = plan_remediation(
                root_cause=leading_cause,
                target_service=alert.service,
                suspect_changes=suspects,
                attempt_number=attempt,
                previous_attempted_actions=previous_attempted_actions
            )
            state.proposed_remediation = proposal

            # 6. SANDBOX_VALIDATION
            state.transition_to(IncidentStatus.SANDBOX_VALIDATION)
            dominant_err = state.logs_findings.data.get("top_error", "") if state.logs_findings else ""
            error_onset = compute_error_onset(logs=state.logs_findings, metrics=state.metrics_findings)
            suspect_time = suspects[0].get("timestamp") or suspects[0].get("time") if suspects else None

            sandbox_res = validate_remediation_proposal(
                dominant_error=dominant_err,
                proposed_action=proposal.action,
                error_onset=error_onset,
                suspect_change_time=suspect_time,
                window_seconds=ONSET_WINDOW_SECONDS,
                requires_change_onset=bool(proposal.action in ("revert_config", "rollback_deploy") and suspect_time),
                target_service=proposal.target,
                change_id=proposal.change_id or "",
                incident_id=state.incident_id,
                proposal_id=proposal.action_id,
                record_validation=True,
            )
            state.sandbox_results = sandbox_res

            if sandbox_res.status == "failed":
                reason = f"Sandbox validation failed: {'; '.join(sandbox_res.failed_checks)}"
                state.escalation_reason = reason
                state.transition_to(IncidentStatus.ESCALATED, reason=reason)
                self._record_report(state, "escalation_summary.md", write_escalation_summary(state, reason))
                return state

            # 7. AWAITING_HUMAN_APPROVAL Checkpoint
            approved_proposal = self._handle_approval_loop(state, proposal)
            if not approved_proposal:
                # Rejection or aborted approval
                reason = state.escalation_reason or "Human approver rejected remediation proposal."
                state.transition_to(IncidentStatus.ESCALATED, reason=reason)
                self._record_report(state, "escalation_summary.md", write_escalation_summary(state, reason))
                return state

            # 8. SIMULATED_EXECUTION
            state.transition_to(IncidentStatus.SIMULATED_EXECUTION)
            exec_ok, exec_record = execute_approved_remediation(state, approved_proposal, mcp_client=self.mcp_client)
            previous_attempted_actions.append(approved_proposal.action)

            if not exec_ok:
                reason = f"Remediation execution failed: {exec_record.error}"
                state.escalation_reason = reason
                state.transition_to(IncidentStatus.ESCALATED, reason=reason)
                self._record_report(state, "escalation_summary.md", write_escalation_summary(state, reason))
                return state

            # 9. VERIFICATION
            state.transition_to(IncidentStatus.VERIFICATION)
            v_result = verify_remediation(
                proposal=approved_proposal,
                incident_dir=str(self.incident_dir),
                force_verdict=self.force_verification_verdict
            )
            state.verification_result = v_result
            state.add_timeline_event(f"Verification result: {v_result.verdict.value} ({v_result.details})")

            # 10. EVALUATE RECOVERY & RETRY POLICY
            if v_result.verdict == VerificationVerdict.RECOVERED:
                state.transition_to(IncidentStatus.RECOVERED)
                break
            else:
                state.transition_to(IncidentStatus.NOT_RECOVERED)
                if state.retry_count < state.max_retries:
                    state.retry_count += 1
                    attempt += 1
                    state.transition_to(IncidentStatus.RETRYING, f"Retry attempt {state.retry_count}/{state.max_retries}")
                    # Clear approval for next loop
                    state.approval_status = HumanApprovalRecord()
                    continue
                else:
                    reason = f"Post-remediation verification failed ({v_result.verdict.value}) and retry limit ({state.max_retries}) exhausted."
                    state.escalation_reason = reason
                    state.transition_to(IncidentStatus.ESCALATED, reason=reason)
                    self._record_report(state, "escalation_summary.md", write_escalation_summary(state, reason))
                    return state

        # 11. FINAL_REPORT & MEMORY
        state.transition_to(IncidentStatus.FINAL_REPORT)
        final_report = write_report_from_state(state)
        self._record_report(state, "report.md", final_report)
        state.add_timeline_event("Final report saved to report.md")

        # Update memory (deduplicated, server-verified provenance)
        op_id = state.execution_result.operation_id if state.execution_result else ""
        prop_id = state.proposed_remediation.action_id if state.proposed_remediation else ""
        fix_act = state.execution_result.action if state.execution_result else "none"
        top_label = leading_cause.label if leading_cause else self.incident_type
        note = state.approval_status.decision_reason or ""
        recorded_verified = False
        if op_id:
            try:
                from incident_intel_server import _record_verified_resolution
                rec_res = _record_verified_resolution(
                    incident_id=state.incident_id,
                    service=alert.service,
                    top_cause=top_label,
                    fix_applied=fix_act,
                    approver_edit=note,
                    operation_id=op_id,
                    proposal_id=prop_id,
                    execution_id=op_id,
                    memory_store=mem_store,
                )
                recorded_verified = bool(rec_res.get("saved"))
            except Exception:
                recorded_verified = False
        if not recorded_verified:
            mem_store.save({
                "signature": f"{self.incident_type} {alert.service} {alert.metric}",
                "incident_id": state.incident_id,
                "top_cause": top_label,
                "fix_applied": fix_act,
                "approver_edit": note,
                "outcome": "unverified",
                "verified": False,
                "service": alert.service,
            })
        state.add_timeline_event("Incident resolution signature persisted to memory store")

        if self.mcp_client:
            state.mcp_execution_history = list(self.mcp_client.execution_history)

        state.transition_to(IncidentStatus.CLOSED, reason="Incident resolved successfully.")
        return state

    def _handle_approval_loop(
        self,
        state: IncidentState,
        proposal: RemediationProposal
    ) -> Optional[RemediationProposal]:
        """
        Manages the approval pause.
        If an action is edited, it invalidates previous approval and loops back
        to the approval checkpoint until explicit APPROVED or REJECTED is given.
        Guarded with max_edit_rounds to prevent unbounded infinite loops.
        """
        current_proposal = proposal
        edit_rounds = 0
        max_edit_rounds = 10

        while True:
            state.transition_to(IncidentStatus.AWAITING_HUMAN_APPROVAL)
            
            if self.approval_callback:
                decision, approver, reason, edited_proposal = self.approval_callback(current_proposal, state)
            else:
                # Default CLI fallback
                decision, approver, reason, edited_proposal = self._cli_approval_prompt(current_proposal, state)

            if decision == ApprovalDecision.APPROVED:
                appr_id = str(uuid.uuid4())
                appr_tok = issue_approval_token(
                    incident_id=state.incident_id,
                    proposal_id=current_proposal.action_id,
                    action=current_proposal.action,
                    target_service=current_proposal.target,
                    change_id=current_proposal.change_id or "",
                    decision="APPROVED",
                    approver=approver,
                    approval_id=appr_id,
                )
                state.approval_status = HumanApprovalRecord(
                    decision=ApprovalDecision.APPROVED,
                    approver=approver,
                    decision_reason=reason or "approved",
                    original_action_id=current_proposal.action_id,
                    incident_id=state.incident_id,
                    approved_action=current_proposal.action,
                    approved_target=current_proposal.target,
                    approved_change_id=current_proposal.change_id,
                    used=False,
                    approval_id=appr_id,
                    approval_token=appr_tok,
                )
                state.transition_to(IncidentStatus.APPROVED, f"Approved by {approver}")
                return current_proposal

            elif decision == ApprovalDecision.EDITED:
                edit_rounds += 1
                if edit_rounds > max_edit_rounds:
                    state.escalation_reason = f"Approval paused exceeded maximum edit rounds ({max_edit_rounds}). Escalating."
                    state.transition_to(IncidentStatus.ESCALATED, reason=state.escalation_reason)
                    return None

                state.approval_status = HumanApprovalRecord(
                    decision=ApprovalDecision.EDITED,
                    approver=approver,
                    decision_reason=reason,
                    original_action_id=current_proposal.action_id,
                    edited_action=edited_proposal
                )
                state.add_timeline_event(f"Action edited by {approver}: '{reason}'. Re-entering approval checkpoint.")
                # Update current proposal and loop back to AWAITING_HUMAN_APPROVAL
                if edited_proposal:
                    current_proposal = edited_proposal
                    # Re-validate edited proposal through sandbox gatekeeper
                    dominant_err = state.logs_findings.data.get("top_error", "") if state.logs_findings else ""
                    error_onset = compute_error_onset(logs=state.logs_findings, metrics=state.metrics_findings)
                    suspects = state.deployment_findings.data.get("suspect_changes", []) if state.deployment_findings else []
                    suspect_time = suspects[0].get("timestamp") or suspects[0].get("time") if suspects else None
                    sandbox_res = validate_remediation_proposal(
                        dominant_error=dominant_err,
                        proposed_action=current_proposal.action,
                        error_onset=error_onset,
                        suspect_change_time=suspect_time,
                        window_seconds=ONSET_WINDOW_SECONDS,
                        requires_change_onset=bool(current_proposal.action in ("revert_config", "rollback_deploy") and suspect_time),
                        target_service=current_proposal.target,
                        change_id=current_proposal.change_id or "",
                        incident_id=state.incident_id,
                        proposal_id=current_proposal.action_id,
                        record_validation=True,
                    )
                    state.sandbox_results = sandbox_res
                    if sandbox_res.status == "failed":
                        reason = f"Edited proposal failed sandbox validation: {'; '.join(sandbox_res.failed_checks)}"
                        state.escalation_reason = reason
                        state.transition_to(IncidentStatus.ESCALATED, reason=reason)
                        self._record_report(state, "escalation_summary.md", write_escalation_summary(state, reason))
                        return None
                continue

            elif decision == ApprovalDecision.REJECTED:
                state.approval_status = HumanApprovalRecord(
                    decision=ApprovalDecision.REJECTED,
                    approver=approver,
                    decision_reason=reason or "Rejection by operator",
                    original_action_id=current_proposal.action_id
                )
                state.escalation_reason = f"Remediation action rejected by {approver}: {reason or 'No reason provided'}"
                state.transition_to(IncidentStatus.REJECTED, reason=state.escalation_reason)
                return None

    def _cli_approval_prompt(
        self,
        proposal: RemediationProposal,
        state: IncidentState
    ) -> Tuple[ApprovalDecision, str, Optional[str], Optional[RemediationProposal]]:
        top = state.selected_root_cause
        rc_str = f"{top.label if top else 'Unknown'} ({int(state.confidence * 100)}% conf)"
        inner = 68

        def fmt(label: str, val: str) -> list[str]:
            avail = inner - len(label)
            wrapped = textwrap.wrap(str(val), width=avail) or [""]
            indent = " " * len(label)
            res = [f"║  {label}{wrapped[0]:<{avail}}  ║"]
            for w in wrapped[1:]:
                res.append(f"║  {indent}{w:<{avail}}  ║")
            return res

        print("\n" + "╔" + "═" * (inner + 4) + "╗")
        title = f"🔴 APPROVAL CHECKPOINT — {state.incident_id}"
        print(f"║  {title:<{inner}}  ║")
        print("╠" + "═" * (inner + 4) + "╣")
        for line in fmt("Service:     ", state.alert.service):
            print(line)
        for line in fmt("Alert:       ", state.alert.alert_name):
            print(line)
        for line in fmt("Root Cause:  ", rc_str):
            print(line)
        for line in fmt("Action:      ", f"{proposal.action} (Risk: {proposal.risk.upper()})"):
            print(line)
        if proposal.change_id:
            for line in fmt("Change ID:   ", proposal.change_id):
                print(line)
        for line in fmt("Description: ", proposal.description):
            print(line)
        for line in fmt("Blast:       ", proposal.blast_radius):
            print(line)
        if state.memory_context:
            pref = state.memory_context.get("approver_edit")
            if pref:
                for line in fmt("Memory:      ", f"Approver previously preferred: '{pref}'"):
                    print(line)
        print("╠" + "═" * (inner + 4) + "╣")
        actions = "[A]pprove   [E]dit   [R]eject"
        print(f"║  {actions:<{inner}}  ║")
        print("╚" + "═" * (inner + 4) + "╝\n")

        while True:
            choice = input("Your choice [A/E/R]: ").strip().upper()
            if choice in ("A", "E", "R"):
                break
            print("Invalid input. Please enter 'A' (Approve), 'E' (Edit), or 'R' (Reject).")

        approver = input("Your name: ").strip() or "on-call-engineer"

        if choice == "A":
            return ApprovalDecision.APPROVED, approver, "Approved via CLI", None
        elif choice == "E":
            edit_text = input("Describe required modification: ").strip()
            # Construct edited proposal
            edited = RemediationProposal(
                action_id=f"{proposal.action_id}-EDITED",
                action="restart_service" if "restart" in edit_text.lower() else proposal.action,
                target=proposal.target,
                change_id=proposal.change_id,
                description=f"{proposal.description} [Edited: {edit_text}]",
                reason=proposal.reason,
                risk=proposal.risk,
                expected_outcome=proposal.expected_outcome,
                preconditions=proposal.preconditions,
                verification_criteria=proposal.verification_criteria,
                rollback_plan=proposal.rollback_plan,
                blast_radius=proposal.blast_radius,
                requires_approval=True
            )
            return ApprovalDecision.EDITED, approver, edit_text, edited
        else:
            reason = input("Rejection reason: ").strip() or "Rejected by operator"
            return ApprovalDecision.REJECTED, approver, reason, None


# Backwards compatibility function
def investigate(incident_dir: str, incident_type: str, inject_metrics_timeout: bool = False) -> Dict[str, Any]:
    """Maintains backward compatibility with earlier script imports."""
    orch = IncidentOrchestrator(
        incident_dir=incident_dir,
        incident_type=incident_type,
        inject_metrics_timeout=inject_metrics_timeout
    )
    alert = load_alert_from_file(Path(incident_dir) / "alert.json")
    inv = run_parallel_investigation(incident_dir, alert, inject_metrics_timeout=inject_metrics_timeout)
    all_ev, hypotheses, leading_cause, decision, missing = fuse_and_rank_evidence(
        incident_type, alert, inv.get("logs"), inv.get("metrics"), inv.get("deploys")
    )
    ranked = [{"id": h.id, "label": h.label, "confidence": h.confidence} for h in hypotheses if not h.eliminated]
    eliminated = [{"id": h.id, "label": h.label, "eliminated_reason": h.elimination_reason} for h in hypotheses if h.eliminated]

    findings = {
        "logs": inv.get("logs").data if inv.get("logs") else {},
        "metrics": inv.get("metrics").data if inv.get("metrics") else {},
        "deploys": inv.get("deploys").data if inv.get("deploys") else {},
    }
    if inv.get("metrics") and inv.get("metrics").timeout_occurred:
        findings["metrics"]["degraded"] = True

    mem = MemoryStore().find_similar(f"{incident_type} {alert.service}")

    return {
        "alert": alert.__dict__,
        "findings": findings,
        "ranked_causes": ranked,
        "eliminated_causes": eliminated,
        "memory_match": mem,
        "metrics_degraded": bool(inv.get("metrics") and inv.get("metrics").timeout_occurred)
    }
