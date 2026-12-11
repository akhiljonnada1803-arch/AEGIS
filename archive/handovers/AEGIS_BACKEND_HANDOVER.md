# AEGIS 2.0 — Backend Handover Guide

**Repository:** `akhiljonnada1803-arch/AEGIS`  
**Branch:** `feat/trueforge-approval-bridge`  
**Phase 5 Acceptance Verdict:** **ACCEPTED WITH LIMITATIONS**  
**Primary Existing References:** [README.md](../README.md) · [AEGIS_API_REFERENCE.md](../AEGIS_API_REFERENCE.md) · [.env.example](../.env.example) · [BACKUP_AND_RECOVERY_RUNBOOK.md](BACKUP_AND_RECOVERY_RUNBOOK.md) · [OPERATOR_AUTHENTICATION.md](OPERATOR_AUTHENTICATION.md)

---

## A. Project Overview
AEGIS 2.0 is an autonomous incident-response and operations command-center platform. It ingests incident alerts, gathers telemetry/logs/deploy history, ranks candidate root causes, validates remediation proposals against deterministic guardrails, gates destructive remediation behind human operator approval, executes authorized fixes, and verifies recovery.

- **Current Status:** Phases 1–4 (Observability, Backup & Recovery, API/Integration Documentation, and Operational Resilience) are implemented and verified (`234 passed, 1 skipped, 14 subtests passed` on Windows pytest on `2026-11-29`).
- **Implemented vs. Simulated / Unverified:**
  - **Implemented:** FastAPI Gateway auth/CSRF/SSE, SQLite WAL persistence (`v4` schema with `incident_timeline` and `audit_chain`), atomic business+audit transactions, bounded process-local metrics, Bearer-authenticated MCP network transports, HMAC single-use approval tokens, cross-process JSONL locking (`msvcrt`/`fcntl`), and online SQLite + AES-256-GCM JSONL backup/restore.
  - **Simulated:** `apply_fix` appends to `applied_fixes.jsonl` and `verify_fix` reads scripted scenario outcomes in `data/incidents/*/outcomes.json`.
  - **Unverified in this environment:** Linux POSIX `0700`/`0600` & `fcntl.flock` runtime tests (`NOT TESTED` on Windows) and live Gemini/TrueForge `:8790` end-to-end turns (verified via mocked/deterministic tests only).

---

## B. Architecture
```mermaid
flowchart LR
    UI["React/Vite Frontend (:5173 dev / static dist)"] -->|"/api/* + Session Cookie + X-CSRF-Token"| GW["FastAPI Gateway (:8088)"]
    GW -->|"HTTP + X-Request-ID"| TF["TrueForge Runtime (:8790)"]
    GW -->|"SSE + Bearer ACTIONS_MCP_TOKEN + HMAC token"| ACT["Actions MCP (:8792)"]
    TF -->|"SSE + Bearer EVIDENCE_MCP_TOKEN"| EVID["Evidence MCP (:8791)"]
    TF -->|"SSE + Bearer INTEL_MCP_TOKEN"| INTEL["Intel MCP (:8793)"]
    TF -.->|"Pauses on tool.approval_required"| ACT
    GW -->|"SQLite WAL (v4)"| DB["data/gateway_state.db"]
    GW -->|"SQLite Auth"| AUTH["data/auth/operator_auth.sqlite3"]
    ACT -->|"SQLite Replay + JSONL"| LEDGER["consumed_approvals.db + applied_fixes.jsonl"]
```

- **Boundaries:** Only the FastAPI Gateway (`gateway/app.py`) talks to the frontend; the frontend never connects directly to MCP ports (`8791`, `8792`, `8793`). Python remains the primary backend (`gateway/`, `agents/`, `storage/`, `security/`, and the three `*_server.py` MCP servers).

---

## C. Incident Lifecycle
1. **Alert / Incident Intake:** `POST /api/incidents/trigger` loads `data/incidents/<scenario>/alert.json`, persists `incident.created` and `investigation.started` to `incident_timeline`.
2. **Evidence Gathering:** `IncidentOrchestrator` (`stdio` mode) or TrueForge `incident-orchestrator` (`trueforge` mode) calls `search_logs`, `query_metrics`, and `get_deploy_history` on Evidence MCP (`:8791`).
3. **Root-Cause Analysis:** Calls `recall_similar_incidents`, `get_runbook`, and `rank_root_causes` on Intel MCP (`:8793`).
4. **Remediation Proposal & Validation:** Calls `validate_proposal` on Intel MCP (`:8793`) before proposing `apply_fix` (`ENFORCE_VALIDATION=1`).
5. **Human Approval:** Lifecycle pauses at `AWAITING_HUMAN_APPROVAL`; operator decides via `POST /api/approvals/{approval_id}/decision`.
6. **Authorized Remediation:** Gateway mints single-use HMAC `approval_token` and invokes `apply_fix` on Actions MCP (`:8792`, simulated ledger append).
7. **Verification:** `verify_fix` on Intel MCP (`:8793`) checks simulated post-fix outcome.
8. **Resolution or Escalation:** `VERIFIED_RECOVERED` closes incident (`CLOSED`); `VERIFIED_FAILED` / `INCONCLUSIVE` / `ERROR` marks `NOT_RECOVERED` or `ESCALATED` (`reconciliation_required=True`).

---

## D. TrueForge Approval Bridge
In `AEGIS_EXECUTION_MODE=trueforge`:
1. TrueForge pauses on `apply_fix` (`tool.approval_required`).
2. Gateway maps the paused tool call to a durable pending approval in SQLite.
3. Operator approves via `POST /api/approvals/{approval_id}/decision`.
4. Gateway mints a single-use HMAC-SHA256 `approval_token` (`state.issue_approval_token`).
5. Gateway calls `apply_fix` **directly** on Actions MCP (`:8792`) with `Bearer <ACTIONS_MCP_TOKEN>` + `X-Request-ID`.
6. Gateway closes the original paused TrueForge tool call via `user.tool_approval` (`allow=False`, with an explanatory reason).
7. Gateway launches a **follow-up verification turn** (`run_verification_followup_turn`) so TrueForge invokes `verify_fix` on Intel MCP (`:8793`).

> **Important:** This is a **deliberate workaround**, **not** native continuation of the original paused TrueForge tool call, because TrueForge's `user.tool_approval` event cannot inject Gateway-minted HMAC approval tokens into MCP tool arguments.

---

## E. Service and Port Reference

| Service | Port | Responsibility | Authentication | Startup Entry Point |
|---|---|---|---|---|
| **FastAPI Gateway** | `8088` | Auth/CSRF, REST/SSE API, orchestration, approval bridge, SQLite persistence, metrics | Session cookie (`aegis_session`) + `X-CSRF-Token` + Origin | `python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088` |
| **TrueForge Runtime** | `8790` | Agent turn runtime (`incident-orchestrator`) | Loopback (`OUTBOUND_URL_ALLOWED_HOSTS`) | Started by `start_all.ps1` |
| **Evidence MCP** | `8791` | `search_logs`, `query_metrics`, `get_deploy_history` | `Bearer <EVIDENCE_MCP_TOKEN>` (`sse`/`streamable-http`) | `python evidence_mcp_server.py sse 8791` |
| **Actions MCP** | `8792` | `apply_fix` + HMAC + `consumed_approvals.db` + `applied_fixes.jsonl` | `Bearer <ACTIONS_MCP_TOKEN>` + `APPROVAL_SIGNING_SECRET` | `python apply_fix_server.py sse 8792` |
| **Intel MCP** | `8793` | `recall_similar_incidents`, `validate_proposal`, `rank_root_causes`, `get_runbook`, `verify_fix` | `Bearer <INTEL_MCP_TOKEN>` (`sse`/`streamable-http`) | `python incident_intel_server.py sse 8793` |

---

## F. Environment Setup
See [.env.example](../.env.example) for the full template. Copy `.env.example` to `.env` locally and never commit `.env`:
- **Required:** `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, `APPROVAL_SIGNING_SECRET`, `AEGIS_OPERATOR_USERNAME`, `AEGIS_OPERATOR_PASSWORD` (min 14 chars).
- **Optional:** `GATEWAY_DB_PATH` (`data/gateway_state.db`), `APPROVAL_STORE_PATH` (precedence: `APPROVAL_STORE_PATH` → `AEGIS_CONSUMED_APPROVALS_DB` → `<APPLIED_FIXES_PATH>.approvals.db` → `consumed_approvals.db`), `AEGIS_AUTH_DB_PATH` (`data/auth/operator_auth.sqlite3`), `AEGIS_ENCRYPT_AT_REST` (`0`/`1`), `AEGIS_DATA_ENCRYPTION_KEY` (32-byte base64 key, must differ from `APPROVAL_SIGNING_SECRET`), `TRUEFORGE_URL` (`http://localhost:8790`), `AEGIS_ENV`, `ALLOW_INSECURE_MCP_DEV` (ignored in production), `AEGIS_CORS_ORIGINS`.

---

## G. Startup and Operation
1. **MCP Servers & TrueForge:**
   - Windows: `.\start_all.ps1` (or `.\start_mcp_servers.ps1` for MCP only; `-Stop` to stop).
   - Linux/WSL: `./start_mcp.sh`.
   - Both scripts validate non-placeholder tokens and strip `AEGIS_OPERATOR_*` from MCP child processes.
2. **FastAPI Gateway:** `python -m uvicorn gateway.app:app --host 127.0.0.1 --port 8088`
3. **Health Checks:** `GET /api/health/live` (public liveness) and `GET /api/health` (authenticated DB/MCP/TrueForge health).

---

## H. API Integration
Full contract and examples are in [AEGIS_API_REFERENCE.md](../AEGIS_API_REFERENCE.md). Key rules:
- Cookie auth (`aegis_session`) + `X-CSRF-Token` matching `aegis_csrf` + Origin check on all mutations.
- SSE stream at `GET /api/events` supports `Last-Event-ID` replay (500-event ring buffer) and `snapshot.required`.
- `POST /api/incidents/{incident_id}/reconcile` is verification-only and returns `idempotent_replay: true` after resolution.
- **Pending Frontend Items (Rohit):** `/api/metrics`, `/api/audit/verify`, `/api/incidents/{incident_id}/timeline`, and `/api/incidents/{incident_id}/reconcile` (details in [AEGIS_API_REFERENCE.md](../AEGIS_API_REFERENCE.md#L186-L192)).

---

## I. Persistence and Data Inventory
See [BACKUP_AND_RECOVERY_RUNBOOK.md](BACKUP_AND_RECOVERY_RUNBOOK.md#L8-L24) for the complete table covering `gateway_state.db` (`incidents`, `approvals`, `reconciliations`, `incident_timeline`, `audit_chain`, `schema_migrations` v4), `consumed_approvals.db`, `operator_auth.sqlite3`, `applied_fixes.jsonl`, `validations.jsonl`, and `memory/memory.json`.

---

## J. Security Architecture
- **Operator Auth:** PBKDF2-HMAC-SHA256 (`600_000` iterations), SHA-256 session/CSRF hashes, `HttpOnly`/`SameSite=Strict`, login throttling (`security/operator_auth.py`).
- **Approvals & MCP:** Single-use HMAC tokens (`APPROVAL_SIGNING_SECRET`), atomic SQLite `consume_approval`, per-service MCP Bearer tokens.
- **Encryption & Logging:** AES-256-GCM envelopes (`AEGIS_DATA_ENCRYPTION_KEY`) with key separation, JSON structured logging (`security/structured_logging.py`) with `sanitize_log_text`, and SHA-256 `audit_chain`.
- **Threat-Model Limits:** `audit_chain` is tamper-evident inside SQLite and `manifest.json` is unsigned; full filesystem write access can rewrite local DBs or backups without an external anchor/signature.

---

## K. Backup and Recovery
Use [BACKUP_AND_RECOVERY_RUNBOOK.md](BACKUP_AND_RECOVERY_RUNBOOK.md) (`python -m storage.backup_recovery backup|verify|restore`):
- Online SQLite `Connection.backup`, verbatim encrypted JSONL preservation + AAD checks (`"applied_fixes"`, `"validations"`), `"incomplete"` status on malformed/unreadable ledgers, manifest path confinement, staged restore, pre-cutover snapshot + rollback, and mandatory service-stop before `--apply-cutover`.
- Note: Automated tests verified backup/restore/rollback in isolated temporary directories; a live production restore drill has not been performed.

---

## L. Testing
```powershell
$env:ENFORCE_VALIDATION = "1"
python -m pytest tests -q
```
- **Latest Verified Run (`2026-11-29`):** `234 passed, 1 skipped, 14 subtests passed in 117.49s` (exit code `0`; `test_09_posix_permissions_enforced` skipped on Windows).
- **Targeted Resilience Suite:** `python -m unittest tests.test_resilience_hardening tests.test_gateway_crash_recovery tests.test_backup_recovery tests.test_trueforge_bridge tests.test_metrics_and_audit -v` (`36 tests, 1 skipped, OK`).
- **Mocked vs Live:** TrueForge and Gemini flows are verified via deterministic mocks; live Gemini quota turns and Linux POSIX tests were not run on this Windows host.

---

## M. Operational Troubleshooting
- **Gateway unavailable / 503:** Check `GET /api/health/live` and `uvicorn` process; inspect `data/gateway_state.db` lock/integrity.
- **MCP unavailable:** Verify ports `8791`–`8793` via `.\start_mcp_servers.ps1 -Status`; check `*_MCP_TOKEN` in `.env`.
- **TrueForge timeout / Gemini 429:** Inspect `GET /api/metrics` (`trueforge_turns_total`, `gemini_rate_limits_total`) and `aegis.trueforge` JSON logs; `_poll_turn_until_settled` retries up to 3 transient socket/5xx errors, never retrying `429` or `apply_fix`.
- **Missing/wrong `AEGIS_DATA_ENCRYPTION_KEY`:** Startup fails closed with `LedgerRecoveryError` (`recovery.ledger_load_failed`) and backups mark `"incomplete"`. Restore the original key from your secret manager.
- **Approval inconsistency / interrupted verification:** Never delete `consumed_approvals.db` or re-run `apply_fix`; use `POST /api/incidents/{id}/reconcile`.
- **Backup verification failure:** Run `python -m storage.backup_recovery verify --backup-dir <dir>` and inspect `incomplete_reasons` / `consistency` per [BACKUP_AND_RECOVERY_RUNBOOK.md](BACKUP_AND_RECOVERY_RUNBOOK.md).

---

## N. Known Limitations
1. No graceful FastAPI `lifespan` shutdown drain for `daemon=True` worker threads (`LOW`).
2. `OperationalMetrics` are process-local (`"scope": "process_local"`) and reset on Gateway restart (`LOW`).
3. Backup `manifest.json` is unsigned (`LOW`).
4. POSIX `0700`/`0600` and `fcntl.flock` runtime tests are pending Linux CI (`NOT TESTED` on Windows).
5. Live Gemini/TrueForge `:8790` staging smoke test is pending (`NOT TESTED` offline).

---

## O. Maintenance and Future Work
- **Required before production deployment:** Run Linux CI for POSIX permissions & `fcntl.flock`; run live staging smoke test with provisioned `.env` secrets; wire Rohit's 4 frontend endpoints.
- **Recommended optional hardening:** FastAPI `lifespan` worker drain; HMAC-signed backup manifests; external metrics/audit anchor if required by future SLOs.
- **Frontend / AI-ML:** Tracked in [AEGIS_TEAM_HANDOVER.md](AEGIS_TEAM_HANDOVER.md).
