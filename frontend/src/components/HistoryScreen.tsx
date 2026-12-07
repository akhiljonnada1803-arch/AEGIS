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
        <div className="cb-scroll max-h-[540px] overflow-y-auto">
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
                className="cb-row flex flex-col gap-1 border-b border-[var(--cb-line)] p-3.5 text-[12.5px] last:border-b-0"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="mono font-bold text-[var(--cb-text)]">
                    {ep.incident_id || "unknown"}
                  </span>
                  <span className="mono cb-muted text-[11px]">
                    {ep.service || "unknown service"} | {ep.outcome ?? "unknown"}
                  </span>
                </div>
                <div className="text-[var(--cb-text)]">
                  {ep.top_cause ?? "No root cause recorded"}
                </div>
                <div className="mono cb-faint text-[11px]">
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
        <div className="cb-scroll max-h-[540px] overflow-y-auto">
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
                  className="cb-row flex flex-col gap-1 border-b border-[var(--cb-line)] p-3.5 text-[12.5px] last:border-b-0"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="mono font-bold text-[var(--cb-text)]">
                      {action} ({target})
                    </span>
                    <div className="flex items-center gap-1.5">
                      <span className="status-badge">
                        {execMode.includes("SIMUL") ? `SIMULATED (${execMode})` : execMode}
                      </span>
                      <span className="status-badge">{status}</span>
                    </div>
                  </div>
                  <div className="mono cb-muted text-[11px]">
                    incident: {incId} | proposal: {propId} | change: {changeId}
                  </div>
                  {recordedAt && (
                    <div className="mono cb-faint text-[10.5px]">{fmtTime(recordedAt)}</div>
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
