# AEGIS — Database and Data Model Design

AEGIS uses a **hybrid persistence model**: two SQLite WAL databases for atomic cross-process concurrency control (`SQLiteApprovalStore`, `SQLiteBudgetStore`), append-only JSONL files (optionally AES-256-GCM encrypted) for validation and remediation audit ledgers, a JSON file (`memory/memory.json`) for historical incident recall, and **in-memory Python dicts** inside `GatewayController` for active incident sessions and pending approval gates.

---

## 1. Entity Relationship Diagram

```mermaid
erDiagram
  CONSUMED_APPROVALS {
    TEXT approval_id PK
    TEXT proposal_id UK
    TEXT incident_id
    TEXT consumed_at
  }

  BUDGET_RESERVATIONS {
    TEXT reservation_id PK
    TEXT incident_id
    REAL estimated_usd
    REAL expires_at
  }

  BUDGET_LEDGER {
    INTEGER id PK
    TEXT incident_id
    REAL cost_usd
    INTEGER is_llm
    REAL recorded_at
  }

  VALIDATIONS_JSONL {
    string sha256
    string incident_id
    string proposal_id
    string action
    string target_service
    string change_id
    string status
    number timestamp
  }

  APPLIED_FIXES_JSONL {
    string operation_id PK
    string incident_id
    string proposal_id
    string approval_id
    string approver
    string action
    string target
    string change_id
    string mode
    string time
  }

  MEMORY_JSON {
    string incident_id PK
    string signature
    string top_cause
    string fix_applied
    string outcome
    string service
    string timestamp
  }

  VALIDATIONS_JSONL ||--o| APPLIED_FIXES_JSONL : "bound by incident_id + proposal_id + sha256"
  CONSUMED_APPROVALS ||--|| APPLIED_FIXES_JSONL : "single-use approval_id & proposal_id"
  MEMORY_JSON }o--|| APPLIED_FIXES_JSONL : "records final outcome"
```

---

## 2. SQLite Schemas & Concurrency Controls

### A. `consumed_approvals.db` (`storage/approval_store.py:SQLiteApprovalStore`)
- **Path:** `APPROVAL_STORE_PATH` env var, or `<applied_fixes>.approvals.db`, or `<repo>/consumed_approvals.db`.
- **SQLite Pragmas:** `PRAGMA journal_mode=WAL;`, `PRAGMA busy_timeout=15000;`, `isolation_level=None`, `timeout=15.0`.
- **Table `consumed_approvals`:**
  - `approval_id TEXT PRIMARY KEY`
  - `proposal_id TEXT UNIQUE`
  - `incident_id TEXT NOT NULL`
  - `consumed_at TEXT NOT NULL` (UTC ISO-8601)
- **Transaction Boundary & Concurrency:** `consume_approval()` runs `BEGIN IMMEDIATE;` -> `INSERT INTO consumed_approvals ...` -> `COMMIT;`. Any duplicate `approval_id` or `proposal_id` raises `sqlite3.IntegrityError`, rolls back, and returns `(False, "Approval enforcement failed: Replayed ...")`.
- **Note:** No explicit `CREATE INDEX` statements beyond the implicit `PRIMARY KEY` and `UNIQUE` indexes.

### B. Budget Store (`storage/budget_store.py:SQLiteBudgetStore`)
- **SQLite Pragmas:** `PRAGMA journal_mode=WAL;`, `PRAGMA busy_timeout=15000;`.
- **Table `budget_reservations`:**
  - `reservation_id TEXT PRIMARY KEY`
  - `incident_id TEXT NOT NULL`
  - `estimated_usd REAL NOT NULL`
  - `expires_at REAL NOT NULL` (epoch seconds; expired rows pruned inside `reserve()` via `DELETE FROM budget_reservations WHERE expires_at <= ?`)
- **Table `budget_ledger`:**
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `incident_id TEXT NOT NULL`
  - `cost_usd REAL NOT NULL`
  - `is_llm INTEGER NOT NULL`
  - `recorded_at REAL NOT NULL`
- **Transaction Boundary:** `reserve()` and `reconcile()` use `BEGIN IMMEDIATE;` to prevent concurrent overspend across processes.

---

## 3. File-Backed & In-Memory Stores

| Store | Location | Format & Encryption | Retention & Limitations |
| --- | --- | --- | --- |
| `validations.jsonl` | `VALIDATIONS_PATH` or `<repo>/validations.jsonl` | JSONL; AES-256-GCM envelope when `AEGIS_ENCRYPT_AT_REST=1` | Append-only; 600s staleness check enforced in `apply_fix_server.py` |
| `applied_fixes.jsonl` | `APPLIED_FIXES_PATH` or `<repo>/applied_fixes.jsonl` | JSONL; AES-256-GCM envelope when `AEGIS_ENCRYPT_AT_REST=1` | Append-only; read sequentially in `apply_fix` and `/api/ledger` |
| `memory/memory.json` | `MEMORY_STORE_PATH` or `memory/memory.json` | JSON array | Deduplicated by `incident_id` (`MemoryStore.save`); string fields sanitized via `sanitize_evidence_text()` |
| `GatewayController` state | `gateway/app.py` (in-memory) | Python `dict` guarded by `threading.Lock` | **Volatile:** `sessions`, `approvals`, `_approval_gates`, and `EventBus` (500-event `deque`) are lost on gateway restart |

---

## 4. Persistence Limitations

1. **Volatile Gateway Sessions:** Active `IncidentState` objects, pending `approvals`, and `EventBus` history reside only in memory (`GatewayController`). Restarting Uvicorn loses in-flight approval gates and session history (except `memory/memory.json` and `applied_fixes.jsonl`).
2. **Linear JSONL Scans:** `apply_fix_server.py` reads `validations.jsonl` and `applied_fixes.jsonl` linearly on every `apply_fix` call under `ENFORCE_VALIDATION=1`, which will degrade as ledgers grow without rotation/archiving.
3. **No Migration Framework:** SQLite schemas use inline `CREATE TABLE IF NOT EXISTS` without versioned migrations.

---

## 5. Evidence and Confidence

- **Directly verified from source code:** All SQLite `CREATE TABLE` statements, `PRAGMA` settings, and JSONL/JSON persistence logic in `storage/approval_store.py`, `storage/budget_store.py`, `storage/encrypted_records.py`, `memory/memory_store.py`, and `gateway/app.py`.
- **Verified through tests:** `tests/security_tests/test_approval_replay.py`, `tests/cost_tests/test_budget_concurrency.py`, `tests/security_tests/test_encrypted_storage.py`, and `tests/test_slice4_adversarial.py`.
