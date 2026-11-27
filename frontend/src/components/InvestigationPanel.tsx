import React from "react";
import { useAegisStore } from "../store/useAegisStore";

export const InvestigationPanel: React.FC = () => {
  const detail = useAegisStore((s) => s.selectedIncidentDetail);

  if (!detail) {
    return (
      <div className="panel" style={{ padding: 16, color: "#64748b", fontSize: 12 }}>
        Select or trigger an incident to inspect evidence, hypotheses, validation, and verification.
      </div>
    );
  }

  return (
    <div className="panel" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <div className="panel-header">
        <span className="mono" style={{ fontSize: 12, fontWeight: 700 }}>
          INVESTIGATION &amp; VERIFICATION — {detail.id} ({detail.metadata.service})
        </span>
        <span className="status-badge mono" style={{ color: "#fbbf24", borderColor: "#f59e0b" }}>
          {detail.execution_mode === "simulated" ? "SIMULATED EXECUTION" : detail.execution_mode.toUpperCase()}
        </span>
      </div>

      <div style={{ padding: 12, display: "flex", flexDirection: "column", gap: 12 }}>
        {/* Alert Metadata */}
        <div style={{ backgroundColor: "#0a0d12", border: "1px solid #263040", padding: 10, borderRadius: 4 }}>
          <div className="mono" style={{ fontSize: 11, color: "#94a3b8" }}>
            ALERT: {detail.metadata.alert_name} | Source: {detail.source} | Triggered: {detail.metadata.triggered_at}
          </div>
          <div style={{ fontSize: 12, marginTop: 4, color: "#f8fafc" }}>{detail.metadata.description}</div>
        </div>

        {/* Evidence + Hypotheses Grid */}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <div style={{ backgroundColor: "#0a0d12", border: "1px solid #263040", padding: 10, borderRadius: 4 }}>
            <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: "#93c5fd", marginBottom: 6 }}>
              CONFIRMED TELEMETRY EVIDENCE ({detail.evidence.length})
            </div>
            {detail.evidence.length === 0 ? (
              <div style={{ fontSize: 12, color: "#64748b" }}>No evidence collected yet (incident in standby).</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {detail.evidence.map((ev, i) => (
                  <div key={i} style={{ fontSize: 11, borderLeft: `2px solid ${ev.corroborating ? "#10b981" : "#f59e0b"}`, paddingLeft: 8 }}>
                    <div className="mono" style={{ color: "#94a3b8", fontSize: 10 }}>
                      [{ev.source}] {ev.timestamp || "no-ts"} • {ev.provenance}
                    </div>
                    <div style={{ color: "#e2e8f0" }}>{ev.description}</div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div style={{ backgroundColor: "#0a0d12", border: "1px solid #263040", padding: 10, borderRadius: 4 }}>
            <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: "#fbbf24", marginBottom: 6 }}>
              ROOT-CAUSE HYPOTHESES (UNCONFIRMED UNTIL VERIFIED)
            </div>
            {detail.hypotheses.length === 0 ? (
              <div style={{ fontSize: 12, color: "#64748b" }}>No hypotheses ranked yet.</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {detail.hypotheses.map((h) => (
                  <div
                    key={h.id}
                    style={{
                      padding: 6,
                      borderRadius: 4,
                      border: `1px solid ${h.eliminated ? "#334155" : "#2563eb"}`,
                      backgroundColor: "#11161f",
                      fontSize: 11,
                    }}
                  >
                    <div className="mono" style={{ display: "flex", justifyContent: "space-between", fontWeight: 700 }}>
                      <span style={{ color: h.eliminated ? "#64748b" : "#f8fafc" }}>
                        {h.id}: {h.label}
                      </span>
                      <span style={{ color: h.eliminated ? "#64748b" : "#10b981" }}>
                        {Math.round(h.confidence * 100)}% {h.eliminated ? "ELIMINATED" : h.provenance}
                      </span>
                    </div>
                    {h.elimination_reason && (
                      <div className="mono" style={{ color: "#f87171", fontSize: 10, marginTop: 2 }}>
                        Eliminated: {h.elimination_reason}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Proposal + Validation + Verification */}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <div style={{ backgroundColor: "#0a0d12", border: "1px solid #263040", padding: 10, borderRadius: 4 }}>
            <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: "#e2e8f0", marginBottom: 6 }}>
              REMEDIATION PROPOSAL &amp; VALIDATION
            </div>
            {detail.proposal ? (
              <div className="mono" style={{ fontSize: 11, display: "flex", flexDirection: "column", gap: 4 }}>
                <div>Proposal ID: {detail.proposal.proposal_id}</div>
                <div>Action: {detail.proposal.action} on {detail.proposal.target} ({detail.proposal.change_id || "none"})</div>
                <div>Risk: {detail.proposal.risk.toUpperCase()} | Validation: {detail.validation?.status.toUpperCase() || "UNKNOWN"}</div>
                <div style={{ color: "#94a3b8" }}>Blast Radius: {detail.proposal.blast_radius}</div>
              </div>
            ) : (
              <div style={{ fontSize: 12, color: "#64748b" }}>No remediation proposal generated.</div>
            )}
          </div>

          <div style={{ backgroundColor: "#0a0d12", border: "1px solid #263040", padding: 10, borderRadius: 4 }}>
            <div className="mono" style={{ fontSize: 11, fontWeight: 700, color: "#e2e8f0", marginBottom: 6 }}>
              EXECUTION &amp; VERIFICATION
            </div>
            {detail.verification ? (
              <div className="mono" style={{ fontSize: 11, display: "flex", flexDirection: "column", gap: 4 }}>
                <div style={{ color: detail.verification.verdict === "recovered" ? "#10b981" : "#ef4444", fontWeight: 700 }}>
                  Verdict: {detail.verification.verdict.toUpperCase()}
                </div>
                <div>
                  Metric: {detail.verification.metric_checked} = {detail.verification.post_fix_value} (Threshold: {detail.verification.threshold})
                </div>
                <div style={{ color: "#94a3b8" }}>{detail.verification.details}</div>
              </div>
            ) : detail.execution ? (
              <div className="mono" style={{ fontSize: 11 }}>
                Execution: {detail.execution.status} ({detail.execution.operation_id}) — awaiting verification
              </div>
            ) : (
              <div style={{ fontSize: 12, color: "#64748b" }}>No remediation executed or verified yet.</div>
            )}
          </div>
        </div>

        {/* Report Text if closed/escalated */}
        {detail.report_text && (
          <pre
            className="mono"
            style={{
              backgroundColor: "#0a0d12",
              border: "1px solid #263040",
              padding: 10,
              borderRadius: 4,
              fontSize: 11,
              color: "#cbd5e1",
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

