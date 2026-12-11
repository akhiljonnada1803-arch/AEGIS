# AEGIS 2.0 — Git Transfer & Workspace Inventory

**Repository:** `akhiljonnada1803-arch/AEGIS`  
**Current Branch:** `feat/trueforge-approval-bridge` (tracking `origin/feat/trueforge-approval-bridge`)  
**Protected Branch:** `main` (untouched; must remain untouched until explicit team integration approval)

> [!IMPORTANT]
> The working tree is **uncommitted**. Review every modified and untracked file below before staging, committing, pushing, or merging.

---

## 1. Workspace File Inventory

### Backend Implementation & Scripts (Modified / New)
- **Gateway & Services:** `gateway/app.py`, `gateway/services/__init__.py`, `gateway/services/health_service.py`, `gateway/services/trueforge_adapter.py`, `gateway/services/metrics_service.py`
- **MCP Servers & Startup:** `evidence_mcp_server.py`, `apply_fix_server.py`, `incident_intel_server.py`, `start_all.ps1`, `start_mcp_servers.ps1`, `start_mcp.sh`
- **Storage & Security:** `storage/gateway_store.py`, `storage/encrypted_records.py`, `storage/backup_recovery.py`, `security/structured_logging.py`

### Backend Tests (Modified / New)
- `tests/test_gateway_api.py`, `tests/test_gateway_crash_recovery.py`
- `tests/test_evidence_mcp_auth.py`, `tests/test_mcp_security.py`, `tests/test_structured_logging.py`, `tests/test_timeline_and_health.py`, `tests/test_metrics_and_audit.py`, `tests/test_backup_recovery.py`, `tests/test_resilience_hardening.py`

### Documentation & Configuration (Modified / New)
- `.env.example`, `AEGIS_API_REFERENCE.md`, `README.md`
- `docs/BACKUP_AND_RECOVERY_RUNBOOK.md`, `docs/AEGIS_BACKEND_HANDOVER.md`, `docs/AEGIS_TEAM_HANDOVER.md`, `docs/AEGIS_GIT_HANDOVER.md`

### Generated Frontend Artifacts (Review Separately with Rohit)
- `frontend/dist/index.html` (modified)
- `frontend/dist/assets/index-B5G2q9q9.js`, `frontend/dist/assets/index-BjwKL555.css` (new)
- `frontend/dist/assets/index-BuBiCjIm.css`, `frontend/dist/assets/index-CDCEIq6b.js` (deleted by Vite build)

### Runtime Sidecars (Do Not Commit)
- `mcp_audit.jsonl.lock`, `validations.jsonl.lock` — zero-byte OS advisory/range lock sidecars created by `_cross_process_jsonl_lock` during test runs; **not** application data and should not be committed.

---

## 2. Safe, Selective Git Integration Procedure
1. Run `git status -sb` to inspect all modified and untracked paths.
2. Run `git diff --check` to verify there are no whitespace or conflict-marker issues.
3. Run `git diff --stat` and review each intended backend/doc/test file individually.
4. Confirm with Rohit whether updated `frontend/dist/` assets should be committed alongside backend changes.
5. Exclude runtime `.lock` sidecars (`mcp_audit.jsonl.lock`, `validations.jsonl.lock`) and any local `.env` / `*.db` files.
6. Stage **explicitly selected files** (`git add <path>...`, never `git add -A` blindly).
7. Review the staged diff (`git diff --cached --stat`).
8. Commit **only after explicit owner approval**.
9. Push `feat/trueforge-approval-bridge` **only after approval**.
10. Merge into `main` **only after team review**.
