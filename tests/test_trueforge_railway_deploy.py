"""Tests for the separate TrueForge Railway deployment configuration and transport policy."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from gateway.app import create_app, get_execution_mode
from security.transport_policy import TransportSecurityError, validate_transport_config
from scripts.deploy.bootstrap_trueforge import (
    BootstrapError,
    bootstrap_all,
    register_gemini_provider,
    register_mcp_servers,
    upsert_incident_orchestrator_agent,
)

ROOT_DIR = Path(__file__).resolve().parents[1]


class TestTrueForgeTransportPolicy(unittest.TestCase):
    def test_loopback_http_still_rejected_without_explicit_flag(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP", None)
            with self.assertRaises(TransportSecurityError):
                validate_transport_config("http://127.0.0.1:8790", env_mode="production")

    def test_loopback_http_allowed_in_production_only_when_flag_enabled(self):
        with mock.patch.dict(os.environ, {"AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP": "1"}):
            self.assertEqual(
                validate_transport_config("http://127.0.0.1:8790", env_mode="production"),
                "prod_loopback_http",
            )
            self.assertEqual(
                validate_transport_config("http://localhost:8792/sse", env_mode="production"),
                "prod_loopback_http",
            )
            self.assertEqual(
                validate_transport_config("http://[::1]:8790", env_mode="production"),
                "prod_loopback_http",
            )

    def test_non_loopback_http_still_rejected_even_when_loopback_flag_enabled(self):
        with mock.patch.dict(os.environ, {"AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP": "1"}):
            for bad_url in (
                "http://0.0.0.0:8790",
                "http://example.com:8790",
                "http://aegis-production.up.railway.app",
                "http://10.0.0.5:8792/sse",
            ):
                with self.assertRaises(TransportSecurityError, msg=f"Should reject {bad_url}"):
                    validate_transport_config(bad_url, env_mode="production")

    def test_public_url_rejects_http_even_for_loopback_when_internal_loopback_disabled(self):
        with mock.patch.dict(os.environ, {"AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP": "1"}):
            for bad_public in (
                "http://127.0.0.1:8088",
                "http://localhost:8088",
                "http://aegis-production.up.railway.app",
            ):
                with self.assertRaises(TransportSecurityError, msg=f"Should reject public {bad_public}"):
                    validate_transport_config(
                        bad_public,
                        env_mode="production",
                        allow_internal_loopback=False,
                    )

    def test_create_app_fails_closed_on_missing_or_http_public_url_in_production(self):
        base_env = {
            "AEGIS_ENV": "production",
            "PRODUCTION_MODE": "1",
            "AEGIS_ENCRYPT_AT_REST": "1",
            "AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP": "1",
            "AEGIS_DATA_ENCRYPTION_KEY": "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
            "APPROVAL_SIGNING_SECRET": "separate-signing-secret-0123456789abcdef",
            "AEGIS_OPERATOR_USERNAME": "operator",
            "AEGIS_OPERATOR_PASSWORD": "unique-operator-password-1234",
        }
        with mock.patch.dict(os.environ, base_env, clear=False):
            os.environ.pop("AEGIS_PUBLIC_URL", None)
            with self.assertRaises(TransportSecurityError):
                create_app()

        with mock.patch.dict(
            os.environ,
            {**base_env, "AEGIS_PUBLIC_URL": "http://127.0.0.1:8088"},
            clear=False,
        ):
            with self.assertRaises(TransportSecurityError):
                create_app()

    def test_execution_mode_selection_reads_aegis_execution_mode(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(get_execution_mode(), "stdio")
        with mock.patch.dict(os.environ, {"AEGIS_ORCHESTRATOR_MODE": "trueforge"}, clear=True):
            self.assertEqual(get_execution_mode(), "stdio")
        with mock.patch.dict(os.environ, {"AEGIS_EXECUTION_MODE": "trueforge"}, clear=True):
            self.assertEqual(get_execution_mode(), "trueforge")


class TestTrueForgeDeploymentFiles(unittest.TestCase):
    def test_required_deployment_files_exist_with_lf_endings(self):
        for rel in ("Dockerfile.trueforge", "start_railway_trueforge.sh", "railway.trueforge.toml"):
            p = ROOT_DIR / rel
            self.assertTrue(p.exists(), f"Missing {rel}")
            raw = p.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{rel} must use LF line endings for Linux containers")

    def test_dockerfile_trueforge_installs_node22_and_pinned_trueforge(self):
        content = (ROOT_DIR / "Dockerfile.trueforge").read_text(encoding="utf-8")
        self.assertIn("NODE_MAJOR=22", content)
        self.assertIn("@truefoundry/trueforge@", content)
        self.assertIn("start_railway_trueforge.sh", content)

    def test_railway_trueforge_toml_points_to_dockerfile_trueforge(self):
        content = (ROOT_DIR / "railway.trueforge.toml").read_text(encoding="utf-8")
        self.assertIn('dockerfilePath = "Dockerfile.trueforge"', content)
        self.assertIn('healthcheckPath = "/api/health/live"', content)

    def test_startup_script_strips_gateway_secrets_from_trueforge_and_binds_data_volume(self):
        script = (ROOT_DIR / "start_railway_trueforge.sh").read_text(encoding="utf-8")
        for var in (
            'AEGIS_EXECUTION_MODE="trueforge"',
            "AEGIS_PUBLIC_URL",
            "GATEWAY_DB_PATH",
            "APPROVAL_STORE_PATH",
            "APPLIED_FIXES_PATH",
            "VALIDATIONS_PATH",
            "AEGIS_BUDGET_DB_PATH",
            "AEGIS_AUTH_DB_PATH",
            "XDG_DATA_HOME",
        ):
            self.assertIn(var, script)
        self.assertNotIn("AEGIS_ORCHESTRATOR_MODE", script)
        for secret in (
            "-u AEGIS_DATA_ENCRYPTION_KEY",
            "-u APPROVAL_SIGNING_SECRET",
            "-u AEGIS_OPERATOR_USERNAME",
            "-u AEGIS_OPERATOR_PASSWORD",
            "-u EVIDENCE_MCP_TOKEN",
            "-u ACTIONS_MCP_TOKEN",
            "-u INTEL_MCP_TOKEN",
            "-u GEMINI_API_KEY",
        ):
            self.assertIn(secret, script)
        self.assertIn("bootstrap_trueforge.py", script)
        self.assertIn("--proxy-headers", script)

    def test_agent_manifest_uses_gemini_no_windows_sandbox_and_apply_fix_approval(self):
        manifest_data = json.loads(
            (ROOT_DIR / "config" / "trueforge" / "agent_manifest.json").read_text(encoding="utf-8")
        )
        manifest = manifest_data["manifest"]
        self.assertEqual(manifest["model"]["name"], "google-gemini/gemini-3-1-flash-lite")
        self.assertFalse(manifest["config"]["sandbox"]["enabled"])
        actions_mcp = next(
            s for s in manifest["mcp_servers"] if s["name"] == "incident-actions"
        )
        self.assertIn("apply_fix", actions_mcp["require_approval_for_tools"])


def _matches_dockerignore(rel_path: str, patterns: list[str]) -> bool:
    """Evaluate Docker .dockerignore pattern rules (last matching rule wins)."""
    import fnmatch

    norm = rel_path.replace("\\", "/")
    if norm.startswith("./"):
        norm = norm[2:]
    parts = norm.split("/")
    ignored = False
    for raw in patterns:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        pat = line[1:].strip() if neg else line
        pat_clean = pat.strip("/")

        matched = False
        if pat.startswith("/"):
            matched = fnmatch.fnmatch(norm, pat_clean) or norm.startswith(pat_clean + "/")
        elif "/" in pat_clean:
            if pat_clean.startswith("**/"):
                sub = pat_clean[3:]
                matched = any(
                    fnmatch.fnmatch("/".join(parts[i:]), sub)
                    for i in range(len(parts))
                )
            else:
                matched = fnmatch.fnmatch(norm, pat_clean) or norm.startswith(pat_clean + "/")
        else:
            matched = any(fnmatch.fnmatch(p, pat_clean) for p in parts) or fnmatch.fnmatch(norm, pat_clean)

        if matched:
            ignored = not neg
    return ignored


class TestDockerignoreSecurity(unittest.TestCase):
    def setUp(self):
        self.dockerignore = ROOT_DIR / ".dockerignore"
        self.assertTrue(self.dockerignore.exists(), ".dockerignore must exist at repo root")
        self.patterns = self.dockerignore.read_text(encoding="utf-8").splitlines()

    def test_sensitive_files_and_runtime_state_are_excluded(self):
        must_exclude = [
            ".git/config",
            ".github/workflows/ci.yml",
            ".env",
            ".env.local",
            ".env.production",
            "server.key",
            "cert.pem",
            "consumed_approvals.db",
            "data/gateway_state.db",
            "data/budget.sqlite3",
            "data/auth/operator_auth.sqlite3",
            "data/backups/reports_20261122/report.md",
            "applied_fixes.jsonl",
            "validations.jsonl",
            "mcp_audit.jsonl",
            "applied_fixes.jsonl.lock",
            "logs/gateway.log",
            "debug.log",
            "gateway/__pycache__/app.cpython-314.pyc",
            ".pytest_cache/README.md",
            ".venv/Scripts/python.exe",
            "frontend/node_modules/react/index.js",
            "frontend/dist/index.html",
        ]
        for rel in must_exclude:
            self.assertTrue(
                _matches_dockerignore(rel, self.patterns),
                f"Expected .dockerignore to exclude {rel}",
            )

    def test_required_build_and_runtime_files_are_preserved(self):
        must_include = [
            ".env.example",
            "Dockerfile.trueforge",
            "start_railway_trueforge.sh",
            "railway.trueforge.toml",
            "requirements.txt",
            "gateway/app.py",
            "evidence_mcp_server.py",
            "apply_fix_server.py",
            "incident_intel_server.py",
            "scripts/deploy/bootstrap_trueforge.py",
            "config/trueforge/agent_manifest.json",
            "data/incidents/db_conn_leak/alert.json",
            "data/incidents/db_conn_leak/app.log",
            "frontend/package.json",
            "frontend/package-lock.json",
            "frontend/src/App.tsx",
        ]
        for rel in must_include:
            self.assertFalse(
                _matches_dockerignore(rel, self.patterns),
                f"Expected .dockerignore to preserve {rel}",
            )


class TestTrueForgeBootstrap(unittest.TestCase):
    def test_bootstrap_fails_closed_when_gemini_key_missing(self):
        with self.assertRaises(BootstrapError):
            register_gemini_provider("http://127.0.0.1:8790", gemini_api_key="")

    def test_bootstrap_fails_closed_when_mcp_token_missing(self):
        with self.assertRaises(BootstrapError):
            register_mcp_servers("http://127.0.0.1:8790", tokens={"EVIDENCE_MCP_TOKEN": "tok"})

    def test_bootstrap_all_idempotent_create_and_update(self):
        calls = []

        def fake_http(method, url, payload=None, headers=None, timeout=15.0):
            calls.append((method, url, payload))
            if url.endswith("/healthz"):
                return {"status": "ok", "version": "0.188.0"}
            if "/api/v1/agents?" in url:
                return {"data": [{"id": "agent-123", "name": "incident-orchestrator"}]}
            return {"data": {"ok": True}}

        env = {
            "TRUEFORGE_URL": "http://127.0.0.1:8790",
            "GEMINI_API_KEY": "test-gemini-key",
            "EVIDENCE_MCP_TOKEN": "ev-tok",
            "ACTIONS_MCP_TOKEN": "act-tok",
            "INTEL_MCP_TOKEN": "int-tok",
        }
        with mock.patch("scripts.deploy.bootstrap_trueforge._http_json", side_effect=fake_http):
            bootstrap_all(env=env)

        methods_urls = [(m, u) for m, u, _ in calls]
        self.assertEqual(methods_urls[0], ("GET", "http://127.0.0.1:8790/healthz"))
        self.assertEqual(methods_urls[1], ("PUT", "http://127.0.0.1:8790/api/v1/settings/model-providers"))
        self.assertEqual(
            methods_urls[2:5],
            [
                ("PUT", "http://127.0.0.1:8790/api/v1/settings/mcp-servers"),
                ("PUT", "http://127.0.0.1:8790/api/v1/settings/mcp-servers"),
                ("PUT", "http://127.0.0.1:8790/api/v1/settings/mcp-servers"),
            ],
        )
        self.assertEqual(methods_urls[6], ("PUT", "http://127.0.0.1:8790/api/v1/agents/agent-123"))

        # Verify model and approval gates on agent manifest
        agent_payload = calls[6][2]
        self.assertEqual(agent_payload["manifest"]["model"]["name"], "google-gemini/gemini-3-1-flash-lite")
        actions_mcp = next(
            s for s in agent_payload["manifest"]["mcp_servers"] if s["name"] == "incident-actions"
        )
        self.assertIn("apply_fix", actions_mcp["require_approval_for_tools"])

    def test_upsert_creates_agent_when_absent(self):
        calls = []

        def fake_http(method, url, payload=None, headers=None, timeout=15.0):
            calls.append((method, url, payload))
            if "/api/v1/agents?" in url:
                return {"data": []}
            return {"data": {"id": "new-agent"}}

        with mock.patch("scripts.deploy.bootstrap_trueforge._http_json", side_effect=fake_http):
            upsert_incident_orchestrator_agent("http://127.0.0.1:8790")

        self.assertEqual(calls[1][0], "POST")
        self.assertEqual(calls[1][1], "http://127.0.0.1:8790/api/v1/agents")
        self.assertEqual(calls[1][2]["name"], "incident-orchestrator")


if __name__ == "__main__":
    unittest.main()
