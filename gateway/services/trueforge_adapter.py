"""TrueForge Runtime Adapter & Human Approval Bridge for AEGIS Gateway."""
from __future__ import annotations

import asyncio
import enum
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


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


class TrueForgeAdapter:
    """Thin HTTP/MCP client bridging GatewayController with TrueForge (:8790) and Actions MCP (:8792)."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        actions_mcp_url: Optional[str] = None,
        timeout_s: float = 180.0,
    ) -> None:
        self.base_url = (base_url or os.environ.get("TRUEFORGE_URL") or "http://localhost:8790").rstrip("/")
        self.actions_mcp_url = (
            actions_mcp_url or os.environ.get("ACTIONS_MCP_SSE_URL") or "http://127.0.0.1:8792/sse"
        )
        self.timeout_s = timeout_s

    def _request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 15.0) -> Dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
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

        return self._extract_paused_proposal(session_id, turn_id, agent_id, events, executed_tools)

    def _poll_turn_until_settled(self, session_id: str, turn_id: str) -> str:
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            turn = self._request("GET", f"/api/v1/sessions/{session_id}/turns/{turn_id}").get("data", {})
            status = str(turn.get("state", {}).get("status", ""))
            if status and status != "running":
                return status
            time.sleep(1.5)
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
    def _extract_paused_proposal(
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

        async def _call() -> Dict[str, Any]:
            from mcp import ClientSession
            from mcp.client.sse import sse_client

            headers = {"Authorization": f"Bearer {actions_token}"}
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
            return asyncio.run(_call())
        except Exception as exc:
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
                return TrueForgeVerificationResult(
                    outcome=VerificationOutcome.VERIFICATION_ERROR,
                    turn_id="",
                    turn_status="error",
                    error="TrueForge follow-up turn creation returned no turn id.",
                )
            status = self._poll_turn_until_settled(session_id, turn_id)
            events = self.list_turn_events(session_id, turn_id)
        except TrueForgeAdapterError as exc:
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_ERROR,
                turn_id="",
                turn_status="error",
                error=str(exc),
            )

        executed_tools = self._extract_tool_names(events)
        if status == "error":
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_ERROR,
                turn_id=turn_id,
                turn_status=status,
                executed_tools=executed_tools,
                error=f"TrueForge verification follow-up turn {turn_id} ended with status='error'.",
            )
        return self._extract_verify_fix_result(events, turn_id, status, executed_tools)

    @staticmethod
    def _extract_verify_fix_result(
        events: List[Dict[str, Any]],
        turn_id: str,
        turn_status: str,
        executed_tools: List[str],
    ) -> TrueForgeVerificationResult:
        verify_call_ids: List[str] = []
        for ev in events:
            for tc in ev.get("tool_calls") or ev.get("toolCalls") or []:
                fn_name = str((tc.get("function") or {}).get("name") or tc.get("name") or "").strip()
                if fn_name == "verify_fix" or fn_name.endswith("__verify_fix") or fn_name.endswith(".verify_fix"):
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

        raw_content: Optional[str] = None
        for ev in reversed(events):
            if ev.get("type") == "tool.response":
                ev_tc_id = str(ev.get("tool_call_id") or ev.get("toolCallId") or "").strip()
                if ev_tc_id in verify_call_ids:
                    raw_content = ev.get("content")
                    break

        if not raw_content or not isinstance(raw_content, str):
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                turn_id=turn_id,
                turn_status=turn_status,
                executed_tools=executed_tools,
                reasoning="verify_fix was invoked but no tool.response content was recorded.",
            )

        try:
            parsed: Any = json.loads(raw_content)
        except Exception as exc:
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                turn_id=turn_id,
                turn_status=turn_status,
                executed_tools=executed_tools,
                reasoning=f"Malformed verify_fix JSON output: {exc}",
            )

        # Unwrap MCP content envelope if TrueForge serialized {"content": [{"type": "text", "text": "..."}]}
        if isinstance(parsed, dict) and isinstance(parsed.get("content"), list) and "success" not in parsed:
            first = parsed["content"][0] if parsed["content"] else {}
            if isinstance(first, dict) and isinstance(first.get("text"), str):
                try:
                    parsed = json.loads(first["text"])
                except Exception as exc:
                    return TrueForgeVerificationResult(
                        outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                        turn_id=turn_id,
                        turn_status=turn_status,
                        executed_tools=executed_tools,
                        reasoning=f"Malformed wrapped verify_fix JSON output: {exc}",
                    )

        if not isinstance(parsed, dict):
            return TrueForgeVerificationResult(
                outcome=VerificationOutcome.VERIFICATION_INCONCLUSIVE,
                turn_id=turn_id,
                turn_status=turn_status,
                executed_tools=executed_tools,
                reasoning="verify_fix output is not a JSON object.",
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
