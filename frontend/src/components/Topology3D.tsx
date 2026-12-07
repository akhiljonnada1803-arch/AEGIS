import React, { Component, useEffect, useMemo, useState } from "react";
import { Canvas, useThree } from "@react-three/fiber";
import { Html, Line, OrbitControls } from "@react-three/drei";
import { useAegisStore } from "../store/useAegisStore";
import type { ServiceStatus, TopologyNode } from "../types/aegis";
import { getStageColor, resolveAffectedNodeId } from "../utils/stage";
import { Topology2D } from "./Topology2D";

const STATUS_COLOR: Record<ServiceStatus, string> = {
  healthy: "#22735c",
  degraded: "#9a670a",
  critical: "#b1412a",
  unknown: "#55636e",
  unavailable: "#6b7780",
};

export function detectWebGL(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return !!(
      window.WebGLRenderingContext &&
      (canvas.getContext("webgl") || canvas.getContext("experimental-webgl"))
    );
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
          <meshBasicMaterial color={isSelected ? "#2a6f9a" : stageColor} />
        </mesh>
      )}
      <Html position={[0, 0.65, 0]} center distanceFactor={10} style={{ pointerEvents: "none" }}>
        <div
          className="mono"
          style={{
            backgroundColor: "var(--cb-float)",
            border: `1px solid ${isSelected ? "var(--cb-text)" : color}`,
            color: "var(--cb-text)",
            fontSize: 10,
            padding: "2px 6px",
            borderRadius: 6,
            boxShadow: "0 2px 6px rgba(0,0,0,0.16)",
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
  const theme = useAegisStore((s) => s.theme);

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
    return <div className="cb-faint p-5 text-[12.5px]">NO TOPOLOGY DATA AVAILABLE</div>;
  }

  if (!webglOk) {
    return (
      <div className="flex flex-1 flex-col">
        <div
          className="mono border-b border-[var(--aegis-sem-medium-border)] bg-[var(--aegis-sem-medium-bg)] px-3.5 py-2 text-[11.5px] text-[var(--aegis-sem-medium)]"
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
  const sceneBg = theme === "dark" ? "#0f171c" : "#f3f5f6";
  const gridMain = theme === "dark" ? "#3b5160" : "#b8c4cc";
  const gridSub = theme === "dark" ? "#1c2830" : "#dde3e7";
  const defaultEdgeColor = theme === "dark" ? "#5a7282" : "#8c9ba5";

  return (
    <WebGLErrorBoundary
      fallback={
        <div className="flex flex-1 flex-col">
          <div className="mono border-b border-[var(--aegis-sem-medium-border)] bg-[var(--aegis-sem-medium-bg)] px-3.5 py-2 text-[11.5px] text-[var(--aegis-sem-medium)]">
            3D WebGL context error — switched to 2D topology fallback.
          </div>
          <Topology2D />
        </div>
      }
    >
      <div className="flex flex-1 flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--cb-line)] bg-[var(--cb-well)] px-3.5 py-2">
          <span className="mono text-[10.5px] font-bold" style={{ color: stageColor }}>
            {detail ? `${detail.id} • ${stageLabel}` : "NO ACTIVE INCIDENT"}
          </span>
          <span className="mono cb-muted text-[10px]">
            {reducedMotion
              ? "Static mode (prefers-reduced-motion)"
              : "Drag to orbit • Scroll to zoom • Click node to inspect"}
          </span>
        </div>
        <div style={{ height: 410, backgroundColor: sceneBg }}>
          <Canvas frameloop="demand" camera={{ position: [0, 2, 11], fov: 48 }}>
            <StageInvalidator triggerKey={triggerKey} />
            <color attach="background" args={[sceneBg]} />
            <ambientLight intensity={0.85} />
            <directionalLight position={[6, 10, 8]} intensity={0.95} />
            <gridHelper args={[20, 20, gridMain, gridSub]} position={[0, -4, 0]} />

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
                  color={
                    touchesSelected
                      ? theme === "dark"
                        ? "#e8eef1"
                        : "#14202a"
                      : touchesAffected
                      ? stageColor
                      : defaultEdgeColor
                  }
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
