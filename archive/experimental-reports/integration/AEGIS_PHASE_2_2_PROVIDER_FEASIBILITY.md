# AEGIS — Phase 2.2: Alternative Model Provider Feasibility Audit

**Branch:** `feat/trueforge-approval-bridge`  
**Base Commit (`HEAD`):** `0976cf5` (`feat: harden AEGIS approval, persistence, and recovery`)  
**Status:** Investigation Only — No configuration, provider, credential, or agent changes applied. Awaiting user approval before configuring any provider.

---

## 1. Executive Summary

Because `google-gemini` is currently blocked upstream (`429` Free-Tier quota limit `0` on `gemini-3-1-pro-preview`; `503` high-demand errors on `gemini-3-6-flash`, `gemini-3-7-flash`, and `gemini-3-8-flash`), this audit inspects `@truefoundry/trueforge@0.187.0` and `@truefoundry/trueforge-sdk` to identify viable alternatives for live AEGIS execution.

- **Installed Runtime Support:** TrueForge `0.187.0` natively supports **10 provider manifest types**: `openai`, `anthropic`, `google-gemini`, `fireworks`, `together`, `moonshot`, `alibaba`, `zai`, `truefoundry`, and `custom` (arbitrary OpenAI-compatible `base_url` with optional `auth`).
- **Local Machine State:** No alternative cloud API keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, etc.) exist in `.env`, process env, or Windows registry env. Local CLIs `ollama` (`qwen3:4b`, `2.33 GB`) and `lms` (`gpt-oss-20b-MXFP4.gguf`, `11.28 GB`) exist on disk (`RTX 3050 6 GB VRAM`, `15.23 GB RAM`), though neither service is running and `ollama list` failed to auto-start (`Unable to init instance`).
- **Recommendations:**
  - **Best Technical Fit (Live Reliability & Tool Precision):** **OpenAI (`openai`)** or **Anthropic (`anthropic`)** via TrueForge's native `@ai-sdk/openai` / `@ai-sdk/anthropic` drivers.
  - **Lowest-Cost Viable Cloud Option:** Compact frontier models via **OpenAI (`gpt-5-4-mini` / `gpt-5-4-nano`)**, **Anthropic (`claude-haiku-4-5`)**, or **OpenAI-compatible `custom` / `fireworks` / `together`** pay-as-you-go tiers.
  - **Zero-Cost Local Fallback (High Caveats):** Local **Ollama (`custom` @ `http://127.0.0.1:11434/v1`, `qwen3:4b`)** fits `6 GB` VRAM once the local Ollama startup error is resolved, but `4B`-class reasoning/tool discipline is materially weaker and risks TrueForge's `20s` headers timeout (`DEFAULT_MODEL_HTTP_HEADERS_TIMEOUT_MS`).

---

## 2. Installed TrueForge Provider & Protocol Architecture

Verified directly in `node_modules/@truefoundry/trueforge-sdk/dist/cjs/serialization/types/ModelProviderManifest.d.ts`, `VercelAILLM.mjs`, `outboundFetch.mjs`, `ssrfGuard.mjs`, and `main.js` (`@truefoundry/trueforge@0.187.0`):

### A. Supported Providers & Authentication
| Provider `type` | Transport Driver (`VercelAILLM.mjs`) | Default `base_url` | Auth Schema |
| :--- | :--- | :--- | :--- |
| `openai` | `@ai-sdk/openai` (`client.responses(model.id)`) | `https://api.openai.com/v1` | Required `{ api_key }` |
| `anthropic` | `@ai-sdk/anthropic` (`client(model.id)`) | `https://api.anthropic.com/v1` | Required `{ api_key }` |
| `google-gemini` | `@ai-sdk/google` (`client(model.id)`) | `https://generativelanguage.googleapis.com/v1beta` | Required `{ api_key }` |
| `fireworks` | `@ai-sdk/openai-compatible` | `https://api.fireworks.ai/inference/v1` | Required `{ api_key }` |
| `together` | `@ai-sdk/openai-compatible` | `https://api.together.xyz/v1` | Required `{ api_key }` |
| `moonshot` | `@ai-sdk/moonshotai` | `https://api.moonshot.ai/v1` | Required `{ api_key }` |
| `alibaba` | `@ai-sdk/alibaba` | `https://dashscope-intl.aliyuncs.com/compatible-mode/v1` | Required `{ api_key }` |
| `zai` | `@ai-sdk/openai-compatible` | `https://api.z.ai/api/paas/v4` | Required `{ api_key }` |
| `truefoundry` | `@ai-sdk/openai-compatible` (+ `x-tfy-metadata`) | Custom gateway `base_url` (required) | Optional `{ api_key }` |
| `custom` | `@ai-sdk/openai-compatible` (`supportsStructuredOutputs: true`, `includeUsage: true`) | Custom `base_url` (required) | Optional `{ api_key }` |

### B. Tool Calling, Structured Output & Approval Pause/Resume
- **Tool Calling & `tool_call_id` Preservation (`VercelAILLM.mjs:487-595, 870-991`):** TrueForge's `mapStreamToChunks` and `convertMessages` normalize tool calls across all 10 providers into unified `{ id, type: "function", function: { name, arguments } }` records and preserve `toolCallId` (`tool_call_id`) across assistant/tool message turns in TrueForge's local SQLite turn state (`OpenAI` uses `store: false`).
- **Approval Pause/Resume & MCP Bridge:** `require_approval_for_tools: ["apply_fix"]`, `tool.approval_required`, and `/api/v1/sessions/{sid}/turns/{tid}/events` (`user.tool_approval` with `tool_call_id` & `thread_id`) execute inside TrueForge's runtime `AgentThread` independent of the model vendor.
- **Structured Outputs (`VercelAILLM.mjs:53-72, 209-242`):** `openai`, `anthropic`, and `openai-compatible` drivers (`custom`, `fireworks`, `together`, `zai`, `truefoundry`) set `supportsStructuredOutputs: true`, supporting `text`, `json_object`, and `json_schema` (`Output.object`). Note: local/smaller OpenAI-compatible servers may still ignore `json_schema` constraints depending on their server engine.
- **SSRF & Timeout Constraints (`outboundFetch.mjs` & `ssrfGuard.mjs`):**
  - Model HTTP calls enforce `connectTimeoutMs = 5000`, `headersTimeoutMs = 20000` (20s), and `bodyTimeoutMs = 120000` (120s).
  - Loopback/private hosts (`127.0.0.0/8`, `::1`, `localhost`) are blocked by `ssrfGuard.mjs` unless listed in `OUTBOUND_URL_ALLOWED_HOSTS`—`start_all.ps1` already sets `OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]'`.

---

## 3. Candidate Evaluation Against AEGIS Requirements

| Criterion | OpenAI (`openai`) | Anthropic (`anthropic`) | Fireworks / Together (`fireworks` / `together`) | Hosted OpenRouter/Groq (`custom`) | Local Ollama (`custom` `qwen3:4b`) | Local LM Studio (`custom` `gpt-oss-20b`) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Tool calling** | Native Responses API; top accuracy | Native Messages API + `toolStreaming`; top accuracy | OpenAI-compatible function calling; model-dependent | OpenAI-compatible; model-dependent | Supported in Ollama v1, but `4B` frequently drops args/order | Supported, heavy offload |
| **2. Multi-turn** | Full (`store: false` in TF) | Full (+ ephemeral prompt caching) | Full | Full | Full, limited by context/VRAM | Full, very slow on CPU/RAM |
| **3. Tool-call ID preservation** | Full (`part.id` preserved) | Full (`part.id` preserved) | Full (`part.id` preserved) | Full (`part.id` preserved) | Depends on local server `tool_call.id` conformance | Same |
| **4. Structured output** | Native strict `json_schema` | Native `Output.object` / tool schema | `supportsStructuredOutputs: true` (endpoint-dependent) | Endpoint-dependent | Best-effort; weak strict JSON compliance on `4B` | Best-effort |
| **5. Approval pause/resume** | Full (`AgentThread` harness) | Full (`AgentThread` harness) | Full (`AgentThread` harness) | Full (`AgentThread` harness) | Compatible in TF, subject to model tool formatting | Compatible in TF |
| **6. MCP integration** | Full (all 9 AEGIS tools) | Full (all 9 AEGIS tools) | Full (all 9 AEGIS tools) | Full | Can struggle across 9 tools + `incident_id` discipline | Slow multi-step turns |
| **7. Context window** | `400K`–`1.05M` (catalog) | `200K`–`1M` tier-dependent | `128K`–`1M` (DeepSeek/Qwen/GLM presets) | Model-dependent | Typically `8K`–`32K` practical in `6 GB` VRAM | Practical context heavily RAM-bound |
| **8. Latency** | Low (`~1–5s`/step) | Low (`~1–6s`/step) | Low (`~1–4s`/step) | Low–Medium | Fast once warm on GPU, but daemon currently fails startup | High risk of hitting `20s` TF headers timeout (`11.28 GB` GGUF vs `6 GB` VRAM) |
| **9. Cost** | Pay-per-token (`gpt-5.4-nano`/`mini` low) | Pay-per-token (`claude-haiku-4-5` low) | Pay-per-token (generally low) | Pay-per-token (some providers have limited free tiers) | `$0` (local compute) | `$0` (local compute) |
| **10. Reliability** | High | High | Medium–High | Varies by backend | Low right now (`ollama` startup error) | Low on this hardware (`6 GB` VRAM bottleneck) |

> [!NOTE]
> `cost_intelligence/pricing_registry.py` defaults any unrecognized `provider/model` string to `ModelPricing(0.50, 1.50)` per 1M tokens. Adding an explicit entry to `PricingRegistry` is optional for accurate cost reporting when switching models, and does not break execution.

---

## 4. Provider Comparison & Recommendations

- **Best Technical Fit:** **Anthropic (`anthropic`, e.g., `claude-sonnet-4-6` or `claude-haiku-4-5`) or OpenAI (`openai`, e.g., `gpt-5-4-mini` or `gpt-5-4`)**  
  TrueForge has first-class Vercel AI SDK adapters for both (`createAnthropic` with `toolStreaming` and prompt caching; `createOpenAI().responses()` with strict structured output). Both excel at AEGIS's strict multi-tool ordering (`search_logs`, `query_metrics`, `get_deploy_history` -> `recall_similar_incidents` / `get_runbook` / `rank_root_causes` -> `validate_proposal` -> `apply_fix` pause -> `verify_fix`) and prompt-injection resistance.
- **Lowest-Cost Viable Cloud Option:** **`openai` (`gpt-5-4-nano` / `gpt-5-4-mini`)**, **`anthropic` (`claude-haiku-4-5`)**, or a hosted OpenAI-compatible provider (`type: "custom"`, e.g., Groq/OpenRouter, or `fireworks` / `together`) using a small tool-capable model.
- **Zero-Cost Local Option (Only If Cloud Keys Are Unavailable):** Local **Ollama (`type: "custom"`, `base_url: "http://127.0.0.1:11434/v1"`, `qwen3:4b`)** fits `6 GB` VRAM (`2.33 GB` on disk), whereas LM Studio's `gpt-oss-20b-MXFP4.gguf` (`11.28 GB`) exceeds VRAM and risks `20s` timeouts. Both require fixing local daemon startup and testing whether `qwen3:4b` respects `incident_id` binding across all 6–9 MCP tools.
- **Simplest Integration Overall:**
  1. Adding a billed **`google-gemini`** key or retrying after quota reset requires **zero** TrueForge provider/agent model changes.
  2. Among **alternative** providers, **`openai`** or **`anthropic`** is simplest: no custom `base_url` required, one API key, built-in model presets in TrueForge's catalog, and zero risk of `custom` OpenAI-compatibility quirks.
- **Credential Requirements (Current Machine State):** No non-Gemini provider API keys are configured anywhere in `.env` or Windows environment variables (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `FIREWORKS_API_KEY`, `TOGETHER_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `TRUEFOUNDRY_API_KEY` are all unset).

---

## 5. Exact Non-Destructive Configuration Steps (Waiting for Approval — NOT Executed)

> [!IMPORTANT]
> Do **not** remove `google-gemini` from TrueForge; TrueForge supports multiple simultaneous configured providers (`PUT /api/v1/settings/model-providers` or Web UI).

### Option A (Recommended Cloud): Configure `openai` or `anthropic` in TrueForge
1. Obtain a valid `OPENAI_API_KEY` (or `ANTHROPIC_API_KEY`).
2. Start the stack (`.\start_all.ps1`) and open TrueForge UI at `http://localhost:8790` (or send an authenticated local API call **from a secure shell without logging the key**):
   - **OpenAI:** `PUT /api/v1/settings/model-providers` with `type: "openai"`, `auth: { api_key: "<SECRET>" }`, `base_url: "https://api.openai.com/v1"`, and preset model e.g. `gpt-5-4-mini` (`model_id: "gpt-5.4-mini"`).
   - **Anthropic:** `PUT /api/v1/settings/model-providers` with `type: "anthropic"`, `auth: { api_key: "<SECRET>" }`, `base_url: "https://api.anthropic.com/v1"`, and preset model e.g. `claude-haiku-4-5` (`model_id: "claude-haiku-4-5"`).
3. Test first with an **isolated inline session** (`POST /api/v1/sessions` using `TrueForgeAdapter.run_readonly_investigation_turn(..., model_name="openai/gpt-5-4-mini")`) **before** touching the registered `incident-orchestrator` manifest.
4. Once read-only tool calls and `incident_id` discipline succeed, update `incident-orchestrator` (`01m8jwxb5s1fsgd7pbyp11kfbq`) model to the verified FQN (or parameterize `model_name`) and run one live end-to-end incident through Gateway (`AEGIS_EXECUTION_MODE=trueforge`).

### Option B (OpenAI-Compatible Cloud Gateway via `custom`): e.g., OpenRouter / Groq
1. Obtain a provider API key and target model ID supporting OpenAI tool calling.
2. Register `type: "custom"`, e.g. `name: "openrouter"` (or `"groq"`), `base_url: "https://openrouter.ai/api/v1"` (or `"https://api.groq.com/openai/v1"`), `auth: { api_key: "<SECRET>" }`, and model list `{ model_id: "...", name: "...", properties: { context_length: ... } }`.
3. Validate tool-call IDs and strict JSON schema adherence with an isolated inline session before testing `apply_fix` pause/resume.

### Option C (Local Fallback via `custom` — Zero Cloud Cost, Requires Local Troubleshooting)
1. Start Ollama cleanly on port `11434` and resolve its local `Unable to init instance` startup error; verify `http://127.0.0.1:11434/v1/models` returns `qwen3:4b`.
2. Ensure `OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]'` is active (already set by `start_all.ps1`).
3. Register `type: "custom"`, `name: "ollama-local"`, `base_url: "http://127.0.0.1:11434/v1"`, `models: [{ model_id: "qwen3:4b", name: "qwen3-4b", properties: { context_length: 32768 } }]` (omit `auth` or pass a dummy local string if required by client UI).
4. Benchmark TTFT (< 20s TrueForge `headersTimeoutMs`) and multi-tool fidelity on `bad_deploy` via an inline session before using it for orchestration.

---

## 6. Next Action Gate

Configuration changes were intentionally **withheld**. Please confirm which option you want to authorize (e.g., **Option A: OpenAI or Anthropic**, **Option B: OpenAI-compatible router**, **Option C: Local Ollama troubleshooting**, or waiting for **Gemini billing/quota recovery**) before modifying TrueForge provider settings or running live Phase 2 closure.
