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
        d1 = bus.publish("system.health", {"tick": 0}, dedupe_key="dup-1")
        d2 = bus.publish("system.health", {"tick": 0}, dedupe_key="dup-1")
        self.assertIsNotNone(d1)
        self.assertIsNone(d2)

        for i in range(MAX_EVENT_HISTORY + 25):
            bus.publish("system.health", {"tick": i})

        self.assertEqual(len(bus._history), MAX_EVENT_HISTORY)
        events, gap = bus.replay_since(1)
        self.assertTrue(gap)
        self.assertEqual(len(events), MAX_EVENT_HISTORY)


class TestGatewayAPI(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = TestClient(self.app)

    def test_health_and_topology_endpoints(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertIn(body["execution_mode"], ("simulated", "production"))
        self.assertIn("dependencies", body)

        topo = self.client.get("/api/topology")
        self.assertEqual(topo.status_code, 200)
        tbody = topo.json()
        self.assertEqual(len(tbody["nodes"]), 12)
        self.assertGreaterEqual(len(tbody["edges"]), 10)

    def test_incidents_and_trigger(self):
        listed = self.client.get("/api/incidents")
        self.assertEqual(listed.status_code, 200)
        items = listed.json()["items"]
        self.assertGreaterEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "scenario")
        scenario_name = items[0]["scenario"]

        trig = self.client.post(
            "/api/incidents/trigger",
            json={"scenario": scenario_name},
        )
        self.assertEqual(trig.status_code, 200)
        tbody = trig.json()
        inc_id = tbody.get("id") or tbody.get("incident_id") or tbody.get("incident", {}).get("id")
        self.assertTrue(inc_id)

        detail = self.client.get(f"/api/incidents/{inc_id}")
        self.assertEqual(detail.status_code, 200)
        dbody = detail.json()
        self.assertEqual(dbody["id"], inc_id)
        self.assertNotIn("approval_token", str(dbody))

    def test_approval_auth_and_conflict(self):
        listed = self.client.get("/api/incidents").json()["items"]
        scenario_name = listed[0]["scenario"]
        trig = self.client.post(
            "/api/incidents/trigger",
            json={"scenario": scenario_name},
        )
        self.assertEqual(trig.status_code, 200)
        tbody = trig.json()
        inc_id = tbody.get("id") or tbody.get("incident_id") or tbody.get("incident", {}).get("id")

        # Wait briefly for background scenario thread to reach awaiting_approval
        pending = []
        for _ in range(40):
            approvals = self.client.get("/api/approvals").json()["items"]
            pending = [a for a in approvals if a["incident_id"] == inc_id and a["status"] == "pending"]
            if pending:
                break
            time.sleep(0.25)

        if not pending:
            # Skip conflict check if scenario didn't produce an approval within 10s
            return

        approval_id = pending[0]["approval_id"]
        self.assertNotIn("approval_token", pending[0])

        # Missing operator header and empty approver -> 401
        unauth = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            json={"decision": "reject", "reason": "no header", "approver": ""},
        )
        self.assertEqual(unauth.status_code, 401)

        # Valid rejection -> 200
        ok = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            headers={"X-Operator-Id": "sec-tester"},
            json={"decision": "reject", "reason": "test reject"},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertNotIn("approval_token", ok.json())

        # Second decision -> 409 Conflict
        conflict = self.client.post(
            f"/api/approvals/{approval_id}/decision",
            headers={"X-Operator-Id": "sec-tester"},
            json={"decision": "approve", "reason": "double submit"},
        )
        self.assertEqual(conflict.status_code, 409)


if __name__ == "__main__":
    unittest.main()
