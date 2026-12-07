import React, { useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  ChevronRight,
  Cpu,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import { RadialTopologyMap } from "./RadialTopologyMap";
import { Segmented } from "./ui/corbel-primitives";

interface OverviewScreenProps {
  topologySection: React.ReactNode;
}

export const OverviewScreen: React.FC<OverviewScreenProps> = ({ topologySection }) => {
  const incidents = useAegisStore((s) => s.incidents);
  const approvals = useAegisStore((s) => s.approvals);
  const topology = useAegisStore((s) => s.topology);
  const events = useAegisStore((s) => s.events);
  const health = useAegisStore((s) => s.health);
  const costSummary = useAegisStore((s) => s.costSummary);
  const topologyView = useAegisStore((s) => s.topologyView);
  const setTopologyView = useAegisStore((s) => s.setTopologyView);
  const setActiveNav = useAegisStore((s) => s.setActiveNav);
  const selectIncident = useAegisStore((s) => s.selectIncident);
  const setSelectedNodeId = useAegisStore((s) => s.setSelectedNodeId);

  const [rightTab, setRightTab] = useState<"services" | "events">("services");
  const [serviceFilter, setServiceFilter] = useState<"all" | "attention">("all");

  const nodes = topology?.nodes ?? [];
  const healthyNodes = nodes.filter((n) => n.status === "healthy").length;
  const degradedNodes = nodes.filter((n) => n.status === "degraded").length;
  const criticalNodes = nodes.filter(
    (n) => n.status === "critical" || n.status === "unavailable",
  ).length;
  const nodeTotal = Math.max(1, nodes.length);

  const activeIncidents = useMemo(
    () =>
      incidents.filter(
        (i) => !["standby", "resolved", "closed", "rejected"].includes(i.status),
      ),
    [incidents],
  );

  const tickerIncidents = useMemo(() => {
    const rank = (sev: string) =>
      sev === "critical" ? 0 : sev === "high" || sev === "degraded" ? 1 : 2;
    return [...(activeIncidents.length > 0 ? activeIncidents : incidents)]
      .sort((a, b) => rank(a.severity) - rank(b.severity))
      .slice(0, 6);
  }, [activeIncidents, incidents]);

  const topServicesByIncidents = useMemo(() => {
    const counts = new Map<string, number>();
    for (const inc of incidents) {
      const svc = inc.affected_services?.[0] || inc.scenario || "unknown";
      counts.set(svc, (counts.get(svc) ?? 0) + 1);
    }
    return Array.from(counts.entries())
      .sort((a, b) => b[1] - a[1])
      .slice(0, 5);
  }, [incidents]);
  const maxIncCount = Math.max(1, ...topServicesByIncidents.map(([, c]) => c));

  const pendingApprovals = useMemo(
    () => approvals.filter((a) => a.status === "pending"),
    [approvals],
  );
  const highlightedApprovals = useMemo(
    () => (pendingApprovals.length > 0 ? pendingApprovals : approvals).slice(0, 4),
    [pendingApprovals, approvals],
  );

  const listedServices = useMemo(() => {
    const filtered =
      serviceFilter === "attention"
        ? nodes.filter((n) => n.status !== "healthy")
        : nodes;
    return filtered.slice(0, 8);
  }, [nodes, serviceFilter]);

  const recentEvents = useMemo(() => events.slice(-8).reverse(), [events]);

  return (
    <div className="flex flex-col gap-3.5">
      {/* Top Alert / Incident Ticker Strip */}
      <div className="panel flex items-center justify-between gap-2 px-3 py-2">
        <div className="flex min-w-0 flex-1 items-center gap-2 overflow-x-auto py-0.5">
          {tickerIncidents.length === 0 ? (
            <span className="mono cb-muted text-[11.5px]">
              No active incidents reported. Trigger a scenario from Incidents to investigate.
            </span>
          ) : (
            tickerIncidents.map((inc) => {
              const isCrit = inc.severity === "critical";
              const isWarn = inc.severity === "high" || inc.severity === "degraded" || inc.severity === "medium";
              const dotColor = isCrit
                ? "var(--aegis-sem-critical)"
                : isWarn
                ? "var(--aegis-sem-medium)"
                : "var(--aegis-sem-healthy)";
              return (
                <button
                  key={inc.id}
                  type="button"
                  onClick={() => {
                    void selectIncident(inc.id);
                    setActiveNav("investigation");
                  }}
                  className="inline-flex shrink-0 items-center gap-2 rounded-full border border-[var(--cb-line)] bg-[var(--cb-surface-2)] px-3 py-1 text-left text-[11.5px] text-[var(--cb-text)] transition-colors hover:border-[var(--cb-pill)]"
                >
                  <span
                    className="h-2 w-2 flex-none rounded-full"
                    style={{ backgroundColor: dotColor }}
                    aria-hidden="true"
                  />
                  <span className="font-bold capitalize" style={{ color: dotColor }}>
                    {inc.severity}
                  </span>
                  <span className="max-w-[240px] truncate font-medium">
                    {inc.affected_services?.[0] || inc.id} — {inc.scenario || inc.phase}
                  </span>
                  <ArrowRight size={12} className="cb-muted flex-none" aria-hidden="true" />
                </button>
              );
            })
          )}
        </div>

        <button
          type="button"
          onClick={() => setActiveNav("incidents")}
          className="mono shrink-0 rounded-full border border-[var(--cb-line)] bg-[var(--cb-surface)] px-3 py-1 text-[11px] font-bold text-[var(--cb-text)] hover:bg-[var(--cb-well)]"
        >
          See All ({incidents.length})
        </button>
      </div>

      {/* 3-Column Command Center Grid */}
      <div className="grid grid-cols-1 items-stretch gap-4 xl:grid-cols-[270px_minmax(0,1fr)_285px]">
        {/* Left Column */}
        <div className="flex flex-col gap-4">
          {/* Card 1: Services Network Status */}
          <div className="panel p-4">
            <div className="flex items-center gap-2 text-xs font-bold text-[var(--cb-text)]">
              <Activity size={14} style={{ color: "var(--cb-c1)" }} aria-hidden="true" />
              <span>Services Network Status</span>
            </div>
            <div className="mt-2.5 flex items-baseline gap-1.5">
              <span className="text-2xl font-extrabold tracking-tight text-[var(--cb-text)]">
                {nodes.length}
              </span>
              <span className="cb-muted text-xs font-semibold">Nodes</span>
            </div>

            {/* Segmented Status Bar */}
            <div className="mt-3 flex h-2 w-full overflow-hidden rounded-full bg-[var(--cb-well)]">
              {healthyNodes > 0 && (
                <div
                  style={{
                    width: `${(healthyNodes / nodeTotal) * 100}%`,
                    backgroundColor: "var(--aegis-sem-healthy)",
                  }}
                />
              )}
              {degradedNodes > 0 && (
                <div
                  style={{
                    width: `${(degradedNodes / nodeTotal) * 100}%`,
                    backgroundColor: "var(--aegis-sem-medium)",
                  }}
                />
              )}
              {criticalNodes > 0 && (
                <div
                  style={{
                    width: `${(criticalNodes / nodeTotal) * 100}%`,
                    backgroundColor: "var(--aegis-sem-critical)",
                  }}
                />
              )}
            </div>

            <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] font-semibold">
              <span className="inline-flex items-center gap-1 text-[var(--cb-muted)]">
                <span className="h-2 w-2 rounded-full" style={{ backgroundColor: "var(--aegis-sem-healthy)" }} />
                {healthyNodes} Healthy
              </span>
              <span className="inline-flex items-center gap-1 text-[var(--cb-muted)]">
                <span className="h-2 w-2 rounded-full" style={{ backgroundColor: "var(--aegis-sem-medium)" }} />
                {degradedNodes} Degraded
              </span>
              <span className="inline-flex items-center gap-1 text-[var(--cb-muted)]">
                <span className="h-2 w-2 rounded-full" style={{ backgroundColor: "var(--aegis-sem-critical)" }} />
                {criticalNodes} Critical
              </span>
            </div>
          </div>

          {/* Card 2: Incidents by Service + Cost & Execution Telemetry */}
          <div className="panel flex flex-col gap-3.5 p-4">
            <div className="flex items-center gap-2 text-xs font-bold text-[var(--cb-text)]">
              <BarChart3 size={14} style={{ color: "var(--cb-c1)" }} aria-hidden="true" />
              <span>Incidents by Service</span>
            </div>

            {topServicesByIncidents.length === 0 ? (
              <div className="cb-faint py-4 text-center text-xs">No incidents recorded yet.</div>
            ) : (
              <div className="grid grid-cols-5 items-end gap-2 pt-2" style={{ height: 112 }}>
                {topServicesByIncidents.map(([svc, count]) => {
                  const pct = Math.max(16, Math.round((count / maxIncCount) * 100));
                  return (
                    <div key={svc} className="flex h-full flex-col items-center justify-end gap-1">
                      <span className="mono cb-muted text-[10px] font-bold">{count}</span>
                      <div
                        className="w-full max-w-[26px] rounded-t-[6px]"
                        style={{
                          height: `${pct}%`,
                          backgroundColor: "var(--cb-c1)",
                        }}
                        title={`${svc}: ${count} incident(s)`}
                      />
                      <span className="cb-muted w-full truncate text-center text-[9.5px]" title={svc}>
                        {svc}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}

            <div className="border-t border-[var(--cb-line)] pt-3">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-bold text-[var(--cb-text)]">
                  <Sparkles size={13} style={{ color: "var(--aegis-sem-medium)" }} aria-hidden="true" />
                  Cost &amp; Guardrails
                </span>
                <span className="status-badge">
                  {health?.execution_mode === "simulated" ? "SIMULATED" : (health?.execution_mode || "ACTIVE").toUpperCase()}
                </span>
              </div>
              <div className="mt-2 text-xl font-extrabold tracking-tight text-[var(--cb-text)]">
                ${costSummary ? costSummary.total_cost_usd.toFixed(4) : "0.0000"}{" "}
                <span className="cb-muted text-xs font-semibold">USD</span>
              </div>
              <p className="cb-muted m-0 mt-1 text-[11.5px] leading-relaxed">
                {costSummary?.total_llm_calls ?? 0} LLM calls and {costSummary?.total_tool_calls ?? 0} MCP tool calls
                tracked across {incidents.length} incident(s).
              </p>
            </div>
          </div>

          {/* Card 3: Operations & Approvals */}
          <div className="panel flex flex-col gap-2 p-4">
            <div className="flex items-center gap-2 text-xs font-bold text-[var(--cb-text)]">
              <Cpu size={14} style={{ color: "var(--cb-c1)" }} aria-hidden="true" />
              <span>Operations Queue</span>
            </div>
            <button
              type="button"
              onClick={() => setActiveNav("approvals")}
              className="flex items-center justify-between rounded-[12px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] px-3 py-2 text-left transition-colors hover:border-[var(--cb-pill)]"
            >
              <div>
                <div className="cb-muted text-[11px]">Pending Approvals</div>
                <div className="text-sm font-bold text-[var(--cb-text)]">
                  {pendingApprovals.length} Waiting
                </div>
              </div>
              <ChevronRight size={14} className="cb-muted" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => setActiveNav("incidents")}
              className="flex items-center justify-between rounded-[12px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] px-3 py-2 text-left transition-colors hover:border-[var(--cb-pill)]"
            >
              <div>
                <div className="cb-muted text-[11px]">Active Incidents</div>
                <div className="text-sm font-bold text-[var(--cb-text)]">
                  {activeIncidents.length} Open
                </div>
              </div>
              <ChevronRight size={14} className="cb-muted" aria-hidden="true" />
            </button>
          </div>
        </div>

        {/* Center Column: Hero Radial Topology Map */}
        <div className="panel flex min-h-[540px] flex-col">
          <div className="panel-header flex-wrap">
            <div className="flex items-center gap-2">
              <span className="panel-title">Service Dependency Topology</span>
              <span className="status-badge">
                {topology ? `${topology.nodes.length} nodes / ${topology.edges.length} links` : "Unavailable"}
              </span>
            </div>
            <div className="cb-well inline-flex gap-1 rounded-full p-1">
              <button
                type="button"
                aria-pressed={topologyView === "2d"}
                onClick={() => setTopologyView("2d")}
                className={`btn-toggle ${topologyView === "2d" ? "btn-toggle--active" : ""}`}
              >
                2D Radial
              </button>
              <button
                type="button"
                aria-pressed={topologyView === "3d"}
                onClick={() => setTopologyView("3d")}
                className={`btn-toggle ${topologyView === "3d" ? "btn-toggle--active" : ""}`}
              >
                3D View
              </button>
            </div>
          </div>

          {topologyView === "3d" ? (
            <div className="flex-1 p-2">{topologySection}</div>
          ) : (
            <RadialTopologyMap />
          )}
        </div>

        {/* Right Column */}
        <div className="flex flex-col gap-4">
          {/* Card 1: Human Approvals & Guardrails */}
          <div className="panel flex flex-col gap-2.5 p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-2 text-xs font-bold text-[var(--cb-text)]">
                <ShieldCheck size={14} style={{ color: "var(--aegis-sem-healthy)" }} aria-hidden="true" />
                Approvals &amp; Guardrails
              </span>
              <button
                type="button"
                onClick={() => setActiveNav("approvals")}
                className="mono border-0 bg-transparent p-0 text-[11px] font-semibold text-[var(--cb-muted)] hover:text-[var(--cb-text)]"
              >
                Open Queue
              </button>
            </div>

            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-extrabold tracking-tight text-[var(--cb-text)]">
                {pendingApprovals.length}
              </span>
              <span className="cb-muted text-xs font-semibold">
                Pending ({approvals.length} total)
              </span>
            </div>

            {highlightedApprovals.length === 0 ? (
              <div className="cb-faint rounded-[12px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3 text-xs">
                No approval requests yet.
              </div>
            ) : (
              <div className="flex flex-col gap-2">
                {highlightedApprovals.map((apr) => {
                  const isPending = apr.status === "pending";
                  return (
                    <button
                      key={apr.approval_id}
                      type="button"
                      onClick={() => {
                        void selectIncident(apr.incident_id);
                        setActiveNav("approvals");
                      }}
                      className="flex items-center justify-between gap-2 rounded-[12px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] px-3 py-2 text-left transition-colors hover:border-[var(--cb-pill)]"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 text-xs font-bold text-[var(--cb-text)]">
                          <AlertTriangle
                            size={12}
                            style={{
                              color: isPending
                                ? "var(--aegis-sem-medium)"
                                : "var(--aegis-sem-healthy)",
                            }}
                            aria-hidden="true"
                          />
                          <span className="truncate">{apr.action}</span>
                        </div>
                        <div className="mono cb-muted mt-0.5 truncate text-[10.5px]">
                          {apr.target} • {apr.status.toUpperCase()}
                        </div>
                      </div>
                      <ChevronRight size={14} className="cb-muted flex-none" aria-hidden="true" />
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Card 2: Top Services / Live Events */}
          <div className="panel flex flex-1 flex-col gap-3 p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-bold text-[var(--cb-text)]">Services &amp; Stream</span>
            </div>

            <Segmented<"services" | "events">
              small
              tabs
              label="Overview right panel view"
              value={rightTab}
              onChange={setRightTab}
              items={[
                { id: "services", label: `Services (${nodes.length})` },
                { id: "events", label: `Live Events (${events.length})` },
              ]}
            />

            {rightTab === "services" ? (
              <>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setServiceFilter("all")}
                    className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                      serviceFilter === "all"
                        ? "border-[var(--cb-pill)] bg-[var(--cb-pill)] text-[var(--cb-on-pill)]"
                        : "border-[var(--cb-line)] bg-[var(--cb-surface-2)] text-[var(--cb-muted)]"
                    }`}
                  >
                    All Services
                  </button>
                  <button
                    type="button"
                    onClick={() => setServiceFilter("attention")}
                    className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                      serviceFilter === "attention"
                        ? "border-[var(--cb-pill)] bg-[var(--cb-pill)] text-[var(--cb-on-pill)]"
                        : "border-[var(--cb-line)] bg-[var(--cb-surface-2)] text-[var(--cb-muted)]"
                    }`}
                  >
                    Needs Attention
                  </button>
                </div>

                <div className="flex flex-1 flex-col divide-y divide-[var(--cb-line)]">
                  {listedServices.length === 0 ? (
                    <div className="cb-faint py-6 text-center text-xs">
                      No matching services.
                    </div>
                  ) : (
                    listedServices.map((node) => (
                      <button
                        key={node.id}
                        type="button"
                        onClick={() => {
                          setSelectedNodeId(node.id);
                          setTopologyView("2d");
                        }}
                        className="flex items-center justify-between gap-2 border-0 bg-transparent py-2 text-left text-xs hover:bg-[var(--cb-well)]"
                      >
                        <span className="truncate font-semibold text-[var(--cb-text)]">
                          {node.name}
                        </span>
                        <span
                          className="mono shrink-0 text-[11px] font-semibold"
                          style={{
                            color:
                              node.status === "healthy"
                                ? "var(--aegis-sem-healthy)"
                                : node.status === "degraded"
                                ? "var(--aegis-sem-medium)"
                                : "var(--aegis-sem-critical)",
                          }}
                        >
                          {node.status}
                        </span>
                      </button>
                    ))
                  )}
                </div>
              </>
            ) : (
              <div className="flex flex-1 flex-col divide-y divide-[var(--cb-line)]">
                {recentEvents.length === 0 ? (
                  <div className="cb-faint py-6 text-center text-xs">
                    No SSE events received yet.
                  </div>
                ) : (
                  recentEvents.map((ev) => (
                    <button
                      key={`${ev.id}-${ev.timestamp}`}
                      type="button"
                      onClick={() => setActiveNav("timeline")}
                      className="flex items-center justify-between gap-2 border-0 bg-transparent py-2 text-left text-xs hover:bg-[var(--cb-well)]"
                    >
                      <span className="mono truncate font-semibold text-[var(--cb-text)]">
                        {ev.event}
                      </span>
                      <span className="mono cb-muted shrink-0 text-[10.5px]">
                        {ev.incident_id || `#${ev.id}`}
                      </span>
                    </button>
                  ))
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
