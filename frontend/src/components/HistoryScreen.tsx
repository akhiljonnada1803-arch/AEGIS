import React from "react";
import { useAegisStore } from "../store/useAegisStore";
import { EmptyState } from "./EmptyState";
import { fmtTime } from "../utils/fmt";

export const HistoryScreen: React.FC = () => {
  const memoryEpisodes = useAegisStore((s) => s.memoryEpisodes);
  const ledgerRecords = useAegisStore((s) => s.ledgerRecords);

  return (
    <div className="grid-2col-equal">
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Incident Memory Episodes</span>
          <span className="status-badge">{memoryEpisodes.length} records</span>
        </div>
        <div style={{ maxHeight: 540, overflowY: "auto" }}>
          {memoryEpisodes.length === 0 ? (
            <EmptyState
              icon="inbox"
              headline="No memory episodes recorded"
              sub="Resolved incidents and their root-cause learnings will appear here."
            />
          ) : (
            memoryEpisodes.map((ep, idx) => (
              <div
                key={`${ep.incident_id ?? idx}`}
                style={{
                  padding: 14,
                  borderBottom: "1px solid var(--aegis-border)",
                  fontSize: 12.5,
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span className="mono" style={{ fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
                    {ep.incident_id || "unknown"}
                  </span>
                  <span className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
                    {ep.service || "unknown service"} | {ep.outcome ?? "unknown"}
                  </span>
                </div>
                <div style={{ color: "var(--aegis-ink-primary)" }}>
                  {ep.top_cause ?? "No root cause recorded"}
                </div>
                <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-muted)" }}>
                  fix: {ep.fix_applied ?? "none"}
                </div>
              </div>
            ))
          )}
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Remediation Execution Ledger</span>
          <span className="status-badge">{ledgerRecords.length} entries</span>
        </div>
        <div style={{ maxHeight: 540, overflowY: "auto" }}>
          {ledgerRecords.length === 0 ? (
            <EmptyState
              icon="shield"
              headline="No execution ledger entries"
              sub="Approved and executed remediations are recorded here with audit provenance."
            />
          ) : (
            ledgerRecords.map((rec, idx) => {
              const action = String(rec.action ?? "unknown");
              const target = String(rec.target_service ?? rec.target ?? "unknown");
              const status = String(rec.status ?? "unknown");
              const incId = String(rec.incident_id ?? "unknown");
              const propId = String(rec.proposal_id ?? "unknown");
              const changeId = String(rec.change_id ?? "unknown");
              const execMode = String(rec.execution_mode ?? rec.mode ?? "SIMULATION").toUpperCase();
              const recordedAt = rec.recorded_at ? String(rec.recorded_at) : null;
              return (
                <div
                  key={`${changeId}-${idx}`}
                  style={{
                    padding: 14,
                    borderBottom: "1px solid var(--aegis-border)",
                    fontSize: 12.5,
                    display: "flex",
                    flexDirection: "column",
                    gap: 4,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <span className="mono" style={{ fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
                      {action} ({target})
                    </span>
                    <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                      <span className="status-badge">SIMULATED ({execMode})</span>
                      <span className="status-badge">{status}</span>
                    </div>
                  </div>
                  <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
                    incident: {incId} | proposal: {propId} | change: {changeId}
                  </div>
                  {recordedAt && (
                    <div className="mono" style={{ fontSize: 10.5, color: "var(--aegis-ink-muted)" }}>
                      {fmtTime(recordedAt)}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
};
