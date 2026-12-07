import React, { useMemo, useState } from "react";
import {
  Activity,
  Cpu,
  Database,
  HelpCircle,
  Maximize2,
  Search,
  Server,
  Shield,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import type { ServiceStatus, TopologyNode } from "../types/aegis";
import { AegisLogo } from "./ui/corbel-primitives";

const STATUS_META: Record<
  ServiceStatus,
  { label: string; color: string; bg: string; border: string }
> = {
  healthy: {
    label: "Healthy",
    color: "var(--aegis-sem-healthy)",
    bg: "var(--aegis-sem-healthy-bg)",
    border: "var(--aegis-sem-healthy-border)",
  },
  degraded: {
    label: "Degraded",
    color: "var(--aegis-sem-medium)",
    bg: "var(--aegis-sem-medium-bg)",
    border: "var(--aegis-sem-medium-border)",
  },
  critical: {
    label: "Critical",
    color: "var(--aegis-sem-critical)",
    bg: "var(--aegis-sem-critical-bg)",
    border: "var(--aegis-sem-critical-border)",
  },
  unknown: {
    label: "Unknown",
    color: "var(--cb-muted)",
    bg: "var(--cb-well)",
    border: "var(--cb-line)",
  },
  unavailable: {
    label: "Unavailable",
    color: "var(--aegis-sem-critical)",
    bg: "var(--aegis-sem-critical-bg)",
    border: "var(--aegis-sem-critical-border)",
  },
};

function nodeIcon(type: string) {
  const t = type.toLowerCase();
  if (t.includes("db") || t.includes("store") || t.includes("cache")) return Database;
  if (t.includes("mcp") || t.includes("agent") || t.includes("gateway")) return Cpu;
  if (t.includes("security") || t.includes("auth")) return Shield;
  if (t.includes("metric") || t.includes("log")) return Activity;
  return Server;
}

export const RadialTopologyMap: React.FC = () => {
  const topology = useAegisStore((s) => s.topology);
  const selectedNodeId = useAegisStore((s) => s.selectedNodeId);
  const setSelectedNodeId = useAegisStore((s) => s.setSelectedNodeId);
  const setActiveNav = useAegisStore((s) => s.setActiveNav);

  const [search, setSearch] = useState("");
  const [showHelp, setShowHelp] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [statusFilters, setStatusFilters] = useState<Record<string, boolean>>({
    healthy: true,
    degraded: true,
    critical: true,
    other: true,
  });
  const [layerFilter, setLayerFilter] = useState<string>("all");

  const nodes = topology?.nodes ?? [];
  const edges = topology?.edges ?? [];

  const layers = useMemo(() => {
    const set = new Set<string>();
    for (const n of nodes) {
      if (n.layer) set.add(n.layer);
    }
    return Array.from(set);
  }, [nodes]);

  const statusCounts = useMemo(() => {
    let healthy = 0;
    let degraded = 0;
    let critical = 0;
    for (const n of nodes) {
      if (n.status === "healthy") healthy += 1;
      else if (n.status === "degraded") degraded += 1;
      else if (n.status === "critical" || n.status === "unavailable") critical += 1;
    }
    return { healthy, degraded, critical };
  }, [nodes]);

  const visibleNodeIds = useMemo(() => {
    const q = search.trim().toLowerCase();
    const out = new Set<string>();
    for (const n of nodes) {
      const bucket =
        n.status === "healthy"
          ? "healthy"
          : n.status === "degraded"
          ? "degraded"
          : n.status === "critical" || n.status === "unavailable"
          ? "critical"
          : "other";
      if (!statusFilters[bucket]) continue;
      if (layerFilter !== "all" && n.layer !== layerFilter) continue;
      if (
        q &&
        !n.name.toLowerCase().includes(q) &&
        !n.id.toLowerCase().includes(q) &&
        !n.layer.toLowerCase().includes(q)
      ) {
        continue;
      }
      out.add(n.id);
    }
    return out;
  }, [nodes, search, statusFilters, layerFilter]);

  // Compute deterministic hub-and-spoke coordinates in a 720x460 viewBox
  const layout = useMemo(() => {
    const cx = 360;
    const cy = 230;
    const positions = new Map<string, { x: number; y: number; ring: "inner" | "outer" }>();
    if (nodes.length === 0) return { cx, cy, positions };

    const innerNodes: TopologyNode[] = [];
    const outerNodes: TopologyNode[] = [];
    nodes.forEach((n, idx) => {
      const l = (n.layer || "").toLowerCase();
      if (
        l.includes("core") ||
        l.includes("gateway") ||
        l.includes("control") ||
        l.includes("infra") ||
        (nodes.length > 6 && idx < Math.ceil(nodes.length / 3))
      ) {
        innerNodes.push(n);
      } else {
        outerNodes.push(n);
      }
    });

    const placeRing = (list: TopologyNode[], rx: number, ry: number, ring: "inner" | "outer", offset: number) => {
      const count = list.length;
      if (count === 0) return;
      list.forEach((node, i) => {
        const angle = offset + (2 * Math.PI * i) / count;
        positions.set(node.id, {
          x: cx + rx * Math.cos(angle),
          y: cy + ry * Math.sin(angle),
          ring,
        });
      });
    };

    if (outerNodes.length === 0) {
      placeRing(innerNodes, 195, 145, "outer", -Math.PI / 2);
    } else {
      placeRing(innerNodes, 125, 92, "inner", -Math.PI / 2);
      placeRing(outerNodes, 255, 172, "outer", -Math.PI / 2 + Math.PI / Math.max(2, outerNodes.length));
    }

    return { cx, cy, positions };
  }, [nodes]);

  const selectedNode = nodes.find((n) => n.id === selectedNodeId) ?? null;

  const toggleStatusFilter = (key: string) => {
    setStatusFilters((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <div className="relative flex flex-1 flex-col justify-between gap-3 p-3.5">
      {/* Top Centered Search Bar + Help Popover */}
      <div className="relative z-10 mx-auto flex w-full max-w-[380px] items-center gap-2">
        <div className="relative flex-1">
          <Search
            size={14}
            aria-hidden="true"
            className="cb-muted pointer-events-none absolute left-3 top-1/2 -translate-y-1/2"
          />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search services or nodes..."
            aria-label="Search topology nodes"
            className="h-9 w-full rounded-full border border-[var(--cb-line)] bg-[var(--cb-surface)] pl-9 pr-8 text-xs text-[var(--cb-text)] shadow-sm outline-none focus:border-[var(--cb-pill)]"
          />
          {search && (
            <button
              type="button"
              onClick={() => setSearch("")}
              aria-label="Clear search"
              className="cb-muted absolute right-2.5 top-1/2 -translate-y-1/2 border-0 bg-transparent p-0.5 hover:text-[var(--cb-text)]"
            >
              <X size={13} />
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={() => setShowHelp((v) => !v)}
          aria-label="Topology map help"
          aria-expanded={showHelp}
          className="grid h-8 w-8 flex-none place-items-center rounded-full border border-[var(--cb-line)] bg-[var(--cb-surface)] text-[var(--cb-muted)] hover:text-[var(--cb-text)]"
        >
          <HelpCircle size={15} />
        </button>

        {showHelp && (
          <div
            role="dialog"
            aria-label="Find a service"
            className="cb-float absolute right-0 top-[calc(100%+8px)] z-30 w-64 rounded-[16px] p-3 text-xs shadow-lg"
          >
            <div className="font-bold text-[var(--cb-text)]">Find a service</div>
            <p className="cb-muted m-0 mt-1 leading-relaxed">
              Search or click any node to inspect its live health status and dependencies on the AEGIS radial map.
            </p>
          </div>
        )}
      </div>

      {/* Radial Hub-and-Spoke Topology Canvas */}
      <div className="relative min-h-[360px] flex-1 overflow-hidden rounded-[16px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)]">
        {nodes.length === 0 ? (
          <div className="cb-faint flex h-full min-h-[360px] items-center justify-center p-6 text-center text-xs">
            Waiting for topology snapshot from AEGIS Gateway...
          </div>
        ) : (
          <svg
            viewBox="0 0 720 460"
            className="h-full w-full select-none"
            role="img"
            aria-label="AEGIS radial service topology map"
          >
            <defs>
              <radialGradient id="aegis-hub-glow" cx="50%" cy="50%" r="50%">
                <stop offset="0%" stopColor="var(--cb-c1)" stopOpacity="0.22" />
                <stop offset="65%" stopColor="var(--cb-c2)" stopOpacity="0.08" />
                <stop offset="100%" stopColor="var(--cb-c2)" stopOpacity="0" />
              </radialGradient>
            </defs>

            <g
              transform={`translate(${layout.cx}, ${layout.cy}) scale(${zoom}) translate(${-layout.cx}, ${-layout.cy})`}
            >
              {/* Concentric radial guide rings */}
              <circle cx={layout.cx} cy={layout.cy} r={82} fill="url(#aegis-hub-glow)" />
              <circle
                cx={layout.cx}
                cy={layout.cy}
                r={105}
                fill="none"
                stroke="var(--cb-line)"
                strokeDasharray="3 5"
                strokeWidth={1.2}
              />
              <circle
                cx={layout.cx}
                cy={layout.cy}
                r={215}
                fill="none"
                stroke="var(--cb-line)"
                strokeDasharray="2 6"
                strokeWidth={1}
              />

              {/* Hub-to-node spokes */}
              {nodes.map((node) => {
                const pos = layout.positions.get(node.id);
                if (!pos) return null;
                const visible = visibleNodeIds.has(node.id);
                const isSelected = selectedNodeId === node.id;
                const stMeta = STATUS_META[node.status] ?? STATUS_META.unknown;
                return (
                  <line
                    key={`spoke-${node.id}`}
                    x1={layout.cx}
                    y1={layout.cy}
                    x2={pos.x}
                    y2={pos.y}
                    stroke={isSelected ? stMeta.color : "var(--cb-c1)"}
                    strokeOpacity={visible ? (isSelected ? 0.85 : 0.28) : 0.08}
                    strokeWidth={isSelected ? 2.2 : 1.25}
                  />
                );
              })}

              {/* Dependency edges between nodes */}
              {edges.map((edge, idx) => {
                const src = layout.positions.get(edge.source);
                const dst = layout.positions.get(edge.target);
                if (!src || !dst) return null;
                const active = visibleNodeIds.has(edge.source) && visibleNodeIds.has(edge.target);
                return (
                  <line
                    key={`edge-${edge.source}-${edge.target}-${idx}`}
                    x1={src.x}
                    y1={src.y}
                    x2={dst.x}
                    y2={dst.y}
                    stroke="var(--cb-c2)"
                    strokeOpacity={active ? 0.55 : 0.1}
                    strokeWidth={1.5}
                    strokeDasharray="4 3"
                  />
                );
              })}

              {/* Central AEGIS Hub */}
              <g
                transform={`translate(${layout.cx}, ${layout.cy})`}
                onClick={() => setSelectedNodeId(null)}
                style={{ cursor: "pointer" }}
              >
                <circle r={34} fill="var(--cb-surface)" stroke="var(--cb-c1)" strokeWidth={3} />
                <circle r={26} fill="var(--cb-pill)" />
              </g>

              {/* Service / Infrastructure Nodes */}
              {nodes.map((node) => {
                const pos = layout.positions.get(node.id);
                if (!pos) return null;
                const visible = visibleNodeIds.has(node.id);
                const isSelected = selectedNodeId === node.id;
                const stMeta = STATUS_META[node.status] ?? STATUS_META.unknown;
                const Icon = nodeIcon(node.type || node.layer);
                const shortName =
                  node.name.length > 16 ? `${node.name.slice(0, 14)}…` : node.name;

                return (
                  <g
                    key={node.id}
                    transform={`translate(${pos.x}, ${pos.y})`}
                    role="button"
                    tabIndex={0}
                    aria-label={`${node.name} (${stMeta.label})`}
                    onClick={() => setSelectedNodeId(isSelected ? null : node.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setSelectedNodeId(isSelected ? null : node.id);
                      }
                    }}
                    style={{
                      cursor: "pointer",
                      opacity: visible ? 1 : 0.2,
                      transition: "opacity 150ms ease",
                    }}
                  >
                    {isSelected && (
                      <circle r={24} fill={stMeta.color} fillOpacity={0.18} />
                    )}
                    <circle
                      r={17}
                      fill="var(--cb-surface)"
                      stroke={stMeta.color}
                      strokeWidth={isSelected ? 3 : 2}
                    />
                    <foreignObject x={-9} y={-9} width={18} height={18} style={{ pointerEvents: "none" }}>
                      <div className="flex h-full w-full items-center justify-center">
                        <Icon size={12} style={{ color: stMeta.color }} />
                      </div>
                    </foreignObject>
                    <text
                      y={29}
                      textAnchor="middle"
                      fontSize="10.5"
                      fontWeight={isSelected ? 700 : 600}
                      fill="var(--cb-text)"
                    >
                      {shortName}
                    </text>
                  </g>
                );
              })}
            </g>
          </svg>
        )}

        {/* Central Hub Logo Overlay (crisp SVG icon centered in viewBox) */}
        {nodes.length > 0 && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <div
              className="flex h-9 w-9 items-center justify-center text-[var(--cb-on-pill)]"
              style={{ transform: `scale(${Math.min(1.2, Math.max(0.8, zoom))})` }}
            >
              <AegisLogo className="h-5 w-5" />
            </div>
          </div>
        )}

        {/* Selected Node Floating Inspector */}
        {selectedNode && (
          <div className="cb-float absolute left-3 top-3 z-20 flex max-w-[260px] flex-col gap-1.5 rounded-[14px] p-3 text-xs shadow-md">
            <div className="flex items-center justify-between gap-2">
              <span className="mono font-bold text-[var(--cb-text)]">{selectedNode.name}</span>
              <button
                type="button"
                onClick={() => setSelectedNodeId(null)}
                aria-label="Close node inspector"
                className="cb-muted border-0 bg-transparent p-0.5 hover:text-[var(--cb-text)]"
              >
                <X size={13} />
              </button>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className="status-badge"
                style={{
                  color: (STATUS_META[selectedNode.status] ?? STATUS_META.unknown).color,
                  backgroundColor: (STATUS_META[selectedNode.status] ?? STATUS_META.unknown).bg,
                  borderColor: (STATUS_META[selectedNode.status] ?? STATUS_META.unknown).border,
                }}
              >
                {selectedNode.status}
              </span>
              <span className="mono cb-muted text-[10.5px]">layer: {selectedNode.layer}</span>
            </div>
            <button
              type="button"
              onClick={() => setActiveNav("incidents")}
              className="btn-secondary mt-1 w-full justify-center py-1 text-[11px]"
            >
              Inspect Incidents
            </button>
          </div>
        )}

        {/* Bottom-Right Zoom Controls */}
        <div className="absolute bottom-3 right-3 z-10 flex flex-col overflow-hidden rounded-[12px] border border-[var(--cb-line)] bg-[var(--cb-surface)] shadow-sm">
          <button
            type="button"
            onClick={() => setZoom(1)}
            aria-label="Reset zoom"
            className="grid h-8 w-8 place-items-center border-0 border-b border-[var(--cb-line)] bg-transparent text-[var(--cb-text)] hover:bg-[var(--cb-well)]"
          >
            <Maximize2 size={13} />
          </button>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(1.6, Number((z + 0.15).toFixed(2))))}
            aria-label="Zoom in"
            className="grid h-8 w-8 place-items-center border-0 border-b border-[var(--cb-line)] bg-transparent text-[var(--cb-text)] hover:bg-[var(--cb-well)]"
          >
            <ZoomIn size={13} />
          </button>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.max(0.7, Number((z - 0.15).toFixed(2))))}
            aria-label="Zoom out"
            className="grid h-8 w-8 place-items-center border-0 bg-transparent text-[var(--cb-text)] hover:bg-[var(--cb-well)]"
          >
            <ZoomOut size={13} />
          </button>
        </div>
      </div>

      {/* Bottom Filterable Legend Pills */}
      <div className="flex flex-wrap items-center justify-center gap-1.5">
        <button
          type="button"
          onClick={() => setLayerFilter("all")}
          className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
            layerFilter === "all"
              ? "border-[var(--cb-pill)] bg-[var(--cb-pill)] text-[var(--cb-on-pill)]"
              : "border-[var(--cb-line)] bg-[var(--cb-surface)] text-[var(--cb-muted)]"
          }`}
        >
          All Layers ({nodes.length})
        </button>
        {layers.map((layer) => (
          <button
            key={layer}
            type="button"
            onClick={() => setLayerFilter((prev) => (prev === layer ? "all" : layer))}
            className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
              layerFilter === layer
                ? "border-[var(--cb-pill)] bg-[var(--cb-pill)] text-[var(--cb-on-pill)]"
                : "border-[var(--cb-line)] bg-[var(--cb-surface)] text-[var(--cb-muted)]"
            }`}
          >
            {layer}
          </button>
        ))}

        {(
          [
            { key: "healthy", label: `Healthy (${statusCounts.healthy})`, color: "var(--aegis-sem-healthy)" },
            { key: "degraded", label: `Degraded (${statusCounts.degraded})`, color: "var(--aegis-sem-medium)" },
            { key: "critical", label: `Critical (${statusCounts.critical})`, color: "var(--aegis-sem-critical)" },
          ] as const
        ).map((item) => {
          const active = statusFilters[item.key];
          return (
            <button
              key={item.key}
              type="button"
              aria-pressed={active}
              onClick={() => toggleStatusFilter(item.key)}
              className="inline-flex items-center gap-1.5 rounded-full border border-[var(--cb-line)] bg-[var(--cb-surface)] px-2.5 py-1 text-[11px] font-semibold text-[var(--cb-text)]"
              style={{ opacity: active ? 1 : 0.45 }}
            >
              <span
                className="h-2 w-2 rounded-full"
                style={{ backgroundColor: item.color }}
                aria-hidden="true"
              />
              {item.label}
            </button>
          );
        })}
      </div>
    </div>
  );
};
