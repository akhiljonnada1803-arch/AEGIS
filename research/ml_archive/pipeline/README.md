# AEGIS ML v1.0 — Data Engineering & Controlled Synthetic Dataset Foundation

Modular, leak-free incident-level dataset pipeline for AEGIS 2.0 (`ml/`).
Model training and runtime integration into `EvidenceFusion` / Gateway are intentionally excluded until separately approved.

---

## Architecture & Modules

- `ml/schema.py` — Pydantic v2 canonical models (`CanonicalIncidentRecord`, `IncidentMetadata`, `SyntheticProvenanceMetadata`, quarantined `RawAlertAudit`, model-safe `IncidentFeatures` with allowlisted `to_model_input()`, and separate `RootCauseLabel` + `RecommendedActionLabel` governance without arbitrary sample weights).
- `ml/masking.py` — Deterministic entity masker (`<service>`, `<ip>`, `<url>`, `<timestamp>`, `<change_id>`, `<incident_id>`, `<ticket>`, `<commit>`, `<num>`) and `DiagnosticLeakageFilter` stripping causal attributions, remediation hints, pre-diagnosed titles, and synthetic banners.
- `ml/extractors.py` — Parsers for `alert.json`, `app.log`, `metrics.csv` (`legacy_4col` and `extended_6col`), and `deploys.json` with UTC timezone enforcement, `observation_cutoff` filtering (`ALERT_TIME` vs `INVESTIGATION_WINDOW`), fail-closed numeric checks, and `FORBIDDEN_FEATURE_ARTIFACTS` blocking (`report.md`, `escalation_summary.md`, `outcomes.json`, `memory.json`).
- `ml/validation.py` — Fail-closed validators (`validate_record`, `validate_dataset`, `validate_no_duplicates`, `validate_split_isolation`) covering diagnostic leakage, masking, temporal bounds, synthetic provenance/tiers, unknown/ambiguous label governance, duplicate feature vectors, and split-group isolation.
- `ml/manifest.py` — Reproducible SHA-256 manifest builders and tamper verifiers for curated (`DatasetManifest`) and synthetic (`SyntheticManifest`) datasets.
- `ml/dataset_builder.py` — Builds `data/ml/curated_incidents.jsonl` and `data/ml/dataset_manifest.json` from `data/incidents/`.
- `ml/synthetic_generator.py` — Controlled, seeded synthetic generator building `data/ml/synthetic_incidents.jsonl` and `data/ml/synthetic_manifest.json`.
- `ml/external_datasets/` — External LogHub registry (`registry.py`), canonical external schema contracts & task views (`schemas.py`), dataset-specific streaming adapters (`ingestion.py` for Apache, OpenSSH, HDFS, OpenStack, Hadoop, BGL), and per-dataset quality/readiness auditing (`quality.py`).
- `ml/evaluation/` — Lineage-, source-, template-, and time-aware splitters (`splits.py`) returning explicit `insufficient_independent_groups` when group counts cannot support requested evaluation folds.

---

## Controlled Synthetic Generator (Phase 3A)

### How It Works
For each variant, `ml/synthetic_generator.py` generates deterministic raw `alert.json`, `app.log`, `metrics.csv` (alternating `legacy_4col` and `extended_6col` schemas), and `deploys.json` payloads in a staging folder—including post-trigger events to prove cutoff enforcement and intentional missing-modality cases—then ingests them through the **exact Phase 2B extractors** (`extract_alert`, `extract_logs`, `extract_telemetry`, `extract_deployments`) and fail-closed `validate_dataset` + `validate_no_duplicates`.

### Available Templates (12 Lineage Groups)

| Template ID | Root-Cause Category | Action Category | Change Signal |
| :--- | :--- | :--- | :--- |
| `tpl_bad_code_deploy_npe` | `bad_code_deployment` | `rollback_deploy` | Same-service code `deploy` |
| `tpl_config_regression_routing` | `configuration_regression` | `revert_config` | Same-service `config_change` |
| `tpl_db_conn_exhaustion_pool` | `database_connection_exhaustion` | `revert_config` | Same-service pool `config_change` |
| `tpl_memory_exhaustion_heap` | `memory_exhaustion` | `restart_service` | None (up to 35% missing `deploys.json`) |
| `tpl_cpu_exhaustion_loop` | `cpu_resource_exhaustion` | `restart_service` | None (up to 30% missing `deploys.json`) |
| `tpl_network_failure_upstream` | `network_failure` | `escalate` | None (up to 40% missing `deploys.json`) |
| `tpl_app_server_worker_stall` | `application_server_failure` | `restart_service` | None |
| `tpl_auth_abuse_rate_spike` | `authentication_abuse` | `revert_config` | Rate-limit/firewall `config_change` |
| `tpl_access_control_misconfig` | `access_control_misconfiguration` | `revert_config` | ACL/DirectoryIndex `config_change` |
| `tpl_disk_exhaustion_volume` | `disk_storage_exhaustion` | `escalate` | None (up to 35% missing `deploys.json`) |
| `tpl_ambiguous_decoy_mixed` | `ambiguous_decoy_incident` | `escalate` | Ambiguous/non-corroborating change |
| `tpl_unknown_insufficient_evidence` | `unknown_insufficient_evidence` | `unlabeled` | Intentional missing logs / metrics / deploys |

### Dataset Separation, Reproducibility & Known Limitations
- **Strict Dataset Separation:** Curated records (`data/ml/curated_incidents.jsonl`, `LabelTier.CURATED_FIXTURE` / `UNLABELED`) and synthetic records (`data/ml/synthetic_incidents.jsonl`, `LabelTier.SYNTHETIC_TEMPLATE` / `UNLABELED`) are stored in completely separate files with separate manifests.
- **Lineage & Split Isolation:** All variants produced by a single `template_id` share `lineage_id == split_group == "template:<template_id>"` so variants from one template cannot cross evaluation boundaries.
- **Deterministic Seeding:** Identical `--seed` and `--variants-per-template` produce byte-identical JSONL output.
- **Limitations:** Synthetic incidents are structured development/testing artifacts, **not** production telemetry. Synthetic performance metrics must never be presented as proof of real-world generalization, and synthetic data cannot replace independently collected, human-verified production incident records.

---

## Usage & Verification

```bash
# Build curated canonical dataset
python -m ml.dataset_builder --mode alert_time --output-dir data/ml

# Build controlled synthetic dataset (120 records by default)
python -m ml.synthetic_generator --seed 20261201 --variants-per-template 10 --output-dir data/ml

# Generate Phase 3B external registry snapshot and readiness report (no large auto-downloads)
python -m ml.external_datasets.quality

# Verify both manifests (Python)
python -c "from pathlib import Path; from ml.manifest import verify_manifest, verify_synthetic_manifest; assert verify_manifest(Path('data/ml/dataset_manifest.json'), Path('data/ml/curated_incidents.jsonl'), Path('data/incidents')); assert verify_synthetic_manifest(Path('data/ml/synthetic_manifest.json'), Path('data/ml/synthetic_incidents.jsonl')); print('ALL MANIFESTS VERIFIED')"

# Run ML tests and full backend regression suite
ENFORCE_VALIDATION=1 python -m pytest tests/ml_tests -v
ENFORCE_VALIDATION=1 python -m pytest tests -q
```
