from datetime import datetime, timezone
from pathlib import Path
import pytest

from ml.extractors import (
    ExtractionError,
    extract_alert,
    extract_deployments,
    extract_logs,
    extract_telemetry,
)
from ml.schema import ExtractionMode


def test_extract_telemetry_supports_legacy_4col_and_extended_6col() -> None:
    d4 = Path("data/incidents/bad_deploy")
    a4, _, m4 = extract_alert(d4 / "alert.json", extraction_mode=ExtractionMode.ALERT_TIME)
    t4 = extract_telemetry(
        d4 / "metrics.csv",
        service_name=m4["service"],
        triggered_at=m4["triggered_at"],
        observation_cutoff=m4["observation_cutoff"],
        alert_metric=m4["metric"],
        alert_threshold=m4["threshold"],
    )
    assert t4.csv_schema_variant == "legacy_4col"
    assert t4.metrics["5xx_rate_pct"].unit == "percent"
    # Post-trigger rows (> 11:30:00Z) excluded at alert_time cutoff
    assert t4.metrics["5xx_rate_pct"].sample_count == 11
    assert t4.metrics["5xx_rate_pct"].peak_value == 15.2

    d6 = Path("data/incidents/stress_test_10k")
    _, _, m6 = extract_alert(d6 / "alert.json", extraction_mode=ExtractionMode.ALERT_TIME)
    t6 = extract_telemetry(
        d6 / "metrics.csv",
        service_name=m6["service"],
        triggered_at=m6["triggered_at"],
        observation_cutoff=m6["observation_cutoff"],
        alert_metric=m6["metric"],
        alert_threshold=m6["threshold"],
    )
    assert t6.csv_schema_variant == "extended_6col"
    assert t6.metrics["5xx_rate_pct"].unit == "percent"
    assert t6.metrics["5xx_rate_pct"].sample_count == 3


def test_extract_telemetry_rejects_malformed_numeric_values(tmp_path: Path) -> None:
    bad_csv = tmp_path / "metrics.csv"
    bad_csv.write_text(
        "timestamp,service,metric,value\n2026-11-20T11:20:00Z,checkout-api,5xx_rate_pct,not_a_number\n",
        encoding="utf-8",
    )
    ts = datetime(2026, 11, 20, 11, 30, tzinfo=timezone.utc)
    with pytest.raises(ExtractionError, match="Malformed numeric telemetry value"):
        extract_telemetry(bad_csv, service_name="checkout-api", triggered_at=ts, observation_cutoff=ts)


def test_temporal_cutoff_enforces_alert_time_vs_investigation_window() -> None:
    d = Path("data/incidents/bad_deploy")
    _, _, m_alert = extract_alert(d / "alert.json", extraction_mode=ExtractionMode.ALERT_TIME)
    _, _, m_inv = extract_alert(
        d / "alert.json",
        extraction_mode=ExtractionMode.INVESTIGATION_WINDOW,
        investigation_window_seconds=600,
    )

    logs_alert = extract_logs(
        d / "app.log",
        service_name=m_alert["service"],
        incident_id=m_alert["incident_id"],
        triggered_at=m_alert["triggered_at"],
        observation_cutoff=m_alert["observation_cutoff"],
    )
    logs_inv = extract_logs(
        d / "app.log",
        service_name=m_inv["service"],
        incident_id=m_inv["incident_id"],
        triggered_at=m_inv["triggered_at"],
        observation_cutoff=m_inv["observation_cutoff"],
    )
    assert logs_alert.total_lines < logs_inv.total_lines
    assert logs_inv.provenance.records_kept > logs_alert.provenance.records_kept


def test_forbidden_artifact_blocked_and_missing_optional_files_handled(tmp_path: Path) -> None:
    rep = tmp_path / "report.md"
    rep.write_text("# Report", encoding="utf-8")
    ts = datetime(2026, 11, 20, 11, 30, tzinfo=timezone.utc)
    with pytest.raises(ExtractionError, match="Forbidden artifact"):
        extract_logs(rep, service_name="svc", incident_id="IR-1", triggered_at=ts, observation_cutoff=ts)

    missing_logs = extract_logs(
        tmp_path / "app.log", service_name="svc", incident_id="IR-1", triggered_at=ts, observation_cutoff=ts
    )
    missing_deploys = extract_deployments(
        tmp_path / "deploys.json", service_name="svc", incident_id="IR-1", triggered_at=ts, observation_cutoff=ts
    )
    assert missing_logs.total_lines == 0
    assert missing_deploys.total_events_in_window == 0
