import os
import tempfile
import time
import unittest
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.event_bus import EventBus, MAX_EVENT_HISTORY


class TestEventBus(unittest.TestCase):
    def test_monotonic_ids_and_replay(self):
        bus = EventBus()
        e1 = bus.publish("incident.detected", {"incident_id": "INC-1", "message": "Detected 1"})
        e2 = bus.publish("incident.investigating", {"incident_id": "INC-1", "message": "Investigating 1"})
        self.assertIsNotNone(e1)
        self.assertIsNotNone(e2)
        self.assertEqual(e1.id, 1)
        self.assertEqual(e2.id, 2)
        events, gap = bus.replay_since(1)
        self.assertFalse(gap)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].id, 2)

    def test_dedupe_and_history_cap_and_replay_gap(self):
        bus = EventBus()
        self.assertIsNotNone(bus.publish("system.health", {"tick": 0}, dedupe_key="dup-1"))
        self.assertIsNone(bus.publish("system.health", {"tick": 0}, dedupe_key="dup-1"))
        for i in range(MAX_EVENT_HISTORY + 25):
            bus.publish("system.health", {"tick": i})
        self.assertEqual(len(bus._history), MAX_EVENT_HISTORY)
        events, gap = bus.replay_since(1)
        self.assertTrue(gap)
        self.assertEqual(len(events), MAX_EVENT_HISTORY)


class TestGatewayAPI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_env = {key: os.environ.get(key) for key in (
            "AEGIS_OPERATOR_USERNAME",
            "AEGIS_OPERATOR_PASSWORD",
            "AEGIS_AUTH_DB_PATH",
            "GATEWAY_DB_PATH",
            "AEGIS_CONSUMED_APPROVALS_DB",
            "AEGIS_ENV",
        )}
        os.environ["AEGIS_OPERATOR_USERNAME"] = "security-tester"
        os.environ["AEGIS_OPERATOR_PASSWORD"] = "a-unique-test-password-2026"
        os.environ["AEGIS_AUTH_DB_PATH"] = os.path.join(self.tmp.name, "auth.sqlite3")
        os.environ["GATEWAY_DB_PATH"] = os.path.join(self.tmp.name, "gateway_state.db")
        os.environ["AEGIS_CONSUMED_APPROVALS_DB"] = os.path.join(self.tmp.name, "consumed_approvals.db")
        os.environ["AEGIS_ENV"] = "development"
        self.app = create_app()
        self.client = TestClient(self.app)
        response = self.client.post("/api/auth/login", json={
            "username": "security-tester", "password": "a-unique-test-password-2026"
        })
        self.assertEqual(response.status_code, 200)
        self.csrf_headers = {"X-CSRF-Token": self.client.cookies.get("aegis_csrf")}

    def tearDown(self):
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def test_bootstrap_password_is_not_retained_in_gateway_environment(self):
        self.assertNotIn("AEGIS_OPERATOR_PASSWORD", os.environ)
        self.assertEqual(self.app.state.operator_auth.password, "")
        self.assertTrue(self.app.state.operator_auth.configured)

    def test_health_is_public_but_operational_api_requires_session(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        unauthenticated = TestClient(self.app)
        self.assertEqual(unauthenticated.get("/api/health/live").status_code, 200)
        self.assertEqual(unauthenticated.get("/api/health").status_code, 401)
        for path in ("/api/topology", "/api/incidents", "/api/approvals", "/api/memory", "/api/ledger", "/api/events"):
            self.assertEqual(unauthenticated.get(path).status_code, 401, path)
        self.assertEqual(self.client.get("/api/topology").status_code, 200)
        body = self.client.get("/api/topology").json()
        self.assertEqual(len(body["nodes"]), 14)
        self.assertGreaterEqual(len(body["edges"]), 16)

    def test_auth_login_logout_and_session_revocation(self):
        anon = TestClient(self.app)
        self.assertEqual(anon.get("/api/auth/me").status_code, 401)
        bad = anon.post("/api/auth/login", json={"username": "security-tester", "password": "incorrect"})
        self.assertEqual(bad.status_code, 401)
        good = anon.post("/api/auth/login", json={
            "username": "security-tester", "password": "a-unique-test-password-2026"
        })
        self.assertEqual(good.status_code, 200)
        self.assertTrue(anon.cookies.get("aegis_session"))
        self.assertTrue(anon.cookies.get("aegis_csrf"))
        self.assertEqual(anon.get("/api/auth/me").json()["operator"]["username"], "security-tester")
        csrf = anon.cookies.get("aegis_csrf")
        out = anon.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
        self.assertEqual(out.status_code, 200)
        self.assertEqual(anon.get("/api/auth/me").status_code, 401)

    def test_login_and_mutations_reject_untrusted_origins(self):
        anon = TestClient(self.app)
        rejected = anon.post(
            "/api/auth/login",
            headers={"Origin": "https://attacker.invalid"},
            json={"username": "security-tester", "password": "a-unique-test-password-2026"},
        )
        self.assertEqual(rejected.status_code, 403)
        protected = self.client.post(
            "/api/incidents/trigger",
            headers={**self.csrf_headers, "Origin": "https://attacker.invalid"},
            json={"scenario": "bad_deploy"},
        )
        self.assertEqual(protected.status_code, 403)

    def test_login_rejects_oversized_credentials_before_hashing(self):
        anon = TestClient(self.app)
        response = anon.post("/api/auth/login", json={
            "username": "security-tester",
            "password": "x" * 257,
        })
        self.assertEqual(response.status_code, 422)

    def test_login_rate_limit(self):
        anon = TestClient(self.app)
        for _ in range(5):
            response = anon.post("/api/auth/login", json={"username": "security-tester", "password": "wrong-password"})
            self.assertEqual(response.status_code, 401)
        blocked = anon.post("/api/auth/login", json={"username": "security-tester", "password": "a-unique-test-password-2026"})
        self.assertEqual(blocked.status_code, 429)

    def test_incident_trigger_requires_csrf_and_session(self):
        listed = self.client.get("/api/incidents")
        self.assertEqual(listed.status_code, 200)
        items = listed.json()["items"]
        self.assertGreaterEqual(len(items), 1)
        scenario_name = items[0]["scenario"]
        no_csrf = self.client.post("/api/incidents/trigger", json={"scenario": scenario_name})
        self.assertEqual(no_csrf.status_code, 403)
        trig = self.client.post(
            "/api/incidents/trigger", json={"scenario": scenario_name}, headers=self.csrf_headers
        )
        self.assertEqual(trig.status_code, 200)
        body = trig.json()
        incident_id = body.get("id") or body.get("incident_id") or body.get("incident", {}).get("id")
        self.assertTrue(incident_id)
        detail = self.client.get(f"/api/incidents/{incident_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn("approval_token", str(detail.json()))

    def test_approval_requires_authenticated_csrf_and_conflicts_on_second_decision(self):
        items = self.client.get("/api/incidents").json()["items"]
        scenario_name = items[0]["scenario"]
        trig = self.client.post(
            "/api/incidents/trigger", json={"scenario": scenario_name}, headers=self.csrf_headers
        )
        self.assertEqual(trig.status_code, 200)
        body = trig.json()
        incident_id = body.get("id") or body.get("incident_id") or body.get("incident", {}).get("id")

        pending = []
        for _ in range(40):
            approvals = self.client.get("/api/approvals").json()["items"]
            pending = [a for a in approvals if a["incident_id"] == incident_id and a["status"] == "pending"]
            if pending:
                break
            time.sleep(0.25)
        if not pending:
            self.fail("Scenario did not reach human approval within 10 seconds")

        approval_id = pending[0]["approval_id"]
        anon = TestClient(self.app)
        unauth = anon.post(
            f"/api/approvals/{approval_id}/decision",
            json={"decision": "reject", "reason": "unauthenticated", "approver": "forged-operator"},
        )
        self.assertEqual(unauth.status_code, 401)

        no_csrf = self.client.post(
            f"/api/approvals/{approval_id}/decision", json={"decision": "reject", "reason": "missing csrf"}
        )
        self.assertEqual(no_csrf.status_code, 403)

        ok = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            headers=self.csrf_headers,
            json={"decision": "reject", "reason": "test reject", "approver": "forged-operator"},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["approval"]["decided_by"], "security-tester")
        self.assertNotIn("approval_token", str(ok.json()))

        conflict = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            headers=self.csrf_headers,
            json={"decision": "approve", "reason": "double submit"},
        )
        self.assertEqual(conflict.status_code, 409)

    def test_trigger_demo_scenarios_reach_pending_approval_in_stdio_mode(self):
        demo_scenarios = (
            "Apache",
            "SSH",
            "bad_deploy",
            "db_conn_leak",
            "db_conn_leak_repeat",
            "memory_leak",
        )
        for scenario_name in demo_scenarios:
            with self.subTest(scenario=scenario_name):
                trig = self.client.post(
                    "/api/incidents/trigger",
                    json={"scenario": scenario_name},
                    headers=self.csrf_headers,
                )
                self.assertEqual(trig.status_code, 200)
                body = trig.json()
                incident_id = body.get("id") or body.get("incident_id") or body.get("incident", {}).get("id")
                self.assertTrue(incident_id)
                pending = []
                for _ in range(40):
                    approvals = self.client.get("/api/approvals").json()["items"]
                    pending = [a for a in approvals if a["incident_id"] == incident_id and a["status"] == "pending"]
                    if pending:
                        break
                    time.sleep(0.25)
                self.assertTrue(pending, f"{scenario_name} did not reach pending approval in stdio mode")

    def test_trigger_with_metrics_timeout_falls_back_to_logs_and_lowers_confidence(self):
        normal_trig = self.client.post(
            "/api/incidents/trigger",
            json={"scenario": "bad_deploy"},
            headers=self.csrf_headers,
        )
        self.assertEqual(normal_trig.status_code, 200)
        normal_id = normal_trig.json().get("id") or normal_trig.json().get("incident_id")

        timeout_trig = self.client.post(
            "/api/incidents/trigger",
            json={"scenario": "bad_deploy", "metrics_timeout": True},
            headers=self.csrf_headers,
        )
        self.assertEqual(timeout_trig.status_code, 200)
        timeout_id = timeout_trig.json().get("id") or timeout_trig.json().get("incident_id")

        for inc_id in (normal_id, timeout_id):
            pending = []
            for _ in range(40):
                approvals = self.client.get("/api/approvals").json()["items"]
                pending = [a for a in approvals if a["incident_id"] == inc_id and a["status"] == "pending"]
                if pending:
                    break
                time.sleep(0.25)
            self.assertTrue(pending, f"Incident {inc_id} did not reach pending approval")

        normal_detail = self.client.get(f"/api/incidents/{normal_id}").json()
        timeout_detail = self.client.get(f"/api/incidents/{timeout_id}").json()
        normal_conf = float(normal_detail["hypotheses"][0]["confidence"])
        timeout_conf = float(timeout_detail["hypotheses"][0]["confidence"])
        self.assertLess(timeout_conf, normal_conf)
        self.assertIn("timeout", str(timeout_detail).lower())


if __name__ == "__main__":
    unittest.main()
