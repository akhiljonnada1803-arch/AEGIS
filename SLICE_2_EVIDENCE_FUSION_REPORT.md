# AEGIS – Slice 2: Evidence Fusion Normalization (`SLICE_2_EVIDENCE_FUSION_REPORT.md`)

**Date:** 2026-11-27  
**Scope:** Incident-type normalization in `agents/evidence_fusion.py` (no unrelated modules, frontend, gateway topology, or Git branch/commit changes).

---

## 1. Root Cause

`gateway/app.py` (and `web/server.py`) discover scenario names from directory names under `data/incidents/`, producing capitalized `incident_type` values such as `"Apache"` and `"SSH"`, whereas `KNOWN_HYPOTHESIS_TEMPLATES` in `agents/evidence_fusion.py` keys templates by lowercase identifiers (`"apache"`, `"ssh"`, `"db_conn_leak"`, `"bad_deploy"`, `"memory_leak"`, `"decoy_deploy"`, `"retry_path"`).  
Because `fuse_and_rank_evidence()` performed a case-sensitive dictionary lookup (`KNOWN_HYPOTHESIS_TEMPLATES.get(incident_type)`) and a case-sensitive `incident_type == "db_conn_leak"` heuristic check, capitalized or whitespace-padded `incident_type` inputs failed to match diagnostic templates and returned `"insufficient_evidence"`.

---

## 2. Files Inspected

- `agents/evidence_fusion.py`
- `tests/test_incident_agent.py`
- `tests/test_failure_investigation.py`

---

## 3. Files Modified

- `agents/evidence_fusion.py`
- `tests/test_evidence_fusion_normalization.py` (added)
- `SLICE_2_EVIDENCE_FUSION_REPORT.md` (added)

---

## 4. Implementation Details

Added a single centralized normalization helper in `agents/evidence_fusion.py`:

```python
def normalize_incident_type(incident_type: Optional[str]) -> str:
    """Normalize incident_type for internal template lookups without mutating caller metadata."""
    if not isinstance(incident_type, str):
        return ""
    return incident_type.strip().lower()
```

Updated `fuse_and_rank_evidence()`:
- Computes `normalized_type = normalize_incident_type(incident_type)` without mutating caller metadata.
- Looks up `KNOWN_HYPOTHESIS_TEMPLATES.get(normalized_type)`.
- Uses `normalized_type == "db_conn_leak"` for the `H3`/`H4` traffic-spike heuristic check.
- Preserves `"insufficient_evidence"` return for unknown, empty, whitespace-only, or `None` incident types without silently falling back to unrelated templates.

---

## 5. Tests Added

Created `tests/test_evidence_fusion_normalization.py` with 5 tests:
1. `test_normalize_incident_type_variants`: verifies `"Apache"`, `"apache"`, `"APACHE"`, `"  Ssh  "`, `"SSH"`, `"DB_CONN_LEAK"`, `""`, `"   "`, and `None`.
2. `test_apache_case_variants_produce_identical_fusion`: verifies `"Apache"`, `"APACHE"`, `"  aPaChE "` match `"apache"` (`H1`, identical confidence, `revert_config`).
3. `test_ssh_case_variants_produce_identical_fusion`: verifies `"SSH"`, `"Ssh"`, `"  sSh "` match `"ssh"` (`H1`, identical confidence, `revert_config`).
4. `test_db_conn_leak_mixed_case_preserves_heuristic_checks`: verifies `"DB_CONN_LEAK"` produces identical hypothesis ID and confidence to `"db_conn_leak"`.
5. `test_unknown_and_missing_incident_types_do_not_fallback`: verifies `"unknown_scenario"`, `"kafka_lag"`, `""`, `"   "`, and `None` return `([], None, "insufficient_evidence", ...)`.

---

## 6. Test Execution Results

1. **Normalization Unit Tests:**
   ```powershell
   $env:ENFORCE_VALIDATION="1"; python -m unittest tests.test_evidence_fusion_normalization -v
   ```
   **Result:** **5/5 passed** (`1.190s`, `OK`).

2. **Full Python Suite (`ENFORCE_VALIDATION=1`):**
   ```powershell
   $env:ENFORCE_VALIDATION="1"; python -m unittest discover -s tests -p "test_*.py"
   ```
   **Result:** **151/151 passed** (`48.782s`, `OK`) — up from `146/146`.

---

## 7. Regression Results

Zero regressions across all 146 prior tests (including Apache/SSH E2E tests, `test_failure_investigation.py`, adversarial security, approval bridge, gateway API, and v2 architecture tests).

---

## 8. Security Considerations

- Normalization is applied strictly to internal template/heuristic key lookups; it does not alter evidence provenance, inflate confidence, bypass `validate_proposal` / `apply_fix` authorization, or suppress escalation on unknown/insufficient evidence.

---

## 9. Remaining Integration Issues (Out of Scope for Slice 2)

1. Missing `"apache-service"` and `"ssh-service"` nodes/edges in `gateway/app.py` (`INFRASTRUCTURE_NODES` / `INFRASTRUCTURE_EDGES`).
2. Frontend/backend API alignment between Rohit's `web/` light-theme UI and `gateway/app.py` (`frontend/`).
