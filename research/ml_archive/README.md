# AEGIS ML Research Archive (`research/ml_archive/`)

This directory preserves the experimental **AEGIS ML v1.0** data-engineering work (`Phases 2A–3B`) cleanly separated from the production AEGIS application.

---

## 1. Why ML Was Decommissioned from Production
AEGIS transitioned to an **Agent-First, Evidence-Driven Incident Response Architecture**:
1. The production backend (`gateway/`, `agents/`, MCP servers, `storage/`, `security/`) and React frontend already operated deterministically + via TrueForge/Gemini agent reasoning with zero runtime dependency on trained `.pkl` models or `scikit-learn`.
2. Audit findings showed only `9` curated incident scenarios (`8` distinct lineage groups; `5` of `12` taxonomy classes with `0` real examples), making supervised ML models non-generalizable without real production telemetry.
3. Public external LogHub archives (`Apache`, `OpenSSH`, `HDFS`, `OpenStack`, `Hadoop`, `BGL`) remain `license_review_required` / `awaiting_download` and do not map directly to AEGIS multi-signal microservice root causes.
4. Keeping ML out of production eliminates ML runtime dependency bloat, diagnostic/dataset leakage risk, and unverified black-box predictions inside high-consequence remediation gates.

---

## 2. Preserved Research Assets

| Archive Path | Contents | SHA-256 Parity |
|---|---|---|
| `datasets/curated/curated_incidents.jsonl` | 9 normalized curated scenario records (`IR-001`..`IR-008`, `STRESS-10K-001`) | `e3c23baaaac7431dd671e99e3bc34536222b8f5e44411ca1c66f144235d3782c` |
| `datasets/synthetic/synthetic_incidents.jsonl` | 120 deterministic seeded synthetic records (`seed=20261201`, 12 templates) | `30d163a086e245694c014f49ff6d5b6bf0a66880f94431c007b731830efd2067` |
| `manifests/dataset_manifest.json` | Phase 2B curated SHA-256 lineage & taxonomy manifest | `0229726049a0d5fee3446ddaaefbe31f7211da0e64407d7ae177e89612cf9738` |
| `manifests/synthetic_manifest.json` | Phase 3A synthetic manifest & per-record checksums | `2375d162d186486f6e9590b42c4b2ebc340d5e134db35d4f82e71d16775cc856` |
| `manifests/registry_snapshot.json` | Phase 3B external LogHub registry metadata | `f456999199980a81ad07874bf47f3db620e1d3caea42f61c937d09aff30f434f` |
| `reports/phase_3b_readiness_report.md` | Phase 3B per-dataset and per-task quality/readiness audit | `90c94ceaf4e4d042f58ea67877ac92a35872ab5f76d54c6eeb80e5ae93ffac94` |
| `pipeline/` | Archived Pydantic v2 schema, masking, extractors, validation, manifest, generator, external adapters, splits | Byte-identical to `ml/` |
| `tests/` | Archived `34` Phase 2B–3B research tests | Byte-identical to `tests/ml_tests/` |

*(Historical manifests such as `dataset_manifest.json`, `synthetic_manifest.json`, and `registry_snapshot.json` are preserved byte-for-byte to maintain exact SHA-256 provenance; they intentionally retain pre-archive historical paths such as `data/ml/curated_incidents.jsonl` and `data/ml/synthetic_incidents.jsonl`, which are non-active historical references.)*

*(Active scenario fixtures under `data/incidents/`, including `data/incidents/Apache/` and `data/incidents/SSH/`, remain in production exclusively as deterministic incident-response scenario fixtures.)*

---

## 3. Production Package Isolation & Why Not Production-Ready
- `research/` and `research/ml_archive/` intentionally omit package-discovery roots on `PYTHONPATH`; top-level `import ml` fails closed in production.
- **Not Production-Ready:** Archived synthetic datasets reflect `12` handcrafted templates rather than real production incidents; no trained supervised classifiers exist here, and `requirements.txt` contains zero ML-only dependencies (`scikit-learn`, `joblib`, etc.).

---

## 4. Reproducing Historical Research Experiments & Future Reintroduction
To inspect or re-run the archived research tests safely without adding `ml/` back to production:
```bash
# Temporarily copy or mount research/ml_archive/pipeline as 'ml' in an isolated research workspace/virtualenv
```
If an optional ML capability (e.g., offline log clustering or human-verified advisory triage) is reintroduced in the future, it must:
1. Run as an isolated optional service/module behind explicit feature flags,
2. Train solely on license-cleared and independently verified incident datasets with strict group/lineage splits, and
3. Remain strictly advisory—never bypassing sandbox validation (`validate_proposal`), human approval, HMAC tokens, or `SQLiteApprovalStore` single-use consumption.
