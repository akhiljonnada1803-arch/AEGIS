from datetime import datetime, timezone
import hashlib
from pathlib import Path
import pytest

from ml.evaluation.splits import (
    EvaluationRegime,
    SplitError,
    cross_source_split,
    group_kfold_splits,
    temporal_split,
    unseen_template_split,
)
from ml.external_datasets.ingestion import (
    ingest_external_file,
    iter_apache,
    iter_bgl,
    iter_hadoop,
    iter_hdfs,
    iter_openssh,
    iter_openstack,
    verify_external_manifest,
)
from ml.external_datasets.quality import audit_canonical_records, audit_external_records
from ml.external_datasets.registry import EXTERNAL_DATASET_REGISTRY, get_dataset_entry, list_dataset_entries
from ml.external_datasets.schemas import IngestionStatus, LicenseStatus, MLTask
from ml.schema import CanonicalIncidentRecord, DatasetOrigin, LabelTier, VerificationStatus


def test_01_03_registry_and_license_review_status() -> None:
    expected = {"apache", "openssh", "hdfs", "openstack", "hadoop", "bgl"}
    assert set(EXTERNAL_DATASET_REGISTRY.keys()) == expected
    entries = list_dataset_entries()
    assert len(entries) == 6
    for entry in entries:
        assert entry.repository_url.startswith("https://")
        assert entry.license_status == LicenseStatus.LICENSE_REVIEW_REQUIRED
        assert entry.source_checksum is None
        assert entry.ingestion_status == IngestionStatus.AWAITING_DOWNLOAD


def test_02_04_05_06_07_adapters_parse_mask_and_preserve_labels(tmp_path: Path) -> None:
    apache_log = tmp_path / "Apache.log"
    apache_log.write_text(
        "[Sun Nov 06 04:06:14 2005] [error] [client 204.100.200.22] mod_jk child workerEnv in error state 1\n",
        encoding="utf-8",
    )
    a_recs = list(iter_apache(apache_log))
    assert len(a_recs) == 1
    assert a_recs[0].original_label is None
    assert "204.100.200.22" not in a_recs[0].masked_message
    assert a_recs[0].verification_status == VerificationStatus.UNVERIFIED

    ssh_log = tmp_path / "SSH.log"
    ssh_log.write_text(
        "Dec 10 06:55:46 LabSZ sshd[24200]: Failed password for invalid user admin from 198.51.100.12 port 40920 ssh2\n",
        encoding="utf-8",
    )
    s_recs = list(iter_openssh(ssh_log))
    assert len(s_recs) == 1
    assert s_recs[0].event_category == "auth_invalid_user"
    assert "admin" not in s_recs[0].masked_message
    assert "198.51.100.12" not in s_recs[0].masked_message
    assert "LabSZ" not in s_recs[0].masked_message

    hdfs_log = tmp_path / "HDFS.log"
    hdfs_log.write_text(
        "081109 203615 148 INFO dfs.DataNode$PacketResponder: Receiving block blk_-1608999687919862906 src: /10.250.19.102:54106\n",
        encoding="utf-8",
    )
    hdfs_csv = tmp_path / "anomaly_label.csv"
    hdfs_csv.write_text("BlockId,Label\nblk_-1608999687919862906,Anomaly\n", encoding="utf-8")
    h_recs = list(iter_hdfs(hdfs_log, labels_csv_path=hdfs_csv))
    assert len(h_recs) == 1
    assert h_recs[0].original_label == "Anomaly"
    assert h_recs[0].anomaly_indicator is True
    assert h_recs[0].label_tier == LabelTier.EXTERNAL_SOURCE_LABEL
    assert h_recs[0].mapped_label is None
    assert "blk_-1608999687919862906" not in h_recs[0].masked_message
    assert "<block_id>" in h_recs[0].masked_message
    assert "hdfs_block_id_sha256" in h_recs[0].provenance
    with pytest.raises(ValueError, match="no supported mapping"):
        h_recs[0].to_task_view(MLTask.AEGIS_ROOT_CAUSE)

    os_log = tmp_path / "openstack_abnormal.log"
    os_log.write_text(
        "nova-compute.log.1 2017-05-16 00:00:00.008 2931 ERROR nova.compute.manager [req-abc12345] Instance spawn failed\n",
        encoding="utf-8",
    )
    o_recs = list(iter_openstack(os_log))
    assert o_recs[0].original_label == "abnormal"
    assert o_recs[0].anomaly_indicator is True

    had_log = tmp_path / "container.log"
    had_log.write_text(
        "2015-10-18 18:01:47,978 ERROR [main] org.apache.hadoop.mapreduce.v2.app.MRAppMaster: Network failure connecting rm\n",
        encoding="utf-8",
    )
    had_recs = list(iter_hadoop(had_log, app_id="application_1445144423722_0020", original_label="Network disconnection"))
    assert had_recs[0].original_label == "Network disconnection"
    assert had_recs[0].provenance["hadoop_app_id"] == "application_1445144423722_0020"

    bgl_log = tmp_path / "BGL.log"
    bgl_log.write_text(
        "- 1117838570 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.42.50.675872 R02-M1-N0-C:J12-U11 RAS KERNEL INFO instruction cache parity error corrected\n"
        "APPREAD 1117838900 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.48.20.111111 R02-M1-N0-C:J12-U11 RAS APP FATAL read failure\n",
        encoding="utf-8",
    )
    b_recs = list(iter_bgl(bgl_log))
    assert [r.anomaly_indicator for r in b_recs] == [False, True]
    assert [r.original_label for r in b_recs] == ["-", "APPREAD"]
    assert "R02-M1-N0-C:J12-U11" not in b_recs[0].masked_message


def test_08_15_18_streaming_ingestion_checksums_and_reproducibility(tmp_path: Path) -> None:
    bgl_large = tmp_path / "BGL_sample.log"
    lines = [
        f"- {1117838570 + i} 2005.06.03 R02-M1-N{i % 5} 2005-06-03-15.42.50.000 R02-M1-N{i % 5} RAS KERNEL INFO event msg {i}\n"
        for i in range(500)
    ]
    bgl_large.write_bytes("".join(lines).encode("utf-8"))

    # Wrong expected_sha256 fails closed
    with pytest.raises(ValueError, match="Source checksum mismatch"):
        ingest_external_file("bgl", bgl_large, output_root=tmp_path / "bad", expected_sha256="0" * 64)

    ts = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    j1, m1, man1 = ingest_external_file("bgl", bgl_large, output_root=tmp_path / "o1", generated_at=ts)
    j2, m2, man2 = ingest_external_file("bgl", bgl_large, output_root=tmp_path / "o2", generated_at=ts)
    assert man1.record_count == 500
    assert j1.read_bytes() == j2.read_bytes()
    assert man1.output_checksum == man2.output_checksum
    assert verify_external_manifest(m1) is True

    j1.write_bytes(j1.read_bytes() + b"{}\n")
    assert verify_external_manifest(m1) is False


def test_09_10_11_17_quality_audit_and_task_separation(tmp_path: Path) -> None:
    ssh_log = tmp_path / "SSH.log"
    ssh_log.write_text(
        "Dec 10 06:55:46 LabSZ sshd[1]: Failed password for admin from 198.51.100.1 port 1 ssh2\n"
        "Dec 10 06:55:47 LabSZ sshd[2]: Failed password for admin from 198.51.100.2 port 2 ssh2\n",
        encoding="utf-8",
    )
    recs = list(iter_openssh(ssh_log))
    q_log = audit_external_records(recs, dataset_name="openssh", task=MLTask.LOG_INTELLIGENCE)
    assert q_log.record_count == 2
    assert q_log.exact_duplicate_count == 1
    assert q_log.near_duplicate_count == 1
    assert q_log.diagnostic_leakage_hits == 0

    # Anomaly detection rejects unlabeled OpenSSH rows cleanly
    with pytest.raises(ValueError, match="no verified anomaly labels"):
        recs[0].to_task_view(MLTask.ANOMALY_DETECTION)

    # Diagnostic leakage inside external log triggers fail-closed ingestion check
    leaked_log = tmp_path / "Apache_leak.log"
    leaked_log.write_text(
        "[Sun Nov 06 04:06:14 2005] [error] Issue traced to CartService.apply following deployment CFG\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Diagnostic leakage detected"):
        list(iter_apache(leaked_log))


def test_12_13_14_splitting_and_insufficient_groups_handling() -> None:
    curated = [
        CanonicalIncidentRecord.model_validate_json(ln)
        for ln in Path("data/ml/curated_incidents.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    q_cur = audit_canonical_records(curated, dataset_name="curated", task=MLTask.AEGIS_ROOT_CAUSE)
    assert q_cur.record_count == 9
    assert q_cur.independent_group_count == 8

    # Requesting 10 folds on 8 groups must return insufficient_independent_groups
    under = group_kfold_splits(curated, n_splits=10, regime=EvaluationRegime.AEGIS_ROOT_CAUSE)
    assert under.status == "insufficient_independent_groups"
    assert under.folds == []

    ok = group_kfold_splits(curated, n_splits=3, regime=EvaluationRegime.AEGIS_ROOT_CAUSE)
    assert ok.status == "ready"
    assert len(ok.folds) == 3

    # Source-based isolation check
    with pytest.raises(SplitError, match="overlap"):
        cross_source_split(
            curated,
            train_sources=["curated_scenario:bad_deploy"],
            eval_sources=["curated_scenario:bad_deploy"],
        )

    cs = cross_source_split(
        curated,
        train_sources=["curated_scenario:bad_deploy", "curated_scenario:Apache"],
        eval_sources=["curated_scenario:SSH"],
    )
    assert cs.status == "ready"

    synthetic = [
        CanonicalIncidentRecord.model_validate_json(ln)
        for ln in Path("data/ml/synthetic_incidents.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    ut = unseen_template_split(synthetic, holdout_templates=["tpl_bad_code_deploy_npe", "tpl_memory_exhaustion_heap"])
    assert ut.status == "ready"

    tp = temporal_split(curated, cutoff_timestamp=datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc))
    assert tp.status == "ready"


def test_16_curated_and_synthetic_hashes_unchanged() -> None:
    assert (
        hashlib.sha256(Path("data/ml/curated_incidents.jsonl").read_bytes()).hexdigest()
        == "e3c23baaaac7431dd671e99e3bc34536222b8f5e44411ca1c66f144235d3782c"
    )
    assert (
        hashlib.sha256(Path("data/ml/synthetic_incidents.jsonl").read_bytes()).hexdigest()
        == "30d163a086e245694c014f49ff6d5b6bf0a66880f94431c007b731830efd2067"
    )
