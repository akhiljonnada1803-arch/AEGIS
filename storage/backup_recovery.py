"""Safe online SQLite + encrypted JSONL backup, manifest verification, and failure-safe restore for AEGIS 2.0."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from security.audit_integrity import AuditChain, AuditIntegrityError
from security.encryption_manager import EncryptionError, EncryptionManager
from security.key_manager import KeyManagementError, KeyManager
from storage.encrypted_records import is_encrypted_envelope

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_VERSION = "2.0.0"

_EXPECTED_TABLES: Dict[str, Tuple[str, ...]] = {
    "gateway_db": ("incidents", "approvals", "reconciliations", "incident_timeline", "audit_chain", "schema_migrations"),
    "approvals_db": ("consumed_approvals",),
    "auth_db": ("operator_credentials", "operator_sessions", "login_attempts"),
}

_EXPECTED_FILENAMES: Dict[str, str] = {
    "gateway_db": "gateway_state.db",
    "approvals_db": "consumed_approvals.db",
    "auth_db": "operator_auth.sqlite3",
    "applied_fixes": "applied_fixes.jsonl",
    "validations": "validations.jsonl",
    "memory_store": "memory.json",
}


class BackupError(RuntimeError):
    """Raised when creating a backup fails closed."""


class BackupVerificationError(RuntimeError):
    """Raised when backup verification or restore validation fails."""


def _chmod_dir(path: Path) -> None:
    if os.name == "posix" and path.exists():
        os.chmod(path, 0o700)


def _chmod_file(path: Path) -> None:
    if os.name == "posix" and path.exists():
        os.chmod(path, 0o600)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_commit_short() -> Optional[str]:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(ROOT_DIR),
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        val = out.decode("utf-8", errors="ignore").strip()
        return val or None
    except Exception:
        return None


def resolve_persistent_paths(base_dir: Optional[Path] = None) -> Dict[str, Path]:
    """Resolve configured AEGIS persistent storage paths matching runtime precedence."""
    root = (base_dir or ROOT_DIR).resolve()
    gw_env = os.environ.get("GATEWAY_DB_PATH", "").strip()
    fixes_env = os.environ.get("APPLIED_FIXES_PATH", "").strip()
    appr_store_env = os.environ.get("APPROVAL_STORE_PATH", "").strip()
    appr_legacy_env = os.environ.get("AEGIS_CONSUMED_APPROVALS_DB", "").strip()
    auth_env = os.environ.get("AEGIS_AUTH_DB_PATH", "").strip()
    val_env = os.environ.get("VALIDATIONS_PATH", "").strip()
    mem_env = os.environ.get("MEMORY_STORE_PATH", "").strip()

    fixes_path = Path(fixes_env) if fixes_env else (root / "applied_fixes.jsonl")
    # Match apply_fix_server.py precedence (APPROVAL_STORE_PATH -> AEGIS_CONSUMED_APPROVALS_DB -> APPLIED_FIXES_PATH derived -> default)
    if appr_store_env:
        appr_path = Path(appr_store_env)
    elif appr_legacy_env:
        appr_path = Path(appr_legacy_env)
    elif fixes_env:
        appr_path = fixes_path.with_suffix(".approvals.db")
    else:
        appr_path = root / "consumed_approvals.db"

    return {
        "gateway_db": Path(gw_env) if gw_env else (root / "data" / "gateway_state.db"),
        "approvals_db": appr_path,
        "auth_db": Path(auth_env) if auth_env else (root / "data" / "auth" / "operator_auth.sqlite3"),
        "applied_fixes": fixes_path,
        "validations": Path(val_env) if val_env else (root / "validations.jsonl"),
        "memory_store": Path(mem_env) if mem_env else (root / "memory" / "memory.json"),
    }


def _safe_backup_artifact_path(backup_dir: Path, key: str, raw_name: Any) -> Path:
    """Strictly confine manifest artifact filenames to non-symlink expected files inside backup_dir."""
    expected = _EXPECTED_FILENAMES.get(key)
    if not expected:
        raise BackupVerificationError(f"Unexpected artifact key in manifest: '{key}'.")
    if not isinstance(raw_name, str) or not raw_name or raw_name != expected:
        raise BackupVerificationError(f"Unexpected manifest filename for '{key}'.")
    if "/" in raw_name or "\\" in raw_name or ".." in raw_name or Path(raw_name).is_absolute():
        raise BackupVerificationError(f"Unsafe manifest path for '{key}'.")

    bdir_resolved = backup_dir.resolve()
    candidate = backup_dir / raw_name
    if not candidate.exists():
        raise BackupVerificationError(f"Backed-up artifact missing for '{key}': {expected}")
    if candidate.is_symlink():
        raise BackupVerificationError(f"Symlink artifact rejected for '{key}': {expected}")
    if candidate.resolve().parent != bdir_resolved:
        raise BackupVerificationError(f"Path traversal detected for '{key}'.")
    return candidate


def _backup_sqlite_online(src_path: Path, dst_path: Path, db_name: str) -> Dict[str, Any]:
    if not src_path.exists():
        raise BackupError(f"Required SQLite database '{db_name}' is missing.")
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    _chmod_dir(dst_path.parent)
    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        uri = f"{src_path.resolve().as_uri()}?mode=ro"
        src_conn = sqlite3.connect(uri, uri=True, timeout=15.0)
        dst_conn = sqlite3.connect(str(dst_path), timeout=15.0)
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except Exception as exc:
        raise BackupError(f"SQLite online backup failed for '{db_name}': {exc}") from exc
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    _chmod_file(dst_path)
    return _inspect_sqlite_backup(dst_path, db_name)


def _inspect_sqlite_backup(db_path: Path, db_name: str) -> Dict[str, Any]:
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        integ = conn.execute("PRAGMA integrity_check;").fetchone()
        integ_val = str(integ[0]) if integ else "failed"
        if integ_val.lower() != "ok":
            raise BackupVerificationError(f"SQLite integrity check failed for '{db_name}': {integ_val}")

        tables = sorted(
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';").fetchall()
        )
        expected = _EXPECTED_TABLES.get(db_name, ())
        missing_tables = [t for t in expected if t not in tables]
        if missing_tables:
            raise BackupVerificationError(f"Missing expected tables in '{db_name}': {missing_tables}")

        schema_version: Optional[int] = None
        if "schema_migrations" in tables:
            row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations;").fetchone()
            schema_version = int(row["v"]) if row else 0

        if db_name == "gateway_db" and "audit_chain" in tables:
            rows = conn.execute("SELECT * FROM audit_chain ORDER BY seq ASC;").fetchall()
            records = [
                {
                    "seq": r["seq"],
                    "incident_id": r["incident_id"],
                    "event_type": r["event_type"],
                    "timestamp": r["timestamp"],
                    "prev_hash": r["prev_hash"],
                    "record_hash": r["record_hash"],
                    "body": json.loads(r["body_json"]),
                }
                for r in rows
            ]
            AuditChain.verify_chain(records)

        return {
            "name": db_name,
            "file": db_path.name,
            "size_bytes": db_path.stat().st_size,
            "sha256": _sha256_file(db_path),
            "integrity_check": "ok",
            "schema_version": schema_version,
            "tables": tables,
        }
    except BackupVerificationError:
        raise
    except (AuditIntegrityError, Exception) as exc:
        raise BackupVerificationError(f"SQLite verification failed for '{db_name}': {exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def _parse_and_verify_jsonl(
    src_path: Path,
    *,
    expected_aad: Optional[str] = None,
) -> Dict[str, Any]:
    """Read and verify plaintext or AES-256-GCM encrypted JSONL records without mutating src_path."""
    if not src_path.exists():
        return {
            "present_in_source": False,
            "preserved_lines": [],
            "decoded_records": [],
            "encrypted_count": 0,
            "malformed_lines": [],
            "encryption_errors": [],
            "duplicate_operation_ids": [],
        }

    em: Optional[EncryptionManager] = None
    em_init_error: Optional[str] = None
    strict = os.environ.get("AEGIS_STRICT_ENCRYPTED_READ", "0").strip() == "1"

    text = src_path.read_bytes().decode("utf-8", errors="replace")
    preserved_lines: List[str] = []
    decoded_records: List[Dict[str, Any]] = []
    malformed: List[int] = []
    encryption_errors: List[str] = []
    encrypted_count = 0
    seen_ops: Dict[str, int] = {}
    dup_ops: List[str] = []

    for idx, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        preserved_lines.append(stripped)
        try:
            obj = json.loads(stripped)
        except Exception:
            malformed.append(idx)
            continue
        if not isinstance(obj, dict):
            malformed.append(idx)
            continue

        payload_dict: Optional[Dict[str, Any]] = None
        if is_encrypted_envelope(obj):
            encrypted_count += 1
            if em is None and em_init_error is None:
                try:
                    em = EncryptionManager(KeyManager())
                except (KeyManagementError, EncryptionError, Exception) as exc:
                    em_init_error = type(exc).__name__
            if em is None:
                encryption_errors.append(f"line:{idx}:key_unavailable:{em_init_error}")
                continue
            try:
                if expected_aad and obj.get("aad") not in (None, expected_aad):
                    raise EncryptionError("aad_mismatch")
                dec = em.decrypt_record(obj)
                if not isinstance(dec, dict):
                    raise EncryptionError("decrypted_payload_not_dict")
                payload_dict = dec
            except Exception as exc:
                encryption_errors.append(f"line:{idx}:{type(exc).__name__}")
                continue
        else:
            if strict:
                encryption_errors.append(f"line:{idx}:plaintext_rejected_in_strict_mode")
                continue
            payload_dict = obj

        decoded_records.append(payload_dict)
        op_id = payload_dict.get("operation_id")
        if op_id:
            op_str = str(op_id)
            seen_ops[op_str] = seen_ops.get(op_str, 0) + 1
            if seen_ops[op_str] == 2:
                dup_ops.append(op_str)

    return {
        "present_in_source": True,
        "preserved_lines": preserved_lines,
        "decoded_records": decoded_records,
        "encrypted_count": encrypted_count,
        "malformed_lines": malformed,
        "encryption_errors": encryption_errors,
        "duplicate_operation_ids": dup_ops,
    }


def _backup_jsonl_safe(
    src_path: Path,
    dst_path: Path,
    ledger_name: str,
    *,
    expected_aad: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Snapshot JSONL preserving original encrypted envelopes verbatim; never silently omit lines."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    _chmod_dir(dst_path.parent)
    parsed = _parse_and_verify_jsonl(src_path, expected_aad=expected_aad)
    if not parsed["present_in_source"]:
        dst_path.write_text("", encoding="utf-8")
        _chmod_file(dst_path)
        return (
            {
                "name": ledger_name,
                "file": dst_path.name,
                "present_in_source": False,
                "record_count": 0,
                "encrypted_count": 0,
                "malformed_lines": [],
                "encryption_errors": [],
                "duplicate_operation_ids": [],
                "size_bytes": 0,
                "sha256": _sha256_file(dst_path),
            },
            [],
        )

    out_text = ("\n".join(parsed["preserved_lines"]) + "\n") if parsed["preserved_lines"] else ""
    dst_path.write_text(out_text, encoding="utf-8")
    _chmod_file(dst_path)
    return (
        {
            "name": ledger_name,
            "file": dst_path.name,
            "present_in_source": True,
            "record_count": len(parsed["decoded_records"]),
            "encrypted_count": parsed["encrypted_count"],
            "malformed_lines": parsed["malformed_lines"],
            "encryption_errors": parsed["encryption_errors"],
            "duplicate_operation_ids": parsed["duplicate_operation_ids"],
            "size_bytes": dst_path.stat().st_size,
            "sha256": _sha256_file(dst_path),
        },
        parsed["decoded_records"],
    )


def _check_cross_store_consistency(
    gateway_db: Path,
    approvals_db: Path,
    applied_fixes_jsonl: Path,
) -> Dict[str, Any]:
    """Inspect consistency between gateway_state.db, consumed_approvals.db, and applied_fixes.jsonl."""
    parsed = _parse_and_verify_jsonl(applied_fixes_jsonl, expected_aad="applied_fixes")
    fixes_by_appr: Dict[str, Dict[str, Any]] = {}
    for rec in parsed["decoded_records"]:
        apr_id = str(rec.get("approval_id") or "")
        if apr_id:
            fixes_by_appr[apr_id] = rec

    consumed_ids: List[str] = []
    if approvals_db.exists():
        ac = sqlite3.connect(str(approvals_db), timeout=10.0)
        ac.row_factory = sqlite3.Row
        try:
            consumed_ids = [str(r["approval_id"]) for r in ac.execute("SELECT approval_id FROM consumed_approvals;").fetchall()]
        finally:
            ac.close()

    pending_approvals: List[str] = []
    ambiguous_incidents: List[str] = []
    known_approvals: set[str] = set()
    if gateway_db.exists():
        gc = sqlite3.connect(str(gateway_db), timeout=10.0)
        gc.row_factory = sqlite3.Row
        try:
            for r in gc.execute("SELECT approval_id, status FROM approvals;").fetchall():
                aid = str(r["approval_id"])
                known_approvals.add(aid)
                if str(r["status"]) == "pending":
                    pending_approvals.append(aid)
            for r in gc.execute("SELECT incident_id, status, reconciliation_required FROM incidents;").fetchall():
                if int(r["reconciliation_required"] or 0) == 1 or str(r["status"]) in ("ESCALATED", "NOT_RECOVERED"):
                    ambiguous_incidents.append(str(r["incident_id"]))
        finally:
            gc.close()

    consumed_without_ledger = [aid for aid in consumed_ids if aid not in fixes_by_appr]
    ledger_without_approval = [aid for aid in fixes_by_appr.keys() if aid not in known_approvals and aid not in consumed_ids]

    issues: List[str] = []
    if parsed["malformed_lines"]:
        issues.append(f"malformed_jsonl_lines:{len(parsed['malformed_lines'])}")
    if parsed["encryption_errors"]:
        issues.append(f"ledger_encryption_errors:{len(parsed['encryption_errors'])}")
    if parsed["duplicate_operation_ids"]:
        issues.append(f"duplicate_operation_ids:{len(parsed['duplicate_operation_ids'])}")
    if consumed_without_ledger:
        issues.append(f"consumed_without_applied_fix:{len(consumed_without_ledger)}")
    if ledger_without_approval:
        issues.append(f"applied_fix_without_approval:{len(ledger_without_approval)}")
    if ambiguous_incidents:
        issues.append(f"ambiguous_or_escalated_incidents:{len(ambiguous_incidents)}")

    return {
        "consistent": len(issues) == 0,
        "issues": issues,
        "malformed_jsonl_lines": parsed["malformed_lines"],
        "encryption_errors": parsed["encryption_errors"],
        "duplicate_operation_ids": parsed["duplicate_operation_ids"],
        "consumed_without_applied_fix": consumed_without_ledger,
        "applied_fix_without_approval": ledger_without_approval,
        "pending_approvals": pending_approvals,
        "ambiguous_or_escalated_incidents": ambiguous_incidents,
    }


def create_backup(
    backup_root: Path | str,
    paths: Optional[Dict[str, Path]] = None,
) -> Dict[str, Any]:
    """Create an atomic backup set of AEGIS SQLite DBs and JSONL ledgers (never falsely 'verified')."""
    src_paths = paths or resolve_persistent_paths()
    root = Path(backup_root)
    root.mkdir(parents=True, exist_ok=True)
    _chmod_dir(root)
    ts = datetime.now(timezone.utc)
    backup_id = f"aegis-backup-{ts.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    staging = root / f".staging-{backup_id}"
    final_dir = root / backup_id
    staging.mkdir(parents=True, exist_ok=True)
    _chmod_dir(staging)

    try:
        db_meta: Dict[str, Dict[str, Any]] = {}
        for key in ("gateway_db", "approvals_db", "auth_db"):
            db_meta[key] = _backup_sqlite_online(src_paths[key], staging / _EXPECTED_FILENAMES[key], key)

        applied_meta, _ = _backup_jsonl_safe(
            src_paths["applied_fixes"], staging / "applied_fixes.jsonl", "applied_fixes", expected_aad="applied_fixes"
        )
        val_meta, _ = _backup_jsonl_safe(
            src_paths["validations"], staging / "validations.jsonl", "validations", expected_aad="validations"
        )
        ledger_meta = {"applied_fixes": applied_meta, "validations": val_meta}

        extras_meta: Dict[str, Dict[str, Any]] = {}
        mem_src = src_paths.get("memory_store")
        if mem_src and mem_src.exists():
            mem_dst = staging / "memory.json"
            json.loads(mem_src.read_text(encoding="utf-8"))
            shutil.copy2(mem_src, mem_dst)
            _chmod_file(mem_dst)
            extras_meta["memory_store"] = {
                "name": "memory_store",
                "file": "memory.json",
                "size_bytes": mem_dst.stat().st_size,
                "sha256": _sha256_file(mem_dst),
            }

        consistency = _check_cross_store_consistency(
            staging / "gateway_state.db",
            staging / "consumed_approvals.db",
            staging / "applied_fixes.jsonl",
        )
        incomplete_reasons: List[str] = []
        if applied_meta["malformed_lines"] or applied_meta["encryption_errors"]:
            incomplete_reasons.append("applied_fixes_ledger_invalid")
        if val_meta["malformed_lines"] or val_meta["encryption_errors"]:
            incomplete_reasons.append("validations_ledger_invalid")
        verification_status = "incomplete" if incomplete_reasons else "verified"

        manifest: Dict[str, Any] = {
            "backup_id": backup_id,
            "timestamp": ts.isoformat(),
            "app_version": APP_VERSION,
            "git_commit": _git_commit_short(),
            "verification_status": verification_status,
            "incomplete_reasons": incomplete_reasons,
            "databases": db_meta,
            "ledgers": ledger_meta,
            "extras": extras_meta,
            "consistency": consistency,
        }
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        _chmod_file(manifest_path)
        staging.rename(final_dir)
        _chmod_dir(final_dir)
        manifest["backup_dir"] = str(final_dir)
        return manifest
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def verify_backup(backup_dir: Path | str, *, allow_incomplete: bool = False) -> Dict[str, Any]:
    """Verify backup manifest confinement, SHA-256 checksums, SQLite integrity, and encrypted ledgers."""
    bdir = Path(backup_dir)
    manifest_path = bdir / "manifest.json"
    if not manifest_path.exists() or manifest_path.is_symlink():
        raise BackupVerificationError(f"Backup manifest missing or invalid in '{bdir}'.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if not allow_incomplete and manifest.get("verification_status") != "verified":
        raise BackupVerificationError(
            f"Backup verification_status is '{manifest.get('verification_status')}' ({manifest.get('incomplete_reasons')})."
        )

    for key, meta in (manifest.get("databases") or {}).items():
        fpath = _safe_backup_artifact_path(bdir, key, meta.get("file"))
        if _sha256_file(fpath) != meta.get("sha256"):
            raise BackupVerificationError(f"Checksum mismatch for database '{key}'.")
        _inspect_sqlite_backup(fpath, key)

    for key, meta in (manifest.get("ledgers") or {}).items():
        fpath = _safe_backup_artifact_path(bdir, key, meta.get("file"))
        if _sha256_file(fpath) != meta.get("sha256"):
            raise BackupVerificationError(f"Checksum mismatch for ledger '{key}'.")
        aad = "applied_fixes" if key == "applied_fixes" else "validations"
        parsed = _parse_and_verify_jsonl(fpath, expected_aad=aad)
        if not allow_incomplete and (parsed["malformed_lines"] or parsed["encryption_errors"]):
            raise BackupVerificationError(
                f"Ledger '{key}' failed verification (malformed={parsed['malformed_lines']}, encryption_errors={parsed['encryption_errors']})."
            )

    for key, meta in (manifest.get("extras") or {}).items():
        fpath = _safe_backup_artifact_path(bdir, key, meta.get("file"))
        if _sha256_file(fpath) != meta.get("sha256"):
            raise BackupVerificationError(f"Checksum mismatch for extra '{key}'.")

    consistency = _check_cross_store_consistency(
        bdir / "gateway_state.db",
        bdir / "consumed_approvals.db",
        bdir / "applied_fixes.jsonl",
    )
    return {
        "valid": True,
        "backup_id": manifest.get("backup_id"),
        "timestamp": manifest.get("timestamp"),
        "verification_status": manifest.get("verification_status"),
        "consistency": consistency,
    }


def _atomic_replace_live_targets(
    staged_dir: Path,
    targets: Dict[str, Path],
    pre_cutover_dir: Path,
) -> None:
    """Prepare temp files, snapshot live state, swap via os.replace, and roll back on any error."""
    mapping = {
        "gateway_db": "gateway_state.db",
        "approvals_db": "consumed_approvals.db",
        "auth_db": "operator_auth.sqlite3",
        "applied_fixes": "applied_fixes.jsonl",
        "validations": "validations.jsonl",
        "memory_store": "memory.json",
    }
    pre_cutover_dir.mkdir(parents=True, exist_ok=True)
    _chmod_dir(pre_cutover_dir)

    for key, dst in targets.items():
        if dst.exists():
            shutil.copy2(dst, pre_cutover_dir / dst.name)
            _chmod_file(pre_cutover_dir / dst.name)
        for sidecar in (Path(f"{dst}-wal"), Path(f"{dst}-shm")):
            if sidecar.exists():
                shutil.copy2(sidecar, pre_cutover_dir / sidecar.name)
                _chmod_file(pre_cutover_dir / sidecar.name)

    prepared: List[Tuple[str, Path, Path]] = []
    replaced_keys: List[str] = []
    try:
        for key, staged_name in mapping.items():
            staged_file = staged_dir / staged_name
            if staged_file.exists() and key in targets:
                dst = targets[key]
                dst.parent.mkdir(parents=True, exist_ok=True)
                _chmod_dir(dst.parent)
                tmp_dst = dst.parent / f".{dst.name}.restore_tmp.{os.getpid()}"
                shutil.copy2(staged_file, tmp_dst)
                _chmod_file(tmp_dst)
                prepared.append((key, tmp_dst, dst))

        for key, tmp_dst, dst in prepared:
            for sidecar in (Path(f"{dst}-wal"), Path(f"{dst}-shm")):
                if sidecar.exists():
                    sidecar.unlink()
            os.replace(tmp_dst, dst)
            _chmod_file(dst)
            replaced_keys.append(key)
    except Exception as cutover_exc:
        for _, tmp_dst, _ in prepared:
            if tmp_dst.exists():
                try:
                    tmp_dst.unlink()
                except Exception:
                    pass
        # Roll back all targets from pre_cutover_dir
        try:
            for key in reversed(replaced_keys):
                dst = targets[key]
                for sidecar in (Path(f"{dst}-wal"), Path(f"{dst}-shm")):
                    if sidecar.exists():
                        sidecar.unlink()
                snap = pre_cutover_dir / dst.name
                if snap.exists():
                    shutil.copy2(snap, dst)
                    _chmod_file(dst)
                elif dst.exists():
                    dst.unlink()
                for suffix in ("-wal", "-shm"):
                    snap_sc = pre_cutover_dir / f"{dst.name}{suffix}"
                    if snap_sc.exists():
                        shutil.copy2(snap_sc, Path(f"{dst}{suffix}"))
                        _chmod_file(Path(f"{dst}{suffix}"))
        except Exception as rb_exc:
            raise BackupVerificationError(
                f"Cutover failed ({cutover_exc}) AND rollback failed ({rb_exc}). "
                f"Manual recovery required from '{pre_cutover_dir}' / '{staged_dir}'."
            ) from rb_exc
        raise BackupVerificationError(
            f"Cutover failed ({cutover_exc}); rolled back live targets from '{pre_cutover_dir}'."
        ) from cutover_exc


def restore_backup(
    backup_dir: Path | str,
    recovery_dir: Path | str,
    target_paths: Optional[Dict[str, Path]] = None,
    *,
    apply_cutover: bool = False,
    allow_incomplete: bool = False,
) -> Dict[str, Any]:
    """Verify backup, restore into recovery_dir first, and perform failure-safe cutover if requested."""
    bdir = Path(backup_dir)
    rdir = Path(recovery_dir)
    verification = verify_backup(bdir, allow_incomplete=allow_incomplete)
    manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))

    rdir.mkdir(parents=True, exist_ok=True)
    _chmod_dir(rdir)
    for key, meta in (manifest.get("databases") or {}).items():
        src = _safe_backup_artifact_path(bdir, key, meta.get("file"))
        dst = rdir / src.name
        shutil.copy2(src, dst)
        _chmod_file(dst)
        _inspect_sqlite_backup(dst, key)

    for key, meta in (manifest.get("ledgers") or {}).items():
        src = _safe_backup_artifact_path(bdir, key, meta.get("file"))
        dst = rdir / src.name
        shutil.copy2(src, dst)
        _chmod_file(dst)
        aad = "applied_fixes" if key == "applied_fixes" else "validations"
        parsed = _parse_and_verify_jsonl(dst, expected_aad=aad)
        if not allow_incomplete and (parsed["malformed_lines"] or parsed["encryption_errors"]):
            raise BackupVerificationError(
                f"Staged ledger '{key}' failed verification (malformed={parsed['malformed_lines']}, encryption_errors={parsed['encryption_errors']})."
            )

    for key, meta in (manifest.get("extras") or {}).items():
        src = _safe_backup_artifact_path(bdir, key, meta.get("file"))
        dst = rdir / src.name
        shutil.copy2(src, dst)
        _chmod_file(dst)

    staged_consistency = _check_cross_store_consistency(
        rdir / "gateway_state.db",
        rdir / "consumed_approvals.db",
        rdir / "applied_fixes.jsonl",
    )

    cutover_applied = False
    pre_cutover_dir: Optional[Path] = None
    if apply_cutover:
        targets = target_paths or resolve_persistent_paths()
        pre_cutover_dir = rdir / f"pre_cutover_live_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        _atomic_replace_live_targets(rdir, targets, pre_cutover_dir)
        cutover_applied = True

    return {
        "restored": True,
        "backup_id": verification["backup_id"],
        "recovery_dir": str(rdir),
        "consistency": staged_consistency,
        "cutover_applied": cutover_applied,
        "pre_cutover_snapshot": str(pre_cutover_dir) if pre_cutover_dir else None,
        "auto_remediation_executed": False,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AEGIS 2.0 Backup & Recovery CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bak = sub.add_parser("backup", help="Create a verified backup set")
    p_bak.add_argument("--dest", default="backups", help="Destination backup root directory")

    p_ver = sub.add_parser("verify", help="Verify an existing backup set")
    p_ver.add_argument("--backup-dir", required=True, help="Backup directory containing manifest.json")

    p_res = sub.add_parser("restore", help="Restore a verified backup into a staging directory (or cut over)")
    p_res.add_argument("--backup-dir", required=True, help="Backup directory containing manifest.json")
    p_res.add_argument("--recovery-dir", required=True, help="Clean recovery staging directory")
    p_res.add_argument("--apply-cutover", action="store_true", help="Explicitly replace live target files after staging")

    args = parser.parse_args(argv)
    if args.cmd == "backup":
        res = create_backup(Path(args.dest))
    elif args.cmd == "verify":
        res = verify_backup(Path(args.backup_dir))
    else:
        res = restore_backup(Path(args.backup_dir), Path(args.recovery_dir), apply_cutover=bool(args.apply_cutover))
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
