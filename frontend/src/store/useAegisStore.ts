import { create } from "zustand";
import type { CorbelPalette, CorbelTheme } from "../components/ui/corbel-primitives";
import type {
  ApprovalRecord,
  AuditVerifyResponse,
  ConnectionState,
  CostSummaryResponse,
  HealthResponse,
  IncidentDetail,
  IncidentSummary,
  IncidentTimelineEntry,
  IncidentTimelineResponse,
  MemoryEpisode,
  NavSection,
  OperationalMetricsResponse,
  ReconcileIncidentResponse,
  SecurityStatusResponse,
  StreamEventEntry,
  TopologyResponse,
} from "../types/aegis";

const MAX_EVENTS = 500;
const DEFAULT_STALE_MS = 15000;
const DEFAULT_TIMEOUT_MS = 25000;
const ACTION_TIMEOUT_MS = 35000;
const RECONCILE_TIMEOUT_MS = 35000;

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
  metrics: OperationalMetricsResponse | null;
  isLoadingMetrics: boolean;
  metricsError: string | null;
  auditVerification: AuditVerifyResponse | null;
  isVerifyingAudit: boolean;
  auditError: string | null;
  lastAuditVerifiedAt: string | null;
  incidentTimeline: IncidentTimelineEntry[];
  isLoadingTimeline: boolean;
  timelineError: string | null;
  timelineHasMore: boolean;
  timelineCursor: string | null;
  isReconcilingIncidentId: string | null;
  reconcileResult: ReconcileIncidentResponse | null;
  reconcileError: string | null;
  isLoadingSnapshot: boolean;
  snapshotError: string | null;
  selectedNodeId: string | null;
  activeNav: NavSection;
  topologyView: "2d" | "3d";
  theme: CorbelTheme;
  palette: CorbelPalette;
  submittingApprovalId: string | null;
  actionError: string | null;
  triggeringScenario: string | null;
  staleCheckTimer: number | null;

  setActiveNav: (nav: NavSection) => void;
  setTopologyView: (mode: "2d" | "3d") => void;
  setTheme: (theme: CorbelTheme) => void;
  setPalette: (palette: CorbelPalette) => void;
  setSelectedNodeId: (nodeId: string | null) => void;
  setStaleThresholdMs: (ms: number) => void;
  clearActionError: () => void;
  clearReconcileState: () => void;

  fetchSnapshot: () => Promise<void>;
  fetchMetrics: () => Promise<void>;
  verifyAuditChain: () => Promise<void>;
  fetchIncidentTimeline: (incidentId: string, cursor?: string) => Promise<void>;
  selectIncident: (incidentId: string) => Promise<void>;
  triggerIncident: (scenario: string) => Promise<boolean>;
  reconcileIncident: (incidentId: string) => Promise<ReconcileIncidentResponse | null>;
  submitApprovalDecision: (
    approvalId: string,
    decision: "approve" | "reject",
    reason: string
  ) => Promise<boolean>;
  connectSSE: () => void;
  disconnectSSE: () => void;
  checkStaleness: () => void;
}

let activeEventSource: EventSource | null = null;
let reconnectTimer: number | null = null;
let rafHandle: number | null = null;
let pendingEventBatch: StreamEventEntry[] = [];
const seenEventIds = new Set<number>();
let incidentSelectSeq = 0;
let activeIncidentAbort: AbortController | null = null;

function generateRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `aegis-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function csrfHeaders(headers: Record<string, string> = {}): Record<string, string> {
  const match = document.cookie.match(/(?:^|; )aegis_csrf=([^;]+)/);
  const token = match ? decodeURIComponent(match[1]) : "";
  return token ? { ...headers, "X-CSRF-Token": token } : headers;
}

interface AegisFetchOptions extends RequestInit {
  timeoutMs?: number;
}

async function aegisFetch(url: string, options: AegisFetchOptions = {}): Promise<Response> {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, signal: externalSignal, headers: rawHeaders, ...rest } = options;
  const controller = new AbortController();
  let timedOut = false;

  const onExternalAbort = () => controller.abort(externalSignal?.reason);
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort(externalSignal.reason);
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  const timer = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  const mergedHeaders = new Headers(rawHeaders);
  if (!mergedHeaders.has("X-Request-ID")) {
    mergedHeaders.set("X-Request-ID", generateRequestId());
  }

  try {
    return await fetch(url, {
      ...rest,
      credentials: "same-origin",
      headers: mergedHeaders,
      signal: controller.signal,
    });
  } catch (err: unknown) {
    if (timedOut) {
      throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s`);
    }
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Request cancelled");
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }
}

async function extractErrorDetail(res: Response, fallback: string): Promise<string> {
  if (res.status === 401) {
    return "Authentication required (401). Please sign in again.";
  }
  if (res.status === 403) {
    const body = await res.json().catch(() => ({}));
    return body.detail || "Forbidden (403): Invalid CSRF token or insufficient permissions.";
  }
  const body = await res.json().catch(() => ({}));
  return body.detail || body.error || `${fallback} (HTTP ${res.status})`;
}

function readStoredTheme(): CorbelTheme {
  try {
    const v = window.localStorage.getItem("aegis_corbel_theme");
    return v === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

function readStoredPalette(): CorbelPalette {
  return "sage";
}

export const useAegisStore = create<AegisStore>((set, get) => ({
  authStatus: "loading",
  operator: null,
  authError: null,
  checkAuth: async () => {
    try {
      const res = await aegisFetch("/api/auth/me");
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
      const res = await aegisFetch("/api/auth/login", {
        method: "POST",
        timeoutMs: ACTION_TIMEOUT_MS,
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
      await aegisFetch("/api/auth/logout", {
        method: "POST",
        headers: csrfHeaders(),
      });
    } finally {
      get().disconnectSSE();
      if (activeIncidentAbort) {
        activeIncidentAbort.abort();
        activeIncidentAbort = null;
      }
      set({
        authStatus: "unauthenticated",
        operator: null,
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
        metrics: null,
        metricsError: null,
        auditVerification: null,
        auditError: null,
        lastAuditVerifiedAt: null,
        incidentTimeline: [],
        timelineError: null,
        timelineHasMore: false,
        timelineCursor: null,
        reconcileResult: null,
        reconcileError: null,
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
  metrics: null,
  isLoadingMetrics: false,
  metricsError: null,
  auditVerification: null,
  isVerifyingAudit: false,
  auditError: null,
  lastAuditVerifiedAt: null,
  incidentTimeline: [],
  isLoadingTimeline: false,
  timelineError: null,
  timelineHasMore: false,
  timelineCursor: null,
  isReconcilingIncidentId: null,
  reconcileResult: null,
  reconcileError: null,
  isLoadingSnapshot: false,
  snapshotError: null,
  selectedNodeId: null,
  activeNav: "overview",
  topologyView: "2d",
  theme: readStoredTheme(),
  palette: readStoredPalette(),
  submittingApprovalId: null,
  actionError: null,
  triggeringScenario: null,
  staleCheckTimer: null,

  setActiveNav: (nav) => set({ activeNav: nav }),
  setTopologyView: (mode) => set({ topologyView: mode }),
  setTheme: (theme) => {
    try {
      window.localStorage.setItem("aegis_corbel_theme", theme);
    } catch {
      /* ignore storage errors */
    }
    set({ theme });
  },
  setPalette: (_palette) => {
    set({ palette: "sage" });
  },
  setSelectedNodeId: (nodeId) => set({ selectedNodeId: nodeId }),
  setStaleThresholdMs: (ms) =>
    set((s) => ({ connection: { ...s.connection, staleThresholdMs: Math.max(3000, ms) } })),
  clearActionError: () => set({ actionError: null }),
  clearReconcileState: () => set({ reconcileResult: null, reconcileError: null }),

  fetchSnapshot: async () => {
    set({ isLoadingSnapshot: true, snapshotError: null });
    try {
      const [hRes, tRes, iRes, aRes, mRes, lRes, cRes, sRes, metRes] = await Promise.all([
        aegisFetch("/api/health"),
        aegisFetch("/api/topology"),
        aegisFetch("/api/incidents"),
        aegisFetch("/api/approvals"),
        aegisFetch("/api/memory"),
        aegisFetch("/api/ledger"),
        aegisFetch("/api/cost/summary"),
        aegisFetch("/api/security/status"),
        aegisFetch("/api/metrics").catch(() => null),
      ]);

      if ([hRes, tRes, iRes, aRes].some((r) => r.status === 401)) {
        set({ authStatus: "unauthenticated", operator: null, isLoadingSnapshot: false });
        return;
      }

      if (!hRes.ok || !tRes.ok || !iRes.ok || !aRes.ok) {
        const failed = [hRes, tRes, iRes, aRes].find((r) => !r.ok)!;
        throw new Error(await extractErrorDetail(failed, "Gateway returned non-OK status"));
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

      let metrics: OperationalMetricsResponse | null = null;
      let metricsError: string | null = null;
      if (metRes && metRes.ok) {
        metrics = (await metRes.json()) as OperationalMetricsResponse;
      } else if (metRes) {
        metricsError = await extractErrorDetail(metRes, "Failed to load operational metrics");
      } else {
        metricsError = "Operational metrics unavailable";
      }

      const nowIso = new Date().toISOString();
      const items = incData.items || [];
      const curSelected = get().selectedIncidentId;
      const activeItem =
        items.find((x) => x.id === curSelected) ||
        items.find((x) => x.status !== "standby") ||
        items[0] ||
        null;

      const snapSeq = incidentSelectSeq;
      let detail: IncidentDetail | null = get().selectedIncidentDetail;
      let timelineItems: IncidentTimelineEntry[] = get().incidentTimeline;
      let timelineError: string | null = null;
      let timelineHasMore = false;
      let timelineCursor: string | null = null;

      if (activeItem) {
        const [dRes, tlRes] = await Promise.all([
          aegisFetch(`/api/incidents/${encodeURIComponent(activeItem.id)}`),
          aegisFetch(`/api/incidents/${encodeURIComponent(activeItem.id)}/timeline`).catch(() => null),
        ]);
        if (dRes.ok) {
          detail = (await dRes.json()) as IncidentDetail;
        }
        if (tlRes && tlRes.ok) {
          const tlData = (await tlRes.json()) as IncidentTimelineResponse;
          timelineItems = [...(tlData.items || [])].sort((a, b) => a.seq - b.seq);
          timelineHasMore = Boolean(tlData.has_more);
          timelineCursor = tlData.next_cursor ?? null;
        } else if (tlRes && tlRes.status !== 404) {
          timelineError = await extractErrorDetail(tlRes, "Failed to load incident timeline");
        }
      } else {
        detail = null;
        timelineItems = [];
      }

      set((s) => {
        const canApplySelected = incidentSelectSeq === snapSeq;
        return {
          backendReachable: true,
          health,
          topology,
          incidents: items,
          ...(canApplySelected
            ? {
                selectedIncidentId: activeItem ? activeItem.id : null,
                selectedIncidentDetail: detail,
                incidentTimeline: timelineItems,
                timelineError,
                timelineHasMore,
                timelineCursor,
              }
            : {}),
          approvals: aprData.items || [],
          memoryEpisodes: memData.episodes || [],
          ledgerRecords: ledData.records || [],
          costSummary,
          securityStatus,
          metrics,
          metricsError,
          isLoadingSnapshot: false,
          snapshotError: null,
          connection: {
            ...s.connection,
            lastSnapshotAt: nowIso,
            status: activeEventSource && activeEventSource.readyState === EventSource.OPEN ? s.connection.status : "connecting",
          },
        };
      });
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Gateway unreachable";
      if (msg.includes("401") || msg.includes("non-OK status")) {
        const authRes = await aegisFetch("/api/auth/me").catch(() => null);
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

  fetchMetrics: async () => {
    set({ isLoadingMetrics: true, metricsError: null });
    try {
      const res = await aegisFetch("/api/metrics");
      if (res.status === 401) {
        set({ authStatus: "unauthenticated", operator: null, isLoadingMetrics: false });
        return;
      }
      if (!res.ok) {
        throw new Error(await extractErrorDetail(res, "Failed to load metrics"));
      }
      const metrics = (await res.json()) as OperationalMetricsResponse;
      set({ metrics, isLoadingMetrics: false, metricsError: null });
    } catch (e: unknown) {
      set({
        metrics: null,
        isLoadingMetrics: false,
        metricsError: e instanceof Error ? e.message : "Failed to load metrics",
      });
    }
  },

  verifyAuditChain: async () => {
    if (get().isVerifyingAudit) return;
    set({ isVerifyingAudit: true, auditError: null });
    try {
      const res = await aegisFetch("/api/audit/verify");
      if (res.status === 401) {
        set({
          authStatus: "unauthenticated",
          operator: null,
          isVerifyingAudit: false,
          auditVerification: null,
        });
        return;
      }
      if (!res.ok) {
        throw new Error(await extractErrorDetail(res, "Audit verification failed"));
      }
      const data = (await res.json()) as AuditVerifyResponse;
      const verifiedAt = new Date().toISOString();
      if (!data.valid) {
        set({
          auditVerification: { ...data, valid: false },
          isVerifyingAudit: false,
          auditError: data.error || "Audit chain integrity verification failed.",
          lastAuditVerifiedAt: verifiedAt,
        });
        return;
      }
      set({
        auditVerification: data,
        isVerifyingAudit: false,
        auditError: null,
        lastAuditVerifiedAt: verifiedAt,
      });
    } catch (e: unknown) {
      set({
        auditVerification: null,
        isVerifyingAudit: false,
        auditError: e instanceof Error ? e.message : "Audit verification request failed",
      });
    }
  },

  fetchIncidentTimeline: async (incidentId, cursor) => {
    set({ isLoadingTimeline: true, timelineError: null });
    try {
      const qs = cursor ? `?cursor=${encodeURIComponent(cursor)}` : "";
      const res = await aegisFetch(`/api/incidents/${encodeURIComponent(incidentId)}/timeline${qs}`);
      if (res.status === 401) {
        set({ authStatus: "unauthenticated", operator: null, isLoadingTimeline: false });
        return;
      }
      if (!res.ok) {
        throw new Error(await extractErrorDetail(res, "Failed to load incident timeline"));
      }
      const data = (await res.json()) as IncidentTimelineResponse;
      if (get().selectedIncidentId !== incidentId) {
        set({ isLoadingTimeline: false });
        return;
      }
      const incoming = [...(data.items || [])].sort((a, b) => a.seq - b.seq);
      set((s) => {
        if (!cursor) {
          return {
            incidentTimeline: incoming,
            isLoadingTimeline: false,
            timelineError: null,
            timelineHasMore: Boolean(data.has_more),
            timelineCursor: data.next_cursor ?? null,
          };
        }
        const byId = new Map<string, IncidentTimelineEntry>();
        for (const item of s.incidentTimeline) byId.set(item.event_id, item);
        for (const item of incoming) byId.set(item.event_id, item);
        const merged = Array.from(byId.values()).sort((a, b) => a.seq - b.seq);
        return {
          incidentTimeline: merged,
          isLoadingTimeline: false,
          timelineError: null,
          timelineHasMore: Boolean(data.has_more),
          timelineCursor: data.next_cursor ?? null,
        };
      });
    } catch (e: unknown) {
      set({
        isLoadingTimeline: false,
        timelineError: e instanceof Error ? e.message : "Failed to load incident timeline",
      });
    }
  },

  selectIncident: async (incidentId) => {
    const reqSeq = ++incidentSelectSeq;
    if (activeIncidentAbort) {
      activeIncidentAbort.abort();
    }
    const controller = new AbortController();
    activeIncidentAbort = controller;

    set({
      selectedIncidentId: incidentId,
      isLoadingTimeline: true,
      timelineError: null,
      reconcileResult: null,
      reconcileError: null,
    });

    try {
      const [detailRes, timelineRes] = await Promise.all([
        aegisFetch(`/api/incidents/${encodeURIComponent(incidentId)}`, { signal: controller.signal }),
        aegisFetch(`/api/incidents/${encodeURIComponent(incidentId)}/timeline`, { signal: controller.signal }).catch(
          () => null,
        ),
      ]);

      if (reqSeq !== incidentSelectSeq || get().selectedIncidentId !== incidentId) {
        return;
      }

      if (detailRes.status === 401 || timelineRes?.status === 401) {
        set({ authStatus: "unauthenticated", operator: null, isLoadingTimeline: false });
        return;
      }

      const detail = detailRes.ok ? ((await detailRes.json()) as IncidentDetail) : null;

      let timelineItems: IncidentTimelineEntry[] = [];
      let timelineError: string | null = null;
      let timelineHasMore = false;
      let timelineCursor: string | null = null;
      if (timelineRes && timelineRes.ok) {
        const tlData = (await timelineRes.json()) as IncidentTimelineResponse;
        timelineItems = [...(tlData.items || [])].sort((a, b) => a.seq - b.seq);
        timelineHasMore = Boolean(tlData.has_more);
        timelineCursor = tlData.next_cursor ?? null;
      } else if (timelineRes && timelineRes.status !== 404) {
        timelineError = await extractErrorDetail(timelineRes, "Failed to load incident timeline");
      }

      if (reqSeq !== incidentSelectSeq || get().selectedIncidentId !== incidentId) {
        return;
      }

      set({
        selectedIncidentDetail: detail,
        incidentTimeline: timelineItems,
        isLoadingTimeline: false,
        timelineError:
          timelineError ??
          (!detailRes.ok ? await extractErrorDetail(detailRes, "Failed to load incident details") : null),
        timelineHasMore,
        timelineCursor,
      });
    } catch (e: unknown) {
      if (reqSeq !== incidentSelectSeq) return;
      const msg = e instanceof Error ? e.message : "Failed to load incident";
      if (msg !== "Request cancelled") {
        set({ isLoadingTimeline: false, timelineError: msg });
      }
    }
  },

  triggerIncident: async (scenario) => {
    set({ triggeringScenario: scenario, actionError: null });
    try {
      const res = await aegisFetch("/api/incidents/trigger", {
        method: "POST",
        timeoutMs: ACTION_TIMEOUT_MS,
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ scenario }),
      });
      if (res.status === 401) {
        set({ authStatus: "unauthenticated", operator: null });
        return false;
      }
      if (!res.ok) {
        throw new Error(await extractErrorDetail(res, "Trigger failed"));
      }
      const detail = (await res.json()) as IncidentDetail;
      set({ selectedIncidentId: detail.id, selectedIncidentDetail: detail });
      await get().fetchSnapshot();
      return true;
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Failed to trigger incident";
      set({ actionError: msg });
      return false;
    } finally {
      set({ triggeringScenario: null });
    }
  },

  reconcileIncident: async (incidentId) => {
    if (get().isReconcilingIncidentId === incidentId) return null;
    set({ isReconcilingIncidentId: incidentId, reconcileError: null, reconcileResult: null });
    try {
      const res = await aegisFetch(`/api/incidents/${encodeURIComponent(incidentId)}/reconcile`, {
        method: "POST",
        timeoutMs: RECONCILE_TIMEOUT_MS,
        headers: csrfHeaders({ "Content-Type": "application/json" }),
      });
      if (res.status === 401) {
        set({
          authStatus: "unauthenticated",
          operator: null,
          isReconcilingIncidentId: null,
          reconcileError: "Authentication required (401). Please sign in again.",
        });
        return null;
      }
      if (!res.ok) {
        throw new Error(await extractErrorDetail(res, "Reconciliation failed"));
      }
      const result = (await res.json()) as ReconcileIncidentResponse;
      set((s) => ({
        reconcileResult: result,
        reconcileError: null,
        selectedIncidentDetail:
          s.selectedIncidentId === incidentId && result.incident ? result.incident : s.selectedIncidentDetail,
      }));
      await Promise.all([get().fetchIncidentTimeline(incidentId), get().fetchSnapshot()]);
      return result;
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Incident reconciliation failed";
      set({ reconcileError: msg, reconcileResult: null });
      return null;
    } finally {
      set({ isReconcilingIncidentId: null });
    }
  },

  submitApprovalDecision: async (approvalId, decision, reason) => {
    set({ submittingApprovalId: approvalId, actionError: null });
    try {
      const res = await aegisFetch(`/api/approvals/${encodeURIComponent(approvalId)}/decision`, {
        method: "POST",
        timeoutMs: ACTION_TIMEOUT_MS,
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ decision, reason }),
      });
      if (res.status === 401) {
        set({ authStatus: "unauthenticated", operator: null });
        return false;
      }
      if (!res.ok) {
        throw new Error(await extractErrorDetail(res, "Decision rejected"));
      }
      await res.json().catch(() => ({}));
      // Update strictly from confirmed backend response (never optimistic)
      await get().fetchSnapshot();
      return true;
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Approval submission failed";
      set({ actionError: msg });
      await get().fetchSnapshot();
      return false;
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

