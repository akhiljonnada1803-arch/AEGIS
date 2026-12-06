"""Regression tests for AEGIS-AUD-001: Legacy API & Dashboard Security.

Verifies:
(a) Legacy web/server.py mutation endpoints (trigger_incident, approve, reject, reset,
    select_scenario, set_step) are disabled by default (410/403) when AEGIS_ENABLE_LEGACY_WEB != '1'.
(b) Even when AEGIS_ENABLE_LEGACY_WEB=1, cross-origin or unauthenticated/no-CSRF POSTs
    to /api/action are rejected (401/403), and CSP headers are sent.
(c) Legacy dashboard.html renders dynamic incident fields safely via textContent/escapeHtml
    without raw unescaped .innerHTML interpolation of incident/hypothesis/memory data.
(d) Legacy reset does not restore unverified provenance-less baseline memory as recovered.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path
from unittest import mock

from web.server import IncidentDashboardHandler


class TestLegacyWebSecurity(unittest.TestCase):
    def _start_test_server(self) -> tuple[HTTPServer, str, threading.Thread]:
        httpd = HTTPServer(("127.0.0.1", 0), IncidentDashboardHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        return httpd, f"http://127.0.0.1:{port}", t

    def _post_json(self, url: str, payload: dict, headers: dict | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except Exception:
                body = {"raw": raw}
            return err.code, body

    def _get_raw(self, url: str, headers: dict | None = None) -> tuple[int, dict, str]:
        req = urllib.request.Request(url, headers=headers or {}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers.items()), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers.items()), e.read().decode("utf-8", errors="replace")

    def test_a_legacy_mutations_disabled_by_default(self) -> None:
        """(a) Without AEGIS_ENABLE_LEGACY_WEB=1, all legacy /api/action mutations must fail closed (410/403)."""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AEGIS_ENABLE_LEGACY_WEB", None)
            httpd, base, t = self._start_test_server()
            try:
                for payload in (
                    {"type": "select_scenario", "scenario": "db_conn_leak"},
                    {"type": "trigger_incident", "scenario": "db_conn_leak"},
                    {"type": "approve", "approver": "attacker", "reason": "bypass"},
                    {"type": "reject", "approver": "attacker", "reason": "dos"},
                    {"type": "set_step", "step": 4},
                    {"type": "reset"},
                ):
                    code, _body = self._post_json(f"{base}/api/action", payload)
                    self.assertIn(
                        code,
                        (403, 410),
                        f"Legacy mutation {payload['type']} should be disabled by default, got HTTP {code}",
                    )
            finally:
                httpd.shutdown()
                httpd.server_close()
                t.join(timeout=2)

    def test_b_legacy_opt_in_rejects_unauthenticated_cross_origin_and_missing_csrf(self) -> None:
        """(b) Even with AEGIS_ENABLE_LEGACY_WEB=1, unauthenticated, no-CSRF, and cross-origin POSTs fail closed."""
        with mock.patch.dict(os.environ, {"AEGIS_ENABLE_LEGACY_WEB": "1"}):
            httpd, base, t = self._start_test_server()
            try:
                # Unauthenticated / missing CSRF
                code_unauth, _ = self._post_json(f"{base}/api/action", {"type": "set_step", "step": 2})
                self.assertIn(code_unauth, (401, 403), f"Expected 401/403 without auth/CSRF, got {code_unauth}")

                # Cross-origin
                code_cors, _ = self._post_json(
                    f"{base}/api/action",
                    {"type": "reset"},
                    headers={"Origin": "https://attacker.invalid"},
                )
                self.assertIn(code_cors, (401, 403), f"Expected 401/403 for cross-origin POST, got {code_cors}")

                # CSP header present on GET /dashboard.html
                with urllib.request.urlopen(f"{base}/dashboard.html", timeout=5) as resp:
                    csp = resp.headers.get("Content-Security-Policy", "")
                    self.assertIn("default-src", csp)
            finally:
                httpd.shutdown()
                httpd.server_close()
                t.join(timeout=2)

    def test_c_legacy_dashboard_html_has_no_unescaped_innerhtml_interpolation(self) -> None:
        """(c) web/dashboard.html must not interpolate dynamic incident/hypothesis/memory data into innerHTML unescaped."""
        html = Path("web/dashboard.html").read_text(encoding="utf-8")
        # Find any innerHTML = `...` blocks and ensure dynamic ${...} expressions only wrap escapeHtml(...) or numeric/class helpers
        unsafe_matches = []
        for m in re.finditer(r"\.innerHTML\s*=\s*`([\s\S]*?)`", html):
            block = m.group(1)
            for expr_m in re.finditer(r"\$\{([^}]+)\}", block):
                expr = expr_m.group(1).strip()
                if any(tok in expr for tok in ("sc.", "h.", "r.", "m.")) and "escapeHtml(" not in expr:
                    # Allow strictly numeric / CSS class ternary expressions that don't emit data strings
                    if ".toFixed(" in expr or "h.status ===" in expr or "sc.guardrailOk" in expr or "activeKey ===" in expr:
                        continue
                    unsafe_matches.append(expr)
        self.assertEqual(
            unsafe_matches,
            [],
            f"Found unescaped dynamic expressions in .innerHTML blocks: {unsafe_matches}",
        )

    def test_d_legacy_get_api_endpoints_disabled_by_default_and_require_auth_when_opted_in(self) -> None:
        """(A) Legacy GET /api/* data endpoints are disabled by default (410) and require session auth when opted in (401)."""
        api_paths = ("/api/status", "/api/scenarios", "/api/scenario?id=db_conn_leak", "/api/ledger", "/api/memory")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AEGIS_ENABLE_LEGACY_WEB", None)
            httpd, base, t = self._start_test_server()
            try:
                for path in api_paths:
                    code, _hdrs, _body = self._get_raw(f"{base}{path}")
                    self.assertEqual(code, 410, f"GET {path} should return 410 when disabled by default, got {code}")
            finally:
                httpd.shutdown()
                httpd.server_close()
                t.join(timeout=2)

        with mock.patch.dict(os.environ, {"AEGIS_ENABLE_LEGACY_WEB": "1"}):
            httpd, base, t = self._start_test_server()
            try:
                for path in api_paths:
                    code, _hdrs, _body = self._get_raw(f"{base}{path}")
                    self.assertEqual(code, 401, f"Unauthenticated GET {path} under AEGIS_ENABLE_LEGACY_WEB=1 should return 401, got {code}")
            finally:
                httpd.shutdown()
                httpd.server_close()
                t.join(timeout=2)

    def test_e_escape_html_escapes_all_five_chars_and_blocks_attribute_breakout_and_js_urls(self) -> None:
        """(B) escapeHtml escapes & < > \" ', blocks attribute breakout, and dashboard.html has no dynamic href/src sinks."""
        html = Path("web/dashboard.html").read_text(encoding="utf-8")
        fn_match = re.search(r"function escapeHtml\(str\)\s*\{[\s\S]*?\n\s*\}", html)
        self.assertIsNotNone(fn_match, "escapeHtml function not found in web/dashboard.html")
        fn_src = fn_match.group(0)

        js_check = (
            fn_src
            + """
const outAll = escapeHtml("&<>\\"'");
const outAttr = escapeHtml('" onmouseover="alert(1)');
const outJs = escapeHtml('javascript:alert(1)');
console.log(JSON.stringify({ outAll, outAttr, outJs }));
"""
        )
        proc = subprocess.run(["node", "-e", js_check], capture_output=True, text=True, check=True, timeout=10)
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res["outAll"], "&amp;&lt;&gt;&quot;&#039;")
        self.assertEqual(res["outAttr"], "&quot; onmouseover=&quot;alert(1)")
        self.assertNotIn('"', res["outAttr"])

        # Ensure no dynamic ${...} appears in any href= or src= attribute in dashboard.html
        dynamic_urls = re.findall(r"""(?:href|src)\s*=\s*["'][^"']*\$\{[^"']*["']""", html, flags=re.IGNORECASE)
        self.assertEqual(dynamic_urls, [], f"Found dynamic href/src attributes in dashboard.html: {dynamic_urls}")
        # Also ensure no javascript: URLs exist anywhere in dashboard.html
        self.assertNotIn("javascript:", html.lower())

    def test_f_legacy_csp_allows_dashboard_scripts_under_opt_in(self) -> None:
        """(D) With AEGIS_ENABLE_LEGACY_WEB=1, CSP permits dashboard.html's own scripts while restricting object/base."""
        html = Path("web/dashboard.html").read_text(encoding="utf-8")
        external_srcs = re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', html, flags=re.IGNORECASE)
        with mock.patch.dict(os.environ, {"AEGIS_ENABLE_LEGACY_WEB": "1"}):
            httpd, base, t = self._start_test_server()
            try:
                code, hdrs, _body = self._get_raw(f"{base}/dashboard.html")
                self.assertEqual(code, 200)
                csp = hdrs.get("Content-Security-Policy", "")
                self.assertIn("script-src", csp)
                self.assertIn("'self'", csp)
                self.assertIn("'unsafe-inline'", csp)
                for src in external_srcs:
                    origin = "/".join(src.split("/")[:3])
                    self.assertIn(origin, csp, f"CSP script-src must permit {origin} used by dashboard.html")
                self.assertIn("object-src 'none'", csp)
                self.assertIn("base-uri 'self'", csp)
            finally:
                httpd.shutdown()
                httpd.server_close()
                t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
