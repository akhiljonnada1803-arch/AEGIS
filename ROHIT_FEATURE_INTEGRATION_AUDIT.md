# AEGIS – Feature Integration & Technical Audit (`ROHIT_FEATURE_INTEGRATION_AUDIT.md`)

**Audited Commit / Branch:**
- Active branch: `main` at `b0c0bc7` (`Merge pull request #1 from akhiljonnada1803-arch/feat/uiux-redesign-datasets`)
- Audited feature commit: `d2e9c94` (`feat(uiux,datasets): add light theme landing page, interactive dashboard, and Apache/SSH incident datasets` by Rohit Kalisipudi)
- Feature branch ref: `origin/feat/uiux-redesign-datasets` (`1e04dca`)
- **Audit Mode:** Strictly read-only inspection and test execution. No source files were modified.

---

## 1. Executive Summary

Rohit's commit (`d2e9c94`) introduced two major workstreams:
1. **Light-Theme Landing Page & Interactive Dashboard (`web/`, `Hero.tsx`, `Hero.css`, `package.json`)**
2. **Apache (`IR-007`) and SSH (`IR-008`) Incident Datasets, Runbooks, Templates, and E2E Tests**

**Overall Readiness Verdict: NOT YET COMPETITION-READY (2 Critical/High Integration Failures & Major UI/Backend Disconnect).**
- **Apache & SSH E2E tests FAIL right now** (`144/146` Python tests pass; `test_e2e_apache_scenario` and `test_e2e_ssh_scenario` fail with `IncidentStatus.ESCALATED != IncidentStatus.CLOSED`) because `apply_fix_server.py:46` overwrites `ALLOWED_TARGETS` back to the original 3 services, dropping `"apache-service"` and `"ssh-service"`.
- **Dashboard & Landing Page Split:** `web/dashboard.html` and `web/index.html` target legacy `web/server.py` endpoints (`/api/action`, `/api/scenario`, `/api/status`) and do **not** connect to the v2 FastAPI gateway (`gateway/app.py` on port `8088`), while `Hero.tsx` / `Hero.css` sit at the repository root unused by `frontend/`.
- **Gateway Case-Sensitivity & Topology Gap:** `gateway/app.py` discovers scenarios by directory name (`"Apache"`, `"SSH"`), but `agents/evidence_fusion.py:254` performs a case-sensitive lookup (`KNOWN_HYPOTHESIS_TEMPLATES.get(incident_type)` for `"apache"` / `"ssh"`), and `gateway/app.py` `INFRASTRUCTURE_NODES` omits `"apache-service"` and `"ssh-service"`.

---

## 2. Git Changes Overview

- **Current `HEAD`:** `b0c0bc7` (merged `1e04dca` / `d2e9c94` into `main` on top of `dbe2eff`).
- **Commit `d2e9c94` Stats:** `33 files changed, 16290 insertions(+), 1288 deletions(-)` (no files deleted).
- **Dependency Changes (`package.json`, `package-lock.json`):** Added `"animejs": "^4.5.0"` alongside `"@truefoundry/trueforge-sdk": "^0.185.0"`. No Python `requirements.txt` changes.

---

## 3. File-by-File Changes

| Status | File | Summary of Change |
| :---: | :--- | :--- |
| **Added** | `Hero.tsx`, `Hero.css` | Light-theme animated landing page hero component (571 lines TSX, 244 lines CSS) at repo root. |
| **Added** | `web/Hero.tsx`, `web/Hero.css` | Re-export wrapper (`export * from '../Hero'`) and duplicate 244-line `Hero.css`. |
| **Added** | `web/anime.umd.js` | Vendored 11,335-line Anime.js UMD bundle. |
| **Added** | `web/dashboard.html`, `web/hero.html`, `web/syntra.html` | Standalone light-theme HTML/Tailwind-CDN pages (`dashboard.html` 1,298 lines; `hero.html`/`syntra.html` 602 lines). |
| **Modified** | `web/index.html` | Replaced with bundled light-theme HTML + Tailwind/React-like output (`1,874` lines changed). |
| **Modified** | `package.json`, `package-lock.json` | Added `animejs` `^4.5.0`. |
| **Added** | `data/incidents/Apache/{alert.json,app.log,deploys.json,metrics.csv,outcomes.json}` | `IR-007` Apache HTTP 403 Forbidden spike scenario (`apache-service`, `CFG-301`). |
| **Added** | `data/incidents/SSH/{alert.json,app.log,deploys.json,metrics.csv,outcomes.json}` | `IR-008` SSH brute-force / fail2ban disabled scenario (`ssh-service`, `CFG-302`). |
| **Added** | `runbooks/SKILL_apache_http_403.md`, `runbooks/SKILL_ssh_bruteforce.md` | SRE runbooks for Apache 403 and SSH brute-force scenarios. |
| **Modified** | `memory/baseline_memory.json` | Added `HIST-004` (`apache-service`) and `HIST-005` (`ssh-service`) historical seed episodes. |
| **Modified** | `main.py` | Added `"apache": "data/incidents/Apache"` and `"ssh": "data/incidents/SSH"` to `INCIDENT_DIR_MAP`. |
| **Modified** | `agents/log_analyst.py` | Added 4 log patterns (`Directory index forbidden by rule`, `POSSIBLE BREAK-IN ATTEMPT`, `Failed password for invalid user`, `Invalid user`). |
| **Modified** | `agents/evidence_fusion.py` | Added `"apache"` and `"ssh"` hypothesis templates (`H1`–`H3`) and pattern aliases (`forbidden`, `break-in`). |
| **Modified** | `agents/remediation_executor.py` | Added `"apache-service"` and `"ssh-service"` to `recognized_services`. |
| **Modified** | `apply_fix_server.py` | Added `"apache-service"` and `"ssh-service"` to `ALLOWED_TARGETS` (lines 39–45), **then accidentally overwritten by `ALLOWED_TARGETS` on line 46 during merge**. Added fallback `MCPServer` stub. |
| **Modified** | `evidence_mcp_server.py` | Added Apache/SSH log patterns in `search_logs` and fallback `MCPServer` stub. |
| **Modified** | `incident_intel_server.py` | Added Apache/SSH runbooks to `RUNBOOK_ALLOWLIST` & `RUNBOOK_PATTERNS`, and log patterns in `validate_proposal`. |
| **Modified** | `sandbox/pattern_check.py` | Added 6 Apache/SSH error-to-action `MAPPINGS`. |
| **Modified** | `tests/test_incident_agent.py` | Added `test_e2e_apache_scenario` and `test_e2e_ssh_scenario`. |

---

## 4. Frontend Architecture

- **Two Parallel Frontends Exist:**
  1. **Active v2 Command Center (`frontend/` + `gateway/app.py`):** React + Vite + TypeScript + Zustand + React Three Fiber (dark-industrial theme) built into `frontend/dist/` and served on `http://127.0.0.1:8088/` by `gateway/app.py`.
  2. **Rohit's Light-Theme Pages (`Hero.tsx`, `web/dashboard.html`, `web/index.html`, `web/hero.html`, `web/syntra.html`):** Standalone HTML/CDN-Tailwind pages (`#f8f7f3` background, `#ff7a2f` accent) designed for legacy `web/server.py`, plus unmounted React `Hero.tsx` at the repo root.
- **Routing:** `gateway/app.py` serves `frontend/dist/index.html` for all non-`/api/*` paths. None of `Hero.tsx`, `web/dashboard.html`, `web/hero.html`, or `web/syntra.html` are routed by `gateway/app.py`.

---

## 5. Dashboard Functionality (`web/dashboard.html` & `web/index.html`)

- **Real Backend Calls:** `web/dashboard.html` calls `fetch('/api/action', { method: 'POST' })`, `fetch('/api/ledger')`, and `fetch('/api/memory')`. `web/index.html` additionally calls `fetch('/api/scenario?id=...')` and `fetch('/api/status')`.
- **Static / Hardcoded Data:** `web/dashboard.html` (e.g., lines 253, 297) embeds hardcoded log arrays for `RegistrationController` and `CheckoutController` and does **not** include Apache (`IR-007`) or SSH (`IR-008`) scenarios in its scenario selector.
- **API Compatibility:** `/api/action`, `/api/scenario`, and `/api/status` exist only in legacy `web/server.py`, **not** in `gateway/app.py`. Running `gateway/app.py` makes those endpoints return `404 Not Found`.

---

## 6. Apache Dataset Analysis (`data/incidents/Apache/`)

- **Files:** `alert.json` (`IR-007`, `apache-service`, `P1`, `http_403_rate_pct` = `34.6%`, threshold `1.0%`), `app.log` (150 lines of `Directory index forbidden by rule: /var/www/html/` starting `2026-11-20T14:12:00Z`), `deploys.json` (`DEPLOY-102` + `CFG-301` at `14:12:00Z` disabling `DirectoryIndex` and `Options -Indexes`), `metrics.csv` (33 rows), `outcomes.json` (`revert_config` + `CFG-301` -> `0.2%`, verdict `recovered`).
- **Expected Path:** `IncidentOrchestrator` loads `Apache` -> `log_analyst` detects `Directory index forbidden by rule` -> `evidence_fusion` ranks `H1` (`revert_config`, base confidence `0.85`) -> `sandbox_runner` passes (`delta_seconds: 0s <= 600s`) -> `apply_fix` executes `revert_config` on `apache-service` -> `verifier` returns `RECOVERED`.
- **Observed Path:** Fails at `apply_fix_server.py:89` with `Unknown target: apache-service` and escalates (`IncidentStatus.ESCALATED`).

---

## 7. SSH Dataset Analysis (`data/incidents/SSH/`)

- **Files:** `alert.json` (`IR-008`, `ssh-service`, `P1`, `auth_failure_rate_per_sec` = `88.5`, threshold `5.0`), `app.log` (150 lines of `POSSIBLE BREAK-IN ATTEMPT!` and `Failed password for invalid user` starting `2026-11-20T15:26:00Z`), `deploys.json` (`DEPLOY-105` + `CFG-302` at `15:25:00Z` disabling fail2ban/rate-limiting), `metrics.csv` (33 rows), `outcomes.json` (`revert_config` + `CFG-302` -> `0.8/sec`, verdict `recovered`).
- **Observed Path:** Sandbox validation passes (`delta_seconds: 60s <= 600s`), then fails at `apply_fix_server.py:89` with `Unknown target: ssh-service` and escalates (`IncidentStatus.ESCALATED`).

---

## 8. Backend Integration

- **Working:** `main.py` (`INCIDENT_DIR_MAP`), `agents/log_analyst.py`, `agents/remediation_executor.py`, `sandbox/pattern_check.py`, `evidence_mcp_server.py`, `incident_intel_server.py`, `memory/baseline_memory.json`.
- **Broken / Missing:**
  1. `apply_fix_server.py:46` overwrites `ALLOWED_TARGETS` back to `{"checkout-api", "registration-api", "notification-service"}`.
  2. `agents/evidence_fusion.py:254` does case-sensitive `KNOWN_HYPOTHESIS_TEMPLATES.get(incident_type)`, failing when `gateway/app.py` passes directory names `"Apache"` or `"SSH"`.
  3. `gateway/app.py` `INFRASTRUCTURE_NODES` does not include `"apache-service"` or `"ssh-service"`, so 2D/3D topology cannot highlight them as infrastructure nodes.

---

## 9. AI Agent Execution Flow

| Step | Stage | Status | Notes |
| :---: | :--- | :---: | :--- |
| 1–2 | User opens app / dashboard | **Split** | `gateway/app.py` serves dark `frontend/dist/`; Rohit's `web/dashboard.html` is unrouted on v2 gateway. |
| 3–4 | Incident selected & logs loaded | **Implemented** | `Apache` and `SSH` load in `main.py` and `gateway/app.py`. |
| 5–7 | Analysis, root cause & proposal | **Partial** | Works in CLI (`"apache"`, `"ssh"`), fails template lookup in `gateway/app.py` (`"Apache"`, `"SSH"`). |
| 8 | Human approval gate | **Implemented** | Enforced in both `orchestrator.py` and `apply_fix_server.py`. |
| 9–10 | Authorized remediation & status | **Broken for Apache/SSH** | `apply_fix_server.py:46` rejects `apache-service` and `ssh-service`. |
| 11 | Dashboard reflects final result | **Implemented (v2 UI)** | Works in `frontend/` via SSE; broken in `web/dashboard.html` on v2 gateway. |

---

## 10. Security and Approval Review

- **No Approval Bypass Introduced:** `ALLOWED_ACTIONS`, `ENFORCE_VALIDATION=1`, `ENFORCE_APPROVAL_TOKEN=1`, `SQLiteApprovalStore`, and `_APPROVAL_CONSUME_LOCK` remain intact.
- **Target Allowlist Regression (Fail-Closed, Breaking Functionality):** Due to the duplicate `ALLOWED_TARGETS` assignment at `apply_fix_server.py:46`, `apache-service` and `ssh-service` are rejected with `Unknown target` rather than bypassed.
- **Silent Exception Fallback in MCP Imports:** `apply_fix_server.py:12`, `evidence_mcp_server.py:22`, and `incident_intel_server.py:24` broadened `except ImportError:` to `except Exception:` with a dummy `MCPServer` stub, which could mask real MCP startup/configuration errors.

---

## 11. Test Execution Results

- **Python Suite (`$env:ENFORCE_VALIDATION="1"; python -m unittest discover -s tests -p "test_*.py"`):**
  - **Executed:** 146 tests in `59.274s`
  - **Result:** **144 passed, 2 FAILED**
  - **Failures:**
    1. `tests/test_incident_agent.py::TestIncidentResponseAgent::test_e2e_apache_scenario` — `AssertionError: <IncidentStatus.ESCALATED: 'ESCALATED'> != <IncidentStatus.CLOSED: 'CLOSED'>` (`Unknown target: apache-service`)
    2. `tests/test_incident_agent.py::TestIncidentResponseAgent::test_e2e_ssh_scenario` — `AssertionError: <IncidentStatus.ESCALATED: 'ESCALATED'> != <IncidentStatus.CLOSED: 'CLOSED'>` (`Unknown target: ssh-service`)
- **Frontend Suite (`cd frontend; npx vitest run`):**
  - **Executed:** 5 tests (`dashboard.test.tsx`)
  - **Result:** **5/5 passed** (`284ms`)
- **Rohit's Light-Theme UI (`Hero.tsx`, `web/dashboard.html`):** Not covered by automated tests; `Hero.tsx` is not wired into `frontend/` Vite build.

---

## 12. Integration Issues (Severity-Ranked)

1. **Duplicate `ALLOWED_TARGETS` Overwrite Breaks Apache & SSH Remediation (`CRITICAL`)**
   - **File:** `apply_fix_server.py:39-46`
   - **Evidence:** Lines 39–45 define `ALLOWED_TARGETS` with `"apache-service"` and `"ssh-service"`, immediately overwritten on line 46 by `ALLOWED_TARGETS = {"checkout-api", "registration-api", "notification-service"}`.
   - **Recommended Action:** Remove line 46 so `"apache-service"` and `"ssh-service"` remain in `ALLOWED_TARGETS`.

2. **Case-Sensitive Scenario Template Lookup Breaks Gateway-Triggered `Apache` / `SSH` (`HIGH`)**
   - **File:** `agents/evidence_fusion.py:254` (`KNOWN_HYPOTHESIS_TEMPLATES.get(incident_type)`) and `gateway/app.py:277` (`inc_type = scenario.replace("_repeat", "")`).
   - **Evidence:** `data/incidents/Apache` and `data/incidents/SSH` produce capitalized `scenario` names, causing `KNOWN_HYPOTHESIS_TEMPLATES.get("Apache")` to return `None`.
   - **Recommended Action:** Normalize `incident_type.strip().lower()` in `fuse_and_rank_evidence()` and `gateway/app.py`.

3. **Frontend/Backend API Mismatch & Unrouted Light-Theme UI (`HIGH`)**
   - **Files:** `web/dashboard.html`, `web/index.html`, `Hero.tsx`, `Hero.css`, `gateway/app.py`.
   - **Evidence:** `web/dashboard.html` calls `/api/action`, `/api/ledger`, `/api/memory` (legacy `web/server.py` contract), while `gateway/app.py` serves `frontend/dist/` and exposes `/api/incidents/trigger`, `/api/approvals/{id}/decision`, `/api/events`.
   - **Recommended Action:** Either integrate `Hero.tsx` as a landing route inside `frontend/src/` connected to `gateway/app.py`, or remove duplicate root `Hero.tsx`/`Hero.css` and legacy `web/dashboard.html` stubs.

4. **Missing `apache-service` and `ssh-service` in Gateway Topology (`MEDIUM`)**
   - **File:** `gateway/app.py` (`INFRASTRUCTURE_NODES`, `INFRASTRUCTURE_EDGES`).
   - **Evidence:** `Select-String` found zero occurrences of `apache-service` or `ssh-service` in `gateway/app.py`.
   - **Recommended Action:** Add `apache-service` and `ssh-service` nodes and edges to `INFRASTRUCTURE_NODES` / `INFRASTRUCTURE_EDGES`.

5. **Broad `except Exception:` Around MCP Imports (`LOW`)**
   - **Files:** `apply_fix_server.py:12`, `evidence_mcp_server.py:22`, `incident_intel_server.py:24`.
   - **Recommended Action:** Restore `except ImportError:` so unexpected runtime import errors are not silently replaced by stub `MCPServer`.

6. **Duplicate / Vendored UI Artifacts at Repo Root (`LOW`)**
   - **Files:** `Hero.tsx`, `Hero.css`, `web/Hero.tsx`, `web/Hero.css`, `web/anime.umd.js` (11,335 lines).
   - **Recommended Action:** Consolidate UI source inside `frontend/src/` and avoid committing duplicate root TSX/CSS and vendored UMD bundles.

---

## 13. Missing Features

- `apache-service` and `ssh-service` topology nodes in `gateway/app.py` (`INFRASTRUCTURE_NODES`).
- Live Apache/SSH scenario support in Rohit's `web/dashboard.html` / `web/index.html`.
- Automated MCP SSE + `ENFORCE_VALIDATION=1` integration tests specifically covering `IR-007` (Apache) and `IR-008` (SSH).

---

## 14. Recommended Fixes (Priority Order)

1. **Immediate (Unblocks Tests):** Delete duplicate `ALLOWED_TARGETS = {"checkout-api", "registration-api", "notification-service"}` at `apply_fix_server.py:46`.
2. **High:** Lowercase `incident_type` in `agents/evidence_fusion.py:254` and `gateway/app.py:277`.
3. **High:** Decide on one unified frontend (`frontend/` React+Vite+R3F served by `gateway/app.py`), optionally mounting `Hero.tsx` as the `/` landing view and retiring legacy `web/dashboard.html` `/api/action` calls.
4. **Medium:** Add `apache-service` and `ssh-service` to `INFRASTRUCTURE_NODES` and `INFRASTRUCTURE_EDGES` in `gateway/app.py`.

---

## 15. Final Readiness Assessment

- **Security & Approval Gate:** **Ready** (strict fail-closed enforcement preserved; no bypasses).
- **Apache & SSH Datasets:** **Not Ready until `apply_fix_server.py:46` and `evidence_fusion.py` case-sensitivity are fixed** (currently failing both E2E tests).
- **UI/UX Integration:** **Not Ready as a unified product** — the v2 `frontend/` command center and Rohit's `web/` light-theme pages are disconnected and target incompatible backend API contracts.
