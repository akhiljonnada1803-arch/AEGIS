import React, { useEffect, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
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

  const pendingApproval = detail
    ? approvals.find((a) => a.incident_id === detail.id && a.status === "pending")
    : undefined;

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

  return (
    <div className="panel" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <div className="panel-header">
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

      <div style={{ padding: 16, display: "flex", flexDirection: "column", gap: 14 }}>
        {/* Incident Summary */}
        <div
          style={{
            backgroundColor: "var(--aegis-bg-subtle)",
            border: "1px solid var(--aegis-border)",
            padding: 12,
            borderRadius: 8,
          }}
        >
          <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
            ALERT: {detail.metadata.alert_name} | Source: {detail.source} | Triggered: {fmtTime(detail.metadata.triggered_at)}
          </div>
          <div style={{ fontSize: 13, marginTop: 4, color: "var(--aegis-ink-primary)", fontWeight: 500 }}>
            {detail.metadata.description}
          </div>
        </div>

        {/* Confirmed Evidence + Root-Cause Hypotheses Grid */}
        <div className="grid-2col-equal">
          <div
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <span className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-sem-info)" }}>
                CONFIRMED TELEMETRY EVIDENCE ({detail.evidence.length})
              </span>
              <span className="status-badge" style={{ color: "var(--aegis-sem-healthy)", backgroundColor: "var(--aegis-sem-healthy-bg)", borderColor: "var(--aegis-sem-healthy-border)" }}>
                PROVENANCE VERIFIED
              </span>
            </div>
            {detail.evidence.length === 0 ? (
              <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>
                No evidence collected yet (incident in standby).
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {detail.evidence.map((ev, i) => (
                  <div
                    key={i}
                    style={{
                      fontSize: 12,
                      borderLeft: `3px solid ${ev.corroborating ? "var(--aegis-sem-healthy)" : "var(--aegis-sem-medium)"}`,
                      paddingLeft: 10,
                    }}
                  >
                    <div className="mono" style={{ color: "var(--aegis-ink-secondary)", fontSize: 10.5 }}>
                      [{ev.source}] {ev.timestamp ? fmtTime(ev.timestamp) : "no-ts"} • {ev.provenance}
                    </div>
                    <div style={{ color: "var(--aegis-ink-primary)", marginTop: 2 }}>{ev.description}</div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <span className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-brand-800)" }}>
                ROOT-CAUSE HYPOTHESES
              </span>
              <span className="status-badge" style={{ color: "var(--aegis-sem-medium)", backgroundColor: "var(--aegis-sem-medium-bg)", borderColor: "var(--aegis-sem-medium-border)" }}>
                UNCONFIRMED UNTIL VERIFIED
              </span>
            </div>
            {detail.hypotheses.length === 0 ? (
              <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>No hypotheses ranked yet.</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {detail.hypotheses.map((h) => {
                  const pct = Math.round(h.confidence * 100);
                  return (
                    <div
                      key={h.id}
                      style={{
                        padding: 8,
                        borderRadius: 8,
                        border: `1px solid ${h.eliminated ? "var(--aegis-border)" : "var(--aegis-brand-300)"}`,
                        backgroundColor: h.eliminated ? "var(--aegis-bg-subtle)" : "#FFFFFF",
                        fontSize: 12,
                      }}
                    >
                      <div className="mono" style={{ display: "flex", justifyContent: "space-between", fontWeight: 700 }}>
                        <span style={{ color: h.eliminated ? "var(--aegis-ink-muted)" : "var(--aegis-ink-primary)" }}>
                          {h.id}: {h.label}
                        </span>
                        <span style={{ color: h.eliminated ? "var(--aegis-ink-muted)" : "var(--aegis-sem-healthy)" }}>
                          {pct}% {h.eliminated ? "ELIMINATED" : h.provenance}
                        </span>
                      </div>
                      <div
                        style={{
                          height: 4,
                          borderRadius: 999,
                          backgroundColor: "var(--aegis-bg-subtle)",
                          marginTop: 6,
                          overflow: "hidden",
                        }}
                      >
                        <div
                          style={{
                            width: `${pct}%`,
                            height: "100%",
                            backgroundColor: h.eliminated ? "var(--aegis-ink-muted)" : "var(--aegis-brand-700)",
                          }}
                        />
                      </div>
                      {h.elimination_reason && (
                        <div className="mono" style={{ color: "var(--aegis-sem-critical)", fontSize: 10.5, marginTop: 4 }}>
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
          <div
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
            }}
          >
            <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-ink-primary)", marginBottom: 6 }}>
              REMEDIATION PROPOSAL &amp; SANDBOX VALIDATION
            </div>
            {detail.proposal ? (
              <div className="mono" style={{ fontSize: 11.5, color: "var(--aegis-ink-primary)", display: "flex", flexDirection: "column", gap: 4 }}>
                <div>Proposal ID: {detail.proposal.proposal_id}</div>
                <div>Action: {detail.proposal.action} on {detail.proposal.target} ({detail.proposal.change_id || "none"})</div>
                <div>Risk: {detail.proposal.risk.toUpperCase()} | Validation: {detail.validation?.status.toUpperCase() || "UNKNOWN"}</div>
                <div style={{ color: "var(--aegis-ink-secondary)" }}>Blast Radius: {detail.proposal.blast_radius}</div>
                {pendingApproval && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 8, paddingTop: 8, borderTop: "1px solid var(--aegis-border)" }}>
                    {actionError && (
                      <div role="alert" style={{ color: "var(--aegis-sem-critical)", fontSize: 11 }}>
                        {actionError}
                      </div>
                    )}
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <button
                        type="button"
                        className="btn btn-approve"
                        disabled={submittingApprovalId === pendingApproval.approval_id}
                        onClick={() => setConfirmDecision("approve")}
                        style={{ fontSize: 11, padding: "5px 10px" }}
                      >
                        {submittingApprovalId === pendingApproval.approval_id ? "Submitting..." : "Review & Approve"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-reject"
                        disabled={submittingApprovalId === pendingApproval.approval_id}
                        onClick={() => setConfirmDecision("reject")}
                        style={{ fontSize: 11, padding: "5px 10px" }}
                      >
                        Review & Reject
                      </button>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>No remediation proposal generated.</div>
            )}
          </div>

          <div
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
            }}
          >
            <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-ink-primary)", marginBottom: 6 }}>
              EXECUTION &amp; POST-FIX VERIFICATION
            </div>
            {detail.verification ? (
              <div className="mono" style={{ fontSize: 11.5, color: "var(--aegis-ink-primary)", display: "flex", flexDirection: "column", gap: 4 }}>
                <div
                  style={{
                    color: detail.verification.verdict === "recovered" ? "var(--aegis-sem-healthy)" : "var(--aegis-sem-critical)",
                    fontWeight: 700,
                  }}
                >
                  Verdict: {detail.verification.verdict.toUpperCase()} <span className="status-badge">SIMULATED</span>
                </div>
                <div>
                  Metric: {detail.verification.metric_checked} = {detail.verification.post_fix_value} (Threshold: {detail.verification.threshold})
                </div>
                <div style={{ color: "var(--aegis-ink-secondary)" }}>{detail.verification.details}</div>
              </div>
            ) : detail.execution ? (
              <div className="mono" style={{ fontSize: 11.5, color: "var(--aegis-ink-primary)" }}>
                Execution: {detail.execution.status} ({detail.execution.operation_id}) — awaiting verification
              </div>
            ) : (
              <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>No remediation executed or verified yet.</div>
            )}

            <div style={{ marginTop: 10, paddingTop: 10, borderTop: "1px solid var(--aegis-border)", display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                <span className="mono" style={{ fontSize: 10.5, color: "var(--aegis-ink-secondary)", fontWeight: 700 }}>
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
                    style={{ fontSize: 11, padding: "4px 10px" }}
                  >
                    {isReconcilingIncidentId === detail.id ? "Reconciling..." : "Reconcile Verification"}
                  </button>
                ) : (
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={isReconcilingIncidentId === detail.id}
                      onClick={async () => {
                        setConfirmingReconcile(false);
                        const res = await reconcileIncident(detail.id);
                        if (res) {
                          fireToast("success", `Reconciliation completed: ${res.reconciliation.outcome}`);
                        }
                      }}
                      style={{ fontSize: 11, padding: "4px 10px" }}
                    >
                      {isReconcilingIncidentId === detail.id ? "Reconciling..." : "Confirm Reconciliation"}
                    </button>
                    <button
                      type="button"
                      className="btn-ghost"
                      disabled={isReconcilingIncidentId === detail.id}
                      onClick={() => setConfirmingReconcile(false)}
                      style={{ fontSize: 11, padding: "4px 10px" }}
                    >
                      Cancel
                    </button>
                  </div>
                )}
              </div>

              {confirmingReconcile && (
                <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
                  Confirm reconciliation for {detail.id}? This checks post-fix verification state only and never bypasses approval gates.
                </div>
              )}

              {reconcileError && (
                <div
                  role="alert"
                  className="mono"
                  style={{
                    fontSize: 11,
                    color: "var(--aegis-sem-critical)",
                    backgroundColor: "var(--aegis-sem-critical-bg)",
                    border: "1px solid var(--aegis-sem-critical-border)",
                    borderRadius: 6,
                    padding: "6px 8px",
                  }}
                >
                  {reconcileError}
                </div>
              )}

              {reconcileResult && reconcileResult.incident?.id === detail.id && (
                <div
                  className="mono"
                  style={{
                    fontSize: 11,
                    color: "var(--aegis-ink-primary)",
                    backgroundColor: "var(--aegis-bg-subtle)",
                    border: "1px solid var(--aegis-border)",
                    borderRadius: 6,
                    padding: "8px 10px",
                    display: "flex",
                    flexDirection: "column",
                    gap: 3,
                  }}
                >
                  <div style={{ fontWeight: 700 }}>
                    Outcome: {reconcileResult.reconciliation.outcome}
                    {reconcileResult.idempotent_replay ? " (idempotent replay)" : ""}
                  </div>
                  <div style={{ color: "var(--aegis-ink-secondary)" }}>
                    Operator: {reconcileResult.reconciliation.operator} | Operation: {reconcileResult.reconciliation.operation_id || "none"}
                  </div>
                  <div style={{ color: "var(--aegis-ink-muted)" }}>
                    Reconciled: {fmtTime(reconcileResult.reconciliation.reconciled_at)} | History entries: {reconcileResult.history?.length ?? 0}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Full Report Text */}
        {detail.report_text && (
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
                FINAL INCIDENT REPORT (&lt; 2 MIN BRIEF)
              </span>
              <button
                type="button"
                className="btn-ghost"
                style={{ fontSize: 11, padding: "3px 8px" }}
                onClick={() => {
                  if (navigator.clipboard) {
                    void navigator.clipboard.writeText(detail.report_text || "").then(() => fireToast("info", "Incident report copied"));
                  }
                }}
              >
                Copy Report
              </button>
            </div>
            <pre
              className="mono"
              style={{
                backgroundColor: "var(--aegis-bg-subtle)",
                border: "1px solid var(--aegis-border)",
                padding: 12,
                borderRadius: 8,
                fontSize: 11.5,
                color: "var(--aegis-ink-primary)",
                maxHeight: 220,
                overflowY: "auto",
                whiteSpace: "pre-wrap",
                margin: 0,
              }}
            >
              {detail.report_text}
            </pre>
          </div>
        )}
      </div>

      {confirmDecision && pendingApproval && detail.proposal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="inv-confirm-title"
          style={{
            position: "fixed",
            inset: 0,
            backgroundColor: "rgba(18, 6, 12, 0.72)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: 16,
            zIndex: 1000,
          }}
        >
          <div
            className="panel"
            style={{
              maxWidth: 480,
              width: "100%",
              padding: 18,
              display: "flex",
              flexDirection: "column",
              gap: 10,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong id="inv-confirm-title" style={{ fontSize: 14 }}>
                {confirmDecision === "approve" ? "Confirm Simulated Remediation Approval" : "Confirm Remediation Rejection"}
              </strong>
              <span className="status-badge">SIMULATED EXECUTION</span>
            </div>
            <div className="mono" style={{ fontSize: 11.5, display: "flex", flexDirection: "column", gap: 4 }}>
              <div>Incident ID: {detail.id}</div>
              <div>Proposal: {detail.proposal.proposal_id}</div>
              <div>Action: {detail.proposal.action}</div>
              <div>Target Service: {detail.proposal.target}</div>
              <div>Environment: {pendingApproval.environment || "production"}</div>
              <div>Proposed Change: {detail.proposal.change_id || "none"}</div>
              <div>Blast Radius: {detail.proposal.blast_radius}</div>
            </div>
            <p style={{ fontSize: 12, color: "var(--aegis-ink-secondary)", margin: 0 }}>
              {confirmDecision === "approve"
                ? "Approving records your decision and authorizes the Gateway to request simulated execution from Actions MCP. Execution status will update only after backend confirmation."
                : "Rejecting closes this proposal without executing remediation and escalates the incident."}
            </p>
            <label className="mono" htmlFor="inv-confirm-reason" style={{ fontSize: 11 }}>
              Operator Rationale (optional)
            </label>
            <input
              id="inv-confirm-reason"
              type="text"
              value={decisionReason}
              onChange={(e) => setDecisionReason(e.target.value)}
              placeholder="Enter operator rationale"
              style={{ padding: "6px 8px", borderRadius: 6, border: "1px solid var(--aegis-border-strong)" }}
            />
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 4 }}>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={submittingApprovalId === pendingApproval.approval_id}
                onClick={() => setConfirmDecision(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className={confirmDecision === "approve" ? "btn btn-approve" : "btn btn-reject"}
                disabled={submittingApprovalId === pendingApproval.approval_id}
                onClick={async () => {
                  const ok = await submitApprovalDecision(
                    pendingApproval.approval_id,
                    confirmDecision,
                    decisionReason.trim() || `${confirmDecision === "approve" ? "Approved" : "Rejected"} from Investigation Workspace`,
                  );
                  if (ok) {
                    fireToast(
                      confirmDecision === "approve" ? "success" : "info",
                      confirmDecision === "approve" ? "Approval confirmed by backend" : "Rejection confirmed by backend",
                    );
                    setConfirmDecision(null);
                    setDecisionReason("");
                  }
                }}
              >
                {submittingApprovalId === pendingApproval.approval_id
                  ? "Submitting..."
                  : confirmDecision === "approve"
                    ? "Confirm Approve"
                    : "Confirm Reject"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
