import React from "react";
import { RefreshCw, ShieldCheck } from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import { fmtTime } from "../utils/fmt";

export const HealthScreen: React.FC = () => {
  const health = useAegisStore((s) => s.health);
  const securityStatus = useAegisStore((s) => s.securityStatus);
  const costSummary = useAegisStore((s) => s.costSummary);
  const metrics = useAegisStore((s) => s.metrics);
  const isLoadingMetrics = useAegisStore((s) => s.isLoadingMetrics);
  const metricsError = useAegisStore((s) => s.metricsError);
  const fetchMetrics = useAegisStore((s) => s.fetchMetrics);
  const auditVerification = useAegisStore((s) => s.auditVerification);
  const isVerifyingAudit = useAegisStore((s) => s.isVerifyingAudit);
  const auditError = useAegisStore((s) => s.auditError);
  const lastAuditVerifiedAt = useAegisStore((s) => s.lastAuditVerifiedAt);
  const verifyAuditChain = useAegisStore((s) => s.verifyAuditChain);

  const counterEntries = metrics ? Object.entries(metrics.counters || {}) : [];
  const latencyEntries = metrics ? Object.entries(metrics.latencies_ms || {}) : [];
  const durableEntries = metrics ? Object.entries(metrics.durable_summary || {}) : [];

  return (
    <div className="flex flex-col gap-4">
      <div className="panel">
        <div className="panel-header flex-wrap">
          <span className="panel-title">System &amp; Dependency Health</span>
          <span className="mono cb-muted text-[11px]">
            gateway: {health?.gateway ?? "unreachable"} | mode: {health?.execution_mode ?? "unknown"}
          </span>
        </div>
        <div className="grid-health p-4">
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
                  className="flex items-center justify-between rounded-[14px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3"
                >
                  <span className="mono text-xs font-bold text-[var(--cb-text)]">{name}</span>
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
            <div className="text-[12.5px] font-semibold text-[var(--aegis-sem-critical)]">
              BACKEND UNREACHABLE — NO DATA AVAILABLE
            </div>
          )}
        </div>
      </div>

      <div className="grid-2col-equal">
        <div className="panel">
          <div className="panel-header flex-wrap">
            <span className="panel-title">Security, Encryption &amp; Audit Integrity</span>
            <span className="mono cb-muted text-[11px]">
              {securityStatus?.encryption_algorithm ?? "unavailable"}
            </span>
          </div>
          <div className="mono flex flex-col gap-2.5 p-4 text-xs">
            {securityStatus ? (
              <>
                <div className="flex justify-between gap-2">
                  <span className="cb-muted">Privacy Gateway</span>
                  <span className="font-bold" style={{ color: "var(--aegis-sem-healthy)" }}>
                    {securityStatus.privacy_gateway.toUpperCase()}
                  </span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="cb-muted">Data Encryption Key</span>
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
                <div className="flex justify-between gap-2">
                  <span className="cb-muted">Key Separation (Enc != Approval)</span>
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
                <div className="flex justify-between gap-2">
                  <span className="cb-muted">Validation Enforcement</span>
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
                <div className="flex justify-between gap-2">
                  <span className="cb-muted">Transport Mode</span>
                  <span className="text-[var(--cb-text)]">
                    {securityStatus.transport_mode.toUpperCase()}
                  </span>
                </div>
              </>
            ) : (
              <div className="cb-faint">Security status unavailable.</div>
            )}

            {/* Audit Chain Verification (/api/audit/verify) */}
            <div className="mt-2 flex flex-col gap-2 border-t border-[var(--cb-line)] pt-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-bold text-[var(--cb-text)]">Audit Hash Chain</span>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={isVerifyingAudit}
                  onClick={() => void verifyAuditChain()}
                >
                  <ShieldCheck size={14} aria-hidden="true" />
                  {isVerifyingAudit ? "Verifying..." : "Verify Audit Chain"}
                </button>
              </div>
              {auditError && (
                <div
                  role="alert"
                  className="rounded-[10px] border border-[var(--aegis-sem-critical-border)] bg-[var(--aegis-sem-critical-bg)] px-2.5 py-1.5 text-[11px] text-[var(--aegis-sem-critical)]"
                >
                  {auditError}
                </div>
              )}
              {auditVerification && (
                <div className="cb-well flex flex-col gap-1 rounded-[12px] p-2.5 text-[11px]">
                  <div className="flex items-center justify-between">
                    <span>Integrity</span>
                    <span
                      className="status-badge"
                      style={{
                        color: auditVerification.valid
                          ? "var(--aegis-sem-healthy)"
                          : "var(--aegis-sem-critical)",
                        backgroundColor: auditVerification.valid
                          ? "var(--aegis-sem-healthy-bg)"
                          : "var(--aegis-sem-critical-bg)",
                        borderColor: auditVerification.valid
                          ? "var(--aegis-sem-healthy-border)"
                          : "var(--aegis-sem-critical-border)",
                      }}
                    >
                      {auditVerification.valid ? "VALID" : "TAMPER / ERROR"}
                    </span>
                  </div>
                  {auditVerification.count !== undefined && (
                    <div className="cb-muted">Records checked: {auditVerification.count}</div>
                  )}
                  {lastAuditVerifiedAt && (
                    <div className="cb-faint">Checked at: {fmtTime(lastAuditVerifiedAt)}</div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-header flex-wrap">
            <span className="panel-title">Cost Intelligence (Estimated)</span>
            <span className="mono cb-muted text-[11px]">
              ${costSummary ? costSummary.total_cost_usd.toFixed(4) : "0.0000"} USD
            </span>
          </div>
          <div className="mono flex flex-col gap-2.5 p-4 text-xs">
            {costSummary ? (
              <>
                <div className="flex justify-between gap-2">
                  <span className="cb-muted">Total LLM Calls</span>
                  <span className="font-bold text-[var(--cb-text)]">{costSummary.total_llm_calls}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="cb-muted">Total Tool Calls</span>
                  <span className="font-bold text-[var(--cb-text)]">{costSummary.total_tool_calls}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span className="cb-muted">Input / Output Tokens</span>
                  <span className="text-[var(--cb-text)]">
                    {costSummary.total_input_tokens} / {costSummary.total_output_tokens}
                  </span>
                </div>
                <div className="cb-faint border-t border-[var(--cb-line)] pt-2 text-[11px]">
                  By model:{" "}
                  {Object.keys(costSummary.by_model).length > 0
                    ? Object.entries(costSummary.by_model)
                        .map(([m, c]) => `${m} ($${c.toFixed(4)})`)
                        .join(", ")
                    : "None recorded yet"}
                </div>
              </>
            ) : (
              <div className="cb-faint">Cost telemetry unavailable.</div>
            )}
          </div>
        </div>
      </div>

      {/* Gateway Operational Metrics (/api/metrics) */}
      <div className="panel">
        <div className="panel-header flex-wrap">
          <div className="flex flex-wrap items-center gap-2">
            <span className="panel-title">Gateway Operational Metrics</span>
            <span className="status-badge">
              scope: {metrics?.scope ?? "unavailable"}
            </span>
          </div>
          <button
            type="button"
            className="btn-secondary"
            disabled={isLoadingMetrics}
            onClick={() => void fetchMetrics()}
          >
            <RefreshCw size={13} aria-hidden="true" />
            {isLoadingMetrics ? "Refreshing..." : "Refresh Metrics"}
          </button>
        </div>

        <div className="p-4">
          {metricsError && (
            <div
              role="alert"
              className="mono mb-3 rounded-[10px] border border-[var(--aegis-sem-critical-border)] bg-[var(--aegis-sem-critical-bg)] px-3 py-2 text-xs text-[var(--aegis-sem-critical)]"
            >
              {metricsError}
            </div>
          )}

          {!metrics ? (
            <div className="cb-faint text-xs">Operational metrics unavailable.</div>
          ) : (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              <div className="rounded-[14px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3">
                <div className="mono cb-muted mb-2 text-[11px] font-bold">DURABLE SUMMARY</div>
                {durableEntries.length === 0 ? (
                  <div className="cb-faint text-xs">No durable counters recorded.</div>
                ) : (
                  <div className="mono flex flex-col gap-1.5 text-xs">
                    {durableEntries.map(([k, v]) => (
                      <div key={k} className="flex justify-between gap-2">
                        <span className="cb-muted truncate">{k}</span>
                        <strong>{v}</strong>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="rounded-[14px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3">
                <div className="mono cb-muted mb-2 text-[11px] font-bold">OPERATION COUNTERS</div>
                {counterEntries.length === 0 ? (
                  <div className="cb-faint text-xs">No process-local counters recorded yet.</div>
                ) : (
                  <div className="mono flex max-h-[180px] flex-col gap-1.5 overflow-y-auto text-xs">
                    {counterEntries.map(([op, labels]) => (
                      <div key={op} className="border-b border-[var(--cb-line)] pb-1 last:border-b-0">
                        <div className="font-bold">{op}</div>
                        <div className="cb-faint text-[11px]">
                          {Object.entries(labels)
                            .map(([lbl, val]) => `${lbl}: ${val}`)
                            .join(" • ")}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="rounded-[14px] border border-[var(--cb-line)] bg-[var(--cb-surface-2)] p-3">
                <div className="mono cb-muted mb-2 text-[11px] font-bold">LATENCIES (MS)</div>
                {latencyEntries.length === 0 ? (
                  <div className="cb-faint text-xs">No latency histograms recorded yet.</div>
                ) : (
                  <div className="mono flex max-h-[180px] flex-col gap-1.5 overflow-y-auto text-xs">
                    {latencyEntries.map(([op, stat]) => (
                      <div key={op} className="flex justify-between gap-2 border-b border-[var(--cb-line)] pb-1 last:border-b-0">
                        <span className="cb-muted truncate">{op}</span>
                        <span>
                          avg {stat.avg_ms.toFixed(1)}ms (n={stat.count})
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
