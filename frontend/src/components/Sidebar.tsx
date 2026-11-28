import React, { useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckSquare,
  Clock,
  History,
  LayoutDashboard,
  Menu,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  Shield,
  X,
} from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import type { NavSection } from "../types/aegis";

const NAV_ITEMS: { id: NavSection; label: string; icon: React.ComponentType<{ size?: number | string }> }[] = [
  { id: "landing", label: "Mission Brief", icon: Shield },
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "incidents", label: "Incident Registry", icon: AlertTriangle },
  { id: "infrastructure", label: "Infrastructure", icon: Network },
  { id: "investigation", label: "Investigation", icon: Search },
  { id: "approvals", label: "Approval Center", icon: CheckSquare },
  { id: "timeline", label: "Event Timeline", icon: Clock },
  { id: "history", label: "Incident History", icon: History },
  { id: "health", label: "System Health", icon: Activity },
  { id: "settings", label: "Settings", icon: Settings },
];

export const Sidebar: React.FC = () => {
  const activeNav = useAegisStore((s) => s.activeNav);
  const setActiveNav = useAegisStore((s) => s.setActiveNav);
  const connection = useAegisStore((s) => s.connection);
  const health = useAegisStore((s) => s.health);
  const pendingCount = useAegisStore((s) => s.approvals.filter((a) => a.status === "pending").length);

  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  const connColor =
    connection.status === "live"
      ? "#187A56"
      : connection.status === "stale"
      ? "#A66C16"
      : connection.status === "connecting"
      ? "#3568A8"
      : "#B42332";

  return (
    <aside
      className={`aegis-sidebar ${collapsed ? "aegis-sidebar--collapsed" : ""}`}
      aria-label="Primary navigation"
    >
      <div>
        {/* Brand Header */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: collapsed ? "center" : "space-between",
            gap: 10,
            paddingBottom: 14,
            borderBottom: "1px solid #3A2030",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
            <svg width="30" height="30" viewBox="0 0 32 32" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
              <defs>
                <linearGradient id="aegis-oxblood-shield" x1="0" y1="0" x2="32" y2="32" gradientUnits="userSpaceOnUse">
                  <stop offset="0" stopColor="#A44960" />
                  <stop offset="1" stopColor="#54152B" />
                </linearGradient>
              </defs>
              <path
                d="M16 2.5 L28 7.5 C28 18.5 22.5 26.5 16 29.5 C9.5 26.5 4 18.5 4 7.5 Z"
                fill="url(#aegis-oxblood-shield)"
                stroke="#D28A98"
                strokeWidth="1.2"
              />
              <path d="M16 9 L11 21 H14 L15 18 H17 L18 21 H21 L16 9 Z" fill="#FFFFFF" />
            </svg>
            {!collapsed && (
              <div style={{ minWidth: 0 }}>
                <div
                  className="font-heading"
                  style={{ fontWeight: 800, fontSize: 15, letterSpacing: "0.05em", color: "#FFFFFF" }}
                >
                  AEGIS 2.0
                </div>
                <div className="mono" style={{ fontSize: 10, color: "#D28A98", letterSpacing: "0.06em" }}>
                  INCIDENT RESPONSE
                </div>
              </div>
            )}
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
            <button
              type="button"
              onClick={() => setCollapsed((c) => !c)}
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              style={{
                background: "transparent",
                border: "1px solid #3A2030",
                borderRadius: 6,
                color: "#D28A98",
                padding: 5,
                cursor: "pointer",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              {collapsed ? <PanelLeftOpen size={14} /> : <PanelLeftClose size={14} />}
            </button>
            <button
              type="button"
              className="mobile-nav-toggle"
              onClick={() => setMobileOpen((o) => !o)}
              aria-label={mobileOpen ? "Close navigation menu" : "Open navigation menu"}
              style={{
                background: "transparent",
                border: "1px solid #3A2030",
                borderRadius: 6,
                color: "#FFFFFF",
                padding: 5,
                cursor: "pointer",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              {mobileOpen ? <X size={16} /> : <Menu size={16} />}
            </button>
          </div>
        </div>

        {/* Navigation Links */}
        <nav
          style={{
            display: mobileOpen ? "flex" : undefined,
            flexDirection: "column",
            gap: 4,
            marginTop: 14,
          }}
        >
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = activeNav === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setActiveNav(item.id);
                    setMobileOpen(false);
                  }}
                  title={collapsed ? item.label : undefined}
                  aria-current={active ? "page" : undefined}
                  className={active && !collapsed ? "sidebar-nav-item--active" : undefined}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: collapsed ? "center" : "space-between",
                    padding: collapsed ? "9px 8px" : "9px 11px",
                    borderRadius: 8,
                    border: active ? "1px solid #A44960" : "1px solid transparent",
                    backgroundColor: active ? "#54152B" : "transparent",
                    color: active ? "#FFFFFF" : "#D28A98",
                    fontSize: 13,
                    fontWeight: active ? 700 : 500,
                    cursor: "pointer",
                    textAlign: "left",
                    transition: "background-color 0.15s ease, color 0.15s ease, border-left 0.1s ease",
                  }}
                >
                  <span style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <Icon size={16} />
                    {!collapsed && <span>{item.label}</span>}
                  </span>
                  {!collapsed && item.id === "approvals" && pendingCount > 0 && (
                    <span
                      className="mono"
                      style={{
                        backgroundColor: "#B42332",
                        color: "#FFFFFF",
                        borderRadius: 999,
                        padding: "1px 7px",
                        fontSize: 10.5,
                        fontWeight: 700,
                      }}
                    >
                      {pendingCount}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </nav>
      </div>

      {/* Footer Status */}
      <div
        style={{
          borderTop: "1px solid #3A2030",
          paddingTop: 12,
          display: "flex",
          flexDirection: "column",
          gap: 8,
          alignItems: collapsed ? "center" : "stretch",
        }}
      >
        <div
          className="mono"
          style={{
            fontSize: 11,
            display: "flex",
            alignItems: "center",
            justifyContent: collapsed ? "center" : "flex-start",
            gap: 7,
            color: "#F5E9EC",
          }}
        >
          <span
            style={{
              width: 8,
              height: 8,
              borderRadius: 999,
              backgroundColor: connColor,
              display: "inline-block",
              flexShrink: 0,
            }}
          />
          {!collapsed && <span>SSE: {connection.status.toUpperCase()}</span>}
        </div>
        {!collapsed && health?.execution_mode && (
          <div
            className="mono"
            style={{
              fontSize: 10,
              padding: "5px 8px",
              borderRadius: 6,
              border: "1px solid #76263D",
              backgroundColor: "#30101D",
              color: "#F5E9EC",
              fontWeight: 700,
              textAlign: "center",
              letterSpacing: "0.04em",
            }}
          >
            {health.execution_mode === "simulated" ? "SIMULATED EXECUTION" : health.execution_mode.toUpperCase()}
          </div>
        )}
      </div>
    </aside>
  );
};
