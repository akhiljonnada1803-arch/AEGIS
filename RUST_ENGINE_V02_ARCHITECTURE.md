# AEGIS Rust Engine v0.2 — Phase 0: Proposed Architecture

**Status:** Implemented in v0.2 (Feature-flagged, default OFF)  
**Feature Flag:** `AEGIS_USE_RUST_LEDGER_INDEX=0` (disabled by default; independent of `AEGIS_USE_RUST_ENGINE`)  
**Scope:** Read-only JSONL streaming filter & multi-factor invalidated index (`len`, `modified_ns`, file `identity`, `edge_hash` head+tail sample, post-read verification, atomic `Arc` swap) for plaintext `validations.jsonl` and `applied_fixes.jsonl` lookups.

---

## 1. Architectural Principles & Security Boundaries

1. **Read-Only Rust Boundary:** Rust **never** writes to `validations.jsonl`, `applied_fixes.jsonl`, or `consumed_approvals.db`. All writes remain in Python (`append_jsonl_record`, `SQLiteApprovalStore`).
2. **Non-Negotiable Security Preservation:**
   - **HMAC approval tokens** (`state.py:verify_approval_token`) remain 100% in Python.
   - **SQLite single-use approval consumption** (`storage/approval_store.py`) remains 100% in Python.
   - **SHA-256 validation binding** (`apply_fix_server.py`) remains enforced in Python (Rust may pre-filter candidate records by `(incident_id, proposal_id)` or return matching records, and Python still verifies `rec_sha == expected_sha`, staleness `<= 600s`, and `rec_status in ("passed", "warning")`).
   - **`PrivacyGateway`, `ALLOWED_ACTIONS`, `ALLOWED_TARGETS`, and append-only audit semantics** remain untouched.
3. **Encryption-at-Rest Compatibility (`AEGIS_ENCRYPT_AT_REST=1`):**
   - If `AEGIS_ENCRYPT_AT_REST=1`, `AEGIS_STRICT_ENCRYPTED_READ=1`, or any line contains an `AES-256-GCM` envelope (`"alg":"AES-256-GCM"`), Rust returns an explicit fallback signal (`encrypted_envelope_detected`) and Python immediately falls back to `read_jsonl_records()`.
4. **Zero New Databases or Microservices:** All indexing lives in-process inside `aegis_rust_engine` (no external daemon, no SQLite sidecar, no Redis).

---

## 2. Proposed Rust-Python Interface

```
apply_fix_server.py / incident_intel_server.py
  │
  ├─ if AEGIS_USE_RUST_LEDGER_INDEX != "1" or AEGIS_ENCRYPT_AT_REST == "1":
  │      └─> Python read_jsonl_records() (canonical path)
  │
  └─ if AEGIS_USE_RUST_LEDGER_INDEX == "1":
         ├─> try aegis_rust_engine.find_validation_records(vpath, incident_id, proposal_id)
         ├─> try aegis_rust_engine.check_applied_fix_exists(fpath, proposal_id, approval_id)
         ├─> try aegis_rust_engine.find_applied_fix_by_operation(fpath, operation_id)
         └─> on ImportError / EncryptedEnvelope / ParseError / RuntimeError:
                 └─> log warning & fall back to Python read_jsonl_records()
```

### 2.1 Index Design & Stale-Index Prevention
- **Index Key:** Canonicalized file path (`PathBuf`).
- **Freshness Validator:** `(file_len_bytes, modified_time_ns)` checked via `std::fs::metadata()` before every lookup.
- **Invalidation Rules:**
  - If `file_len` or `modified_time_ns` changed (e.g., new record appended, file truncated/rotated, or replaced), the cached index for that path is **immediately discarded and rebuilt** (or incrementally extended if `file_len > prev_len` and prefix hash/inode matches — simplest safe v0.2 rule: full rebuild on any `(len, mtime)` mismatch).
  - If `metadata()` fails or file does not exist, evict cache entry and return empty / file-not-found matching Python semantics.
- **Concurrency:** `Mutex<HashMap<PathBuf, LedgerIndex>>` or `RwLock` around the in-memory index cache; `metadata()` + lookup is fast and never holds `_APPROVAL_CONSUME_LOCK` during Python dict allocations.
- **Memory Guardrails:** Enforce `MAX_INDEX_FILE_BYTES` (e.g., `128 MiB`) and `MAX_INDEXED_FILES` (e.g., `16` paths) with LRU/clear eviction so the index cannot grow unboundedly.

---

## 3. Recommended Implementation Scope (v0.2)

1. `rust_engine/src/ledger_index.rs` — Read-only `BufReader` streaming scanner + `(len, mtime_ns)`-validated in-memory index for:
   - `find_validation_records(path, incident_id, proposal_id) -> Vec<PyDict>`
   - `check_applied_fix_exists(path, proposal_id, approval_id) -> bool`
   - `find_applied_fix_by_operation(path, operation_id) -> Option<PyDict>`
2. `rust_engine/src/lib.rs` — Expose the 3 PyO3 functions under `python` feature gate.
3. `apply_fix_server.py` & `incident_intel_server.py` — Feature-flagged bridge (`AEGIS_USE_RUST_LEDGER_INDEX=0` default) with fail-safe fallback to `read_jsonl_records()`.

---

## 4. Risk Assessment

| Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- |
| **Stale index after concurrent append** | Medium | High (missed replay or missed validation) | Validate `(file_len, mtime_ns)` on every call; rebuild on any mismatch; keep `SQLiteApprovalStore` as authoritative replay barrier. |
| **Filesystem timestamp granularity (`mtime` coarse on some FS)** | Low/Medium | Medium | Pair `mtime_ns` with `file_len_bytes` (append-only ledgers always change byte length on write). |
| **Encrypted JSONL (`AEGIS_ENCRYPT_AT_REST=1`)** | Medium | High | Detect `"AES-256-GCM"` / `"wrapped_dek"` and immediately fall back to Python `read_jsonl_records()`. |
| **Malformed JSONL line** | Low | Medium | Match Python `json.loads` fail-closed behavior (`ValueError` -> Python fallback handles exact error). |

---

## 5. Planned Test Matrix for v0.2

Before enabling `AEGIS_USE_RUST_LEDGER_INDEX` in any environment, implement automated tests covering:
1. **Python/Rust Behavioral Parity:** Identical return values and rejection reasons across `apply_fix_server.py` and `incident_intel_server.py` (`=0` vs `=1`).
2. **Empty & Malformed JSONL:** Empty files, trailing blank lines, corrupted JSON lines (verify fail-closed parity).
3. **Missing Files:** Non-existent `validations.jsonl` / `applied_fixes.jsonl`.
4. **Unicode:** Non-ASCII `reason`, `approver`, or `incident_id` fields.
5. **Large Files:** `10,000` and `100,000` record ledgers with `psutil` RSS verification.
6. **Duplicate Records:** Duplicate `proposal_id`, duplicate `approval_id`, and multiple matching validation records (verifying `matching_records[-1]` latest-record semantics).
7. **Concurrent Reads & Writes:** `ThreadPoolExecutor` racing `append_jsonl_record` with Rust index lookups.
8. **File Updates & Stale-Index Prevention:** Append new record, verify immediate visibility; truncate/replace file, verify index invalidation.
9. **Security-Boundary Preservation:** Verify `AEGIS_ENCRYPT_AT_REST=1` falls back cleanly, HMAC verification and `SQLiteApprovalStore` still block replays, and Rust never writes to any ledger.
