from ml.masking import detect_unmasked_identifiers, mask_entities


def test_mask_entities_scrubs_ips_urls_ids_commits_and_services() -> None:
    raw = (
        "Deploy DEPLOY-087 by ci-bot on checkout-api at 2026-11-20T11:27:00Z "
        "commit a3f92c1 PR #312 https://github.com/university/checkout-api/pull/312 "
        "client 204.100.200.22 ticket INFRA-991 src/services/CartService.java REQ-000123"
    )
    masked, tags = mask_entities(raw, service_name="checkout-api", incident_id="IR-003")

    assert "checkout-api" not in masked
    assert "DEPLOY-087" not in masked
    assert "ci-bot" not in masked
    assert "2026-11-20T11:27:00Z" not in masked
    assert "a3f92c1" not in masked
    assert "204.100.200.22" not in masked
    assert "INFRA-991" not in masked
    assert "REQ-000123" not in masked
    assert "https://" not in masked
    assert "CartService.java" not in masked
    assert detect_unmasked_identifiers(masked, service_raw="checkout-api", incident_id="IR-003") == []
    assert {"service_name", "change_id", "ip", "url", "ticket"}.issubset(set(tags))


def test_detect_unmasked_identifiers_flags_leaked_tokens() -> None:
    hits = detect_unmasked_identifiers(
        "Alert on checkout-api IR-003 from 10.0.0.1 after DEPLOY-087",
        service_raw="checkout-api",
        incident_id="IR-003",
    )
    assert "raw_service:checkout-api" in hits
    assert "raw_incident_id:IR-003" in hits
    assert "raw_ipv4" in hits
    assert "raw_change_id" in hits
