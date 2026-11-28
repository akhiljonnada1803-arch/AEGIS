import React from "react";
import { useAegisStore } from "../store/useAegisStore";
import { EmptyState } from "./EmptyState";
import { fireToast } from "./Toast";

const PIPELINE_STEPS = [
  { step: "01", title: "Alert Ingestion", desc: "Real-time alert intake from /api/incidents and scenario triggers." },
  { step: "02", title: "Parallel Telemetry", desc: "Log, metric, and deploy analysts execute concurrently." },
  { step: "03", title: "Root-Cause Fusion", desc: "Deterministic temporal causality and pattern ranking." },
  { step: "04", title: "Human Approval Gate", desc: "Server-enforced HMAC approval before any remediation." },
  { step: "05", title: "Verified Recovery", desc: "Independent post-fix verification before closing." },
];

export const LandingPage: React.FC = () => {
  const {
    backendReachable,
    isLoadingSnapshot,
    snapshotError,
    health,
    incidents,
    approvals,
    topology,
    triggeringScenario,
    fetchSnapshot,
    triggerIncident,
    selectIncident,
    setActiveNav,
  } = useAegisStore();

  const pendingApprovals = approvals.filter((a) => a.status === "pending").length;
  const activeIncidents = incidents.filter((i) => !["standby", "resolved", "rejected"].includes(i.status)).length;

  return (
    <div
      style={{
        backgroundColor: "var(--aegis-bg-canvas)",
        color: "var(--aegis-ink-primary)",
        display: "flex",
        flexDirection: "column",
        gap: 20,
      }}
    >
      {/* Hero Banner */}
      <div
        className="panel"
        style={{
          padding: "24px 28px",
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 18,
          background: "linear-gradient(135deg, #FFFFFF 0%, #FCF9FA 65%, #F5E9EC 100%)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <svg width="44" height="44" viewBox="0 0 32 32" fill="none" aria-label="AEGIS Shield">
            <defs>
              <linearGradient id="aegis-landing-shield" x1="0" y1="0" x2="32" y2="32" gradientUnits="userSpaceOnUse">
                <stop offset="0" stopColor="#76263D" />
                <stop offset="1" stopColor="#30101D" />
              </linearGradient>
            </defs>
            <path
              d="M16 2.5 L28 7.5 C28 18.5 22.5 26.5 16 29.5 C9.5 26.5 4 18.5 4 7.5 Z"
              fill="url(#aegis-landing-shield)"
            />
            <path d="M16 9 L11 21 H14 L15 18 H17 L18 21 H21 L16 9 Z" fill="#FFFFFF" />
          </svg>
          <div>
            <div
              className="mono"
              style={{
                fontSize: 11,
                fontWeight: 700,
                letterSpacing: "0.08em",
                color: "var(--aegis-brand-800)",
                textTransform: "uppercase",
              }}
            >
              AEGIS Autonomous Incident Response
            </div>
            <h2 className="font-heading" style={{ margin: "4px 0 0", fontSize: 22, fontWeight: 800, color: "var(--aegis-ink-primary)" }}>
              Evidence-First Investigation &amp; Human-Gated Remediation
            </h2>
          </div>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 10 }}>
          <span
            className="status-badge"
            style={{
              borderColor: backendReachable ? "var(--aegis-sem-healthy-border)" : "var(--aegis-sem-critical-border)",
              backgroundColor: backendReachable ? "var(--aegis-sem-healthy-bg)" : "var(--aegis-sem-critical-bg)",
              color: backendReachable ? "var(--aegis-sem-healthy)" : "var(--aegis-sem-critical)",
            }}
          >
            {backendReachable
              ? `GATEWAY LIVE (${health?.execution_mode?.toUpperCase() ?? "UNKNOWN"})`
              : "BACKEND UNREACHABLE"}
          </span>
          <button type="button" className="btn-primary" onClick={() => setActiveNav("overview")}>
            Open Live Command Center
          </button>
          <button type="button" className="btn" onClick={() => setActiveNav("approvals")}>
            Approval Queue ({pendingApprovals})
          </button>
        </div>
      </div>

      {/* Loading / Error State */}
      {isLoadingSnapshot && (
        <div
          className="mono"
          style={{
            padding: "10px 14px",
            borderRadius: 8,
            backgroundColor: "var(--aegis-brand-100)",
            border: "1px solid var(--aegis-brand-300)",
            color: "var(--aegis-brand-800)",
            fontSize: 12,
          }}
        >
          Syncing live incident telemetry from FastAPI gateway...
        </div>
      )}

      {!backendReachable && (
        <div
          role="alert"
          className="mono"
          style={{
            padding: "12px 16px",
            borderRadius: 8,
            backgroundColor: "var(--aegis-sem-critical-bg)",
            border: "1px solid var(--aegis-sem-critical-border)",
            color: "var(--aegis-sem-critical)",
            fontSize: 12,
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <span>BACKEND UNREACHABLE — NO DATA AVAILABLE ({snapshotError ?? "Gateway offline"})</span>
          <button type="button" className="btn btn-reject" onClick={() => void fetchSnapshot()}>
            Retry
          </button>
        </div>
      )}

      {/* Live Telemetry Summary Cards */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 14 }}>
        {[
          { label: "Total Scenarios", value: String(incidents.length) },
          { label: "Active Incidents", value: String(activeIncidents) },
          { label: "Pending Approvals", value: String(pendingApprovals) },
          { label: "Topology Nodes", value: topology ? String(topology.nodes.length) : "Unavailable" },
        ].map((card) => (
          <div key={card.label} className="panel" style={{ padding: "14px 16px" }}>
            <div className="mono" style={{ fontSize: 10.5, fontWeight: 700, color: "var(--aegis-ink-secondary)", textTransform: "uppercase" }}>
              {card.label}
            </div>
            <div className="font-heading tabular-nums" style={{ fontSize: 26, fontWeight: 800, color: "var(--aegis-ink-primary)", marginTop: 6 }}>
              {card.value}
            </div>
          </div>
        ))}
      </div>

      {/* 5-Stage Pipeline Walkthrough */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(185px, 1fr))", gap: 12 }}>
        {PIPELINE_STEPS.map((st) => (
          <div key={st.step} className="panel" style={{ padding: 14 }}>
            <div className="mono" style={{ fontSize: 10.5, fontWeight: 700, color: "var(--aegis-brand-700)" }}>
              STAGE {st.step}
            </div>
            <div className="font-heading" style={{ fontSize: 14, fontWeight: 700, color: "var(--aegis-ink-primary)", marginTop: 4 }}>
              {st.title}
            </div>
            <div style={{ fontSize: 12, color: "var(--aegis-ink-secondary)", marginTop: 4, lineHeight: 1.45 }}>
              {st.desc}
            </div>
          </div>
        ))}
      </div>

      {/* Live Gateway Scenarios */}
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Registered Incident Scenarios (Live from /api/incidents)</span>
          <span className="status-badge">{incidents.length} available</span>
        </div>

        {incidents.length === 0 ? (
          <EmptyState
            icon="inbox"
            headline="No incident scenarios available"
            sub="Check gateway connectivity or scenario configuration."
          />
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 12, padding: 14 }}>
            {incidents.map((inc) => (
              <div
                key={inc.id}
                className="scenario-card"
                style={{
                  border: "1px solid var(--aegis-border)",
                  borderRadius: 10,
                  padding: 14,
                  backgroundColor: "var(--aegis-bg-canvas)",
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "space-between",
                  gap: 10,
                }}
              >
                <div>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <span className="mono" style={{ fontSize: 12.5, fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
                      {inc.id} • {inc.scenario || inc.affected_services.join(", ")}
                    </span>
                    <span
                      className="status-badge"
                      style={{
                        backgroundColor: inc.severity === "critical" ? "var(--aegis-sem-critical-bg)" : "var(--aegis-sem-medium-bg)",
                        color: inc.severity === "critical" ? "var(--aegis-sem-critical)" : "var(--aegis-sem-medium)",
                        borderColor: inc.severity === "critical" ? "var(--aegis-sem-critical-border)" : "var(--aegis-sem-medium-border)",
                      }}
                    >
                      {inc.severity.toUpperCase()}
                    </span>
                  </div>
                  <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)", marginTop: 6 }}>
                    service: {inc.affected_services.join(", ")} | status: {inc.status}
                  </div>
                </div>

                <div style={{ display: "flex", gap: 8 }}>
                  <button
                    type="button"
                    className="btn"
                    style={{ flex: 1 }}
                    onClick={() => {
                      void selectIncident(inc.id);
                      setActiveNav("investigation");
                    }}
                  >
                    Inspect
                  </button>
                  {inc.scenario && (
                    <button
                      type="button"
                      className="btn-primary"
                      style={{ flex: 1 }}
                      disabled={triggeringScenario === inc.scenario || !backendReachable}
                      onClick={() => {
                        void triggerIncident(inc.scenario!)
                          .then(() => {
                            fireToast("info", `Triggered scenario: ${inc.scenario}`);
                            setActiveNav("overview");
                          })
                          .catch(() => fireToast("error", `Failed to trigger ${inc.scenario}`));
                      }}
                    >
                      {triggeringScenario === inc.scenario ? "Running..." : "Trigger"}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
