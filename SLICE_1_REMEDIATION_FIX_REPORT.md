# AEGIS – Slice 1: Remediation Target Correction (`SLICE_1_REMEDIATION_FIX_REPORT.md`)

**Date:** 2026-11-27  
**Scope:** Slice 1 backend remediation target fix in `apply_fix_server.py` (no frontend, evidence fusion, gateway topology, or Git branch/commit changes).

---

## 1. Root Cause

During the merge of `feat/uiux-redesign-datasets` into `main`, `apply_fix_server.py` ended up with **two consecutive `ALLOWED_TARGETS` assignments** (lines 39–45 and line 46).  
Line 46 (`ALLOWED_TARGETS = {"checkout-api", "registration-api", "notification-service"}`) immediately overwrote lines 39–45, dropping `"apache-service"` and `"ssh-service"`. Consequently, `apply_fix()` rejected valid approved remediations for Apache (`IR-007`) and SSH (`IR-008`) with `"Unknown target: apache-service"` / `"Unknown target: ssh-service"`, causing both end-to-end scenarios to escalate (`IncidentStatus.ESCALATED`) instead of closing (`IncidentStatus.CLOSED`).

---

## 2. Files Modified

- `apply_fix_server.py` (removed the duplicate overwriting `ALLOWED_TARGETS` line at line 46)
- `SLICE_1_REMEDIATION_FIX_REPORT.md` (this report)

---

## 3. Exact Code Changes

```diff
 ALLOWED_TARGETS = {
     "checkout-api",
     "registration-api",
     "notification-service",
     "apache-service",
     "ssh-service",
 }
-ALLOWED_TARGETS = {"checkout-api", "registration-api", "notification-service"}
 _APPROVAL_CONSUME_LOCK = threading.Lock()
```

Preserved unchanged in `apply_fix_server.py`:
- `_APPROVAL_CONSUME_LOCK` and `SQLiteApprovalStore.consume_approval()`
- `ALLOWED_ACTIONS = {"revert_config", "rollback_deploy", "restart_service", "scale_down"}`
- `ENFORCE_VALIDATION=1` SHA-256 incident/proposal/action/target/change binding checks
- `ENFORCE_APPROVAL_TOKEN=1` HMAC-SHA256 `verify_approval_token()` checks
- `BearerAuthMiddleware` and fail-closed persistence via `append_jsonl_record()`

---

## 4. Tests Executed

1. **Apache & SSH Integration Tests:**
   ```powershell
   $env:ENFORCE_VALIDATION="1"
   python -m unittest tests.test_incident_agent.TestIncidentResponseAgent.test_e2e_apache_scenario tests.test_incident_agent.TestIncidentResponseAgent.test_e2e_ssh_scenario -v
   ```
2. **Full Python Regression, Security, Cost, Approval & Gateway Suite:**
   ```powershell
   $env:ENFORCE_VALIDATION="1"
   python -m unittest discover -s tests -p "test_*.py"
   ```

---

## 5. Before / After Test Results

| Test Run | Before Fix | After Fix |
| :--- | :--- | :--- |
| **Apache E2E (`test_e2e_apache_scenario`)** | **FAIL** (`IncidentStatus.ESCALATED != IncidentStatus.CLOSED`) | **PASS** (`ok`, `0.793s` combined) |
| **SSH E2E (`test_e2e_ssh_scenario`)** | **FAIL** (`IncidentStatus.ESCALATED != IncidentStatus.CLOSED`) | **PASS** (`ok`, `0.793s` combined) |
| **Full Python Suite (`ENFORCE_VALIDATION=1`)** | **144/146 passed, 2 failed** (`59.274s`) | **146/146 passed, 0 failed** (`58.034s`, `OK`) |

---

## 6. Security Verification

- **Authorized Targets:** Only the 5 explicitly allowlisted targets (`checkout-api`, `registration-api`, `notification-service`, `apache-service`, `ssh-service`) are permitted by `ALLOWED_TARGETS`.
- **Unauthorized Targets & Actions:** Unrecognized targets/actions continue to be rejected immediately by `apply_fix()` (`Unknown target` / `Unknown action`).
- **Approval & Validation Enforcement:** All adversarial security tests (`test_adversarial_security.py`), approval bridge tests (`test_approval_bridge.py`), atomic replay tests (`test_approval_replay.py`), and validation enforcement tests (`test_validation_enforcement.py`) passed as part of the `146/146` run under `ENFORCE_VALIDATION=1`.

---

## 7. Remaining Blockers (Out of Scope for Slice 1)

As documented in `ROHIT_FEATURE_INTEGRATION_AUDIT.md`, the following integration items remain outside Slice 1:
1. Case-sensitive `KNOWN_HYPOTHESIS_TEMPLATES.get(incident_type)` in `agents/evidence_fusion.py` when `gateway/app.py` passes capitalized directory names `"Apache"` / `"SSH"`.
2. Missing `"apache-service"` and `"ssh-service"` nodes/edges in `gateway/app.py` `INFRASTRUCTURE_NODES`.
3. Frontend/backend API alignment between Rohit's `web/` light-theme UI and `gateway/app.py` (`frontend/`).
