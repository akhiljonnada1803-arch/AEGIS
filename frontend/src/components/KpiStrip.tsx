import React from "react";
import { useAegisStore } from "../store/useAegisStore";

function formatAge(iso: string | null): string {
  if (!iso) return "never";
  const sec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (sec < 60) return `${sec}s ago`;
  return `${Math.floor(sec / 60)}m ago`;
}

export const KpiStrip: React.FC = () => {
  const backendReachable = useAegisStore((s) => s.backendReachable);
  const incidents = useAegisStore((s) => s.incidents);
  const topology = useAegisStore((s) => s.topology);
  const approvals = useAegisStore((s) => s.approvals);
  const detail = useAegisStore((s) => s.selectedIncidentDetail);
  const lastSnapshotAt = useAegisStore((s) => s.connection.lastSnapshotAt);

  if (!backendReachable) {
    return (
      <div
        className="panel"
        style={{
          padding: 12,
          borderColor: "#ef4444",
          backgroundColor: "#1f0e10",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
        }}
      >
        <div>
          <div className="mono" style={{ fontSize: 13, fontWeight: 800, color: "#f87171" }}>
            BACKEND UNREACHABLE — NO DATA AVAILABLE
          </div>
          <div style={{ fontSize: 12, color: "#fca5a5" }}>
            FastAPI gateway connection lost. Metrics and service statuses are unavailable (not zero).
          </div>
        </div>
        <span className="status-badge mono" style={{ color: "#f87171", borderColor: "#ef4444" }}>
          DISCONNECTED
        </span>
      </div>
    );
  }

  const activeIncidents = incidents.filter((i) => !["standby", "resolved", "rejected"].includes(i.status)).length;
  const criticalIncidents = incidents.filter(
    (i) => i.status !== "standby" && i.severity === "critical"
  ).length;
  const degradedServices = (topology?.nodes || []).filter(
    (n) => n.status === "degraded" || n.status === "critical"
  ).length;
  const pendingApprovals = approvals.filter((a) => a.status === "pending").length;
  const verificationStatus = detail?.verification?.verdict
    ? detail.verification.verdict.toUpperCase()
    : "NOT VERIFIED";

  const cards = [
    {
      label: "ACTIVE INCIDENTS",
      value: String(activeIncidents),
      source: "gateway/orchestrator",
      color: activeIncidents > 0 ? "#f59e0b" : "#94a3b8",
    },
    {
      label: "CRITICAL INCIDENTS",
      value: String(criticalIncidents),
      source: "gateway/orchestrator",
      color: criticalIncidents > 0 ? "#ef4444" : "#94a3b8",
    },
    {
      label: "DEGRADED / CRIT SERVICES",
      value: topology ? String(degradedServices) : "UNAVAILABLE",
      source: "topology/live",
      color: degradedServices > 0 ? "#ef4444" : "#94a3b8",
    },
    {
      label: "PENDING APPROVALS",
      value: String(pendingApprovals),
      source: "approval_gate",
      color: pendingApprovals > 0 ? "#f59e0b" : "#94a3b8",
    },
    {
      label: "RECOVERY VERIFICATION",
      value: verificationStatus,
      source: detail?.verification ? "outcomes_verifier" : "none",
      color:
        verificationStatus === "RECOVERED"
          ? "#10b981"
          : verificationStatus.includes("FAIL")
          ? "#ef4444"
          : "#94a3b8",
    },
  ];

  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(5, minmax(0, 1fr))", gap: 12 }}>
      {cards.map((c) => (
        <div
          key={c.label}
          className="panel"
          style={{
            padding: "11px 14px",
            borderTop: `2px solid ${c.color}`,
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
          }}
        >
          <div className="mono" style={{ fontSize: 10, color: "#94a3b8", fontWeight: 700, letterSpacing: "0.05em" }}>
            {c.label}
          </div>
          <div
            className="mono"
            style={{
              fontSize: 21,
              fontWeight: 800,
              color: c.color,
              marginTop: 6,
              fontVariantNumeric: "tabular-nums",
              letterSpacing: "-0.02em",
            }}
          >
            {c.value}
          </div>
          <div className="mono" style={{ fontSize: 10, color: "#64748b", marginTop: 6, display: "flex", justifyContent: "space-between" }}>
            <span>src: {c.source}</span>
            <span>{formatAge(lastSnapshotAt)}</span>
          </div>
        </div>
      ))}
    </div>
  );
};

