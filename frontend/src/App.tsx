import React, { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import { ChevronDown, LogOut } from "lucide-react";
import { LoginPage } from "./components/LoginPage";
import { ApprovalQueue } from "./components/ApprovalQueue";
import { EventStream } from "./components/EventStream";
import { HealthScreen } from "./components/HealthScreen";
import { HistoryScreen } from "./components/HistoryScreen";
import { HostedModeNotice } from "./components/HostedModeNotice";
import { IncidentPanel } from "./components/IncidentPanel";
import { InvestigationPanel } from "./components/InvestigationPanel";
import { KpiStrip } from "./components/KpiStrip";
import { LandingPage } from "./components/LandingPage";
import { OverviewScreen } from "./components/OverviewScreen";
import { NAV_ITEMS, Sidebar } from "./components/Sidebar";
import { ToastContainer } from "./components/Toast";
import { Topology2D } from "./components/Topology2D";
import { AegisLogo, BACK, EXPO, PillTabs, RiseTitle, initialsOf } from "./components/ui/corbel-primitives";
import { PAGE_META } from "./config/pageMeta";
import { useAegisStore } from "./store/useAegisStore";
import type { NavSection } from "./types/aegis";

const Topology3D = React.lazy(() =>
  import("./components/Topology3D").then((m) => ({ default: m.Topology3D })),
);

const PRIMARY_TABS: NavSection[] = [
  "overview",
  "incidents",
  "infrastructure",
  "investigation",
  "approvals",
  "timeline",
];
const OVERFLOW_TABS: NavSection[] = ["history", "health", "landing"];

export default function App() {
  const {
    backendReachable,
    isLoadingSnapshot,
    connection,
    health,
    topology,
    approvals,
    activeNav,
    topologyView,
    theme,
    palette,
    authStatus,
    operator,
    checkAuth,
    logout,
    selectedNodeId,
    setActiveNav,
    setTopologyView,
    setSelectedNodeId,
    fetchSnapshot,
    connectSSE,
    disconnectSSE,
    checkStaleness,
  } = useAegisStore();

  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const moreMenuRef = useRef<HTMLDivElement | null>(null);
  const tabsWrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    void checkAuth();
  }, [checkAuth]);

  useEffect(() => {
    if (authStatus !== "authenticated") return;
    if (window.location.pathname === "/login") {
      window.history.replaceState(null, "", "/dashboard");
    }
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

  const closeMoreMenu = useCallback(() => setMoreMenuOpen(false), []);
  useEffect(() => {
    if (!moreMenuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeMoreMenu();
    };
    const onDown = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (
        target &&
        !moreMenuRef.current?.contains(target) &&
        !tabsWrapRef.current?.contains(target)
      ) {
        closeMoreMenu();
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [moreMenuOpen, closeMoreMenu]);

  if (authStatus === "loading") {
    return (
      <div className="cb auth-loading" data-theme={theme} data-palette={palette}>
        AEGIS 2.0 <span>SECURE OPERATOR CONSOLE</span>
      </div>
    );
  }
  if (authStatus !== "authenticated") {
    return <LoginPage />;
  }

  const selectedNode = topology?.nodes.find((node) => node.id === selectedNodeId) ?? null;
  const pageMeta = PAGE_META[activeNav] ?? PAGE_META.overview;
  const pendingApprovals = approvals.filter((a) => a.status === "pending").length;
  const inOverflow = OVERFLOW_TABS.includes(activeNav);

  const tabItems = [
    ...PRIMARY_TABS.map((id) => {
      const meta = NAV_ITEMS.find((n) => n.id === id);
      return {
        id: id as NavSection | "more",
        label: meta?.label ?? id,
        count: id === "approvals" ? pendingApprovals : undefined,
      };
    }),
    {
      id: "more" as const,
      label: "More",
      current: false,
      trail: (
        <ChevronDown
          size={14}
          strokeWidth={2.4}
          aria-hidden="true"
          className={`-ml-0.5 transition-transform ${moreMenuOpen ? "rotate-180" : ""}`}
        />
      ),
      attrs: {
        "aria-expanded": moreMenuOpen,
        "aria-controls": moreMenuOpen ? "aegis-more-menu" : undefined,
      },
    },
  ];

  const renderTopologySection = (tall = false) => (
    <div className="panel" style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div className="panel-header flex-wrap">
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
          <div className="cb-well inline-flex gap-1 rounded-full p-1">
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
        {topologyView === "3d" ? (
          <Suspense
            fallback={
              <div className="cb-faint p-6 text-center text-xs">
                Loading 3D WebGL topology explorer...
              </div>
            }
          >
            <Topology3D />
          </Suspense>
        ) : (
          <Topology2D />
        )}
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

      case "overview":
      default:
        return <OverviewScreen topologySection={renderTopologySection(false)} />;
    }
  };

  const operatorInitials = initialsOf(operator?.username ?? "OP") || "OP";
  const sseLive = connection.status === "live";

  return (
    <MotionConfig reducedMotion="user">
      <div
        data-theme={theme}
        data-palette={palette}
        className="cb relative isolate min-h-screen w-full min-w-0 overflow-x-clip lg:h-[100dvh] lg:overflow-hidden"
      >
        {/* Corbel Ambient Animated Mesh Background */}
        <div
          className="cb-mesh pointer-events-none fixed inset-0 -z-10 overflow-hidden lg:absolute"
          aria-hidden="true"
        >
          <i />
          <i />
          <i />
        </div>

        <div className="relative mx-auto flex h-full w-full max-w-[100rem] flex-col">
          {/* Floating Corbel Dock (Left pill on desktop, bottom bar on mobile) */}
          <Sidebar />

          {/* Top Bar */}
          <motion.header
            className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-4 pb-3 pt-4 sm:px-6 lg:grid-cols-[auto_minmax(0,1fr)_auto] lg:gap-4 lg:pb-4 lg:pl-[92px] lg:pr-6 lg:pt-[20px]"
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.45, ease: EXPO }}
          >
            <button
              type="button"
              onClick={() => setActiveNav("overview")}
              className="inline-flex min-w-0 items-center gap-2.5 rounded-[14px] border-0 bg-transparent p-0 text-left text-[var(--cb-text)]"
              aria-label="AEGIS 2.0: Command Center"
            >
              <span className="grid h-10 w-10 flex-none place-items-center rounded-[13px] bg-[var(--cb-pill)] text-[var(--cb-on-pill)]">
                <AegisLogo className="h-5 w-5" />
              </span>
              <span className="grid min-w-0 leading-[1.2]">
                <b className="truncate text-[16.5px] font-bold tracking-[-0.02em]">AEGIS 2.0</b>
                <small className="cb-muted whitespace-nowrap text-xs max-xl:hidden">
                  Autonomous Incident Response
                </small>
              </span>
            </button>

            <div ref={tabsWrapRef} className="relative hidden min-w-0 justify-self-center lg:block">
              <PillTabs<NavSection | "more">
                variant="ink"
                label="Primary navigation"
                value={inOverflow ? "more" : activeNav}
                onSelect={(v) => {
                  if (v !== "more") {
                    setActiveNav(v);
                    setMoreMenuOpen(false);
                    return;
                  }
                  setMoreMenuOpen((o) => !o);
                }}
                items={tabItems}
              />
              <AnimatePresence>
                {moreMenuOpen && (
                  <motion.div
                    ref={moreMenuRef}
                    id="aegis-more-menu"
                    className="cb-float absolute right-0 top-[calc(100%+10px)] z-50 w-[230px] rounded-[20px] p-1.5"
                    initial={{ opacity: 0, y: -6, scale: 0.97 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={{ opacity: 0, y: -4, scale: 0.98, transition: { duration: 0.14 } }}
                    transition={{ duration: 0.25, ease: BACK }}
                  >
                    <ul className="m-0 grid list-none gap-0.5 p-0">
                      {OVERFLOW_TABS.map((id) => {
                        const item = NAV_ITEMS.find((n) => n.id === id);
                        if (!item) return null;
                        const Icon = item.icon;
                        const on = activeNav === id;
                        return (
                          <li key={id}>
                            <button
                              type="button"
                              aria-current={on ? "page" : undefined}
                              onClick={() => {
                                setActiveNav(id);
                                closeMoreMenu();
                              }}
                              className={`flex h-11 w-full items-center gap-3 rounded-[14px] border-0 px-3 text-left text-[13.5px] font-semibold transition-colors ${
                                on
                                  ? "bg-[var(--cb-pill)] text-[var(--cb-on-pill)]"
                                  : "bg-transparent text-[var(--cb-text)] hover:bg-[var(--cb-well)]"
                              }`}
                            >
                              <Icon size={17} aria-hidden="true" className={on ? "" : "cb-muted"} />
                              {item.label}
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>

            <div className="flex flex-wrap items-center justify-end gap-2 justify-self-end">
              {health?.execution_mode === "simulated" && (
                <span
                  className="status-badge max-xl:hidden"
                  style={{
                    borderColor: "var(--aegis-sem-medium-border)",
                    backgroundColor: "var(--aegis-sem-medium-bg)",
                    color: "var(--aegis-sem-medium)",
                  }}
                >
                  SIMULATED EXECUTION
                </span>
              )}
              <span
                className="hidden items-center gap-1.5 rounded-full bg-[var(--cb-glass-2)] py-1 pl-1 pr-2.5 shadow-[inset_0_0_0_1px_var(--cb-rim)] md:inline-flex"
                title={`Signed in as ${operator?.username ?? "operator"}`}
              >
                <span
                  className="cb-av h-7 w-7 text-[10.5px]"
                  style={{ ["--h" as string]: "145" } as React.CSSProperties}
                  aria-hidden="true"
                >
                  {operatorInitials}
                </span>
                <span className="mono text-[11px] font-semibold text-[var(--cb-text)]">
                  {operator?.username ?? "unknown"}
                </span>
              </span>
              <button
                type="button"
                className="cb-btn cb-btn-sm shrink-0"
                onClick={() => void logout()}
                aria-label="Sign out"
              >
                <LogOut size={14} aria-hidden="true" />
                <span className="max-sm:hidden">Sign out</span>
              </button>
            </div>
          </motion.header>

          {/* Main Content Scroll Canvas */}
          <main className="cb-scroll min-w-0 flex-1 overflow-y-auto px-4 pb-[120px] sm:px-6 lg:pb-10 lg:pl-[104px] lg:pr-7">
            {/* Single Consolidated Backend Offline Alert */}
            {!backendReachable && !(isLoadingSnapshot && !connection.lastSnapshotAt) && (
              <div
                role="alert"
                className="mono mb-4 flex flex-wrap items-center justify-between gap-3 rounded-[18px] border border-[var(--aegis-sem-critical-border)] bg-[var(--aegis-sem-critical-bg)] px-4 py-3 text-xs font-semibold text-[var(--aegis-sem-critical)]"
              >
                <span>BACKEND UNREACHABLE — NO DATA AVAILABLE</span>
                <button
                  type="button"
                  onClick={() => void fetchSnapshot()}
                  className="cb-btn cb-btn-ink cb-btn-sm"
                >
                  Retry Connection
                </button>
              </div>
            )}

            {/* Dynamic Page Title & Live SSE Telemetry Pill */}
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <RiseTitle text={pageMeta.title} />
                <p className="cb-muted m-0 mt-1 text-[13px]">{pageMeta.subtitle}</p>
              </div>

              <div
                className={`inline-flex h-[34px] items-center gap-2 rounded-full pl-3 pr-3.5 text-[12.5px] font-semibold ${
                  sseLive
                    ? "bg-[var(--cb-mint)] text-[#14202a] [.cb[data-palette=mono][data-theme=dark]_&]:bg-[var(--cb-glass-2)] [.cb[data-palette=mono][data-theme=dark]_&]:text-[var(--cb-text)] [.cb[data-palette=mono]:not([data-theme=dark])_&]:shadow-[inset_0_0_0_1px_var(--cb-line)]"
                    : "bg-[var(--cb-glass-2)] text-[var(--cb-text)] shadow-[inset_0_0_0_1px_var(--cb-line-2)]"
                }`}
                title="Real-time SSE event stream status"
              >
                <span
                  className={`${sseLive ? "cb-ping" : ""} relative h-2 w-2 rounded-full`}
                  style={{
                    backgroundColor: sseLive
                      ? "currentColor"
                      : connection.status === "stale"
                      ? "var(--aegis-sem-medium)"
                      : "var(--aegis-sem-critical)",
                  }}
                  aria-hidden="true"
                />
                <span className="mono text-[11px] font-bold">
                  SSE: {connection.status.toUpperCase()}
                </span>
              </div>
            </div>

            <div className="flex flex-col gap-4">
              <HostedModeNotice />
              <KpiStrip />
              {renderMainContent()}
            </div>
          </main>
        </div>

        <ToastContainer />
      </div>
    </MotionConfig>
  );
}
