import React from "react";
import { useAegisStore } from "../store/useAegisStore";

export const OverviewAnalytics: React.FC = () => {
  const incidents = useAegisStore((s) => s.incidents);
  const events = useAegisStore((s) => s.events);
  const health = useAegisStore((s) => s.health);
  const securityStatus = useAegisStore((s) => s.securityStatus);
  const setActiveNav = useAegisStore((s) => s.setActiveNav);

  // Severity distribution from real gateway incidents
  const criticalCount = incidents.filter((i) => i.severity === "critical").length;
  const degradedCount = incidents.filter((i) => i.severity === "degraded" || i.severity === "high").length;
  const mediumCount = incidents.filter((i) => i.severity === "medium" || i.severity === "warning").length;
  const healthyCount = Math.max(0, incidents.length - criticalCount - degradedCount - mediumCount);
  const total = Math.max(1, incidents.length);

  const severityRows = [
    { label: "Critical", count: criticalCount, color: "#B42332", pct: Math.round((criticalCount / total) * 100) },
    { label: "High / Degraded", count: degradedCount, color: "#C65B32", pct: Math.round((degradedCount / total) * 100) },
    { label: "Medium", count: mediumCount, color: "#A66C16", pct: Math.round((mediumCount / total) * 100) },
    { label: "Informational / Other", count: healthyCount, color: "#3568A8", pct: Math.round((healthyCount / total) * 100) },
  ];

  // Real event stream buckets (last 8 event groups by 1-minute or index window, no fabricated data)
  const bucketLabels = ["T-7", "T-6", "T-5", "T-4", "T-3", "T-2", "T-1", "NOW"];
  const bucketCounts = new Array(8).fill(0);
  if (events.length > 0) {
    events.slice(0, 64).forEach((_, idx) => {
      const b = Math.min(7, Math.floor((idx / Math.max(1, Math.min(64, events.length))) * 8));
      bucketCounts[7 - b] += 1;
    });
  }
  const maxBucket = Math.max(1, ...bucketCounts);

  const depEntries = health ? Object.entries(health.dependencies) : [];
  const healthyDeps = depEntries.filter(([, st]) =>
    ["healthy", "available", "connected", "live"].includes(st),
  ).length;

  return (
    <div className="grid-analytics">
      {/* Severity Distribution */}
      <div className="panel" style={{ display: "flex", flexDirection: "column" }}>
        <div className="panel-header">
          <span className="panel-title">Severity Distribution</span>
          <span className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
            {incidents.length} scenarios
          </span>
        </div>
        <div style={{ padding: "16px 18px", display: "flex", flexDirection: "column", gap: 12, flex: 1 }}>
          {/* Stacked Proportion Bar */}
          <div
            style={{
              height: 10,
              borderRadius: 999,
              backgroundColor: "var(--aegis-bg-subtle)",
              overflow: "hidden",
              display: "flex",
            }}
          >
            {incidents.length > 0 &&
              severityRows.map((row) =>
                row.count > 0 ? (
                  <div
                    key={row.label}
                    style={{
                      width: `${(row.count / total) * 100}%`,
                      backgroundColor: row.color,
                    }}
                    title={`${row.label}: ${row.count}`}
                  />
                ) : null,
              )}
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {severityRows.map((row) => (
              <div
                key={row.label}
                style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: 12.5 }}
              >
                <span style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--aegis-ink-primary)" }}>
                  <span style={{ width: 9, height: 9, borderRadius: 3, backgroundColor: row.color }} />
                  {row.label}
                </span>
                <span className="mono" style={{ fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
                  {row.count} <span style={{ color: "var(--aegis-ink-muted)", fontWeight: 400 }}>({row.pct}%)</span>
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Incident & Telemetry Activity Trend */}
      <div className="panel" style={{ display: "flex", flexDirection: "column" }}>
        <div className="panel-header">
          <span className="panel-title">Incident Telemetry Trend</span>
          <span className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
            {events.length} SSE events
          </span>
        </div>
        <div style={{ padding: "16px 18px", flex: 1, display: "flex", flexDirection: "column", justifyContent: "space-between", gap: 10 }}>
          {events.length === 0 ? (
            <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)", padding: "18px 0" }}>
              No live SSE events recorded in this session yet. Trigger an incident scenario to observe real-time telemetry flow.
            </div>
          ) : (
            <svg viewBox="0 0 320 96" style={{ width: "100%", height: 96, display: "block" }} aria-label="Incident event activity chart">
              {bucketCounts.map((val, idx) => {
                const barH = Math.max(4, Math.round((val / maxBucket) * 64));
                const x = idx * 38 + 10;
                const y = 74 - barH;
                return (
                  <g key={bucketLabels[idx]}>
                    <rect x={x} y={y} width={22} height={barH} rx={4} fill={idx === 7 ? "#54152B" : "#A44960"} />
                    <text
                      x={x + 11}
                      y={90}
                      textAnchor="middle"
                      fill="#74656B"
                      fontSize={9}
                      fontFamily="Arimo, sans-serif"
                    >
                      {bucketLabels[idx]}
                    </text>
                  </g>
                );
              })}
            </svg>
          )}
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11.5, color: "var(--aegis-ink-secondary)" }}>
            <span>Active: {incidents.filter((i) => !["standby", "resolved", "rejected"].includes(i.status)).length}</span>
            <span>Resolved: {incidents.filter((i) => i.status === "resolved").length}</span>
            <span>Escalated: {incidents.filter((i) => i.status === "escalated").length}</span>
          </div>
        </div>
      </div>

      {/* System Health Summary */}
      <div className="panel" style={{ display: "flex", flexDirection: "column" }}>
        <div className="panel-header">
          <span className="panel-title">System Health Summary</span>
          <button type="button" className="btn-secondary" onClick={() => setActiveNav("health")}>
            Details
          </button>
        </div>
        <div style={{ padding: "16px 18px", display: "flex", flexDirection: "column", gap: 10, flex: 1 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ fontSize: 12.5, color: "var(--aegis-ink-secondary)" }}>Gateway Status</span>
            <span
              className="status-badge"
              style={{
                color: health ? "var(--aegis-sem-healthy)" : "var(--aegis-sem-critical)",
                backgroundColor: health ? "var(--aegis-sem-healthy-bg)" : "var(--aegis-sem-critical-bg)",
                borderColor: health ? "var(--aegis-sem-healthy-border)" : "var(--aegis-sem-critical-border)",
              }}
            >
              {health?.gateway?.toUpperCase() ?? "OFFLINE"}
            </span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 12.5 }}>
            <span style={{ color: "var(--aegis-ink-secondary)" }}>Dependencies Healthy</span>
            <span className="mono" style={{ fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
              {health ? `${healthyDeps} / ${depEntries.length}` : "Unavailable"}
            </span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 12.5 }}>
            <span style={{ color: "var(--aegis-ink-secondary)" }}>Key Separation</span>
            <span
              className="mono"
              style={{
                fontWeight: 700,
                color: securityStatus?.key_separation_valid ? "var(--aegis-sem-healthy)" : "var(--aegis-ink-muted)",
              }}
            >
              {securityStatus ? (securityStatus.key_separation_valid ? "VERIFIED" : "VIOLATION") : "Unavailable"}
            </span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 12.5 }}>
            <span style={{ color: "var(--aegis-ink-secondary)" }}>Validation Guard</span>
            <span className="mono" style={{ fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
              {securityStatus ? (securityStatus.enforce_validation ? "ENFORCED" : "DISABLED") : "Unavailable"}
            </span>
          </div>
        </div>
      </div>
    </div>
  );
};
