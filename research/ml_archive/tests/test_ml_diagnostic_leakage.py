import json
from pathlib import Path

from ml.masking import detect_diagnostic_leakage, detect_unmasked_identifiers, sanitize_alert

INCIDENTS_DIR = Path("data/incidents")


def test_sanitize_alert_strips_causal_localization_and_remediation_clauses() -> None:
    res = sanitize_alert(
        "registration-api-db-pool-exhausted",
        (
            "notification-service heap memory at 94.1%. No deploy in the past 2 hours. "
            "Service restart required. NullPointerException traced to CartService.applyDiscount() "
            "immediately following deployment DEPLOY-087. SYNTHETIC STRESS TEST: with 10k log dataset."
        ),
        service_name="notification-service",
        incident_id="IR-004",
    )
    assert "db-pool-exhausted" not in res.sanitized_title.lower()
    assert "no deploy" not in res.symptom_summary.lower()
    assert "restart required" not in res.symptom_summary.lower()
    assert "traced to" not in res.symptom_summary.lower()
    assert "deploy-087" not in res.symptom_summary.lower()
    assert "synthetic stress test" not in res.symptom_summary.lower()
    assert "heap memory at <num>%" in res.symptom_summary.lower()
    assert detect_diagnostic_leakage(f"{res.sanitized_title} {res.symptom_summary}") == []
    assert len(res.stripped_diagnostic_clauses) >= 4


def test_all_nine_real_alerts_pass_diagnostic_and_identifier_leakage_checks() -> None:
    dirs = sorted(p for p in INCIDENTS_DIR.iterdir() if p.is_dir())
    assert len(dirs) == 9
    for d in dirs:
        alert = json.loads((d / "alert.json").read_text(encoding="utf-8"))
        res = sanitize_alert(
            alert["alert_name"],
            alert["description"],
            service_name=alert["service"],
            incident_id=alert["incident_id"],
        )
        combined = f"{res.sanitized_title} {res.symptom_summary}"
        assert detect_diagnostic_leakage(combined) == [], f"{d.name}: residual diagnostic leakage in {combined}"
        assert (
            detect_unmasked_identifiers(
                combined,
                service_raw=alert["service"],
                incident_id=alert["incident_id"],
            )
            == []
        ), f"{d.name}: unmasked identifier in {combined}"
