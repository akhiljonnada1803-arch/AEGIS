import React from "react";
import { useAegisStore } from "../store/useAegisStore";
import { fmtAge } from "../utils/fmt";

export const KpiStrip: React.FC = () => {
  const backendReachable = useAegisStore((s) => s.backendReachable);
  const isLoadingSnapshot = useAegisStore((s) => s.isLoadingSnapshot);
  const incidents = useAegisStore((s) => s.incidents);
  const approvals = useAegisStore((s) => s.approvals);
  const detail = useAegisStore((s) => s.selectedIncidentDetail);
  const lastSnapshotAt = useAegisStore((s) => s.connection.lastSnapshotAt);

  if (isLoadingSnapshot && incidents.length === 0 && backendReachable) {
    return (
      <div className="grid-kpi" aria-label="Loading metrics">
        {[1, 2, 3, 4, 5].map((i) => (
          <div key={i} className="panel" style={{ padding: "16px 18px", display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="skeleton" style={{ height: 12, width: "65%" }} />
            <div className="skeleton" style={{ height: 30, width: "40%" }} />
            <div className="skeleton" style={{ height: 10, width: "80%" }} />
          </div>
        ))}
      </div>
    );
  }

  if (!backendReachable) {
    return (
      <div
        className="panel"
        style={{
          padding: "14px 18px",
          borderColor: "var(--aegis-sem-critical-border)",
          backgroundColor: "var(--aegis-sem-critical-bg)",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
        }}
      >
        <div>
          <div className="mono" style={{ fontSize: 13, fontWeight: 700, color: "var(--aegis-sem-critical)" }}>
            BACKEND UNREACHABLE — NO DATA AVAILABLE
          </div>
          <div style={{ fontSize: 12.5, color: "var(--aegis-ink-primary)", marginTop: 2 }}>
            FastAPI gateway connection lost. Metrics and service statuses are unavailable (not zero).
          </div>
        </div>
        <span
          className="status-badge mono"
          style={{
            color: "var(--aegis-sem-critical)",
            borderColor: "var(--aegis-sem-critical-border)",
            backgroundColor: "#FFFFFF",
          }}
        >
          DISCONNECTED
        </span>
      </div>
    );
  }

  const totalIncidents = incidents.length;
  const activeIncidents = incidents.filter((i) => !["standby", "resolved", "rejected"].includes(i.status)).length;
  const criticalIncidents = incidents.filter((i) => i.status !== "standby" && i.severity === "critical").length;
  const pendingApprovals = approvals.filter((a) => a.status === "pending").length;
  const resolvedIncidents = incidents.filter((i) => i.status === "resolved").length;
  const verificationVerdict = detail?.verification?.verdict?.toUpperCase() ?? null;

  const cards = [
    {
      label: "TOTAL INCIDENTS",
      value: String(totalIncidents),
      sub: `${incidents.filter((i) => i.status === "standby").length} standby • synced ${fmtAge(lastSnapshotAt)}`,
      accent: "#54152B",
    },
    {
      label: "ACTIVE INCIDENTS",
      value: String(activeIncidents),
      sub: "gateway/orchestrator",
      accent: activeIncidents > 0 ? "#C65B32" : "#74656B",
    },
    {
      label: "CRITICAL INCIDENTS",
      value: String(criticalIncidents),
      sub: "p1 severity active",
      accent: criticalIncidents > 0 ? "#B42332" : "#74656B",
    },
    {
      label: "PENDING APPROVALS",
      value: String(pendingApprovals),
      sub: "human gate queue",
      accent: pendingApprovals > 0 ? "#A66C16" : "#74656B",
    },
    {
      label: "RESOLVED INCIDENTS",
      value: String(resolvedIncidents),
      sub: verificationVerdict ? `last verdict: ${verificationVerdict}` : "post-fix verified",
      accent: resolvedIncidents > 0 || verificationVerdict === "RECOVERED" ? "#187A56" : "#74656B",
    },
  ];

  return (
    <div className="grid-kpi">
      {cards.map((c) => (
        <div
          key={c.label}
          className="panel"
          style={{
            padding: "16px 18px",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            gap: 8,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
            <span
              className="mono"
              style={{
                fontSize: 10.5,
                fontWeight: 700,
                letterSpacing: "0.06em",
                color: "var(--aegis-ink-secondary)",
              }}
            >
              {c.label}
            </span>
            <span
              style={{
                width: 8,
                height: 8,
                borderRadius: 999,
                backgroundColor: c.accent,
                flexShrink: 0,
              }}
            />
          </div>

          <div
            className="font-heading tabular-nums"
            style={{
              fontSize: 30,
              fontWeight: 800,
              lineHeight: 1.05,
              color: "var(--aegis-ink-primary)",
            }}
          >
            {c.value}
          </div>

          <div className="mono" style={{ fontSize: 10.5, color: "var(--aegis-ink-muted)" }}>
            {c.sub}
          </div>
        </div>
      ))}
    </div>
  );
};
