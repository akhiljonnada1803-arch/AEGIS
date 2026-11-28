import React, { Component, useEffect, useMemo, useState } from "react";
import { Canvas, useThree } from "@react-three/fiber";
import { Html, Line, OrbitControls } from "@react-three/drei";
import { useAegisStore } from "../store/useAegisStore";
import type { ServiceStatus, TopologyNode } from "../types/aegis";
import { getStageColor, resolveAffectedNodeId } from "../utils/stage";
import { Topology2D } from "./Topology2D";

const STATUS_COLOR: Record<ServiceStatus, string> = {
  healthy: "#187A56",
  degraded: "#A66C16",
  critical: "#B42332",
  unknown: "#74656B",
  unavailable: "#978A90",
};

export function detectWebGL(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return !!(window.WebGLRenderingContext && (canvas.getContext("webgl") || canvas.getContext("experimental-webgl")));
  } catch {
    return false;
  }
}

class WebGLErrorBoundary extends Component<
  { fallback: React.ReactNode; children: React.ReactNode },
  { hasError: boolean }
> {
  constructor(props: { fallback: React.ReactNode; children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false };
  }
  static getDerivedStateFromError() {
    return { hasError: true };
  }
  render() {
    if (this.state.hasError) return this.props.fallback;
    return this.props.children;
  }
}

function compute3DPositions(nodes: TopologyNode[]): Record<string, [number, number, number]> {
  const layers: Record<string, TopologyNode[]> = { edge: [], core: [], app: [], data: [] };
  for (const n of nodes) {
    (layers[n.layer] || layers.app).push(n);
  }
  const order = ["edge", "core", "app", "data"];
  const pos: Record<string, [number, number, number]> = {};
  order.forEach((lname, li) => {
    const grp = layers[lname] || [];
    const y = 3 - li * 2;
    grp.forEach((node, idx) => {
      const x = (idx - (grp.length - 1) / 2) * 3.0;
      const z = (li % 2 === 0 ? 0.6 : -0.6) * ((idx % 2) - 0.5);
      pos[node.id] = [x, y, z];
    });
  });
  return pos;
}

const StageInvalidator: React.FC<{ triggerKey: string }> = ({ triggerKey }) => {
  const invalidate = useThree((s) => s.invalidate);
  useEffect(() => {
    invalidate();
  }, [triggerKey, invalidate]);
  return null;
};

const NodeMesh: React.FC<{
  node: TopologyNode;
  position: [number, number, number];
  isSelected: boolean;
  isAffected: boolean;
  stageLabel: string | null;
  stageColor: string;
  onSelect: (id: string) => void;
}> = ({ node, position, isSelected, isAffected, stageLabel, stageColor, onSelect }) => {
  const baseColor = STATUS_COLOR[node.status] || STATUS_COLOR.unknown;
  const color = isAffected ? stageColor : baseColor;
  return (
    <group position={position}>
      <mesh
        onClick={(e) => {
          e.stopPropagation();
          onSelect(node.id);
        }}
      >
        {node.type === "database" ? (
          <cylinderGeometry args={[0.45, 0.45, 0.85, 16]} />
        ) : node.status === "critical" || (isAffected && stageColor === "#B42332") ? (
          <octahedronGeometry args={[0.55, 0]} />
        ) : (
          <boxGeometry args={[0.8, 0.55, 0.8]} />
        )}
        <meshStandardMaterial color={color} roughness={0.6} metalness={0.18} />
      </mesh>
      {(isSelected || isAffected) && (
        <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.45, 0]}>
          <ringGeometry args={[0.7, 0.85, 24]} />
          <meshBasicMaterial color={isSelected ? "#54152B" : stageColor} />
        </mesh>
      )}
      <Html position={[0, 0.65, 0]} center distanceFactor={10} style={{ pointerEvents: "none" }}>
        <div
          className="mono"
          style={{
            backgroundColor: "#FFFFFF",
            border: `1px solid ${isSelected ? "#54152B" : color}`,
            color: "#271820",
            fontSize: 10,
            padding: "2px 6px",
            borderRadius: 6,
            boxShadow: "0 1px 3px rgba(48,16,29,0.12)",
            whiteSpace: "nowrap",
          }}
        >
          {node.id} [{stageLabel ? stageLabel : node.status.toUpperCase()}]
        </div>
      </Html>
    </group>
  );
};

export const Topology3D: React.FC = () => {
  const topology = useAegisStore((s) => s.topology);
  const selectedNodeId = useAegisStore((s) => s.selectedNodeId);
  const setSelectedNodeId = useAegisStore((s) => s.setSelectedNodeId);
  const detail = useAegisStore((s) => s.selectedIncidentDetail);

  const [webglOk, setWebglOk] = useState<boolean>(true);
  const [reducedMotion, setReducedMotion] = useState<boolean>(false);

  useEffect(() => {
    setWebglOk(detectWebGL());
    if (window.matchMedia) {
      setReducedMotion(window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    }
  }, []);

  const positions = useMemo(() => (topology ? compute3DPositions(topology.nodes) : {}), [topology]);

  if (!topology) {
    return <div style={{ padding: 20, fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>NO TOPOLOGY DATA AVAILABLE</div>;
  }

  if (!webglOk) {
    return (
      <div style={{ display: "flex", flexDirection: "column", flex: 1 }}>
        <div
          className="mono"
          style={{
            padding: "8px 14px",
            borderBottom: "1px solid var(--aegis-sem-medium-border)",
            backgroundColor: "var(--aegis-sem-medium-bg)",
            color: "var(--aegis-sem-medium)",
            fontSize: 11.5,
          }}
        >
          WebGL unavailable in this browser/GPU environment — displaying accessible 2D topology fallback.
        </div>
        <Topology2D />
      </div>
    );
  }

  const affectedService = resolveAffectedNodeId(detail, topology.nodes);
  const currentPhase = detail?.phase || "ready_to_trigger";
  const currentStatus = detail?.status || "standby";
  const stageColor = getStageColor(currentStatus, currentPhase);
  const stageLabel = currentPhase.replace(/_/g, " ").toUpperCase();
  const triggerKey = `${topology.updated_at}:${detail?.id ?? "none"}:${currentStatus}:${currentPhase}:${selectedNodeId ?? "none"}`;

  return (
    <WebGLErrorBoundary
      fallback={
        <div style={{ display: "flex", flexDirection: "column", flex: 1 }}>
          <div
            className="mono"
            style={{
              padding: "8px 14px",
              borderBottom: "1px solid var(--aegis-sem-medium-border)",
              backgroundColor: "var(--aegis-sem-medium-bg)",
              color: "var(--aegis-sem-medium)",
              fontSize: 11.5,
            }}
          >
            3D WebGL context error — switched to 2D topology fallback.
          </div>
          <Topology2D />
        </div>
      }
    >
      <div style={{ display: "flex", flexDirection: "column", flex: 1 }}>
        <div
          style={{
            padding: "8px 14px",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            backgroundColor: "var(--aegis-bg-subtle)",
            borderBottom: "1px solid var(--aegis-border)",
          }}
        >
          <span className="mono" style={{ fontSize: 10.5, fontWeight: 700, color: stageColor }}>
            {detail ? `${detail.id} • ${stageLabel}` : "NO ACTIVE INCIDENT"}
          </span>
          <span className="mono" style={{ fontSize: 10, color: "var(--aegis-ink-secondary)" }}>
            {reducedMotion ? "Static mode (prefers-reduced-motion)" : "Drag to orbit • Scroll to zoom • Click node to inspect"}
          </span>
        </div>
        <div style={{ height: 410, backgroundColor: "#FCF9FA" }}>
          <Canvas frameloop="demand" camera={{ position: [0, 2, 11], fov: 48 }}>
            <StageInvalidator triggerKey={triggerKey} />
            <color attach="background" args={["#FCF9FA"]} />
            <ambientLight intensity={0.85} />
            <directionalLight position={[6, 10, 8]} intensity={0.95} />
            <gridHelper args={[20, 20, "#D28A98", "#EDE1E5"]} position={[0, -4, 0]} />

            {topology.edges.map((e, i) => {
              const p1 = positions[e.source];
              const p2 = positions[e.target];
              if (!p1 || !p2) return null;
              const touchesSelected = e.source === selectedNodeId || e.target === selectedNodeId;
              const touchesAffected = e.source === affectedService || e.target === affectedService;
              return (
                <Line
                  key={`${e.source}-${e.target}-${i}`}
                  points={[p1, p2]}
                  color={touchesSelected ? "#54152B" : touchesAffected ? stageColor : "#D28A98"}
                  lineWidth={touchesSelected || touchesAffected ? 2.2 : 1.1}
                />
              );
            })}

            {topology.nodes.map((node) => {
              const pos = positions[node.id];
              if (!pos) return null;
              const isAffected = node.id === affectedService;
              return (
                <NodeMesh
                  key={node.id}
                  node={node}
                  position={pos}
                  isSelected={node.id === selectedNodeId}
                  isAffected={isAffected}
                  stageLabel={isAffected ? stageLabel : null}
                  stageColor={stageColor}
                  onSelect={setSelectedNodeId}
                />
              );
            })}

            <OrbitControls enableDamping={!reducedMotion} />
          </Canvas>
        </div>
      </div>
    </WebGLErrorBoundary>
  );
};
