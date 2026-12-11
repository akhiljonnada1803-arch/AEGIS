# AEGIS Rust Engine v0.2 — Phase 0: JSONL Ledger Profiling & Bottleneck Analysis

**Assessment Date:** 2026-11-28  
**Scope:** Read-only profiling of AEGIS JSONL ledger operations (`validations.jsonl`, `applied_fixes.jsonl`, `mcp_audit.jsonl`), `apply_fix_server.py`, `storage/encrypted_records.py`, and `storage/approval_store.py`.  
**Policy:** Phase 0 assessment only. Zero application source code was modified. All benchmarks were executed without `tracemalloc` inside timed loops.

---

## 1. Existing JSONL Ledger Architecture & Call Sites

### 1.1 Active Ledger Files & Observed Sizes
Measured directly in `c:\PROJECTS\Incident Response\`:

| File | Current Size | Line Count | Primary Writers | Primary Readers |
| --- | ---: | ---: | --- | --- |
| `validations.jsonl` | `68,541 bytes` (~67 KB) | `187` | `agents/sandbox_runner.py`, `incident_intel_server.py` | `apply_fix_server.py` |
| `applied_fixes.jsonl` | `0 bytes` | `0` | `apply_fix_server.py` | `apply_fix_server.py`, `incident_intel_server.py`, `web/server.py` |
| `mcp_audit.jsonl` | `244,687 bytes` (~239 KB) | `789` | `mcp_client/client.py` | `mcp_client/client.py` |

*(Historical archives in `data/backups/applied_fixes_archive_*.jsonl` and `validations_archive_*.jsonl` range from `0` to `49,802 bytes`.)*

### 1.2 Every JSONL Read & Scan Identified
1. **`storage/encrypted_records.py` (`read_jsonl_records`, lines 89–113):**
   - **Linear full-file read** (`for line in fh:`) that parses every JSON line and **materializes the entire ledger into a `List[Dict[str, Any]]`** in memory before returning.
   - Transparently decrypts AES-256-GCM envelopes via `EncryptionManager` if `is_encrypted_envelope(obj)` is true.
2. **`apply_fix_server.py` (`apply_fix`, lines 113–242) — 3 Full-File Linear Scans per Remediation Call:**
   - **Scan 1 (lines 115–120):** `read_jsonl_records(fixes_log)` — linear scan of `applied_fixes.jsonl` checking `frec.get("proposal_id") == prop_s` (outside `_APPROVAL_CONSUME_LOCK`).
   - **Scan 2 (lines 130–146):** `read_jsonl_records(vpath)` — linear scan of `validations.jsonl` matching `(incident_id, proposal_id, action, target, change_id)` and verifying `rec_sha == bound_sha` (SHA-256 binding).
   - **Scan 3 (lines 230–240):** `read_jsonl_records(target_log)` — **second full linear scan** of `applied_fixes.jsonl` **inside `_APPROVAL_CONSUME_LOCK`**, checking `approval_id` and `proposal_id` replay before calling `SQLiteApprovalStore.consume_approval(...)` and `append_jsonl_record(...)`.
3. **`incident_intel_server.py` (`evaluate_outcome` / lines 613–616):**
   - `read_jsonl_records(fixes_file)` — linear scan of `applied_fixes.jsonl` looking up `operation_id` (stops at first match in Python loop, but `read_jsonl_records` already read & parsed the entire file into a list).
4. **`mcp_client/client.py` (line 481):**
   - `read_jsonl_records(self.audit_log_file)` — full read of `mcp_audit.jsonl`.
5. **`web/server.py` (`get_applied_fixes`, lines 389–405):**
   - Direct line-by-line `json.loads` of `applied_fixes.jsonl` (legacy dashboard helper).

### 1.3 Concurrency & Lock Contention Analysis
- `apply_fix_server.py` uses a process-local `threading.Lock()` (`_APPROVAL_CONSUME_LOCK`, line 46).
- While holding `_APPROVAL_CONSUME_LOCK`, `apply_fix()` performs **Scan 3** (full `applied_fixes.jsonl` read + JSON parse), **SQLite `BEGIN IMMEDIATE` insert** (`SQLiteApprovalStore`), and **`append_jsonl_record`**.
- Under concurrent remediation requests on large ledgers, holding `_APPROVAL_CONSUME_LOCK` during a full-file Python JSONL parse serializes all concurrent `apply_fix` threads.

---

## 2. Python Performance Baselines (Uninstrumented)

Measured on Windows (`win_amd64`, Python `3.14.6`) using `time.perf_counter()`, `time.process_time()`, and `psutil.Process().memory_info().rss` (no `tracemalloc` inside timed loops). Each dataset contains representative `validations.jsonl` records with SHA-256 bindings, querying the last record (worst-case linear scan).

### 2.1 Single `validations.jsonl` Scan (`scan_validation_ledger`)

| Records | File Size | Cold Start | P50 Latency | P95 Latency | P99 Latency | CPU Time (mean) | Throughput | RSS Delta |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `100` | `0.03 MB` | `1.135 ms` | `0.581 ms` | `0.902 ms` | `1.563 ms` | `0.625 ms` | `156,282 rec/s` | `+0.13 MB` |
| `1,000` | `0.26 MB` | `5.228 ms` | `4.815 ms` | `6.081 ms` | `7.513 ms` | `5.000 ms` | `202,717 rec/s` | `+1.12 MB` |
| `10,000` | `2.58 MB` | `55.915 ms` | `50.588 ms` | `60.735 ms` | `60.735 ms` | `50.000 ms` | `200,063 rec/s` | `+1.71 MB` |
| `100,000` | `25.84 MB` | `477.693 ms` | `436.863 ms` | `445.886 ms` | `445.886 ms` | `415.625 ms` | `227,930 rec/s` | `+1.30 MB` |

### 2.2 Simulated `apply_fix()` 3x Full-Scan Cost (`2x applied_fixes.jsonl` + `1x validations.jsonl`)

| Records per Ledger | 3x-Scan Mean Latency | 3x-Scan P95 Latency |
| ---: | ---: | ---: |
| `1,000` | `11.547 ms` | `12.965 ms` |
| `10,000` | `127.986 ms` | `135.550 ms` |
| `100,000` *(extrapolated from 2.1)* | `~1,300 ms` | `~1,340 ms` |

---

## 3. Bottleneck Assessment & Rust Candidate Evaluation

### 3.1 Observed Bottlenecks
1. **Eager full-file materialization (`read_jsonl_records`):** Allocates a Python `dict` for every single line in the file even when searching for a single `(incident_id, proposal_id)` or `operation_id`.
2. **Repeated $O(N)$ linear scans per `apply_fix()`:** Three full-file scans per remediation call, with Scan 3 executed inside `_APPROVAL_CONSUME_LOCK`.
3. **Encryption-at-Rest Boundary (`AEGIS_ENCRYPT_AT_REST=1`):** When enabled, every JSONL line is an AES-256-GCM envelope. Rust **cannot** index plaintext fields inside encrypted envelopes without duplicating/touching `EncryptionManager` and `KeyManager`. Therefore, Rust acceleration applies **only to plaintext JSONL** (`AEGIS_ENCRYPT_AT_REST=0`) and must fall back to Python `read_jsonl_records` whenever encrypted envelopes are detected.

### 3.2 Candidate Evaluation

| Candidate | Verdict | Rationale |
| --- | --- | --- |
| **1. Standalone JSONL parsing** | **NOT RECOMMENDED alone** | Returning all parsed dicts across PyO3 still incurs Python dict allocation overhead. |
| **2. Streaming read + record filtering** | **RECOMMENDED** | `BufReader` + `serde_json` filters in Rust and returns only matching records (1–few dicts) across PyO3, avoiding $O(N)$ Python dict allocations. |
| **3. Record indexing & repeated lookup** | **RECOMMENDED** | An in-memory Rust index keyed by `(file_path, mtime_ns, file_size)` maps `proposal_id` / `approval_id` / `operation_id` / `(incident_id, proposal_id)` to byte offsets or cached match summaries, turning repeated $O(N)$ scans into $O(1)$ lookups. |
| **4. Encrypted envelope decryption** | **EXCLUDED (Security)** | Must remain in Python `EncryptionManager` / `KeyManager`. |
| **5. Approval / HMAC / SQLite writes** | **EXCLUDED (Security)** | Must remain in Python `state.py`, `SQLiteApprovalStore`, and `apply_fix_server.py`. |

---

## 4. Explicit GO / NO-GO Recommendation

**Recommendation: CONDITIONAL GO (Low Urgency / Proactive Scaling Optimization)**

- **Current scale (`187` validation lines, `0` applied fixes):** Python completes in **~0.6–1.2 ms** — there is **no immediate latency bottleneck** in current dev/demo workloads.
- **Scale justification (`>= 10,000` records):** At `10,000`–`100,000` records, Python's 3x linear scan reaches **128 ms – ~1.3 s** per `apply_fix()` call while holding `_APPROVAL_CONSUME_LOCK`. A **read-only, feature-flagged (`AEGIS_USE_RUST_LEDGER_INDEX=0` default) Rust streaming filter + mtime/size-invalidated index** for plaintext JSONL cleanly eliminates this $O(N)$ scaling wall without touching any security boundary.
