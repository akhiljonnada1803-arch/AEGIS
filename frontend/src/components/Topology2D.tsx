import React, { useMemo, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import type { ServiceStatus, TopologyNode } from "../types/aegis";
import { getStageColor, resolveAffectedNodeId } from "../utils/stage";

const STATUS_META: Record<ServiceStatus, { color: string; symbol: string; label: string }> = {
  healthy: { color: "#187A56", symbol: "●", label: "HEALTHY" },
  degraded: { color: "#A66C16", symbol: "▲", label: "DEGRADED" },
  critical: { color: "#B42332", symbol: "■", label: "CRITICAL" },
  unknown: { color: "#74656B", symbol: "?", label: "UNKNOWN" },
  unavailable: { color: "#978A90", symbol: "×", label: "UNAVAILABLE" },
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
      return n.id.toLowerCase().includes(q) || n.name.toLowerCase().includes(q) || n.layer.toLowerCase().includes(q);
    });
  }, [topology, nodeSearch, statusFilter]);

  if (!topology) {
    return (
      <div style={{ padding: 24, color: "var(--aegis-ink-muted)", fontSize: 12.5 }}>
        NO TOPOLOGY DATA AVAILABLE
      </div>
    );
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
    <div style={{ display: "flex", flexDirection: "column", flex: 1, height: "100%" }}>
      {/* Stage Stepper Bar */}
      <div
        style={{
          padding: "8px 16px",
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 8,
          backgroundColor: "var(--aegis-bg-subtle)",
          borderBottom: "1px solid var(--aegis-border)",
        }}
      >
        <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-primary)", display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ color: "var(--aegis-ink-secondary)", fontSize: 10, fontWeight: 700 }}>STAGE:</span>
          <span
            style={{
              padding: "2px 8px",
              borderRadius: 6,
              border: `1px solid ${stageColor}`,
              color: stageColor,
              backgroundColor: "#FFFFFF",
              fontWeight: 700,
              fontSize: 10,
              textTransform: "uppercase",
            }}
          >
            {detail ? `${detail.id} • ${currentPhase.replace(/_/g, " ")}` : "NO ACTIVE INCIDENT"}
          </span>
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
          {STAGE_STEPS.map((st, idx) => {
            const isCurrent = idx === activeStageIdx;
            const isDone = activeStageIdx > idx || currentStatus === "resolved";
            const border = isCurrent ? stageColor : isDone ? "#187A56" : "var(--aegis-border-strong)";
            const color = isCurrent ? stageColor : isDone ? "#187A56" : "var(--aegis-ink-secondary)";
            return (
              <span
                key={st.key}
                className="mono"
                style={{
                  fontSize: 10,
                  padding: "2px 7px",
                  borderRadius: 6,
                  border: `1px solid ${border}`,
                  color,
                  backgroundColor: isCurrent ? "var(--aegis-brand-100)" : "#FFFFFF",
                  fontWeight: isCurrent ? 700 : 500,
                }}
              >
                {idx + 1}. {st.label}
              </span>
            );
          })}
        </div>
      </div>

      {/* Graph Canvas + Side Inspector */}
      <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 260px", flex: 1, minHeight: 360 }}>
        <div style={{ backgroundColor: "var(--aegis-bg-canvas)", padding: "10px 14px", display: "flex", flexDirection: "column" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 6 }}>
            <span className="mono" style={{ fontSize: 10.5, fontWeight: 700, color: "var(--aegis-ink-secondary)", letterSpacing: "0.05em" }}>
              2D DEPENDENCY EXPLORER ({visibleNodes.length} / {topology.nodes.length} NODES)
            </span>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <input
                type="search"
                aria-label="Filter topology nodes"
                placeholder="Search node..."
                value={nodeSearch}
                onChange={(e) => setNodeSearch(e.target.value)}
                style={{
                  backgroundColor: "#FFFFFF",
                  border: "1px solid var(--aegis-border-strong)",
                  borderRadius: 6,
                  padding: "3px 8px",
                  fontSize: 11,
                  color: "var(--aegis-ink-primary)",
                  width: 120,
                }}
              />
              <select
                aria-label="Filter nodes by health"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                style={{
                  backgroundColor: "#FFFFFF",
                  border: "1px solid var(--aegis-border-strong)",
                  borderRadius: 6,
                  padding: "3px 7px",
                  fontSize: 11,
                  color: "var(--aegis-ink-primary)",
                }}
              >
                <option value="all">All Health</option>
                <option value="healthy">Healthy</option>
                <option value="degraded">Degraded</option>
                <option value="critical">Critical</option>
                <option value="unknown">Unknown</option>
              </select>
            </div>
          </div>

          <svg viewBox="0 0 880 400" style={{ width: "100%", height: "100%", minHeight: 330, display: "block" }}>
            <defs>
              <marker id="edge-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#978A90" />
              </marker>
              <marker id="edge-arrow-active" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill={stageColor} />
              </marker>
            </defs>

            {/* Tier guides & labels */}
            {LAYER_ORDER.map((layer) => (
              <g key={layer.id}>
                <line x1={64} y1={layer.y} x2={868} y2={layer.y} stroke="#EDE1E5" strokeWidth={1} strokeDasharray="3 4" />
                <text
                  x={12}
                  y={layer.y + 3}
                  fill="#74656B"
                  fontSize={9.5}
                  fontWeight={700}
                  fontFamily="Arimo, sans-serif"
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
              const edgeColor = touchesSelected ? "#54152B" : touchesAffected ? stageColor : "#D28A98";
              return (
                <line
                  key={`${e.source}-${e.target}-${idx}`}
                  x1={a.x}
                  y1={a.y + 22}
                  x2={b.x}
                  y2={b.y - 24}
                  stroke={edgeColor}
                  strokeOpacity={dimmed ? 0.25 : 1}
                  strokeWidth={touchesSelected || touchesAffected ? 2.2 : 1.25}
                  strokeDasharray={touchesAffected && currentStatus !== "resolved" ? "5 3" : undefined}
                  markerEnd={touchesAffected ? "url(#edge-arrow-active)" : "url(#edge-arrow)"}
                />
              );
            })}

            {/* Nodes */}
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
              const strokeColor = isSelected ? "#54152B" : isAffected ? stageColor : meta.color;
              const subLabel = isAffected
                ? currentPhase.replace(/_/g, " ").toUpperCase()
                : `${meta.label} (${node.source})`;

              return (
                <g
                  key={node.id}
                  transform={`translate(${p.x}, ${p.y})`}
                  onClick={() => setSelectedNodeId(node.id)}
                  style={{ cursor: "pointer", opacity: isVisible ? 1 : 0.28 }}
                >
                  {(isSelected || isAffected) && (
                    <rect
                      x={-65}
                      y={-25}
                      width={130}
                      height={50}
                      rx={8}
                      fill="none"
                      stroke={strokeColor}
                      strokeOpacity={0.35}
                      strokeWidth={3}
                    />
                  )}
                  <rect
                    x={-61}
                    y={-21}
                    width={122}
                    height={42}
                    rx={6}
                    fill={isAffected || isSelected ? "#F5E9EC" : "#FFFFFF"}
                    stroke={strokeColor}
                    strokeWidth={isSelected || isAffected ? 2 : 1.25}
                  />
                  <text
                    x={0}
                    y={-4}
                    textAnchor="middle"
                    fill="#271820"
                    fontSize={10}
                    fontWeight={700}
                    fontFamily="Arimo, sans-serif"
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
                    fontFamily="Arimo, sans-serif"
                  >
                    {subLabel}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>

        {/* Integrated Node Inspector Drawer */}
        <div
          style={{
            borderLeft: "1px solid var(--aegis-border)",
            backgroundColor: "#FFFFFF",
            display: "flex",
            flexDirection: "column",
          }}
        >
          <div
            style={{
              padding: "10px 14px",
              borderBottom: "1px solid var(--aegis-border)",
              backgroundColor: "var(--aegis-bg-subtle)",
            }}
          >
            <span className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-ink-primary)", letterSpacing: "0.05em" }}>
              NODE INSPECTOR
            </span>
          </div>
          <div style={{ padding: 14, fontSize: 12, flex: 1 }}>
            {selectedNode ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div>
                  <div className="font-heading" style={{ fontSize: 14, fontWeight: 800, color: "var(--aegis-ink-primary)" }}>
                    {selectedNode.name}
                  </div>
                  <div className="mono" style={{ fontSize: 10.5, color: "var(--aegis-ink-secondary)", marginTop: 2 }}>
                    {selectedNode.id} &bull; {selectedNode.layer}/{selectedNode.type}
                  </div>
                </div>
                <div className="mono" style={{ fontSize: 11.5, color: "var(--aegis-ink-primary)" }}>
                  Status:{" "}
                  <strong style={{ color: STATUS_META[selectedNode.status].color }}>
                    {selectedNode.status.toUpperCase()}
                  </strong>
                </div>
                {selectedNode.id === affectedService && detail && (
                  <div
                    className="mono"
                    style={{
                      fontSize: 10.5,
                      color: stageColor,
                      padding: "5px 8px",
                      borderRadius: 6,
                      border: `1px solid ${stageColor}`,
                      backgroundColor: "var(--aegis-brand-100)",
                    }}
                  >
                    {detail.phase.replace(/_/g, " ").toUpperCase()} ({detail.id})
                  </div>
                )}
                <div className="mono" style={{ fontSize: 10.5, color: "var(--aegis-ink-secondary)" }}>
                  Source: {selectedNode.source}
                </div>
                <div style={{ borderTop: "1px solid var(--aegis-border)", paddingTop: 8 }}>
                  <div className="mono" style={{ fontSize: 10, color: "var(--aegis-ink-muted)", marginBottom: 4 }}>
                    UPSTREAM ({inbound.length})
                  </div>
                  <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-primary)" }}>
                    {inbound.length > 0 ? inbound.join(", ") : "None (Edge)"}
                  </div>
                </div>
                <div>
                  <div className="mono" style={{ fontSize: 10, color: "var(--aegis-ink-muted)", marginBottom: 4 }}>
                    DOWNSTREAM ({outbound.length})
                  </div>
                  <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-primary)" }}>
                    {outbound.length > 0 ? outbound.join(", ") : "None (Leaf)"}
                  </div>
                </div>
              </div>
            ) : (
              <div style={{ color: "var(--aegis-ink-muted)", fontSize: 12, lineHeight: 1.55 }}>
                Select any service node in the graph to inspect health status, provenance, and upstream/downstream dependencies.
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
