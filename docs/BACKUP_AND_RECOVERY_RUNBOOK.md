# AEGIS 2.0 — Database Backup & Recovery Runbook

**Owner:** Backend & AI Agents Lead  
**Audience:** On-call & Platform Engineers (Rohit, Hassini)

---

## 1. What Is Backed Up (Persistent Data Inventory)

| Resource | Config Variable / Default Path | Format | Criticality | Online Backup Safe? |
|---|---|---|---|---|
| **Gateway State DB** (`incidents`, `approvals`, `reconciliations`, `incident_timeline`, `audit_chain`, `schema_migrations`) | `GATEWAY_DB_PATH` (default: `data/gateway_state.db`) | SQLite (WAL, v4) | **Critical** | Yes (`sqlite3.Connection.backup`) |
| **Consumed Approvals DB** (`consumed_approvals` replay protection) | `APPROVAL_STORE_PATH` → `AEGIS_CONSUMED_APPROVALS_DB` → `<APPLIED_FIXES_PATH>.approvals.db` → `consumed_approvals.db` | SQLite (WAL) | **Critical** | Yes (`sqlite3.Connection.backup`) |
| **Operator Auth DB** (`operator_credentials`, `operator_sessions`, `login_attempts`) | `AEGIS_AUTH_DB_PATH` (default: `data/auth/operator_auth.sqlite3`) | SQLite (WAL) | **Critical** | Yes (`sqlite3.Connection.backup`) |
| **Applied Fixes Ledger** (executed `apply_fix` operations & `operation_id`s) | `APPLIED_FIXES_PATH` (default: `applied_fixes.jsonl`) | JSONL | **Critical** | Yes (complete-line snapshot) |
| **Validation History** (sandbox validation records) | `VALIDATIONS_PATH` (default: `validations.jsonl`) | JSONL | Supporting | Yes (complete-line snapshot) |
| **Incident Memory Store** (similarity recall cache) | `MEMORY_STORE_PATH` (default: `memory/memory.json`) | JSON | Supporting | Yes (JSON-validated copy) |

> [!CAUTION]
> **What must NEVER be manually deleted:**
> - `consumed_approvals.db` (prevents duplicate/replayed `apply_fix` execution).
> - `applied_fixes.jsonl` (source of truth for executed remediations and reconciliation).
> - `data/gateway_state.db` or active `-wal` / `-shm` sidecars while the Gateway is running.
> - `audit_chain` rows inside `gateway_state.db` (breaks hash-chain verification).

---

## 2. Where Backups Are Stored
Backups are written to the directory specified by `--dest` (default: `backups/`), inside an atomic, timestamped directory:
`backups/aegis-backup-YYYYMMDDTHHMMSSZ-<8hex>/` containing:
- `gateway_state.db`, `consumed_approvals.db`, `operator_auth.sqlite3`
- `applied_fixes.jsonl`, `validations.jsonl`, `memory.json` (if present)
- `manifest.json` (UTC timestamp, `app_version`, `git_commit`, schema versions, SHA-256 checksums, `PRAGMA integrity_check`, and cross-store consistency report; **no secrets or credentials**).

---

## 3. Creating & Verifying a Backup

### Create a backup (safe while AEGIS is running)
```powershell
python -m storage.backup_recovery backup --dest backups
```

### Verify an existing backup
```powershell
python -m storage.backup_recovery verify --backup-dir backups\<backup-id>
```
Verification checks:
1. `manifest.json` presence and SHA-256 checksums for every file.
2. `PRAGMA integrity_check` (`ok`), expected tables, `schema_migrations` version, and `audit_chain` cryptographic integrity.
3. Valid JSONL lines and cross-store consistency (`consumed_approvals.db` ↔ `applied_fixes.jsonl` ↔ `gateway_state.db`).

---

## 4. Staged Restore (Safe Dry-Run Into Recovery Directory)

Always restore into a clean staging directory **first** — this never modifies live files and never re-executes remediations:
```powershell
python -m storage.backup_recovery restore `
  --backup-dir backups\<backup-id> `
  --recovery-dir recovery_stage\<incident-or-date>
```
Inspect the JSON output (`consistency`, `pending_approvals`, `ambiguous_or_escalated_incidents`).

---

## 5. Controlled Production Cutover & Rollback

1. **Stop all AEGIS services cleanly** (`gateway/app.py`, MCP servers, TrueForge) so no writers hold `-wal` locks.
2. **Run staged restore + explicit cutover:**
   ```powershell
   python -m storage.backup_recovery restore `
     --backup-dir backups\<backup-id> `
     --recovery-dir recovery_stage\cutover `
     --apply-cutover
   ```
   This automatically preserves existing live files (and `-wal`/`-shm` sidecars) under `recovery_stage\cutover\pre_cutover_live_<timestamp>\` before copying the verified backup files into place.
3. **Start AEGIS** and verify `/api/health`, `/api/audit/verify`, and `/api/incidents`.
4. **Rollback (if needed):** Stop AEGIS again and copy the files from `recovery_stage\cutover\pre_cutover_live_<timestamp>\` back to their configured paths.

---

## 6. Recovering From Interrupted Remediation & Consistency Failures

- **Never re-run `apply_fix` manually** or delete `consumed_approvals.db`.
- If `consistency.consistent` is `false` or `ambiguous_or_escalated_incidents` is non-empty:
  1. Check `consumed_without_applied_fix`: approval was consumed, but `applied_fixes.jsonl` has no matching record — inspect `gateway_state.db` (`incidents.execution_json`) and infrastructure state before taking manual action.
  2. Check `applied_fix_without_approval`: `applied_fixes.jsonl` has an operation without a matching Gateway approval — investigate out-of-band execution.
  3. After AEGIS restarts, use `POST /api/incidents/{incident_id}/reconcile` (authenticated operator + CSRF) to run verification-only reconciliation without re-executing `apply_fix`.
- If `malformed_jsonl_lines` is non-empty: the backup excluded incomplete/corrupted trailing lines without touching the live ledger; inspect the flagged line numbers on the live file before any manual cleanup.

---

## 7. Encrypted Ledgers, Credential & Key Recovery

1. **Encrypted Ledgers (`AEGIS_ENCRYPT_AT_REST=1`):**
   - `applied_fixes.jsonl` and `validations.jsonl` are backed up with their **original AES-256-GCM envelopes preserved verbatim** (never decrypted onto backup disk).
   - `AEGIS_DATA_ENCRYPTION_KEY` **must** be present in the environment during `backup`, `verify`, and `restore` so the backup tool can authenticate GCM tags and AADs. If the key is missing or wrong, the backup is marked `"incomplete"` and normal `verify`/`restore` fails closed.
   - Restoring encrypted data requires the **exact original `AEGIS_DATA_ENCRYPTION_KEY`** that wrote the records.
2. **Credential & Secret Recovery (via Approved Secret Manager / Vault Only):**
   - Backups intentionally **never** store `.env`, `AEGIS_DATA_ENCRYPTION_KEY`, `APPROVAL_SIGNING_SECRET`, `EVIDENCE_MCP_TOKEN`, `ACTIONS_MCP_TOKEN`, `INTEL_MCP_TOKEN`, or `AEGIS_OPERATOR_PASSWORD`.
   - On a clean host recovery, retrieve those secrets from your team's approved secret manager (never from Git or chat logs) and populate `.env` before starting AEGIS.
   - Restoring `operator_auth.sqlite3` restores existing operator password hashes and active sessions (`0600` on POSIX). If an operator password must be reset, provision a fresh password via `AEGIS_OPERATOR_PASSWORD` through the approved ops procedure.

---

## 8. Failed Cutover & Rollback Guarantees
- `restore --apply-cutover` stages all verified files in `recovery_dir`, snapshots all existing live files and `-wal`/`-shm` sidecars into `pre_cutover_live_<timestamp>/`, prepares `.restore_tmp` files, and swaps them via `os.replace`.
- **Service-stop requirement:** All Gateway, TrueForge, and MCP servers **must** be stopped before `--apply-cutover` so no active process holds SQLite locks.
- **Failure boundary:** Filesystems cannot guarantee multi-file atomic swaps across separate files; if a swap fails mid-cutover, `restore_backup` automatically rolls back from `pre_cutover_live_<timestamp>/`. If rollback itself fails, it fails closed and prints the exact `pre_cutover_live_<timestamp>/` path for manual recovery.

---

## 9. Retention, Off-Host Storage & Scheduled Restoration Drills
- **Retention:** Keep hourly backups for 24 hours, daily backups for 14 days, and weekly backups for 90 days.
- **Off-host Encrypted Storage:** Sync verified `backups/<backup-id>/` directories to an off-host encrypted object store / KMS-encrypted volume; keep POSIX permissions at `0700` (directories) and `0600` (files). Never commit backups or `.env` to Git.
- **Scheduled Restoration Drill (Monthly Checklist):**
  1. Pick the latest backup and run `python -m storage.backup_recovery verify --backup-dir <dir>`.
  2. Restore into an isolated temporary staging directory (without `--apply-cutover`).
  3. Confirm `verification_status == "verified"`, `consistency.consistent == true`, and `audit_chain` passes.
  4. Record drill date, `backup_id`, and operator sign-off in the ops log.
