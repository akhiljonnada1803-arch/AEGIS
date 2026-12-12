# AEGIS — Phase 10: TrueForge Deployment Separation Report

**Date:** `2026-12-12`  
**Branch:** `main` (existing modifications preserved; **no commits, pushes, or deployments**)  
**Objective:** Intentionally separate the retired TrueForge Docker/GHCR/Railway deployment infrastructure from the hosted AEGIS Python reference prototype while preserving all standalone TrueForge application-level functionality.

---

## 1. Files Intentionally Retired (Confirmed Exclusive to Retired Deployment)

All 7 removed files were inspected via `git show HEAD:<path>` and confirmed to serve **exclusively** the retired TrueForge Docker/GHCR/Railway deployment:

- `.dockerignore`
- `Dockerfile.trueforge` *(pinned `TRUEFORGE_VERSION=0.188.0`; version pin preserved in `start_all.ps1`)*
- `railway.trueforge.toml`
- `.github/workflows/trueforge-image-build.yml`
- `scripts/deploy/bootstrap_trueforge.py`
- `start_railway_trueforge.sh`
- `tests/test_trueforge_railway_deploy.py`

None of these files were restored. A repository-wide `git grep` outside `archive/` and `docs/evidence/code-relay-5/` confirmed **`0` stale references** remain.

---

## 2. Main Production Deployment Files Preserved (Untouched)

Verified via `git diff -- Dockerfile start_railway.sh railway.toml` (**empty diff**):
- `Dockerfile` — untouched
- `start_railway.sh` — untouched
- `railway.toml` — untouched

Verified via `git grep -i trueforge -- Dockerfile start_railway.sh railway.toml`: **`0` dependencies** on TrueForge or the retired deployment files.

---

## 3. Standalone TrueForge Functionality Retained

- Agent configuration & manifest: `config/trueforge/agent_manifest.json` (`incident-orchestrator`, `google-gemini/gemini-3-6-flash`, `incident-intel: preload: false, preload_tools: []`, `dynamic_sub_agents.enabled: true`, `apply_fix` approval gate).
- All 3 authenticated SSE MCP servers: `evidence_mcp_server.py`, `apply_fix_server.py`, `incident_intel_server.py`.
- Approval bridge & HMAC security: `agents/approval_bridge.py`, `state.py`, `storage/approval_store.py`, `mcp_http_common.py`.
- TrueForge orchestration adapter: `gateway/services/trueforge_adapter.py`.
- Local startup scripts: `start_all.ps1` (pinned to `@truefoundry/trueforge@0.188.0`), `start_mcp_servers.ps1`.
- All competition evidence under `docs/evidence/code-relay-5/`.

---

## 4. Documentation Updated

- **`docs/SETUP_TRUEFORGE.md`:**
  - Added an explicit **Deployment Boundary** note separating the **Hosted AEGIS Prototype (Railway — Python reference pipeline, synthetic data, simulated remediation)** from the **Standalone TrueForge Integration (local runtime `v0.188.0`, separate MCP servers `:8791–:8793`, not deployed to Railway)**.
  - Updated the version pin reference to `@truefoundry/trueforge@0.188.0` and the outdated model reference `google-gemini/gemini-3-1-flash-lite` → `google-gemini/gemini-3-6-flash` (matching Wave 1 `CE-1`).

---

## 5. `.gitignore` Changes (Narrow Runtime Entries Only)

Added 5 explicit entries under `# Local state ledgers and caches`:
- `applied_fixes.jsonl.lock`
- `applied_fixes.state.json`
- `applied_fixes.state.json.lock`
- `validations.jsonl.lock`
- `mcp_audit.jsonl.lock`

No broad source, test, or evidence directories were ignored.

---

## 6. Validation Results

| Check | Command | Exit Code | Result |
|---|---|---:|---|
| **Targeted Python Suite** | `python -m pytest -q tests/test_wave1_hardening.py tests/test_trueforge_reliability_248.py tests/test_mcp_security.py tests/test_approval_bridge.py tests/test_validation_enforcement.py` | `0` | **`35 passed, 2 subtests passed in 3.77s`** |
| **Full Python Suite (Phase 8.2 Baseline, zero Python edits since)** | `python -m pytest -q` | `0` | `402 passed, 2 skipped, 1 warning, 63 subtests passed in 199.32s` |
| **Frontend Checks (Phase 8.1 Baseline, zero frontend edits since)** | `npx tsc --noEmit`, `npm test`, `npm run build` | `0` | `tsc` clean, Vitest `25/25 passed`, Vite build clean (`Topology3D` intact) |
| **Stale Reference Scan** | `git grep -n -E ... -- . ":!archive" ":!docs/evidence/code-relay-5"` | `1` *(no matches)* | **`0` stale references** |
| **Main Deployment Diff** | `git diff -- Dockerfile start_railway.sh railway.toml` | `0` | **Empty diff (untouched)** |

---

## 7. Remaining Deployment Limitations

- Hosted Railway deployment runs **only** the deterministic Python reference pipeline (synthetic data, simulated remediation).
- Standalone TrueForge (`v0.188.0`) runs locally on loopback and requires a user-supplied LLM provider key (`google-gemini`) configured inside TrueForge.
- Native TrueForge Memory (`zep`) and Windows Sandboxed Code Execution remain unavailable/unverified.
