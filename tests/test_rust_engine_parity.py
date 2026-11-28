"""Parity, edge-case, and fallback tests for AEGIS Rust Processing Engine v0.1."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import aegis_rust_engine
from agents.log_analyst import LogFindings, analyze_logs, is_rust_engine_enabled

ROOT_DIR = Path(__file__).resolve().parent.parent
INCIDENTS_DIR = ROOT_DIR / "data" / "incidents"


class TestRustEngineParity(unittest.TestCase):
    def test_default_feature_flag_is_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AEGIS_USE_RUST_ENGINE", None)
            self.assertFalse(is_rust_engine_enabled())

    def test_exact_parity_across_all_incident_fixtures(self):
        self.assertTrue(INCIDENTS_DIR.is_dir())
        log_files = sorted(INCIDENTS_DIR.glob("*/app.log"))
        self.assertGreaterEqual(len(log_files), 9)

        for log_file in log_files:
            with self.subTest(fixture=log_file.parent.name):
                with mock.patch.dict(os.environ, {"AEGIS_USE_RUST_ENGINE": "0"}):
                    py_res = analyze_logs(str(log_file))
                with mock.patch.dict(os.environ, {"AEGIS_USE_RUST_ENGINE": "1"}):
                    rs_res = analyze_logs(str(log_file))

                self.assertEqual(py_res.success, rs_res.success)
                self.assertEqual(py_res.failure_reason, rs_res.failure_reason)
                self.assertEqual(py_res.top_error, rs_res.top_error)
                self.assertEqual(py_res.total_errors, rs_res.total_errors)
                self.assertEqual(py_res.patterns, rs_res.patterns)

    def test_missing_file_parity(self):
        missing = str(INCIDENTS_DIR / "does_not_exist" / "app.log")
        with mock.patch.dict(os.environ, {"AEGIS_USE_RUST_ENGINE": "0"}):
            py_res = analyze_logs(missing)
        with mock.patch.dict(os.environ, {"AEGIS_USE_RUST_ENGINE": "1"}):
            rs_res = analyze_logs(missing)
        self.assertFalse(py_res.success)
        self.assertEqual(py_res.success, rs_res.success)
        self.assertEqual(py_res.failure_reason, rs_res.failure_reason)

    def test_safe_python_fallback_when_rust_unavailable(self):
        sample = INCIDENTS_DIR / "Apache" / "app.log"
        with mock.patch.dict(os.environ, {"AEGIS_USE_RUST_ENGINE": "0"}):
            expected = analyze_logs(str(sample))

        with mock.patch.dict(os.environ, {"AEGIS_USE_RUST_ENGINE": "1"}):
            with mock.patch.dict(sys.modules, {"aegis_rust_engine": None}):
                fallback_res = analyze_logs(str(sample))

        self.assertEqual(fallback_res, expected)

    def test_parse_normalize_deduplicate_and_filter_edge_cases(self):
        raw = "\n".join(
            [
                '{"timestamp":"2026-11-20T08:50:01+05:30","severity":"P1","service":"apache-service","message":"Directory index forbidden by rule"}',
                "{malformed json",
                '{"timestamp":"2026-11-20T08:50:01+05:30","severity":"P1","service":"apache-service","message":"Directory index forbidden by rule"}',
                "2026-11-20T08:50:05Z [WARN] registration-api: HikariPool-1 - Connection is not available",
                "missing-timestamp-and-level-line",
            ]
        )
        parsed = json.loads(aegis_rust_engine.parse_logs(raw))
        self.assertEqual(len(parsed["records"]), 3)
        self.assertEqual(len(parsed["malformed"]), 2)

        dedup = json.loads(aegis_rust_engine.deduplicate_events(json.dumps(parsed["records"])))
        self.assertEqual(dedup["duplicates_removed"], 1)
        self.assertEqual(len(dedup["events"]), 2)

        norm = json.loads(aegis_rust_engine.normalize_events(json.dumps(dedup["events"])))
        self.assertEqual(norm[0]["timestamp"], "2026-11-20T08:50:01+05:30")
        self.assertEqual(norm[0]["severity"], "critical")
        self.assertEqual(norm[1]["severity"], "warning")

        filtered = json.loads(aegis_rust_engine.filter_evidence(json.dumps(dedup["events"]), "ERROR"))
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["service"], "apache-service")

    def test_oversized_payload_rejected_with_value_error(self):
        oversized = "x" * (32 * 1024 * 1024 + 1)
        for fn in (
            aegis_rust_engine.analyze_log_lines,
            aegis_rust_engine.parse_logs,
            aegis_rust_engine.normalize_events,
            aegis_rust_engine.deduplicate_events,
            aegis_rust_engine.filter_evidence,
        ):
            with self.subTest(fn=fn.__name__):
                with self.assertRaises(ValueError):
                    fn(oversized)


if __name__ == "__main__":
    unittest.main()

