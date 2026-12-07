"""Regression tests for Railway HTTPS reverse-proxy auth, origin normalization, and fail-closed startup."""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app
from security.operator_auth import normalize_origin


def _setup_base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GATEWAY_DB_PATH", str(tmp_path / "gateway.db"))
    monkeypatch.setenv("AEGIS_AUTH_DB_PATH", str(tmp_path / "auth.db"))
    monkeypatch.setenv("APPLIED_FIXES_PATH", str(tmp_path / "applied_fixes.jsonl"))
    monkeypatch.setenv("VALIDATIONS_PATH", str(tmp_path / "validations.jsonl"))
    monkeypatch.setenv("APPROVAL_STORE_PATH", str(tmp_path / "approvals.db"))
    monkeypatch.setenv("AEGIS_EXECUTION_MODE", "stdio")


def test_normalize_origin_canonicalizes_urls_and_rejects_invalid() -> None:
    assert normalize_origin("https://AEGIS-Production.up.railway.app/login?x=1") == "https://aegis-production.up.railway.app"
    assert normalize_origin("https://example.com:443/") == "https://example.com"
    assert normalize_origin("http://example.com:80/app") == "http://example.com"
    assert normalize_origin("https://example.com:8443/app") == "https://example.com:8443"
    assert normalize_origin("javascript:alert(1)") == ""
    assert normalize_origin("not-a-url") == ""
    assert normalize_origin("") == ""


def test_railway_https_same_origin_login_me_and_logout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_base_env(monkeypatch, tmp_path)
    monkeypatch.setenv("AEGIS_ENV", "development")
    monkeypatch.setenv("AEGIS_OPERATOR_USERNAME", "railway-admin")
    monkeypatch.setenv("AEGIS_OPERATOR_PASSWORD", "StrongRailwayTestPass1234!")
    monkeypatch.setenv("AEGIS_PUBLIC_URL", "https://aegis-production-cd771048.up.railway.app/")

    app = create_app()
    client = TestClient(app, base_url="http://aegis-production-cd771048.up.railway.app")

    login_res = client.post(
        "/api/auth/login",
        json={"username": "railway-admin", "password": "StrongRailwayTestPass1234!"},
        headers={
            "Origin": "https://aegis-production-cd771048.up.railway.app",
            "X-Forwarded-Proto": "https",
        },
    )
    assert login_res.status_code == 200, login_res.text
    assert login_res.json()["authenticated"] is True

    me_res = client.get("/api/auth/me")
    assert me_res.status_code == 200
    assert me_res.json()["operator"]["username"] == "railway-admin"

    csrf = client.cookies.get("aegis_csrf", "")
    logout_res = client.post(
        "/api/auth/logout",
        headers={
            "Origin": "https://aegis-production-cd771048.up.railway.app",
            "X-Forwarded-Proto": "https",
            "X-CSRF-Token": csrf,
        },
    )
    assert logout_res.status_code == 200


def test_malicious_origin_and_forwarded_host_spoofing_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_base_env(monkeypatch, tmp_path)
    monkeypatch.setenv("AEGIS_ENV", "development")
    monkeypatch.setenv("AEGIS_OPERATOR_USERNAME", "railway-admin")
    monkeypatch.setenv("AEGIS_OPERATOR_PASSWORD", "StrongRailwayTestPass1234!")
    monkeypatch.setenv("AEGIS_PUBLIC_URL", "https://aegis-production-cd771048.up.railway.app")

    app = create_app()
    client = TestClient(app, base_url="http://aegis-production-cd771048.up.railway.app")

    bad_origin = client.post(
        "/api/auth/login",
        json={"username": "railway-admin", "password": "StrongRailwayTestPass1234!"},
        headers={"Origin": "https://evil.example", "X-Forwarded-Proto": "https"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["detail"] == "Cross-origin request rejected."

    spoofed_fwd = client.post(
        "/api/auth/login",
        json={"username": "railway-admin", "password": "StrongRailwayTestPass1234!"},
        headers={
            "Origin": "https://evil.example",
            "X-Forwarded-Host": "evil.example",
            "X-Forwarded-Proto": "https",
        },
    )
    assert spoofed_fwd.status_code == 403
    assert spoofed_fwd.json()["detail"] == "Cross-origin request rejected."


def test_production_startup_fails_without_operator_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_base_env(monkeypatch, tmp_path)
    monkeypatch.setenv("AEGIS_ENV", "production")
    monkeypatch.setenv("PRODUCTION_MODE", "1")
    monkeypatch.setenv("AEGIS_PUBLIC_URL", "https://aegis-production-cd771048.up.railway.app")
    monkeypatch.setenv("AEGIS_DATA_ENCRYPTION_KEY", base64.b64encode(os.urandom(32)).decode("ascii"))
    monkeypatch.setenv("APPROVAL_SIGNING_SECRET", "prod-signing-secret-32-bytes-minimum!")
    monkeypatch.delenv("AEGIS_OPERATOR_USERNAME", raising=False)
    monkeypatch.delenv("AEGIS_OPERATOR_PASSWORD", raising=False)

    with pytest.raises(RuntimeError, match="AEGIS_OPERATOR_USERNAME"):
        create_app()


def test_unconfigured_auth_returns_503_on_auth_me_in_non_production(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_base_env(monkeypatch, tmp_path)
    monkeypatch.setenv("AEGIS_ENV", "development")
    monkeypatch.delenv("PRODUCTION_MODE", raising=False)
    monkeypatch.delenv("AEGIS_OPERATOR_USERNAME", raising=False)
    monkeypatch.delenv("AEGIS_OPERATOR_PASSWORD", raising=False)

    app = create_app()
    client = TestClient(app)
    res = client.get("/api/auth/me")
    assert res.status_code == 503
    assert res.json()["detail"] == "Operator authentication is not configured."
