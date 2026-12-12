# AEGIS — Phase 9: Repository Integrity & Competition Readiness Audit

**Date:** `2026-12-12`  
**Mode:** **READ-ONLY** — zero source, config, test, or frozen evidence modifications; no commits, pushes, resets, cleans, stashes, or deployments.  
**Branch:** `main` (`0` behind / **`1` ahead** of `origin/main`, HEAD `40a2064`).  
**Repository Health Score:** **`74 / 100`** *(Tests & security hygiene are strong — `402/402` Python, `25/25` frontend, zero leaked credentials — docked for `26` dirty/untracked entries on `main`, missing `.gitignore` rules for `*.lock`/`applied_fixes.state.json`, and 1 post-Phase-5 manifest mismatch on `reproducibility_report.md`.)*

---

## 1. Complete Dirty / Untracked File Inventory (26 Entries)

| # | Path | Git State | Category | Recommended Action | Reason |
|---:|---|---|---|---|---|
| 1 | `.dockerignore` | `D` | Deployment infrastructure | **Investigate before action** | Pre-existing deletion of TrueForge Docker deployment file |
| 2 | `.github/workflows/trueforge-image-build.yml` | `D` | Deployment infrastructure | **Investigate before action** | Pre-existing deletion of remote image build workflow |
| 3 | `Dockerfile.trueforge` | `D` | Deployment infrastructure | **Investigate before action** | Pinned `TRUEFORGE_VERSION=0.188.0`; deleted in worktree |
| 4 | `railway.trueforge.toml` | `D` | Deployment infrastructure | **Investigate before action** | Pre-existing deletion of Railway TrueForge config |
| 5 | `scripts/deploy/bootstrap_trueforge.py` | `D` | Deployment infrastructure | **Investigate before action** | Pre-existing deletion of Railway bootstrap helper |
| 6 | `start_railway_trueforge.sh` | `D` | Deployment infrastructure | **Investigate before action** | Pre-existing deletion of Railway TrueForge start script |
| 7 | `tests/test_trueforge_railway_deploy.py` | `D` | Tests | **Investigate before action** | Paired with deleted Railway TrueForge deploy files |
| 8 | `.env.example` | `M` | Configuration | **Preserve / Add to Git** | Pre-existing env var template update |
| 9 | `docs/SETUP_TRUEFORGE.md` | `M` | Documentation | **Preserve / Add to Git** | Pre-existing TrueForge setup doc update |
| 10 | `gateway/app.py` | `M` | Essential application source | **Preserve / Review & Add** | Pre-existing Gateway update |
| 11 | `scripts/dev/update_agent_manifest.py` | `M` | Configuration / Tooling | **Preserve / Review & Add** | Pre-existing manifest sync script update |
| 12 | `security/transport_policy.py` | `M` | Essential application source | **Preserve / Review & Add** | Pre-existing transport security update |
| 13 | `agents/approval_bridge.py` | `M` | Essential application source | **Add to Git** | Wave 1 `TA-1` canonical `action_payload_hash` binding |
| 14 | `apply_fix_server.py` | `M` | Essential application source | **Add to Git** | Wave 1 `TA-1` unconditional `approval_payload_hash` binding |
| 15 | `config/trueforge/agent_manifest.json` | `M` | Configuration | **Add to Git** | Wave 1 `CE-1` (`gemini-3-6-flash`) + `CE-2` (`preload: false`, `preload_tools: []`) |
| 16 | `start_all.ps1` | `M` | Configuration / Tooling | **Add to Git** | Wave 1 `MCP-1` (`@truefoundry/trueforge@0.188.0` pin) |
| 17 | `state.py` | `M` | Essential application source | **Add to Git** | Wave 1 `TA-1` strict payload hash + `TA-2` `issued_at` skew check |
| 18 | `tests/test_trueforge_reliability_248.py` | `M` | Tests | **Add to Git** | Phase 8.2 reconciliation (`preload: false` deferred-loading assertion) |
| 19 | `tests/test_wave1_hardening.py` | `??` | Tests | **Add to Git** | Wave 1 regression suite (`CE-1`, `CE-2`, `TA-1`, `TA-2`, `MCP-1`) |
| 20 | `tests/test_trueforge_readonly_spike.py` | `??` | Tests | **Investigate before action** | Pre-existing untracked live spike test |
| 21 | `docs/evidence/code-relay-5/` | `??` | Competition evidence | **Add to Git** *(refresh manifest first)* | Complete sanitized Phase 1–9 audit & evidence package |
| 22 | `applied_fixes.jsonl.lock` | `??` | Temporary/generated artifact | **Ignore** (`*.lock`) | Runtime cross-process lock file |
| 23 | `applied_fixes.state.json` | `??` | Temporary/generated artifact | **Ignore** | Runtime synthetic remediation state file |
| 24 | `applied_fixes.state.json.lock` | `??` | Temporary/generated artifact | **Ignore** (`*.lock`) | Runtime cross-process lock file |
| 25 | `mcp_audit.jsonl.lock` | `??` | Temporary/generated artifact | **Ignore** (`*.lock`) | Runtime cross-process lock file |
| 26 | `validations.jsonl.lock` | `??` | Temporary/generated artifact | **Ignore** (`*.lock`) | Runtime cross-process lock file |

---

## 2. Reproducibility Assessment (Fresh Clone)

| Requirement | Present | Gap / Manual Step Required |
|---|---|---|
| Python dependencies (`requirements.txt`) | `True` | No `pyproject.toml` lockfile; tested on Python `3.14` |
| Node dependencies (`package.json`, `frontend/package.json`) | `True` | `npm ci` needed inside `frontend/` |
| Env var template (`.env.example`) | `True` | Operator must supply `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, `APPROVAL_SIGNING_SECRET`, `AEGIS_DATA_ENCRYPTION_KEY`, and operator auth vars |
| TrueForge `v0.188.0` install | Pinned in `start_all.ps1` | External LLM API key (`google-gemini`) must be configured inside TrueForge UI/DB (not `.env`) |
| MCP startup scripts (`start_mcp_servers.ps1`, `start_all.ps1`) | `True` | Windows PowerShell 5.1 only; `Dockerfile.trueforge` currently deleted in worktree |
| Database initialization | Automatic | SQLite WAL DBs created lazily on first run |
| Frontend build / tests | Verified (`exit 0`) | `tsc --noEmit`, Vitest (`25/25`), Vite build (`Topology3D` intact) |
| Backend test suite | Verified (`exit 0`) | **`402 passed, 2 skipped, 1 warning, 63 subtests passed`** |
| Synthetic incident scenarios | Tracked | `data/incidents/` scenarios tracked in Git |

---

## 3. Demo Path Separation (Critical Clarity for Judges)

- **Hosted Python Reference Pipeline (Railway):** Runs the deterministic Python stdio Gateway orchestrator (`402/402` tests cover this path). Does **not** run TrueForge or dynamic LLM sub-agents.
- **Local TrueForge Execution Path (`v0.188.0`):** Runs `incident-orchestrator` (`google-gemini/gemini-3-6-flash`) against the three Bearer-authenticated SSE MCP servers (`:8791–:8793`) with `incident-intel: preload: false, preload_tools: []` (Deferred Tools), `dynamic_sub_agents.enabled: true`, and `apply_fix` approval gate.
- All remediation actions on **both** paths are **simulated**.

---

## 4. Security & Repository Hygiene Findings

- **Secret scan (`docs/evidence/code-relay-5/*.md` + Wave 1 files):** **Zero real secrets, API keys, tokens, private keys, or usernames exposed.** Only 1 pattern match: `state.py` contains `'AIza'` as a **redaction regex literal** inside `sanitize_evidence_text()`.
- **`.gitignore` gap:** Covers `applied_fixes.jsonl`, `validations.jsonl`, `mcp_audit.jsonl`, `*.db*`, `*.sqlite3*`, **but is missing `*.lock` and `applied_fixes.state.json`**.

---

## 5. Frozen Evidence SHA-256 Manifest Integrity

Checked read-only against `docs/evidence/code-relay-5/evidence_manifest.sha256` (**not regenerated**):

| File | Status |
|---|---|
| `capability_matrix.md` | **OK** |
| `context_engineering.md` | **OK** |
| `final_capability_matrix.md` | **OK** *(frozen at `4/6`)* |
| `mcp_integration.md` | **OK** |
| `subagent_execution.md` | **OK** |
| `tool_approval.md` | **OK** |
| `reproducibility_report.md` | **MISMATCH** *(expected `3ED74826875D...`, actual `F1FD93D4C870...`)* |

**Explanation:** `reproducibility_report.md` changed legitimately **after** the Phase 5 freeze when **Phase 6** appended the Native Memory `BLOCKED` findings. All 6 other frozen files match their recorded SHA-256 digests byte-for-byte.

---

## 6. Prioritized Cleanup Recommendations (Not Applied)

1. **P0 — Resolve the 7 pre-existing deletions** (`.dockerignore`, `Dockerfile.trueforge`, `railway.trueforge.toml`, `.github/workflows/trueforge-image-build.yml`, `scripts/deploy/bootstrap_trueforge.py`, `start_railway_trueforge.sh`, `tests/test_trueforge_railway_deploy.py`) — confirm whether to restore or commit their removal before judging.
2. **P1 — Update `.gitignore`** to ignore `*.lock` and `applied_fixes.state.json` (clears 5 untracked runtime artifacts).
3. **P1 — Commit Wave 1 + Phase 8.2 + `docs/evidence/code-relay-5/`** on a clean commit after regenerating `evidence_manifest.sha256` for the finalized `reproducibility_report.md` and new Phase 7–9 reports.
4. **P2 — Document the exact `google-gemini` key setup inside TrueForge** in `docs/SETUP_TRUEFORGE.md` and push `main` (currently 1 commit ahead of `origin/main`).
5. **P2 — Optionally fix the `GatewayOrch-stdio-*` test-thread teardown warning** in pytest.
