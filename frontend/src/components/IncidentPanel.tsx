import React, { useMemo, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import { EmptyState } from "./EmptyState";
import { fireToast } from "./Toast";

export const IncidentPanel: React.FC = () => {
  const incidents = useAegisStore((s) => s.incidents);
  const selectedId = useAegisStore((s) => s.selectedIncidentId);
  const selectIncident = useAegisStore((s) => s.selectIncident);
  const triggerIncident = useAegisStore((s) => s.triggerIncident);
  const triggeringScenario = useAegisStore((s) => s.triggeringScenario);

  const [query, setQuery] = useState("");
  const [severityFilter, setSeverityFilter] = useState("all");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return incidents.filter((inc) => {
      if (severityFilter !== "all" && inc.severity !== severityFilter) return false;
      if (!q) return true;
      return (
        inc.id.toLowerCase().includes(q) ||
        inc.affected_services.join(" ").toLowerCase().includes(q) ||
        (inc.scenario || "").toLowerCase().includes(q) ||
        inc.status.toLowerCase().includes(q)
      );
    });
  }, [incidents, query, severityFilter]);

  return (
    <div className="panel" style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div className="panel-header" style={{ flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span className="panel-title">Incident Registry</span>
          <span className="status-badge">{filtered.length} / {incidents.length}</span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <input
            type="search"
            aria-label="Filter incidents"
            placeholder="Search ID or service..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border-strong)",
              borderRadius: 6,
              padding: "4px 8px",
              fontSize: 11.5,
              color: "var(--aegis-ink-primary)",
              width: 140,
            }}
          />
          <select
            aria-label="Filter by severity"
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border-strong)",
              borderRadius: 6,
              padding: "4px 8px",
              fontSize: 11.5,
              color: "var(--aegis-ink-primary)",
            }}
          >
            <option value="all">All Severities</option>
            <option value="critical">Critical</option>
            <option value="degraded">Degraded</option>
          </select>
        </div>
      </div>

      <div style={{ padding: 12, display: "flex", flexDirection: "column", gap: 8, flex: 1, maxHeight: 460, overflowY: "auto" }}>
        {filtered.length === 0 ? (
          <EmptyState
            icon="inbox"
            headline={incidents.length === 0 ? "No incidents loaded" : "No matching incidents"}
            sub={incidents.length === 0 ? "Gateway is monitoring — incidents will appear here when triggered." : "Try clearing your search query or severity filter."}
          />
        ) : (
          filtered.map((inc) => {
            const isSel = inc.id === selectedId;
            const sevColor =
              inc.severity === "critical"
                ? "var(--aegis-sem-critical)"
                : inc.severity === "degraded"
                ? "var(--aegis-sem-medium)"
                : "var(--aegis-ink-secondary)";
            const sevBg =
              inc.severity === "critical"
                ? "var(--aegis-sem-critical-bg)"
                : inc.severity === "degraded"
                ? "var(--aegis-sem-medium-bg)"
                : "var(--aegis-bg-subtle)";
            return (
              <div
                key={inc.id}
                onClick={() => void selectIncident(inc.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    void selectIncident(inc.id);
                  }
                }}
                style={{
                  padding: "10px 12px",
                  borderRadius: 8,
                  border: isSel ? "1px solid var(--aegis-brand-700)" : "1px solid var(--aegis-border)",
                  backgroundColor: isSel ? "var(--aegis-brand-100)" : "var(--aegis-bg-card)",
                  cursor: "pointer",
                  display: "flex",
                  flexDirection: "column",
                  gap: 6,
                  transition: "border-color 0.15s ease, background-color 0.15s ease",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                  <div
                    className="mono"
                    style={{
                      fontSize: 12.5,
                      fontWeight: 700,
                      color: "var(--aegis-ink-primary)",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {inc.id} &bull; {inc.affected_services.join(", ")}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 5, flexShrink: 0 }}>
                    <span
                      className="status-badge"
                      style={{ color: sevColor, backgroundColor: sevBg, borderColor: sevColor }}
                    >
                      {inc.severity}
                    </span>
                    <span className="status-badge" style={{ backgroundColor: "#FFFFFF" }}>
                      {inc.status}
                    </span>
                  </div>
                </div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                  <div
                    className="mono"
                    style={{
                      fontSize: 11,
                      color: "var(--aegis-ink-secondary)",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {inc.source} &bull; {inc.phase.replace(/_/g, " ")}
                  </div>
                  {inc.scenario && (
                    <button
                      type="button"
                      className="btn-primary"
                      style={{ padding: "4px 10px", fontSize: 11, flexShrink: 0 }}
                      disabled={triggeringScenario === inc.scenario}
                      onClick={(e) => {
                        e.stopPropagation();
                        void triggerIncident(inc.scenario!)
                          .then(() => fireToast("info", `Triggered scenario: ${inc.scenario}`))
                          .catch(() => fireToast("error", `Failed to trigger ${inc.scenario}`));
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
