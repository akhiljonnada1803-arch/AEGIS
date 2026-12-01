# AEGIS 2.0 — Agent-First, Evidence-Driven Architecture

AEGIS operates as an **Agent-First, Evidence-Driven Incident Response Platform** with zero dependency on trained ML models in production.

---

## 1. Core Production Architecture & Responsibilities

| Stage | Component(s) | Behavior |
|---|---|---|
| **1. Alert Ingestion & Triggering** | `gateway/app.py` (`/api/incidents`, `/api/incidents/trigger`) | Validates incoming alerts/scenarios, initializes durable SQLite incident state, emits SSE events. |
| **2. Parallel Evidence Collection** | `agents/investigation_coordinator.py`, `evidence_mcp_server.py` (`search_logs`, `query_metrics`, `get_deploy_history`), `agents/log_analyst.py`, `agents/metrics_analyst.py`, `agents/deploy_analyst.py` | Fan-out/fan-in bounded-timeout collection across logs, CSV telemetry, and deployment audit records with `PrivacyGateway` PII/secret scrubbing. |
| **3. Deterministic Detection & Correlation** | `agents/metrics_analyst.py` (`THRESHOLDS`), `agents/sandbox_runner.py` (`run_onset_check`), `agents/evidence_fusion.py`, `memory/memory_store.py` | Deterministic threshold checks, temporal causality onset verification, token-overlap historical similarity, and confidence-bounded template ranking (`KNOWN_HYPOTHESIS_TEMPLATES`). |
| **4a. Deterministic Local Orchestration** | `agents/orchestrator.py` (`IncidentOrchestrator`) | Executes the deterministic local incident-processing pipeline and state-machine stages (parallel analyst coordination, evidence fusion, remediation planning, approval checkpoint, execution, and bounded retry/escalation); does not perform LLM reasoning itself. |
| **4b. TrueForge / LLM Agent Turns** | `gateway/services/trueforge_adapter.py` (`TrueForgeAdapter`), `config/trueforge/agent_manifest.json` | Manages TrueForge/LLM integration and model-backed agent turns: gathers corroborating evidence via read-only MCP tools, ranks plausible root causes, explains reasoning, and proposes remediations with fail-closed escalation on insufficient/ambiguous evidence. |
| **5. Sandbox Validation Guardrail** | `incident_intel_server.py` (`validate_proposal`), `validations.jsonl` | Executes deterministic pattern and temporal causality checks; writes SHA-256 bound validation provenance before execution is permitted. |
| **6. Human-in-the-Loop Approval Gate** | `gateway/app.py` (`/api/approvals/*`), `state.py` (`issue_approval_token`), `frontend/src/components/ApprovalQueue.tsx` | Authenticated operator session + `X-CSRF-Token` required. Mints time-limited HMAC-SHA256 approval tokens bound to exact `(incident_id, proposal_id, action, target, change_id)`. |
| **7. Controlled Remediation Execution** | `apply_fix_server.py` (`apply_fix`), `storage/approval_store.py` | Fail-closed when `ENFORCE_VALIDATION=1` / `ENFORCE_APPROVAL=1`: checks prior SHA-256 validation within 600s, verifies HMAC approval signature, atomically consumes `approval_id` once in `SQLiteApprovalStore`, and persists encrypted JSONL records (`applied_fixes.jsonl`). |
| **8. Recovery Verification & Reconciliation** | `incident_intel_server.py` (`verify_fix`), `agents/verifier.py`, `gateway/app.py` (`/api/incidents/{id}/reconcile`) | Independently checks post-remediation health/verdict before closing an incident; bounded retry on partial recovery; operator reconciliation when interrupted. |
| **9. Durability, Audit & Security** | `storage/gateway_store.py`, `storage/encrypted_records.py`, `security/operator_auth.py`, `security/privacy_gateway.py`, `security/key_manager.py` | Hash-chained SQLite `audit_chain` (`/api/audit/verify`), durable `incident_timeline`, PBKDF2/salted operator auth, login throttling, origin/CORS/CSRF controls, AES-GCM ledger encryption, key separation, and cost/budget tracking. |

---

## 2. Live Log & Telemetry Ingestion Status

- **Implemented Today:**
  - Read-only MCP evidence tools (`evidence_mcp_server.py`) parsing structured incident logs (`app.log`), time-series metrics (`metrics.csv`), and change events (`deploys.json`), plus `PrivacyGateway` secret/PII redaction and FastAPI SSE/timeline durability (`gateway/app.py`, `storage/gateway_store.py`).
- **Planned (Not Yet Implemented):**
  - External log-shipper collectors (e.g., Render log streams or Fluent Bit HTTP push webhooks into dedicated FastAPI `/api/ingest/logs` endpoints) are planned extensions and are **not** claimed as active production integrations today.

---

## 3. Non-Bypassable Agent & Approval Boundaries
- Neither deterministic rules nor LLM agent reasoning may execute remediation without an operator-approved, cryptographically bound token verified and single-use consumed by `apply_fix_server.py`.
- Ambiguous, contradictory, or missing evidence deterministically escalates to human operators rather than guessing.
