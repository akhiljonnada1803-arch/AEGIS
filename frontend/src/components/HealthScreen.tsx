import React from "react";
import { useAegisStore } from "../store/useAegisStore";

export const HealthScreen: React.FC = () => {
  const health = useAegisStore((s) => s.health);
  const securityStatus = useAegisStore((s) => s.securityStatus);
  const costSummary = useAegisStore((s) => s.costSummary);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">System &amp; Dependency Health</span>
          <span className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
            gateway: {health?.gateway ?? "unreachable"} | mode: {health?.execution_mode ?? "unknown"}
          </span>
        </div>
        <div className="grid-health" style={{ padding: 16 }}>
          {health ? (
            Object.entries(health.dependencies).map(([name, depStatus]) => {
              const ok =
                depStatus === "healthy" ||
                depStatus === "available" ||
                depStatus === "connected" ||
                depStatus === "live";
              const warn = depStatus === "degraded" || depStatus === "simulated";
              return (
                <div
                  key={name}
                  style={{
                    border: "1px solid var(--aegis-border)",
                    backgroundColor: "var(--aegis-bg-canvas)",
                    borderRadius: 8,
                    padding: 12,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                  }}
                >
                  <span className="mono" style={{ fontSize: 12, fontWeight: 700, color: "var(--aegis-ink-primary)" }}>
                    {name}
                  </span>
                  <span
                    className="status-badge"
                    style={{
                      borderColor: ok
                        ? "var(--aegis-sem-healthy-border)"
                        : warn
                        ? "var(--aegis-sem-medium-border)"
                        : "var(--aegis-sem-critical-border)",
                      color: ok
                        ? "var(--aegis-sem-healthy)"
                        : warn
                        ? "var(--aegis-sem-medium)"
                        : "var(--aegis-sem-critical)",
                      backgroundColor: ok
                        ? "var(--aegis-sem-healthy-bg)"
                        : warn
                        ? "var(--aegis-sem-medium-bg)"
                        : "var(--aegis-sem-critical-bg)",
                    }}
                  >
                    {depStatus}
                  </span>
                </div>
              );
            })
          ) : (
            <div style={{ fontSize: 12.5, color: "var(--aegis-sem-critical)" }}>
              BACKEND UNREACHABLE — NO DATA AVAILABLE
            </div>
          )}
        </div>
      </div>

      <div className="grid-2col-equal">
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Security &amp; Encryption Status</span>
            <span className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
              {securityStatus?.encryption_algorithm ?? "unavailable"}
            </span>
          </div>
          <div style={{ padding: 16, display: "flex", flexDirection: "column", gap: 10, fontSize: 12 }} className="mono">
            {securityStatus ? (
              <>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--aegis-ink-secondary)" }}>Privacy Gateway</span>
                  <span style={{ color: "var(--aegis-sem-healthy)", fontWeight: 700 }}>
                    {securityStatus.privacy_gateway.toUpperCase()}
                  </span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--aegis-ink-secondary)" }}>Data Encryption Key</span>
                  <span
                    style={{
                      color: securityStatus.encryption_key_configured
                        ? "var(--aegis-sem-healthy)"
                        : "var(--aegis-sem-medium)",
                    }}
                  >
                    {securityStatus.encryption_key_configured ? "CONFIGURED" : "UNCONFIGURED"}
                  </span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--aegis-ink-secondary)" }}>Key Separation (Enc != Approval)</span>
                  <span
                    style={{
                      color: securityStatus.key_separation_valid
                        ? "var(--aegis-sem-healthy)"
                        : "var(--aegis-sem-critical)",
                    }}
                  >
                    {securityStatus.key_separation_valid ? "VERIFIED" : "VIOLATION"}
                  </span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--aegis-ink-secondary)" }}>Validation Enforcement</span>
                  <span
                    style={{
                      color: securityStatus.enforce_validation
                        ? "var(--aegis-sem-healthy)"
                        : "var(--aegis-sem-medium)",
                    }}
                  >
                    {securityStatus.enforce_validation ? "ENFORCED (1)" : "DISABLED (0)"}
                  </span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--aegis-ink-secondary)" }}>Transport Mode</span>
                  <span style={{ color: "var(--aegis-ink-primary)" }}>
                    {securityStatus.transport_mode.toUpperCase()}
                  </span>
                </div>
              </>
            ) : (
              <div style={{ color: "var(--aegis-ink-muted)" }}>Security status unavailable.</div>
            )}
          </div>
        </div>

        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Cost Intelligence (Estimated)</span>
            <span className="mono" style={{ fontSize: 11, color: "var(--aegis-ink-secondary)" }}>
              ${costSummary ? costSummary.total_cost_usd.toFixed(4) : "0.0000"} USD
            </span>
          </div>
          <div style={{ padding: 16, display: "flex", flexDirection: "column", gap: 10, fontSize: 12 }} className="mono">
            {costSummary ? (
              <>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--aegis-ink-secondary)" }}>Total LLM Calls</span>
                  <span style={{ color: "var(--aegis-ink-primary)", fontWeight: 700 }}>{costSummary.total_llm_calls}</span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--aegis-ink-secondary)" }}>Total Tool Calls</span>
                  <span style={{ color: "var(--aegis-ink-primary)", fontWeight: 700 }}>{costSummary.total_tool_calls}</span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--aegis-ink-secondary)" }}>Input / Output Tokens</span>
                  <span style={{ color: "var(--aegis-ink-primary)" }}>
                    {costSummary.total_input_tokens} / {costSummary.total_output_tokens}
                  </span>
                </div>
                <div style={{ borderTop: "1px solid var(--aegis-border)", paddingTop: 8, color: "var(--aegis-ink-muted)", fontSize: 11 }}>
                  By model:{" "}
                  {Object.keys(costSummary.by_model).length > 0
                    ? Object.entries(costSummary.by_model)
                        .map(([m, c]) => `${m} ($${c.toFixed(4)})`)
                        .join(", ")
                    : "None recorded yet"}
                </div>
              </>
            ) : (
              <div style={{ color: "var(--aegis-ink-muted)" }}>Cost telemetry unavailable.</div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
