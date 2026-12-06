"""Provenance and license registry for public external log datasets."""

from __future__ import annotations

from typing import Dict, List

from ml.external_datasets.schemas import ExternalDatasetEntry, IngestionStatus, LicenseStatus

LOGHUB_URL = "https://github.com/logpai/loghub"
LOGHUB_ZENODO_URL = "https://zenodo.org/records/8196385"
LOGHUB_PUBLICATION = (
    "Zhu et al., 'Loghub: A Large Collection of System Log Datasets that Facilitate Log Analytics', "
    "IEEE ISSRE / arXiv:2008.06448 (Zenodo record 8196385)."
)

EXTERNAL_DATASET_REGISTRY: Dict[str, ExternalDatasetEntry] = {
    "apache": ExternalDatasetEntry(
        dataset_name="apache",
        repository_url=f"{LOGHUB_URL}/tree/master/Apache",
        publication_info=f"{LOGHUB_PUBLICATION} Originally collected from an Apache HTTP Server Linux environment.",
        license_name="Unverified upstream redistribution terms (LogHub / academic research archive)",
        license_status=LicenseStatus.LICENSE_REVIEW_REQUIRED,
        usage_restrictions="Requires upstream LogHub/Apache source license review before redistribution or production training.",
        original_files=["Apache.log", "Apache_2k.log"],
        original_format="Apache HTTPd error log text: [Day Mon DD HH:MM:SS YYYY] [level] [client <ip>] message",
        original_labels=[],
        label_semantics="Unlabeled raw error logs. Does NOT contain ground-truth anomaly labels or AEGIS root-cause labels.",
        expected_size_description="~4.9 MB (full Apache.log archive; ~56k lines)",
        source_checksum=None,
        ingestion_status=IngestionStatus.AWAITING_DOWNLOAD,
        known_limitations=[
            "No ground-truth anomaly or root-cause labels in upstream file.",
            "Log timestamps lack timezone offset and use legacy 2005 format.",
            "No paired metrics.csv or deployment change history.",
        ],
        download_instructions=(
            f"Download Apache.tar.gz manually from {LOGHUB_ZENODO_URL} after license review, verify SHA-256, "
            "and place under data/ml/external/raw/apache/Apache.log."
        ),
    ),
    "openssh": ExternalDatasetEntry(
        dataset_name="openssh",
        repository_url=f"{LOGHUB_URL}/tree/master/SSH",
        publication_info=f"{LOGHUB_PUBLICATION} Collected from OpenSSH daemon authentication logs on a Linux host.",
        license_name="Unverified upstream redistribution terms (LogHub / academic research archive)",
        license_status=LicenseStatus.LICENSE_REVIEW_REQUIRED,
        usage_restrictions="Contains raw IPs/usernames; requires license review and strict PII/identifier masking.",
        original_files=["SSH.log", "SSH_2k.log"],
        original_format="Syslog sshd lines: Mon DD HH:MM:SS <host> sshd[pid]: message",
        original_labels=[],
        label_semantics=(
            "Unlabeled raw syslog authentication stream. Failed auth events indicate auth attempts, NOT confirmed "
            "compromise or verified AEGIS root causes."
        ),
        expected_size_description="~70 MB (full SSH.log; ~655k lines)",
        source_checksum=None,
        ingestion_status=IngestionStatus.AWAITING_DOWNLOAD,
        known_limitations=[
            "No per-line anomaly labels in upstream raw SSH.log.",
            "Contains IPv4 addresses, hostnames, and usernames requiring masking.",
            "Distinguishing benign failed passwords from coordinated brute-force abuse requires sequence/rate context.",
        ],
        download_instructions=(
            f"Download SSH.tar.gz manually from {LOGHUB_ZENODO_URL} after license review, verify SHA-256, "
            "and place under data/ml/external/raw/openssh/SSH.log."
        ),
    ),
    "hdfs": ExternalDatasetEntry(
        dataset_name="hdfs",
        repository_url=f"{LOGHUB_URL}/tree/master/HDFS",
        publication_info=(
            "Xu et al., 'Detecting Large-Scale System Problems by Mining Console Logs', SOSP 2009; "
            f"repackaged in {LOGHUB_PUBLICATION}"
        ),
        license_name="Unverified upstream redistribution terms (UC Berkeley / LogHub archive)",
        license_status=LicenseStatus.LICENSE_REVIEW_REQUIRED,
        usage_restrictions="License review required prior to redistribution; block IDs must be hashed in provenance.",
        original_files=["HDFS.log", "anomaly_label.csv"],
        original_format="Log lines: YYMMDD HHMMSS pid LEVEL component: message with blk_<id>; BlockId->Label CSV",
        original_labels=["Normal", "Anomaly"],
        label_semantics=(
            "Block-level session labels from anomaly_label.csv indicating whether an HDFS block lifecycle sequence "
            "(Normal vs Anomaly) experienced an injected/observed HDFS fault. Does NOT specify AEGIS incident root cause."
        ),
        expected_size_description="~1.5 GB uncompressed (~11.1M lines; ~147 MB compressed)",
        source_checksum=None,
        ingestion_status=IngestionStatus.AWAITING_DOWNLOAD,
        known_limitations=[
            "Large dataset (>1.5 GB); must use streaming/chunked sequence aggregation.",
            "Labels exist at block-session granularity (BlockId), not individual lines.",
            "HDFS block anomalies do not map cleanly to web-service AEGIS root causes.",
        ],
        download_instructions=(
            f"Download HDFS_v1.zip manually from {LOGHUB_ZENODO_URL} after license review and approval, verify checksum, "
            "and place under data/ml/external/raw/hdfs/."
        ),
    ),
    "openstack": ExternalDatasetEntry(
        dataset_name="openstack",
        repository_url=f"{LOGHUB_URL}/tree/master/OpenStack",
        publication_info=(
            "Du et al., 'DeepLog: Anomaly Detection and Diagnosis from System Logs through Deep Learning', CCS 2017; "
            f"{LOGHUB_PUBLICATION}"
        ),
        license_name="Unverified upstream redistribution terms (LogHub archive)",
        license_status=LicenseStatus.LICENSE_REVIEW_REQUIRED,
        usage_restrictions="License review required prior to model training or redistribution.",
        original_files=["openstack_normal1.log", "openstack_normal2.log", "openstack_abnormal.log"],
        original_format="OpenStack Nova compute logs with timestamp, pid, level, component, request/instance IDs",
        original_labels=["normal", "abnormal"],
        label_semantics=(
            "File-level run provenance (normal vs abnormal VM launch/cleanup trace files). Absence of per-line labels "
            "and absence of multi-signal telemetry prevents direct AEGIS root-cause mapping."
        ),
        expected_size_description="~60 MB (~207k lines across normal/abnormal files)",
        source_checksum=None,
        ingestion_status=IngestionStatus.AWAITING_DOWNLOAD,
        known_limitations=[
            "Labels are file-level (normal vs abnormal run), creating severe risk of file-level artifact leakage if split naively.",
            "Requires VM/request-instance lineage grouping to avoid cross-split leakage.",
        ],
        download_instructions=(
            f"Download OpenStack.tar.gz from {LOGHUB_ZENODO_URL} after license review and place under "
            "data/ml/external/raw/openstack/."
        ),
    ),
    "hadoop": ExternalDatasetEntry(
        dataset_name="hadoop",
        repository_url=f"{LOGHUB_URL}/tree/master/Hadoop",
        publication_info=f"{LOGHUB_PUBLICATION} Fault-injection MapReduce cluster logs.",
        license_name="Unverified upstream redistribution terms (LogHub archive)",
        license_status=LicenseStatus.LICENSE_REVIEW_REQUIRED,
        usage_restrictions="License review required before external dataset usage.",
        original_files=["*.log", "abnormal_label.txt"],
        original_format="MapReduce YARN container logs: YYYY-MM-DD HH:MM:SS,ms LEVEL [thread] class: message",
        original_labels=["Normal", "Machine down", "Network disconnection", "Disk full"],
        label_semantics=(
            "Application-level fault injection labels from abnormal_label.txt identifying injected cluster failures "
            "(Normal, Machine down, Network disconnection, Disk full). Mapped ONLY where explicit fault semantics match; "
            "not equivalent to full AEGIS incident episodes without telemetry/deploys."
        ),
        expected_size_description="~48 MB (~394k lines across application directories)",
        source_checksum=None,
        ingestion_status=IngestionStatus.AWAITING_DOWNLOAD,
        known_limitations=[
            "Labels apply at MapReduce application directory level; line-level splits would leak application identity.",
            "Timestamps carry local wall-clock precision without explicit UTC offset.",
        ],
        download_instructions=(
            f"Download Hadoop.zip from {LOGHUB_ZENODO_URL} after license review and place under data/ml/external/raw/hadoop/."
        ),
    ),
    "bgl": ExternalDatasetEntry(
        dataset_name="bgl",
        repository_url=f"{LOGHUB_URL}/tree/master/BGL",
        publication_info=(
            "Oliner & Stearley, 'What Supercomputers Say: A Study of Five System Logs', DSN 2007; "
            f"{LOGHUB_PUBLICATION}"
        ),
        license_name="Unverified upstream redistribution terms (Sandia/LLNL / LogHub archive)",
        license_status=LicenseStatus.LICENSE_REVIEW_REQUIRED,
        usage_restrictions="Large benchmark dataset (~708 MB); license review required before download/training.",
        original_files=["BGL.log"],
        original_format="Space-delimited RAS fields: <alert_tag> <unix_ts> <date> <node> <time> <node> <type> <component> <level> <msg>",
        original_labels=["-", "APPREAD", "KERNREC", "FATAL", "..."],
        label_semantics=(
            "First token is '-' for normal RAS events or an alert category string for failure/alert events in Blue Gene/L "
            "supercomputer logs. Binary anomaly indicator ('-' vs non-'-') supports anomaly research only; hardware RAS tags "
            "do not map to microservice AEGIS root causes."
        ),
        expected_size_description="~708 MB uncompressed (~4.75M lines; ~53 MB compressed)",
        source_checksum=None,
        ingestion_status=IngestionStatus.AWAITING_DOWNLOAD,
        known_limitations=[
            "Multi-million line scale (~4.75M lines) requires strict streaming ingestion.",
            "Supercomputer hardware/kernel logs differ substantially from microservice incidents.",
            "Naive random line splits leak clustered failure bursts across time.",
        ],
        download_instructions=(
            f"Download BGL.tar.gz from {LOGHUB_ZENODO_URL} only after explicit approval & license review, verify SHA-256, "
            "and place under data/ml/external/raw/bgl/BGL.log."
        ),
    ),
}


def get_dataset_entry(name: str) -> ExternalDatasetEntry:
    key = name.strip().lower()
    if key not in EXTERNAL_DATASET_REGISTRY:
        raise KeyError(f"Unknown external dataset '{name}'. Available: {sorted(EXTERNAL_DATASET_REGISTRY)}")
    return EXTERNAL_DATASET_REGISTRY[key]


def list_dataset_entries() -> List[ExternalDatasetEntry]:
    return [EXTERNAL_DATASET_REGISTRY[k] for k in sorted(EXTERNAL_DATASET_REGISTRY)]
