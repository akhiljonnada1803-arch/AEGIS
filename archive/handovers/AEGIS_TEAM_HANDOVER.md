# AEGIS 2.0 — Team Ownership & Handover Register

**Repository:** `akhiljonnada1803-arch/AEGIS`  
**Branch:** `feat/trueforge-approval-bridge`  
**Phase 5 Verdict:** **ACCEPTED WITH LIMITATIONS**

---

## 1. Ownership Boundaries

| Owner | Role | Responsibilities |
|---|---|---|
| **Akhil Jonnada** | Backend & AI Agents Lead | FastAPI Gateway (`gateway/`), REST/SSE APIs, incident orchestration, TrueForge approval bridge (`trueforge_adapter.py`), Evidence/Actions/Intel MCP servers, SQLite & encrypted JSONL persistence (`storage/`), auth/CSRF/HMAC/AES security (`security/`), observability, backup & recovery, backend tests & docs |
| **Rohit** | Frontend & Data Engineering | React/Vite Command Center (`frontend/`), backend API integration, metrics UI, audit verification UI, durable timeline hydration, reconciliation UI |
| **Hassini** | AI / ML | AI/ML model selection, prompt & agent instruction tuning (`config/trueforge/`), model evaluation |

---

## 2. Actionable Task Register

### Backend Outstanding Tasks (Akhil)
| Task | Owner | Priority | Dependency | Status | Completion Evidence |
|---|---|---|---|---|---|
| Run `test_09_posix_permissions_enforced` & `fcntl.flock` concurrency in Linux CI | Akhil | Medium | Linux / WSL env with project deps | **PENDING** | — |
| Execute live Gemini / TrueForge `:8790` staging smoke test | Akhil & Hassini | Medium | Provisioned `.env` & Gemini quota | **PENDING** | — |
| Add optional FastAPI `lifespan` graceful drain for `daemon=True` worker threads | Akhil | Low | None | **PENDING** | — |
| Add optional HMAC signature for backup `manifest.json` | Akhil | Low | Secret-management decision | **PENDING** | — |
| Evaluate persistent/shared metrics store if multi-worker Gateway is introduced | Akhil | Low | Deployment topology | **PENDING** | — |

### Frontend Follow-Ups (Rohit)
| Task | Owner | Priority | Dependency | Status | Completion Evidence |
|---|---|---|---|---|---|
| Integrate `GET /api/metrics` into `HealthScreen` / `OverviewAnalytics` (noting `scope: "process_local"`) | Rohit | Medium | Gateway `/api/metrics` (DONE) | **PENDING** | — |
| Integrate `GET /api/audit/verify` badge & trigger into `SettingsScreen` / `HealthScreen` | Rohit | Medium | Gateway `/api/audit/verify` (DONE) | **PENDING** | — |
| Hydrate `EventStream` / `IncidentPanel` from `GET /api/incidents/{incident_id}/timeline` | Rohit | Medium | Gateway `/timeline` (DONE) | **PENDING** | — |
| Add authenticated "Reconcile" action (`POST /api/incidents/{incident_id}/reconcile` + `X-CSRF-Token`) | Rohit | Medium | Gateway `/reconcile` (DONE) | **PENDING** | — |

### AI/ML Follow-Ups (Hassini)
| Task | Owner | Priority | Dependency | Status | Completion Evidence |
|---|---|---|---|---|---|
| Live staging evaluation of `incident-orchestrator` prompt & model quota behavior | Hassini | Medium | Provisioned TrueForge `:8790` | **PENDING** | — |

---

## 3. Handover Acceptance Checklist

- [x] Repository and branch identified (`akhiljonnada1803-arch/AEGIS`, `feat/trueforge-approval-bridge`)
- [x] Architecture reviewed ([AEGIS_BACKEND_HANDOVER.md](AEGIS_BACKEND_HANDOVER.md))
- [x] Startup instructions reviewed (`start_all.ps1`, `start_mcp_servers.ps1`, `start_mcp.sh`, `uvicorn`)
- [x] Environment variables understood ([.env.example](../.env.example))
- [x] API reference reviewed ([AEGIS_API_REFERENCE.md](../AEGIS_API_REFERENCE.md))
- [x] Security model reviewed (`security/`)
- [x] Recovery runbook reviewed ([BACKUP_AND_RECOVERY_RUNBOOK.md](BACKUP_AND_RECOVERY_RUNBOOK.md))
- [x] Known limitations acknowledged
- [ ] Outstanding ownership accepted by receiving leads

### Recipient Sign-Off
- **Frontend & Data Engineering Lead (Rohit):** ______________________  Date: __________
- **AI / ML Lead (Hassini):** ______________________  Date: __________
