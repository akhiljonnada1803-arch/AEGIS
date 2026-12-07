import React from "react";
import { useAegisStore } from "../store/useAegisStore";
import { fmtAge } from "../utils/fmt";
import { Equaliser, KpiTile, MiniBars, MiniRing } from "./ui/corbel-primitives";

export const KpiStrip: React.FC = () => {
  const backendReachable = useAegisStore((s) => s.backendReachable);
  const isLoadingSnapshot = useAegisStore((s) => s.isLoadingSnapshot);
  const incidents = useAegisStore((s) => s.incidents);
  const approvals = useAegisStore((s) => s.approvals);
  const detail = useAegisStore((s) => s.selectedIncidentDetail);
  const lastSnapshotAt = useAegisStore((s) => s.connection.lastSnapshotAt);
  const setActiveNav = useAegisStore((s) => s.setActiveNav);

  if (isLoadingSnapshot && incidents.length === 0 && !lastSnapshotAt) {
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
      <div className="cb-pane px-5 py-3.5 text-xs font-medium text-[var(--cb-muted)]">
        Gateway metrics and live counts are paused until backend connectivity is restored.
      </div>
    );
  }

  const totalIncidents = incidents.length;
  const activeIncidents = incidents.filter((i) => !["standby", "resolved", "rejected"].includes(i.status)).length;
  const criticalIncidents = incidents.filter((i) => i.status !== "standby" && i.severity === "critical").length;
  const pendingApprovals = approvals.filter((a) => a.status === "pending").length;
  const resolvedIncidents = incidents.filter((i) => i.status === "resolved").length;
  const standbyCount = incidents.filter((i) => i.status === "standby").length;
  const verificationVerdict = detail?.verification?.verdict?.toUpperCase() ?? null;
  const resolvedShare = totalIncidents > 0 ? resolvedIncidents / totalIncidents : 0;

  return (
    <section aria-label="Key metrics" className="grid-kpi">
      <KpiTile
        i={0}
        tone="sky"
        label="Total Incidents"
        tip="All scenarios and live incidents registered in the FastAPI gateway."
        value={String(totalIncidents)}
        sub={`${standbyCount} standby • synced ${fmtAge(lastSnapshotAt)}`}
        actionLabel="See registry"
        onAction={() => setActiveNav("incidents")}
      >
        <MiniBars values={[Math.max(1, standbyCount), Math.max(1, activeIncidents + resolvedIncidents), Math.max(1, totalIncidents)]} />
      </KpiTile>

      <KpiTile
        i={1}
        tone="mint"
        label="Active Incidents"
        tip="Incidents currently investigating, validating, or awaiting approval."
        value={String(activeIncidents)}
        sub="gateway / orchestrator"
        actionLabel="Inspect active"
        onAction={() => setActiveNav("investigation")}
      >
        <Equaliser values={[0.35, 0.55, 0.45, Math.min(1, 0.3 + activeIncidents * 0.2), 0.7, Math.min(1, 0.4 + activeIncidents * 0.25)]} />
      </KpiTile>

      <KpiTile
        i={2}
        tone="coral"
        label="Critical Active"
        tip="Non-standby incidents with critical P1 severity."
        value={String(criticalIncidents)}
        sub="p1 severity active"
        actionLabel="View topology"
        onAction={() => setActiveNav("infrastructure")}
      >
        <MiniBars values={[1, Math.max(1, totalIncidents - criticalIncidents), Math.max(1, criticalIncidents * 2)]} />
      </KpiTile>

      <KpiTile
        i={3}
        tone="lemon"
        label="Pending Approvals"
        tip="Human-in-the-loop remediation requests waiting for operator decision."
        value={String(pendingApprovals)}
        sub="human gate queue"
        actionLabel="Review queue"
        onAction={() => setActiveNav("approvals")}
      >
        <MiniRing share={approvals.length > 0 ? pendingApprovals / approvals.length : 0} />
      </KpiTile>

      <KpiTile
        i={4}
        tone="glass"
        label="Resolved Incidents"
        tip="Incidents verified as recovered after remediation."
        value={String(resolvedIncidents)}
        sub={verificationVerdict ? `last verdict: ${verificationVerdict}` : "post-fix verified"}
        actionLabel="See history"
        onAction={() => setActiveNav("history")}
      >
        <MiniRing share={resolvedShare} />
      </KpiTile>
    </section>
  );
};
