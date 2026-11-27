import React, { useState } from "react";
import { useAegisStore } from "../store/useAegisStore";

export const ApprovalQueue: React.FC = () => {
  const approvals = useAegisStore((s) => s.approvals);
  const submittingId = useAegisStore((s) => s.submittingApprovalId);
  const actionError = useAegisStore((s) => s.actionError);
  const clearActionError = useAegisStore((s) => s.clearActionError);
  const submitDecision = useAegisStore((s) => s.submitApprovalDecision);

  const [reasons, setReasons] = useState<Record<string, string>>({});

  return (
    <div className="panel" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <div className="panel-header">
        <span className="mono" style={{ fontSize: 12, fontWeight: 700, color: "#fbbf24" }}>
          HUMAN APPROVAL QUEUE ({approvals.filter((a) => a.status === "pending").length} PENDING)
        </span>
        <span className="mono" style={{ fontSize: 10, color: "#94a3b8" }}>
          Server-enforced • Zero browser token generation
        </span>
      </div>

      {actionError && (
        <div
          className="mono"
          style={{
            margin: 10,
            padding: 8,
            backgroundColor: "#1f0e10",
            border: "1px solid #ef4444",
            color: "#fca5a5",
            fontSize: 11,
            display: "flex",
            justifyContent: "space-between",
          }}
        >
          <span>CONFLICT / ERROR: {actionError}</span>
          <button className="btn" onClick={clearActionError}>
            Dismiss
          </button>
        </div>
      )}

      <div style={{ padding: 10, display: "flex", flexDirection: "column", gap: 10 }}>
        {approvals.length === 0 ? (
          <div style={{ color: "#64748b", fontSize: 12, padding: 8 }}>
            No pending or historical approvals in current gateway session.
          </div>
        ) : (
          approvals.map((apr) => {
            const isPending = apr.status === "pending";
            const isBusy = submittingId === apr.approval_id;
            const statusColor =
              apr.status === "approved" ? "#10b981" : apr.status === "rejected" ? "#ef4444" : "#f59e0b";

            return (
              <div
                key={apr.approval_id}
                style={{
                  backgroundColor: "#0a0d12",
                  border: `1px solid ${isPending ? "#f59e0b" : "#263040"}`,
                  borderRadius: 4,
                  padding: 12,
                  display: "flex",
                  flexDirection: "column",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div className="mono" style={{ fontSize: 12, fontWeight: 800, color: "#f8fafc" }}>
                    {apr.approval_id} &bull; {apr.incident_id} &bull; {apr.proposal_id}
                  </div>
                  <div style={{ display: "flex", gap: 6 }}>
                    <span className="status-badge mono" style={{ color: "#fbbf24", borderColor: "#f59e0b" }}>
                      {apr.execution_mode === "simulated" ? "SIMULATED EXECUTION" : apr.execution_mode}
                    </span>
                    <span className="status-badge mono" style={{ color: statusColor, borderColor: statusColor }}>
                      {apr.status}
                    </span>
                  </div>
                </div>

                <div className="mono" style={{ fontSize: 11, color: "#cbd5e1" }}>
                  Action: <strong>{apr.action}</strong> | Target: <strong>{apr.target}</strong> | Risk: {apr.risk.toUpperCase()}
                </div>
                <div className="mono" style={{ fontSize: 11, color: "#94a3b8" }}>
                  Blast Radius: {apr.blast_radius.join(" — ")}
                </div>

                {apr.evidence_summary && apr.evidence_summary.length > 0 && (
                  <div className="mono" style={{ fontSize: 10, color: "#94a3b8", borderTop: "1px solid #1e293b", paddingTop: 6 }}>
                    Evidence: {apr.evidence_summary.join(" | ")}
                  </div>
                )}

                {isPending ? (
                  <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 4 }}>
                    <input
                      type="text"
                      placeholder="Operator rationale (optional)"
                      value={reasons[apr.approval_id] || ""}
                      onChange={(e) => setReasons({ ...reasons, [apr.approval_id]: e.target.value })}
                      style={{
                        flex: 1,
                        backgroundColor: "#11161f",
                        border: "1px solid #334155",
                        color: "#f8fafc",
                        padding: "6px 8px",
                        borderRadius: 4,
                        fontSize: 12,
                      }}
                    />
                    <button
                      className="btn btn-approve"
                      disabled={isBusy}
                      onClick={() =>
                        void submitDecision(apr.approval_id, "approve", reasons[apr.approval_id] || "Approved by operator")
                      }
                    >
                      {isBusy ? "Submitting..." : "Approve"}
                    </button>
                    <button
                      className="btn btn-reject"
                      disabled={isBusy}
                      onClick={() =>
                        void submitDecision(apr.approval_id, "reject", reasons[apr.approval_id] || "Rejected by operator")
                      }
                    >
                      Reject
                    </button>
                  </div>
                ) : (
                  <div className="mono" style={{ fontSize: 11, color: "#94a3b8" }}>
                    Decided by {apr.decided_by || "operator"} ({apr.decision_reason || "no reason"}) at {apr.decided_at}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};

