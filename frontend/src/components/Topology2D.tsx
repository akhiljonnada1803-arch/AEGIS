import React, { useMemo, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import type { ServiceStatus, TopologyNode } from "../types/aegis";
import { getStageColor, resolveAffectedNodeId } from "../utils/stage";

const STATUS_META: Record<ServiceStatus, { color: string; symbol: string; label: string }> = {
  healthy: { color: "var(--aegis-sem-healthy)", symbol: "●", label: "HEALTHY" },
  degraded: { color: "var(--aegis-sem-medium)", symbol: "▲", label: "DEGRADED" },
  critical: { color: "var(--aegis-sem-critical)", symbol: "■", label: "CRITICAL" },
  unknown: { color: "var(--cb-muted)", symbol: "?", label: "UNKNOWN" },
  unavailable: { color: "var(--cb-faint)", symbol: "×", label: "UNAVAILABLE" },
};

const STAGE_STEPS = [
  { key: "alert_ingestion", label: "Alert", match: ["alert_ingestion", "initialization"] },
  { key: "evidence_collection", label: "Investigate", match: ["evidence_collection", "evidence_fusion"] },
  { key: "root_cause_analysis", label: "Diagnose", match: ["root_cause_analysis"] },
  { key: "remediation_planning", label: "Propose", match: ["remediation_planning", "retrying"] },
  { key: "sandbox_validation", label: "Validate", match: ["sandbox_validation"] },
  { key: "human_approval", label: "Approve", match: ["human_approval"] },
  { key: "remediation_execution", label: "Execute", match: ["approved", "remediation_execution"] },
  { key: "post_fix_verification", label: "Verify", match: ["post_fix_verification", "not_recovered"] },
  { key: "closed", label: "Resolved", match: ["recovered", "final_report", "closed"] },
];

const LAYER_ORDER = [
  { id: "edge", label: "EDGE", y: 54 },
  { id: "core", label: "CORE", y: 152 },
  { id: "app", label: "APP", y: 250 },
  { id: "data", label: "DATA", y: 348 },
];

function computeLayout(nodes: TopologyNode[]): Record<string, { x: number; y: number }> {
  const layers: Record<string, TopologyNode[]> = { edge: [], core: [], app: [], data: [] };
  for (const n of nodes) {
    (layers[n.layer] || layers.app).push(n);
  }
  const coords: Record<string, { x: number; y: number }> = {};
  const leftMargin = 74;
  const usableWidth = 786;

  LAYER_ORDER.forEach(({ id, y }) => {
    const group = layers[id] || [];
    group.forEach((node, idx) => {
      const step = usableWidth / (group.length + 1);
      coords[node.id] = { x: leftMargin + step * (idx + 1), y };
    });
  });
  return coords;
}

export const Topology2D: React.FC = () => {
  const topology = useAegisStore((s) => s.topology);
  const selectedNodeId = useAegisStore((s) => s.selectedNodeId);
  const setSelectedNodeId = useAegisStore((s) => s.setSelectedNodeId);
  const detail = useAegisStore((s) => s.selectedIncidentDetail);

  const [nodeSearch, setNodeSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const visibleNodes = useMemo(() => {
    if (!topology) return [];
    const q = nodeSearch.trim().toLowerCase();
    return topology.nodes.filter((n) => {
      if (statusFilter !== "all" && n.status !== statusFilter) return false;
      if (!q) return true;
      return (
        n.id.toLowerCase().includes(q) ||
        n.name.toLowerCase().includes(q) ||
        n.layer.toLowerCase().includes(q)
      );
    });
  }, [topology, nodeSearch, statusFilter]);

  if (!topology) {
    return <div className="cb-faint p-6 text-[12.5px]">NO TOPOLOGY DATA AVAILABLE</div>;
  }

  const coords = computeLayout(topology.nodes);
  const visibleSet = new Set(visibleNodes.map((n) => n.id));
  const affectedService = resolveAffectedNodeId(detail, topology.nodes);
  const currentPhase = detail?.phase || "ready_to_trigger";
  const currentStatus = detail?.status || "standby";
  const stageColor = getStageColor(currentStatus, currentPhase);
  const activeStageIdx = STAGE_STEPS.findIndex((st) => st.match.includes(currentPhase));

  const selectedNode = topology.nodes.find((n) => n.id === selectedNodeId) || null;
  const inbound = topology.edges.filter((e) => e.target === selectedNodeId).map((e) => e.source);
  const outbound = topology.edges.filter((e) => e.source === selectedNodeId).map((e) => e.target);

  return (
    <div className="flex flex-1 flex-col">
      {/* Stage Stepper Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--cb-line)] bg-[var(--cb-well)] px-4 py-2">
        <div className="mono flex items-center gap-2 text-[11px] text-[var(--cb-text)]">
          <span className="cb-muted text-[10px] font-bold">STAGE:</span>
          <span
            className="rounded-[6px] px-2 py-0.5 text-[10px] font-bold uppercase"
            style={{
              border: `1px solid ${stageColor}`,
              color: stageColor,
              backgroundColor: "var(--cb-float)",
            }}
          >
            {detail ? `${detail.id} • ${currentPhase.replace(/_/g, " ")}` : "NO ACTIVE INCIDENT"}
          </span>
        </div>
        <div className="flex flex-wrap gap-1">
          {STAGE_STEPS.map((st, idx) => {
            const isCurrent = idx === activeStageIdx;
            const isDone = activeStageIdx > idx || currentStatus === "resolved";
            const border = isCurrent
              ? stageColor
              : isDone
              ? "var(--aegis-sem-healthy)"
              : "var(--cb-line-2)";
            const color = isCurrent
              ? stageColor
              : isDone
              ? "var(--aegis-sem-healthy)"
              : "var(--cb-muted)";
            return (
              <span
                key={st.key}
                className="mono rounded-[6px] px-1.5 py-0.5 text-[10px]"
                style={{
                  border: `1px solid ${border}`,
                  color,
                  backgroundColor: isCurrent ? "var(--cb-primary-soft)" : "var(--cb-float)",
                  fontWeight: isCurrent ? 700 : 500,
                }}
              >
                {idx + 1}. {st.label}
              </span>
            );
          })}
        </div>
      </div>

      {/* Graph Canvas + Responsive Side/Stacked Inspector */}
      <div className="grid flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_260px]">
        <div className="flex flex-col p-3.5">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <span className="mono cb-muted text-[10.5px] font-bold tracking-[0.05em]">
              2D DEPENDENCY EXPLORER ({visibleNodes.length} / {topology.nodes.length} NODES)
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              <input
                type="search"
                aria-label="Filter topology nodes"
                placeholder="Search node..."
                value={nodeSearch}
                onChange={(e) => setNodeSearch(e.target.value)}
                className="cb-input h-8 w-[130px] rounded-full px-3 text-[11px]"
              />
              <select
                aria-label="Filter nodes by health"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="cb-input h-8 w-auto rounded-full px-3 text-[11px]"
              >
                <option value="all">All Health</option>
                <option value="healthy">Healthy</option>
                <option value="degraded">Degraded</option>
                <option value="critical">Critical</option>
                <option value="unknown">Unknown</option>
              </select>
            </div>
          </div>

          <svg
            viewBox="0 0 880 400"
            className="block h-full min-h-[320px] w-full"
            role="group"
            aria-label="Infrastructure dependency graph"
          >
            <defs>
              <marker
                id="edge-arrow"
                viewBox="0 0 10 10"
                refX="8"
                refY="5"
                markerWidth="5"
                markerHeight="5"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="var(--cb-faint)" />
              </marker>
              <marker
                id="edge-arrow-active"
                viewBox="0 0 10 10"
                refX="8"
                refY="5"
                markerWidth="5"
                markerHeight="5"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill={stageColor} />
              </marker>
            </defs>

            {/* Tier guides & labels */}
            {LAYER_ORDER.map((layer) => (
              <g key={layer.id}>
                <line
                  x1={64}
                  y1={layer.y}
                  x2={868}
                  y2={layer.y}
                  stroke="var(--cb-line-2)"
                  strokeWidth={1}
                  strokeDasharray="3 4"
                />
                <text
                  x={12}
                  y={layer.y + 3}
                  fill="var(--cb-muted)"
                  fontSize={9.5}
                  fontWeight={700}
                  fontFamily="var(--font-tech)"
                >
                  {layer.label}
                </text>
              </g>
            ))}

            {/* Edges */}
            {topology.edges.map((e, idx) => {
              const a = coords[e.source];
              const b = coords[e.target];
              if (!a || !b) return null;
              const dimmed = !visibleSet.has(e.source) && !visibleSet.has(e.target);
              const touchesAffected = e.source === affectedService || e.target === affectedService;
              const touchesSelected = e.source === selectedNodeId || e.target === selectedNodeId;
              const edgeColor = touchesSelected
                ? "var(--cb-text)"
                : touchesAffected
                ? stageColor
                : "var(--cb-c2)";
              return (
                <line
                  key={`${e.source}-${e.target}-${idx}`}
                  x1={a.x}
                  y1={a.y + 22}
                  x2={b.x}
                  y2={b.y - 24}
                  stroke={edgeColor}
                  strokeOpacity={dimmed ? 0.25 : 1}
                  strokeWidth={touchesSelected || touchesAffected ? 2.2 : 1.3}
                  strokeDasharray={touchesAffected && currentStatus !== "resolved" ? "5 3" : undefined}
                  markerEnd={touchesAffected ? "url(#edge-arrow-active)" : "url(#edge-arrow)"}
                />
              );
            })}

            {/* Keyboard-Accessible Nodes */}
            {topology.nodes.map((node) => {
              const p = coords[node.id];
              if (!p) return null;
              const isVisible = visibleSet.has(node.id);
              const isSelected = node.id === selectedNodeId;
              const isAffected = node.id === affectedService;
              const effectiveStatus: ServiceStatus =
                isAffected && currentStatus === "resolved"
                  ? "healthy"
                  : isAffected && currentStatus === "escalated"
                  ? "critical"
                  : node.status;
              const meta = STATUS_META[effectiveStatus] || STATUS_META.unknown;
              const strokeColor = isSelected ? "var(--cb-text)" : isAffected ? stageColor : meta.color;
              const subLabel = isAffected
                ? currentPhase.replace(/_/g, " ").toUpperCase()
                : `${meta.label} (${node.source})`;

              return (
                <g
                  key={node.id}
                  transform={`translate(${p.x}, ${p.y})`}
                  role="button"
                  tabIndex={0}
                  aria-pressed={isSelected}
                  aria-label={`${node.name} (${node.layer} ${node.type}), status ${effectiveStatus}`}
                  onClick={() => setSelectedNodeId(node.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setSelectedNodeId(node.id);
                    }
                  }}
                  style={{ cursor: "pointer", opacity: isVisible ? 1 : 0.28 }}
                >
                  {(isSelected || isAffected) && (
                    <rect
                      x={-65}
                      y={-25}
                      width={130}
                      height={50}
                      rx={10}
                      fill="none"
                      stroke={strokeColor}
                      strokeOpacity={0.4}
                      strokeWidth={3}
                    />
                  )}
                  <rect
                    x={-61}
                    y={-21}
                    width={122}
                    height={42}
                    rx={8}
                    fill={isAffected || isSelected ? "var(--cb-primary-soft)" : "var(--cb-float)"}
                    stroke={strokeColor}
                    strokeWidth={isSelected || isAffected ? 2 : 1.3}
                  />
                  <text
                    x={0}
                    y={-4}
                    textAnchor="middle"
                    fill="var(--cb-text)"
                    fontSize={10}
                    fontWeight={700}
                    fontFamily="var(--font-tech)"
                  >
                    {meta.symbol} {node.id}
                  </text>
                  <text
                    x={0}
                    y={12}
                    textAnchor="middle"
                    fill={isAffected ? stageColor : meta.color}
                    fontSize={8.5}
                    fontWeight={700}
                    fontFamily="var(--font-tech)"
                  >
                    {subLabel}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>

        {/* Node Inspector Drawer */}
        <div className="flex flex-col border-t border-[var(--cb-line)] bg-[var(--cb-surface-2)] lg:border-l lg:border-t-0">
          <div className="border-b border-[var(--cb-line)] bg-[var(--cb-well)] px-3.5 py-2.5">
            <span className="mono text-[11px] font-bold tracking-[0.05em] text-[var(--cb-text)]">
              NODE INSPECTOR
            </span>
          </div>
          <div className="flex-1 p-3.5 text-xs">
            {selectedNode ? (
              <div className="flex flex-col gap-2.5">
                <div>
                  <div className="font-heading text-sm font-bold text-[var(--cb-text)]">
                    {selectedNode.name}
                  </div>
                  <div className="mono cb-muted mt-0.5 text-[10.5px]">
                    {selectedNode.id} &bull; {selectedNode.layer}/{selectedNode.type}
                  </div>
                </div>
                <div className="mono text-[11.5px] text-[var(--cb-text)]">
                  Status:{" "}
                  <strong style={{ color: STATUS_META[selectedNode.status].color }}>
                    {selectedNode.status.toUpperCase()}
                  </strong>
                </div>
                {selectedNode.id === affectedService && detail && (
                  <div
                    className="mono rounded-[8px] px-2 py-1 text-[10.5px]"
                    style={{
                      color: stageColor,
                      border: `1px solid ${stageColor}`,
                      backgroundColor: "var(--cb-primary-soft)",
                    }}
                  >
                    {detail.phase.replace(/_/g, " ").toUpperCase()} ({detail.id})
                  </div>
                )}
                <div className="mono cb-muted text-[10.5px]">Source: {selectedNode.source}</div>
                <div className="border-t border-[var(--cb-line)] pt-2">
                  <div className="mono cb-faint mb-1 text-[10px]">
                    UPSTREAM ({inbound.length})
                  </div>
                  <div className="mono text-[11px] text-[var(--cb-text)]">
                    {inbound.length > 0 ? inbound.join(", ") : "None (Edge)"}
                  </div>
                </div>
                <div>
                  <div className="mono cb-faint mb-1 text-[10px]">
                    DOWNSTREAM ({outbound.length})
                  </div>
                  <div className="mono text-[11px] text-[var(--cb-text)]">
                    {outbound.length > 0 ? outbound.join(", ") : "None (Leaf)"}
                  </div>
                </div>
              </div>
            ) : (
              <div className="cb-faint text-xs leading-relaxed">
                Select any service node in the graph (click or press Tab + Enter) to inspect health
                status, provenance, and upstream/downstream dependencies.
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
