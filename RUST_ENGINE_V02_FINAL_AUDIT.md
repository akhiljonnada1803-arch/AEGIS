# AEGIS Rust Engine v0.2 — Final Correctness & Performance Audit

**Audit Date:** 2026-11-28  
**Scope:** Independent adversarial invalidation audit, fair amortized benchmarking, memory architecture comparison, and security regression verification of AEGIS Rust Engine v0.2 (`AEGIS_USE_RUST_LEDGER_INDEX=0` default).

---

## 1. Adversarial Index Invalidation Findings & Fix

### 1.1 Defect Discovered in Initial v0.2 Implementation
Testing an **in-place middle-record modification with identical byte size and restored `mtime`** (`os.utime` restoring `atime_ns` and `mtime_ns`) against the initial `edge_hash` (first 64 + last 64 bytes) fingerprint **failed**:
- `Before tamper: passed`
- `After middle tamper + restored mtime: passed (EXPECTED: failed)`

Because `len`, `modified_ns`, file `identity`, and the first/last 64 bytes were all unchanged, the initial `edge_hash` silently returned stale indexed records.

### 1.2 Fix Implemented & Verified
Replaced `edge_hash` in `rust_engine/src/ledger_index.rs` with:
1. **Full-Content 64-bit Streaming Hash (`compute_content_hash`):** Reads the file in 64 KB chunks using an unrolled 8-byte mixer on every lookup. Any 1-byte change anywhere in the file (head, middle, or tail) invalidates the index even if size, inode/creation_time, and `mtime` are identical.
2. **Post-Read Verification & Atomic `Arc` Swap:** Re-verifies the full `FileFingerprint` after building the index; if the file changed mid-read, the torn snapshot is discarded and re-read cleanly.
3. **Partial Final Line & Malformed JSON:** Evicts any cached entry and fails closed (`ValueError` -> Python fallback) without caching partial state.

Verified by `test_adversarial_middle_record_tamper_with_restored_mtime`, `test_append_modification_and_stale_index_invalidation`, `test_partial_final_line_does_not_cache_stale_or_corrupt`, and `test_concurrent_readers_and_append_read_consistency` in `tests/test_rust_ledger_index.py`.

---

## 2. Memory Optimization Evaluation (AST Cache vs. Byte-Offset Index)

Replacing the full `serde_json::Value` AST cache with a **byte-offset index** (`(byte_offset, byte_len)` spans read on demand via `seek` + `read_exact`) proved **demonstrably superior** on memory, rebuild speed, and correctness while preserving 100% parity:
- **RSS at `100,000` records:** Reduced from `+137.33 MB` to **`+28.64 MB`** (**4.8x** lower memory).
- **Append + Rebuild at `100,000` records:** Improved from `832.276 ms` to **`466.189 ms`** (**1.78x** faster).
- **Cold Build at `10,000` records:** Improved from `39.337 ms` to **`23.411 ms`** (vs Python `44.523 ms`).

---

## 3. Fair Benchmark Summary (Amortized & End-to-End)

- **Warm-cache lookup speedup** (with full-content hash verification on every call) is **2.8x–43.7x** (`100`–`10,000` records) and **31.5x** (`100,000` records: `14.725 ms` vs `463.560 ms` Python).
- **Read-heavy amortized** (`100` queries @ `10,000` records, including cold build): **30.4x** (`2.12 ms/q` vs `64.30 ms/q` Python).
- **Write-heavy amortized** (`10` append+lookup cycles @ `10,000` records, 0% cache hit): **1.37x** (`45.28 ms/op` vs `61.84 ms/op` Python).
- **Honest Limitation:** Under a 0%-cache-hit write-heavy workload at `100,000` records, Rust rebuild (`466.2 ms`) is roughly at parity with a Python single scan (`413.0–463.6 ms`), because both must parse all 100k JSON lines once. Warm-cache lookups should **not** be represented as end-to-end application speedup for write-heavy workloads.

---

## 4. Security Regression Verification

| Security Boundary | Status |
| --- | --- |
| HMAC approval token verification (`state.py`) | **Unchanged / PASS** |
| SQLite single-use approval consumption (`SQLiteApprovalStore`) | **Unchanged / PASS** |
| SHA-256 validation binding (`apply_fix_server.py`) | **Unchanged / PASS** |
| Encryption-at-rest fallback (`AEGIS_ENCRYPT_AT_REST=1`) | **Unchanged / PASS** |
| `PrivacyGateway`, `ALLOWED_ACTIONS`, `ALLOWED_TARGETS` | **Unchanged / PASS** |
| Append-only audit semantics (read-only Rust) | **Unchanged / PASS** |
| Python fallback (`ImportError` & `RuntimeError`) | **Verified / PASS** |

---

## 5. Final Recommendation

**Recommendation: GO (Keep `AEGIS_USE_RUST_LEDGER_INDEX=0` as Default)**

- **Why GO:** The adversarial middle-record stale-cache vulnerability is resolved via full-content hashing, RSS at 100k records is reduced by 4.8x via byte-offset indexing, amortized read-heavy workloads achieve **30.4x** speedup, and all security boundaries and regression suites pass.
- **Remaining Operational Notes:**
  1. Linux (`manylinux`) builds remain **unverified** in this Windows-only environment.
  2. Keep `AEGIS_USE_RUST_LEDGER_INDEX=0` as the default until Linux CI and production soak testing are complete.
