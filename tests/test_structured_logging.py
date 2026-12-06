"""Deterministic tests for structured JSON logging, correlation IDs, concurrency, and sanitization."""
from __future__ import annotations

import io
import json
import logging
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import apply_fix_server
import evidence_mcp_server
from gateway.app import create_app
from gateway.services.trueforge_adapter import (
    TrueForgeAdapter,
    TrueForgeAdapterError,
    TrueForgePausedProposal,
    TrueForgeVerificationResult,
    VerificationOutcome,
)
from security.structured_logging import (
    JsonLogFormatter,
    get_correlation_context,
    get_structured_logger,
    log_event,
    reset_correlation_context,
    sanitize_log_text,
    set_correlation_context,
    validate_or_generate_request_id,
)
from storage.gateway_store import SQLiteGatewayStore


class _ListHandler(logging.Handler):
    def __init__(self, formatter: JsonLogFormatter) -> None:
        super().__init__()
        self.setFormatter(formatter)
        self.records: list[dict] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(json.loads(self.format(record)))


class TestStructuredLogging(unittest.TestCase):
    def test_01_02_03_json_format_required_fields_and_missing_optionals(self):
        logger = get_structured_logger("test-svc", "aegis.test.fmt")
        # Calling twice must not duplicate handlers
        logger2 = get_structured_logger("test-svc", "aegis.test.fmt")
        self.assertIs(logger, logger2)
        self.assertEqual(len(logger.handlers), 1)

        cap = _ListHandler(JsonLogFormatter("test-svc"))
        logger.addHandler(cap)
        try:
            log_event(logger, logging.INFO, "incident.created", incident_id="IR-001", outcome="created")
            self.assertEqual(len(cap.records), 1)
            rec = cap.records[0]
            for key in (
                "timestamp",
                "level",
                "service",
                "logger",
                "event_type",
                "request_id",
                "correlation_id",
                "incident_id",
                "approval_id",
                "proposal_id",
                "operation_id",
                "outcome",
                "duration_ms",
                "error",
            ):
                self.assertIn(key, rec)
            self.assertEqual(rec["service"], "test-svc")
            self.assertEqual(rec["event_type"], "incident.created")
            self.assertEqual(rec["incident_id"], "IR-001")
            self.assertIsNone(rec["approval_id"])
            self.assertIsNone(rec["operation_id"])
            self.assertIsNone(rec["error"])
        finally:
            logger.removeHandler(cap)

    def test_04_05_06_request_id_validation_and_generation(self):
        gen = validate_or_generate_request_id(None)
        self.assertEqual(len(gen), 32)
        self.assertEqual(validate_or_generate_request_id("req-valid_123.abc"), "req-valid_123.abc")
        for bad in ("", "   ", "has spaces", "bad\nnewline", "x" * 65, "semi;colon"):
            res = validate_or_generate_request_id(bad)
            self.assertEqual(len(res), 32)
            self.assertNotEqual(res, bad)

    def test_07_08_response_header_and_concurrent_context_isolation(self):
        tmp = tempfile.TemporaryDirectory()
        env = {
            "AEGIS_OPERATOR_USERNAME": "log-op",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-log-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gw.db"),
            "AEGIS_ENV": "development",
        }
        try:
            with mock.patch.dict(os.environ, env):
                app = create_app()
                client = TestClient(app)

                r1 = client.get("/api/health/live", headers={"X-Request-ID": "req-alpha-01"})
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.headers.get("x-request-id"), "req-alpha-01")

                r2 = client.get("/api/health/live", headers={"X-Request-ID": "invalid id!"})
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(len(r2.headers.get("x-request-id", "")), 32)

                # Concurrent contextvar isolation
                seen: dict[str, tuple] = {}
                barrier = threading.Barrier(2)

                def _worker(name: str, req_id: str) -> None:
                    tok = set_correlation_context(req_id, req_id)
                    try:
                        barrier.wait()
                        seen[name] = get_correlation_context()
                    finally:
                        reset_correlation_context(tok)

                t1 = threading.Thread(target=_worker, args=("a", "req-A"))
                t2 = threading.Thread(target=_worker, args=("b", "req-B"))
                t1.start()
                t2.start()
                t1.join()
                t2.join()
                self.assertEqual(seen["a"], ("req-A", "req-A"))
                self.assertEqual(seen["b"], ("req-B", "req-B"))
                self.assertEqual(get_correlation_context(), (None, None))
        finally:
            tmp.cleanup()

    def test_09_correlation_through_gateway_lifecycle(self):
        tmp = tempfile.TemporaryDirectory()
        env = {
            "AEGIS_OPERATOR_USERNAME": "log-op",
            "AEGIS_OPERATOR_PASSWORD": "a-unique-log-password-2026",
            "AEGIS_AUTH_DB_PATH": os.path.join(tmp.name, "auth.sqlite3"),
            "GATEWAY_DB_PATH": os.path.join(tmp.name, "gw.db"),
            "AEGIS_ENV": "development",
            "AEGIS_EXECUTION_MODE": "trueforge",
            "APPROVAL_SIGNING_SECRET": "log-test-signing-secret-2026",
        }
        paused = TrueForgePausedProposal(
            session_id="sess-log-1",
            turn_id="turn-log-1",
            agent_id="agent-log-1",
            tool_call_id="tc-log-1",
            thread_id="main",
            tool_name="apply_fix",
            proposal_id="PROP-IR-001-LOG",
            incident_id="IR-001",
            action="revert_config",
            target="registration-api",
            change_id="CFG-204",
            reason="Config regression",
            executed_tools=["search_logs", "apply_fix"],
        )
        gw_logger = logging.getLogger("aegis.gateway")
        cap = _ListHandler(JsonLogFormatter("gateway"))
        gw_logger.addHandler(cap)
        try:
            with mock.patch.dict(os.environ, env):
                app = create_app()
                client = TestClient(app)
                client.post("/api/auth/login", json={"username": "log-op", "password": "a-unique-log-password-2026"})
                csrf = {"X-CSRF-Token": client.cookies.get("aegis_csrf")}

                def _mk_paused(alert_dict):
                    return TrueForgePausedProposal(
                        session_id="sess-log-1",
                        turn_id="turn-log-1",
                        agent_id="agent-log-1",
                        tool_call_id="tc-log-1",
                        thread_id="main",
                        tool_name="apply_fix",
                        proposal_id=f"PROP-{alert_dict['incident_id']}-LOG",
                        incident_id=alert_dict["incident_id"],
                        action="revert_config",
                        target="registration-api",
                        change_id="CFG-204",
                        reason="Config regression",
                        executed_tools=["search_logs"],
                    )
                with mock.patch.object(TrueForgeAdapter, "start_incident_turn", side_effect=_mk_paused), \
                     mock.patch.object(TrueForgeAdapter, "submit_tool_approval", return_value="done"), \
                     mock.patch.object(TrueForgeAdapter, "execute_approved_fix_via_mcp", return_value={"status": "simulated_applied", "operation_id": "op-log-1"}), \
                     mock.patch.object(
                         TrueForgeAdapter,
                         "run_verification_followup_turn",
                         return_value=TrueForgeVerificationResult(
                             outcome=VerificationOutcome.VERIFIED_RECOVERED,
                             turn_id="turn-log-2",
                             turn_status="done",
                             executed_tools=["verify_fix"],
                             verdict="recovered",
                             reasoning="OK",
                         ),
                     ):
                    trig = client.post(
                        "/api/incidents/trigger",
                        json={"scenario": "db_conn_leak"},
                        headers={**csrf, "X-Request-ID": "req-trig-777"},
                    )
                    self.assertEqual(trig.status_code, 200)
                    apr_id = trig.json()["approval"]["approval_id"]
                    dec = client.post(
                        f"/api/approvals/{apr_id}/decision",
                        json={"decision": "approve", "reason": "Go"},
                        headers={**csrf, "X-Request-ID": "req-dec-888"},
                    )
                    self.assertEqual(dec.status_code, 200)

                events = {r["event_type"]: r for r in cap.records}
                self.assertIn("incident.created", events)
                self.assertEqual(events["incident.created"]["request_id"], "req-trig-777")
                self.assertIn("approval.decided", events)
                self.assertEqual(events["approval.decided"]["request_id"], "req-dec-888")
                self.assertIn("incident.resolved", events)
                self.assertEqual(events["incident.resolved"]["operation_id"], "op-log-1")
        finally:
            gw_logger.removeHandler(cap)
            tmp.cleanup()

    def test_10_secret_and_evidence_sanitization(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            with mock.patch.dict(
                os.environ,
                {
                    "ACTIONS_MCP_TOKEN": "act_secret_env_value_999",
                    "APPROVAL_SIGNING_SECRET": "hmac_secret_env_value_888",
                    "AEGIS_OPERATOR_PASSWORD": "op_secret_password_777",
                },
            ):
                s = sanitize_log_text(
                    "Authorization: Bearer tok_abc123 key=sk-1234567890abcdef123456 "
                    "raw=act_secret_env_value_999 hmac=hmac_secret_env_value_888 pwd=op_secret_password_777"
                )
                self.assertNotIn("tok_abc123", s)
                self.assertNotIn("sk-1234567890abcdef123456", s)
                self.assertNotIn("act_secret_env_value_999", s)
                self.assertNotIn("hmac_secret_env_value_888", s)
                self.assertNotIn("op_secret_password_777", s)

                store = SQLiteGatewayStore(Path(tmp.name) / "sanitized.db")
                store.upsert_approval(
                    {
                        "approval_id": "APR-SAN-1",
                        "incident_id": "IR-001",
                        "proposal_id": "PROP-SAN-1",
                        "action": "revert_config",
                        "target": "registration-api",
                        "change_id": "CFG-204",
                        "risk": "medium",
                        "blast_radius": ["registration-api"],
                        "status": "pending",
                        "execution_mode": "trueforge",
                    }
                )
                store.decide_approval_atomic(
                    "APR-SAN-1",
                    "approved",
                    "op",
                    "Approved with Bearer leaked_reason_token_555",
                    "2026-11-29T00:00:00Z",
                )
                store.record_reconciliation(
                    "IR-001",
                    "APR-SAN-1",
                    "PROP-SAN-1",
                    "op-1",
                    "op",
                    "VERIFIED_RECOVERED",
                    {"error": "Authorization: Bearer leaked_rec_token_444"},
                    "2026-11-29T00:00:00Z",
                )
                raw_db = (Path(tmp.name) / "sanitized.db").read_bytes()
                self.assertNotIn(b"leaked_reason_token_555", raw_db)
                self.assertNotIn(b"leaked_rec_token_444", raw_db)
        finally:
            tmp.cleanup()

    def test_11_12_mcp_auth_and_trueforge_error_logging_leak_no_secrets(self):
        ev_logger = logging.getLogger("aegis.evidence_mcp")
        tf_logger = logging.getLogger("aegis.trueforge")
        ev_cap = _ListHandler(JsonLogFormatter("evidence-mcp"))
        tf_cap = _ListHandler(JsonLogFormatter("trueforge-adapter"))
        ev_logger.addHandler(ev_cap)
        tf_logger.addHandler(tf_cap)
        try:
            mw = evidence_mcp_server.BearerAuthMiddleware(
                evidence_mcp_server.mcp.sse_app(host="127.0.0.1"),
                "ev_real_token_do_not_log",
            )
            with TestClient(mw) as c:
                self.assertEqual(
                    c.post("/messages", headers={"Authorization": "Bearer wrong_supplied_secret"}, json={}).status_code,
                    401,
                )
            dumped_ev = json.dumps(ev_cap.records)
            self.assertIn("mcp.auth.failed", dumped_ev)
            self.assertNotIn("ev_real_token_do_not_log", dumped_ev)
            self.assertNotIn("wrong_supplied_secret", dumped_ev)

            adapter = TrueForgeAdapter(base_url="http://127.0.0.1:59999", timeout_s=1.0)
            with mock.patch.object(
                adapter,
                "_request",
                side_effect=TrueForgeAdapterError("TrueForge HTTP 401 Bearer secret_tf_token_999"),
            ):
                with self.assertRaises(TrueForgeAdapterError):
                    adapter.start_incident_turn({"incident_id": "IR-001"})
            dumped_tf = json.dumps(tf_cap.records)
            self.assertIn("trueforge.turn.failed", dumped_tf)
            self.assertNotIn("secret_tf_token_999", dumped_tf)
        finally:
            ev_logger.removeHandler(ev_cap)
            tf_logger.removeHandler(tf_cap)


if __name__ == "__main__":
    unittest.main()
