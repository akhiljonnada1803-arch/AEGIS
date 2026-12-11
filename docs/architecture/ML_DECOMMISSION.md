# AEGIS 2.0 — ML Production Decommission Record

**Status:** `SUCCESS — ML REMOVED FROM PRODUCTION`
**Branch:** `feat/trueforge-approval-bridge`

---

## 1. Decommission Summary
The experimental ML data/evaluation package (`ml/`, `data/ml/`, `tests/ml_tests/`) and obsolete trained model artifacts (`models/anomaly_model.pkl`, `models/classifier_vectorizer.pkl`, `models/root_cause_classifier.pkl`, `models/incident_analysis_report.json`) have been removed from the active repository, with historical research datasets and manifests archived under [research/ml_archive/](../../research/ml_archive/README.md).

AEGIS production runs exclusively as an **Agent-First, Evidence-Driven** platform backed by deterministic detection, bounded parallel evidence collection, TrueForge/Gemini agent reasoning, human approval gates, and fail-closed MCP execution controls.

---

## 2. Production Dependency & Code Inspection Results
- **Backend & Frontend ML Imports:** `0` production references to `ml.*`, `scikit-learn`, `joblib`, `pickle`, `xgboost`, `tensorflow`, or `torch` existed in `gateway/`, `agents/`, `apply_fix_server.py`, `evidence_mcp_server.py`, `incident_intel_server.py`, `security/`, `storage/`, or `frontend/src/`.
- **Production Routes & Workers:** `0` ML-only routes, background workers, startup hooks, or UI training/anomaly-score widgets existed in `gateway/app.py` or `frontend/src/` (`by_model` in `CostSummaryResponse` reflects LLM API token billing per Gemini model, retained as core Cost Intelligence).
- **`requirements.txt` & `frontend/package.json`:** Already free of ML-only libraries (`scikit-learn`, `joblib`, `pandas`, `numpy`); all 10 production Python packages (`fastapi`, `uvicorn`, `mcp`, `sse-starlette`, `starlette`, `pydantic`, `httpx`, `anyio`, `jsonschema`, `cryptography`) remain untouched.
- **Unrelated Checkout Preserved:** `C:\PROJECTS\AEGIS` was never modified.

---

## 3. Removed from Production vs. Preserved in Archive
- **Removed from active repository:** `ml/`, `data/ml/`, `tests/ml_tests/`, and `models/` (`anomaly_model.pkl`, `classifier_vectorizer.pkl`, `root_cause_classifier.pkl`, `incident_analysis_report.json`) — `import ml` now raises `ModuleNotFoundError`.
- **Preserved byte-for-byte in `research/ml_archive/` (with identical SHA-256 hashes):**
  - Curated & synthetic JSONL datasets (`curated_incidents.jsonl`, `synthetic_incidents.jsonl`)
  - Lineage, synthetic, and external registry manifests (`dataset_manifest.json`, `synthetic_manifest.json`, `registry_snapshot.json`)
  - Readiness report (`phase_3b_readiness_report.md`)
  - Archived pipeline modules (`research/ml_archive/pipeline/`) and research test suite (`research/ml_archive/tests/`)
- **Retained Active Production Fixtures:** `data/incidents/` (including `Apache/`, `SSH/`, `bad_deploy/`, `db_conn_leak/`, `db_conn_leak_repeat/`, `decoy_deploy/`, `memory_leak/`, `retry_path/`, `stress_test_10k/`) remain active deterministic scenario fixtures used by Gateway and backend integration tests.

---

## 4. Deterministic Alternatives Active in Production
| Capability | Production Mechanism |
|---|---|
| Error & anomaly detection | Static configurable threshold checks in `agents/metrics_analyst.py` (`THRESHOLDS`) & `evidence_mcp_server.py` |
| Log pattern extraction | Deterministic timestamp & regex signature grouping in `agents/log_analyst.py` |
| Temporal causality & root-cause fusion | `agents/sandbox_runner.py` (`run_onset_check`) + `agents/evidence_fusion.py` (`KNOWN_HYPOTHESIS_TEMPLATES`) |
| Prior episode similarity | Deterministic unigram Jaccard + containment (`memory/memory_store.py`) |
| Remediation validation & outcome verification | `incident_intel_server.py` (`validate_proposal`, `verify_fix`) + `outcome_model.py` |
| AI agent reasoning | `agents/orchestrator.py` + `gateway/services/trueforge_adapter.py` |
