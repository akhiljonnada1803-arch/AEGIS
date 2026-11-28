export type ConnectionStatus = "connecting" | "live" | "stale" | "disconnected";

export interface ConnectionState {
  status: ConnectionStatus;
  lastEventAt: string | null;
  lastSnapshotAt: string | null;
  lastEventId: number | null;
  staleThresholdMs: number;
}

export type ServiceStatus = "healthy" | "degraded" | "critical" | "unknown" | "unavailable";

export interface HealthResponse {
  gateway: string;
  execution_mode: "simulated" | "production" | string;
  dependencies: Record<string, string>;
  timestamp: string;
}

export interface TopologyNode {
  id: string;
  name: string;
  type: string;
  layer: string;
  status: ServiceStatus;
  source: string;
  updated_at: string;
  metadata: Record<string, unknown>;
}

export interface TopologyEdge {
  source: string;
  target: string;
}

export interface TopologyResponse {
  nodes: TopologyNode[];
  edges: TopologyEdge[];
  updated_at: string;
}

export interface IncidentSummary {
  id: string;
  scenario: string;
  source: "scenario" | "live" | string;
  severity: "critical" | "degraded" | "healthy" | "unknown" | string;
  status: string;
  raw_status?: string;
  phase: string;
  affected_services: string[];
  created_at: string;
  updated_at: string;
}

export interface EvidenceRecord {
  source: string;
  timestamp: string | null;
  description: string;
  corroborating: boolean;
  provenance: string;
}

export interface HypothesisRecord {
  id: string;
  label: string;
  confidence: number;
  summary: string;
  supporting_evidence: string[];
  contradicting_evidence: string[];
  eliminated: boolean;
  elimination_reason: string | null;
  recommended_action: string;
  provenance: string;
}

export interface ProposalRecord {
  proposal_id: string;
  action: string;
  target: string;
  change_id: string | null;
  risk: string;
  description: string;
  blast_radius: string;
  rollback_plan: string[];
  execution_mode: string;
}

export interface IncidentDetail {
  id: string;
  scenario: string | null;
  source: string;
  severity: string;
  status: string;
  raw_status?: string;
  phase: string;
  execution_mode: string;
  metadata: {
    alert_name: string;
    service: string;
    metric: string;
    value: number;
    threshold: number;
    description: string;
    triggered_at: string;
  };
  investigation?: {
    logs_ok: boolean;
    metrics_ok: boolean;
    deploys_ok: boolean;
    missing_evidence: string[];
    errors: string[];
  };
  evidence: EvidenceRecord[];
  hypotheses: HypothesisRecord[];
  proposal: ProposalRecord | null;
  validation: {
    status: string;
    warnings: string[];
    failed_checks: string[];
  } | null;
  approval: {
    approval_id: string | null;
    decision: string;
    approver: string | null;
    reason: string | null;
  } | null;
  execution: {
    operation_id: string;
    action: string;
    target: string;
    change_id: string | null;
    status: string;
    executed_at: string;
    execution_mode: string;
    error: string | null;
  } | null;
  verification: {
    verdict: string;
    metric_checked: string;
    post_fix_value: number;
    threshold: number;
    details: string;
    timestamp: string;
  } | null;
  historical_references: Record<string, unknown>[];
  timeline?: { timestamp: string; status: string; actor: string; description: string }[];
  telemetry?: { time: string; value: number }[];
  logs?: string[];
  report_text?: string;
  updated_at: string;
}

export interface ApprovalRecord {
  approval_id: string;
  incident_id: string;
  proposal_id: string;
  action: string;
  target: string;
  change_id?: string | null;
  risk: string;
  blast_radius: string[];
  status: "pending" | "approved" | "rejected" | string;
  execution_mode: string;
  created_at: string;
  decided_by?: string;
  decision_reason?: string;
  decided_at?: string;
  evidence_summary?: string[];
}

export interface StreamEventEntry {
  id: number;
  event: string;
  timestamp: string;
  incident_id?: string;
  severity?: string;
  source: string;
  data: Record<string, unknown>;
}

export interface MemoryEpisode {
  incident_id: string;
  service: string;
  signature?: string;
  top_cause?: string;
  fix_applied?: string;
  approver_edit?: string;
  outcome?: string;
  timestamp?: string;
}

export interface CostSummaryResponse {
  total_cost_usd: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_llm_calls: number;
  total_tool_calls: number;
  by_model: Record<string, number>;
}

export interface SecurityStatusResponse {
  encryption_algorithm: string;
  encryption_key_configured: boolean;
  approval_signing_configured: boolean;
  key_separation_valid: boolean;
  privacy_gateway: string;
  transport_mode: string;
  enforce_validation: boolean;
  timestamp: string;
}

export type NavSection =
  | "landing"
  | "overview"
  | "incidents"
  | "infrastructure"
  | "investigation"
  | "approvals"
  | "timeline"
  | "history"
  | "health"
  | "settings";

