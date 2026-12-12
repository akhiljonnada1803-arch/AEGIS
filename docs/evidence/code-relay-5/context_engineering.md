# AEGIS — Context Engineering (Deferred Tools) Evidence

**Capability:** `#04 Context Engineering`  
**Mechanism:** **TrueForge Deferred Tools** (`list_tools` -> `get_tool_info` -> `call_tool`)  
**Verdict:** **VERIFIED**  
**Runtime Version:** TrueForge `v0.188.0`  
**Source Reports:**
- `archive/experimental-reports/integration/AEGIS_PHASE_2_2_2_LIVE_VALIDATION.md`
- `archive/experimental-reports/integration/AEGIS_PHASE_2_2_3_GROQ_LIVE_VALIDATION.md`
**Raw Event Store:** Local TrueForge SQLite `session_event` table (read-only verified).

---

## 1. Alignment With TrueForge Implementation & Rubric

The Code Relay 5.0 rubric defines **#04 Context Engineering** as:
> *"Compaction, Code Mode, Large Tool Results or Deferred Tools: how the agent handles large outputs such as logs and tables without overflowing its context."*

In the installed TrueForge runtime (`@truefoundry/trueforge-core`, `DeferredTool.js`):
- `LIST_TOOLS_NAME = "list_tools"` — *"Returns tool names only — use `get_tool_info` to get full details before calling a tool."*
- `GET_TOOL_INFO_NAME = "get_tool_info"` — fetches full tool description and JSON `inputSchema` on demand.
- `DEFERRED_TOOLS_SERVER_ID` — invokes deferred tools through TrueForge's system wrapper `call_tool` (`tool_info: { type: "truefoundry-system", name: "call_tool" }`).

In both December 4 runs, **`incident-intel` was configured with `preload: false`**, so its 6 tool schemas (`recall_similar_incidents`, `record_incident_resolution`, `validate_proposal`, `rank_root_causes`, `get_runbook`, `verify_fix`) were **excluded from the initial `tool_definitions` payload**.

---

## 2. Session `01m9120y4ckrk17prdv0a10spf` — Discovery & Lazy Schema Fetch

- **Incident:** `IR-003-81c92ef4511649d0` (`2026-12-04T17:35:54Z`–`17:36:26Z`)
- **`mcp.initialize` (`01m9120ykw6r27s4mk5vyz1eyf`, `17:35:54.492Z`):** Connected `incident-actions`, `incident-evidence`, and `incident-intel` over SSE.
- **`list_tools` call (`01m9120ym2nr6szhv8w5116cyy`, `17:36:24.318Z`):** Requested tools for `incident-intel`.
- **`list_tools` response (`01m9121vrb5bm4ztppmcje3pkw`, `17:36:24.330Z`):** Returned **names only** (no schemas):
  ```text
  incident-intel:
    recall_similar_incidents, record_incident_resolution, validate_proposal, rank_root_causes, get_runbook, verify_fix
  ```
- **`get_tool_info` calls (`01m9121vrgecfr1mvjr6w2g35h`, `17:36:26.888Z`):** Lazily requested full schemas for 4 tools (`get_runbook`, `rank_root_causes`, `verify_fix`, `record_incident_resolution`).
- **`get_tool_info` responses (`17:36:26.894Z`):** Returned individual JSON `inputSchema` objects only for the requested tools:
  - `01m9121y8fc7tmehvbeygzkjcg` (`get_runbook`)
  - `01m9121y8fc7tmehvbeygzkjch` (`rank_root_causes`)
  - `01m9121y8fc7tmehvbeygzkjcj` (`verify_fix`)
  - `01m9121y8fc7tmehvbeygzkjck` (`record_incident_resolution`)

*(This session hit Gemini `HTTP 429` after parallel sub-agent telemetry gathering, before invoking the discovered `incident-intel` tools.)*

---

## 3. Session `01m913sanjtwef29x422qc0qba` — Complete Deferred Tool Cycle (Discovery -> Schema -> Invocation)

- **Incident:** `IR-003-d635fc53b66d4d22` (`2026-12-04T18:06:44Z`–`18:12:59Z`)

| Stage | Event ID | Timestamp (UTC) | Observed TrueForge Behavior |
|---|---|---|---|
| **List names** | `01m913sas0ms1w4d6bz1skp81r` | `18:06:44.141Z` | `list_tools` on `incident-intel` |
| **Schema fetch (`rank_root_causes`)** | `01m913scxvm3bk7p40f37xsj43` / `01m913sdz5jj6y34r9byb1ns6w` | `18:06:45.217Z` | `get_tool_info` returned schema lazily |
| **Schema fetch (`recall_similar_incidents`)** | `01m913v4zbvq6cpysy8cqrycfe` / `01m913v7a9hjwhfwvkrzet6hje` | `18:07:43.940Z` | `get_tool_info` returned schema lazily |
| **List names (post-backoff)** | `01m913v7aessf1ge0qktns4ar9` | `18:07:45.816Z` | `list_tools` |
| **Schema fetch (`validate_proposal`)** | `01m913v94zkn3dscz1r77chqh8` / `01m913vangt607x2yrnncepvz4` | `18:07:47.372Z` | `get_tool_info` returned schema lazily |
| **Deferred invocation (`recall_similar_incidents`)** | `01m9142wnrfndry3qwk4mdhhb4` | `18:11:57.185Z` | Invoked via system `call_tool` envelope |
| **Deferred invocation (`rank_root_causes`)** | `01m9144nd11c473ajnxayvdya2` -> `01m9144r948aga4c6j7vs1ket9` | `18:12:55.964Z` | Invoked via `tool_info: { type: "truefoundry-system", name: "call_tool" }`; returned `leading_confidence: 0.98` |
| **Deferred invocation (`validate_proposal`)** | `01m9144r97jkr0ww7xfe7jngta` -> `01m9144v416xezvv7691xwpwff` | `18:12:58.705Z` | Invoked via `tool_info: { type: "truefoundry-system", name: "call_tool" }`; returned `status: "passed"` |

### Context Savings Proof (`input_tokens_breakdown`)

In TrueForge's recorded token usage inside `01m913sanjtwef29x422qc0qba`, `tool_definitions` remained **fixed at `1,398` tokens** across sub-agents and parent `call_tool` invocations (`01m913x7rjn7n8yxdp07zsrqmb`, `01m914159xahrtaga0k3xr7qcb`, `01m9144nd11c473ajnxayvdya2`, `01m9144r97jkr0ww7xfe7jngta`). Full schemas for `incident-intel` were not loaded into the static prompt upfront; they entered the message stream only after explicit `get_tool_info` calls.

---

## 4. Note on Other Context Engineering Sub-Features

- **Deferred Tools:** **VERIFIED** (live end-to-end above).
- **Compaction / Large Tool Responses:** Enabled in `config/trueforge/agent_manifest.json` (`compaction.enabled: true`, `large_tool_response.enabled: true`), **not yet observed triggering live** in the archived transcripts.
- **Note on current manifest:** [agent_manifest.json](../../../config/trueforge/agent_manifest.json) currently has `incident-intel` set to `preload: true`. This evidence reflects the live `v0.188.0` runs on `2026-12-04` when `preload: false` was active.
