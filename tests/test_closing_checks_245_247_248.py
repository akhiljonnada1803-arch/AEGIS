"""Closing verification tests for Phases 2.4.5, 2.4.7, and 2.4.8."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from security.process_isolation import build_subprocess_env


class TestClosingChecks245_247_248(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aegis_closing_")
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_real_mcp_children_log_matching_security_mode_with_minimized_env(self) -> None:
        """(A) Real MCP server subprocesses inherit gateway security flags via allowlist and log effective mode without secrets."""
        key_b64 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
        parent_env = {
            **os.environ,
            "ENFORCE_VALIDATION": "1",
            "ENFORCE_APPROVAL": "1",
            "AEGIS_ENV": "development",
            "PRODUCTION_MODE": "0",
            "AEGIS_ENCRYPT_AT_REST": "1",
            "AEGIS_STRICT_ENCRYPTED_READ": "1",
            "AEGIS_USE_RUST_LEDGER_INDEX": "1",
            "AEGIS_DATA_ENCRYPTION_KEY": key_b64,
            "APPROVAL_SIGNING_SECRET": "closing-check-signing-secret",
            "ACTIONS_MCP_TOKEN": "closing-check-actions-token",
            "GROQ_API_KEY": "gsk_should_never_appear",
            "APPLIED_FIXES_PATH": str(self.tmp_dir / "applied_fixes.jsonl"),
            "VALIDATIONS_PATH": str(self.tmp_dir / "validations.jsonl"),
            "APPROVAL_STORE_PATH": str(self.tmp_dir / "approvals.db"),
            "MEMORY_STORE_PATH": str(self.tmp_dir / "memory.json"),
        }

        for server_name, script in (
            ("incident-actions", "apply_fix_server.py"),
            ("incident-intel", "incident_intel_server.py"),
            ("incident-evidence", "evidence_mcp_server.py"),
        ):
            child_env = build_subprocess_env(purpose="mcp", server_name=server_name, source_env=parent_env)
            proc = subprocess.Popen(
                [sys.executable, script, "stdio"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=child_env,
            )
            try:
                assert proc.stdin is not None
                proc.stdin.close()
                _out, err = proc.communicate(timeout=10)
            except Exception:
                proc.kill()
                raise

            self.assertNotIn("closing-check-signing-secret", err)
            self.assertNotIn("closing-check-actions-token", err)
            self.assertNotIn("gsk_should_never_appear", err)
            self.assertNotIn(key_b64, err)

            mode_events = []
            for line in err.splitlines():
                line_s = line.strip()
                if not line_s.startswith("{"):
                    continue
                try:
                    ev = json.loads(line_s)
                except Exception:
                    continue
                if ev.get("event_type") == "mcp.security.mode":
                    mode_events.append(ev)

            self.assertEqual(len(mode_events), 1, f"{script} did not log mcp.security.mode on stderr: {err}")
            ev = mode_events[0]
            self.assertEqual(ev.get("production_mode"), False)
            if script in ("apply_fix_server.py", "incident_intel_server.py"):
                self.assertEqual(ev.get("encryption_at_rest"), True)
                if script == "apply_fix_server.py":
                    # Rust ledger index is disabled when encryption-at-rest is active
                    self.assertEqual(ev.get("rust_ledger_index"), False)
            if script == "apply_fix_server.py":
                self.assertEqual(ev.get("enforce_validation"), True)
                self.assertEqual(ev.get("enforce_approval"), True)


if __name__ == "__main__":
    unittest.main()
