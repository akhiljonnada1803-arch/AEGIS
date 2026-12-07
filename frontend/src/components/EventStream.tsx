import React, { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";
import { EmptyState } from "./EmptyState";
import { Segmented } from "./ui/corbel-primitives";
import { fmtTime } from "../utils/fmt";

export const EventStream: React.FC = () => {
  const events = useAegisStore((s) => s.events);
  const connection = useAegisStore((s) => s.connection);
  const selectedIncidentId = useAegisStore((s) => s.selectedIncidentId);
  const incidentTimeline = useAegisStore((s) => s.incidentTimeline);
  const isLoadingTimeline = useAegisStore((s) => s.isLoadingTimeline);
  const timelineError = useAegisStore((s) => s.timelineError);
  const timelineHasMore = useAegisStore((s) => s.timelineHasMore);
  const timelineCursor = useAegisStore((s) => s.timelineCursor);
  const fetchIncidentTimeline = useAegisStore((s) => s.fetchIncidentTimeline);

  const [mode, setMode] = useState<"sse" | "timeline">("sse");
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

  const filteredTimeline = useMemo(() => {
    const q = search.trim().toLowerCase();
    return incidentTimeline.filter((entry) => {
      if (!q) return true;
      return (
        entry.event_type.toLowerCase().includes(q) ||
        entry.incident_id.toLowerCase().includes(q) ||
        JSON.stringify(entry.details).toLowerCase().includes(q)
      );
    });
  }, [incidentTimeline, search]);

  const categories = useMemo(() => {
    return ["all", ...Array.from(new Set(events.map((e) => e.event)))];
  }, [events]);

  return (
    <div className="panel">
      <div className="panel-header flex-wrap">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="panel-title">Event &amp; Audit Timeline</span>
          <Segmented<"sse" | "timeline">
            small
            tabs
            label="Event view mode"
            value={mode}
            onChange={setMode}
            items={[
              { id: "sse", label: `Live SSE (${filtered.length})` },
              { id: "timeline", label: `Durable (${filteredTimeline.length})` },
            ]}
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search
              size={14}
              aria-hidden="true"
              className="cb-faint pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2"
            />
            <input
              type="search"
              aria-label="Filter events"
              placeholder="Filter events..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="cb-input h-8 w-[160px] rounded-full pl-8 pr-3 text-xs"
            />
          </div>
          {mode === "sse" && (
            <select
              aria-label="Filter by event type"
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
              className="cb-input h-8 w-auto rounded-full px-3 text-xs"
            >
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          )}
          <span className="mono cb-faint text-[10.5px]">
            {mode === "sse"
              ? `Last ID: ${connection.lastEventId ?? "none"}`
              : selectedIncidentId
              ? `Incident: ${selectedIncidentId}`
              : "No incident selected"}
          </span>
        </div>
      </div>

      <div className="cb-scroll max-h-[340px] overflow-y-auto p-3">
        {mode === "sse" ? (
          filtered.length === 0 ? (
            <EmptyState
              icon="clock"
              headline="No SSE events received yet"
              sub="Live gateway events will stream here as incidents are ingested or updated."
            />
          ) : (
            filtered.slice(0, 100).map((ev) => (
              <div
                key={`${ev.id}-${ev.timestamp}`}
                className="mono cb-row flex flex-col gap-1 border-b border-[var(--cb-line)] px-2.5 py-2 text-[11.5px] sm:grid sm:grid-cols-[56px_170px_92px_1fr] sm:items-center sm:gap-2"
              >
                <span className="cb-faint">#{ev.id}</span>
                <span className="truncate font-bold text-[var(--cb-primary-ink)]">{ev.event}</span>
                <span className="truncate font-semibold" style={{ color: "var(--aegis-sem-medium)" }}>
                  {ev.incident_id || "-"}
                </span>
                <span className="truncate text-[var(--cb-text)]">{JSON.stringify(ev.data)}</span>
              </div>
            ))
          )
        ) : timelineError ? (
          <div
            role="alert"
            className="mono rounded-[12px] border border-[var(--aegis-sem-critical-border)] bg-[var(--aegis-sem-critical-bg)] p-3 text-xs text-[var(--aegis-sem-critical)]"
          >
            {timelineError}
          </div>
        ) : filteredTimeline.length === 0 ? (
          <EmptyState
            icon="clock"
            headline={selectedIncidentId ? "No durable timeline entries" : "Select an incident"}
            sub={
              selectedIncidentId
                ? `No persisted timeline records found for ${selectedIncidentId}.`
                : "Select an incident in the registry to inspect its durable SQLite timeline."
            }
          />
        ) : (
          <div className="flex flex-col">
            {filteredTimeline.map((entry) => (
              <div
                key={entry.event_id}
                className="mono cb-row flex flex-col gap-1 border-b border-[var(--cb-line)] px-2.5 py-2 text-[11.5px] sm:grid sm:grid-cols-[56px_170px_145px_1fr] sm:items-center sm:gap-2"
              >
                <span className="cb-faint">#{entry.seq}</span>
                <span className="truncate font-bold text-[var(--cb-primary-ink)]">
                  {entry.event_type}
                </span>
                <span className="cb-muted truncate">{fmtTime(entry.timestamp)}</span>
                <span className="truncate text-[var(--cb-text)]">
                  {JSON.stringify(entry.details)}
                </span>
              </div>
            ))}
            {timelineHasMore && selectedIncidentId && timelineCursor && (
              <div className="mt-2 flex justify-center">
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={isLoadingTimeline}
                  onClick={() => void fetchIncidentTimeline(selectedIncidentId, timelineCursor)}
                >
                  {isLoadingTimeline ? "Loading..." : "Load older timeline entries"}
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
