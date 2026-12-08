import React, { useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import { EmptyState } from "./EmptyState";
import { TriggerNoticeModal, type TriggerNoticeState } from "./TriggerNoticeModal";
import { AegisLogo } from "./ui/corbel-primitives";

const PIPELINE_STEPS = [
  {
    step: "01",
    title: "Alert Ingestion",
    desc: "Real-time alert intake from /api/incidents and scenario triggers.",
    accent: "var(--cb-sky)",
  },
  {
    step: "02",
    title: "Parallel Telemetry",
    desc: "Log, metric, and deploy analysts execute concurrently.",
    accent: "var(--cb-mint)",
  },
  {
    step: "03",
    title: "Root-Cause Fusion",
    desc: "Deterministic temporal causality and pattern ranking.",
    accent: "var(--cb-lemon)",
  },
  {
    step: "04",
    title: "Human Approval Gate",
    desc: "Server-enforced HMAC approval before any remediation.",
    accent: "var(--cb-coral)",
  },
  {
    step: "05",
    title: "Verified Recovery",
    desc: "Independent post-fix verification before closing.",
    accent: "var(--cb-primary-soft)",
  },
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
  const [triggerNotice, setTriggerNotice] = useState<TriggerNoticeState | null>(null);
  const activeIncidents = incidents.filter(
    (i) => !["standby", "resolved", "rejected"].includes(i.status),
  ).length;

  return (
    <div className="flex flex-col gap-4 text-[var(--cb-text)]">
      {/* Sage Forest Hero Banner */}
      <div
        className="cb-ocean relative flex flex-wrap items-center justify-between gap-4 overflow-hidden p-6"
        style={{
          background:
            "radial-gradient(110% 130% at 100% 0%, rgba(191, 224, 196, 0.28), transparent 55%), linear-gradient(135deg, #234a3a 0%, #173327 100%)",
        }}
      >
        <div className="flex items-center gap-4">
          <div className="grid h-12 w-12 flex-none place-items-center rounded-[14px] bg-white/15 text-[#bfe0c4]">
            <AegisLogo className="h-7 w-7" />
          </div>
          <div>
            <div className="mono text-[11px] font-bold uppercase tracking-[0.08em] text-[#bfe0c4]">
              AEGIS Autonomous Incident Response
            </div>
            <h2 className="font-heading m-0 mt-1 text-[22px] font-bold leading-tight text-[#f3f7f8]">
              Evidence-First Investigation &amp; Human-Gated Remediation
            </h2>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <span
            className="status-badge"
            style={{
              backgroundColor: "rgba(255,255,255,0.14)",
              borderColor: "rgba(255,255,255,0.22)",
              color: "#f3f7f8",
            }}
          >
            {backendReachable
              ? `GATEWAY LIVE (${health?.execution_mode?.toUpperCase() ?? "UNKNOWN"})`
              : "BACKEND UNREACHABLE"}
          </span>
          <button
            type="button"
            className="cb-btn"
            style={{ backgroundColor: "#bfe0c4", color: "#14202a", boxShadow: "none" }}
            onClick={() => setActiveNav("overview")}
          >
            Open Live Command Center
          </button>
          <button
            type="button"
            className="cb-btn"
            style={{
              backgroundColor: "rgba(255,255,255,0.14)",
              color: "#f3f7f8",
              boxShadow: "inset 0 0 0 1px rgba(255,255,255,0.24)",
            }}
            onClick={() => setActiveNav("approvals")}
          >
            Approval Queue ({pendingApprovals})
          </button>
        </div>
      </div>

      {/* Loading / Error State */}
      {isLoadingSnapshot && (
        <div className="mono cb-pane px-4 py-2.5 text-xs font-semibold text-[var(--cb-primary-ink)]">
          Syncing live incident telemetry from FastAPI gateway...
        </div>
      )}

      {!backendReachable && (
        <div
          role="alert"
          className="mono flex flex-wrap items-center justify-between gap-3 rounded-[16px] border border-[var(--aegis-sem-critical-border)] bg-[var(--aegis-sem-critical-bg)] px-4 py-3 text-xs text-[var(--aegis-sem-critical)]"
        >
          <span>
            BACKEND UNREACHABLE — NO DATA AVAILABLE ({snapshotError ?? "Gateway offline"})
          </span>
          <button type="button" className="btn btn-reject" onClick={() => void fetchSnapshot()}>
            Retry
          </button>
        </div>
      )}

      {/* Sage-Mix Live Telemetry Summary Cards */}
      <div className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
        {[
          { label: "Total Scenarios", value: String(incidents.length), tone: "cb-sky" },
          { label: "Active Incidents", value: String(activeIncidents), tone: "cb-mint" },
          { label: "Pending Approvals", value: String(pendingApprovals), tone: "cb-lemon" },
          {
            label: "Topology Nodes",
            value: topology ? String(topology.nodes.length) : "Unavailable",
            tone: "cb-coral",
          },
        ].map((card) => (
          <div key={card.label} className={`cb-tile ${card.tone} p-4`}>
            <div className="mono cb-muted text-[10.5px] font-bold uppercase">{card.label}</div>
            <div className="font-heading tabular-nums mt-1.5 text-[26px] font-bold">
              {card.value}
            </div>
          </div>
        ))}
      </div>

      {/* 5-Stage Pipeline Walkthrough (Sage + Oat + Clay Accents) */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-5">
        {PIPELINE_STEPS.map((st) => (
          <div key={st.step} className="panel flex flex-col gap-2 p-4">
            <span
              className="mono inline-flex w-fit items-center rounded-full px-2.5 py-0.5 text-[10.5px] font-bold text-[#14202a]"
              style={{ backgroundColor: st.accent }}
            >
              STAGE {st.step}
            </span>
            <div className="font-heading text-[14.5px] font-bold text-[var(--cb-text)]">
              {st.title}
            </div>
            <div className="cb-muted text-xs leading-relaxed">{st.desc}</div>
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
          <div className="grid grid-cols-1 gap-3 p-3.5 md:grid-cols-2 xl:grid-cols-3">
            {incidents.map((inc) => (
              <div
                key={inc.id}
                className="scenario-card flex flex-col justify-between gap-2.5 rounded-[16px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3.5"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="mono text-[12.5px] font-bold text-[var(--cb-text)]">
                      {inc.id} • {inc.scenario || inc.affected_services.join(", ")}
                    </span>
                    <span
                      className="status-badge"
                      style={{
                        backgroundColor:
                          inc.severity === "critical"
                            ? "var(--aegis-sem-critical-bg)"
                            : "var(--aegis-sem-medium-bg)",
                        color:
                          inc.severity === "critical"
                            ? "var(--aegis-sem-critical)"
                            : "var(--aegis-sem-medium)",
                        borderColor:
                          inc.severity === "critical"
                            ? "var(--aegis-sem-critical-border)"
                            : "var(--aegis-sem-medium-border)",
                      }}
                    >
                      {inc.severity.toUpperCase()}
                    </span>
                  </div>
                  <div className="mono cb-muted mt-1.5 text-[11px]">
                    service: {inc.affected_services.join(", ")} | status: {inc.status}
                  </div>
                </div>

                <div className="flex gap-2">
                  <button
                    type="button"
                    className="btn flex-1"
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
                      className="btn-primary flex-1"
                      disabled={triggeringScenario === inc.scenario || !backendReachable}
                      onClick={() => {
                        void triggerIncident(inc.scenario!).then((ok) => {
                          const state = useAegisStore.getState();
                          setTriggerNotice({
                            scenario: inc.scenario!,
                            ok,
                            detail: ok ? state.selectedIncidentDetail : null,
                            error: ok ? null : state.actionError,
                          });
                        });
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

      <TriggerNoticeModal
        notice={triggerNotice}
        onClose={() => setTriggerNotice(null)}
      />
    </div>
  );
};
