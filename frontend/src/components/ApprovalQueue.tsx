import React, { useCallback, useEffect, useRef, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import type { ApprovalRecord } from "../types/aegis";
import { EmptyState } from "./EmptyState";
import { fireToast } from "./Toast";
import { fmtTime } from "../utils/fmt";

interface PendingDialogState {
  approval: ApprovalRecord;
  decision: "approve" | "reject";
}

const FOCUSABLE_SELECTOR = [
  'button:not([disabled])',
  '[href]',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"]):not([disabled])',
].join(", ");

function getFocusableElements(container: HTMLElement | null): HTMLElement[] {
  if (!container) return [];
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
}

export const ApprovalQueue: React.FC = () => {
  const approvals = useAegisStore((s) => s.approvals);
  const submittingId = useAegisStore((s) => s.submittingApprovalId);
  const actionError = useAegisStore((s) => s.actionError);
  const clearActionError = useAegisStore((s) => s.clearActionError);
  const submitDecision = useAegisStore((s) => s.submitApprovalDecision);

  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [dialog, setDialog] = useState<PendingDialogState | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const backgroundRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);

  const pendingCount = approvals.filter((a) => a.status === "pending").length;
  const isDialogBusy = Boolean(dialog && submittingId === dialog.approval.approval_id);

  const openDialog = (
    approval: ApprovalRecord,
    decision: "approve" | "reject",
    triggerEl: HTMLElement | null,
  ) => {
    triggerRef.current = triggerEl ?? (document.activeElement as HTMLElement | null);
    setDialog({ approval, decision });
  };

  const closeDialog = useCallback(() => {
    if (isDialogBusy) return;
    setDialog(null);
  }, [isDialogBusy]);

  // Apply inert + aria-hidden to background content while modal is open
  useEffect(() => {
    const bg = backgroundRef.current;
    if (!bg) return;
    if (dialog) {
      bg.setAttribute("inert", "");
      bg.setAttribute("aria-hidden", "true");
    } else {
      bg.removeAttribute("inert");
      bg.removeAttribute("aria-hidden");
    }
  }, [dialog]);

  // Move focus into modal on open, restore focus to trigger on close
  useEffect(() => {
    if (dialog && !wasOpenRef.current) {
      wasOpenRef.current = true;
      const focusables = getFocusableElements(dialogRef.current);
      if (focusables.length > 0) {
        focusables[0].focus();
      } else {
        dialogRef.current?.focus();
      }
    } else if (!dialog && wasOpenRef.current) {
      wasOpenRef.current = false;
      const trigger = triggerRef.current;
      triggerRef.current = null;
      if (trigger && trigger.isConnected) {
        trigger.focus();
      }
    }
  }, [dialog]);

  // Trap Tab / Shift+Tab, handle Escape, and redirect any stray focus back into modal
  useEffect(() => {
    if (!dialog) return;

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (!isDialogBusy) {
          e.preventDefault();
          closeDialog();
        }
        return;
      }

      if (e.key === "Tab") {
        const focusables = getFocusableElements(dialogRef.current);
        if (focusables.length === 0) {
          e.preventDefault();
          dialogRef.current?.focus();
          return;
        }

        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        const inside = Boolean(active && dialogRef.current?.contains(active));

        if (!inside) {
          e.preventDefault();
          (e.shiftKey ? last : first).focus();
          return;
        }

        if (e.shiftKey && active === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && active === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    const onFocusIn = (e: FocusEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target || !dialogRef.current || dialogRef.current.contains(target)) {
        return;
      }
      const focusables = getFocusableElements(dialogRef.current);
      if (focusables.length > 0) {
        focusables[0].focus();
      } else {
        dialogRef.current.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("focusin", onFocusIn);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("focusin", onFocusIn);
    };
  }, [dialog, isDialogBusy, closeDialog]);

  const handleConfirm = async () => {
    if (!dialog) return;
    const { approval, decision } = dialog;
    if (submittingId === approval.approval_id) return;

    const fallbackReason =
      decision === "approve" ? "Approved by operator" : "Rejected by operator";
    const rationale = reasons[approval.approval_id]?.trim() || fallbackReason;

    await submitDecision(approval.approval_id, decision, rationale);
    const latestError = useAegisStore.getState().actionError;
    setDialog(null);
    if (latestError) {
      fireToast("error", `${decision === "approve" ? "Approval" : "Rejection"} failed: ${latestError}`);
    } else {
      fireToast(
        decision === "approve" ? "success" : "info",
        `${decision === "approve" ? "Approved" : "Rejected"}: ${approval.approval_id}`,
      );
    }
  };

  return (
    <div className="panel" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <div ref={backgroundRef} style={{ display: "flex", flexDirection: "column", flex: 1 }}>
        <div className="panel-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span className="panel-title">Human Approval Center</span>
            <span
              className="status-badge"
              style={{
                color: pendingCount > 0 ? "var(--aegis-sem-medium)" : "var(--aegis-ink-secondary)",
                backgroundColor: pendingCount > 0 ? "var(--aegis-sem-medium-bg)" : "var(--aegis-bg-subtle)",
                borderColor: pendingCount > 0 ? "var(--aegis-sem-medium-border)" : "var(--aegis-border)",
              }}
            >
              {pendingCount} PENDING
            </span>
          </div>
          <span className="mono" style={{ fontSize: 10.5, color: "var(--aegis-ink-secondary)" }}>
            Server-enforced • Zero browser token generation
          </span>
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
              borderRadius: 8,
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

        <div style={{ padding: 14, display: "flex", flexDirection: "column", gap: 12 }}>
          {approvals.length === 0 ? (
            <EmptyState
              icon="check"
              headline="No pending approvals"
              sub="All remediation requests have been reviewed. The system is clear."
            />
          ) : (
            approvals.map((apr) => {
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
                    backgroundColor: isPending ? "var(--aegis-bg-canvas)" : "#FFFFFF",
                    border: `1px solid ${isPending ? "var(--aegis-sem-medium-border)" : "var(--aegis-border)"}`,
                    borderRadius: 10,
                    padding: 14,
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                    <div className="mono" style={{ fontSize: 12.5, fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
                      {apr.approval_id} &bull; {apr.incident_id} &bull; {apr.proposal_id}
                    </div>
                    <div style={{ display: "flex", gap: 6 }}>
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

                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
                      gap: 8,
                      backgroundColor: "var(--aegis-bg-subtle)",
                      padding: "8px 10px",
                      borderRadius: 8,
                      fontSize: 11.5,
                    }}
                    className="mono"
                  >
                    <div>
                      <span style={{ color: "var(--aegis-ink-muted)" }}>ACTION: </span>
                      <strong>{apr.action}</strong>
                    </div>
                    <div>
                      <span style={{ color: "var(--aegis-ink-muted)" }}>TARGET: </span>
                      <strong>{apr.target}</strong>
                    </div>
                    <div>
                      <span style={{ color: "var(--aegis-ink-muted)" }}>RISK: </span>
                      <strong>{apr.risk.toUpperCase()}</strong>
                    </div>
                  </div>

                  <div className="mono" style={{ fontSize: 11.5, color: "var(--aegis-ink-secondary)" }}>
                    Blast Radius: {apr.blast_radius.join(" — ")}
                  </div>

                  {apr.evidence_summary && apr.evidence_summary.length > 0 && (
                    <div
                      className="mono"
                      style={{
                        fontSize: 11,
                        color: "var(--aegis-ink-secondary)",
                        borderTop: "1px solid var(--aegis-border)",
                        paddingTop: 8,
                      }}
                    >
                      Evidence: {apr.evidence_summary.join(" | ")}
                    </div>
                  )}

                  {isPending ? (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", marginTop: 2 }}>
                      <input
                        type="text"
                        aria-label={`Operator rationale for ${apr.approval_id}`}
                        placeholder="Operator rationale (optional)"
                        value={reasons[apr.approval_id] || ""}
                        onChange={(e) => setReasons({ ...reasons, [apr.approval_id]: e.target.value })}
                        disabled={isBusy}
                        style={{
                          flex: 1,
                          minWidth: 180,
                          backgroundColor: "#FFFFFF",
                          border: "1px solid var(--aegis-border-strong)",
                          color: "var(--aegis-ink-primary)",
                          padding: "7px 10px",
                          borderRadius: 8,
                          fontSize: 12.5,
                        }}
                      />
                      <button
                        type="button"
                        className="btn btn-approve"
                        disabled={isBusy}
                        onClick={(e) => openDialog(apr, "approve", e.currentTarget)}
                      >
                        {isBusy ? "Submitting..." : "Approve"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-reject"
                        disabled={isBusy}
                        onClick={(e) => openDialog(apr, "reject", e.currentTarget)}
                      >
                        Reject
                      </button>
                    </div>
                  ) : (
                    <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
                      Decided by {apr.decided_by || "operator"} ({apr.decision_reason || "no reason"}) at {fmtTime(apr.decided_at)}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Accessible Confirmation Dialog */}
      {dialog && (
        <div
          className="aegis-modal-backdrop"
          data-testid="approval-modal-backdrop"
          onClick={closeDialog}
        >
          <div
            ref={dialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="approval-dialog-title"
            aria-describedby="approval-dialog-desc"
            tabIndex={-1}
            className="aegis-modal"
            onClick={(e) => e.stopPropagation()}
          >
            <div
              className="panel-header"
              style={{
                backgroundColor:
                  dialog.decision === "approve" ? "var(--aegis-sem-healthy-bg)" : "var(--aegis-sem-critical-bg)",
                borderBottom: `1px solid ${
                  dialog.decision === "approve"
                    ? "var(--aegis-sem-healthy-border)"
                    : "var(--aegis-sem-critical-border)"
                }`,
              }}
            >
              <span
                id="approval-dialog-title"
                className="panel-title"
                style={{
                  color:
                    dialog.decision === "approve" ? "var(--aegis-sem-healthy)" : "var(--aegis-sem-critical)",
                }}
              >
                {dialog.decision === "approve"
                  ? "Confirm Remediation Approval"
                  : "Confirm Remediation Rejection"}
              </span>
              <span className="status-badge">
                {dialog.approval.execution_mode === "simulated"
                  ? "SIMULATED EXECUTION"
                  : dialog.approval.execution_mode}
              </span>
            </div>

            <div style={{ padding: 18, display: "flex", flexDirection: "column", gap: 12 }}>
              <p id="approval-dialog-desc" style={{ margin: 0, fontSize: 13, color: "var(--aegis-ink-primary)" }}>
                {dialog.decision === "approve"
                  ? "You are about to authorize the server to execute this remediation proposal. Backend HMAC validation remains enforced."
                  : "You are about to reject this remediation proposal. No remediation will be executed."}
              </p>

              <div
                className="mono"
                style={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  gap: 10,
                  backgroundColor: "var(--aegis-bg-subtle)",
                  border: "1px solid var(--aegis-border)",
                  borderRadius: 8,
                  padding: 12,
                  fontSize: 12,
                }}
              >
                <div>
                  <span style={{ color: "var(--aegis-ink-muted)" }}>INCIDENT ID: </span>
                  <strong>{dialog.approval.incident_id}</strong>
                </div>
                <div>
                  <span style={{ color: "var(--aegis-ink-muted)" }}>PROPOSED REMEDIATION: </span>
                  <strong>{dialog.approval.action}</strong>
                </div>
                <div>
                  <span style={{ color: "var(--aegis-ink-muted)" }}>TARGET SERVICE: </span>
                  <strong>{dialog.approval.target}</strong>
                </div>
                <div>
                  <span style={{ color: "var(--aegis-ink-muted)" }}>RISK LEVEL: </span>
                  <strong>{dialog.approval.risk.toUpperCase()}</strong>
                </div>
                <div style={{ gridColumn: "1 / -1" }}>
                  <span style={{ color: "var(--aegis-ink-muted)" }}>IMPACT / BLAST RADIUS: </span>
                  <strong>{dialog.approval.blast_radius.join(" — ") || "Not specified"}</strong>
                </div>
                <div style={{ gridColumn: "1 / -1" }}>
                  <span style={{ color: "var(--aegis-ink-muted)" }}>RATIONALE: </span>
                  <span>
                    {reasons[dialog.approval.approval_id]?.trim() ||
                      (dialog.decision === "approve" ? "Approved by operator" : "Rejected by operator")}
                  </span>
                </div>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 4 }}>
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
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
