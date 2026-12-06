"""Tests verifying ML production decommission, dependency isolation, and research archival parity."""

import hashlib
import importlib
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_ARCHIVE_SHA256 = {
    "research/ml_archive/datasets/curated/curated_incidents.jsonl": (
        "e3c23baaaac7431dd671e99e3bc34536222b8f5e44411ca1c66f144235d3782c"
    ),
    "research/ml_archive/datasets/synthetic/synthetic_incidents.jsonl": (
        "30d163a086e245694c014f49ff6d5b6bf0a66880f94431c007b731830efd2067"
    ),
    "research/ml_archive/manifests/dataset_manifest.json": (
        "0229726049a0d5fee3446ddaaefbe31f7211da0e64407d7ae177e89612cf9738"
    ),
    "research/ml_archive/manifests/synthetic_manifest.json": (
        "2375d162d186486f6e9590b42c4b2ebc340d5e134db35d4f82e71d16775cc856"
    ),
    "research/ml_archive/manifests/registry_snapshot.json": (
        "f456999199980a81ad07874bf47f3db620e1d3caea42f61c937d09aff30f434f"
    ),
    "research/ml_archive/reports/phase_3b_readiness_report.md": (
        "90c94ceaf4e4d042f58ea67877ac92a35872ab5f76d54c6eeb80e5ae93ffac94"
    ),
}


def test_ml_package_is_not_importable_in_production() -> None:
    assert not (ROOT / "ml").exists()
    assert not (ROOT / "data" / "ml").exists()
    assert not (ROOT / "tests" / "ml_tests").exists()
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("ml")


def test_production_requirements_contain_no_ml_libraries() -> None:
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    forbidden = ("scikit-learn", "sklearn", "joblib", "xgboost", "tensorflow", "torch", "keras", "onnx")
    for pkg in forbidden:
        assert pkg not in reqs, f"Unexpected ML dependency '{pkg}' found in requirements.txt"
    for shared in ("fastapi", "uvicorn", "pydantic", "cryptography", "mcp"):
        assert shared in reqs


def test_production_imports_do_not_load_ml_modules() -> None:
    for mod_name in (
        "gateway.app",
        "agents.orchestrator",
        "agents.evidence_fusion",
        "agents.metrics_analyst",
        "apply_fix_server",
        "evidence_mcp_server",
        "incident_intel_server",
    ):
        importlib.import_module(mod_name)

    for loaded in sys.modules:
        root_pkg = loaded.split(".")[0].lower()
        assert root_pkg not in ("ml", "sklearn", "joblib", "xgboost", "tensorflow", "torch"), (
            f"ML module '{loaded}' loaded during production imports"
        )


def test_gateway_routes_contain_no_ml_endpoints() -> None:
    gw = importlib.import_module("gateway.app")
    paths = [getattr(r, "path", "") for r in gw.app.routes]
    for p in paths:
        low = p.lower()
        assert "/ml" not in low
        assert "/predict" not in low
        assert "/train" not in low
    assert "/api/health" in paths
    assert "/api/incidents" in paths
    assert "/api/approvals" in paths


def test_archived_research_assets_preserve_exact_sha256_checksums() -> None:
    for rel, expected_sha in EXPECTED_ARCHIVE_SHA256.items():
        fp = ROOT / rel
        assert fp.exists(), f"Missing archived asset: {rel}"
        actual = hashlib.sha256(fp.read_bytes()).hexdigest()
        assert actual == expected_sha, f"Checksum mismatch for {rel}: {actual} != {expected_sha}"


def test_decommission_and_architecture_docs_present() -> None:
    for rel in (
        "research/ml_archive/README.md",
        "docs/architecture/AGENT_FIRST_ARCHITECTURE.md",
        "docs/architecture/ML_DECOMMISSION.md",
    ):
        fp = ROOT / rel
        assert fp.exists(), f"Missing documentation file: {rel}"
        assert fp.stat().st_size > 100
