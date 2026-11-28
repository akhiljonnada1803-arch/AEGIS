# AEGIS — Detailed System Design

## 1. Request Lifecycle (Frontend -> Gateway -> Execution -> UI)

Tracing a concrete user action: **Approving a Pending Remediation** from the React Command Center.

1. **User Interaction:** Operator clicks `Approve` on a pending card in `ApprovalQueue` (`frontend/src/components/ApprovalQueue.tsx`). An accessible modal dialog (`role="dialog"`, `aria-modal="true"`) opens with focus trapped inside, displaying Incident ID, Proposed Remediation, Target Service, Risk, Blast Radius, and Operator Rationale.
2. **Frontend State Update:** Operator clicks `Confirm Approval`. `ApprovalQueue` invokes `useAegisStore.getState().submitApprovalDecision(approvalId, "approve", rationale)`, which sets `submittingApprovalId = approvalId` (disabling modal buttons/dismissal) and sends `POST /api/approvals/{approval_id}/decision` with `X-Operator-Id`.
3. **Gateway Processing:** FastAPI (`gateway/app.py:api_approval_decision`) validates the non-empty operator identity (`401` if missing) and delegates to `GatewayController.decide_approval()`.
4. **Concurrency & Conflict Check:** Under `self._lock`, `GatewayController` verifies the approval exists (`404`), is still `"pending"` (`409` if already decided), that the incident is in `IncidentStatus.AWAITING_HUMAN_APPROVAL`, and that `proposal_id` matches `st.proposed_remediation.action_id`. It marks `apr["status"] = "approved"`, stores `(ApprovalDecision.APPROVED, approver, reason, None)` in `gate["decision"]`, and signals `gate["decision_event"].set()`.
5. **Orchestrator Resume & Execution:** The blocked `GatewayOrch-{incident_id}` worker thread wakes up inside `IncidentOrchestrator._handle_approval_loop()`, mints a short-lived HMAC-SHA256 token via `issue_approval_token()`, transitions to `SIMULATED_EXECUTION`, and invokes `execute_approved_remediation()` -> `apply_fix_server.apply_fix()`.
6. **Database & Ledger Persistence:** Under `ENFORCE_VALIDATION=1` / `ENFORCE_APPROVAL=1`, `apply_fix` verifies the SHA-256 validation record in `validations.jsonl`, verifies the HMAC token signature/expiry/binding, atomically inserts `(approval_id, proposal_id)` into `consumed_approvals.db` via `SQLiteApprovalStore.consume_approval()`, and appends the simulated fix record to `applied_fixes.jsonl`.
7. **Verification & Response:** `IncidentOrchestrator` runs `verify_remediation()`, writes `report.md`, updates `memory/memory.json`, transitions to `CLOSED`, and sets `done_event`. `decide_approval()` emits SSE events (`approval.updated`, `remediation.started`, `remediation.completed`) and returns `{"approval": apr, "incident": detail}`.
8. **UI Update:** `useAegisStore` clears `submittingApprovalId`, updates `selectedIncidentDetail`, calls `fetchSnapshot()`, and `ApprovalQueue` closes the modal and fires a toast notification.

---

## 2. Complete Incident Lifecycle

| Stage | Status Enum (`state.py`) | Implementation Details | Status |
| --- | --- | --- | --- |
| 1. Ingestion | `ALERT_RECEIVED` -> `INITIALIZE_INCIDENT` | Loads `data/incidents/<scenario>/alert.json`; queries `MemoryStore.find_similar()` | **Fully implemented** |
| 2. Evidence Collection | `PARALLEL_INVESTIGATION` | `ThreadPoolExecutor` runs `log_analyst`, `metrics_analyst`, `deploy_analyst` concurrently with per-agent timeouts | **Fully implemented** |
| 3. Evidence Normalization | `EVIDENCE_FUSION` | Normalizes analyst outputs into typed `EvidenceItem` records with timestamps & corroboration flags | **Fully implemented** |
| 4. Evidence Fusion & Ranking | `EVIDENCE_FUSION` -> `ROOT_CAUSE_ANALYSIS` | `fuse_and_rank_evidence()` evaluates `KNOWN_HYPOTHESIS_TEMPLATES`, checks `ONSET_WINDOW_SECONDS` (300s), escalates if `insufficient_evidence` | **Fully implemented (deterministic)** |
| 5. Remediation Planning | `REMEDIATION_PLANNING` | `plan_remediation()` maps leading cause to an allowed action/target & rollback plan | **Fully implemented** |
| 6. Sandbox Validation | `SANDBOX_VALIDATION` | `validate_remediation_proposal()` checks temporal causality & writes SHA-256-bound record to `validations.jsonl` | **Fully implemented** |
| 7. Human Approval | `AWAITING_HUMAN_APPROVAL` | Pauses orchestrator via `approval_cb` (`threading.Event`) until operator decides via Gateway or CLI | **Fully implemented** |
| 8. Authorization Verification | `APPROVED` | `issue_approval_token()` + `verify_approval_token()` (HMAC-SHA256) + `SQLiteApprovalStore` single-use check | **Fully implemented** |
| 9. Remediation Execution | `SIMULATED_EXECUTION` | `apply_fix_server.apply_fix()` validates allowlists, validation, HMAC token, and appends to `applied_fixes.jsonl` | **Simulated (by design)** |
| 10. Outcome Verification | `VERIFICATION` -> `RECOVERED` / `NOT_RECOVERED` | `verify_remediation()` checks post-fix scenario data or `force_verification_verdict`; supports bounded retry (`max_retries=1`) | **Fully implemented (scenario/simulated)** |
| 11. Closure & History | `FINAL_REPORT` -> `CLOSED` (or `ESCALATED`) | Writes `report.md` (or `escalation_summary.md`) and persists deduplicated signature to `memory/memory.json` | **Fully implemented** |

---

## 3. Agent Architecture

All active agents in `agents/` are **deterministic Python modules** (no direct LLM API calls inside `IncidentOrchestrator`).

| Agent | Input | Output | Responsibilities & Failure Handling |
| --- | --- | --- | --- |
| `InvestigationCoordinator` | `incident_dir`, `AlertDetails`, `timeout_per_agent_s` | `Dict[str, AnalystExecutionResult]` | Runs 3 analysts in `ThreadPoolExecutor`; isolates exceptions/timeouts per analyst and marks partial degradation |
| `log_analyst` | `app.log`, `mcp_client`, `incident_id` | Log findings (`top_error`, timestamps, error counts) | Parses logs (via MCP `search_logs` if enabled, or local file); returns `success=False` on error |
| `metrics_analyst` | `metrics.csv`, `inject_metrics_timeout`, `mcp_client` | Metrics findings (onset timestamp, peak/baseline) | Parses CSV metrics; supports simulated timeout injection for fault-tolerance testing |
| `deploy_analyst` | `deploys.json`, `triggered_at`, window, `service` | `suspect_changes` list | Filters deploys/config changes within investigation window matching target service |
| `evidence_fusion` | `incident_type`, `alert`, analyst findings | `(all_evidence, hypotheses, leading_cause, decision, missing)` | Scores `KNOWN_HYPOTHESIS_TEMPLATES` + temporal onset check (`run_onset_check`); returns `insufficient_evidence` on missing critical signals |
| `remediation_planner` | `root_cause`, `target_service`, `suspect_changes`, `attempt_number` | `RemediationProposal` | Selects action (`revert_config`, `rollback_deploy`, `restart_service`, `scale_down`), excludes prior failed actions on retry |
| `sandbox_runner` | Proposal fields, error onset, suspect change time | `SandboxResult` + `validations.jsonl` entry | Verifies temporal causality and logs SHA-256 bound validation record |
| `remediation_executor` | `IncidentState`, `RemediationProposal`, `mcp_client` | `(bool, RemediationExecutionRecord)` | Enforces `APPROVED` state, non-expired/non-replayed approval, invokes `apply_fix` |
| `verifier` | `RemediationProposal`, `incident_dir`, `force_verdict` | `VerificationResult` (`RECOVERED` / `NOT_RECOVERED`) | Independent post-fix check before allowing `CLOSED` |
| `report_writer` | `IncidentState` | Markdown (`report.md` / `escalation_summary.md`) | Formats incident summary, timeline, root cause, action, and follow-ups |

---

## 4. Data Flow Sequence Diagrams

### A. Incident Investigation Flow

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator (React SPA)
  participant GW as FastAPI Gateway (gateway/app.py)
  participant Orch as IncidentOrchestrator (Worker Thread)
  participant Coord as InvestigationCoordinator
  participant Fusion as EvidenceFusion + SandboxRunner
  participant Bus as EventBus (SSE)

  Op->>GW: POST /api/incidents/trigger {scenario}
  GW->>GW: Load alert.json, create threading.Event gate
  GW->>Bus: Publish incident.created
  GW->>Orch: Start daemon thread GatewayOrch-<id>
  Orch->>Coord: run_parallel_investigation()
  par Concurrent Analysts
    Coord->>Coord: log_analyst
    Coord->>Coord: metrics_analyst
    Coord->>Coord: deploy_analyst
  end
  Coord-->>Orch: AnalystExecutionResults
  Orch->>Fusion: fuse_and_rank_evidence()
  Fusion-->>Orch: Hypotheses + Leading Cause
  Orch->>Fusion: validate_remediation_proposal() -> validations.jsonl
  Orch->>GW: approval_cb(proposal, state)
  GW->>Bus: Publish evidence.collected, analysis.completed, remediation.proposed, approval.requested
  GW-->>Op: 200 OK (IncidentDetail in awaiting_approval)
```

### B. Human Approval & Simulated Remediation Flow

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator (ApprovalQueue Modal)
  participant GW as GatewayController
  participant Orch as IncidentOrchestrator
  participant Token as state.py (HMAC-SHA256)
  participant Fix as apply_fix_server.py
  participant DB as consumed_approvals.db

  Op->>GW: POST /api/approvals/{id}/decision {decision: "approve"} + X-Operator-Id
  GW->>GW: Lock & verify pending + matching proposal_id (else 409)
  GW->>Orch: Signal decision_event
  Orch->>Token: issue_approval_token(incident_id, proposal_id, action, target, change_id)
  Orch->>Fix: apply_fix(..., approval_token)
  Fix->>Fix: Check ALLOWED_ACTIONS, ALLOWED_TARGETS, validations.jsonl SHA-256
  Fix->>Token: verify_approval_token(...)
  Fix->>DB: BEGIN IMMEDIATE -> INSERT consumed_approvals
  DB-->>Fix: Committed (single-use)
  Fix->>Fix: Append to applied_fixes.jsonl (mode: SIMULATION)
  Fix-->>Orch: {status: "simulated_applied"}
  Orch->>Orch: verify_remediation() -> report.md -> memory.json -> CLOSED
  Orch-->>GW: Signal done_event
  GW-->>Op: 200 OK {approval, incident}
```

### C. Real-Time Frontend Updates (SSE)

```mermaid
sequenceDiagram
  autonumber
  participant SPA as useAegisStore (EventSource)
  participant SSE as GET /api/events
  participant Bus as EventBus

  SPA->>SSE: Connect (optional Last-Event-ID)
  SSE->>Bus: subscribe() + replay_since(last_event_id)
  alt Gap detected (> 500 events)
    SSE-->>SPA: event: snapshot.required
    SPA->>SPA: fetchSnapshot()
  else Replay available
    SSE-->>SPA: Replay missed BusEvents
  end
  loop Every <= 5s
    alt New event published
      Bus-->>SSE: queue.get() -> BusEvent
      SSE-->>SPA: event: <category>, id: <int>, data: <json>
    else Idle 5s timeout
      SSE-->>SPA: event: system.health (heartbeat: true)
    end
  end
```

---

## 5. Evidence and Confidence

- **Directly verified from source code:** All sequence steps, thread synchronization primitives (`ready_ev`, `dec_ev`, `done_ev`), and SSE replay/heartbeat behavior were verified directly in `gateway/app.py`, `gateway/event_bus.py`, `agents/orchestrator.py`, `apply_fix_server.py`, and `frontend/src/store/useAegisStore.ts`.
- **Verified through tests:** End-to-end approval, 409 conflict, validation SHA-256 binding, and SSE replay behaviors are covered by `tests/test_gateway_api.py`, `tests/test_validation_enforcement.py`, and `tests/test_adversarial_security.py`.
