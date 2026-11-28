import { create } from "zustand";
import type {
  ApprovalRecord,
  ConnectionState,
  CostSummaryResponse,
  HealthResponse,
  IncidentDetail,
  IncidentSummary,
  MemoryEpisode,
  NavSection,
  SecurityStatusResponse,
  StreamEventEntry,
  TopologyResponse,
} from "../types/aegis";

const MAX_EVENTS = 500;
const DEFAULT_STALE_MS = 15000;

interface AegisStore {
  authStatus: "loading" | "authenticated" | "unauthenticated";
  operator: { username: string; role: string } | null;
  authError: string | null;
  checkAuth: () => Promise<void>;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  connection: ConnectionState;
  backendReachable: boolean;
  health: HealthResponse | null;
  topology: TopologyResponse | null;
  incidents: IncidentSummary[];
  selectedIncidentId: string | null;
  selectedIncidentDetail: IncidentDetail | null;
  approvals: ApprovalRecord[];
  events: StreamEventEntry[];
  memoryEpisodes: MemoryEpisode[];
  ledgerRecords: Record<string, unknown>[];
  costSummary: CostSummaryResponse | null;
  securityStatus: SecurityStatusResponse | null;
  isLoadingSnapshot: boolean;
  snapshotError: string | null;
  selectedNodeId: string | null;
  activeNav: NavSection;
  topologyView: "2d" | "3d";
  submittingApprovalId: string | null;
  actionError: string | null;
  triggeringScenario: string | null;
  staleCheckTimer: number | null;

  setActiveNav: (nav: NavSection) => void;
  setTopologyView: (mode: "2d" | "3d") => void;
  setSelectedNodeId: (nodeId: string | null) => void;
  setStaleThresholdMs: (ms: number) => void;
  clearActionError: () => void;

  fetchSnapshot: () => Promise<void>;
  selectIncident: (incidentId: string) => Promise<void>;
  triggerIncident: (scenario: string) => Promise<void>;
  submitApprovalDecision: (
    approvalId: string,
    decision: "approve" | "reject",
    reason: string
  ) => Promise<void>;
  connectSSE: () => void;
  disconnectSSE: () => void;
  checkStaleness: () => void;
}

let activeEventSource: EventSource | null = null;
let reconnectTimer: number | null = null;
let rafHandle: number | null = null;
let pendingEventBatch: StreamEventEntry[] = [];
const seenEventIds = new Set<number>();

function csrfHeaders(headers: Record<string, string> = {}): Record<string, string> {
  const match = document.cookie.match(/(?:^|; )aegis_csrf=([^;]+)/);
  const token = match ? decodeURIComponent(match[1]) : "";
  return token ? { ...headers, "X-CSRF-Token": token } : headers;
}

export const useAegisStore = create<AegisStore>((set, get) => ({
  authStatus: "loading",
  operator: null,
  authError: null,
  checkAuth: async () => {
    try {
      const res = await fetch("/api/auth/me", { credentials: "same-origin" });
      if (!res.ok) {
        set({ authStatus: "unauthenticated", operator: null });
        return;
      }
      const body = await res.json();
      set({ authStatus: "authenticated", operator: body.operator, authError: null });
    } catch {
      set({ authStatus: "unauthenticated", operator: null, authError: "Unable to reach the authentication service." });
    }
  },
  login: async (username, password) => {
    set({ authError: null });
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || "Sign-in failed.");
      set({ authStatus: "authenticated", operator: body.operator, authError: null });
      await get().fetchSnapshot();
    } catch (error) {
      set({ authStatus: "unauthenticated", operator: null, authError: error instanceof Error ? error.message : "Sign-in failed." });
    }
  },
  logout: async () => {
    try {
      await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders(),
      });
    } finally {
      get().disconnectSSE();
      set({
        authStatus: "unauthenticated",
        operator: null,
        backendReachable: false,
        health: null,
        topology: null,
        incidents: [],
        approvals: [],
        events: [],
        memoryEpisodes: [],
        ledgerRecords: [],
        costSummary: null,
        securityStatus: null,
      });
    }
  },
  connection: {
    status: "connecting",
    lastEventAt: null,
    lastSnapshotAt: null,
    lastEventId: null,
    staleThresholdMs: DEFAULT_STALE_MS,
  },
  backendReachable: false,
  health: null,
  topology: null,
  incidents: [],
  selectedIncidentId: null,
  selectedIncidentDetail: null,
  approvals: [],
  events: [],
  memoryEpisodes: [],
  ledgerRecords: [],
  costSummary: null,
  securityStatus: null,
  isLoadingSnapshot: false,
  snapshotError: null,
  selectedNodeId: null,
  activeNav: "overview",
  topologyView: "2d",
  submittingApprovalId: null,
  actionError: null,
  triggeringScenario: null,
  staleCheckTimer: null,

  setActiveNav: (nav) => set({ activeNav: nav }),
  setTopologyView: (mode) => set({ topologyView: mode }),
  setSelectedNodeId: (nodeId) => set({ selectedNodeId: nodeId }),
  setStaleThresholdMs: (ms) =>
    set((s) => ({ connection: { ...s.connection, staleThresholdMs: Math.max(3000, ms) } })),
  clearActionError: () => set({ actionError: null }),

  fetchSnapshot: async () => {
    set({ isLoadingSnapshot: true, snapshotError: null });
    try {
      const [hRes, tRes, iRes, aRes, mRes, lRes, cRes, sRes] = await Promise.all([
        fetch("/api/health"),
        fetch("/api/topology"),
        fetch("/api/incidents"),
        fetch("/api/approvals"),
        fetch("/api/memory"),
        fetch("/api/ledger"),
        fetch("/api/cost/summary"),
        fetch("/api/security/status"),
      ]);

      if (!hRes.ok || !tRes.ok || !iRes.ok || !aRes.ok) {
        throw new Error("Gateway returned non-OK status");
      }

      const [health, topology, incData, aprData, memData, ledData, costSummary, securityStatus] = await Promise.all([
        hRes.json() as Promise<HealthResponse>,
        tRes.json() as Promise<TopologyResponse>,
        iRes.json() as Promise<{ items: IncidentSummary[] }>,
        aRes.json() as Promise<{ items: ApprovalRecord[] }>,
        mRes.ok ? mRes.json() : Promise.resolve({ episodes: [] }),
        lRes.ok ? lRes.json() : Promise.resolve({ records: [] }),
        cRes.ok ? (cRes.json() as Promise<CostSummaryResponse>) : Promise.resolve(null),
        sRes.ok ? (sRes.json() as Promise<SecurityStatusResponse>) : Promise.resolve(null),
      ]);

      const nowIso = new Date().toISOString();
      const items = incData.items || [];
      const curSelected = get().selectedIncidentId;
      const activeItem =
        items.find((x) => x.id === curSelected) ||
        items.find((x) => x.status !== "standby") ||
        items[0] ||
        null;

      let detail: IncidentDetail | null = get().selectedIncidentDetail;
      if (activeItem) {
        const dRes = await fetch(`/api/incidents/${encodeURIComponent(activeItem.id)}`);
        if (dRes.ok) {
          detail = (await dRes.json()) as IncidentDetail;
        }
      } else {
        detail = null;
      }

      set((s) => ({
        backendReachable: true,
        health,
        topology,
        incidents: items,
        selectedIncidentId: activeItem ? activeItem.id : null,
        selectedIncidentDetail: detail,
        approvals: aprData.items || [],
        memoryEpisodes: memData.episodes || [],
        ledgerRecords: ledData.records || [],
        costSummary,
        securityStatus,
        isLoadingSnapshot: false,
        snapshotError: null,
        connection: {
          ...s.connection,
          lastSnapshotAt: nowIso,
          status: activeEventSource && activeEventSource.readyState === EventSource.OPEN ? s.connection.status : "connecting",
        },
      }));
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Gateway unreachable";
      if (msg.includes("401") || msg.includes("non-OK status")) {
        const authRes = await fetch("/api/auth/me").catch(() => null);
        if (authRes && authRes.status === 401) {
          set({ authStatus: "unauthenticated", operator: null });
        }
      }
      set((s) => ({
        backendReachable: false,
        health: null,
        isLoadingSnapshot: false,
        snapshotError: msg,
        connection: {
          ...s.connection,
          status: "disconnected",
        },
      }));
    }
  },

  selectIncident: async (incidentId) => {
    set({ selectedIncidentId: incidentId });
    try {
      const res = await fetch(`/api/incidents/${encodeURIComponent(incidentId)}`);
      if (res.ok) {
        const detail = (await res.json()) as IncidentDetail;
        set({ selectedIncidentDetail: detail });
      }
    } catch {
      // handled by connection state
    }
  },

  triggerIncident: async (scenario) => {
    set({ triggeringScenario: scenario, actionError: null });
    try {
      const res = await fetch("/api/incidents/trigger", {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ scenario }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.detail || `Trigger failed (${res.status})`);
      }
      const detail = (await res.json()) as IncidentDetail;
      set({ selectedIncidentId: detail.id, selectedIncidentDetail: detail });
      await get().fetchSnapshot();
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Failed to trigger incident";
      set({ actionError: msg });
    } finally {
      set({ triggeringScenario: null });
    }
  },

  submitApprovalDecision: async (approvalId, decision, reason) => {
    set({ submittingApprovalId: approvalId, actionError: null });
    try {
      const res = await fetch(`/api/approvals/${encodeURIComponent(approvalId)}/decision`, {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ decision, reason }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body.detail || `HTTP ${res.status}: Decision rejected`);
      }
      // Update strictly from confirmed backend response (never optimistic)
      await get().fetchSnapshot();
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Approval submission failed";
      set({ actionError: msg });
      await get().fetchSnapshot();
    } finally {
      set({ submittingApprovalId: null });
    }
  },

  checkStaleness: () => {
    const { connection, backendReachable } = get();
    if (!backendReachable) {
      if (connection.status !== "disconnected") {
        set({ connection: { ...connection, status: "disconnected" } });
      }
      return;
    }
    if (!connection.lastEventAt) return;
    const ageMs = Date.now() - new Date(connection.lastEventAt).getTime();
    if (ageMs > connection.staleThresholdMs && connection.status === "live") {
      set({ connection: { ...connection, status: "stale" } });
    }
  },

  connectSSE: () => {
    if (activeEventSource) {
      activeEventSource.close();
      activeEventSource = null;
    }
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }

    set((s) => ({ connection: { ...s.connection, status: "connecting" } }));

    const es = new EventSource("/api/events");
    activeEventSource = es;

    const flushBatch = () => {
      rafHandle = null;
      if (pendingEventBatch.length === 0) return;
      const batch = pendingEventBatch;
      pendingEventBatch = [];

      let needsRefresh = false;
      let latestId = get().connection.lastEventId;
      const nowIso = new Date().toISOString();

      for (const item of batch) {
        if (item.id > 0 && (latestId === null || item.id > latestId)) {
          latestId = item.id;
        }
        if (item.event !== "system.health") {
          needsRefresh = true;
        }
      }

      set((s) => {
        const merged = [...batch.reverse(), ...s.events].slice(0, MAX_EVENTS);
        return {
          backendReachable: true,
          events: merged,
          connection: {
            ...s.connection,
            status: "live",
            lastEventAt: nowIso,
            lastEventId: latestId,
          },
        };
      });

      if (needsRefresh) {
        void get().fetchSnapshot();
      }
    };

    const handleIncoming = (eventType: string, raw: MessageEvent) => {
      const numericId = raw.lastEventId ? parseInt(raw.lastEventId, 10) : 0;
      if (numericId > 0 && seenEventIds.has(numericId)) {
        return; // idempotent dedupe
      }
      if (numericId > 0) {
        seenEventIds.add(numericId);
        if (seenEventIds.size > MAX_EVENTS * 2) {
          const first = seenEventIds.values().next().value;
          if (first !== undefined) seenEventIds.delete(first);
        }
      }

      let parsed: Record<string, unknown> = {};
      try {
        parsed = JSON.parse(raw.data || "{}");
      } catch {
        parsed = { raw: raw.data };
      }

      if (eventType === "snapshot.required") {
        void get().fetchSnapshot();
      }

      pendingEventBatch.push({
        id: numericId,
        event: eventType,
        timestamp: typeof parsed.timestamp === "string" ? parsed.timestamp : new Date().toISOString(),
        incident_id: typeof parsed.incident_id === "string" ? parsed.incident_id : undefined,
        severity: typeof parsed.severity === "string" ? parsed.severity : undefined,
        source: eventType === "system.health" ? "gateway" : "orchestrator",
        data: parsed,
      });

      if (rafHandle === null) {
        rafHandle = window.requestAnimationFrame(flushBatch);
      }
    };

    const categories = [
      "system.health",
      "incident.created",
      "incident.updated",
      "evidence.collected",
      "analysis.completed",
      "remediation.proposed",
      "approval.requested",
      "approval.updated",
      "remediation.started",
      "remediation.completed",
      "verification.completed",
      "verification.failed",
      "snapshot.required",
    ];
    for (const cat of categories) {
      es.addEventListener(cat, (ev) => handleIncoming(cat, ev as MessageEvent));
    }

    es.onopen = () => {
      void get().fetchSnapshot();
      set((s) => ({
        backendReachable: true,
        connection: { ...s.connection, status: "live", lastEventAt: new Date().toISOString() },
      }));
    };

    es.onerror = () => {
      es.close();
      activeEventSource = null;
      set((s) => ({
        backendReachable: false,
        connection: { ...s.connection, status: "disconnected" },
      }));
      void fetch("/api/auth/me", { credentials: "same-origin" })
        .then((res) => {
          if (res.status === 401) {
            set({ authStatus: "unauthenticated", operator: null });
          }
        })
        .catch(() => {});
      reconnectTimer = window.setTimeout(() => {
        if (get().authStatus === "authenticated") get().connectSSE();
      }, 3000);
    };
  },

  disconnectSSE: () => {
    if (activeEventSource) {
      activeEventSource.close();
      activeEventSource = null;
    }
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (rafHandle !== null) {
      window.cancelAnimationFrame(rafHandle);
      rafHandle = null;
    }
  },
}));

