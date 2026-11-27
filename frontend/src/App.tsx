import React, { useEffect, useState } from 'react';
import { ApprovalQueue } from './components/ApprovalQueue';
import { EventStream } from './components/EventStream';
import { IncidentPanel } from './components/IncidentPanel';
import { InvestigationPanel } from './components/InvestigationPanel';
import { KpiStrip } from './components/KpiStrip';
import { Sidebar } from './components/Sidebar';
import { Topology2D } from './components/Topology2D';
import { Topology3D } from './components/Topology3D';
import { useAegisStore } from './store/useAegisStore';

export default function App() {
  const {
    connection,
    backendReachable,
    health,
    topology,
    activeNav,
    topologyView,
    memoryEpisodes,
    ledgerRecords,
    costSummary,
    securityStatus,
    operatorId,
    selectedNodeId,
    setTopologyView,
    setSelectedNodeId,
    setOperatorId,
    setStaleThresholdMs,
    fetchSnapshot,
    connectSSE,
    disconnectSSE,
    checkStaleness,
  } = useAegisStore();

  const [staleSecondsInput, setStaleSecondsInput] = useState(
    Math.round(connection.staleThresholdMs / 1000),
  );

  useEffect(() => {
    void fetchSnapshot();
    connectSSE();
    const timer = window.setInterval(() => {
      checkStaleness();
    }, 3000);
    return () => {
      window.clearInterval(timer);
      disconnectSSE();
    };
  }, [fetchSnapshot, connectSSE, disconnectSSE, checkStaleness]);

  const selectedNode =
    topology?.nodes.find((node) => node.id === selectedNodeId) ?? null;

  const renderTopologySection = (tall = false) => (
    <div className="panel" style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <div className="panel-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span className="panel-title">Infrastructure Topology</span>
          <span className="mono" style={{ fontSize: 11, color: '#64748b' }}>
            {topology ? `${topology.nodes.length} nodes / ${topology.edges.length} links` : 'Unavailable'}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          {selectedNode && (
            <button
              type="button"
              onClick={() => setSelectedNodeId(null)}
              className="btn-secondary"
            >
              Clear node ({selectedNode.id})
            </button>
          )}
          <div
            style={{
              display: 'flex',
              border: '1px solid #263040',
              borderRadius: 4,
              backgroundColor: '#0a0d12',
              padding: 2,
              gap: 2,
            }}
          >
            <button
              type="button"
              onClick={() => setTopologyView('2d')}
              style={{
                padding: '4px 10px',
                fontSize: 11,
                fontWeight: 600,
                borderRadius: 3,
                border: 'none',
                cursor: 'pointer',
                backgroundColor: topologyView === '2d' ? '#2563eb' : 'transparent',
                color: topologyView === '2d' ? '#ffffff' : '#94a3b8',
              }}
            >
              2D Graph
            </button>
            <button
              type="button"
              onClick={() => setTopologyView('3d')}
              style={{
                padding: '4px 10px',
                fontSize: 11,
                fontWeight: 600,
                borderRadius: 3,
                border: 'none',
                cursor: 'pointer',
                backgroundColor: topologyView === '3d' ? '#2563eb' : 'transparent',
                color: topologyView === '3d' ? '#ffffff' : '#94a3b8',
              }}
            >
              3D View
            </button>
          </div>
        </div>
      </div>

      <div style={{ flex: 1, minHeight: tall ? 520 : 410, display: 'flex', flexDirection: 'column' }}>
        {topologyView === '3d' ? <Topology3D /> : <Topology2D />}
      </div>
    </div>
  );

  const renderMainContent = () => {
    switch (activeNav) {
      case 'incidents':
        return (
          <div className="grid-2col-wide">
            <IncidentPanel />
            <InvestigationPanel />
          </div>
        );

      case 'infrastructure':
        return renderTopologySection(true);

      case 'investigation':
        return (
          <div className="grid-2col-wide">
            <IncidentPanel />
            <InvestigationPanel />
          </div>
        );

      case 'approvals':
        return (
          <div className="grid-2col-wide">
            <ApprovalQueue />
            <InvestigationPanel />
          </div>
        );

      case 'timeline':
        return <EventStream />;

      case 'history':
        return (
          <div className="grid-2col-equal">
            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Incident Memory Episodes</span>
                <span className="mono" style={{ fontSize: 11, color: '#64748b' }}>
                  {memoryEpisodes.length} records
                </span>
              </div>
              <div style={{ maxHeight: 540, overflowY: 'auto' }}>
                {memoryEpisodes.length === 0 ? (
                  <div style={{ padding: 14, fontSize: 12, color: '#64748b' }}>
                    No memory episodes recorded.
                  </div>
                ) : (
                  memoryEpisodes.map((ep, idx) => (
                    <div
                      key={`${ep.incident_id ?? idx}`}
                      style={{
                        padding: 12,
                        borderBottom: '1px solid #1e293b',
                        fontSize: 12,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 4,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span className="mono" style={{ fontWeight: 700, color: '#e2e8f0' }}>
                          {ep.incident_id || 'unknown'}
                        </span>
                        <span className="mono" style={{ fontSize: 11, color: '#94a3b8' }}>
                          {ep.service || 'unknown service'} | {ep.outcome ?? 'unknown'}
                        </span>
                      </div>
                      <div style={{ color: '#cbd5e1' }}>
                        {ep.top_cause ?? 'No root cause recorded'}
                      </div>
                      <div className="mono" style={{ fontSize: 11, color: '#64748b' }}>
                        fix: {ep.fix_applied ?? 'none'}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Remediation Execution Ledger</span>
                <span className="mono" style={{ fontSize: 11, color: '#64748b' }}>
                  {ledgerRecords.length} entries
                </span>
              </div>
              <div style={{ maxHeight: 540, overflowY: 'auto' }}>
                {ledgerRecords.length === 0 ? (
                  <div style={{ padding: 14, fontSize: 12, color: '#64748b' }}>
                    No execution ledger entries recorded.
                  </div>
                ) : (
                  ledgerRecords.map((rec, idx) => {
                    const action = String(rec.action ?? 'unknown');
                    const target = String(rec.target_service ?? rec.target ?? 'unknown');
                    const status = String(rec.status ?? 'unknown');
                    const incId = String(rec.incident_id ?? 'unknown');
                    const propId = String(rec.proposal_id ?? 'unknown');
                    const changeId = String(rec.change_id ?? 'unknown');
                    const recordedAt = rec.recorded_at ? String(rec.recorded_at) : null;
                    return (
                      <div
                        key={`${changeId}-${idx}`}
                        style={{
                          padding: 12,
                          borderBottom: '1px solid #1e293b',
                          fontSize: 12,
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 4,
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span className="mono" style={{ fontWeight: 700, color: '#e2e8f0' }}>
                            {action} ({target})
                          </span>
                          <span className="mono" style={{ fontSize: 11, color: '#94a3b8' }}>
                            {status}
                          </span>
                        </div>
                        <div className="mono" style={{ fontSize: 11, color: '#64748b' }}>
                          incident: {incId} | proposal: {propId} | change: {changeId}
                        </div>
                        {recordedAt && (
                          <div className="mono" style={{ fontSize: 10, color: '#64748b' }}>
                            {recordedAt}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          </div>
        );

      case 'health':
        return (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">System &amp; Dependency Health</span>
                <span className="mono" style={{ fontSize: 11, color: '#94a3b8' }}>
                  gateway: {health?.gateway ?? 'unreachable'} | mode: {health?.execution_mode ?? 'unknown'}
                </span>
              </div>
              <div className="grid-health" style={{ padding: 16 }}>
                {health ? (
                  Object.entries(health.dependencies).map(([name, depStatus]) => {
                    const ok = depStatus === 'healthy' || depStatus === 'available' || depStatus === 'connected' || depStatus === 'live';
                    const warn = depStatus === 'degraded' || depStatus === 'simulated';
                    return (
                      <div
                        key={name}
                        style={{
                          border: '1px solid #263040',
                          backgroundColor: '#0e131b',
                          borderRadius: 4,
                          padding: 12,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                        }}
                      >
                        <span className="mono" style={{ fontSize: 12, fontWeight: 700, color: '#e2e8f0' }}>
                          {name}
                        </span>
                        <span
                          className="mono"
                          style={{
                            fontSize: 10,
                            textTransform: 'uppercase',
                            padding: '2px 6px',
                            borderRadius: 3,
                            border: `1px solid ${ok ? '#10b981' : warn ? '#f59e0b' : '#ef4444'}`,
                            color: ok ? '#34d399' : warn ? '#fbbf24' : '#f87171',
                            backgroundColor: ok ? '#064e3b' : warn ? '#451a03' : '#450a0a',
                          }}
                        >
                          {depStatus}
                        </span>
                      </div>
                    );
                  })
                ) : (
                  <div style={{ fontSize: 12, color: '#f87171' }}>
                    BACKEND UNREACHABLE — NO DATA AVAILABLE
                  </div>
                )}
              </div>
            </div>

            <div className="grid-2col-equal">
              <div className="panel">
                <div className="panel-header">
                  <span className="panel-title">Security &amp; Encryption Status</span>
                  <span className="mono" style={{ fontSize: 11, color: '#94a3b8' }}>
                    {securityStatus?.encryption_algorithm ?? 'unavailable'}
                  </span>
                </div>
                <div style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 8, fontSize: 12 }} className="mono">
                  {securityStatus ? (
                    <>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span style={{ color: '#94a3b8' }}>Privacy Gateway</span>
                        <span style={{ color: '#34d399', fontWeight: 700 }}>{securityStatus.privacy_gateway.toUpperCase()}</span>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span style={{ color: '#94a3b8' }}>Data Encryption Key</span>
                        <span style={{ color: securityStatus.encryption_key_configured ? '#34d399' : '#fbbf24' }}>
                          {securityStatus.encryption_key_configured ? 'CONFIGURED' : 'UNCONFIGURED'}
                        </span>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span style={{ color: '#94a3b8' }}>Key Separation (Enc != Approval)</span>
                        <span style={{ color: securityStatus.key_separation_valid ? '#34d399' : '#ef4444' }}>
                          {securityStatus.key_separation_valid ? 'VERIFIED' : 'VIOLATION'}
                        </span>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span style={{ color: '#94a3b8' }}>Validation Enforcement</span>
                        <span style={{ color: securityStatus.enforce_validation ? '#34d399' : '#fbbf24' }}>
                          {securityStatus.enforce_validation ? 'ENFORCED (1)' : 'DISABLED (0)'}
                        </span>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span style={{ color: '#94a3b8' }}>Transport Mode</span>
                        <span style={{ color: '#cbd5e1' }}>{securityStatus.transport_mode.toUpperCase()}</span>
                      </div>
                    </>
                  ) : (
                    <div style={{ color: '#64748b' }}>Security status unavailable.</div>
                  )}
                </div>
              </div>

              <div className="panel">
                <div className="panel-header">
                  <span className="panel-title">Cost Intelligence (Estimated)</span>
                  <span className="mono" style={{ fontSize: 11, color: '#94a3b8' }}>
                    ${costSummary ? costSummary.total_cost_usd.toFixed(4) : '0.0000'} USD
                  </span>
                </div>
                <div style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 8, fontSize: 12 }} className="mono">
                  {costSummary ? (
                    <>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span style={{ color: '#94a3b8' }}>Total LLM Calls</span>
                        <span style={{ color: '#e2e8f0', fontWeight: 700 }}>{costSummary.total_llm_calls}</span>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span style={{ color: '#94a3b8' }}>Total Tool Calls</span>
                        <span style={{ color: '#e2e8f0', fontWeight: 700 }}>{costSummary.total_tool_calls}</span>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <span style={{ color: '#94a3b8' }}>Input / Output Tokens</span>
                        <span style={{ color: '#cbd5e1' }}>
                          {costSummary.total_input_tokens} / {costSummary.total_output_tokens}
                        </span>
                      </div>
                      <div style={{ borderTop: '1px solid #1e293b', paddingTop: 8, color: '#64748b', fontSize: 11 }}>
                        By model: {Object.keys(costSummary.by_model).length > 0 ? Object.entries(costSummary.by_model).map(([m, c]) => `${m} ($${c.toFixed(4)})`).join(', ') : 'None recorded yet'}
                      </div>
                    </>
                  ) : (
                    <div style={{ color: '#64748b' }}>Cost telemetry unavailable.</div>
                  )}
                </div>
              </div>
            </div>
          </div>
        );

      case 'settings':
        return (
          <div className="panel" style={{ maxWidth: 640 }}>
            <div className="panel-header">
              <span className="panel-title">Operator & Telemetry Settings</span>
            </div>
            <div style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 16, fontSize: 12 }}>
              <div>
                <label
                  style={{
                    display: 'block',
                    color: '#94a3b8',
                    textTransform: 'uppercase',
                    letterSpacing: '0.06em',
                    fontSize: 10,
                    fontWeight: 700,
                    marginBottom: 6,
                  }}
                >
                  Operator Identity (X-Operator-Id)
                </label>
                <input
                  type="text"
                  value={operatorId}
                  onChange={(e) => setOperatorId(e.target.value)}
                  className="mono"
                  style={{
                    width: '100%',
                    backgroundColor: '#0a0d12',
                    border: '1px solid #263040',
                    borderRadius: 4,
                    padding: '8px 12px',
                    color: '#e2e8f0',
                  }}
                />
              </div>

              <div>
                <label
                  style={{
                    display: 'block',
                    color: '#94a3b8',
                    textTransform: 'uppercase',
                    letterSpacing: '0.06em',
                    fontSize: 10,
                    fontWeight: 700,
                    marginBottom: 6,
                  }}
                >
                  Telemetry Stale Threshold (seconds)
                </label>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <input
                    type="number"
                    min={5}
                    max={300}
                    value={staleSecondsInput}
                    onChange={(e) => setStaleSecondsInput(Number(e.target.value) || 20)}
                    className="mono"
                    style={{
                      width: 120,
                      backgroundColor: '#0a0d12',
                      border: '1px solid #263040',
                      borderRadius: 4,
                      padding: '8px 12px',
                      color: '#e2e8f0',
                    }}
                  />
                  <button
                    type="button"
                    onClick={() => setStaleThresholdMs(Math.max(5, staleSecondsInput) * 1000)}
                    className="btn-primary"
                  >
                    Apply
                  </button>
                </div>
              </div>
            </div>
          </div>
        );

      case 'overview':
      default:
        return (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div className="grid-topology-row">
              {renderTopologySection(false)}
              <IncidentPanel />
            </div>

            <div className="grid-2col-wide">
              <InvestigationPanel />
              <ApprovalQueue />
            </div>

            <EventStream />
          </div>
        );
    }
  };

  return (
    <div className="app-shell">
      <Sidebar />

      <div className="app-main-col">
        {!backendReachable && (
          <div
            role="alert"
            className="mono"
            style={{
              backgroundColor: '#7f1d1d',
              borderBottom: '1px solid #ef4444',
              padding: '10px 20px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              fontSize: 12,
              color: '#ffffff',
            }}
          >
            <span>BACKEND UNREACHABLE — NO DATA AVAILABLE</span>
            <button
              type="button"
              onClick={() => void fetchSnapshot()}
              style={{
                padding: '4px 10px',
                borderRadius: 4,
                backgroundColor: '#991b1b',
                border: '1px solid #fca5a5',
                color: '#ffffff',
                cursor: 'pointer',
              }}
            >
              Retry Connection
            </button>
          </div>
        )}

        <header
          style={{
            borderBottom: '1px solid #263040',
            backgroundColor: '#11161f',
            padding: '12px 20px',
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
          }}
        >
          <div>
            <h1
              style={{
                margin: 0,
                fontSize: 14,
                fontWeight: 700,
                letterSpacing: '0.05em',
                color: '#e2e8f0',
                textTransform: 'uppercase',
              }}
            >
              AEGIS Command Center
            </h1>
            <p style={{ margin: '2px 0 0', fontSize: 11, color: '#94a3b8' }}>
              Live incident investigation, human approval gate, and verified remediation telemetry
            </p>
          </div>

          <div className="mono" style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 11 }}>
            {health?.execution_mode === 'simulated' && (
              <span
                style={{
                  padding: '4px 8px',
                  borderRadius: 4,
                  border: '1px solid #f59e0b',
                  backgroundColor: '#451a03',
                  color: '#fbbf24',
                  fontWeight: 700,
                }}
              >
                SIMULATED EXECUTION
              </span>
            )}
            <span
              style={{
                padding: '4px 8px',
                borderRadius: 4,
                border: '1px solid #263040',
                backgroundColor: '#0a0d12',
                color: '#94a3b8',
              }}
            >
              operator: {operatorId}
            </span>
          </div>
        </header>

        <main className="app-content">
          <KpiStrip />
          {renderMainContent()}
        </main>
      </div>
    </div>
  );
}
