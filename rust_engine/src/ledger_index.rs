//! Read-only JSONL ledger indexing and streaming lookup for AEGIS v0.2.
//!
//! Design:
//! - Byte-offset index: stores `(byte_offset, byte_len)` per key instead of full JSON ASTs,
//!   minimizing RSS and cold/rebuild latency on 100k+ record ledgers.
//! - Multi-factor freshness validation: `(len, modified_ns, file_identity, full_content_hash)`
//!   guarantees detection of middle-record tampering even when size and mtime are restored.
//! - Read-only: never writes, modifies, or deletes ledger files.
//! - Rejects AES-256-GCM encrypted envelopes with `LedgerError::EncryptedEnvelope`
//!   so Python falls back to `EncryptionManager` / `read_jsonl_records()`.

use serde_json::Value;
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::UNIX_EPOCH;

const MAX_CACHED_FILES: usize = 16;
const MAX_INDEX_FILE_BYTES: u64 = 128 * 1024 * 1024; // 128 MiB
const IO_BUF_BYTES: usize = 64 * 1024;

#[derive(Debug)]
pub enum LedgerError {
    Io(String),
    Parse(String),
    EncryptedEnvelope,
}

impl std::fmt::Display for LedgerError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            LedgerError::Io(msg) => write!(f, "Ledger IO error: {msg}"),
            LedgerError::Parse(msg) => write!(f, "Ledger JSON parse error: {msg}"),
            LedgerError::EncryptedEnvelope => {
                write!(f, "Encrypted AES-256-GCM envelope detected; Python decryption required")
            }
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct FileFingerprint {
    len: u64,
    modified_ns: u128,
    identity: Option<(u64, u64)>,
    content_hash: u64,
}

#[derive(Debug, Clone)]
struct LedgerIndex {
    fingerprint: FileFingerprint,
    /// validations.jsonl: (incident_id, proposal_id_or_action_id) -> Vec<(byte_offset, byte_len)>
    validations_by_key: HashMap<(String, String), Vec<(u64, u64)>>,
    /// applied_fixes.jsonl: proposal_id -> earliest line index
    fixes_by_proposal: HashMap<String, usize>,
    /// applied_fixes.jsonl: approval_id -> earliest line index
    fixes_by_approval: HashMap<String, usize>,
    /// applied_fixes.jsonl: operation_id -> (byte_offset, byte_len) of first matching record
    fixes_by_operation: HashMap<String, (u64, u64)>,
}

static LEDGER_CACHE: OnceLock<Mutex<HashMap<PathBuf, Arc<LedgerIndex>>>> = OnceLock::new();

fn cache() -> &'static Mutex<HashMap<PathBuf, Arc<LedgerIndex>>> {
    LEDGER_CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

#[inline]
fn hash_bytes_step(mut hash: u64, data: &[u8]) -> u64 {
    const K: u64 = 0x517c_c1b7_2722_0a95;
    let (chunks, remainder) = data.as_chunks::<8>();
    for chunk in chunks {
        let word = u64::from_le_bytes(*chunk);
        hash = (hash.rotate_left(5) ^ word).wrapping_mul(K);
    }
    for &b in remainder {
        hash = (hash.rotate_left(5) ^ u64::from(b)).wrapping_mul(K);
    }
    hash
}

fn compute_content_hash(file: &mut File) -> Result<u64, LedgerError> {
    file.seek(SeekFrom::Start(0))
        .map_err(|e| LedgerError::Io(e.to_string()))?;
    let mut buf = [0u8; IO_BUF_BYTES];
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    loop {
        let n = file.read(&mut buf).map_err(|e| LedgerError::Io(e.to_string()))?;
        if n == 0 {
            break;
        }
        hash = hash_bytes_step(hash, &buf[..n]);
    }
    file.seek(SeekFrom::Start(0))
        .map_err(|e| LedgerError::Io(e.to_string()))?;
    Ok(hash)
}

#[cfg(unix)]
fn extract_identity(meta: &fs::Metadata) -> Option<(u64, u64)> {
    use std::os::unix::fs::MetadataExt;
    Some((meta.dev(), meta.ino()))
}

#[cfg(windows)]
fn extract_identity(meta: &fs::Metadata) -> Option<(u64, u64)> {
    use std::os::windows::fs::MetadataExt;
    Some((meta.creation_time(), meta.file_attributes() as u64))
}

#[cfg(not(any(unix, windows)))]
fn extract_identity(_meta: &fs::Metadata) -> Option<(u64, u64)> {
    None
}

fn compute_fingerprint(file: &mut File, meta: &fs::Metadata) -> Option<FileFingerprint> {
    let modified = meta.modified().ok()?;
    let duration = modified.duration_since(UNIX_EPOCH).ok()?;
    let modified_ns = duration.as_nanos();
    let len = meta.len();
    let identity = extract_identity(meta);
    let content_hash = compute_content_hash(file).ok()?;
    Some(FileFingerprint {
        len,
        modified_ns,
        identity,
        content_hash,
    })
}

fn is_encrypted_envelope(obj: &serde_json::Map<String, Value>) -> bool {
    obj.get("alg").and_then(Value::as_str) == Some("AES-256-GCM")
        && obj.contains_key("ciphertext")
        && obj.contains_key("nonce")
        && obj.contains_key("wrapped_dek")
}

fn trimmed_str(obj: &serde_json::Map<String, Value>, key: &str) -> String {
    obj.get(key)
        .and_then(Value::as_str)
        .map(str::trim)
        .unwrap_or("")
        .to_string()
}

fn trim_ascii_ws(bytes: &[u8]) -> (usize, usize) {
    let mut start = 0;
    let mut end = bytes.len();
    while start < end && bytes[start].is_ascii_whitespace() {
        start += 1;
    }
    while end > start && bytes[end - 1].is_ascii_whitespace() {
        end -= 1;
    }
    (start, end)
}

fn build_index_from_reader<R: BufRead>(
    mut reader: R,
    fingerprint: FileFingerprint,
) -> Result<LedgerIndex, LedgerError> {
    let mut validations_by_key: HashMap<(String, String), Vec<(u64, u64)>> = HashMap::new();
    let mut fixes_by_proposal: HashMap<String, usize> = HashMap::new();
    let mut fixes_by_approval: HashMap<String, usize> = HashMap::new();
    let mut fixes_by_operation: HashMap<String, (u64, u64)> = HashMap::new();

    let mut line_buf: Vec<u8> = Vec::with_capacity(512);
    let mut file_offset: u64 = 0;
    let mut line_idx: usize = 0;

    loop {
        line_buf.clear();
        let bytes_read = reader
            .read_until(b'\n', &mut line_buf)
            .map_err(|e| LedgerError::Io(e.to_string()))?;
        if bytes_read == 0 {
            break;
        }
        let current_line_offset = file_offset;
        file_offset += bytes_read as u64;

        let (s, e) = trim_ascii_ws(&line_buf);
        if s == e {
            line_idx += 1;
            continue;
        }
        let trimmed = &line_buf[s..e];
        let val: Value =
            serde_json::from_slice(trimmed).map_err(|err| LedgerError::Parse(err.to_string()))?;
        let Some(obj) = val.as_object() else {
            line_idx += 1;
            continue;
        };
        if is_encrypted_envelope(obj) {
            return Err(LedgerError::EncryptedEnvelope);
        }

        let span = (current_line_offset + s as u64, (e - s) as u64);

        let inc = trimmed_str(obj, "incident_id");
        let prop = {
            let p = trimmed_str(obj, "proposal_id");
            if p.is_empty() {
                trimmed_str(obj, "action_id")
            } else {
                p
            }
        };
        if !inc.is_empty() || !prop.is_empty() {
            validations_by_key.entry((inc, prop)).or_default().push(span);
        }

        if let Some(p) = obj.get("proposal_id").and_then(Value::as_str) {
            if !p.is_empty() {
                fixes_by_proposal.entry(p.to_string()).or_insert(line_idx);
            }
        }
        if let Some(a) = obj.get("approval_id").and_then(Value::as_str) {
            if !a.is_empty() {
                fixes_by_approval.entry(a.to_string()).or_insert(line_idx);
            }
        }
        if let Some(op) = obj.get("operation_id").and_then(Value::as_str) {
            if !op.is_empty() {
                fixes_by_operation.entry(op.to_string()).or_insert(span);
            }
        }

        line_idx += 1;
    }

    Ok(LedgerIndex {
        fingerprint,
        validations_by_key,
        fixes_by_proposal,
        fixes_by_approval,
        fixes_by_operation,
    })
}

fn canonical_key(path: &Path) -> PathBuf {
    fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf())
}

fn evict_cache(key: &Path) {
    if let Ok(mut guard) = cache().lock() {
        guard.remove(key);
    }
}

fn get_or_build_index(path_str: &str) -> Result<Option<(Arc<LedgerIndex>, File)>, LedgerError> {
    let path = Path::new(path_str);
    if !path.exists() {
        evict_cache(&canonical_key(path));
        return Ok(None);
    }

    let key = canonical_key(path);
    let mut file = File::open(path).map_err(|e| LedgerError::Io(e.to_string()))?;
    let meta = file.metadata().map_err(|e| LedgerError::Io(e.to_string()))?;

    let fp_opt = if meta.len() <= MAX_INDEX_FILE_BYTES {
        compute_fingerprint(&mut file, &meta)
    } else {
        None
    };

    if let Some(ref fp) = fp_opt {
        if let Ok(guard) = cache().lock() {
            if let Some(existing) = guard.get(&key) {
                if &existing.fingerprint == fp {
                    return Ok(Some((Arc::clone(existing), file)));
                }
            }
        }
    } else {
        evict_cache(&key);
    }

    let dummy_fp = FileFingerprint {
        len: 0,
        modified_ns: 0,
        identity: None,
        content_hash: 0,
    };
    file.seek(SeekFrom::Start(0))
        .map_err(|e| LedgerError::Io(e.to_string()))?;
    let reader = BufReader::with_capacity(IO_BUF_BYTES, &file);
    let built = match build_index_from_reader(reader, fp_opt.clone().unwrap_or(dummy_fp)) {
        Ok(idx) => Arc::new(idx),
        Err(e) => {
            evict_cache(&key);
            return Err(e);
        }
    };

    if let Some(ref fp_before) = fp_opt {
        let mut verify_file = File::open(path).map_err(|e| LedgerError::Io(e.to_string()))?;
        let verify_meta = verify_file
            .metadata()
            .map_err(|e| LedgerError::Io(e.to_string()))?;
        let fp_after = compute_fingerprint(&mut verify_file, &verify_meta);
        if fp_after.as_ref() == Some(fp_before) {
            if let Ok(mut guard) = cache().lock() {
                if guard.len() >= MAX_CACHED_FILES && !guard.contains_key(&key) {
                    guard.clear();
                }
                guard.insert(key, Arc::clone(&built));
            }
        } else {
            evict_cache(&key);
            let reread = File::open(path).map_err(|e| LedgerError::Io(e.to_string()))?;
            let reread_idx =
                build_index_from_reader(BufReader::with_capacity(IO_BUF_BYTES, reread), built.fingerprint.clone())?;
            let out_file = File::open(path).map_err(|e| LedgerError::Io(e.to_string()))?;
            return Ok(Some((Arc::new(reread_idx), out_file)));
        }
    }

    Ok(Some((built, file)))
}

fn read_span_json_str(file: &mut File, offset: u64, len: u64) -> Result<String, LedgerError> {
    let byte_len = usize::try_from(len).map_err(|e| LedgerError::Io(e.to_string()))?;
    let mut buf = vec![0u8; byte_len];
    file.seek(SeekFrom::Start(offset))
        .map_err(|e| LedgerError::Io(e.to_string()))?;
    file.read_exact(&mut buf)
        .map_err(|e| LedgerError::Io(e.to_string()))?;
    String::from_utf8(buf).map_err(|e| LedgerError::Parse(e.to_string()))
}

pub fn clear_ledger_cache() {
    if let Ok(mut guard) = cache().lock() {
        guard.clear();
    }
}

/// Find all validation records matching `(incident_id.trim(), proposal_id.trim())` in file order,
/// returning a JSON array string directly from byte-offset spans.
pub fn find_validation_records_json(
    vpath: &str,
    incident_id: &str,
    proposal_id: &str,
) -> Result<String, LedgerError> {
    let Some((idx, mut file)) = get_or_build_index(vpath)? else {
        return Ok("[]".to_string());
    };
    let key = (incident_id.trim().to_string(), proposal_id.trim().to_string());
    let Some(spans) = idx.validations_by_key.get(&key) else {
        return Ok("[]".to_string());
    };
    if spans.is_empty() {
        return Ok("[]".to_string());
    }
    let mut out = String::from("[");
    for (i, &(offset, len)) in spans.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push_str(&read_span_json_str(&mut file, offset, len)?);
    }
    out.push(']');
    Ok(out)
}

pub fn check_applied_fix_exists(
    fpath: &str,
    proposal_id: &str,
    approval_id: &str,
) -> Result<(bool, String), LedgerError> {
    let Some((idx, _file)) = get_or_build_index(fpath)? else {
        return Ok((false, String::new()));
    };
    let appr_line = if !approval_id.is_empty() {
        idx.fixes_by_approval.get(approval_id).copied()
    } else {
        None
    };
    let prop_line = if !proposal_id.is_empty() {
        idx.fixes_by_proposal.get(proposal_id).copied()
    } else {
        None
    };

    match (appr_line, prop_line) {
        (Some(a), Some(p)) => {
            if a <= p {
                Ok((true, "approval_id".to_string()))
            } else {
                Ok((true, "proposal_id".to_string()))
            }
        }
        (Some(_), None) => Ok((true, "approval_id".to_string())),
        (None, Some(_)) => Ok((true, "proposal_id".to_string())),
        (None, None) => Ok((false, String::new())),
    }
}

pub fn find_applied_fix_by_operation_json(
    fpath: &str,
    operation_id: &str,
) -> Result<Option<String>, LedgerError> {
    let Some((idx, mut file)) = get_or_build_index(fpath)? else {
        return Ok(None);
    };
    let Some(&(offset, len)) = idx.fixes_by_operation.get(operation_id.trim()) else {
        return Ok(None);
    };
    Ok(Some(read_span_json_str(&mut file, offset, len)?))
}
