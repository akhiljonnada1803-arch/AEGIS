import React from "react";
import { useAegisStore } from "../store/useAegisStore";
import type { ServiceStatus, TopologyNode } from "../types/aegis";
import { getStageColor, resolveAffectedNodeId } from "../utils/stage";

const STATUS_META: Record<ServiceStatus, { color: string; symbol: string; label: string }> = {
  healthy: { color: "#10b981", symbol: "●", label: "HEALTHY" },
  degraded: { color: "#f59e0b", symbol: "▲", label: "DEGRADED" },
  critical: { color: "#ef4444", symbol: "■", label: "CRITICAL" },
  unknown: { color: "#64748b", symbol: "?", label: "UNKNOWN" },
  unavailable: { color: "#475569", symbol: "×", label: "UNAVAILABLE" },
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

  if (!topology) {
    return (
      <div style={{ padding: 24, color: "#94a3b8", fontSize: 12 }}>
        NO TOPOLOGY DATA AVAILABLE
      </div>
    );
  }

  const coords = computeLayout(topology.nodes);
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
          padding: "8px 14px",
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 8,
          backgroundColor: "#0d121a",
          borderBottom: "1px solid #1e293b",
        }}
      >
        <div className="mono" style={{ fontSize: 11, color: "#cbd5e1", display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ color: "#64748b", fontSize: 10, fontWeight: 700 }}>STAGE:</span>
          <span
            style={{
              padding: "2px 8px",
              borderRadius: 3,
              border: `1px solid ${stageColor}`,
              color: stageColor,
              backgroundColor: "#0a0d12",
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
            const border = isCurrent ? stageColor : isDone ? "#10b981" : "#263040";
            const color = isCurrent ? stageColor : isDone ? "#34d399" : "#64748b";
            return (
              <span
                key={st.key}
                className="mono"
                style={{
                  fontSize: 10,
                  padding: "2px 6px",
                  borderRadius: 3,
                  border: `1px solid ${border}`,
                  color,
                  backgroundColor: isCurrent ? "#162033" : "#0a0d12",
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
      <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 250px", flex: 1, minHeight: 360 }}>
        <div style={{ backgroundColor: "#090c11", padding: "8px 10px", display: "flex", flexDirection: "column" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
            <span className="mono" style={{ fontSize: 10, fontWeight: 700, color: "#64748b", letterSpacing: "0.05em" }}>
              2D INFRASTRUCTURE TOPOLOGY ({topology.nodes.length} NODES)
            </span>
            <span className="mono" style={{ fontSize: 10, color: "#64748b" }}>
              Click node to inspect dependencies
            </span>
          </div>

          <svg viewBox="0 0 880 400" style={{ width: "100%", height: "100%", minHeight: 330, display: "block" }}>
            <defs>
              <marker id="edge-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#475569" />
              </marker>
              <marker id="edge-arrow-active" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill={stageColor} />
              </marker>
            </defs>

            {/* Tier guides & labels */}
            {LAYER_ORDER.map((layer) => (
              <g key={layer.id}>
                <line x1={64} y1={layer.y} x2={868} y2={layer.y} stroke="#141b26" strokeWidth={1} strokeDasharray="3 4" />
                <text
                  x={12}
                  y={layer.y + 3}
                  fill="#475569"
                  fontSize={9.5}
                  fontWeight={700}
                  fontFamily="ui-monospace, monospace"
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
              const touchesAffected = e.source === affectedService || e.target === affectedService;
              const touchesSelected = e.source === selectedNodeId || e.target === selectedNodeId;
              const edgeColor = touchesSelected ? "#3b82f6" : touchesAffected ? stageColor : "#2b374a";
              return (
                <line
                  key={`${e.source}-${e.target}-${idx}`}
                  x1={a.x}
                  y1={a.y + 22}
                  x2={b.x}
                  y2={b.y - 24}
                  stroke={edgeColor}
                  strokeWidth={touchesSelected || touchesAffected ? 2 : 1.2}
                  strokeDasharray={touchesAffected && currentStatus !== "resolved" ? "5 3" : undefined}
                  markerEnd={touchesAffected ? "url(#edge-arrow-active)" : "url(#edge-arrow)"}
                />
              );
            })}

            {/* Nodes */}
            {topology.nodes.map((node) => {
              const p = coords[node.id];
              if (!p) return null;
              const isSelected = node.id === selectedNodeId;
              const isAffected = node.id === affectedService;
              const effectiveStatus: ServiceStatus =
                isAffected && currentStatus === "resolved"
                  ? "healthy"
                  : isAffected && currentStatus === "escalated"
                    ? "critical"
                    : node.status;
              const meta = STATUS_META[effectiveStatus] || STATUS_META.unknown;
              const strokeColor = isSelected ? "#3b82f6" : isAffected ? stageColor : meta.color;
              const subLabel = isAffected
                ? currentPhase.replace(/_/g, " ").toUpperCase()
                : `${meta.label} (${node.source})`;

              return (
                <g
                  key={node.id}
                  transform={`translate(${p.x}, ${p.y})`}
                  onClick={() => setSelectedNodeId(node.id)}
                  style={{ cursor: "pointer" }}
                >
                  {(isSelected || isAffected) && (
                    <rect
                      x={-65}
                      y={-25}
                      width={130}
                      height={50}
                      rx={6}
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
                    rx={4}
                    fill={isAffected || isSelected ? "#151c28" : "#10151e"}
                    stroke={strokeColor}
                    strokeWidth={isSelected || isAffected ? 2 : 1.25}
                  />
                  <text
                    x={0}
                    y={-4}
                    textAnchor="middle"
                    fill="#f8fafc"
                    fontSize={10}
                    fontWeight={700}
                    fontFamily="ui-monospace, monospace"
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
                    fontFamily="ui-monospace, monospace"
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
            borderLeft: "1px solid #1e293b",
            backgroundColor: "#0e131b",
            display: "flex",
            flexDirection: "column",
          }}
        >
          <div
            style={{
              padding: "8px 12px",
              borderBottom: "1px solid #1e293b",
              backgroundColor: "#121822",
            }}
          >
            <span className="mono" style={{ fontSize: 11, fontWeight: 700, color: "#cbd5e1", letterSpacing: "0.05em" }}>
              NODE INSPECTOR
            </span>
          </div>
          <div style={{ padding: 12, fontSize: 12, flex: 1 }}>
            {selectedNode ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div>
                  <div className="mono" style={{ fontSize: 13, fontWeight: 800, color: "#fff" }}>
                    {selectedNode.name}
                  </div>
                  <div className="mono" style={{ fontSize: 10.5, color: "#94a3b8", marginTop: 2 }}>
                    {selectedNode.id} &bull; {selectedNode.layer}/{selectedNode.type}
                  </div>
                </div>
                <div className="mono" style={{ fontSize: 11 }}>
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
                      padding: "4px 6px",
                      borderRadius: 3,
                      border: `1px solid ${stageColor}`,
                      backgroundColor: "#0a0d12",
                    }}
                  >
                    {detail.phase.replace(/_/g, " ").toUpperCase()} ({detail.id})
                  </div>
                )}
                <div className="mono" style={{ fontSize: 10.5, color: "#94a3b8" }}>
                  Source: {selectedNode.source}
                </div>
                <div style={{ borderTop: "1px solid #1e293b", paddingTop: 8 }}>
                  <div className="mono" style={{ fontSize: 10, color: "#64748b", marginBottom: 4 }}>
                    UPSTREAM ({inbound.length})
                  </div>
                  <div className="mono" style={{ fontSize: 11, color: "#cbd5e1" }}>
                    {inbound.length > 0 ? inbound.join(", ") : "None (Edge)"}
                  </div>
                </div>
                <div>
                  <div className="mono" style={{ fontSize: 10, color: "#64748b", marginBottom: 4 }}>
                    DOWNSTREAM ({outbound.length})
                  </div>
                  <div className="mono" style={{ fontSize: 11, color: "#cbd5e1" }}>
                    {outbound.length > 0 ? outbound.join(", ") : "None (Leaf)"}
                  </div>
                </div>
              </div>
            ) : (
              <div style={{ color: "#64748b", fontSize: 11.5, lineHeight: 1.5 }}>
                Select any service node in the graph to inspect status, provenance, and dependencies.
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
