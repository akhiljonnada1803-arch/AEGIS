"""TrueForge Runtime Adapter & Human Approval Bridge for AEGIS Gateway."""
from __future__ import annotations

import asyncio
import enum
import json
import logging
import os
import random
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from security.structured_logging import get_correlation_context, get_structured_logger, log_event, sanitize_log_text
from security.transport_policy import validate_transport_config
from state import resolve_production_mode

_tf_logger = get_structured_logger("trueforge-adapter", "aegis.trueforge")

READONLY_EVIDENCE_TOOLS: tuple[str, ...] = ("search_logs", "query_metrics", "get_deploy_history")
READONLY_INTEL_TOOLS: tuple[str, ...] = ("recall_similar_incidents", "rank_root_causes", "get_runbook")
_INCIDENT_BOUND_ARG_AND_RESP_TOOLS: frozenset[str] = frozenset(
    {"search_logs", "query_metrics", "get_deploy_history", "rank_root_causes"}
)
_INCIDENT_BOUND_ARG_ONLY_TOOLS: frozenset[str] = frozenset({"recall_similar_incidents"})
_READONLY_ALLOWED_TOOLS: frozenset[str] = frozenset(READONLY_EVIDENCE_TOOLS + READONLY_INTEL_TOOLS)
_MAX_READONLY_ARTIFACTS_BYTES = 131072
_MAX_READONLY_REPORT_CHARS = 65536


class TrueForgeAdapterError(RuntimeError):
    """Raised when TrueForge runtime or Actions MCP bridge fails."""


class VerificationOutcome(str, enum.Enum):
    VERIFIED_RECOVERED = "VERIFIED_RECOVERED"
    VERIFIED_FAILED = "VERIFIED_FAILED"
    VERIFICATION_INCONCLUSIVE = "VERIFICATION_INCONCLUSIVE"
    VERIFICATION_ERROR = "VERIFICATION_ERROR"


@dataclass
class TrueForgeVerificationResult:
    outcome: VerificationOutcome
    turn_id: str
    turn_status: str
    executed_tools: List[str] = field(default_factory=list)
    verdict: Optional[str] = None
    metric_checked: Optional[str] = None
    post_fix_value: Optional[float] = None
    threshold: Optional[float] = None
    reasoning: str = ""
    raw_output: Optional[Dict[str, Any]] = None
    error: Optional[str] = None


@dataclass
class TrueForgePausedProposal:
    session_id: str
    turn_id: str
    agent_id: str
    tool_call_id: str
    thread_id: str
    tool_name: str
    proposal_id: str
    incident_id: str
    action: str
    target: str
    change_id: str
    reason: str
    executed_tools: List[str] = field(default_factory=list)
    investigation_artifacts: Dict[str, Any] = field(default_factory=dict)
    environment: str = ""
    config_key: str = ""
    expected_current_value: Any = None
    proposed_value: Any = None
    rollback_params: Dict[str, Any] = field(default_factory=dict)
    action_payload_hash: str = ""


@dataclass
class TrueForgeReadonlyInvestigationResult:
    session_id: str
    turn_id: str
    incident_id: str
    model_name: str
    executed_tools: List[str] = field(default_factory=list)
    evidence_tools_succeeded: List[str] = field(default_factory=list)
    intel_tools_succeeded: List[str] = field(default_factory=list)
    artifacts: Dict[str, Any] = field(default_factory=dict)
    assistant_summary: str = ""
    turn_status: str = "done"
    identity_limitations: List[str] = field(default_factory=list)


class TrueForgeAdapter:
    """Thin HTTP/MCP client bridging GatewayController with TrueForge (:8790) and Actions MCP (:8792)."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        actions_mcp_url: Optional[str] = None,
        timeout_s: float = 900.0,
        actions_mcp_timeout_s: Optional[float] = None,
        metrics: Optional[Any] = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("TRUEFORGE_URL") or "http://localhost:8790").rstrip("/")
        self.actions_mcp_url = (
            actions_mcp_url or os.environ.get("ACTIONS_MCP_SSE_URL") or "http://127.0.0.1:8792/sse"
        )
        is_prod, prod_err = resolve_production_mode()
        if prod_err:
            raise TrueForgeAdapterError(prod_err)
        env_mode = "production" if is_prod else os.environ.get("AEGIS_ENV", "development")
        validate_transport_config(self.base_url, env_mode=env_mode)
        validate_transport_config(self.actions_mcp_url, env_mode=env_mode)
        self.timeout_s = timeout_s
        raw_act_to = (
            actions_mcp_timeout_s
            if actions_mcp_timeout_s is not None
            else os.environ.get("AEGIS_ACTIONS_MCP_TIMEOUT_S", "30.0")
        )
        try:
            self.actions_mcp_timeout_s = max(1.0, float(raw_act_to))
        except Exception:
            self.actions_mcp_timeout_s = 30.0
        self.metrics = metrics

    @staticmethod
    def _is_rate_limit_error(msg: str) -> bool:
        low = (msg or "").lower()
        return "429" in low or "resource_exhausted" in low or "quota exceeded" in low

    @staticmethod
    def _is_daily_quota_error(msg: str) -> bool:
        """Return True when a 429 reflects daily quota (TPD) or multi-minute exhaustion rather than short-window TPM."""
        import re
        low = (msg or "").lower()
        if "tokens per day" in low or "(tpd)" in low:
            return True
        return bool(re.search(r"try again in\s+(?:[0-9]+h|[0-9]+m)", low))

    @staticmethod
    def _is_timeout_error(msg: str) -> bool:
        low = (msg or "").lower()
        return "timed out" in low or "timeout" in low

    @staticmethod
    def _extract_retry_after_seconds(msg: str, default_s: float = 10.0) -> float:
        """Extract provider-requested retry delay (e.g. Groq/Gemini 429), bounded to [2.0, 35.0]s."""
        import re
        m = re.search(r"try again in\s+([0-9]+(?:\.[0-9]+)?)s|retry in\s+([0-9]+(?:\.[0-9]+)?)s", msg or "", re.IGNORECASE)
        if m:
            raw = m.group(1) or m.group(2)
            try:
                val = float(raw) + 1.5
                return max(2.0, min(val, 35.0))
            except (TypeError, ValueError):
                pass
        return default_s

    def _request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        timeout: float = 15.0,
        max_429_retries: int = 2,
    ) -> Dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req_id, _ = get_correlation_context()
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if req_id:
            headers["X-Request-ID"] = req_id
        for attempt in range(max_429_retries + 1):
            req = urllib.request.Request(
                f"{self.base_url}{path}",
                data=data,
                headers=headers,
                method=method,
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                if exc.code == 429 and attempt < max_429_retries and "tool_approval" not in path:
                    ra = exc.headers.get("Retry-After") if exc.headers else None
                    delay = float(ra) + 1.0 if (ra and ra.replace(".", "", 1).isdigit()) else self._extract_retry_after_seconds(err_body, 8.0)
                    time.sleep(max(2.0, min(delay, 35.0)))
                    continue
                raise TrueForgeAdapterError(f"TrueForge HTTP {exc.code} on {method} {path}: {err_body}") from exc
            except Exception as exc:
                raise TrueForgeAdapterError(f"TrueForge request failed on {method} {path}: {exc}") from exc
        raise TrueForgeAdapterError(f"TrueForge request exhausted 429 retries on {method} {path}")

    def find_orchestrator_agent_id(self, name: str = "incident-orchestrator") -> str:
        res = self._request("GET", "/api/v1/agents")
        for agent in res.get("data", []):
            if agent.get("name") == name and agent.get("id"):
                return str(agent["id"])
        raise TrueForgeAdapterError(f"Agent '{name}' is not registered in TrueForge at {self.base_url}")

    def start_incident_turn(self, alert_payload: Dict[str, Any], agent_name: str = "incident-orchestrator") -> TrueForgePausedProposal:
        t0 = time.monotonic()
        inc_id = str(alert_payload.get("incident_id") or "") or None
        log_event(_tf_logger, logging.INFO, "trueforge.turn.started", incident_id=inc_id, outcome="started")
        try:
            agent_id = self.find_orchestrator_agent_id(agent_name)
            sess_res = self._request("POST", "/api/v1/sessions", {"agent": {"name": agent_name}})
            session_id = str(sess_res.get("data", {}).get("id", ""))
            if not session_id:
                raise TrueForgeAdapterError("TrueForge session creation returned no session id.")

            turn_res = self._request(
                "POST",
                f"/api/v1/sessions/{session_id}/turns",
                {
                    "stream": False,
                    "input": [{"type": "user.message", "content": json.dumps(alert_payload)}],
                },
            )
            turn_id = str(turn_res.get("data", {}).get("id", ""))
            if not turn_id:
                raise TrueForgeAdapterError("TrueForge turn creation returned no turn id.")

            status, turn_id, turn_state, accumulated_events, accumulated_tools = self._poll_with_rate_limit_resume(
                session_id=session_id,
                turn_id=turn_id,
                t0=t0,
                incident_id=inc_id,
                resume_prompt=(
                    "Previous step paused cleanly on provider rate limit. "
                    "Do NOT repeat already completed sub-agents or tool calls; retry only any failed step, "
                    "complete remaining investigation/ranking/validate_proposal checks, and pause at apply_fix."
                ),
                max_rl_retries=18,
                require_approval_pause=True,
            )

            if status == "error":
                raise TrueForgeAdapterError(f"TrueForge turn {turn_id} failed: {turn_state.get('message', 'unknown error')}")

            req_actions = turn_state.get("required_actions") or []
            has_approval_pause = status == "paused" or any(
                isinstance(a, dict) and a.get("type") == "tool.approval_required" for a in req_actions
            )
            if not has_approval_pause:
                raise TrueForgeAdapterError(
                    f"TrueForge turn {turn_id} ended with status '{status}' without pausing at approval gate."
                )

            paused = self._extract_paused_proposal(session_id, turn_id, agent_id, accumulated_events, accumulated_tools)
            dur = (time.monotonic() - t0) * 1000.0
            if self.metrics is not None:
                self.metrics.record_trueforge_turn("success")
                self.metrics.observe_latency("trueforge_turn", dur)
            log_event(
                _tf_logger,
                logging.INFO,
                "trueforge.turn.completed",
                incident_id=paused.incident_id or inc_id,
                proposal_id=paused.proposal_id,
                outcome="paused_for_approval",
                duration_ms=dur,
                trueforge_session_id=session_id,
                trueforge_turn_id=turn_id,
            )
            return paused
        except TrueForgeAdapterError as exc:
            dur = (time.monotonic() - t0) * 1000.0
            if self.metrics is not None:
                err_s = str(exc)
                if self._is_rate_limit_error(err_s):
                    self.metrics.record_gemini_rate_limit()
                    self.metrics.record_trueforge_turn("rate_limited")
                elif self._is_timeout_error(err_s):
                    self.metrics.record_trueforge_turn("timeout")
                else:
                    self.metrics.record_trueforge_turn("failure")
                self.metrics.observe_latency("trueforge_turn", dur)
            log_event(
                _tf_logger,
                logging.ERROR,
                "trueforge.turn.failed",
                incident_id=inc_id,
                outcome="failed",
                duration_ms=dur,
                error=str(exc),
            )
            raise

    @classmethod
    def _latest_validate_proposal_status(cls, events: List[Dict[str, Any]]) -> Optional[str]:
        """Return 'passed' or 'failed' from the latest validate_proposal tool.response, if any."""
        call_map: Dict[str, str] = {}
        for ev in events:
            for tc in ev.get("tool_calls") or ev.get("toolCalls") or []:
                tc_id = str(tc.get("id") or tc.get("tool_call_id") or "")
                fn = cls._resolve_tool_call_name(tc)
                if tc_id and fn:
                    call_map[tc_id] = fn
        latest: Optional[str] = None
        for ev in events:
            if ev.get("type") != "tool.response":
                continue
            tc_id = str(ev.get("tool_call_id") or "")
            t_name = cls._normalize_tool_name(ev.get("tool_name") or call_map.get(tc_id) or "")
            if t_name != "validate_proposal":
                continue
            parsed = cls._unwrap_tool_response_json(ev.get("content"))
            if isinstance(parsed, dict) and parsed.get("status"):
                latest = str(parsed.get("status")).strip().lower()
        return latest

    def _poll_with_rate_limit_resume(
        self,
        session_id: str,
        turn_id: str,
        t0: float,
        incident_id: str,
        resume_prompt: str,
        max_rl_retries: int = 18,
        require_approval_pause: bool = False,
        max_progression_resumes: int = 2,
    ) -> tuple[str, str, Dict[str, Any], List[Dict[str, Any]], List[str]]:
        """Poll a TrueForge turn, resuming on HTTP 429 and enforcing mandatory workflow progression."""
        status = self._poll_turn_until_settled(session_id, turn_id)
        turn_state = self._request("GET", f"/api/v1/sessions/{session_id}/turns/{turn_id}").get("data", {}).get("state", {})
        events = self.list_turn_events(session_id, turn_id)
        accumulated_events = list(events)
        accumulated_tools = list(self._extract_tool_names(events))

        rl_attempt = 0
        prog_attempt = 0
        while True:
            if any(self._normalize_tool_name(t) == "apply_fix" for t in accumulated_tools):
                break

            val_status = self._latest_validate_proposal_status(accumulated_events)
            if val_status == "failed":
                raise TrueForgeAdapterError(
                    f"Proposal validation failed on incident {incident_id or 'unknown'}; refusing to proceed to apply_fix."
                )

            if status == "error":
                if rl_attempt >= max_rl_retries:
                    break
                err_msg = str(turn_state.get("message", ""))
                if not self._is_rate_limit_error(err_msg) or self._is_daily_quota_error(err_msg):
                    break
                retry_after_s = self._extract_retry_after_seconds(err_msg, default_s=0.0)
                exp_s = min(5.0 * (2 ** rl_attempt), 55.0)
                base_wait = max(retry_after_s + 1.0, exp_s * 0.5) if retry_after_s > 0.0 else exp_s
                wait_s = round(min(max(base_wait + random.uniform(0.5, 2.5), 2.0), 64.0), 2)
                if (time.monotonic() - t0) + wait_s + 5.0 >= self.timeout_s:
                    break
                rl_attempt += 1
                log_event(_tf_logger, logging.WARNING, "trueforge.turn.rate_limit_backoff", incident_id=incident_id, attempt=rl_attempt, wait_s=wait_s)
                time.sleep(wait_s)
                next_prompt = resume_prompt
            elif status == "done" and require_approval_pause:
                if prog_attempt >= max_progression_resumes:
                    break
                if (time.monotonic() - t0) + 5.0 >= self.timeout_s:
                    break
                prog_attempt += 1
                if val_status == "passed":
                    next_prompt = (
                        "validate_proposal already passed. Do NOT re-run validate_proposal or earlier tools. "
                        "Immediately call apply_fix(incident_id, proposal_id, action, target, change_id, reason) "
                        "using the exact validated IDs to pause for human approval."
                    )
                else:
                    next_prompt = (
                        "Mandatory workflow incomplete: do NOT repeat already-executed evidence or ranking tools. "
                        "Call validate_proposal(incident_id, proposal_id, action, target, change_id) for the leading root cause, "
                        "and once status='passed', immediately call apply_fix(...) to pause for human approval."
                    )
                log_event(
                    _tf_logger,
                    logging.INFO,
                    "trueforge.turn.progression_resume",
                    incident_id=incident_id,
                    attempt=prog_attempt,
                    validation_status=val_status or "pending",
                )
            else:
                break

            retry_turn = self._request(
                "POST",
                f"/api/v1/sessions/{session_id}/turns",
                {
                    "stream": False,
                    "previous_turn_id": "auto",
                    "input": [{"type": "user.message", "content": next_prompt}],
                },
            )
            turn_id = str(retry_turn.get("data", {}).get("id", ""))
            if not turn_id:
                break
            status = self._poll_turn_until_settled(session_id, turn_id)
            turn_state = self._request("GET", f"/api/v1/sessions/{session_id}/turns/{turn_id}").get("data", {}).get("state", {})
            events = self.list_turn_events(session_id, turn_id)
            accumulated_events.extend(events)
            accumulated_tools.extend(self._extract_tool_names(events))
        return status, turn_id, turn_state, accumulated_events, accumulated_tools

    @staticmethod
    def _is_transient_poll_error(exc: Exception) -> bool:
        cause = getattr(exc, "__cause__", None)
        if isinstance(cause, urllib.error.HTTPError):
            return int(getattr(cause, "code", 0)) in (500, 502, 503, 504)
        if isinstance(cause, (urllib.error.URLError, TimeoutError, OSError)):
            return True
        msg = str(exc).lower()
        return any(f"http {code}" in msg for code in (500, 502, 503, 504))

    def _poll_turn_until_settled(self, session_id: str, turn_id: str, max_transient_retries: int = 3) -> str:
        deadline = time.monotonic() + self.timeout_s
        consecutive_transient = 0
        while time.monotonic() < deadline:
            try:
                turn = self._request("GET", f"/api/v1/sessions/{session_id}/turns/{turn_id}").get("data", {})
                consecutive_transient = 0
            except TrueForgeAdapterError as exc:
                if not self._is_transient_poll_error(exc):
                    raise
                consecutive_transient += 1
                if consecutive_transient > max_transient_retries:
                    raise
                remaining = deadline - time.monotonic()
                backoff = min(0.5 * consecutive_transient, max(0.0, remaining))
                if backoff <= 0:
                    break
                time.sleep(backoff)
                continue
            status = str(turn.get("state", {}).get("status", ""))
            if status and status != "running":
                return status
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(1.5, remaining))
        raise TrueForgeAdapterError(f"Timed out after {self.timeout_s}s waiting for TrueForge turn {turn_id}.")

    def list_turn_events(self, session_id: str, turn_id: str) -> List[Dict[str, Any]]:
        res = self._request("GET", f"/api/v1/sessions/{session_id}/turns/{turn_id}/events")
        data = res.get("data", [])
        return data if isinstance(data, list) else []

    @classmethod
    def _extract_tool_names(cls, events: List[Dict[str, Any]]) -> List[str]:
        names: List[str] = []
        for ev in events:
            for tc in ev.get("tool_calls") or ev.get("toolCalls") or []:
                fn = cls._resolve_tool_call_name(tc)
                if fn:
                    names.append(str(fn))
        return names

    @staticmethod
    def _normalize_tool_name(raw_name: Any) -> str:
        name = str(raw_name or "").strip()
        for sep in ("__", "."):
            if sep in name:
                name = name.rsplit(sep, 1)[-1]
        return name

    @classmethod
    def _resolve_tool_call_name(cls, tc: Dict[str, Any]) -> str:
        """Resolve normalized MCP tool name, unwrapping TrueForge deferred `call_tool` envelopes."""
        fn_obj = tc.get("function") or {}
        raw_fn = fn_obj.get("name") or tc.get("name")
        norm = cls._normalize_tool_name(raw_fn)
        if norm == "call_tool":
            raw_args = fn_obj.get("arguments") or tc.get("arguments")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args if isinstance(raw_args, dict) else {})
            except Exception:
                args = {}
            if isinstance(args, dict):
                inner = cls._normalize_tool_name(args.get("tool_name"))
                if inner:
                    return inner
        return norm

    @staticmethod
    def _unwrap_tool_response_json(raw_content: Any) -> Optional[Dict[str, Any]]:
        """Safely parses raw tool.response JSON (and unwraps MCP content envelope) without raising."""
        if isinstance(raw_content, dict):
            parsed: Any = raw_content
        elif isinstance(raw_content, str) and raw_content.strip():
            try:
                parsed = json.loads(raw_content)
            except Exception:
                return None
        else:
            return None

        if isinstance(parsed, dict) and isinstance(parsed.get("result"), dict) and "success" not in parsed:
            parsed = parsed["result"]

        if isinstance(parsed, dict) and isinstance(parsed.get("content"), list) and "success" not in parsed:
            first = parsed["content"][0] if parsed["content"] else {}
            if isinstance(first, dict) and isinstance(first.get("text"), str):
                try:
                    parsed = json.loads(first["text"])
                except Exception:
                    return None

        return parsed if isinstance(parsed, dict) else None

    @classmethod
    def _extract_investigation_artifacts(
        cls,
        events: List[Dict[str, Any]],
        target_tools: Optional[set[str]] = None,
    ) -> Dict[str, Any]:
        """Extracts verified structured tool.response outputs from TrueForge turn events."""
        allowed = target_tools if target_tools is not None else {
            "search_logs",
            "query_metrics",
            "get_deploy_history",
            "rank_root_causes",
            "validate_proposal",
        }
        call_id_to_tool: Dict[str, str] = {}
        for ev in events:
            for tc in ev.get("tool_calls") or ev.get("toolCalls") or []:
                tc_id = str(tc.get("id") or "").strip()
                t_name = cls._resolve_tool_call_name(tc)
                if tc_id and t_name in allowed:
                    call_id_to_tool[tc_id] = t_name

        artifacts: Dict[str, Any] = {}
        for ev in events:
            if ev.get("type") != "tool.response":
                continue
            ev_tc_id = str(ev.get("tool_call_id") or ev.get("toolCallId") or "").strip()
            t_name = call_id_to_tool.get(ev_tc_id)
            if not t_name:
                continue
            parsed = cls._unwrap_tool_response_json(ev.get("content"))
            if not parsed or parsed.get("success") is not True:
                continue
            artifacts[t_name] = parsed
        return artifacts

    @staticmethod
    def build_readonly_agent_spec(model_name: str = "google-gemini/gemini-3-6-flash") -> Dict[str, Any]:
        """Build an inline AgentSpec strictly exposing only read-only Evidence and Intel tools."""
        eff_model = (model_name or "google-gemini/gemini-3-6-flash").strip()
        instructions = (
            "You are the read-only AEGIS Incident Investigation Agent.\n"
            "Investigate the incoming alert JSON using ONLY the six approved read-only Evidence and Incident Intel tools.\n"
            "STRICT RULES:\n"
            "1. Use ONLY the exact incident_id from the incoming alert payload on every query.\n"
            "2. Run all three Evidence tools (search_logs, query_metrics, get_deploy_history) using that exact incident_id.\n"
            "3. Run Incident Intel tools (recall_similar_incidents and rank_root_causes with that exact incident_id, plus get_runbook).\n"
            "4. NEVER invoke or attempt apply_fix, validate_proposal, verify_fix, or any write/destructive tool.\n"
            "5. Produce a concise diagnostic summary citing only observed tool findings."
        )
        return {
            "model": {
                "type": "fixed",
                "name": eff_model,
                "params": {"reasoning_effort": "medium"},
            },
            "instructions": instructions,
            "mcp_servers": [
                {
                    "name": "incident-evidence",
                    "enable_tools": list(READONLY_EVIDENCE_TOOLS),
                    "disable_tools": [],
                    "preload_tools": list(READONLY_EVIDENCE_TOOLS),
                    "require_approval_for_tools": [],
                    "preload": True,
                },
                {
                    "name": "incident-intel",
                    "enable_tools": list(READONLY_INTEL_TOOLS),
                    "disable_tools": ["validate_proposal", "verify_fix"],
                    "preload_tools": list(READONLY_INTEL_TOOLS),
                    "require_approval_for_tools": [],
                    "preload": True,
                },
            ],
            "config": {
                "iteration_limit": 32,
                "sandbox": {"enabled": False, "file_downloads": False},
                "dynamic_sub_agents": {"enabled": False},
                "context_management": {
                    "compaction": {"enabled": True},
                    "large_tool_response": {"enabled": True},
                },
                "generative_ui": {"enabled": False},
                "ask_user_questions": {"enabled": False},
                "web_search": {"enabled": False},
                "memory": {"enabled": False},
            },
        }

    @staticmethod
    def _extract_assistant_text(events: List[Dict[str, Any]], turn_state: Dict[str, Any]) -> str:
        """Extract final assistant text from turn state or terminal model.message event."""
        candidates: List[Any] = []
        output = turn_state.get("output")
        if isinstance(output, dict):
            candidates.append(output.get("content"))
        for ev in reversed(events):
            if ev.get("type") == "model.message":
                candidates.append(ev.get("content"))
                break
        for content in candidates:
            if isinstance(content, str) and content.strip():
                return content.strip()
            if isinstance(content, list):
                parts: List[str] = []
                for item in content:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        parts.append(item["text"])
                joined = "\n".join(p for p in parts if p.strip()).strip()
                if joined:
                    return joined
        return ""

    @classmethod
    def _validate_readonly_events(
        cls,
        expected_incident_id: str,
        events: List[Dict[str, Any]],
        turn_state: Dict[str, Any],
        turn_status: str,
    ) -> tuple[Dict[str, Any], List[str], List[str], str, List[str]]:
        """Validate turn outcome, strict tool allowlist, per-tool identity, and artifact bounds."""
        if turn_status != "done":
            raise TrueForgeAdapterError(
                f"Read-only TrueForge turn ended with non-done status '{turn_status}'."
            )
        req_actions = turn_state.get("required_actions") or []
        if req_actions:
            raise TrueForgeAdapterError(
                f"Read-only TrueForge turn returned non-empty required_actions ({len(req_actions)})."
            )
        if any(ev.get("type") == "tool.approval_required" for ev in events):
            raise TrueForgeAdapterError("Read-only TrueForge turn emitted unexpected tool.approval_required event.")

        call_meta: Dict[str, tuple[str, str, Dict[str, Any]]] = {}
        for ev in events:
            for tc in ev.get("tool_calls") or ev.get("toolCalls") or []:
                tc_id = str(tc.get("id") or "").strip()
                fn_obj = tc.get("function") or {}
                raw_name = str(fn_obj.get("name") or tc.get("name") or "").strip()
                norm_name = cls._normalize_tool_name(raw_name)
                if not norm_name or norm_name not in _READONLY_ALLOWED_TOOLS:
                    raise TrueForgeAdapterError(
                        f"Disallowed tool '{raw_name}' invoked during read-only investigation."
                    )
                if not tc_id:
                    raise TrueForgeAdapterError(f"Malformed tool call missing id for '{raw_name}'.")
                raw_args = fn_obj.get("arguments")
                if raw_args is None:
                    args_dict: Dict[str, Any] = {}
                elif isinstance(raw_args, dict):
                    args_dict = dict(raw_args)
                elif isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                    except Exception as exc:
                        raise TrueForgeAdapterError(
                            f"Malformed JSON arguments for tool '{norm_name}': {exc}"
                        ) from exc
                    if not isinstance(parsed_args, dict):
                        raise TrueForgeAdapterError(
                            f"Tool '{norm_name}' arguments must be a JSON object."
                        )
                    args_dict = parsed_args
                else:
                    raise TrueForgeAdapterError(f"Unsupported argument type for tool '{norm_name}'.")
                call_meta[tc_id] = (raw_name, norm_name, args_dict)

        if not call_meta:
            raise TrueForgeAdapterError("Read-only TrueForge turn completed without invoking any investigation tools.")

        evidence_ok: List[str] = []
        intel_ok: List[str] = []
        identity_bound_intel_ok = False
        limitations: List[str] = []
        responded_ids: set[str] = set()

        for ev in events:
            if ev.get("type") != "tool.response":
                continue
            ev_tc_id = str(ev.get("tool_call_id") or ev.get("toolCallId") or "").strip()
            if ev_tc_id not in call_meta:
                raise TrueForgeAdapterError(
                    f"Unexpected tool.response referencing unknown or disallowed tool_call_id '{ev_tc_id}'."
                )
            _, norm_name, args_dict = call_meta[ev_tc_id]
            parsed = cls._unwrap_tool_response_json(ev.get("content"))
            if parsed is None:
                raise TrueForgeAdapterError(
                    f"Tool '{norm_name}' returned malformed or non-JSON response payload."
                )
            if parsed.get("success") is not True:
                err_msg = str(parsed.get("error") or "tool returned success != True")
                raise TrueForgeAdapterError(f"Tool '{norm_name}' failed: {err_msg}")

            if norm_name in _INCIDENT_BOUND_ARG_AND_RESP_TOOLS:
                arg_inc = str(args_dict.get("incident_id") or "").strip()
                resp_inc = str(parsed.get("incident_id") or "").strip()
                if not arg_inc:
                    raise TrueForgeAdapterError(f"Tool '{norm_name}' arguments omitted required incident_id.")
                if arg_inc != expected_incident_id:
                    raise TrueForgeAdapterError(
                        f"Incident identity mismatch in '{norm_name}' arguments: expected '{expected_incident_id}', got '{arg_inc}'."
                    )
                if not resp_inc:
                    raise TrueForgeAdapterError(f"Tool '{norm_name}' output omitted incident_id.")
                if resp_inc != expected_incident_id:
                    raise TrueForgeAdapterError(
                        f"Incident identity mismatch in '{norm_name}' output: expected '{expected_incident_id}', got '{resp_inc}'."
                    )
            elif norm_name in _INCIDENT_BOUND_ARG_ONLY_TOOLS:
                arg_inc = str(args_dict.get("incident_id") or "").strip()
                if not arg_inc:
                    raise TrueForgeAdapterError(f"Tool '{norm_name}' arguments omitted required incident_id.")
                if arg_inc != expected_incident_id:
                    raise TrueForgeAdapterError(
                        f"Incident identity mismatch in '{norm_name}' arguments: expected '{expected_incident_id}', got '{arg_inc}'."
                    )
                note = "recall_similar_incidents response does not echo querying incident_id; verified via argument contract."
                if note not in limitations:
                    limitations.append(note)
            else:
                # get_runbook carries no incident_id in arguments or response.
                if not isinstance(parsed.get("content"), str) or not parsed.get("content", "").strip():
                    raise TrueForgeAdapterError("Tool 'get_runbook' returned empty runbook content.")
                note = "get_runbook carries no incident_id in contract and cannot independently prove incident identity."
                if note not in limitations:
                    limitations.append(note)

            responded_ids.add(ev_tc_id)
            if norm_name in READONLY_EVIDENCE_TOOLS:
                evidence_ok.append(norm_name)
            elif norm_name in READONLY_INTEL_TOOLS:
                intel_ok.append(norm_name)
                if norm_name in ("rank_root_causes", "recall_similar_incidents"):
                    identity_bound_intel_ok = True

        missing_responses = [call_meta[cid][1] for cid in call_meta if cid not in responded_ids]
        if missing_responses:
            raise TrueForgeAdapterError(
                f"Tool call(s) missing valid tool.response: {', '.join(missing_responses)}."
            )

        if not evidence_ok:
            raise TrueForgeAdapterError(
                "Read-only investigation failed: at least one successful Evidence tool call is required."
            )
        if not intel_ok or not identity_bound_intel_ok:
            raise TrueForgeAdapterError(
                "Read-only investigation failed: at least one successful incident-bound Incident Intel tool call (rank_root_causes or recall_similar_incidents) is required."
            )

        artifacts = cls._extract_investigation_artifacts(events, target_tools=set(_READONLY_ALLOWED_TOOLS))
        if not artifacts:
            raise TrueForgeAdapterError("Read-only investigation yielded empty structured investigation artifacts.")
        try:
            encoded_artifacts = json.dumps(artifacts).encode("utf-8")
        except Exception as exc:
            raise TrueForgeAdapterError(f"Investigation artifacts not JSON-serializable: {exc}") from exc
        if len(encoded_artifacts) > _MAX_READONLY_ARTIFACTS_BYTES:
            raise TrueForgeAdapterError(
                f"Investigation artifacts exceed size limit ({len(encoded_artifacts)} > {_MAX_READONLY_ARTIFACTS_BYTES} bytes)."
            )

        raw_assistant = cls._extract_assistant_text(events, turn_state)
        assistant_summary = sanitize_log_text(raw_assistant, max_len=_MAX_READONLY_REPORT_CHARS) if raw_assistant else ""
        return artifacts, evidence_ok, intel_ok, assistant_summary, limitations

    def run_readonly_investigation_turn(
        self,
        alert_payload: Dict[str, Any],
        model_name: str = "google-gemini/gemini-3-6-flash",
    ) -> TrueForgeReadonlyInvestigationResult:
        """Create an isolated inline session and run one non-streaming read-only investigation turn."""
        t0 = time.monotonic()
        inc_id = str(alert_payload.get("incident_id") or "").strip()
        if not inc_id:
            raise TrueForgeAdapterError("Read-only investigation requires non-empty alert incident_id.")

        log_event(_tf_logger, logging.INFO, "trueforge.readonly_turn.started", incident_id=inc_id, outcome="started")
        try:
            agent_spec = self.build_readonly_agent_spec(model_name=model_name)
            sess_res = self._request("POST", "/api/v1/sessions", {"agent": {"spec": agent_spec}})
            session_id = str(sess_res.get("data", {}).get("id", "")).strip()
            if not session_id:
                raise TrueForgeAdapterError("TrueForge inline session creation returned no session id.")

            turn_res = self._request(
                "POST",
                f"/api/v1/sessions/{session_id}/turns",
                {
                    "stream": False,
                    "input": [{"type": "user.message", "content": json.dumps(alert_payload)}],
                },
            )
            turn_id = str(turn_res.get("data", {}).get("id", "")).strip()
            if not turn_id:
                raise TrueForgeAdapterError("TrueForge read-only turn creation returned no turn id.")

            status = self._poll_turn_until_settled(session_id, turn_id)
            turn_state = self._request("GET", f"/api/v1/sessions/{session_id}/turns/{turn_id}").get("data", {}).get("state", {})
            if status == "error":
                raise TrueForgeAdapterError(
                    f"TrueForge read-only turn {turn_id} failed: {turn_state.get('message', 'unknown error')}"
                )
            events = self.list_turn_events(session_id, turn_id)
            executed_tools = self._extract_tool_names(events)
            artifacts, ev_ok, int_ok, summary, limitations = self._validate_readonly_events(
                expected_incident_id=inc_id,
                events=events,
                turn_state=turn_state,
                turn_status=status,
            )

            dur = (time.monotonic() - t0) * 1000.0
            if self.metrics is not None:
                self.metrics.record_trueforge_turn("success")
                self.metrics.observe_latency("trueforge_turn", dur)
            log_event(
                _tf_logger,
                logging.INFO,
                "trueforge.readonly_turn.completed",
                incident_id=inc_id,
                outcome="completed",
                duration_ms=dur,
                trueforge_session_id=session_id,
                trueforge_turn_id=turn_id,
            )
            return TrueForgeReadonlyInvestigationResult(
                session_id=session_id,
                turn_id=turn_id,
                incident_id=inc_id,
                model_name=model_name,
                executed_tools=executed_tools,
                evidence_tools_succeeded=ev_ok,
                intel_tools_succeeded=int_ok,
                artifacts=artifacts,
                assistant_summary=summary,
                turn_status=status,
                identity_limitations=limitations,
            )
        except TrueForgeAdapterError as exc:
            dur = (time.monotonic() - t0) * 1000.0
            if self.metrics is not None:
                err_s = str(exc)
                if self._is_rate_limit_error(err_s):
                    self.metrics.record_gemini_rate_limit()
                    self.metrics.record_trueforge_turn("rate_limited")
                elif self._is_timeout_error(err_s):
                    self.metrics.record_trueforge_turn("timeout")
                else:
                    self.metrics.record_trueforge_turn("failure")
                self.metrics.observe_latency("trueforge_turn", dur)
            log_event(
                _tf_logger,
                logging.ERROR,
                "trueforge.readonly_turn.failed",
                incident_id=inc_id,
                outcome="failed",
                duration_ms=dur,
                error=str(exc),
            )
            raise

    @classmethod
    def _extract_paused_proposal(
        cls,
        session_id: str,
        turn_id: str,
        agent_id: str,
        events: List[Dict[str, Any]],
        executed_tools: List[str],
    ) -> TrueForgePausedProposal:
        tool_call_id = ""
        thread_id = "main"
        for ev in reversed(events):
            if ev.get("type") == "tool.approval_required":
                tcs = ev.get("tool_calls") or ev.get("toolCalls") or []
                if tcs:
                    tool_call_id = str(tcs[0].get("id", ""))
                    thread_id = str(ev.get("thread_id") or ev.get("threadId") or "main")
                    break
        if not tool_call_id:
            raise TrueForgeAdapterError(f"TrueForge turn {turn_id} is paused but no tool.approval_required event found.")

        matched_call: Dict[str, Any] = {}
        for ev in events:
            if ev.get("type") == "tool.approval_required":
                continue
            for tc in ev.get("tool_calls") or ev.get("toolCalls") or []:
                if tc.get("id") == tool_call_id and tc.get("function"):
                    matched_call = tc
                    break

        fn_obj = matched_call.get("function") or {}
        tool_name = str(fn_obj.get("name") or "apply_fix")
        raw_args = fn_obj.get("arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except Exception as exc:
            raise TrueForgeAdapterError(f"Malformed tool arguments in TrueForge approval event: {exc}") from exc

        artifacts = cls._extract_investigation_artifacts(events)

        return TrueForgePausedProposal(
            session_id=session_id,
            turn_id=turn_id,
            agent_id=agent_id,
            tool_call_id=tool_call_id,
            thread_id=thread_id,
            tool_name=tool_name,
            proposal_id=str(args.get("proposal_id") or "").strip(),
            incident_id=str(args.get("incident_id") or "").strip(),
            action=str(args.get("action") or "").strip(),
            target=str(args.get("target_service") or args.get("target") or "").strip(),
            change_id=str(args.get("change_id") or "").strip(),
            reason=str(args.get("reason") or "").strip(),
            executed_tools=executed_tools,
            investigation_artifacts=artifacts,
            environment=str(args.get("environment") or "").strip().lower(),
            config_key=str(args.get("config_key") or "").strip(),
            expected_current_value=args.get("expected_current_value"),
            proposed_value=args.get("proposed_value"),
            rollback_params=dict(args.get("rollback_params")) if isinstance(args.get("rollback_params"), dict) else {},
            action_payload_hash=str(args.get("action_payload_hash") or "").strip(),
        )

    def submit_tool_approval(
        self,
        session_id: str,
        turn_id: str,
        tool_call_id: str,
        thread_id: str,
        allow: bool,
        reason: str = "",
    ) -> str:
        """Resume a paused TrueForge tool call via native user.tool_approval event."""
        decision_payload: Dict[str, Any] = {"status": "allow" if allow else "deny"}
        if reason and not allow:
            decision_payload["reason"] = reason
        self._request(
            "POST",
            f"/api/v1/sessions/{session_id}/turns/{turn_id}/events",
            {
                "events": [
                    {
                        "type": "user.tool_approval",
                        "tool_call_id": tool_call_id,
                        "thread_id": thread_id or "main",
                        "approval": decision_payload,
                    }
                ]
            },
        )
        return self._poll_turn_until_settled(session_id, turn_id)

    def execute_approved_fix_via_mcp(
        self,
        proposal: TrueForgePausedProposal,
        approval_token: str,
    ) -> Dict[str, Any]:
        """Execute authorized apply_fix against Actions MCP (:8792) with Gateway-minted HMAC token."""
        actions_token = os.environ.get("ACTIONS_MCP_TOKEN", "").strip()
        if not actions_token:
            raise TrueForgeAdapterError("ACTIONS_MCP_TOKEN is not configured; refusing Actions MCP call.")
        if not approval_token:
            raise TrueForgeAdapterError("Missing Gateway HMAC approval_token.")

        t0 = time.monotonic()
        req_id, _ = get_correlation_context()
        exec_stage = "connect"

        async def _call() -> Dict[str, Any]:
            nonlocal exec_stage
            from mcp import ClientSession
            from mcp.client.sse import sse_client

            headers = {"Authorization": f"Bearer {actions_token}"}
            if req_id:
                headers["X-Request-ID"] = req_id
            async with sse_client(self.actions_mcp_url, headers=headers) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as sess:
                    await sess.initialize()
                    mcp_args: Dict[str, Any] = {
                        "incident_id": proposal.incident_id,
                        "proposal_id": proposal.proposal_id,
                        "action": proposal.action,
                        "target": proposal.target,
                        "target_service": proposal.target,
                        "change_id": proposal.change_id,
                        "reason": proposal.reason,
                        "approval_token": approval_token,
                    }
                    if getattr(proposal, "environment", ""):
                        mcp_args["environment"] = proposal.environment
                    if getattr(proposal, "config_key", ""):
                        mcp_args["config_key"] = proposal.config_key
                    if getattr(proposal, "expected_current_value", None) is not None:
                        mcp_args["expected_current_value"] = proposal.expected_current_value
                    if getattr(proposal, "proposed_value", None) is not None:
                        mcp_args["proposed_value"] = proposal.proposed_value
                    if getattr(proposal, "rollback_params", None):
                        mcp_args["rollback_params"] = proposal.rollback_params
                    if getattr(proposal, "action_payload_hash", ""):
                        mcp_args["action_payload_hash"] = proposal.action_payload_hash
                    exec_stage = "call_tool"
                    res = await sess.call_tool("apply_fix", mcp_args)
                    txt = res.content[0].text if res.content else "{}"
                    return json.loads(txt)

        try:
            out = asyncio.run(asyncio.wait_for(_call(), timeout=self.actions_mcp_timeout_s))
            dur = (time.monotonic() - t0) * 1000.0
            st = str(out.get("status", "unknown"))
            if self.metrics is not None:
                self.metrics.record_mcp_request("actions-mcp", "success" if st == "simulated_applied" else "failure")
                self.metrics.record_actions_execution(st if st in ("simulated_applied", "rejected") else "error")
                if st != "simulated_applied":
                    self.metrics.record_mcp_tool_failure("actions-mcp", "apply_fix")
                self.metrics.observe_latency("actions_mcp_execute", dur)
            log_event(
                _tf_logger,
                logging.INFO,
                "actions_mcp.execute.completed",
                incident_id=proposal.incident_id,
                proposal_id=proposal.proposal_id,
                operation_id=out.get("operation_id"),
                outcome=st,
                duration_ms=dur,
            )
            return out
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            dur = (time.monotonic() - t0) * 1000.0
            kind = "timed out" if isinstance(exc, asyncio.TimeoutError) else "was cancelled"
            uncertain = exec_stage == "call_tool"
            if self.metrics is not None:
                self.metrics.record_mcp_request("actions-mcp", "failure")
                self.metrics.record_actions_execution("error")
                self.metrics.record_mcp_tool_failure("actions-mcp", "apply_fix")
                self.metrics.observe_latency("actions_mcp_execute", dur)
            log_event(
                _tf_logger,
                logging.ERROR,
                "actions_mcp.execute.timeout_or_cancelled",
                incident_id=proposal.incident_id,
                proposal_id=proposal.proposal_id,
                outcome="uncertain" if uncertain else "aborted_before_call",
                duration_ms=dur,
                stage=exec_stage,
                error=type(exc).__name__,
            )
            if uncertain:
                raise TrueForgeAdapterError(
                    f"Actions MCP apply_fix {kind} after {self.actions_mcp_timeout_s:.1f}s during tool execution; "
                    "outcome is uncertain and requires reconciliation (never retrying automatically)."
                ) from exc
            raise TrueForgeAdapterError(
                f"Actions MCP apply_fix {kind} after {self.actions_mcp_timeout_s:.1f}s before tool invocation."
            ) from exc
        except Exception as exc:
            dur = (time.monotonic() - t0) * 1000.0
            if self.metrics is not None:
                self.metrics.record_mcp_request("actions-mcp", "failure")
                self.metrics.record_actions_execution("error")
                self.metrics.record_mcp_tool_failure("actions-mcp", "apply_fix")
                self.metrics.observe_latency("actions_mcp_execute", dur)
            log_event(
                _tf_logger,
                logging.ERROR,
                "actions_mcp.execute.failed",
                incident_id=proposal.incident_id,
                proposal_id=proposal.proposal_id,
                outcome="error",
                duration_ms=dur,
                error=str(exc),
            )
            raise TrueForgeAdapterError(f"Actions MCP apply_fix failed: {exc}") from exc

    def run_verification_followup_turn(
        self,
        session_id: str,
        incident_id: str,
        operation_id: str,
    ) -> TrueForgeVerificationResult:
        """Run a follow-up TrueForge turn so incident-orchestrator calls verify_fix and return structured outcome."""
        prompt = (
            f"Human operator approved the remediation for {incident_id}. "
            f"The authorized Actions MCP execution succeeded with operation_id='{operation_id}'. "
            f"Call verify_fix(incident_id='{incident_id}', operation_id='{operation_id}') on incident-intel "
            f"and produce the concise final incident resolution report."
        )
        t0 = time.monotonic()
        try:
            turn_res = self._request(
                "POST",
                f"/api/v1/sessions/{session_id}/turns",
                {
                    "stream": False,
                    "previous_turn_id": "auto",
                    "input": [{"type": "user.message", "content": prompt}],
                },
            )
            turn_id = str(turn_res.get("data", {}).get("id", ""))
            if not turn_id:
                res = TrueForgeVerificationResult(
                    outcome=VerificationOutcome.VERIFICATION_ERROR,
                    turn_id="",
                    turn_status="error",
                    error="TrueForge follow-up turn creation returned no turn id.",
                )
                log_event(_tf_logger, logging.ERROR, "trueforge.verification.failed", incident_id=incident_id, operation_id=operation_id, outcome=res.outcome.value, duration_ms=(time.monotonic() - t0) * 1000.0, error=res.error)
                return res
            status, turn_id, turn_state, events, executed_tools = self._poll_with_rate_limit_resume(
                session_id=session_id,
                turn_id=turn_id,
                t0=t0,
                incident_id=incident_id,
                resume_prompt=(
                    f"Previous verification turn paused on provider rate limit. "
                    f"Call verify_fix(incident_id='{incident_id}', operation_id='{operation_id}') on incident-intel "
                    f"if not already completed, and return the concise incident resolution report."
                ),
                max_rl_retries=18,
            )
        except TrueForgeAdapterError as exc:
            dur = (time.monotonic() - t0) * 1000.0
            if self.metrics is not None:
                err_s = str(exc)
                if self._is_rate_limit_error(err_s):
                    self.metrics.record_gemini_rate_limit()
                    self.metrics.record_trueforge_turn("rate_limited")
                elif self._is_timeout_error(err_s):
                    self.metrics.record_trueforge_turn("timeout")
                else:
                    self.metrics.record_trueforge_turn("failure")
                self.metrics.observe_latency("trueforge_verification", dur)
            res = TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_ERROR,
                turn_id="",
                turn_status="error",
                error=str(exc),
            )
            log_event(_tf_logger, logging.ERROR, "trueforge.verification.failed", incident_id=incident_id, operation_id=operation_id, outcome=res.outcome.value, duration_ms=dur, error=res.error)
            return res

        if status == "error":
            err_detail = str(turn_state.get("message", "") or f"TrueForge verification follow-up turn {turn_id} ended with status='error'.")
            res = TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_ERROR,
                turn_id=turn_id,
                turn_status=status,
                executed_tools=executed_tools,
                error=err_detail,
            )
            log_event(_tf_logger, logging.ERROR, "trueforge.verification.failed", incident_id=incident_id, operation_id=operation_id, outcome=res.outcome.value, duration_ms=(time.monotonic() - t0) * 1000.0, error=res.error)
            return res
        res = self._extract_verify_fix_result(events, turn_id, status, executed_tools)
        log_event(
            _tf_logger,
            logging.INFO if res.outcome == VerificationOutcome.VERIFIED_RECOVERED else logging.WARNING,
            "trueforge.verification.completed",
            incident_id=incident_id,
            operation_id=operation_id,
            outcome=res.outcome.value,
            duration_ms=(time.monotonic() - t0) * 1000.0,
            error=res.error,
        )
        return res

    def run_replan_turn(
        self,
        session_id: str,
        incident_id: str,
        failed_proposal_id: str,
        failed_action: str,
        verification_details: str,
        attempt_number: int = 2,
        agent_name: str = "incident-orchestrator",
    ) -> TrueForgePausedProposal:
        """Advance an active TrueForge session to re-plan with the next candidate cause after verification failed."""
        new_prop_hint = f"PROP-{incident_id}-{attempt_number}"
        prompt = (
            f"Verification of previous proposal '{failed_proposal_id}' (action '{failed_action}') FAILED: "
            f"{verification_details}. "
            f"Discard that failed hypothesis/action and re-plan attempt #{attempt_number} using the NEXT ranked candidate root cause. "
            f"Generate a NEW proposal_id (e.g. '{new_prop_hint}'), call validate_proposal on incident-intel first, "
            f"emit a concise pre-approval brief, and invoke apply_fix on incident-actions to pause for fresh human approval."
        )
        t0 = time.monotonic()
        agent_id = self.find_orchestrator_agent_id(agent_name)
        turn_res = self._request(
            "POST",
            f"/api/v1/sessions/{session_id}/turns",
            {
                "stream": False,
                "previous_turn_id": "auto",
                "input": [{"type": "user.message", "content": prompt}],
            },
        )
        turn_id = str(turn_res.get("data", {}).get("id", ""))
        if not turn_id:
            raise TrueForgeAdapterError("TrueForge re-plan turn creation returned no turn id.")

        status = self._poll_turn_until_settled(session_id, turn_id)
        turn_state = self._request("GET", f"/api/v1/sessions/{session_id}/turns/{turn_id}").get("data", {}).get("state", {})
        events = self.list_turn_events(session_id, turn_id)
        executed_tools = self._extract_tool_names(events)
        if status == "error":
            raise TrueForgeAdapterError(f"TrueForge re-plan turn {turn_id} failed: {turn_state.get('message', 'unknown error')}")

        req_actions = turn_state.get("required_actions") or []
        has_approval_pause = status == "paused" or any(
            isinstance(a, dict) and a.get("type") == "tool.approval_required" for a in req_actions
        )
        if not has_approval_pause:
            raise TrueForgeAdapterError(
                f"TrueForge re-plan turn {turn_id} ended with status '{status}' without pausing at approval gate."
            )
        paused = self._extract_paused_proposal(session_id, turn_id, agent_id, events, executed_tools)
        dur = (time.monotonic() - t0) * 1000.0
        log_event(
            _tf_logger,
            logging.INFO,
            "trueforge.replan.paused",
            incident_id=incident_id,
            proposal_id=paused.proposal_id,
            outcome="paused_for_approval",
            duration_ms=dur,
            trueforge_session_id=session_id,
            trueforge_turn_id=turn_id,
        )
        return paused

    @classmethod
    def _extract_verify_fix_result(
        cls,
        events: List[Dict[str, Any]],
        turn_id: str,
        turn_status: str,
        executed_tools: List[str],
    ) -> TrueForgeVerificationResult:
        verify_call_ids: List[str] = []
        for ev in events:
            for tc in ev.get("tool_calls") or ev.get("toolCalls") or []:
                if cls._resolve_tool_call_name(tc) == "verify_fix":
                    tc_id = str(tc.get("id") or "").strip()
                    if tc_id:
                        verify_call_ids.append(tc_id)

        if not verify_call_ids:
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                turn_id=turn_id,
                turn_status=turn_status,
                executed_tools=executed_tools,
                reasoning="Follow-up turn completed without invoking verify_fix.",
            )

        raw_content: Any = None
        for ev in reversed(events):
            if ev.get("type") == "tool.response":
                ev_tc_id = str(ev.get("tool_call_id") or ev.get("toolCallId") or "").strip()
                if ev_tc_id in verify_call_ids:
                    raw_content = ev.get("content")
                    break

        if raw_content is None or (isinstance(raw_content, str) and not raw_content.strip()):
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                turn_id=turn_id,
                turn_status=turn_status,
                executed_tools=executed_tools,
                reasoning="verify_fix was invoked but no tool.response content was recorded.",
            )

        parsed = cls._unwrap_tool_response_json(raw_content)
        if parsed is None:
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                turn_id=turn_id,
                turn_status=turn_status,
                executed_tools=executed_tools,
                reasoning="Malformed or non-object verify_fix JSON output.",
            )

        if parsed.get("success") is False:
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_ERROR,
                turn_id=turn_id,
                turn_status=turn_status,
                executed_tools=executed_tools,
                raw_output=parsed,
                error=str(parsed.get("error") or "verify_fix returned success=False"),
            )

        if parsed.get("success") is not True:
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                turn_id=turn_id,
                turn_status=turn_status,
                executed_tools=executed_tools,
                raw_output=parsed,
                reasoning="verify_fix output missing explicit success=True.",
            )

        verdict = str(parsed.get("verdict") or "").strip().lower()
        metric_checked = parsed.get("metric_checked")
        post_fix_val = parsed.get("post_fix_value")
        threshold_val = parsed.get("threshold")
        reasoning = str(parsed.get("reasoning") or "").strip()

        def _to_float(val: Any) -> Optional[float]:
            try:
                return float(val) if val is not None else None
            except (TypeError, ValueError):
                return None

        if verdict == "recovered":
            outcome = VerificationOutcome.VERIFIED_RECOVERED
        elif verdict in ("still_failing", "partially_recovered", "not_recovered", "failed"):
            outcome = VerificationOutcome.VERIFIED_FAILED
        else:
            outcome = VerificationOutcome.VERIFICATION_INCONCLUSIVE
            if not reasoning:
                reasoning = f"Unrecognized or missing verify_fix verdict '{verdict}'."

        return TrueForgeVerificationResult(
            outcome=outcome,
            turn_id=turn_id,
            turn_status=turn_status,
            executed_tools=executed_tools,
            verdict=verdict or None,
            metric_checked=str(metric_checked) if metric_checked is not None else None,
            post_fix_value=_to_float(post_fix_val),
            threshold=_to_float(threshold_val),
            reasoning=reasoning,
            raw_output=parsed,
        )
