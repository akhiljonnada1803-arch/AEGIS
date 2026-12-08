import React, { useCallback, useRef, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import type { ApprovalRecord } from "../types/aegis";
import { ConfirmModal } from "./ConfirmModal";
import { EmptyState } from "./EmptyState";
import { fireToast } from "./Toast";
import { fmtTime } from "../utils/fmt";

interface PendingDialogState {
  approval: ApprovalRecord;
  decision: "approve" | "reject";
}

export const ApprovalQueue: React.FC = () => {
  const approvals = useAegisStore((s) => s.approvals);
  const submittingId = useAegisStore((s) => s.submittingApprovalId);
  const actionError = useAegisStore((s) => s.actionError);
  const clearActionError = useAegisStore((s) => s.clearActionError);
  const submitDecision = useAegisStore((s) => s.submitApprovalDecision);

  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [dialog, setDialog] = useState<PendingDialogState | null>(null);
  const [filterMode, setFilterMode] = useState<"all" | "pending">("all");
  const backgroundRef = useRef<HTMLDivElement | null>(null);

  const pendingCount = approvals.filter((a) => a.status === "pending").length;
  const visibleApprovals =
    filterMode === "pending" ? approvals.filter((a) => a.status === "pending") : approvals;
  const isDialogBusy = Boolean(dialog && submittingId === dialog.approval.approval_id);

  const closeDialog = useCallback(() => {
    if (isDialogBusy) return;
    setDialog(null);
  }, [isDialogBusy]);

  const handleConfirm = async () => {
    if (!dialog) return;
    const { approval, decision } = dialog;
    if (submittingId === approval.approval_id) return;

    const fallbackReason =
      decision === "approve" ? "Approved by operator" : "Rejected by operator";
    const rationale = reasons[approval.approval_id]?.trim() || fallbackReason;

    const ok = await submitDecision(approval.approval_id, decision, rationale);
    const latestError = useAegisStore.getState().actionError;
    if (ok) {
      setDialog(null);
      setReasons((prev) => {
        const next = { ...prev };
        delete next[approval.approval_id];
        return next;
      });
      fireToast(
        decision === "approve" ? "success" : "info",
        `${decision === "approve" ? "Approved" : "Rejected"}: ${approval.approval_id}`,
      );
    } else {
      fireToast(
        "error",
        `${decision === "approve" ? "Approval" : "Rejection"} failed: ${latestError || "Request failed"}`,
      );
    }
  };

  return (
    <div className="panel" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <div ref={backgroundRef} style={{ display: "flex", flexDirection: "column", flex: 1 }}>
        <div className="panel-header flex-wrap gap-2">
          <div className="flex items-center gap-2">
            <span className="panel-title">Human Approval Center</span>
            <span
              className="status-badge"
              style={{
                color: pendingCount > 0 ? "var(--aegis-sem-medium)" : "var(--cb-muted)",
                backgroundColor: pendingCount > 0 ? "var(--aegis-sem-medium-bg)" : "var(--cb-well)",
                borderColor: pendingCount > 0 ? "var(--aegis-sem-medium-border)" : "var(--cb-line)",
              }}
            >
              {pendingCount} PENDING
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="cb-well inline-flex gap-1 rounded-full p-0.5">
              <button
                type="button"
                aria-pressed={filterMode === "all"}
                onClick={() => setFilterMode("all")}
                className={`btn-toggle ${filterMode === "all" ? "btn-toggle--active" : ""}`}
                style={{ fontSize: 11, padding: "3px 10px" }}
              >
                All ({approvals.length})
              </button>
              <button
                type="button"
                aria-pressed={filterMode === "pending"}
                onClick={() => setFilterMode("pending")}
                className={`btn-toggle ${filterMode === "pending" ? "btn-toggle--active" : ""}`}
                style={{ fontSize: 11, padding: "3px 10px" }}
              >
                Pending ({pendingCount})
              </button>
            </div>
            <span className="mono cb-faint hidden sm:inline" style={{ fontSize: 11 }}>
              Server-enforced &bull; Zero browser token generation
            </span>
          </div>
        </div>

        {actionError && (
          <div
            role="alert"
            className="mono"
            style={{
              margin: 12,
              padding: "10px 12px",
              backgroundColor: "var(--aegis-sem-critical-bg)",
              border: "1px solid var(--aegis-sem-critical-border)",
              borderRadius: 12,
              color: "var(--aegis-sem-critical)",
              fontSize: 11.5,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 10,
            }}
          >
            <span>CONFLICT / ERROR: {actionError}</span>
            <button type="button" className="btn" onClick={clearActionError}>
              Dismiss
            </button>
          </div>
        )}

        <div className="cb-scroll flex max-h-[600px] flex-1 flex-col gap-3 overflow-y-auto p-3.5">
          {visibleApprovals.length === 0 ? (
            <EmptyState
              icon="check"
              headline="No pending approvals"
              sub={
                filterMode === "pending" && approvals.length > 0
                  ? "No pending approvals right now. Switch to All to review past decisions."
                  : "All remediation requests have been reviewed. The system is clear."
              }
            />
          ) : (
            visibleApprovals.map((apr) => {
              const isPending = apr.status === "pending";
              const isBusy = submittingId === apr.approval_id;
              const statusColor =
                apr.status === "approved"
                  ? "var(--aegis-sem-healthy)"
                  : apr.status === "rejected"
                  ? "var(--aegis-sem-critical)"
                  : "var(--aegis-sem-medium)";
              const statusBg =
                apr.status === "approved"
                  ? "var(--aegis-sem-healthy-bg)"
                  : apr.status === "rejected"
                  ? "var(--aegis-sem-critical-bg)"
                  : "var(--aegis-sem-medium-bg)";

              return (
                <div
                  key={apr.approval_id}
                  style={{
                    backgroundColor: isPending ? "var(--cb-glass-3)" : "var(--cb-surface-2)",
                    border: `1px solid ${isPending ? "var(--aegis-sem-medium-border)" : "var(--cb-line)"}`,
                    borderRadius: 16,
                    padding: 14,
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                  }}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="mono truncate text-[12.5px] font-bold text-[var(--cb-text)]">
                        {apr.action} &rarr; {apr.target}
                      </div>
                      <div className="mono cb-muted truncate text-[10.5px]">
                        {apr.approval_id} &bull; {apr.incident_id} &bull; {apr.proposal_id}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <span
                        className="status-badge"
                        style={{
                          color: "var(--aegis-sem-medium)",
                          borderColor: "var(--aegis-sem-medium-border)",
                          backgroundColor: "var(--aegis-sem-medium-bg)",
                        }}
                      >
                        {apr.execution_mode === "simulated" ? "SIMULATED EXECUTION" : apr.execution_mode}
                      </span>
                      <span
                        className="status-badge"
                        style={{ color: statusColor, borderColor: statusColor, backgroundColor: statusBg }}
                      >
                        {apr.status}
                      </span>
                    </div>
                  </div>

                  <div className="mono cb-well grid grid-cols-1 gap-2 rounded-[12px] p-2.5 text-[11.5px] sm:grid-cols-3">
                    <div>
                      <span className="cb-faint">ACTION: </span>
                      <strong>{apr.action}</strong>
                    </div>
                    <div>
                      <span className="cb-faint">TARGET: </span>
                      <strong>{apr.target}</strong>
                    </div>
                    <div>
                      <span className="cb-faint">RISK: </span>
                      <strong>{apr.risk.toUpperCase()}</strong>
                    </div>
                  </div>

                  <div className="mono cb-muted text-[11.5px]">
                    Blast Radius: {apr.blast_radius.join(" — ")}
                  </div>

                  {apr.evidence_summary && apr.evidence_summary.length > 0 && (
                    <div className="mono cb-muted border-t border-[var(--cb-line)] pt-2 text-[11px]">
                      Evidence: {apr.evidence_summary.join(" | ")}
                    </div>
                  )}

                  {isPending ? (
                    <div className="mt-1 flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        aria-label={`Operator rationale for ${apr.approval_id}`}
                        placeholder="Operator rationale (optional)"
                        value={reasons[apr.approval_id] || ""}
                        onChange={(e) => setReasons({ ...reasons, [apr.approval_id]: e.target.value })}
                        disabled={isBusy}
                        className="cb-input min-w-[180px] flex-1 text-[12.5px]"
                      />
                      <button
                        type="button"
                        className="btn btn-approve"
                        disabled={isBusy}
                        onClick={() => setDialog({ approval: apr, decision: "approve" })}
                      >
                        {isBusy ? "Submitting..." : "Approve"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-reject"
                        disabled={isBusy}
                        onClick={() => setDialog({ approval: apr, decision: "reject" })}
                      >
                        Reject
                      </button>
                    </div>
                  ) : (
                    <div className="mono cb-muted text-[11px]">
                      Decided by {apr.decided_by || "operator"} ({apr.decision_reason || "no reason"}) at{" "}
                      {fmtTime(apr.decided_at)}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>

      <ConfirmModal
        open={Boolean(dialog)}
        busy={isDialogBusy}
        onClose={closeDialog}
        titleId="approval-dialog-title"
        descId="approval-dialog-desc"
        tone={dialog?.decision === "approve" ? "approve" : "reject"}
        backdropTestId="approval-modal-backdrop"
        backgroundRef={backgroundRef}
        title={
          dialog?.decision === "approve"
            ? "Confirm Remediation Approval"
            : "Confirm Remediation Rejection"
        }
        badgeText={
          dialog?.approval.execution_mode === "simulated"
            ? "SIMULATED EXECUTION"
            : dialog?.approval.execution_mode
        }
      >
        {dialog && (
          <>
            <p id="approval-dialog-desc" className="m-0 text-[13px] text-[var(--cb-text)]">
              {dialog.decision === "approve"
                ? "You are about to authorize the server to execute this remediation proposal. Backend HMAC validation remains enforced."
                : "You are about to reject this remediation proposal. No remediation will be executed."}
            </p>

            <div className="mono cb-well grid grid-cols-1 gap-2.5 rounded-[14px] border border-[var(--cb-line)] p-3 text-xs sm:grid-cols-2">
              <div>
                <span className="cb-faint">INCIDENT ID: </span>
                <strong>{dialog.approval.incident_id}</strong>
              </div>
              <div>
                <span className="cb-faint">PROPOSED REMEDIATION: </span>
                <strong>{dialog.approval.action}</strong>
              </div>
              <div>
                <span className="cb-faint">TARGET SERVICE: </span>
                <strong>{dialog.approval.target}</strong>
              </div>
              <div>
                <span className="cb-faint">RISK LEVEL: </span>
                <strong>{dialog.approval.risk.toUpperCase()}</strong>
              </div>
              <div className="sm:col-span-2">
                <span className="cb-faint">IMPACT / BLAST RADIUS: </span>
                <strong>{dialog.approval.blast_radius.join(" — ") || "Not specified"}</strong>
              </div>
              <div className="sm:col-span-2">
                <span className="cb-faint">RATIONALE: </span>
                <span>
                  {reasons[dialog.approval.approval_id]?.trim() ||
                    (dialog.decision === "approve" ? "Approved by operator" : "Rejected by operator")}
                </span>
              </div>
            </div>

            <div className="mt-1 flex justify-end gap-2">
              <button
                type="button"
                className="btn"
                disabled={isDialogBusy}
                onClick={closeDialog}
              >
                Cancel
              </button>
              <button
                type="button"
                className={`btn ${dialog.decision === "approve" ? "btn-approve" : "btn-reject"}`}
                disabled={isDialogBusy}
                onClick={() => void handleConfirm()}
              >
                {isDialogBusy
                  ? "Submitting..."
                  : dialog.decision === "approve"
                  ? "Confirm Approval"
                  : "Confirm Rejection"}
              </button>
            </div>
          </>
        )}
      </ConfirmModal>
    </div>
  );
};
