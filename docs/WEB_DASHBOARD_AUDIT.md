# Web Dashboard Security & Architecture Audit

**Target:** `web/` (`web/server.py`, `web/index.html`)  
**Audit Date:** 2026-11-24  
**Project:** AEGIS (Incident Response Agent + TrueForge)  

---

## 1. Git Tracking & Provenance

Inspection of the repository commit history confirms that the `web/` directory and its contents are tracked by Git:

- **Tracked Files:**
  - `web/server.py`
  - `web/index.html`
- **Initial Commit:** `10e21eb`
- **Commit Date:** `Sun Nov 22 21:09:55 2026 +0530`
- **Author:** `J Akhil <akhilj1098@gmail.com>`
- **Commit Message:** `feat(web): add interactive live incident response dashboard`

---

## 2. Startup Mechanism & Features

### Startup Mechanism
The web dashboard is served via a standalone Python standard library HTTP server:
```bash
python web/server.py 8088
```
It binds to `http://127.0.0.1:8088` (defaulting to port 8088 or an argument-provided port).

### Features
1. **Interactive Incident Visualizer:** Displays live triage state, metrics, timeline, logs, and diagnostic hypotheses.
2. **Scenario Selector:** Allows selecting between `db_conn_leak`, `bad_deploy`, `memory_leak`, `decoy_deploy`, and `retry_path`.
3. **Approval Gate Interface:** Provides interactive "Approve Remediation" and "Reject Remediation" buttons in the UI.
4. **Ledger Viewer:** Polls and displays entries from `applied_fixes.jsonl`.
5. **State Reset:** Provides a button to trigger demo state resets.

---

## 3. Vulnerability Analysis: Direct Ledger Write Bypass

### Code Excerpt (`web/server.py:430-443`)

```python
            # Append to applied_fixes.jsonl
            fix_record = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "scenario": STATE["current_scenario"],
                "incident_id": meta["id"],
                "action": meta["action"],
                "target": meta["target"],
                "status": "success",
                "verified_metric": meta["recovered_val"],
                "notes": f"Executed via Actions MCP (Port 8792) under Human Approval Gate."
            }
            with open(APPLIED_FIXES_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(fix_record) + "\n")

            return {"ok": True, "state": STATE, "fix_record": fix_record}
```

### Finding & Explanation
When a user clicks "Approve" in the web interface, `web/server.py` receives a POST request at `/api/action` with `{"action": "approve"}`.

Instead of dispatching an action through the sanctioned pipeline, `web/server.py`:
1. **Bypasses `apply_fix_server.py`:** It never calls port 8792 (the Actions MCP server). No network request is made to the SSE or stdio MCP servers.
2. **Bypasses Bearer Authentication:** The actions server strictly enforces pre-shared bearer token authorization (`AUTH_TOKEN`). `web/server.py` bypasses this control completely by writing directly to the filesystem.
3. **Bypasses Server-Side Validation Enforcement:** When `ENFORCE_VALIDATION=1` is active on `apply_fix_server.py`, fixes are refused without a prior `validate_proposal` record in `validations.jsonl`. `web/server.py` circumvents this check by appending directly to `applied_fixes.jsonl`.
4. **Misleading Audit Trail:** Line 439 writes `"notes": "Executed via Actions MCP (Port 8792) under Human Approval Gate."`, creating a false audit trail entry that claims Actions MCP and the Human Approval Gate were exercised.

---

## 4. Complete Inventory of Code Paths Appending to `applied_fixes.jsonl`

A repository-wide audit reveals exactly two application paths that append to `applied_fixes.jsonl`:

| Path | File & Line | Mechanism | Security Controls Present |
|---|---|---|---|
| **Path 1 (Sanctioned)** | `apply_fix_server.py:84` (`record_fix`) | Actions MCP server (`apply_fix` tool) | Bearer Token auth, parameter validation, allowlist check, server-side validation check (`ENFORCE_VALIDATION=1`). |
| **Path 2 (Bypass)** | `web/server.py:441` (`handle_action`) | Web UI `/api/action` POST endpoint | **None**. Direct filesystem write without auth, validation, or gate enforcement. |

*(Note: Unit and integration tests in `tests/` also write to temporary fixture files such as `test_applied_fixes.jsonl` or isolated temporary directory ledgers, which do not touch the root `applied_fixes.jsonl`).*

---

## 5. Remediation Options

To restore security boundaries and ensure consistent enforcement, three options are available:

### Option A: Read-Only Dashboard (Recommended / Lowest Risk)
Remove the direct write in `web/server.py:441`. The web dashboard becomes a passive monitoring console that observes `applied_fixes.jsonl` and TrueForge API events, but cannot mutate state or simulate approvals independently.

### Option B: MCP Client Proxy with Bearer Token & Validation
Modify `web/server.py` to act as a proper MCP client. When "Approve" is clicked, it must:
1. Call `incident-intel` to execute `validate_proposal`.
2. Connect to `apply_fix_server.py` over SSE (port 8792) providing `Authorization: Bearer <AUTH_TOKEN>`.
3. Invoke `apply_fix` via the MCP protocol so all server-side validation checks and logging are enforced.

### Option C: TrueForge Turn Approval Proxy
If the web UI is intended to be the human interface for live TrueForge runs:
1. Connect `web/server.py` to the TrueForge API (`http://127.0.0.1:8790`).
2. Listen for `tool.approval_required` SSE events.
3. Upon user click, submit a POST request to `/api/v1/sessions/{session_id}/turns/{turn_id}/approve` (or reject).
4. Allow TrueForge and the MCP pipeline to handle the tool dispatch and ledger logging.

