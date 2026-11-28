import React, { useMemo, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import { EmptyState } from "./EmptyState";

export const EventStream: React.FC = () => {
  const events = useAegisStore((s) => s.events);
  const connection = useAegisStore((s) => s.connection);
  const [search, setSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState("all");

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return events.filter((ev) => {
      if (typeFilter !== "all" && ev.event !== typeFilter) return false;
      if (!q) return true;
      return (
        ev.event.toLowerCase().includes(q) ||
        (ev.incident_id || "").toLowerCase().includes(q) ||
        JSON.stringify(ev.data).toLowerCase().includes(q)
      );
    });
  }, [events, search, typeFilter]);

  const categories = useMemo(() => {
    return ["all", ...Array.from(new Set(events.map((e) => e.event)))];
  }, [events]);

  return (
    <div className="panel">
      <div className="panel-header" style={{ flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span className="panel-title">Event Timeline</span>
          <span className="status-badge">{filtered.length} / 500 MAX</span>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <input
            type="search"
            aria-label="Filter events"
            placeholder="Filter events..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border-strong)",
              color: "var(--aegis-ink-primary)",
              padding: "5px 9px",
              borderRadius: 6,
              fontSize: 11.5,
            }}
          />
          <select
            aria-label="Filter by event type"
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            style={{
              backgroundColor: "var(--aegis-bg-canvas)",
              border: "1px solid var(--aegis-border-strong)",
              color: "var(--aegis-ink-primary)",
              padding: "5px 9px",
              borderRadius: 6,
              fontSize: 11.5,
            }}
          >
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <span className="mono" style={{ fontSize: 10.5, color: "var(--aegis-ink-secondary)" }}>
            Last ID: {connection.lastEventId ?? "none"}
          </span>
        </div>
      </div>

      <div style={{ maxHeight: 300, overflowY: "auto", padding: 10, backgroundColor: "var(--aegis-bg-canvas)" }}>
        {filtered.length === 0 ? (
          <EmptyState
            icon="clock"
            headline="No SSE events received yet"
            sub="Live gateway events will stream here as incidents are ingested or updated."
          />
        ) : (
          filtered.slice(0, 100).map((ev) => (
            <div
              key={`${ev.id}-${ev.timestamp}`}
              className="mono"
              style={{
                fontSize: 11.5,
                padding: "6px 8px",
                borderBottom: "1px solid var(--aegis-border)",
                display: "grid",
                gridTemplateColumns: "60px 160px 90px 1fr",
                gap: 8,
              }}
            >
              <span style={{ color: "var(--aegis-ink-muted)" }}>#{ev.id}</span>
              <span style={{ color: "var(--aegis-brand-800)", fontWeight: 700 }}>{ev.event}</span>
              <span style={{ color: "var(--aegis-sem-medium)" }}>{ev.incident_id || "-"}</span>
              <span style={{ color: "var(--aegis-ink-primary)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {JSON.stringify(ev.data)}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  );
};
