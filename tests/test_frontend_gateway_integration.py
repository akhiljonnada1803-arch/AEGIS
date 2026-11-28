import unittest
from pathlib import Path
from fastapi.testclient import TestClient

from gateway.app import FRONTEND_DIST, create_app


class TestFrontendGatewayIntegration(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = TestClient(self.app)

    def test_gateway_serves_rohit_frontend_and_command_center(self):
        self.assertTrue((FRONTEND_DIST / "index.html").exists())
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("AEGIS", res.text)
        self.assertIn("dashboard.html", res.text)

        dash = self.client.get("/dashboard.html")
        self.assertEqual(dash.status_code, 200)
        self.assertIn("/assets/", dash.text)

    def test_apache_and_ssh_incidents_and_details_exposed(self):
        listed = self.client.get("/api/incidents")
        self.assertEqual(listed.status_code, 200)
        by_id = {item["id"]: item for item in listed.json()["items"]}
        self.assertIn("IR-007", by_id)
        self.assertIn("IR-008", by_id)
        self.assertEqual(by_id["IR-007"]["affected_services"], ["apache-service"])
        self.assertEqual(by_id["IR-008"]["affected_services"], ["ssh-service"])

        d7 = self.client.get("/api/incidents/IR-007")
        self.assertEqual(d7.status_code, 200)
        self.assertEqual(d7.json()["metadata"]["service"], "apache-service")
        self.assertTrue(len(d7.json()["logs"]) > 0)

        d8 = self.client.get("/api/incidents/IR-008")
        self.assertEqual(d8.status_code, 200)
        self.assertEqual(d8.json()["metadata"]["service"], "ssh-service")
        self.assertTrue(len(d8.json()["logs"]) > 0)

    def test_topology_and_unauthorized_approval_rejected(self):
        topo = self.client.get("/api/topology")
        self.assertEqual(topo.status_code, 200)
        ids = {n["id"] for n in topo.json()["nodes"]}
        self.assertIn("apache-service", ids)
        self.assertIn("ssh-service", ids)

        unauth = self.client.post(
            "/api/approvals/APR-FAKE/decision",
            json={"decision": "approve", "reason": "bypass", "approver": ""},
        )
        self.assertEqual(unauth.status_code, 401)


if __name__ == "__main__":
    unittest.main()
