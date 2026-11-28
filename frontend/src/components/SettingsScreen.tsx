import React, { useState } from "react";
import { useAegisStore } from "../store/useAegisStore";
import { fireToast } from "./Toast";

export const SettingsScreen: React.FC = () => {
  const connection = useAegisStore((s) => s.connection);
  const operator = useAegisStore((s) => s.operator);
  const setStaleThresholdMs = useAegisStore((s) => s.setStaleThresholdMs);

  const [staleSecondsInput, setStaleSecondsInput] = useState(
    Math.round(connection.staleThresholdMs / 1000),
  );
  // #10 — Save feedback state
  const [saved, setSaved] = useState(false);

  const handleApply = () => {
    const clamped = Math.max(5, Math.min(300, staleSecondsInput || 20));
    setStaleSecondsInput(clamped);
    setStaleThresholdMs(clamped * 1000);
    setSaved(true);
    fireToast("success", `Telemetry stale threshold updated to ${clamped}s`);
    window.setTimeout(() => setSaved(false), 1500);
  };

  return (
    <div className="panel" style={{ maxWidth: 640 }}>
      <div className="panel-header">
        <span className="panel-title">Operator &amp; Telemetry Settings</span>
      </div>
      <div style={{ padding: 18, display: "flex", flexDirection: "column", gap: 18, fontSize: 12.5 }}>
        <div>
          <label
            className="mono"
            style={{
              display: "block",
              color: "var(--aegis-ink-secondary)",
              textTransform: "uppercase",
              letterSpacing: "0.06em",
              fontSize: 10.5,
              fontWeight: 700,
              marginBottom: 6,
            }}
          >
            Authenticated Operator
          </label>
          <div
            className="mono"
            aria-label="Authenticated operator identity"
            style={{
              width: "100%",
              boxSizing: "border-box",
              backgroundColor: "var(--aegis-bg-subtle)",
              border: "1px solid var(--aegis-border-strong)",
              borderRadius: 8,
              padding: "10px 12px",
              color: "var(--aegis-ink-primary)",
            }}
          >
            {operator?.username ?? "Not signed in"} {operator?.role ? `• ${operator.role}` : ""}
          </div>
          <p style={{ margin: "6px 0 0", color: "var(--aegis-ink-muted)", fontSize: 11 }}>
            Identity is verified by the server session and cannot be edited from the browser.
          </p>
        </div>

        <div>
          <label
            htmlFor="stale-threshold-input"
            className="mono"
            style={{
              display: "block",
              color: "var(--aegis-ink-secondary)",
              textTransform: "uppercase",
              letterSpacing: "0.06em",
              fontSize: 10.5,
              fontWeight: 700,
              marginBottom: 6,
            }}
          >
            Telemetry Stale Threshold (seconds)
          </label>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <input
              id="stale-threshold-input"
              type="number"
              min={5}
              max={300}
              value={staleSecondsInput}
              onChange={(e) => setStaleSecondsInput(Number(e.target.value) || 20)}
              className="mono"
              style={{
                width: 120,
                backgroundColor: "#FFFFFF",
                border: "1px solid var(--aegis-border-strong)",
                borderRadius: 8,
                padding: "8px 12px",
                color: "var(--aegis-ink-primary)",
              }}
            />
            <button type="button" onClick={handleApply} className="btn-primary">
              {saved ? "✓ Saved" : "Apply"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
