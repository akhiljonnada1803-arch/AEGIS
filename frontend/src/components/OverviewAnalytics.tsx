import React from "react";
import { ArrowRight } from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import { Gauge, InfoDot, Land } from "./ui/corbel-primitives";

export const OverviewAnalytics: React.FC = () => {
  const incidents = useAegisStore((s) => s.incidents);
  const events = useAegisStore((s) => s.events);
  const health = useAegisStore((s) => s.health);
  const securityStatus = useAegisStore((s) => s.securityStatus);
  const metrics = useAegisStore((s) => s.metrics);
  const setActiveNav = useAegisStore((s) => s.setActiveNav);

  // Severity distribution from real gateway incidents
  const criticalCount = incidents.filter((i) => i.severity === "critical").length;
  const degradedCount = incidents.filter((i) => i.severity === "degraded" || i.severity === "high").length;
  const mediumCount = incidents.filter((i) => i.severity === "medium" || i.severity === "warning").length;
  const otherCount = Math.max(0, incidents.length - criticalCount - degradedCount - mediumCount);
  const total = Math.max(1, incidents.length);

  const severityRows = [
    { label: "Critical", count: criticalCount, color: "var(--aegis-sem-critical)", pct: Math.round((criticalCount / total) * 100) },
    { label: "High / Degraded", count: degradedCount, color: "var(--aegis-sem-high)", pct: Math.round((degradedCount / total) * 100) },
    { label: "Medium", count: mediumCount, color: "var(--aegis-sem-medium)", pct: Math.round((mediumCount / total) * 100) },
    { label: "Informational / Other", count: otherCount, color: "var(--cb-c1)", pct: Math.round((otherCount / total) * 100) },
  ];

  // Group live SSE events by actual event type (never fabricated time buckets)
  const eventCountsByType = events.reduce<Record<string, number>>((acc, ev) => {
    acc[ev.event] = (acc[ev.event] ?? 0) + 1;
    return acc;
  }, {});
  const topEventTypes = Object.entries(eventCountsByType)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 6);
  const maxEventTypeCount = Math.max(1, ...topEventTypes.map(([, c]) => c));

  const depEntries = health ? Object.entries(health.dependencies) : [];
  const healthyDeps = depEntries.filter(([, st]) =>
    ["healthy", "available", "connected", "live"].includes(st),
  ).length;

  // Deterministic readiness score from real gateway health & security flags
  const depRatio = depEntries.length > 0 ? healthyDeps / depEntries.length : 0;
  const secBonus =
    (securityStatus?.key_separation_valid ? 15 : 0) +
    (securityStatus?.enforce_validation ? 15 : 0);
  const readinessScore = health
    ? Math.round(depRatio * 70 + secBonus)
    : 0;

  const totalMetricCounters = metrics
    ? Object.values(metrics.counters || {}).reduce(
        (sum, grp) => sum + Object.values(grp).reduce((s, n) => s + n, 0),
        0,
      )
    : 0;

  return (
    <div className="grid-analytics">
      {/* Corbel Solid Ocean Readiness Gauge Card */}
      <Land
        i={0}
        label="System readiness score"
        className="cb-ocean col-span-12 flex flex-col justify-between p-5 xl:col-span-4"
      >
        <header className="mb-3 flex items-center justify-between gap-2">
          <h2 className="m-0 flex items-center gap-1.5 text-[15px] font-semibold">
            Operational Readiness
            <InfoDot text="Computed from live dependency health (70%) plus key separation and validation guard enforcement (30%)." />
          </h2>
          <span className="status-badge">
            {health?.gateway?.toUpperCase() ?? "OFFLINE"}
          </span>
        </header>

        <Gauge
          score={readinessScore}
          subLabel="of 100 readiness"
          ariaLabel={`Operational readiness score ${readinessScore} of 100`}
        />

        <div className="mt-4 grid gap-1.5">
          <div className="flex items-center justify-between text-[12.5px]">
            <span className="cb-muted">Healthy Dependencies</span>
            <strong className="mono">{health ? `${healthyDeps} / ${depEntries.length}` : "Unavailable"}</strong>
          </div>
          <div className="flex items-center justify-between text-[12.5px]">
            <span className="cb-muted">Key Separation</span>
            <strong className="mono">
              {securityStatus ? (securityStatus.key_separation_valid ? "VERIFIED" : "VIOLATION") : "Unavailable"}
            </strong>
          </div>
          <div className="flex items-center justify-between text-[12.5px]">
            <span className="cb-muted">Validation Guard</span>
            <strong className="mono">
              {securityStatus ? (securityStatus.enforce_validation ? "ENFORCED" : "DISABLED") : "Unavailable"}
            </strong>
          </div>
          <button
            type="button"
            onClick={() => setActiveNav("health")}
            className="mt-2 inline-flex items-center gap-1.5 self-start border-0 bg-transparent p-0 text-[12.5px] font-semibold text-current underline decoration-[var(--cb-line-2)] underline-offset-[3px] hover:decoration-current"
          >
            Inspect health &amp; metrics <ArrowRight size={14} aria-hidden="true" />
          </button>
        </div>
      </Land>

      {/* Severity Distribution */}
      <Land
        i={1}
        label="Severity distribution"
        className="cb-pane col-span-12 flex flex-col p-5 md:col-span-6 xl:col-span-4"
      >
        <header className="mb-3.5 flex items-center justify-between gap-2">
          <h2 className="m-0 flex items-center gap-1.5 text-[15px] font-semibold">
            Severity Distribution
            <InfoDot text="Proportion of registered and active incidents by severity level." />
          </h2>
          <span className="mono cb-faint text-[11.5px] font-semibold">{incidents.length} total</span>
        </header>

        <div className="flex flex-1 flex-col justify-between gap-3">
          <div className="cb-well flex h-2.5 overflow-hidden rounded-full">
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

          <div className="flex flex-col gap-2.5">
            {severityRows.map((row) => (
              <div key={row.label} className="flex items-center justify-between text-[13px]">
                <span className="flex items-center gap-2 text-[var(--cb-text)]">
                  <span
                    className="h-2.5 w-2.5 rounded-[3px]"
                    style={{ backgroundColor: row.color }}
                    aria-hidden="true"
                  />
                  {row.label}
                </span>
                <span className="mono font-bold text-[var(--cb-text)]">
                  {row.count}{" "}
                  <span className="cb-faint font-normal">({row.pct}%)</span>
                </span>
              </div>
            ))}
          </div>

          <div className="cb-muted flex justify-between border-t border-dashed border-[var(--cb-line-2)] pt-2.5 text-[12px]">
            <span>Active: {incidents.filter((i) => !["standby", "resolved", "rejected"].includes(i.status)).length}</span>
            <span>Resolved: {incidents.filter((i) => i.status === "resolved").length}</span>
            <span>Escalated: {incidents.filter((i) => i.status === "escalated").length}</span>
          </div>
        </div>
      </Land>

      {/* Live SSE Event Breakdown & Gateway Metrics */}
      <Land
        i={2}
        label="Telemetry breakdown"
        className="cb-pane col-span-12 flex flex-col p-5 md:col-span-6 xl:col-span-4"
      >
        <header className="mb-3.5 flex items-center justify-between gap-2">
          <h2 className="m-0 flex items-center gap-1.5 text-[15px] font-semibold">
            Telemetry &amp; Metrics
            <InfoDot text="Live SSE event counts by event type and process-local gateway counters from /api/metrics." />
          </h2>
          <span className="mono cb-faint text-[11.5px] font-semibold">{events.length} SSE</span>
        </header>

        <div className="flex flex-1 flex-col justify-between gap-3">
          {topEventTypes.length === 0 ? (
            <p className="cb-faint m-0 py-4 text-[12.5px]">
              No live SSE events recorded in this session yet. Trigger an incident scenario to observe telemetry flow.
            </p>
          ) : (
            <div className="flex flex-col gap-2">
              {topEventTypes.map(([evName, count]) => (
                <div key={evName} className="grid gap-1">
                  <div className="mono flex justify-between text-[11.5px]">
                    <span className="truncate font-semibold text-[var(--cb-text)]">{evName}</span>
                    <span className="cb-faint">{count}</span>
                  </div>
                  <div className="cb-well h-1.5 overflow-hidden rounded-full">
                    <div
                      className="h-full rounded-full"
                      style={{
                        width: `${Math.max(8, Math.round((count / maxEventTypeCount) * 100))}%`,
                        backgroundColor: "var(--cb-c1)",
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="cb-well grid grid-cols-2 gap-2 rounded-[14px] p-3 text-[11.5px]">
            <div>
              <span className="cb-faint block text-[10.5px]">METRICS SCOPE</span>
              <strong className="mono">{metrics?.scope ?? "unavailable"}</strong>
            </div>
            <div>
              <span className="cb-faint block text-[10.5px]">RECORDED OPS</span>
              <strong className="mono">{metrics ? totalMetricCounters : "—"}</strong>
            </div>
          </div>
        </div>
      </Land>
    </div>
  );
};
