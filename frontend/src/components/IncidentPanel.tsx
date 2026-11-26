import React from "react";
import { useAegisStore } from "../store/useAegisStore";

export const IncidentPanel: React.FC = () => {
  const incidents = useAegisStore((s) => s.incidents);
  const selectedId = useAegisStore((s) => s.selectedIncidentId);
  const selectIncident = useAegisStore((s) => s.selectIncident);
  const triggerIncident = useAegisStore((s) => s.triggerIncident);
  const triggeringScenario = useAegisStore((s) => s.triggeringScenario);

  return (
    <div className="panel" style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div className="panel-header">
        <span className="mono" style={{ fontSize: 12, fontWeight: 700 }}>
          INCIDENTS ({incidents.length})
        </span>
        <span className="mono" style={{ fontSize: 10, color: "#94a3b8" }}>
          Source-verified
        </span>
      </div>
      <div style={{ padding: 10, display: "flex", flexDirection: "column", gap: 6, flex: 1, maxHeight: 430, overflowY: "auto" }}>
        {incidents.length === 0 ? (
          <div style={{ color: "#64748b", fontSize: 12, padding: 8 }}>No incidents loaded from gateway.</div>
        ) : (
          incidents.map((inc) => {
            const isSel = inc.id === selectedId;
            const sevColor =
              inc.severity === "critical" ? "#ef4444" : inc.severity === "degraded" ? "#f59e0b" : "#64748b";
            return (
              <div
                key={inc.id}
                onClick={() => void selectIncident(inc.id)}
                style={{
                  padding: "8px 10px",
                  borderRadius: 4,
                  border: isSel ? "1px solid #2563eb" : "1px solid #263040",
                  backgroundColor: isSel ? "#162033" : "#0e121a",
                  cursor: "pointer",
                  display: "flex",
                  flexDirection: "column",
                  gap: 6,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                  <div className="mono" style={{ fontSize: 12, fontWeight: 700, color: "#f8fafc", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {inc.id} &bull; {inc.affected_services.join(", ")}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 5, flexShrink: 0 }}>
                    <span className="status-badge mono" style={{ color: sevColor, borderColor: sevColor }}>
                      {inc.severity}
                    </span>
                    <span className="status-badge mono" style={{ color: "#e2e8f0" }}>
                      {inc.status}
                    </span>
                  </div>
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                  <div className="mono" style={{ fontSize: 10, color: "#94a3b8", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {inc.source} &bull; {inc.phase.replace(/_/g, " ")}
                  </div>
                  {inc.scenario && (
                    <button
                      className="btn btn-primary"
                      style={{ padding: "3px 9px", fontSize: 11, flexShrink: 0 }}
                      disabled={triggeringScenario === inc.scenario}
                      onClick={(e) => {
                        e.stopPropagation();
                        void triggerIncident(inc.scenario);
                      }}
                    >
                      {triggeringScenario === inc.scenario ? "Running..." : "Trigger"}
                    </button>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};

