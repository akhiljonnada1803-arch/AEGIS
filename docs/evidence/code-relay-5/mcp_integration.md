# AEGIS — MCP Tools & Skills Integration Evidence

**Capability:** `#05 MCP Tools & Skills`  
**Verdict:** **VERIFIED**  
**Source Reports & Evidence:**
- `docs/evidence/phase9/01m826z9yswfdrm5zzq3wrgef6.json`
- `archive/experimental-reports/integration/AEGIS_PHASE_2_1_LIVE_EXECUTION.md`
- `archive/experimental-reports/integration/AEGIS_PHASE_2_2_2_LIVE_VALIDATION.md`
- `archive/experimental-reports/integration/AEGIS_PHASE_2_2_3_GROQ_LIVE_VALIDATION.md`
- `config/trueforge/agent_manifest.json`

---

## 1. All Three Authenticated MCP Servers Verified Live

| MCP Server | Endpoint | Transport | Auth Check (No Bearer) | Live Tools Verified |
|---|---|---|---|---|
| `incident-evidence` | `127.0.0.1:8791/sse` | SSE | `HTTP 401 Unauthorized` | `search_logs`, `query_metrics`, `get_deploy_history` |
| `incident-actions` | `127.0.0.1:8792/sse` | SSE | `HTTP 401 Unauthorized` | `apply_fix` *(approval-gated, HMAC single-use, simulated)* |
| `incident-intel` | `127.0.0.1:8793/sse` | SSE | `HTTP 401 Unauthorized` | `recall_similar_incidents`, `rank_root_causes`, `validate_proposal`, `get_runbook`, `verify_fix`, `record_incident_resolution` |

`mcp.initialize` events in TrueForge confirm all three SSE servers initialized together on both `01m9120y4ckrk17prdv0a10spf` (`01m9120ykw6r27s4mk5vyz1eyf`) and `01m913sanjtwef29x422qc0qba` (`01m9146jhmjc80rnwj1qqkbkh5`).

## 2. Custom Runbooks (`SKILL_*.md`)

Repository runbooks live under `runbooks/`:
- `runbooks/SKILL_apache_http_403.md`
- `runbooks/SKILL_bad_deploy.md` *(verified in Phase 9 transcript `01m826z9yswfdrm5zzq3wrgef6.json`)*
- `runbooks/SKILL_db_conn_leak.md`
- `runbooks/SKILL_memory_leak.md`
- `runbooks/SKILL_ssh_bruteforce.md`

*Disclosure:* TrueForge's native `skill` SQLite table has `0` rows; AEGIS serves runbooks through `incident-intel`'s `get_runbook` MCP tool rather than registering them in TrueForge's internal skill registry.

## 3. Failure-Handling Behavior

- Missing/invalid Bearer tokens return `HTTP 401` across `:8791–:8793`.
- Upstream LLM `429` or MCP errors fail closed: Gateway transitions the incident to `ESCALATED` with zero ledger mutations.
- Duplicate/replayed `apply_fix` requests are rejected by Actions MCP (`:8792`).
- Simulated `apply_fix` results are always verified via `verify_fix` against stateful synthetic telemetry.
