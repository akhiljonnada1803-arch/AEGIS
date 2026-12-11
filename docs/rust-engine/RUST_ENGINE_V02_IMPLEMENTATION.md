# AEGIS Rust Engine v0.2 — Implementation & Security Regression Report

**Status:** Implemented (Feature-flagged, default OFF: `AEGIS_USE_RUST_LEDGER_INDEX=0`)  
**Target Operations:** `find_validation_records`, `check_applied_fix_exists`, `find_applied_fix_by_operation`  
**Target Files:** `validations.jsonl`, `applied_fixes.jsonl`

---

## 1. Implementation Summary

### 1.1 Rust Layer (`rust_engine/src/ledger_index.rs` & `rust_engine/src/lib.rs`)
- **Streaming Buffered Parser:** Uses `BufReader::with_capacity(64 * 1024, &file)` and `serde_json::from_str` line-by-line without `unsafe` code.
- **Multi-Factor Freshness & Stale-Index Prevention (`FileFingerprint`):**
  1. `len: u64` (exact byte size)
  2. `modified_ns: u128` (nanosecond modification timestamp from `metadata.modified()`)
  3. `identity: Option<(u64, u64)>` (`(dev, ino)` on Unix; `(creation_time, file_attributes)` on Windows)
  4. `edge_hash: u64` (FNV-1a hash of the first 64 bytes + last 64 bytes of the file to detect same-size/coarse-mtime overwrites or appends)
  5. **Post-Read Verification & Atomic `Arc` Swap:** Recomputes `FileFingerprint` after reading; if the file changed mid-read, the torn snapshot is not cached and a clean re-read is performed. Index updates swap `Arc<LedgerIndex>` atomically under a short-lived `Mutex`.
  6. **Full-Scan / Eviction Fallback:** If `modified_ns` is unavailable, `len > 128 MiB`, or a parse/IO error occurs (including partial final lines), any cached entry is evicted and an error is returned so Python falls back cleanly without caching stale or partial state.
- **Encrypted Envelope Guard:** Detects `AES-256-GCM` envelopes (`alg`, `ciphertext`, `nonce`, `wrapped_dek`) and returns `LedgerError::EncryptedEnvelope` -> `PyValueError`, triggering immediate Python fallback.

### 1.2 Python Integration (`apply_fix_server.py` & `incident_intel_server.py`)
- **Feature Flag:** `AEGIS_USE_RUST_LEDGER_INDEX` defaults to `"0"` (`is_rust_ledger_index_enabled()`).
- **Encryption Guard (`_can_use_rust_ledger_index()`):** Explicitly disabled whenever `AEGIS_ENCRYPT_AT_REST=1` or `AEGIS_STRICT_ENCRYPTED_READ=1`.
- **Fallback:** Every Rust call site wraps `import aegis_rust_engine` and the lookup in `try/except Exception`, falling back transparently to `read_jsonl_records()`.
- **Atomicity Preserved:** Scan 3 in `apply_fix_server.py` remains **inside** `with _APPROVAL_CONSUME_LOCK:` alongside `SQLiteApprovalStore.consume_approval()` and `append_jsonl_record()`.

---

## 2. Explicit Security Regression Report

| Security Control | Status | Verification |
| --- | --- | --- |
| **HMAC Approval Token Verification (`state.py`)** | **Untouched / PASS** | `verify_approval_token()` remains 100% in Python; Rust never sees or validates HMAC tokens. |
| **SQLite Single-Use Replay Protection (`SQLiteApprovalStore`)** | **Untouched / PASS** | `consume_approval()` remains inside `_APPROVAL_CONSUME_LOCK`; verified by `test_import_and_runtime_error_fallback_with_security_regressions` and `tests/security_tests/test_approval_replay.py`. |
| **SHA-256 Validation Binding (`apply_fix_server.py`)** | **Untouched / PASS** | Rust only pre-filters candidate records by `(incident_id, proposal_id)`; Python still verifies `rec_sha == expected_sha`, `age_seconds <= 600`, and `rec_status in ("passed", "warning")`. Verified by `Bad SHA test`. |
| **Encryption at Rest (`EncryptionManager` / `KeyManager`)** | **Untouched / PASS** | Rust never receives keys or decrypts AES-GCM envelopes; `AEGIS_ENCRYPT_AT_REST=1` bypasses Rust and uses Python `EncryptedRecordStore` / `read_jsonl_records()`. |
| **`PrivacyGateway`, `ALLOWED_ACTIONS`, `ALLOWED_TARGETS`** | **Untouched / PASS** | No modifications to `security/privacy_gateway.py` or allowlists. |
| **Append-Only Audit Semantics** | **Untouched / PASS** | Rust `ledger_index.rs` opens files strictly read-only (`File::open`) and never writes to any ledger. |
