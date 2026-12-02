"""TrueForge Runtime Adapter & Human Approval Bridge for AEGIS Gateway."""
from __future__ import annotations

import asyncio
import enum
import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from security.structured_logging import get_correlation_context, get_structured_logger, log_event

_tf_logger = get_structured_logger("trueforge-adapter", "aegis.trueforge")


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


class TrueForgeAdapter:
    """Thin HTTP/MCP client bridging GatewayController with TrueForge (:8790) and Actions MCP (:8792)."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        actions_mcp_url: Optional[str] = None,
        timeout_s: float = 180.0,
        metrics: Optional[Any] = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("TRUEFORGE_URL") or "http://localhost:8790").rstrip("/")
        self.actions_mcp_url = (
            actions_mcp_url or os.environ.get("ACTIONS_MCP_SSE_URL") or "http://127.0.0.1:8792/sse"
        )
        self.timeout_s = timeout_s
        self.metrics = metrics

    @staticmethod
    def _is_rate_limit_error(msg: str) -> bool:
        low = (msg or "").lower()
        return "429" in low or "resource_exhausted" in low or "quota exceeded" in low

    @staticmethod
    def _is_timeout_error(msg: str) -> bool:
        low = (msg or "").lower()
        return "timed out" in low or "timeout" in low

    def _request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 15.0) -> Dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req_id, _ = get_correlation_context()
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if req_id:
            headers["X-Request-ID"] = req_id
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
            raise TrueForgeAdapterError(f"TrueForge HTTP {exc.code} on {method} {path}: {err_body}") from exc
        except Exception as exc:
            raise TrueForgeAdapterError(f"TrueForge request failed on {method} {path}: {exc}") from exc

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

            status = self._poll_turn_until_settled(session_id, turn_id)
            turn_state = self._request("GET", f"/api/v1/sessions/{session_id}/turns/{turn_id}").get("data", {}).get("state", {})
            events = self.list_turn_events(session_id, turn_id)
            executed_tools = self._extract_tool_names(events)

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

            paused = self._extract_paused_proposal(session_id, turn_id, agent_id, events, executed_tools)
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

    @staticmethod
    def _extract_tool_names(events: List[Dict[str, Any]]) -> List[str]:
        names: List[str] = []
        for ev in events:
            for tc in ev.get("tool_calls") or ev.get("toolCalls") or []:
                fn = (tc.get("function") or {}).get("name") or tc.get("name")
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

        if isinstance(parsed, dict) and isinstance(parsed.get("content"), list) and "success" not in parsed:
            first = parsed["content"][0] if parsed["content"] else {}
            if isinstance(first, dict) and isinstance(first.get("text"), str):
                try:
                    parsed = json.loads(first["text"])
                except Exception:
                    return None

        return parsed if isinstance(parsed, dict) else None

    @classmethod
    def _extract_investigation_artifacts(cls, events: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Extracts verified structured tool.response outputs from TrueForge turn events."""
        target_tools = {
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
                raw_fn = (tc.get("function") or {}).get("name") or tc.get("name")
                t_name = cls._normalize_tool_name(raw_fn)
                if tc_id and t_name in target_tools:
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
                        "toolCallId": tool_call_id,
                        "threadId": thread_id or "main",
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

        async def _call() -> Dict[str, Any]:
            from mcp import ClientSession
            from mcp.client.sse import sse_client

            headers = {"Authorization": f"Bearer {actions_token}"}
            if req_id:
                headers["X-Request-ID"] = req_id
            async with sse_client(self.actions_mcp_url, headers=headers) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as sess:
                    await sess.initialize()
                    res = await sess.call_tool(
                        "apply_fix",
                        {
                            "incident_id": proposal.incident_id,
                            "proposal_id": proposal.proposal_id,
                            "action": proposal.action,
                            "target": proposal.target,
                            "target_service": proposal.target,
                            "change_id": proposal.change_id,
                            "reason": proposal.reason,
                            "approval_token": approval_token,
                        },
                    )
                    txt = res.content[0].text if res.content else "{}"
                    return json.loads(txt)

        try:
            out = asyncio.run(_call())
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
            status = self._poll_turn_until_settled(session_id, turn_id)
            events = self.list_turn_events(session_id, turn_id)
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

        executed_tools = self._extract_tool_names(events)
        if status == "error":
            res = TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_ERROR,
                turn_id=turn_id,
                turn_status=status,
                executed_tools=executed_tools,
                error=f"TrueForge verification follow-up turn {turn_id} ended with status='error'.",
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
                raw_fn = (tc.get("function") or {}).get("name") or tc.get("name")
                if cls._normalize_tool_name(raw_fn) == "verify_fix":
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
