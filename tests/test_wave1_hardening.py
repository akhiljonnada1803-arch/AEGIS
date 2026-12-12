"""Wave 1 hardening regression tests (CE-1, CE-2, TA-1, TA-2, MCP-1)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path
from unittest import mock

import pytest

from state import (
    APPROVAL_CLOCK_SKEW_SECONDS,
    build_canonical_action_payload,
    compute_action_payload_hash,
    get_approval_signing_secret,
    issue_approval_token,
    verify_approval_token,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _sign_custom_payload(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(
        get_approval_signing_secret().encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{b64}.{sig}"


def _sample_hash() -> str:
    return compute_action_payload_hash(
        build_canonical_action_payload(
            action="rollback_deploy",
            target="checkout-api",
            change_id="DEPLOY-087",
        )
    )


class TestWave1ManifestAndPinning:
    def test_ce1_manifest_uses_verified_gemini_model(self) -> None:
        manifest = json.loads((REPO_ROOT / "config" / "trueforge" / "agent_manifest.json").read_text(encoding="utf-8"))
        assert manifest["manifest"]["model"]["name"] == "google-gemini/gemini-3-6-flash"

    def test_ce2_incident_intel_deferred_and_security_controls_preserved(self) -> None:
        manifest = json.loads((REPO_ROOT / "config" / "trueforge" / "agent_manifest.json").read_text(encoding="utf-8"))
        cfg = manifest["manifest"]["config"]
        servers = {s["name"]: s for s in manifest["manifest"]["mcp_servers"]}

        assert set(servers.keys()) == {"incident-evidence", "incident-intel", "incident-actions"}
        assert servers["incident-intel"]["preload"] is False
        assert servers["incident-intel"]["preload_tools"] == []
        assert servers["incident-evidence"]["preload"] is True
        assert servers["incident-actions"]["preload"] is True
        assert "apply_fix" in servers["incident-actions"]["require_approval_for_tools"]
        assert cfg["dynamic_sub_agents"]["enabled"] is True

    def test_mcp1_start_all_pins_trueforge_01880(self) -> None:
        ps1 = (REPO_ROOT / "start_all.ps1").read_text(encoding="utf-8")
        assert "@truefoundry/trueforge@0.188.0" in ps1


class TestWave1ApprovalPayloadHash:
    @pytest.mark.parametrize(
        "env_override",
        [
            {"PRODUCTION_MODE": "1", "AEGIS_ENV": "production", "ENFORCE_VALIDATION": "0"},
            {"PRODUCTION_MODE": "0", "AEGIS_ENV": "development", "ENFORCE_VALIDATION": "1"},
        ],
    )
    def test_ta1_strict_mode_rejects_missing_hashes(self, env_override: dict) -> None:
        h = _sample_hash()
        now = time.time()
        env = {**env_override, "APPROVAL_SIGNING_SECRET": "test-secret-wave1-strict"}
        with mock.patch.dict("os.environ", env, clear=False):
            tok_no_hash = _sign_custom_payload({
                "approval_id": "APR-NO-HASH",
                "incident_id": "IR-003",
                "proposal_id": "PROP-1",
                "action": "rollback_deploy",
                "target_service": "checkout-api",
                "change_id": "DEPLOY-087",
                "decision": "APPROVED",
                "approver": "operator",
                "issued_at": now,
                "expires_at": now + 300.0,
            })
            ok, _, err = verify_approval_token(
                tok_no_hash, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087",
                expected_action_payload_hash=h,
            )
            assert not ok and "action_payload_hash" in err

            tok_with_hash = issue_approval_token(
                "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087",
                action_payload_hash=h,
            )
            ok2, _, err2 = verify_approval_token(
                tok_with_hash, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087",
                expected_action_payload_hash="",
            )
            assert not ok2 and "action_payload_hash" in err2

            ok3, _, err3 = verify_approval_token(
                tok_no_hash, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087",
                expected_action_payload_hash="",
            )
            assert not ok3 and "required in strict mode" in err3

    def test_ta1_mismatched_and_valid_hashes(self) -> None:
        h = _sample_hash()
        bad_h = "0" * 64
        env = {"PRODUCTION_MODE": "1", "AEGIS_ENV": "production", "APPROVAL_SIGNING_SECRET": "test-secret-wave1-match"}
        with mock.patch.dict("os.environ", env, clear=False):
            tok = issue_approval_token(
                "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087",
                action_payload_hash=h,
            )
            ok_bad, _, err_bad = verify_approval_token(
                tok, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087",
                expected_action_payload_hash=bad_h,
            )
            assert not ok_bad and "mismatch" in err_bad

            ok_good, _, err_good = verify_approval_token(
                tok, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087",
                expected_action_payload_hash=h,
            )
            assert ok_good and err_good == ""

    def test_ta1_legacy_behavior_preserved_outside_strict_mode(self) -> None:
        now = time.time()
        env = {
            "PRODUCTION_MODE": "0",
            "AEGIS_ENV": "development",
            "ENFORCE_VALIDATION": "0",
            "APPROVAL_SIGNING_SECRET": "test-secret-wave1-legacy",
        }
        with mock.patch.dict("os.environ", env, clear=False):
            tok = _sign_custom_payload({
                "approval_id": "APR-LEGACY-1",
                "incident_id": "IR-003",
                "proposal_id": "PROP-1",
                "action": "rollback_deploy",
                "target_service": "checkout-api",
                "change_id": "DEPLOY-087",
                "decision": "APPROVED",
                "approver": "operator",
                "issued_at": now,
                "expires_at": now + 300.0,
            })
            ok, _, err = verify_approval_token(
                tok, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087",
            )
            assert ok and err == ""


class TestWave1ApprovalTimestamps:
    def _base_payload(self, issued_at, expires_at) -> dict:
        return {
            "approval_id": "APR-W1-1",
            "incident_id": "IR-003",
            "proposal_id": "PROP-1",
            "action": "rollback_deploy",
            "target_service": "checkout-api",
            "change_id": "DEPLOY-087",
            "decision": "APPROVED",
            "approver": "operator",
            "issued_at": issued_at,
            "expires_at": expires_at,
            "action_payload_hash": _sample_hash(),
        }

    def test_ta2_valid_and_slight_skew_allowed(self) -> None:
        now = time.time()
        h = _sample_hash()
        env = {"PRODUCTION_MODE": "1", "AEGIS_ENV": "production", "APPROVAL_SIGNING_SECRET": "test-secret-wave1-ts"}
        with mock.patch.dict("os.environ", env, clear=False):
            tok_ok = _sign_custom_payload(self._base_payload(now - 2.0, now + 300.0))
            assert verify_approval_token(tok_ok, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087", h)[0]

            tok_skew = _sign_custom_payload(self._base_payload(now + APPROVAL_CLOCK_SKEW_SECONDS - 5.0, now + 300.0))
            assert verify_approval_token(tok_skew, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087", h)[0]

    def test_ta2_future_expired_and_invalid_rejected(self) -> None:
        now = time.time()
        h = _sample_hash()
        env = {"PRODUCTION_MODE": "1", "AEGIS_ENV": "production", "APPROVAL_SIGNING_SECRET": "test-secret-wave1-ts"}
        with mock.patch.dict("os.environ", env, clear=False):
            tok_future = _sign_custom_payload(self._base_payload(now + APPROVAL_CLOCK_SKEW_SECONDS + 15.0, now + 600.0))
            ok_f, _, err_f = verify_approval_token(tok_future, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087", h)
            assert not ok_f and "future" in err_f

            tok_exp = _sign_custom_payload(self._base_payload(now - 600.0, now - 5.0))
            ok_e, _, err_e = verify_approval_token(tok_exp, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087", h)
            assert not ok_e and "expired" in err_e

            for bad_ts in ("not-a-number", None, True):
                tok_bad = _sign_custom_payload(self._base_payload(bad_ts, now + 300.0))
                ok_b, _, err_b = verify_approval_token(tok_bad, "IR-003", "PROP-1", "rollback_deploy", "checkout-api", "DEPLOY-087", h)
                assert not ok_b and "issued_at" in err_b
