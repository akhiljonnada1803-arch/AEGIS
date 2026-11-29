import os
import tempfile
import unittest
from fastapi.testclient import TestClient

from gateway.app import INFRASTRUCTURE_EDGES, INFRASTRUCTURE_NODES, create_app
from gateway.services.topology_provider import TopologyProvider
from state import AlertDetails, IncidentState, IncidentStatus


class TestGatewayTopologyIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_env = {
            k: os.environ.get(k)
            for k in ("AEGIS_OPERATOR_USERNAME", "AEGIS_OPERATOR_PASSWORD", "AEGIS_AUTH_DB_PATH", "AEGIS_ENV")
        }
        os.environ["AEGIS_OPERATOR_USERNAME"] = "topo-tester"
        os.environ["AEGIS_OPERATOR_PASSWORD"] = "a-unique-test-password-2026"
        os.environ["AEGIS_AUTH_DB_PATH"] = os.path.join(self.tmp.name, "auth.sqlite3")
        os.environ["AEGIS_ENV"] = "development"
        self.app = create_app()
        self.client = TestClient(self.app)
        login_res = self.client.post(
            "/api/auth/login",
            json={"username": "topo-tester", "password": "a-unique-test-password-2026"},
        )
        self.assertEqual(login_res.status_code, 200)

    def tearDown(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_apache_and_ssh_nodes_registered_without_duplicates(self):
        topo = self.client.get("/api/topology").json()
        node_ids = [n["id"] for n in topo["nodes"]]
        self.assertEqual(len(node_ids), len(set(node_ids)))
        self.assertIn("apache-service", node_ids)
        self.assertIn("ssh-service", node_ids)

        # All edges reference valid node IDs
        id_set = set(node_ids)
        for edge in topo["edges"]:
            self.assertIn(edge["source"], id_set)
            self.assertIn(edge["target"], id_set)

    def test_node_lookup_and_incident_to_infrastructure_mapping(self):
        ctrl = self.app.state.controller
        self.assertIsNotNone(ctrl.topology_provider.get_node("apache-service"))
        self.assertIsNotNone(ctrl.topology_provider.get_node("ssh-service"))
        self.assertIsNone(ctrl.topology_provider.get_node("nonexistent-service"))

        # Inject active Apache and SSH incident states and verify topology mapping
        st_apache = IncidentState(
            incident_id="IR-007",
            severity="P1",
            alert=AlertDetails(
                incident_id="IR-007",
                alert_name="apache-http-403-forbidden-spike",
                service="apache-service",
                severity="P1",
                triggered_at="2026-11-20T14:15:00Z",
                metric="http_403_rate_pct",
                value=34.6,
                threshold=1.0,
                description="Apache 403 spike",
            ),
            status=IncidentStatus.AWAITING_HUMAN_APPROVAL,
        )
        st_ssh = IncidentState(
            incident_id="IR-008",
            severity="P1",
            alert=AlertDetails(
                incident_id="IR-008",
                alert_name="sshd-auth-failures-bruteforce-alert",
                service="ssh-service",
                severity="P1",
                triggered_at="2026-11-20T15:30:00Z",
                metric="auth_failure_rate_per_sec",
                value=88.5,
                threshold=5.0,
                description="SSH brute force",
            ),
            status=IncidentStatus.CLOSED,
        )
        st_unknown = IncidentState(
            incident_id="IR-999",
            severity="P2",
            alert=AlertDetails(
                incident_id="IR-999",
                alert_name="unknown-alert",
                service="unregistered-service",
                severity="P2",
                triggered_at="2026-11-20T16:00:00Z",
                metric="err",
                value=10.0,
                threshold=1.0,
                description="Unknown service",
            ),
            status=IncidentStatus.PARALLEL_INVESTIGATION,
        )

        topo = ctrl.topology_provider.build_topology(
            {"IR-007": st_apache, "IR-008": st_ssh, "IR-999": st_unknown}
        )
        by_id = {n["id"]: n for n in topo["nodes"]}
        self.assertEqual(by_id["apache-service"]["status"], "critical")
        self.assertEqual(by_id["apache-service"]["metadata"]["incident_id"], "IR-007")
        self.assertEqual(by_id["ssh-service"]["status"], "healthy")
        self.assertEqual(by_id["ssh-service"]["metadata"]["incident_id"], "IR-008")
        # Unknown service does not inject phantom nodes
        self.assertNotIn("unregistered-service", by_id)

    def test_duplicate_node_prevention_in_provider(self):
        dup_nodes = INFRASTRUCTURE_NODES + [INFRASTRUCTURE_NODES[0]]
        provider = TopologyProvider(
            nodes=dup_nodes,
            edges=INFRASTRUCTURE_EDGES + [{"source": "ghost-a", "target": "ghost-b"}],
            tcp_checker=lambda _p: False,
            status_mapper=lambda st: (st.value.lower(), st.value.lower()),
        )
        self.assertEqual(len(provider.nodes), len(INFRASTRUCTURE_NODES))
        self.assertEqual(len(provider.edges), len(INFRASTRUCTURE_EDGES))


if __name__ == "__main__":
    unittest.main()
