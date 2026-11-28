import unittest

from agents.evidence_fusion import fuse_and_rank_evidence, normalize_incident_type
from agents.investigation_coordinator import run_parallel_investigation
from agents.orchestrator import load_alert_from_file


class TestEvidenceFusionNormalization(unittest.TestCase):
    def test_normalize_incident_type_variants(self):
        self.assertEqual(normalize_incident_type("Apache"), "apache")
        self.assertEqual(normalize_incident_type("apache"), "apache")
        self.assertEqual(normalize_incident_type("APACHE"), "apache")
        self.assertEqual(normalize_incident_type("  Ssh  "), "ssh")
        self.assertEqual(normalize_incident_type("SSH"), "ssh")
        self.assertEqual(normalize_incident_type("DB_CONN_LEAK"), "db_conn_leak")
        self.assertEqual(normalize_incident_type(""), "")
        self.assertEqual(normalize_incident_type("   "), "")
        self.assertEqual(normalize_incident_type(None), "")

    def test_apache_case_variants_produce_identical_fusion(self):
        alert = load_alert_from_file("data/incidents/Apache/alert.json")
        res_map = run_parallel_investigation("data/incidents/Apache", alert)

        baseline = fuse_and_rank_evidence(
            "apache", alert, res_map["logs"], res_map["metrics"], res_map["deploys"]
        )
        for variant in ("Apache", "APACHE", "  aPaChE "):
            res = fuse_and_rank_evidence(
                variant, alert, res_map["logs"], res_map["metrics"], res_map["deploys"]
            )
            self.assertEqual(res[3], baseline[3])
            self.assertIsNotNone(res[2])
            self.assertEqual(res[2].id, baseline[2].id)
            self.assertEqual(res[2].confidence, baseline[2].confidence)
            self.assertEqual(res[2].recommended_action, "revert_config")

    def test_ssh_case_variants_produce_identical_fusion(self):
        alert = load_alert_from_file("data/incidents/SSH/alert.json")
        res_map = run_parallel_investigation("data/incidents/SSH", alert)

        baseline = fuse_and_rank_evidence(
            "ssh", alert, res_map["logs"], res_map["metrics"], res_map["deploys"]
        )
        for variant in ("SSH", "Ssh", "  sSh "):
            res = fuse_and_rank_evidence(
                variant, alert, res_map["logs"], res_map["metrics"], res_map["deploys"]
            )
            self.assertEqual(res[3], baseline[3])
            self.assertIsNotNone(res[2])
            self.assertEqual(res[2].id, baseline[2].id)
            self.assertEqual(res[2].confidence, baseline[2].confidence)
            self.assertEqual(res[2].recommended_action, "revert_config")

    def test_db_conn_leak_mixed_case_preserves_heuristic_checks(self):
        alert = load_alert_from_file("data/incidents/db_conn_leak/alert.json")
        res_map = run_parallel_investigation("data/incidents/db_conn_leak", alert)

        base = fuse_and_rank_evidence(
            "db_conn_leak", alert, res_map["logs"], res_map["metrics"], res_map["deploys"]
        )
        upper = fuse_and_rank_evidence(
            "DB_CONN_LEAK", alert, res_map["logs"], res_map["metrics"], res_map["deploys"]
        )
        self.assertEqual(upper[3], base[3])
        self.assertEqual(upper[2].id, base[2].id)
        self.assertEqual(upper[2].confidence, base[2].confidence)

    def test_unknown_and_missing_incident_types_do_not_fallback(self):
        alert = load_alert_from_file("data/incidents/Apache/alert.json")
        res_map = run_parallel_investigation("data/incidents/Apache", alert)

        for bad_type in ("unknown_scenario", "kafka_lag", "", "   ", None):
            _, hyps, leading, decision, missing = fuse_and_rank_evidence(
                bad_type, alert, res_map["logs"], res_map["metrics"], res_map["deploys"]  # type: ignore[arg-type]
            )
            self.assertEqual(hyps, [])
            self.assertIsNone(leading)
            self.assertEqual(decision, "insufficient_evidence")
            self.assertTrue(any("no diagnostic templates found" in m for m in missing))


if __name__ == "__main__":
    unittest.main()
