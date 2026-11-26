import React from "react";
import {
  Activity,
  AlertTriangle,
  CheckSquare,
  Clock,
  Cpu,
  History,
  LayoutDashboard,
  Network,
  Search,
  Settings,
} from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import type { NavSection } from "../types/aegis";

const NAV_ITEMS: { id: NavSection; label: string; icon: React.ComponentType<{ size?: number | string }> }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "incidents", label: "Incidents", icon: AlertTriangle },
  { id: "infrastructure", label: "Infrastructure", icon: Network },
  { id: "investigation", label: "Investigation", icon: Search },
  { id: "approvals", label: "Approvals", icon: CheckSquare },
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

  const connColor =
    connection.status === "live"
      ? "#10b981"
      : connection.status === "stale"
      ? "#f59e0b"
      : connection.status === "connecting"
      ? "#2563eb"
      : "#ef4444";

  return (
    <aside
      style={{
        width: 230,
        minWidth: 230,
        backgroundColor: "#0e121a",
        borderRight: "1px solid #263040",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        padding: 14,
      }}
    >
      <div>
        <div style={{ display: "flex", alignItems: "center", gap: 8, paddingBottom: 14, borderBottom: "1px solid #263040" }}>
          <Cpu size={20} color="#2563eb" />
          <div>
            <div style={{ fontWeight: 800, fontSize: 15, letterSpacing: "0.08em", color: "#f8fafc" }}>AEGIS</div>
            <div className="mono" style={{ fontSize: 10, color: "#64748b" }}>
              OPERATIONS COMMAND
            </div>
          </div>
        </div>

        <nav style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 14 }}>
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeNav === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setActiveNav(item.id)}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  padding: "8px 10px",
                  borderRadius: 4,
                  border: active ? "1px solid #2563eb" : "1px solid transparent",
                  backgroundColor: active ? "#162033" : "transparent",
                  color: active ? "#ffffff" : "#94a3b8",
                  fontSize: 12,
                  fontWeight: active ? 700 : 500,
                  cursor: "pointer",
                  textAlign: "left",
                }}
              >
                <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <Icon size={15} />
                  {item.label}
                </span>
                {item.id === "approvals" && pendingCount > 0 && (
                  <span
                    className="mono"
                    style={{
                      backgroundColor: "#78350f",
                      color: "#fbbf24",
                      border: "1px solid #f59e0b",
                      borderRadius: 4,
                      padding: "1px 5px",
                      fontSize: 10,
                    }}
                  >
                    {pendingCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      <div style={{ borderTop: "1px solid #263040", paddingTop: 12, display: "flex", flexDirection: "column", gap: 8 }}>
        <div className="mono" style={{ fontSize: 11, display: "flex", alignItems: "center", gap: 6 }}>
          <span style={{ width: 8, height: 8, borderRadius: 2, backgroundColor: connColor, display: "inline-block" }} />
          <span>SSE: {connection.status.toUpperCase()}</span>
        </div>
        {health?.execution_mode && (
          <div
            className="mono"
            style={{
              fontSize: 10,
              padding: "4px 6px",
              borderRadius: 4,
              border: "1px solid #f59e0b",
              backgroundColor: "#1f1708",
              color: "#fbbf24",
              fontWeight: 700,
              textAlign: "center",
            }}
          >
            {health.execution_mode === "simulated" ? "SIMULATED EXECUTION" : health.execution_mode.toUpperCase()}
          </div>
        )}
      </div>
    </aside>
  );
};
