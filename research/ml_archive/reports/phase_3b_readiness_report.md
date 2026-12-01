# AEGIS ML v1.0 — Phase 3B: Dataset Quality & Training Readiness Report

> **Scope:** Pre-training data quality, provenance, leakage, and split-readiness audit. No ML models were trained; no large external archives were downloaded automatically.

---

## 1. Curated & Synthetic AEGIS Datasets (Audited Separately)

| Dataset | Task | Records | Independent Lineages | Exact Dups | Near Dups | Diag Leakage Hits | Identifier Hits | Mapping Coverage | 3/4-Fold Group Split Status | Readiness Status |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| `curated_incidents.jsonl` | AEGIS Root Cause (Task C) | 9 | 8 | 0 | 0 | 0 | 0 | 77.78% | `ready` (10-fold: `insufficient_independent_groups`) | `INSUFFICIENT_DATA` |
| `curated_incidents.jsonl` | Remediation Intel (Task D) | 9 | 8 | 0 | 0 | 0 | 0 | 77.78% | `ready` | `INSUFFICIENT_DATA` |
| `synthetic_incidents.jsonl` | AEGIS Root Cause (Task C) | 120 | 12 | 0 | 70 | 0 | 0 | 91.67% | `ready` | `READY_FOR_AEGIS_ROOT_CAUSE_TRAINING` (dev synthetic only) |
| `synthetic_incidents.jsonl` | Remediation Intel (Task D) | 120 | 12 | 0 | 70 | 0 | 0 | 91.67% | `ready` | `REQUIRES_LABEL_REVIEW` |

### Curated vs. Synthetic Caveats
- **`curated_incidents.jsonl` (`N = 9`, `8` lineages):** Clean (zero duplicates, zero leakage hits), `5` of `12` taxonomy classes have `0` examples (`insufficient_independent_groups` for 10-fold eval). Use as held-out fixture regression verification rather than sole supervised training data.
- **`synthetic_incidents.jsonl` (`N = 120`, `12` templates):** Clean (zero duplicates, zero leakage hits, alternating 4-col and 6-col schemas, explicit missing-data variants). Suitable **only** for controlled development/pipeline training experiments (`unseen_template` holdout holds out whole template families; synthetic evaluation is **not** proof of production accuracy).

---

## 2. Public External Datasets Registry & Readiness Assessment

### `apache`
- **Ingestion Status:** `awaiting_download` (`0` ingested records locally)
- **Source Provenance:** https://github.com/logpai/loghub/tree/master/Apache — Zhu et al., 'Loghub: A Large Collection of System Log Datasets that Facilitate Log Analytics', IEEE ISSRE / arXiv:2008.06448 (Zenodo record 8196385). Originally collected from an Apache HTTP Server Linux environment.
- **Expected Size:** ~4.9 MB (full Apache.log archive; ~56k lines)
- **License Status:** `license_review_required` (Unverified upstream redistribution terms (LogHub / academic research archive))
- **Original Labels & Semantics:** `['unlabeled']` — Unlabeled raw error logs. Does NOT contain ground-truth anomaly labels or AEGIS root-cause labels.
- **Task Suitability:** Log Classification=`LICENSE_REVIEW_REQUIRED`, Anomaly Research=`NOT_SUITABLE`, AEGIS Root Cause=`NOT_SUITABLE`, Remediation Intel=`NOT_SUITABLE`
- **Known Leakage Risks & Blockers:** Unlabeled raw Apache HTTPd error logs; missing license verification and local download. Limitations: No ground-truth anomaly or root-cause labels in upstream file.; Log timestamps lack timezone offset and use legacy 2005 format.; No paired metrics.csv or deployment change history.
- **Manual Download Instructions (Requires Approval):** Download Apache.tar.gz manually from https://zenodo.org/records/8196385 after license review, verify SHA-256, and place under data/ml/external/raw/apache/Apache.log.

### `bgl`
- **Ingestion Status:** `awaiting_download` (`0` ingested records locally)
- **Source Provenance:** https://github.com/logpai/loghub/tree/master/BGL — Oliner & Stearley, 'What Supercomputers Say: A Study of Five System Logs', DSN 2007; Zhu et al., 'Loghub: A Large Collection of System Log Datasets that Facilitate Log Analytics', IEEE ISSRE / arXiv:2008.06448 (Zenodo record 8196385).
- **Expected Size:** ~708 MB uncompressed (~4.75M lines; ~53 MB compressed)
- **License Status:** `license_review_required` (Unverified upstream redistribution terms (Sandia/LLNL / LogHub archive))
- **Original Labels & Semantics:** `['-', 'APPREAD', 'KERNREC', 'FATAL', '...']` — First token is '-' for normal RAS events or an alert category string for failure/alert events in Blue Gene/L supercomputer logs. Binary anomaly indicator ('-' vs non-'-') supports anomaly research only; hardware RAS tags do not map to microservice AEGIS root causes.
- **Task Suitability:** Log Classification=`LICENSE_REVIEW_REQUIRED`, Anomaly Research=`LICENSE_REVIEW_REQUIRED`, AEGIS Root Cause=`NOT_SUITABLE`, Remediation Intel=`NOT_SUITABLE`
- **Known Leakage Risks & Blockers:** ~708 MB RAS logs (~4.75M lines) with binary alert indicator ('-' vs tag); streaming required; hardware logs not suitable for AEGIS root cause. Limitations: Multi-million line scale (~4.75M lines) requires strict streaming ingestion.; Supercomputer hardware/kernel logs differ substantially from microservice incidents.; Naive random line splits leak clustered failure bursts across time.
- **Manual Download Instructions (Requires Approval):** Download BGL.tar.gz from https://zenodo.org/records/8196385 only after explicit approval & license review, verify SHA-256, and place under data/ml/external/raw/bgl/BGL.log.

### `hadoop`
- **Ingestion Status:** `awaiting_download` (`0` ingested records locally)
- **Source Provenance:** https://github.com/logpai/loghub/tree/master/Hadoop — Zhu et al., 'Loghub: A Large Collection of System Log Datasets that Facilitate Log Analytics', IEEE ISSRE / arXiv:2008.06448 (Zenodo record 8196385). Fault-injection MapReduce cluster logs.
- **Expected Size:** ~48 MB (~394k lines across application directories)
- **License Status:** `license_review_required` (Unverified upstream redistribution terms (LogHub archive))
- **Original Labels & Semantics:** `['Normal', 'Machine down', 'Network disconnection', 'Disk full']` — Application-level fault injection labels from abnormal_label.txt identifying injected cluster failures (Normal, Machine down, Network disconnection, Disk full). Mapped ONLY where explicit fault semantics match; not equivalent to full AEGIS incident episodes without telemetry/deploys.
- **Task Suitability:** Log Classification=`LICENSE_REVIEW_REQUIRED`, Anomaly Research=`LICENSE_REVIEW_REQUIRED`, AEGIS Root Cause=`NOT_SUITABLE`, Remediation Intel=`NOT_SUITABLE`
- **Known Leakage Risks & Blockers:** Has app-level MapReduce fault labels (~48 MB); requires app_id grouping + license review. Limitations: Labels apply at MapReduce application directory level; line-level splits would leak application identity.; Timestamps carry local wall-clock precision without explicit UTC offset.
- **Manual Download Instructions (Requires Approval):** Download Hadoop.zip from https://zenodo.org/records/8196385 after license review and place under data/ml/external/raw/hadoop/.

### `hdfs`
- **Ingestion Status:** `awaiting_download` (`0` ingested records locally)
- **Source Provenance:** https://github.com/logpai/loghub/tree/master/HDFS — Xu et al., 'Detecting Large-Scale System Problems by Mining Console Logs', SOSP 2009; repackaged in Zhu et al., 'Loghub: A Large Collection of System Log Datasets that Facilitate Log Analytics', IEEE ISSRE / arXiv:2008.06448 (Zenodo record 8196385).
- **Expected Size:** ~1.5 GB uncompressed (~11.1M lines; ~147 MB compressed)
- **License Status:** `license_review_required` (Unverified upstream redistribution terms (UC Berkeley / LogHub archive))
- **Original Labels & Semantics:** `['Normal', 'Anomaly']` — Block-level session labels from anomaly_label.csv indicating whether an HDFS block lifecycle sequence (Normal vs Anomaly) experienced an injected/observed HDFS fault. Does NOT specify AEGIS incident root cause.
- **Task Suitability:** Log Classification=`LICENSE_REVIEW_REQUIRED`, Anomaly Research=`LICENSE_REVIEW_REQUIRED`, AEGIS Root Cause=`NOT_SUITABLE`, Remediation Intel=`NOT_SUITABLE`
- **Known Leakage Risks & Blockers:** Has block-level Normal/Anomaly labels (~1.5 GB); awaiting download approval + license review; unsuitable for microservice root cause. Limitations: Large dataset (>1.5 GB); must use streaming/chunked sequence aggregation.; Labels exist at block-session granularity (BlockId), not individual lines.; HDFS block anomalies do not map cleanly to web-service AEGIS root causes.
- **Manual Download Instructions (Requires Approval):** Download HDFS_v1.zip manually from https://zenodo.org/records/8196385 after license review and approval, verify checksum, and place under data/ml/external/raw/hdfs/.

### `openssh`
- **Ingestion Status:** `awaiting_download` (`0` ingested records locally)
- **Source Provenance:** https://github.com/logpai/loghub/tree/master/SSH — Zhu et al., 'Loghub: A Large Collection of System Log Datasets that Facilitate Log Analytics', IEEE ISSRE / arXiv:2008.06448 (Zenodo record 8196385). Collected from OpenSSH daemon authentication logs on a Linux host.
- **Expected Size:** ~70 MB (full SSH.log; ~655k lines)
- **License Status:** `license_review_required` (Unverified upstream redistribution terms (LogHub / academic research archive))
- **Original Labels & Semantics:** `['unlabeled']` — Unlabeled raw syslog authentication stream. Failed auth events indicate auth attempts, NOT confirmed compromise or verified AEGIS root causes.
- **Task Suitability:** Log Classification=`LICENSE_REVIEW_REQUIRED`, Anomaly Research=`REQUIRES_LABEL_REVIEW`, AEGIS Root Cause=`NOT_SUITABLE`, Remediation Intel=`NOT_SUITABLE`
- **Known Leakage Risks & Blockers:** Unlabeled raw sshd auth logs (contains IPs/usernames requiring masking); failed auth != verified root cause. Limitations: No per-line anomaly labels in upstream raw SSH.log.; Contains IPv4 addresses, hostnames, and usernames requiring masking.; Distinguishing benign failed passwords from coordinated brute-force abuse requires sequence/rate context.
- **Manual Download Instructions (Requires Approval):** Download SSH.tar.gz manually from https://zenodo.org/records/8196385 after license review, verify SHA-256, and place under data/ml/external/raw/openssh/SSH.log.

### `openstack`
- **Ingestion Status:** `awaiting_download` (`0` ingested records locally)
- **Source Provenance:** https://github.com/logpai/loghub/tree/master/OpenStack — Du et al., 'DeepLog: Anomaly Detection and Diagnosis from System Logs through Deep Learning', CCS 2017; Zhu et al., 'Loghub: A Large Collection of System Log Datasets that Facilitate Log Analytics', IEEE ISSRE / arXiv:2008.06448 (Zenodo record 8196385).
- **Expected Size:** ~60 MB (~207k lines across normal/abnormal files)
- **License Status:** `license_review_required` (Unverified upstream redistribution terms (LogHub archive))
- **Original Labels & Semantics:** `['normal', 'abnormal']` — File-level run provenance (normal vs abnormal VM launch/cleanup trace files). Absence of per-line labels and absence of multi-signal telemetry prevents direct AEGIS root-cause mapping.
- **Task Suitability:** Log Classification=`LICENSE_REVIEW_REQUIRED`, Anomaly Research=`LICENSE_REVIEW_REQUIRED`, AEGIS Root Cause=`NOT_SUITABLE`, Remediation Intel=`NOT_SUITABLE`
- **Known Leakage Risks & Blockers:** Has file-level normal/abnormal VM traces (~60 MB); requires request/VM lineage isolation + license review. Limitations: Labels are file-level (normal vs abnormal run), creating severe risk of file-level artifact leakage if split naively.; Requires VM/request-instance lineage grouping to avoid cross-split leakage.
- **Manual Download Instructions (Requires Approval):** Download OpenStack.tar.gz from https://zenodo.org/records/8196385 after license review and place under data/ml/external/raw/openstack/.

