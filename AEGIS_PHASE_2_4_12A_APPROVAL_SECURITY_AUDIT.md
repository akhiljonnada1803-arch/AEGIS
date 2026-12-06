# AEGIS Phase 2.4.12A — Read-Only Approval Implementation and Payload Audit

**Audit Target:**
- **Incident ID:** `IR-001-7d51f906a9c04c40` (scenario: `db_conn_leak`)
- **Approval ID:** `APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1`
- **Proposal ID:** `PROP-IR-001-7d51f906a9c04c40-1`
- **State at Audit:** `AWAITING_HUMAN_APPROVAL` / approval `pending`
- **Proposed Remediation:** `revert_config` on `registration-api` (`change_id: CFG-204`)
- **TrueForge Session / Turn / Tool Call:** `01m9605tmgdkvb04z4xkzdg8rm` / `01m9609jgxfrp6cxs17kzhjj1b` / `fc_00952b28-9647-4b49-a371-76d404dca806`

> [!IMPORTANT]
> This was a **strictly read-only audit**. No approvals were decided, no HMAC tokens were minted, `apply_fix` was not invoked, and no database or ledger files were modified.

---

## 1. Approval Lifecycle Diagram (Workstream A)

```mermaid
flowchart TD
    A["1. validate_proposal (incident_intel_server.py:353-622)"] -->|"Writes encrypted SHA-256 record<br/>fd7d071c...89a3 to validations.jsonl"| B["2. TrueForge orchestrator calls apply_fix"]
    B -->|"TrueForge pauses at tool approval<br/>_extract_paused_proposal (trueforge_adapter.py:885-952)"| C["3. Gateway worker_trueforge (gateway/app.py:1478-1540)"]
    C -->|"Binds incident_id & proposal_id;<br/>persists AWAITING_HUMAN_APPROVAL + pending approval<br/>to data/gateway_state.db"| D["4. Human Approval Boundary (CURRENT STATE)"]
    D -->|"POST decide_approval (gateway/app.py:2616-2745)<br/>+ decide_approval_atomic (storage/gateway_store.py:648-692)"| E{"Decision?"}
    E -->|"reject"| F["submit_tool_approval(allow=False)<br/>-> Incident ESCALATED (no apply_fix)"]
    E -->|"approve (live gate OR is_recovered_trueforge)"| G["5. _execute_trueforge_decision (gateway/app.py:1910-2089)<br/>issue_approval_token (state.py:64-96, 300s TTL HMAC-SHA256)"]
    G -->|"execute_approved_fix_via_mcp<br/>(trueforge_adapter.py:955-1033)"| H["6. Actions MCP apply_fix (apply_fix_server.py:122-408)"]
    H -->|"Allowlist + validations.jsonl SHA-256 (<=600s)<br/>+ verify_approval_token + _APPROVAL_CONSUME_LOCK<br/>+ SQLiteApprovalStore.consume_approval<br/>+ append_jsonl_record (applied_fixes.jsonl)<br/>+ record_synthetic_state_transition"| I["7. Close TrueForge pause<br/>submit_tool_approval(allow=False, reason=op_id)<br/>(gateway/app.py:2125-2175)"]
    I -->|"run_verification_followup_turn<br/>(trueforge_adapter.py:1035+)"| J["8. verify_fix -> RESOLVED or ESCALATED/NOT_RECOVERED"]
```

---

## 2. Relevant Code References & Line Numbers

| Component | File & Lines | Responsibility |
| :--- | :--- | :--- |
| Validation record generation | [incident_intel_server.py](file:///c:/PROJECTS/Incident%20Response/incident_intel_server.py#L353-L645) | Runs deterministic allowlist/pattern/temporal checks, computes `sha256` of `f"{inc_s}\|{prop_s}\|{act_s}\|{tgt_s}\|{cid_s}"`, appends AES-256-GCM encrypted record to `validations.jsonl`. |
| TrueForge pause extraction & MCP execution | [trueforge_adapter.py](file:///c:/PROJECTS/Incident%20Response/gateway/services/trueforge_adapter.py#L885-L1045) | `_extract_paused_proposal`, `submit_tool_approval`, `execute_approved_fix_via_mcp` (Bearer `ACTIONS_MCP_TOKEN` + `apply_fix` call), `run_verification_followup_turn`. |
| Gateway approval persistence & TTL | [gateway/app.py](file:///c:/PROJECTS/Incident%20Response/gateway/app.py#L627-L633), [gateway/app.py](file:///c:/PROJECTS/Incident%20Response/gateway/app.py#L937-L985), [gateway/app.py](file:///c:/PROJECTS/Incident%20Response/gateway/app.py#L1478-L1540) | Sets `pending_approval_ttl_seconds` (`600s` in prod, `1800s` non-prod), expires stale approvals to `ESCALATED`, validates `proposal_id` format/scoping/non-reuse, persists `pending` approval. |
| Atomic decision & crash recovery | [gateway/app.py](file:///c:/PROJECTS/Incident%20Response/gateway/app.py#L2616-L2753), [gateway_store.py](file:///c:/PROJECTS/Incident%20Response/storage/gateway_store.py#L648-L692) | `decide_approval` checks `pending`, proposal match, and `AWAITING_HUMAN_APPROVAL`; `decide_approval_atomic` uses `BEGIN IMMEDIATE` SQLite update; `is_recovered_trueforge` rebuilds `paused` when `gate is None` after restart. |
| Token minting & execution orchestration | [gateway/app.py](file:///c:/PROJECTS/Incident%20Response/gateway/app.py#L1910-L2190) | `_execute_trueforge_decision` verifies `paused.incident_id == st.incident_id`, mints HMAC token, calls Actions MCP, persists `simulated_applied`, closes TrueForge pause, runs verification turn. |
| HMAC token issuance & verification | [state.py](file:///c:/PROJECTS/Incident%20Response/state.py#L64-L155) | `issue_approval_token` (300s default TTL) and `verify_approval_token` (`hmac.compare_digest`, `decision == "APPROVED"`, expiry, `approval_id`, and exact equality on 5 bound fields). |
| Actions MCP enforcement & ledger | [apply_fix_server.py](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py#L62-L88), [apply_fix_server.py](file:///c:/PROJECTS/Incident%20Response/apply_fix_server.py#L121-L408) | `resolve_enforcement_policy` (fail-closed in prod), allowlist checks, `validations.jsonl` SHA-256 + `<=600s` check, `verify_approval_token`, `_APPROVAL_CONSUME_LOCK`, `SQLiteApprovalStore.consume_approval`, encrypted `applied_fixes.jsonl` write, `record_synthetic_state_transition`. |
| Single-use SQLite approval store | [approval_store.py](file:///c:/PROJECTS/Incident%20Response/storage/approval_store.py#L21-L92) | WAL-mode `consumed_approvals.db` with `approval_id PRIMARY KEY` and `proposal_id UNIQUE`; `BEGIN IMMEDIATE` insert rejects replays via `sqlite3.IntegrityError`. |
| Synthetic state & outcome model | [outcome_model.py](file:///c:/PROJECTS/Incident%20Response/outcome_model.py#L147-L235) | Records per-incident `reverted_changes` in runtime state and evaluates post-fix metrics against `outcomes.json`. |

---

## 3. Exact Redacted Execution Payload (Workstream B)

### 3.1 Persisted Gateway State (`data/gateway_state.db`)

**`incidents` row (observed):**
- `incident_id`: `"IR-001-7d51f906a9c04c40"`
- `scenario`: `"db_conn_leak"`
- `status`: `"AWAITING_HUMAN_APPROVAL"`
- `execution_json`: `null`
- `verification_json`: `null`
- `reconciliation_required`: `0`
- `created_at`: `"2026-12-06T15:39:49.188420+00:00"`
- `updated_at`: `"2026-12-06T15:41:53.626087+00:00"`
- `confidence`: `0.98`
- `proposal_json`:
  ```json
  {
    "action_id": "PROP-IR-001-7d51f906a9c04c40-1",
    "action": "revert_config",
    "target": "registration-api",
    "change_id": "CFG-204",
    "description": "Config change CFG-204 reduced DB pool size causing HikariPool errors",
    "reason": "Config change CFG-204 reduced DB pool size causing HikariPool errors",
    "risk": "medium",
    "expected_outcome": [],
    "preconditions": [
      "Target service is running",
      "Valid prior configuration exists in version history",
      "Target change ID confirmed by deployment analyst"
    ],
    "verification_criteria": [],
    "rollback_plan": [
      "Re-apply previous configuration if reversion causes unintended regressions"
    ],
    "blast_radius": "Brief connection reset on target service (~2-5 seconds transient interruption)",
    "requires_approval": true
  }
  ```

**`approvals` row (observed):**
```json
{
  "approval_id": "APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1",
  "incident_id": "IR-001-7d51f906a9c04c40",
  "proposal_id": "PROP-IR-001-7d51f906a9c04c40-1",
  "action": "revert_config",
  "target": "registration-api",
  "change_id": "CFG-204",
  "risk": "medium",
  "blast_radius_json": "[\"registration-api\", \"Brief connection reset on target service (~2-5 seconds transient interruption)\"]",
  "status": "pending",
  "execution_mode": "trueforge",
  "decided_by": null,
  "decision_reason": null,
  "decided_at": null,
  "trueforge_session_id": "01m9605tmgdkvb04z4xkzdg8rm",
  "trueforge_turn_id": "01m9609jgxfrp6cxs17kzhjj1b",
  "trueforge_tool_call_id": "fc_00952b28-9647-4b49-a371-76d404dca806",
  "trueforge_thread_id": "main",
  "executed_tools_json": "[\"search_logs\", \"query_metrics\", \"get_deploy_history\", \"recall_similar_incidents\", \"rank_root_causes\", \"validate_proposal\", \"apply_fix\"]",
  "created_at": "2026-12-06T15:41:53.626116+00:00"
}
```

### 3.2 Persisted Validation Record (`validations.jsonl`, decrypted read-only)

```json
{
  "action": "revert_config",
  "action_id": "PROP-IR-001-7d51f906a9c04c40-1",
  "change_id": "CFG-204",
  "incident_id": "IR-001-7d51f906a9c04c40",
  "proposal_id": "PROP-IR-001-7d51f906a9c04c40-1",
  "sha256": "fd7d071c59c0738fd48cdf1e2d4d0f544da817f552237356ba4939ade01d89a3",
  "status": "passed",
  "target": "registration-api",
  "target_service": "registration-api",
  "timestamp": 1796571676.957145,
  "utc_time": "2026-12-06T15:41:16Z"
}
```

### 3.3 Expected Approval Request, Signed Claims, and Actions MCP Payload (Not Yet Executed)

- **Gateway `decide_approval` inputs** (`gateway/app.py:2616-2622`):
  `approval_id="APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1"`, `decision="approve"`, `approver="<OPERATOR_ID>"`, `reason="<OPERATOR_REASON>"`
- **Signed HMAC claims minted by `issue_approval_token`** (`state.py:77-88`):
  ```json
  {
    "approval_id": "APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1",
    "incident_id": "IR-001-7d51f906a9c04c40",
    "proposal_id": "PROP-IR-001-7d51f906a9c04c40-1",
    "action": "revert_config",
    "target_service": "registration-api",
    "change_id": "CFG-204",
    "decision": "APPROVED",
    "approver": "<OPERATOR_ID>",
    "issued_at": "<EPOCH_SECONDS>",
    "expires_at": "<EPOCH_SECONDS + 300>"
  }
  ```
  Token wire format: `<BASE64_PAYLOAD>.<REDACTED_HMAC_SHA256_SIG>` (signed with `<REDACTED_APPROVAL_SIGNING_SECRET>`).
- **Actions MCP `apply_fix` arguments** (`gateway/services/trueforge_adapter.py:979-991`):
  ```json
  {
    "incident_id": "IR-001-7d51f906a9c04c40",
    "proposal_id": "PROP-IR-001-7d51f906a9c04c40-1",
    "action": "revert_config",
    "target": "registration-api",
    "target_service": "registration-api",
    "change_id": "CFG-204",
    "reason": "Config change CFG-204 reduced DB pool size causing HikariPool errors",
    "approval_token": "<REDACTED_HMAC_TOKEN>"
  }
  ```
  HTTP headers: `Authorization: Bearer <REDACTED_ACTIONS_MCP_TOKEN>`, optional `X-Request-ID`.

---

## 4. Field-by-Field Binding Analysis

| Field | Persisted Gateway (`incidents` / `approvals`) | Validation Ledger (`validations.jsonl`) | Signed HMAC Claims (`state.py:77-88`) | Actions MCP `apply_fix` Args | Binding Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `incident_id` | `IR-001-7d51f906a9c04c40` | `IR-001-7d51f906a9c04c40` | `IR-001-7d51f906a9c04c40` | `IR-001-7d51f906a9c04c40` | **Identical** across all 4 layers; verified via SHA-256 + `verify_approval_token`. |
| `proposal_id` / `action_id` | `PROP-IR-001-7d51f906a9c04c40-1` | `PROP-IR-001-7d51f906a9c04c40-1` | `PROP-IR-001-7d51f906a9c04c40-1` | `PROP-IR-001-7d51f906a9c04c40-1` | **Identical** across all 4 layers; `UNIQUE` in `consumed_approvals.db`. |
| `approval_id` | `APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1` | `N/A` (not created yet) | `APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1` | Extracted from verified token (`apply_fix_server.py:299`) | **Identical** between Gateway and HMAC claims; `PRIMARY KEY` in `consumed_approvals.db`. |
| `action` | `revert_config` | `revert_config` | `revert_config` | `revert_config` | **Identical**; verified against allowlist, SHA-256, and HMAC claims. |
| `target` / `target_service` | `target: registration-api` | `target` & `target_service`: `registration-api` | `target_service: registration-api` | `target` & `target_service`: `registration-api` | **Transformed/aliased** (`target` -> `target_service` in HMAC; both passed to `apply_fix` where `eff_target = target_service or target`). |
| `change_id` | `CFG-204` | `CFG-204` | `CFG-204` | `CFG-204` | **Identical** across all 4 layers; verified via SHA-256 and HMAC claims. |
| `reason` | `"Config change CFG-204 reduced DB pool size causing HikariPool errors"` | `N/A` | `N/A` (not in HMAC claims) | Same string (`paused.reason`) | **Unbound in HMAC/validation**; audit/display string only. |
| `paused` object (post-restart) | Reconstructed from `approvals` + `st.proposed_remediation.reason` | `N/A` | `N/A` | Uses `paused.*` | **Independently reconstructed** in `_recovered_worker` (`gateway/app.py:2693-2707`) when `gate is None`. |
| `db.pool.max_connections` (`10` -> `50`) | `UNKNOWN` (not in `proposal_json` or `approvals`) | `UNKNOWN` (not in `validations.jsonl`) | `UNKNOWN` (not in HMAC claims) | `UNKNOWN` (not in `apply_fix` args) | **Not transmitted or checked** at execution time; only `change_id="CFG-204"` is bound. |

---

## 5. Security Test Matrix (12 Cases — Workstream C)

> [!NOTE]
> In this read-only audit, `pytest -q tests/security_tests/test_approval_replay.py` was executed and **2 passed in 4.77s**. `tests/test_approval_bridge.py` and `tests/test_validation_enforcement.py` failed pytest collection in this Python 3.10 / Pydantic 2.9 environment due to a FastMCP decorator annotation error on `evidence_mcp_server.py:175` (`PydanticUserError`), so those and other test files were **not executed** in this session; their coverage below is documented from code inspection and test definitions.

| # | Security Case | Relevant Implementation | Existing Regression Test | Proven By | Remaining Uncertainty |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Replay of same `approval_id` / `approval_token` | `storage/approval_store.py:21-92`, `apply_fix_server.py:317-370` | `tests/security_tests/test_approval_replay.py::test_separate_store_instances_enforce_atomic_single_use`, `tests/test_approval_bridge.py::test_expired_and_replayed_approval_rejected` | **Code + Test (replay test passed)** | `test_approval_bridge.py` not executed in this session due to FastMCP collection error. |
| 2 | Expired `approval_token` / expired pending approval TTL | `state.py:99-155` (300s token TTL), `gateway/app.py:937-985` (600s prod / 1800s non-prod TTL) | `tests/test_validation_enforcement.py::test_approval_binding_expiry_and_replay_enforced`, `tests/test_closing_checks_245_247_248.py::test_d_approval_decision_racing_with_ttl_expiry_returns_409_and_never_applies_fix` | **Code** | Not executed in this session; **live pending approval is near its 600s prod TTL**. |
| 3 | Tampered HMAC signature / forged token | `state.py:99-155` (`hmac.compare_digest`) | `tests/test_adversarial_security.py::test_14_apply_fix_server_approval_enforcement_all_7_cases` | **Code** | Not executed in this session; relies on `APPROVAL_SIGNING_SECRET` strength/isolation. |
| 4 | Cross-incident reuse (`incident_id` mismatch) | `state.py:141-153`, `apply_fix_server.py:231`, `gateway/app.py:1479-1485, 1963-1965` | `tests/test_adversarial_security.py::test_10_cross_incident_and_cross_proposal_validation_reuse_blocked`, `tests/test_approval_bridge.py::test_bridge_rejects_different_proposal_and_incident` | **Code** | Not executed in this session. |
| 5 | Cross-proposal reuse (`proposal_id` mismatch) | `state.py:141-153`, `apply_fix_server.py:231`, `storage/approval_store.py:32` (`UNIQUE`), `gateway/app.py:2656-2660` | `tests/test_adversarial_security.py::test_11_strict_approval_binding_replay_and_replanning` | **Code** | Not executed in this session. |
| 6 | Action / target / `change_id` mismatch | `state.py:145-153`, `apply_fix_server.py:233, 288-297` | `tests/test_validation_enforcement.py::test_refusal_for_different_action`, `test_refusal_for_different_change_id` | **Code** | Not executed in this session. |
| 7 | Concurrent `decide_approval` requests | `gateway/app.py:2631`, `storage/gateway_store.py:659-684` (`BEGIN IMMEDIATE` + `WHERE status = 'pending'`) | `tests/test_gateway_crash_recovery.py::test_08_concurrent_approval_requests_only_one_succeeds`, `test_13_cross_process_concurrent_approval_only_one_wins` | **Code** | Not executed in this session. |
| 8 | Concurrent `apply_fix` / MCP replay race | `apply_fix_server.py:50, 317-370` (`_APPROVAL_CONSUME_LOCK` + SQLite `BEGIN IMMEDIATE`) | `tests/security_tests/test_approval_replay.py::test_concurrent_workers_cannot_replay_same_token`, `tests/test_approval_bridge.py::test_concurrent_replay_attempts_strictly_single_use` | **Code + Test (2 passed in `test_approval_replay.py`)** | `test_approval_bridge.py` not executed in this session. |
| 9 | Direct MCP bypass (`apply_fix` called without Gateway approval) | `apply_fix_server.py:62-88, 285-297`, Bearer `ACTIONS_MCP_TOKEN` | `tests/test_adversarial_security.py::test_03_direct_apply_fix_blocked_without_validation_under_enforce`, `tests/test_mcp_security.py::test_actions_mcp_sse_and_streamable_http_auth` | **Code** | Not executed in this session; if an attacker holds both `ACTIONS_MCP_TOKEN` and `APPROVAL_SIGNING_SECRET`, Gateway is bypassed. |
| 10 | Unvalidated or stale validation (`>600s`) | `apply_fix_server.py:164-283` (SHA-256 match + `age_seconds <= 600` + `passed`/`warning`) | `tests/test_validation_enforcement.py::test_refusal_with_no_record`, `test_refusal_for_stale_record`, `test_refusal_after_failed_record` | **Code** | Not executed in this session; **600s limit actively threatens this pending approval**. |
| 11 | Gateway restart / crash recovery | `gateway/app.py:2645-2745` (`is_recovered_trueforge` rebuilds `paused` from DB) | `tests/test_gateway_crash_recovery.py::test_01_restart_preserves_pending_approval_and_allows_decision`, `test_03_04_05_06_crash_after_mcp_and_verification_recovery_never_replays_apply_fix` | **Code + Live State** (services currently DOWN; DB persisted) | Not executed in this session; `_recovered_worker` assumes `st.proposed_remediation` matches `approvals` row (checked at `gateway/app.py:2656`). |
| 12 | Reject decision (`decision="reject"`) | `gateway/app.py:1922-1961` (`submit_tool_approval(allow=False)`, `ESCALATED`, returns before token/MCP) | `tests/test_approval_bridge.py::test_trueforge_deny_issues_no_token_and_blocks_execution` | **Code** | Not executed in this session. |

---

## 6. Proposal Consistency Findings for `CFG-204` / `revert_config` (Workstream D)

1. **Scenario Ground Truth ([deploys.json](file:///c:/PROJECTS/Incident%20Response/data/incidents/db_conn_leak/deploys.json)):**
   - `CFG-204` (`type: config_change`, `service: registration-api`, `environment: production`, `timestamp: 2026-11-20T08:58:00Z`, Jira `OPS-1142`) changed `db.pool.max_connections` from **`old: 50`** to **`new: 10`**.
2. **Outcome Model ([outcomes.json](file:///c:/PROJECTS/Incident%20Response/data/incidents/db_conn_leak/outcomes.json)):**
   - `action: "revert_config"` + `change_id: "CFG-204"` maps to `post_fix_value: 0.35` (`error_rate_pct`, threshold `2.0`, `verdict: "recovered"`).
3. **Consistency & Handler Check:**
   - `revert_config` on `registration-api` with `change_id="CFG-204"` is consistent with `deploys.json` and `outcomes.json`, and `proposal_json` includes rollback guidance (`"Re-apply previous configuration if reversion causes unintended regressions"`, i.e., back to `10`).
   - **Finding:** Neither `validate_proposal` (`incident_intel_server.py`), `apply_fix` (`apply_fix_server.py`), nor `record_synthetic_state_transition` (`outcome_model.py:147-209`) inspects or asserts the live config parameter/value (`db.pool.max_connections == 10` -> `50`). `apply_fix` only verifies allowlists, `validations.jsonl` binding, and HMAC claims for `(incident_id, proposal_id, action, target_service, change_id)`, then appends `CFG-204` to `reverted_changes` in synthetic per-incident state.
4. **Operational Timing Risk (Observed Live):**
   - `validations.jsonl` record timestamp: `2026-12-06T15:41:16Z` (`1796571676.957145`).
   - `approvals.created_at`: `2026-12-06T15:41:53.626116+00:00`.
   - Audit time: `2026-12-06T15:47:13Z` (`~357s` elapsed).
   - Because `apply_fix_server.py:266` enforces a **`600s`** validation age limit (expiring at `15:51:16Z`) and `gateway/app.py:631` defaults `pending_approval_ttl_seconds` to **`600s`** in production mode (expiring at `15:51:53Z`), and all services (`:8000`, `:8790`-`:8793`) are currently DOWN, any approval submitted after `15:51:16Z` will fail validation freshness or TTL expiry.

---

## 7. Confirmed Protections, Uncertainties, Prioritized Fixes, and Determination

### Confirmed Protections
- **Fail-closed production enforcement** (`apply_fix_server.py:62-88`): validation and approval enforcement cannot be disabled in production mode.
- **Cryptographic 5-tuple binding** (`state.py:64-155`, `apply_fix_server.py:231-238`): `incident_id`, `proposal_id`, `action`, `target_service`, and `change_id` are bound in both `validations.jsonl` SHA-256 and the HMAC-SHA256 approval token.
- **Atomic single-use consumption** (`storage/approval_store.py:21-92`, `apply_fix_server.py:317-370`): `_APPROVAL_CONSUME_LOCK` + WAL SQLite `BEGIN IMMEDIATE` (`PRIMARY KEY (approval_id)`, `UNIQUE (proposal_id)`) prevents replay and concurrent execution.
- **Atomic Gateway decisioning** (`storage/gateway_store.py:648-692`): prevents duplicate or racing `approve`/`reject` transitions.

### Vulnerabilities & Uncertainties
1. **Validation/Approval 600s Window vs. Human Review Time (High operational impact):** `validations.jsonl` (`600s`) and Gateway production pending TTL (`600s`) will expire `IR-001-7d51f906a9c04c40` at `15:51:16Z` / `15:51:53Z` even while services are stopped for review.
2. **No Target State Pre-Check in `apply_fix` (Medium for real infra, Low for current synthetic mode):** `apply_fix` does not verify `db.pool.max_connections == 10` before applying `CFG-204` reversion.
3. **`reason` Not Bound in HMAC Claims (Low):** `reason` is cosmetic and not integrity-protected by the HMAC token.
4. **Test Environment Collection Issue (Audit gap):** `tests/test_approval_bridge.py` and `tests/test_validation_enforcement.py` could not be collected under global Python 3.10 / Pydantic 2.9 due to FastMCP's `evidence_mcp_server.py:175` decorator error.

### Prioritized Recommended Fixes
1. **P1:** Align human approval TTL (`AEGIS_PENDING_APPROVAL_TTL_SECONDS`) and `apply_fix_server.py` validation age limit (or allow Gateway-triggered re-validation upon approval when `status == 'pending'`), so human operators are not locked out after 10 minutes.
2. **P2:** Pass and assert pre-change config expectations (e.g., `expected_current_value`, `target_value`) in real non-synthetic config handlers before `revert_config` executes.
3. **P3:** Pin or fix the FastMCP/Pydantic annotation compatibility in `evidence_mcp_server.py` so the full security test suite collects cleanly in Python 3.10.

### Final Determination
**`SAFE WITH CONDITIONS`**

The approval-to-execution cryptographic binding, single-use replay protection, and fail-closed enforcement are sound and intact. Authorizing `APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1` is safe **only under the following conditions**:
1. Services are started and the operator approves **before `2026-12-06T15:51:16Z`** (within the 600s validation window); otherwise, the incident will cleanly fail closed / expire and a fresh incident run will be required.
2. Operator understands `apply_fix` is a **simulated** remediation (`reverted_changes` state transition) that validates `change_id="CFG-204"` without inspecting live `db.pool.max_connections`.

---

## 8. Final Integrity Check (Workstream E)

Verified read-only at completion of audit:
- `data/gateway_state.db` (`incidents`): `IR-001-7d51f906a9c04c40` remains `AWAITING_HUMAN_APPROVAL`, `execution_json = null`, `verification_json = null`, `updated_at = 2026-12-06T15:41:53.626087+00:00`.
- `data/gateway_state.db` (`approvals`): `APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1` remains `pending`, `decided_by = null`, `decision_reason = null`, `decided_at = null`.
- `validations.jsonl`: `1280756` bytes, `sha256: 808da629eb7644eba8c6eaf4a4fbb621d7202779596d849f350aed90ea7439ad` (unchanged).
- `applied_fixes.jsonl`: `69989` bytes, `sha256: 3b650612643f71ae110ecbcb4057b35ec5cd8a1eb38a454dc157933095557e93`, `0` records for `IR-001-7d51f906a9c04c40` (unchanged).
- `consumed_approvals.db`: `10` total rows, `0` rows matching `APR-IR-001-7d51f906a9c04c40-PROP-IR-001-7d51f906a9c04c40-1` or `PROP-IR-001-7d51f906a9c04c40-1` (unchanged).
