import React from "react";
import { useAegisStore } from "../store/useAegisStore";
import { EmptyState } from "./EmptyState";
import { fmtTime } from "../utils/fmt";

export const InvestigationPanel: React.FC = () => {
  const detail = useAegisStore((s) => s.selectedIncidentDetail);

  if (!detail) {
    return (
      <div className="panel" style={{ height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
        <EmptyState
          icon="search"
          headline="No incident selected"
          sub="Select or trigger an incident to inspect confirmed telemetry evidence, root-cause hypotheses, validation, and verification results."
        />
      </div>
    );
  }

  return (
    <div className="panel" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <div className="panel-header">
        <span className="panel-title">
          Investigation Workspace — {detail.id} ({detail.metadata.service})
        </span>
        <span
          className="status-badge"
          style={{
            color: "var(--aegis-sem-medium)",
            borderColor: "var(--aegis-sem-medium-border)",
            backgroundColor: "var(--aegis-sem-medium-bg)",
          }}
        >
          {detail.execution_mode === "simulated" ? "SIMULATED EXECUTION" : detail.execution_mode.toUpperCase()}
        </span>
      </div>

      <div style={{ padding: 16, display: "flex", flexDirection: "column", gap: 14 }}>
        {/* Incident Summary */}
        <div
          style={{
            backgroundColor: "var(--aegis-bg-subtle)",
            border: "1px solid var(--aegis-border)",
            padding: 12,
            borderRadius: 8,
          }}
        >
          <div className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
            ALERT: {detail.metadata.alert_name} | Source: {detail.source} | Triggered: {fmtTime(detail.metadata.triggered_at)}
          </div>
          <div style={{ fontSize: 13, marginTop: 4, color: "var(--aegis-ink-primary)", fontWeight: 500 }}>
            {detail.metadata.description}
          </div>
        </div>

        {/* Confirmed Evidence + Root-Cause Hypotheses Grid */}
        <div className="grid-2col-equal">
          <div
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <span className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-sem-info)" }}>
                CONFIRMED TELEMETRY EVIDENCE ({detail.evidence.length})
              </span>
              <span className="status-badge" style={{ color: "var(--aegis-sem-healthy)", backgroundColor: "var(--aegis-sem-healthy-bg)", borderColor: "var(--aegis-sem-healthy-border)" }}>
                PROVENANCE VERIFIED
              </span>
            </div>
            {detail.evidence.length === 0 ? (
              <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>
                No evidence collected yet (incident in standby).
              </div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {detail.evidence.map((ev, i) => (
                  <div
                    key={i}
                    style={{
                      fontSize: 12,
                      borderLeft: `3px solid ${ev.corroborating ? "var(--aegis-sem-healthy)" : "var(--aegis-sem-medium)"}`,
                      paddingLeft: 10,
                    }}
                  >
                    <div className="mono" style={{ color: "var(--aegis-ink-secondary)", fontSize: 10.5 }}>
                      [{ev.source}] {ev.timestamp ? fmtTime(ev.timestamp) : "no-ts"} • {ev.provenance}
                    </div>
                    <div style={{ color: "var(--aegis-ink-primary)", marginTop: 2 }}>{ev.description}</div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <span className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-brand-800)" }}>
                ROOT-CAUSE HYPOTHESES
              </span>
              <span className="status-badge" style={{ color: "var(--aegis-sem-medium)", backgroundColor: "var(--aegis-sem-medium-bg)", borderColor: "var(--aegis-sem-medium-border)" }}>
                UNCONFIRMED UNTIL VERIFIED
              </span>
            </div>
            {detail.hypotheses.length === 0 ? (
              <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>No hypotheses ranked yet.</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {detail.hypotheses.map((h) => {
                  const pct = Math.round(h.confidence * 100);
                  return (
                    <div
                      key={h.id}
                      style={{
                        padding: 8,
                        borderRadius: 8,
                        border: `1px solid ${h.eliminated ? "var(--aegis-border)" : "var(--aegis-brand-300)"}`,
                        backgroundColor: h.eliminated ? "var(--aegis-bg-subtle)" : "#FFFFFF",
                        fontSize: 12,
                      }}
                    >
                      <div className="mono" style={{ display: "flex", justifyContent: "space-between", fontWeight: 700 }}>
                        <span style={{ color: h.eliminated ? "var(--aegis-ink-muted)" : "var(--aegis-ink-primary)" }}>
                          {h.id}: {h.label}
                        </span>
                        <span style={{ color: h.eliminated ? "var(--aegis-ink-muted)" : "var(--aegis-sem-healthy)" }}>
                          {pct}% {h.eliminated ? "ELIMINATED" : h.provenance}
                        </span>
                      </div>
                      <div
                        style={{
                          height: 4,
                          borderRadius: 999,
                          backgroundColor: "var(--aegis-bg-subtle)",
                          marginTop: 6,
                          overflow: "hidden",
                        }}
                      >
                        <div
                          style={{
                            width: `${pct}%`,
                            height: "100%",
                            backgroundColor: h.eliminated ? "var(--aegis-ink-muted)" : "var(--aegis-brand-700)",
                          }}
                        />
                      </div>
                      {h.elimination_reason && (
                        <div className="mono" style={{ color: "var(--aegis-sem-critical)", fontSize: 10.5, marginTop: 4 }}>
                          Eliminated: {h.elimination_reason}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* Proposal + Validation & Execution + Verification */}
        <div className="grid-2col-equal">
          <div
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
            }}
          >
            <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-ink-primary)", marginBottom: 6 }}>
              REMEDIATION PROPOSAL &amp; SANDBOX VALIDATION
            </div>
            {detail.proposal ? (
              <div className="mono" style={{ fontSize: 11.5, color: "var(--aegis-ink-primary)", display: "flex", flexDirection: "column", gap: 4 }}>
                <div>Proposal ID: {detail.proposal.proposal_id}</div>
                <div>Action: {detail.proposal.action} on {detail.proposal.target} ({detail.proposal.change_id || "none"})</div>
                <div>Risk: {detail.proposal.risk.toUpperCase()} | Validation: {detail.validation?.status.toUpperCase() || "UNKNOWN"}</div>
                <div style={{ color: "var(--aegis-ink-secondary)" }}>Blast Radius: {detail.proposal.blast_radius}</div>
              </div>
            ) : (
              <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>No remediation proposal generated.</div>
            )}
          </div>

          <div
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
            }}
          >
            <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: "var(--aegis-ink-primary)", marginBottom: 6 }}>
              EXECUTION &amp; POST-FIX VERIFICATION
            </div>
            {detail.verification ? (
              <div className="mono" style={{ fontSize: 11.5, color: "var(--aegis-ink-primary)", display: "flex", flexDirection: "column", gap: 4 }}>
                <div
                  style={{
                    color: detail.verification.verdict === "recovered" ? "var(--aegis-sem-healthy)" : "var(--aegis-sem-critical)",
                    fontWeight: 700,
                  }}
                >
                  Verdict: {detail.verification.verdict.toUpperCase()}
                </div>
                <div>
                  Metric: {detail.verification.metric_checked} = {detail.verification.post_fix_value} (Threshold: {detail.verification.threshold})
                </div>
                <div style={{ color: "var(--aegis-ink-secondary)" }}>{detail.verification.details}</div>
              </div>
            ) : detail.execution ? (
              <div className="mono" style={{ fontSize: 11.5, color: "var(--aegis-ink-primary)" }}>
                Execution: {detail.execution.status} ({detail.execution.operation_id}) — awaiting verification
              </div>
            ) : (
              <div style={{ fontSize: 12.5, color: "var(--aegis-ink-muted)" }}>No remediation executed or verified yet.</div>
            )}
          </div>
        </div>

        {/* Full Report Text */}
        {detail.report_text && (
          <pre
            className="mono"
            style={{
              backgroundColor: "var(--aegis-bg-subtle)",
              border: "1px solid var(--aegis-border)",
              padding: 12,
              borderRadius: 8,
              fontSize: 11.5,
              color: "var(--aegis-ink-primary)",
              maxHeight: 220,
              overflowY: "auto",
              whiteSpace: "pre-wrap",
              margin: 0,
            }}
          >
            {detail.report_text}
          </pre>
        )}
      </div>
    </div>
  );
};
