import React from "react";
import { useAegisStore } from "../store/useAegisStore";
import type { IncidentDetail } from "../types/aegis";
import { ConfirmModal } from "./ConfirmModal";

export interface TriggerNoticeState {
  scenario: string;
  ok: boolean;
  detail: IncidentDetail | null;
  error: string | null;
}

interface TriggerNoticeModalProps {
  notice: TriggerNoticeState | null;
  onClose: () => void;
  onInspect?: () => void;
}

export const TriggerNoticeModal: React.FC<TriggerNoticeModalProps> = ({
  notice,
  onClose,
  onInspect,
}) => {
  const setActiveNav = useAegisStore((s) => s.setActiveNav);

  const detail = notice?.detail ?? null;
  const service = detail?.metadata.service || notice?.scenario || "Service";

  return (
    <ConfirmModal
      open={Boolean(notice)}
      onClose={onClose}
      titleId="trigger-notice-title"
      descId="trigger-notice-desc"
      tone="reject"
      backdropTestId="trigger-notice-backdrop"
      title={notice?.ok ? `${service} — Not Functioning` : "Trigger Failed — Not Functioning"}
      badgeText={
        notice?.ok
          ? `${(detail?.severity || "alert").toUpperCase()} • ${
              detail?.execution_mode === "simulated" ? "SIMULATED" : "LIVE"
            }`
          : "ERROR"
      }
    >
      {notice && (
        <>
          <p id="trigger-notice-desc" className="m-0 text-xs font-medium text-[var(--cb-text)]">
            {notice.ok
              ? "This part is not functioning properly. Below is the detected reason — waiting for your response."
              : "This part is not functioning right now. Below is the failure reason — waiting for your response."}
          </p>

          <div className="mono cb-well flex flex-col gap-1.5 rounded-[14px] border border-[var(--cb-line)] p-3 text-[11.5px] text-[var(--cb-text)]">
            {notice.ok && detail ? (
              <>
                <div>
                  <strong>Incident:</strong> {detail.id}
                </div>
                <div>
                  <strong>Service:</strong> {detail.metadata.service}
                </div>
                <div>
                  <strong>Reason:</strong> {detail.metadata.description}
                </div>
                {detail.metadata.metric && (
                  <div>
                    <strong>Telemetry:</strong> {detail.metadata.metric} = {detail.metadata.value}{" "}
                    (threshold: {detail.metadata.threshold})
                  </div>
                )}
                <div>
                  <strong>Status:</strong> {detail.status.replace(/_/g, " ").toUpperCase()} — waiting for your response
                </div>
              </>
            ) : (
              <>
                <div>
                  <strong>Scenario:</strong> {notice.scenario}
                </div>
                <div>
                  <strong>Reason:</strong> {notice.error || "Unable to trigger incident."}
                </div>
              </>
            )}
          </div>

          <div className="mt-1 flex justify-end gap-2">
            <button type="button" className="btn" onClick={onClose}>
              Dismiss
            </button>
            {notice.ok && (
              <button
                type="button"
                className="btn btn-approve"
                onClick={() => {
                  onClose();
                  if (onInspect) {
                    onInspect();
                  } else {
                    setActiveNav("investigation");
                  }
                }}
              >
                Inspect &amp; Respond
              </button>
            )}
          </div>
        </>
      )}
    </ConfirmModal>
  );
};
