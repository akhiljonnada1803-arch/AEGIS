"""
test_mcp_integration.py — Test Suite for Model Context Protocol (MCP) Integration.

Covers the 11 specific test scenarios:
1. Successful MCP connection.
2. Successful tool discovery.
3. Dynamic tool registry population.
4. Successful tool execution.
5. Invalid arguments validation.
6. Unknown tools handling.
7. MCP connection failure and graceful fallback.
8. Timeout handling.
9. Tool execution failure handling.
10. Human approval enforcement for remediation tools.
11. MCP tool results correctly reaching the orchestrator.
Plus:
- Read-only enforcement for investigation agents (RBAC).
- Tool-call audit logging with sensitive credential redaction.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

from state import (
    AlertDetails,
    ApprovalDecision,
    HumanApprovalRecord,
    IncidentState,
    IncidentStatus,
    RemediationProposal,
    VerificationVerdict,
)
from mcp_client import (
    DynamicToolRegistry,
    MCPClientConfig,
    MCPClientManager,
    MCPConnectionConfig,
    MCPTool,
    ToolPermission,
    redact_sensitive_data,
    sanitize_input_arguments,
)
from agents.log_analyst import analyze_logs
from agents.metrics_analyst import analyze_metrics
from agents.deploy_analyst import analyze_deploys
from agents.remediation_executor import execute_approved_remediation
from agents.orchestrator import IncidentOrchestrator


class TestMCPIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Configure client manager with temporary audit log file and isolated memory
        cls.temp_dir = tempfile.mkdtemp(prefix="mcp_test_")
        cls.audit_log_path = Path(cls.temp_dir) / "test_mcp_audit.jsonl"
        cls.test_mem_file = Path(cls.temp_dir) / "test_memory.json"
        with open(cls.test_mem_file, "w", encoding="utf-8") as f:
            json.dump([], f)
        os.environ["MEMORY_STORE_PATH"] = str(cls.test_mem_file)

        cls.temp_fixes_file = Path(cls.temp_dir) / "test_applied_fixes.jsonl"
        cls.temp_validations_file = Path(cls.temp_dir) / "test_validations.jsonl"
        cls.temp_approval_db = Path(cls.temp_dir) / "test_consumed_approvals.db"
        cls.orig_fixes_env = os.environ.get("APPLIED_FIXES_PATH")
        cls.orig_validations_env = os.environ.get("VALIDATIONS_PATH")
        cls.orig_approval_db_env = os.environ.get("APPROVAL_STORE_PATH")
        cls.orig_signing_secret_env = os.environ.get("APPROVAL_SIGNING_SECRET")
        os.environ["APPLIED_FIXES_PATH"] = str(cls.temp_fixes_file)
        os.environ["VALIDATIONS_PATH"] = str(cls.temp_validations_file)
        os.environ["APPROVAL_STORE_PATH"] = str(cls.temp_approval_db)
        if not os.environ.get("APPROVAL_SIGNING_SECRET", "").strip():
            os.environ["APPROVAL_SIGNING_SECRET"] = "mcp-integration-test-signing-secret"

        cls.config = MCPClientConfig(
            servers=[
                MCPConnectionConfig(
                    name="incident-evidence",
                    transport="stdio",
                    command=sys.executable,
                    args=["evidence_mcp_server.py", "stdio"],
                    enabled=True,
                    permissions="read_only",
                    timeout_seconds=10.0,
                ),
                MCPConnectionConfig(
                    name="incident-actions",
                    transport="stdio",
                    command=sys.executable,
                    args=["apply_fix_server.py", "stdio"],
                    enabled=True,
                    permissions="action",
                    timeout_seconds=10.0,
                ),
            ],
            audit_log_path=str(cls.audit_log_path),
            redact_keys=["api_key", "token", "password", "secret", "authorization"],
        )
        cls.client = MCPClientManager(config=cls.config)
        cls.init_status = cls.client.initialize()

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("MEMORY_STORE_PATH", None)
        if cls.orig_fixes_env is not None:
            os.environ["APPLIED_FIXES_PATH"] = cls.orig_fixes_env
        else:
            os.environ.pop("APPLIED_FIXES_PATH", None)
        if cls.orig_validations_env is not None:
            os.environ["VALIDATIONS_PATH"] = cls.orig_validations_env
        else:
            os.environ.pop("VALIDATIONS_PATH", None)
        if cls.orig_approval_db_env is not None:
            os.environ["APPROVAL_STORE_PATH"] = cls.orig_approval_db_env
        else:
            os.environ.pop("APPROVAL_STORE_PATH", None)
        if cls.orig_signing_secret_env is not None:
            os.environ["APPROVAL_SIGNING_SECRET"] = cls.orig_signing_secret_env
        else:
            os.environ.pop("APPROVAL_SIGNING_SECRET", None)
        cls.client.close()
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    # 1. Successful MCP connection
    def test_01_successful_mcp_connection(self):
        self.assertTrue(self.init_status.get("incident-evidence"), "Evidence MCP server failed to connect")
        self.assertTrue(self.init_status.get("incident-actions"), "Actions MCP server failed to connect")
        status = self.client.get_server_status()
        self.assertEqual(status["incident-evidence"]["status"], "connected")
        self.assertEqual(status["incident-actions"]["status"], "connected")

    # 2. Successful tool discovery
    def test_02_successful_tool_discovery(self):
        tools = self.client.list_all_tools()
        tool_names = {t.name: t for t in tools}

        self.assertIn("search_logs", tool_names)
        self.assertIn("query_metrics", tool_names)
        self.assertIn("get_deploy_history", tool_names)
        self.assertIn("apply_fix", tool_names)

        # Verify descriptions and source servers
        self.assertEqual(tool_names["search_logs"].server_source, "incident-evidence")
        self.assertEqual(tool_names["apply_fix"].server_source, "incident-actions")
        self.assertTrue(len(tool_names["search_logs"].description) > 0)

    # 3. Dynamic tool registry population
    def test_03_dynamic_tool_registry_population(self):
        registry = self.client.registry
        available_tools = registry.list_available_tools()
        self.assertGreaterEqual(len(available_tools), 4)

        # Check permission categorization in registry
        tool_fix = registry.get_tool("apply_fix")
        self.assertIsNotNone(tool_fix)
        self.assertEqual(tool_fix.permission, ToolPermission.ACTION)

        tool_logs = registry.get_tool("search_logs")
        self.assertIsNotNone(tool_logs)
        self.assertEqual(tool_logs.permission, ToolPermission.READ)

        # Check incident relevance selection
        relevant = registry.select_tools_for_incident("db_conn_leak", "registration-api")
        rel_names = [t.name for t in relevant]
        self.assertIn("search_logs", rel_names)
        self.assertIn("query_metrics", rel_names)
        self.assertIn("apply_fix", rel_names)

    # 4. Successful tool execution
    def test_04_successful_tool_execution(self):
        # 4a. Log Analyst execution
        log_res = analyze_logs("data/incidents/db_conn_leak/app.log", mcp_client=self.client, incident_id="db_conn_leak")
        self.assertTrue(log_res.success)
        self.assertEqual(log_res.top_error, "HikariPool")
        self.assertGreater(log_res.total_errors, 0)

        # 4b. Metrics Analyst execution
        met_res = analyze_metrics("data/incidents/db_conn_leak/metrics.csv", mcp_client=self.client, incident_id="db_conn_leak")
        self.assertTrue(met_res.success)
        self.assertGreater(len(met_res.anomalies), 0)

        # 4c. Direct MCP tool invocation
        direct_res = self.client.invoke_tool(
            "query_metrics",
            {"incident_id": "db_conn_leak"},
            caller="metrics_analyst"
        )
        self.assertTrue(direct_res.get("success"))
        self.assertIn("anomalies", direct_res)

    # 5. Invalid arguments validation
    def test_05_invalid_arguments_validation(self):
        # 5a: Schema validation failure (missing required argument 'incident_id')
        res_missing = self.client.invoke_tool(
            "search_logs",
            {},  # missing required 'incident_id'
            caller="log_analyst",
        )
        self.assertFalse(res_missing.get("success", True))
        self.assertIn("validation failed", res_missing.get("error", "").lower())

        # 5b: Malformed key names (e.g. injection attempt)
        res_injection = self.client.invoke_tool(
            "search_logs",
            {"bad key; rm -rf /": "payload"},
            caller="log_analyst",
        )
        self.assertFalse(res_injection.get("success", True))
        self.assertIn("validation error", res_injection.get("error", "").lower())

        # 5c: Oversized payload (>64KB)
        res_oversized = self.client.invoke_tool(
            "search_logs",
            {"incident_id": "db_conn_leak", "query": "A" * 70000},
            caller="log_analyst",
        )
        self.assertFalse(res_oversized.get("success", True))
        self.assertIn("exceeds maximum size limit", res_oversized.get("error", "").lower())

    # 6. Unknown tools handling
    def test_06_unknown_tools_handling(self):
        res = self.client.invoke_tool(
            "non_existent_fake_tool_xyz",
            {"arg": "value"},
            caller="orchestrator",
        )
        self.assertFalse(res.get("success", True))
        self.assertEqual(res.get("status"), "failed")
        self.assertIn("not found", res.get("error", "").lower())

    # 7. MCP connection failure and graceful fallback
    def test_07_mcp_connection_failure_and_fallback(self):
        bad_config = MCPClientConfig(
            servers=[
                MCPConnectionConfig(
                    name="failing-server",
                    transport="stdio",
                    command="non_existent_binary_xyz_123",
                    args=[],
                    enabled=True,
                    timeout_seconds=1.0,
                    retry_count=1,
                    retry_delay_seconds=0.1,
                )
            ]
        )
        bad_client = MCPClientManager(config=bad_config)
        status = bad_client.initialize()
        self.assertFalse(status.get("failing-server", True))

        # Check analyst falls back safely to local diagnostic files
        log_res = analyze_logs("data/incidents/db_conn_leak/app.log", mcp_client=bad_client, incident_id="db_conn_leak")
        self.assertTrue(log_res.success)
        self.assertEqual(log_res.top_error, "HikariPool")
        bad_client.close()

    # 8. Timeout handling
    def test_08_timeout_handling(self):
        conn = self.client._connections["incident-evidence"]
        orig_call = conn.call_tool

        async def slow_call(*args, **kwargs):
            import asyncio
            await asyncio.sleep(0.3)
            return await orig_call(*args, **kwargs)

        conn.call_tool = slow_call
        try:
            res = self.client.invoke_tool(
                "search_logs",
                {"incident_id": "db_conn_leak"},
                caller="log_analyst",
                timeout=0.05,
            )
            self.assertFalse(res.get("success", True))
            self.assertEqual(res.get("status"), "timeout")
            self.assertIn("timeout", res.get("error", "").lower())
        finally:
            conn.call_tool = orig_call

    # 9. Tool execution failure handling
    def test_09_tool_execution_failure_handling(self):
        # Call apply_fix with an invalid action / target to trigger server rejection
        alert = AlertDetails("IR-001", "Alert", "checkout-api", "P1", "", "", 0, 0, "")
        state_approved = IncidentState("IR-001", alert, "P1", status=IncidentStatus.APPROVED)
        state_approved.approval_status = HumanApprovalRecord(
            decision=ApprovalDecision.APPROVED, approver="Lead"
        )

        res = self.client.invoke_tool(
            "apply_fix",
            {
                "action": "unknown_invalid_action",
                "target": "checkout-api",
            },
            caller="remediation_executor",
            incident_state=state_approved,
        )
        # Server should reject unknown action
        self.assertEqual(res.get("status"), "rejected")
        self.assertIn("Unknown action", res.get("reason", ""))

    # 10. Human approval enforcement for remediation tools
    def test_10_human_approval_enforcement(self):
        alert = AlertDetails("IR-001", "Alert", "checkout-api", "P1", "", "", 0, 0, "")
        proposal = RemediationProposal(
            action_id="ACT-001",
            action="restart_service",
            target="checkout-api",
            change_id=None,
            description="Restart service to clear leaked connections",
            reason="High error rate caused by connection leak",
            risk="low",
        )

        # 10a: Without approval (Status: PENDING) -> Must be blocked
        state_pending = IncidentState("IR-001", alert, "P1", status=IncidentStatus.AWAITING_HUMAN_APPROVAL)
        state_pending.approval_status = HumanApprovalRecord(decision=ApprovalDecision.PENDING)
        success_p, rec_p = execute_approved_remediation(state_pending, proposal, mcp_client=self.client)
        self.assertFalse(success_p)
        self.assertEqual(rec_p.status, "blocked")

        # 10b: With explicit human approval (Status: APPROVED) -> Must succeed
        from agents.sandbox_runner import validate_remediation_proposal
        val_res = validate_remediation_proposal(
            dominant_error="connection pool exhausted",
            proposed_action=proposal.action,
            target_service=proposal.target,
            change_id=proposal.change_id or "",
            incident_id="IR-001",
            proposal_id=proposal.action_id,
            record_validation=True,
        )
        self.assertIn(val_res.status, ("passed", "warning"))

        state_approved = IncidentState("IR-001", alert, "P1", status=IncidentStatus.APPROVED)
        state_approved.sandbox_results = val_res
        state_approved.approval_status = HumanApprovalRecord(
            decision=ApprovalDecision.APPROVED,
            approver="SiteReliabilityLead",
            decision_reason="Approved for mitigation",
            original_action_id=proposal.action_id,
            incident_id="IR-001",
        )
        success_a, rec_a = execute_approved_remediation(state_approved, proposal, mcp_client=self.client)
        self.assertTrue(success_a)
        self.assertEqual(rec_a.status, "simulated_applied")

    # 11. MCP tool results correctly reaching the orchestrator
    def test_11_mcp_tool_results_reaching_orchestrator(self):
        def auto_approve(prop, state):
            return ApprovalDecision.APPROVED, "Lead-Engineer", "Approved via MCP test", None

        orchestrator = IncidentOrchestrator(
            incident_dir="data/incidents/db_conn_leak",
            incident_type="db_conn_leak",
            approval_callback=auto_approve,
            enable_mcp=True,
            mcp_client=self.client,
        )

        final_state = orchestrator.run()
        self.assertEqual(final_state.status, IncidentStatus.CLOSED)
        self.assertEqual(final_state.approval_status.decision, ApprovalDecision.APPROVED)
        self.assertIsNotNone(final_state.execution_result)
        self.assertEqual(final_state.execution_result.status, "simulated_applied")
        self.assertIsNotNone(final_state.verification_result)
        self.assertEqual(final_state.verification_result.verdict, VerificationVerdict.RECOVERED)

        # Verify orchestrator captured discovered and selected MCP tools
        self.assertGreater(len(final_state.discovered_mcp_tools), 0)
        self.assertGreater(len(final_state.selected_mcp_tools), 0)
        self.assertIn("search_logs", final_state.selected_mcp_tools)

        # Verify tool execution history was captured
        self.assertGreater(len(final_state.mcp_execution_history), 0)

    # Extra Security Tests: RBAC and Sensitive Credential Redaction
    def test_12_read_only_enforcement_for_analysts(self):
        blocked_res = self.client.invoke_tool(
            "apply_fix",
            {"action": "restart_service", "target": "checkout-api"},
            caller="log_analyst",
        )
        self.assertFalse(blocked_res.get("success", True))
        self.assertEqual(blocked_res.get("status"), "blocked")
        self.assertIn("SECURITY VIOLATION", blocked_res.get("error", ""))

    def test_13_audit_logging_and_secret_redaction(self):
        self.client.invoke_tool(
            "search_logs",
            {
                "incident_id": "db_conn_leak",
                "api_key": "secret-super-key-9999",
                "auth_token": "Bearer abc123def456",
                "database_password": "super_secret_db_pass",
            },
            caller="orchestrator",
        )

        records = self.client.get_audit_records()
        self.assertGreater(len(records), 0)

        matched = None
        for r in reversed(records):
            if r.get("caller") == "orchestrator" and "api_key" in r.get("arguments", {}):
                matched = r
                break

        self.assertIsNotNone(matched, "Audit record for sensitive call was not logged")
        args = matched["arguments"]
        self.assertEqual(args.get("api_key"), "***REDACTED***")
        self.assertEqual(args.get("database_password"), "***REDACTED***")
        self.assertIn("***REDACTED***", args.get("auth_token", ""))
        self.assertNotIn("secret-super-key-9999", json.dumps(args))


if __name__ == "__main__":
    unittest.main()
