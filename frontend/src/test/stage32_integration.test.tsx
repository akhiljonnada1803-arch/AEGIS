import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EventStream } from "../components/EventStream";
import { HealthScreen } from "../components/HealthScreen";
import { InvestigationPanel } from "../components/InvestigationPanel";
import { useAegisStore } from "../store/useAegisStore";
import type { IncidentDetail, IncidentTimelineEntry, StreamEventEntry } from "../types/aegis";

function makeIncidentDetail(id: string, service = "checkout"): IncidentDetail {
  return {
    id,
    scenario: "db_pool_exhaustion",
    source: "scenario",
    severity: "critical",
    status: "remediated",
    phase: "verification",
    execution_mode: "simulated",
    metadata: {
      alert_name: "HighLatency",
      service,
      metric: "p99_latency_ms",
      value: 1450,
      threshold: 500,
      description: "Connection pool exhausted",
      triggered_at: "2026-11-29T10:00:00Z",
    },
    evidence: [],
    hypotheses: [],
    proposal: null,
    validation: null,
    approval: null,
    execution: {
      operation_id: "op-123",
      action: "restart_pool",
      target: service,
      change_id: "chg-1",
      status: "simulated_applied",
      executed_at: "2026-11-29T10:01:00Z",
      execution_mode: "simulated",
      error: null,
    },
    verification: null,
    historical_references: [],
    updated_at: "2026-11-29T10:02:00Z",
  };
}

describe("AEGIS Stage 3.2 API Integration", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = "aegis_csrf=test-csrf-token";
    useAegisStore.setState({
      authStatus: "authenticated",
      operator: { username: "operator-ui", role: "admin" },
      backendReachable: true,
      health: {
        gateway: "ok",
        execution_mode: "simulated",
        dependencies: { gateway: "healthy" },
        timestamp: "2026-11-29T10:00:00Z",
      },
      securityStatus: null,
      costSummary: null,
      metrics: null,
      isLoadingMetrics: false,
      metricsError: null,
      auditVerification: null,
      isVerifyingAudit: false,
      auditError: null,
      lastAuditVerifiedAt: null,
      selectedIncidentId: null,
      selectedIncidentDetail: null,
      incidentTimeline: [],
      isLoadingTimeline: false,
      timelineError: null,
      timelineHasMore: false,
      timelineCursor: null,
      events: [],
      isReconcilingIncidentId: null,
      reconcileResult: null,
      reconcileError: null,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("loads and renders operational metrics in HealthScreen and handles error state", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          scope: "process_local",
          counters: { mcp_requests_total: { "evidence-mcp,success": 4 } },
          latencies_ms: { reconciliation: { count: 2, total_ms: 50, min_ms: 20, max_ms: 30, avg_ms: 25 } },
          durable_summary: { incidents_count: 3, audit_chain_count: 9 },
          timestamp: "2026-11-29T10:05:00Z",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(<HealthScreen />);
    expect(screen.getByText("Operational metrics unavailable.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /refresh metrics/i }));

    await waitFor(() => {
      expect(screen.getByText("mcp_requests_total")).toBeInTheDocument();
    });
    expect(screen.getByText(/evidence-mcp,success: 4/i)).toBeInTheDocument();
    expect(screen.getByText(/avg 25\.0ms \(n=2\)/i)).toBeInTheDocument();

    const [, init] = fetchMock.mock.calls[0];
    expect(init?.credentials).toBe("same-origin");
    expect((init?.headers as Headers).get("X-Request-ID")).toBeTruthy();

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Metrics store offline" }), { status: 503 }),
    );
    fireEvent.click(screen.getByRole("button", { name: /refresh metrics/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Metrics store offline");
    });
  });

  it("handles audit verification success, integrity failure, and duplicate-click guard", async () => {
    let resolveVerify!: (res: Response) => void;
    const pendingPromise = new Promise<Response>((resolve) => {
      resolveVerify = resolve;
    });
    const fetchMock = vi.spyOn(globalThis, "fetch").mockReturnValueOnce(pendingPromise);

    render(<HealthScreen />);

    const btn = screen.getByRole("button", { name: /verify audit chain/i });
    fireEvent.click(btn);
    fireEvent.click(btn);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveVerify(
        new Response(
          JSON.stringify({ valid: true, count: 12, head_hash: "abc123def456" }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    });

    await waitFor(() => {
      expect(screen.getByText("VALID")).toBeInTheDocument();
    });
    expect(screen.getByText(/Records checked: 12/)).toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ valid: false, error: "Hash mismatch at seq 4" }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: /verify audit chain/i }));

    await waitFor(() => {
      expect(screen.getByText("TAMPER / ERROR")).toBeInTheDocument();
    });
  });

  it("renders durable timeline and live SSE events in EventStream tabs", async () => {
    const durable: IncidentTimelineEntry[] = [
      {
        seq: 1,
        event_id: "evt-1",
        incident_id: "inc-1",
        event_type: "incident.created",
        timestamp: "2026-11-29T10:00:00.000Z",
        details: { severity: "critical" },
      },
      {
        seq: 2,
        event_id: "evt-2",
        incident_id: "inc-1",
        event_type: "remediation.completed",
        timestamp: "2026-11-29T10:02:00.000Z",
        outcome: "simulated_applied",
        details: { operation_id: "op-123" },
      },
    ];
    const live: StreamEventEntry[] = [
      {
        id: 100,
        event: "verification.completed",
        timestamp: "2026-11-29T10:03:00.000Z",
        incident_id: "inc-1",
        source: "orchestrator",
        data: { verdict: "recovered" },
      },
    ];

    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({ incident_id: "inc-1", items: durable, count: 2 }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    useAegisStore.setState({ selectedIncidentId: "inc-1", incidentTimeline: durable, events: live });
    render(<EventStream />);

    expect(screen.getByText("Live SSE (1)")).toBeInTheDocument();
    expect(screen.getByText("Durable (2)")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Durable (2)"));
    await waitFor(() => {
      expect(screen.getByText("incident.created")).toBeInTheDocument();
      expect(screen.getByText("remediation.completed")).toBeInTheDocument();
    });
  });

  it("executes reconciliation with confirmation, CSRF header, and refreshes timeline/snapshot", async () => {
    const detail = makeIncidentDetail("inc-9");
    useAegisStore.setState({
      selectedIncidentId: "inc-9",
      selectedIncidentDetail: detail,
    });

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/reconcile")) {
        return new Response(
          JSON.stringify({
            incident: { ...detail, status: "closed" },
            reconciliation: {
              outcome: "VERIFIED_RECOVERED",
              operator: "operator-ui",
              operation_id: "op-123",
              reconciled_at: "2026-11-29T10:05:00Z",
            },
            history: [
              {
                outcome: "VERIFIED_RECOVERED",
                operator: "operator-ui",
                operation_id: "op-123",
                reconciled_at: "2026-11-29T10:05:00Z",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/timeline")) {
        return new Response(JSON.stringify({ incident_id: "inc-9", items: [], count: 0 }), { status: 200 });
      }
      if (url.endsWith("/api/health")) {
        return new Response(
          JSON.stringify({ gateway: "ok", execution_mode: "simulated", dependencies: {}, timestamp: "2026-11-29T10:05:00Z" }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/topology")) {
        return new Response(JSON.stringify({ nodes: [], edges: [], updated_at: "2026-11-29T10:05:00Z" }), { status: 200 });
      }
      if (url.endsWith("/api/incidents")) {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }
      if (url.endsWith("/api/approvals")) {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    render(<InvestigationPanel />);
    fireEvent.click(screen.getByRole("button", { name: /reconcile incident inc-9/i }));
    expect(screen.getByText(/Confirm reconciliation for inc-9/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /confirm reconciliation/i }));

    await waitFor(() => {
      expect(screen.getByText(/Outcome: VERIFIED_RECOVERED/i)).toBeInTheDocument();
    });

    const reconcileCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/reconcile"));
    expect(reconcileCall).toBeDefined();
    const [, reconcileInit] = reconcileCall!;
    expect(reconcileInit?.credentials).toBe("same-origin");
    expect((reconcileInit?.headers as Headers).get("X-CSRF-Token")).toBe("test-csrf-token");
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/api/incidents/inc-9/timeline"))).toBe(true);
  });

  it("handles 401/403 authentication & CSRF errors on reconciliation", async () => {
    const detail = makeIncidentDetail("inc-403");
    useAegisStore.setState({ selectedIncidentId: "inc-403", selectedIncidentDetail: detail });

    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "Invalid CSRF token" }), { status: 403 }),
    );

    await useAegisStore.getState().reconcileIncident("inc-403");
    expect(useAegisStore.getState().reconcileError).toContain("Invalid CSRF token");

    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Unauthorized" }), { status: 401 }));
    await useAegisStore.getState().reconcileIncident("inc-403");
    expect(useAegisStore.getState().authStatus).toBe("unauthenticated");
  });

  it("prevents stale selectIncident responses from overwriting newer selection and handles timeouts", async () => {
    let resolveFirst!: (res: Response) => void;
    const firstPromise = new Promise<Response>((resolve) => {
      resolveFirst = resolve;
    });

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/incidents/inc-old")) {
        return firstPromise;
      }
      if (url.endsWith("/api/incidents/inc-new")) {
        return Promise.resolve(
          new Response(JSON.stringify(makeIncidentDetail("inc-new", "payments")), { status: 200 }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ incident_id: "inc-new", items: [], count: 0 }), { status: 200 }),
      );
    });

    const p1 = useAegisStore.getState().selectIncident("inc-old");
    const p2 = useAegisStore.getState().selectIncident("inc-new");

    await p2;
    await act(async () => {
      resolveFirst(new Response(JSON.stringify(makeIncidentDetail("inc-old", "auth")), { status: 200 }));
      await p1;
    });

    expect(useAegisStore.getState().selectedIncidentId).toBe("inc-new");
    expect(useAegisStore.getState().selectedIncidentDetail?.id).toBe("inc-new");

    vi.useFakeTimers();
    vi.spyOn(globalThis, "fetch").mockImplementation(
      (_input, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
    );

    const metricsPromise = useAegisStore.getState().fetchMetrics();
    await vi.advanceTimersByTimeAsync(25005);
    await metricsPromise;

    expect(useAegisStore.getState().metricsError).toMatch(/timed out/i);
  });

  it("clears stale selectedIncidentDetail when detail fetch fails and returns false on trigger error", async () => {
    useAegisStore.setState({
      selectedIncidentId: "inc-prev",
      selectedIncidentDetail: makeIncidentDetail("inc-prev"),
    });

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/incidents/inc-missing")) {
        return Promise.resolve(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }));
      }
      if (url.includes("/timeline")) {
        return Promise.resolve(new Response(JSON.stringify({ incident_id: "inc-missing", items: [], count: 0 }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ detail: "Server error" }), { status: 500 }));
    });

    await useAegisStore.getState().selectIncident("inc-missing");
    expect(useAegisStore.getState().selectedIncidentId).toBe("inc-missing");
    expect(useAegisStore.getState().selectedIncidentDetail).toBeNull();

    const ok = await useAegisStore.getState().triggerIncident("db_pool_exhaustion");
    expect(ok).toBe(false);
    expect(useAegisStore.getState().actionError).toBeTruthy();
  });
});
