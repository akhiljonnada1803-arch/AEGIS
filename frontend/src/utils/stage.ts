import type { TopologyNode } from "../types/aegis";

const norm = (v: unknown) => String(v ?? "").toLowerCase().replace(/[^a-z0-9]/g, "");

const ACTIVE_PHASES = new Set([
  "alert_ingestion",
  "initialization",
  "evidence_collection",
  "evidence_fusion",
  "root_cause_analysis",
  "remediation_planning",
  "retrying",
  "sandbox_validation",
]);

export function getStageColor(status?: string, phase?: string): string {
  const s = (status ?? "").toLowerCase();
  const p = (phase ?? "").toLowerCase();

  if (s === "resolved" || p === "recovered" || p === "closed") return "#10b981";
  if (s === "escalated" || s === "rejected" || s === "failed") return "#ef4444";
  if (s === "awaiting_approval" || p === "human_approval") return "#f59e0b";
  if (
    s === "executing" ||
    s === "verifying" ||
    p === "remediation_execution" ||
    p === "post_fix_verification" ||
    p === "approved"
  ) {
    return "#38bdf8";
  }
  if (ACTIVE_PHASES.has(p)) return "#60a5fa";
  // any other non-idle status counts as "in progress"
  if (s && !["standby", "idle", "ready", "unknown"].includes(s)) return "#60a5fa";
  return "#64748b";
}

export function resolveAffectedNodeId(detail: any, nodes: TopologyNode[]): string | undefined {
  const m = detail?.metadata ?? {};
  const candidates = [m.service, m.service_name, m.affected_service, m.node_id, m.component, detail?.service]
    .filter(Boolean)
    .map(norm);
  if (!candidates.length) return undefined;

  const exact = nodes.find((n) => candidates.includes(norm(n.id)) || candidates.includes(norm(n.name)));
  if (exact) return exact.id;

  // loose match: "payment" vs "payment-service"
  return nodes.find((n) => candidates.some((c) => norm(n.id).includes(c) || c.includes(norm(n.id))))?.id;
}

