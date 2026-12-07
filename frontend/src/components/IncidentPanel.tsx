import React, { useMemo, useState } from "react";
import { Search } from "lucide-react";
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
      <div className="panel-header flex-wrap">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span className="panel-title">Incident Registry</span>
          <span className="status-badge">
            {filtered.length} / {incidents.length}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search
              size={14}
              aria-hidden="true"
              className="cb-faint pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2"
            />
            <input
              type="search"
              aria-label="Filter incidents"
              placeholder="Search ID or service..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="cb-input h-8 w-[150px] rounded-full pl-8 pr-3 text-xs"
            />
          </div>
          <select
            aria-label="Filter by severity"
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
            className="cb-input h-8 w-auto rounded-full px-3 text-xs"
          >
            <option value="all">All Severities</option>
            <option value="critical">Critical</option>
            <option value="degraded">Degraded</option>
          </select>
        </div>
      </div>

      <div className="cb-scroll flex max-h-[460px] flex-1 flex-col gap-2 overflow-y-auto p-3">
        {filtered.length === 0 ? (
          <EmptyState
            icon="inbox"
            headline={incidents.length === 0 ? "No incidents loaded" : "No matching incidents"}
            sub={
              incidents.length === 0
                ? "Gateway is monitoring — incidents will appear here when triggered."
                : "Try clearing your search query or severity filter."
            }
          />
        ) : (
          filtered.map((inc) => {
            const isSel = inc.id === selectedId;
            const sevColor =
              inc.severity === "critical"
                ? "var(--aegis-sem-critical)"
                : inc.severity === "degraded"
                ? "var(--aegis-sem-medium)"
                : "var(--cb-muted)";
            const sevBg =
              inc.severity === "critical"
                ? "var(--aegis-sem-critical-bg)"
                : inc.severity === "degraded"
                ? "var(--aegis-sem-medium-bg)"
                : "var(--cb-well)";
            return (
              <div
                key={inc.id}
                className="cb-row flex items-center justify-between gap-3 rounded-[16px] p-3 transition-colors"
                style={{
                  border: isSel
                    ? "1.5px solid var(--cb-text)"
                    : "1px solid var(--cb-line)",
                  backgroundColor: isSel ? "var(--cb-primary-soft)" : "var(--cb-surface-2)",
                }}
              >
                <button
                  type="button"
                  onClick={() => void selectIncident(inc.id)}
                  className="flex min-w-0 flex-1 flex-col gap-1.5 border-0 bg-transparent p-0 text-left text-[var(--cb-text)]"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="mono truncate text-[12.5px] font-bold">
                      {inc.id} &bull; {inc.affected_services.join(", ")}
                    </span>
                    <span
                      className="status-badge"
                      style={{ color: sevColor, backgroundColor: sevBg, borderColor: sevColor }}
                    >
                      {inc.severity}
                    </span>
                    <span className="status-badge">{inc.status}</span>
                  </div>
                  <div className="mono cb-muted truncate text-[11px]">
                    {inc.source} &bull; {inc.phase.replace(/_/g, " ")}
                  </div>
                </button>

                {inc.scenario && (
                  <button
                    type="button"
                    className="btn-primary flex-none"
                    style={{ fontSize: 11.5 }}
                    disabled={triggeringScenario === inc.scenario}
                    onClick={() => {
                      void triggerIncident(inc.scenario!).then((ok) => {
                        if (ok) {
                          fireToast("info", `Triggered scenario: ${inc.scenario}`);
                        } else {
                          const err = useAegisStore.getState().actionError;
                          fireToast("error", err || `Failed to trigger ${inc.scenario}`);
                        }
                      });
                    }}
                  >
                    {triggeringScenario === inc.scenario ? "Running..." : "Trigger"}
                  </button>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
