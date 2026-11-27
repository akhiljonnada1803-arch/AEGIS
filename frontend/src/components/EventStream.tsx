import React, { useMemo, useState } from "react";
import { useAegisStore } from "../store/useAegisStore";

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
      <div className="panel-header">
        <span className="mono" style={{ fontSize: 12, fontWeight: 700 }}>
          LIVE SSE EVENT STREAM ({filtered.length} / 500 MAX)
        </span>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <input
            type="text"
            placeholder="Filter events..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{
              backgroundColor: "#0a0d12",
              border: "1px solid #334155",
              color: "#f8fafc",
              padding: "4px 8px",
              borderRadius: 4,
              fontSize: 11,
            }}
          />
          <select
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            style={{
              backgroundColor: "#0a0d12",
              border: "1px solid #334155",
              color: "#f8fafc",
              padding: "4px 8px",
              borderRadius: 4,
              fontSize: 11,
            }}
          >
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <span className="mono" style={{ fontSize: 10, color: "#94a3b8" }}>
            Last ID: {connection.lastEventId ?? "none"}
          </span>
        </div>
      </div>

      <div style={{ maxHeight: 280, overflowY: "auto", padding: 8, backgroundColor: "#0a0d12" }}>
        {filtered.length === 0 ? (
          <div className="mono" style={{ fontSize: 11, color: "#64748b", padding: 8 }}>
            No SSE events received yet.
          </div>
        ) : (
          filtered.slice(0, 100).map((ev) => (
            <div
              key={`${ev.id}-${ev.timestamp}`}
              className="mono"
              style={{
                fontSize: 11,
                padding: "4px 6px",
                borderBottom: "1px solid #141a24",
                display: "grid",
                gridTemplateColumns: "60px 150px 90px 1fr",
                gap: 8,
              }}
            >
              <span style={{ color: "#64748b" }}>#{ev.id}</span>
              <span style={{ color: "#93c5fd", fontWeight: 700 }}>{ev.event}</span>
              <span style={{ color: "#fbbf24" }}>{ev.incident_id || "-"}</span>
              <span style={{ color: "#cbd5e1", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {JSON.stringify(ev.data)}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  );
};

