import React, { useEffect } from "react";
import { LoginPage } from "./components/LoginPage";
import { ApprovalQueue } from "./components/ApprovalQueue";
import { EventStream } from "./components/EventStream";
import { HealthScreen } from "./components/HealthScreen";
import { HistoryScreen } from "./components/HistoryScreen";
import { IncidentPanel } from "./components/IncidentPanel";
import { InvestigationPanel } from "./components/InvestigationPanel";
import { KpiStrip } from "./components/KpiStrip";
import { LandingPage } from "./components/LandingPage";
import { OverviewScreen } from "./components/OverviewScreen";
import { SettingsScreen } from "./components/SettingsScreen";
import { Sidebar } from "./components/Sidebar";
import { ToastContainer } from "./components/Toast";
import { Topology2D } from "./components/Topology2D";
import { Topology3D } from "./components/Topology3D";
import { PAGE_META } from "./config/pageMeta";
import { useAegisStore } from "./store/useAegisStore";

export default function App() {
  const {
    backendReachable,
    isLoadingSnapshot,
    connection,
    health,
    topology,
    activeNav,
    topologyView,
    authStatus,
    operator,
    checkAuth,
    logout,
    selectedNodeId,
    setTopologyView,
    setSelectedNodeId,
    fetchSnapshot,
    connectSSE,
    disconnectSSE,
    checkStaleness,
  } = useAegisStore();

  useEffect(() => {
    void checkAuth();
  }, [checkAuth]);

  useEffect(() => {
    if (authStatus !== "authenticated") return;
    void fetchSnapshot();
    connectSSE();
    const timer = window.setInterval(() => {
      checkStaleness();
    }, 3000);
    return () => {
      window.clearInterval(timer);
      disconnectSSE();
    };
  }, [authStatus, fetchSnapshot, connectSSE, disconnectSSE, checkStaleness]);

  if (authStatus === "loading") {
    return <div className="auth-loading">AEGIS <span>SECURE OPERATOR CONSOLE</span></div>;
  }
  if (authStatus !== "authenticated") {
    return <LoginPage />;
  }

  const selectedNode =
    topology?.nodes.find((node) => node.id === selectedNodeId) ?? null;

  const pageMeta = PAGE_META[activeNav] ?? PAGE_META.overview;

  const renderTopologySection = (tall = false) => (
    <div className="panel" style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div className="panel-header">
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span className="panel-title">Infrastructure Dependency Explorer</span>
          <span className="status-badge">
            {topology ? `${topology.nodes.length} nodes / ${topology.edges.length} links` : "Unavailable"}
          </span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {selectedNode && (
            <button
              type="button"
              onClick={() => setSelectedNodeId(null)}
              className="btn-secondary"
            >
              Clear node ({selectedNode.id})
            </button>
          )}
          {/* #9 — Token-based toggle buttons */}
          <div
            style={{
              display: "flex",
              border: "1px solid var(--aegis-border)",
              borderRadius: 8,
              backgroundColor: "var(--aegis-bg-subtle)",
              padding: 3,
              gap: 3,
            }}
          >
            <button
              type="button"
              onClick={() => setTopologyView("2d")}
              className={`btn-toggle ${topologyView === "2d" ? "btn-toggle--active" : ""}`}
            >
              2D Graph
            </button>
            <button
              type="button"
              onClick={() => setTopologyView("3d")}
              className={`btn-toggle ${topologyView === "3d" ? "btn-toggle--active" : ""}`}
            >
              3D View
            </button>
          </div>
        </div>
      </div>

      <div style={{ flex: 1, minHeight: tall ? 520 : 410, display: "flex", flexDirection: "column" }}>
        {topologyView === "3d" ? <Topology3D /> : <Topology2D />}
      </div>
    </div>
  );

  const renderMainContent = () => {
    switch (activeNav) {
      case "landing":
        return <LandingPage />;

      case "incidents":
      case "investigation":
        return (
          <div className="grid-2col-wide">
            <IncidentPanel />
            <InvestigationPanel />
          </div>
        );

      case "infrastructure":
        return renderTopologySection(true);

      case "approvals":
        return (
          <div className="grid-2col-wide">
            <ApprovalQueue />
            <InvestigationPanel />
          </div>
        );

      case "timeline":
        return <EventStream />;

      case "history":
        return <HistoryScreen />;

      case "health":
        return <HealthScreen />;

      case "settings":
        return <SettingsScreen />;

      case "overview":
      default:
        return <OverviewScreen topologySection={renderTopologySection(false)} />;
    }
  };

  return (
    <div className="app-shell">
      <Sidebar />

      <div className="app-main-col">
        {!backendReachable && !(isLoadingSnapshot && !connection.lastSnapshotAt) && (
          <div
            role="alert"
            className="mono"
            style={{
              backgroundColor: "#B42332",
              borderBottom: "1px solid #8F1B27",
              padding: "10px 24px",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              fontSize: 12,
              color: "#FFFFFF",
            }}
          >
            <span>BACKEND UNREACHABLE — NO DATA AVAILABLE</span>
            <button
              type="button"
              onClick={() => void fetchSnapshot()}
              style={{
                padding: "5px 12px",
                borderRadius: 6,
                backgroundColor: "#30101D",
                border: "1px solid #F5E9EC",
                color: "#FFFFFF",
                cursor: "pointer",
                fontWeight: 600,
              }}
            >
              Retry Connection
            </button>
          </div>
        )}

        {/* #1 & #16 — Dynamic & Sticky Page Header */}
        <header
          style={{
            position: "sticky",
            top: 0,
            zIndex: 20,
            borderBottom: "1px solid var(--aegis-border)",
            backgroundColor: "#FFFFFF",
            padding: "14px 24px",
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
          }}
        >
          <div>
            <h1
              className="font-heading"
              style={{
                margin: 0,
                fontSize: 18,
                fontWeight: 800,
                letterSpacing: "-0.01em",
                color: "var(--aegis-ink-primary)",
              }}
            >
              {pageMeta.title}
            </h1>
            <p style={{ margin: "2px 0 0", fontSize: 12.5, color: "var(--aegis-ink-secondary)" }}>
              {pageMeta.subtitle}
            </p>
          </div>

          <div className="mono" style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 11 }}>
            {health?.execution_mode === "simulated" && (
              <span
                className="status-badge"
                style={{
                  borderColor: "var(--aegis-sem-medium-border)",
                  backgroundColor: "var(--aegis-sem-medium-bg)",
                  color: "var(--aegis-sem-medium)",
                }}
              >
                SIMULATED EXECUTION
              </span>
            )}
            <span className="status-badge" style={{ backgroundColor: "var(--aegis-bg-subtle)" }}>
              operator: {operator?.username ?? "unknown"}
            </span>
            <button type="button" className="btn-secondary" onClick={() => void logout()}>
              Sign out
            </button>
          </div>
        </header>

        <main className="app-content">
          <KpiStrip />
          {renderMainContent()}
        </main>
      </div>

      {/* #14 — Global Toast Notifications */}
      <ToastContainer />
    </div>
  );
}
