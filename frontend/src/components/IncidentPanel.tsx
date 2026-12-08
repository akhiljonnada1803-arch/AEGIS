import React, { useMemo, useState } from "react";
import { Play, Search } from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import { EmptyState } from "./EmptyState";
import { TriggerNoticeModal, type TriggerNoticeState } from "./TriggerNoticeModal";
import { fmtTime } from "../utils/fmt";

type StatusFilter = "all" | "active" | "escalated" | "resolved";

const TERMINAL_STATUSES = new Set(["resolved", "closed", "remediated", "rejected", "standby"]);

export const IncidentPanel: React.FC = () => {
  const incidents = useAegisStore((s) => s.incidents);
  const selectedId = useAegisStore((s) => s.selectedIncidentId);
  const selectIncident = useAegisStore((s) => s.selectIncident);
  const triggerIncident = useAegisStore((s) => s.triggerIncident);
  const triggeringScenario = useAegisStore((s) => s.triggeringScenario);

  const [query, setQuery] = useState("");
  const [severityFilter, setSeverityFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [triggerNotice, setTriggerNotice] = useState<TriggerNoticeState | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return incidents.filter((inc) => {
      const st = inc.status.toLowerCase();
      if (statusFilter === "active" && (st === "escalated" || TERMINAL_STATUSES.has(st))) {
        return false;
      }
      if (statusFilter === "escalated" && st !== "escalated") return false;
      if (statusFilter === "resolved" && !TERMINAL_STATUSES.has(st)) return false;
      if (severityFilter !== "all" && inc.severity !== severityFilter) return false;
      if (!q) return true;
      return (
        inc.id.toLowerCase().includes(q) ||
        inc.affected_services.join(" ").toLowerCase().includes(q) ||
        (inc.scenario || "").toLowerCase().includes(q) ||
        inc.status.toLowerCase().includes(q)
      );
    });
  }, [incidents, query, severityFilter, statusFilter]);

  const seenScenarios = new Set<string>();

  return (
    <div className="panel" style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div className="panel-header flex-wrap gap-2">
        <div className="flex items-center gap-2">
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
              className="cb-input h-8 w-[155px] rounded-full pl-8 pr-3 text-xs"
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
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="degraded">Degraded</option>
          </select>
        </div>
      </div>

      {/* Status Filter Pills */}
      <div className="flex flex-wrap items-center gap-1.5 border-b border-[var(--cb-line)] px-3.5 py-2">
        {(
          [
            { id: "all", label: "All" },
            { id: "active", label: "Active" },
            { id: "escalated", label: "Escalated" },
            { id: "resolved", label: "Resolved" },
          ] as const
        ).map((tab) => {
          const active = statusFilter === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              aria-pressed={active}
              onClick={() => setStatusFilter(tab.id)}
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold transition-colors ${
                active
                  ? "border-[var(--cb-pill)] bg-[var(--cb-pill)] text-[var(--cb-on-pill)]"
                  : "border-[var(--cb-line)] bg-[var(--cb-surface-2)] text-[var(--cb-muted)] hover:text-[var(--cb-text)]"
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      <div className="cb-scroll flex max-h-[560px] flex-1 flex-col gap-2 overflow-y-auto p-3">
        {filtered.length === 0 ? (
          <EmptyState
            icon="inbox"
            headline={incidents.length === 0 ? "No incidents loaded" : "No matching incidents"}
            sub={
              incidents.length === 0
                ? "Gateway is monitoring — incidents will appear here when triggered."
                : "Try clearing your search query or filters."
            }
          />
        ) : (
          filtered.map((inc) => {
            const isSel = inc.id === selectedId;
            const showTrigger = Boolean(inc.scenario && !seenScenarios.has(inc.scenario));
            if (inc.scenario) seenScenarios.add(inc.scenario);

            const sevColor =
              inc.severity === "critical"
                ? "var(--aegis-sem-critical)"
                : inc.severity === "degraded" || inc.severity === "high"
                ? "var(--aegis-sem-medium)"
                : "var(--cb-muted)";
            const sevBg =
              inc.severity === "critical"
                ? "var(--aegis-sem-critical-bg)"
                : inc.severity === "degraded" || inc.severity === "high"
                ? "var(--aegis-sem-medium-bg)"
                : "var(--cb-well)";
            return (
              <div
                key={inc.id}
                className="cb-row flex items-center justify-between gap-3 rounded-[14px] px-3 py-2.5 transition-colors"
                style={{
                  border: isSel
                    ? "1.5px solid var(--cb-text)"
                    : "1px solid var(--cb-line)",
                  backgroundColor: isSel ? "var(--cb-primary-soft)" : "var(--cb-surface-2)",
                }}
              >
                <button
                  type="button"
                  aria-pressed={isSel}
                  onClick={() => void selectIncident(inc.id)}
                  className="flex min-w-0 flex-1 flex-col gap-1 border-0 bg-transparent p-0 text-left text-[var(--cb-text)]"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="mono truncate text-[12px] font-bold" title={inc.id}>
                      {inc.affected_services.join(", ") || inc.scenario || inc.id}
                    </span>
                    <span
                      className="status-badge"
                      style={{ color: sevColor, backgroundColor: sevBg, borderColor: sevColor }}
                    >
                      {inc.severity}
                    </span>
                    <span className="status-badge">{inc.status.replace(/_/g, " ")}</span>
                  </div>
                  <div className="mono cb-muted flex flex-wrap items-center gap-1.5 truncate text-[10.5px]">
                    <span className="truncate">{inc.id}</span>
                    <span>&bull;</span>
                    <span>{inc.phase.replace(/_/g, " ")}</span>
                    {inc.updated_at && (
                      <>
                        <span>&bull;</span>
                        <span>{fmtTime(inc.updated_at)}</span>
                      </>
                    )}
                  </div>
                </button>

                {showTrigger && inc.scenario && (
                  <button
                    type="button"
                    className="btn-secondary inline-flex flex-none items-center gap-1 px-2.5 py-1"
                    style={{ fontSize: 11 }}
                    disabled={triggeringScenario === inc.scenario}
                    title={`Trigger fresh ${inc.scenario} incident`}
                    onClick={() => {
                      void triggerIncident(inc.scenario!).then((ok) => {
                        const state = useAegisStore.getState();
                        setTriggerNotice({
                          scenario: inc.scenario!,
                          ok,
                          detail: ok ? state.selectedIncidentDetail : null,
                          error: ok ? null : state.actionError,
                        });
                      });
                    }}
                  >
                    <Play size={11} aria-hidden="true" />
                    {triggeringScenario === inc.scenario ? "Running..." : "Trigger"}
                  </button>
                )}
              </div>
            );
          })
        )}
      </div>

      <TriggerNoticeModal
        notice={triggerNotice}
        onClose={() => setTriggerNotice(null)}
      />
    </div>
  );
};
