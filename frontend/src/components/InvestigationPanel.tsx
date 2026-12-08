import React, { useEffect, useRef, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import { ConfirmModal } from "./ConfirmModal";
import { EmptyState } from "./EmptyState";
import { fireToast } from "./Toast";
import { fmtTime } from "../utils/fmt";

export const InvestigationPanel: React.FC = () => {
  const detail = useAegisStore((s) => s.selectedIncidentDetail);
  const approvals = useAegisStore((s) => s.approvals);
  const submittingApprovalId = useAegisStore((s) => s.submittingApprovalId);
  const submitApprovalDecision = useAegisStore((s) => s.submitApprovalDecision);
  const actionError = useAegisStore((s) => s.actionError);
  const isReconcilingIncidentId = useAegisStore((s) => s.isReconcilingIncidentId);
  const reconcileResult = useAegisStore((s) => s.reconcileResult);
  const reconcileError = useAegisStore((s) => s.reconcileError);
  const reconcileIncident = useAegisStore((s) => s.reconcileIncident);
  const clearReconcileState = useAegisStore((s) => s.clearReconcileState);

  const [confirmingReconcile, setConfirmingReconcile] = useState(false);
  const [confirmDecision, setConfirmDecision] = useState<"approve" | "reject" | null>(null);
  const [decisionReason, setDecisionReason] = useState("");
  const backgroundRef = useRef<HTMLDivElement | null>(null);

  const pendingApproval = detail
    ? approvals.find((a) => a.incident_id === detail.id && a.status === "pending")
    : undefined;
  const incidentTerminalOrEscalated = Boolean(
    detail &&
      ["escalated", "resolved", "closed", "rejected", "remediated", "failed"].includes(
        (detail.status || "").toLowerCase(),
      ),
  );
  const canActOnApproval = Boolean(pendingApproval && !incidentTerminalOrEscalated);

  useEffect(() => {
    setConfirmingReconcile(false);
    setConfirmDecision(null);
    setDecisionReason("");
  }, [detail?.id]);

  if (!detail) {
    return (
      <div className="panel" style={{ height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
        <EmptyState
          icon="search"
          headline="No incident selected"
          sub="Select or trigger an incident to inspect confirmed telemetry evidence, root-cause hypotheses, validation, and verification results."
        />
      </div>
    );
  }

  const isDecisionBusy = Boolean(pendingApproval && submittingApprovalId === pendingApproval.approval_id);

  return (
    <div className="panel" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <div ref={backgroundRef} style={{ display: "flex", flexDirection: "column", flex: 1 }}>
        <div className="panel-header flex-wrap">
          <span className="panel-title">
            Investigation Workspace — {detail.id} ({detail.metadata.service})
          </span>
          <span
            className="status-badge"
            style={{
              color: "var(--aegis-sem-medium)",
              borderColor: "var(--aegis-sem-medium-border)",
              backgroundColor: "var(--aegis-sem-medium-bg)",
            }}
          >
            {detail.execution_mode === "simulated" ? "SIMULATED EXECUTION" : detail.execution_mode.toUpperCase()}
          </span>
        </div>

        <div className="flex flex-col gap-3.5 p-4">
          {/* Incident Summary */}
          <div className="cb-well rounded-[14px] border border-[var(--cb-line)] p-3">
            <div className="mono cb-muted flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <span>
                ALERT: {detail.metadata.alert_name} | Source: {detail.source} | Triggered:{" "}
                {fmtTime(detail.metadata.triggered_at)}
              </span>
              <span className="status-badge">{detail.status.replace(/_/g, " ").toUpperCase()}</span>
            </div>
            <div className="mt-1 text-[13.5px] font-semibold text-[var(--cb-text)]">
              {detail.metadata.description}
            </div>
            {detail.metadata.metric && (
              <div className="mono cb-muted mt-1 text-[11px]">
                {detail.metadata.metric} = {detail.metadata.value} (threshold:{" "}
                {detail.metadata.threshold})
              </div>
            )}
          </div>

          {/* Confirmed Evidence + Root-Cause Hypotheses Grid */}
          <div className="grid-2col-equal">
            <div className="rounded-[16px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3.5">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="mono text-[11px] font-bold text-[var(--aegis-sem-info)]">
                  CONFIRMED TELEMETRY EVIDENCE ({detail.evidence.length})
                </span>
                <span
                  className="status-badge"
                  style={{
                    color:
                      detail.evidence.length > 0
                        ? "var(--aegis-sem-healthy)"
                        : "var(--cb-muted)",
                    backgroundColor:
                      detail.evidence.length > 0
                        ? "var(--aegis-sem-healthy-bg)"
                        : "var(--cb-well)",
                    borderColor:
                      detail.evidence.length > 0
                        ? "var(--aegis-sem-healthy-border)"
                        : "var(--cb-line)",
                  }}
                >
                  {detail.evidence.length > 0 ? "PROVENANCE VERIFIED" : "NO EVIDENCE"}
                </span>
              </div>
              {detail.evidence.length === 0 ? (
                <div className="cb-faint text-[12.5px]">
                  No evidence collected yet (incident in standby).
                </div>
              ) : (
                <div className="flex flex-col gap-2">
                  {detail.evidence.map((ev, i) => (
                    <div
                      key={`${ev.source}-${ev.timestamp ?? "na"}-${i}`}
                      style={{
                        fontSize: 12,
                        borderLeft: `3px solid ${
                          ev.corroborating ? "var(--aegis-sem-healthy)" : "var(--aegis-sem-medium)"
                        }`,
                        paddingLeft: 10,
                      }}
                    >
                      <div className="mono cb-muted text-[10.5px]">
                        [{ev.source}] {ev.timestamp ? fmtTime(ev.timestamp) : "no-ts"} • {ev.provenance}
                      </div>
                      <div className="mt-0.5 text-[var(--cb-text)]">{ev.description}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-[16px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3.5">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="mono text-[11px] font-bold text-[var(--cb-primary-ink)]">
                  ROOT-CAUSE HYPOTHESES
                </span>
                <span
                  className="status-badge"
                  style={{
                    color: "var(--aegis-sem-medium)",
                    backgroundColor: "var(--aegis-sem-medium-bg)",
                    borderColor: "var(--aegis-sem-medium-border)",
                  }}
                >
                  UNCONFIRMED UNTIL VERIFIED
                </span>
              </div>
              {detail.hypotheses.length === 0 ? (
                <div className="cb-faint text-[12.5px]">No hypotheses ranked yet.</div>
              ) : (
                <div className="flex flex-col gap-2">
                  {[...detail.hypotheses]
                    .sort((a, b) => b.confidence - a.confidence)
                    .map((h) => {
                      const pct = Math.round(h.confidence * 100);
                      return (
                        <div
                          key={h.id}
                          className="rounded-[12px] p-2.5 text-xs"
                          style={{
                            border: `1px solid ${h.eliminated ? "var(--cb-line)" : "var(--cb-line-2)"}`,
                            backgroundColor: h.eliminated ? "var(--cb-well)" : "var(--cb-glass-3)",
                          }}
                        >
                          <div className="mono flex justify-between gap-2 font-bold">
                            <span className={h.eliminated ? "cb-faint" : "text-[var(--cb-text)]"}>
                              {h.id}: {h.label}
                            </span>
                            <span
                              style={{
                                color: h.eliminated ? "var(--cb-faint)" : "var(--aegis-sem-healthy)",
                              }}
                            >
                              {pct}% {h.eliminated ? "ELIMINATED" : h.provenance}
                            </span>
                          </div>
                          {h.summary && (
                            <div className="cb-muted mt-1 text-[11.5px] leading-snug">{h.summary}</div>
                          )}
                          <div className="cb-well mt-1.5 h-1 overflow-hidden rounded-full">
                            <div
                              style={{
                                width: `${pct}%`,
                                height: "100%",
                                backgroundColor: h.eliminated ? "var(--cb-faint)" : "var(--cb-c1)",
                              }}
                            />
                          </div>
                          {h.elimination_reason && (
                            <div
                              className="mono mt-1 text-[10.5px]"
                              style={{ color: "var(--aegis-sem-critical)" }}
                            >
                              Eliminated: {h.elimination_reason}
                            </div>
                          )}
                        </div>
                      );
                    })}
                </div>
              )}
            </div>
          </div>

          {/* Proposal + Validation & Execution + Verification */}
          <div className="grid-2col-equal">
            <div className="rounded-[16px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3.5">
              <div className="mono mb-1.5 text-[11px] font-bold text-[var(--cb-text)]">
                REMEDIATION PROPOSAL &amp; SANDBOX VALIDATION
              </div>
              {detail.proposal ? (
                <div className="mono flex flex-col gap-1 text-[11.5px] text-[var(--cb-text)]">
                  <div>Proposal ID: {detail.proposal.proposal_id}</div>
                  <div>
                    Action: {detail.proposal.action} on {detail.proposal.target} (
                    {detail.proposal.change_id || "none"})
                  </div>
                  <div>
                    Risk: {detail.proposal.risk.toUpperCase()} | Validation:{" "}
                    {detail.validation?.status.toUpperCase() || "UNKNOWN"}
                  </div>
                  <div className="cb-muted">Blast Radius: {detail.proposal.blast_radius}</div>
                  {canActOnApproval && pendingApproval ? (
                    <div className="mt-2 flex flex-col gap-2 border-t border-[var(--cb-line)] pt-2">
                      {actionError && (
                        <div role="alert" style={{ color: "var(--aegis-sem-critical)", fontSize: 11 }}>
                          {actionError}
                        </div>
                      )}
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          className="btn btn-approve"
                          disabled={isDecisionBusy}
                          onClick={() => setConfirmDecision("approve")}
                          style={{ fontSize: 11.5 }}
                        >
                          {isDecisionBusy ? "Submitting..." : "Review & Approve"}
                        </button>
                        <button
                          type="button"
                          className="btn btn-reject"
                          disabled={isDecisionBusy}
                          onClick={() => setConfirmDecision("reject")}
                          style={{ fontSize: 11.5 }}
                        >
                          Review &amp; Reject
                        </button>
                      </div>
                    </div>
                  ) : pendingApproval && incidentTerminalOrEscalated ? (
                    <div className="mono cb-muted mt-2 border-t border-[var(--cb-line)] pt-2 text-[11px]">
                      Incident is {detail.status.toUpperCase()} — this approval request is no longer active.
                    </div>
                  ) : null}
                </div>
              ) : (
                <div className="cb-faint text-[12.5px]">No remediation proposal generated.</div>
              )}
            </div>

            <div className="rounded-[16px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3.5">
              <div className="mono mb-1.5 text-[11px] font-bold text-[var(--cb-text)]">
                EXECUTION &amp; POST-FIX VERIFICATION
              </div>
              {detail.verification ? (
                <div className="mono flex flex-col gap-1 text-[11.5px] text-[var(--cb-text)]">
                  <div
                    style={{
                      color:
                        detail.verification.verdict === "recovered"
                          ? "var(--aegis-sem-healthy)"
                          : "var(--aegis-sem-critical)",
                      fontWeight: 700,
                    }}
                  >
                    Verdict: {detail.verification.verdict.toUpperCase()}{" "}
                    <span className="status-badge">
                      {detail.execution_mode === "simulated" ? "SIMULATED" : detail.execution_mode.toUpperCase()}
                    </span>
                  </div>
                  <div>
                    Metric: {detail.verification.metric_checked} ={" "}
                    {detail.verification.post_fix_value} (Threshold: {detail.verification.threshold})
                  </div>
                  <div className="cb-muted">{detail.verification.details}</div>
                </div>
              ) : detail.execution ? (
                <div className="mono text-[11.5px] text-[var(--cb-text)]">
                  Execution: {detail.execution.status} ({detail.execution.operation_id}) — awaiting
                  verification
                </div>
              ) : (
                <div className="cb-faint text-[12.5px]">
                  No remediation executed or verified yet.
                </div>
              )}

              <div className="mt-2.5 flex flex-col gap-2 border-t border-[var(--cb-line)] pt-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="mono cb-muted text-[10.5px] font-bold">
                    VERIFICATION RECONCILIATION
                  </span>
                  {!confirmingReconcile ? (
                    <button
                      type="button"
                      className="btn-ghost"
                      disabled={isReconcilingIncidentId === detail.id}
                      onClick={() => {
                        clearReconcileState();
                        setConfirmingReconcile(true);
                      }}
                      aria-label={`Reconcile incident ${detail.id}`}
                      style={{ fontSize: 11 }}
                    >
                      {isReconcilingIncidentId === detail.id
                        ? "Reconciling..."
                        : "Reconcile Verification"}
                    </button>
                  ) : (
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        className="btn-primary"
                        disabled={isReconcilingIncidentId === detail.id}
                        onClick={async () => {
                          setConfirmingReconcile(false);
                          const res = await reconcileIncident(detail.id);
                          if (res) {
                            fireToast(
                              "success",
                              `Reconciliation completed: ${res.reconciliation.outcome}`,
                            );
                          }
                        }}
                        style={{ fontSize: 11 }}
                      >
                        {isReconcilingIncidentId === detail.id
                          ? "Reconciling..."
                          : "Confirm Reconciliation"}
                      </button>
                      <button
                        type="button"
                        className="btn-ghost"
                        disabled={isReconcilingIncidentId === detail.id}
                        onClick={() => setConfirmingReconcile(false)}
                        style={{ fontSize: 11 }}
                      >
                        Cancel
                      </button>
                    </div>
                  )}
                </div>

                {confirmingReconcile && (
                  <div className="mono cb-muted text-[11px]">
                    Confirm reconciliation for {detail.id}? This checks post-fix verification state
                    only and never bypasses approval gates.
                  </div>
                )}

                {reconcileError && (
                  <div
                    role="alert"
                    className="mono rounded-[10px] border border-[var(--aegis-sem-critical-border)] bg-[var(--aegis-sem-critical-bg)] px-2.5 py-1.5 text-[11px] text-[var(--aegis-sem-critical)]"
                  >
                    {reconcileError}
                  </div>
                )}

                {reconcileResult && reconcileResult.incident?.id === detail.id && (
                  <div className="mono cb-well flex flex-col gap-1 rounded-[10px] border border-[var(--cb-line)] px-2.5 py-2 text-[11px]">
                    <div className="font-bold">
                      Outcome: {reconcileResult.reconciliation.outcome}
                      {reconcileResult.idempotent_replay ? " (idempotent replay)" : ""}
                    </div>
                    <div className="cb-muted">
                      Operator: {reconcileResult.reconciliation.operator} | Operation:{" "}
                      {reconcileResult.reconciliation.operation_id || "none"}
                    </div>
                    <div className="cb-faint">
                      Reconciled: {fmtTime(reconcileResult.reconciliation.reconciled_at)} | History
                      entries: {reconcileResult.history?.length ?? 0}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* Full Report Text */}
          {detail.report_text && (
            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between">
                <span className="mono text-[11px] font-bold text-[var(--cb-text)]">
                  FINAL INCIDENT REPORT (&lt; 2 MIN BRIEF)
                </span>
                <button
                  type="button"
                  className="btn-ghost"
                  style={{ fontSize: 11 }}
                  onClick={() => {
                    if (navigator.clipboard) {
                      void navigator.clipboard
                        .writeText(detail.report_text || "")
                        .then(() => fireToast("info", "Incident report copied"));
                    }
                  }}
                >
                  Copy Report
                </button>
              </div>
              <pre className="mono cb-well cb-scroll m-0 max-h-[220px] overflow-y-auto whitespace-pre-wrap rounded-[14px] border border-[var(--cb-line)] p-3 text-[11.5px] text-[var(--cb-text)]">
                {detail.report_text}
              </pre>
            </div>
          )}
        </div>
      </div>

      <ConfirmModal
        open={Boolean(confirmDecision && pendingApproval && detail.proposal)}
        busy={isDecisionBusy}
        onClose={() => {
          if (!isDecisionBusy) setConfirmDecision(null);
        }}
        titleId="inv-confirm-title"
        descId="inv-confirm-desc"
        tone={confirmDecision === "approve" ? "approve" : "reject"}
        backdropTestId="investigation-modal-backdrop"
        backgroundRef={backgroundRef}
        title={
          confirmDecision === "approve"
            ? pendingApproval?.execution_mode === "simulated"
              ? "Confirm Simulated Remediation Approval"
              : "Confirm Remediation Approval"
            : "Confirm Remediation Rejection"
        }
        badgeText={
          pendingApproval?.execution_mode === "simulated"
            ? "SIMULATED EXECUTION"
            : `${(pendingApproval?.execution_mode || "production").toUpperCase()} EXECUTION`
        }
      >
        {confirmDecision && pendingApproval && detail.proposal && (
          <>
            <div className="mono cb-well flex flex-col gap-1 rounded-[14px] border border-[var(--cb-line)] p-3 text-[11.5px]">
              <div>Incident ID: {detail.id}</div>
              <div>Proposal: {detail.proposal.proposal_id}</div>
              <div>Action: {detail.proposal.action}</div>
              <div>Target Service: {detail.proposal.target}</div>
              <div>Environment: {pendingApproval.environment || "production"}</div>
              <div>Proposed Change: {detail.proposal.change_id || "none"}</div>
              <div>Blast Radius: {detail.proposal.blast_radius}</div>
            </div>
            <p id="inv-confirm-desc" className="m-0 text-xs text-[var(--cb-muted)]">
              {confirmDecision === "approve"
                ? pendingApproval.execution_mode === "simulated"
                  ? "Approving records your decision and authorizes the Gateway to request simulated execution from Actions MCP. Execution status will update only after backend confirmation."
                  : "Approving records your decision and authorizes the Gateway to request execution from Actions MCP. Execution status will update only after backend confirmation."
                : "Rejecting closes this proposal without executing remediation and escalates the incident."}
            </p>
            {actionError && (
              <div
                role="alert"
                className="mono rounded-[10px] border border-[var(--aegis-sem-critical-border)] bg-[var(--aegis-sem-critical-bg)] px-2.5 py-1.5 text-[11px] text-[var(--aegis-sem-critical)]"
              >
                {actionError}
              </div>
            )}
            <label className="mono text-[11px] font-semibold" htmlFor="inv-confirm-reason">
              Operator Rationale (optional)
            </label>
            <input
              id="inv-confirm-reason"
              type="text"
              value={decisionReason}
              onChange={(e) => setDecisionReason(e.target.value)}
              placeholder="Enter operator rationale"
              className="cb-input text-xs"
            />
            <div className="mt-1 flex justify-end gap-2">
              <button
                type="button"
                className="btn btn-ghost"
                disabled={isDecisionBusy}
                onClick={() => setConfirmDecision(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className={confirmDecision === "approve" ? "btn btn-approve" : "btn btn-reject"}
                disabled={isDecisionBusy}
                onClick={async () => {
                  const ok = await submitApprovalDecision(
                    pendingApproval.approval_id,
                    confirmDecision,
                    decisionReason.trim() ||
                      `${confirmDecision === "approve" ? "Approved" : "Rejected"} from Investigation Workspace`,
                  );
                  if (ok) {
                    fireToast(
                      confirmDecision === "approve" ? "success" : "info",
                      confirmDecision === "approve"
                        ? "Approval confirmed by backend"
                        : "Rejection confirmed by backend",
                    );
                    setConfirmDecision(null);
                    setDecisionReason("");
                  }
                }}
              >
                {isDecisionBusy
                  ? "Submitting..."
                  : confirmDecision === "approve"
                  ? "Confirm Approve"
                  : "Confirm Reject"}
              </button>
            </div>
          </>
        )}
      </ConfirmModal>
    </div>
  );
};
