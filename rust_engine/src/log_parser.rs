//! Structured log parser for JSONL and AEGIS text logs.
//! Never silently drops malformed records — reports them explicitly.

use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ParsedLogEvent {
    pub line_number: usize,
    pub timestamp: String,
    pub severity: String,
    pub service: String,
    pub message: String,
    pub format: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub raw_fields: Option<Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MalformedLogRecord {
    pub line_number: usize,
    pub raw: String,
    pub error: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ParseLogsResult {
    pub records: Vec<ParsedLogEvent>,
    pub malformed: Vec<MalformedLogRecord>,
    pub total_lines: usize,
}

/// Extract an ISO-8601 UTC timestamp `YYYY-MM-DDTHH:MM:SSZ` from a text log line.
pub fn extract_utc_timestamp(line: &str) -> Option<&str> {
    let bytes = line.as_bytes();
    if bytes.len() < 20 {
        return None;
    }
    for i in 0..=bytes.len() - 20 {
        let w = &bytes[i..i + 20];
        if w[4] == b'-'
            && w[7] == b'-'
            && w[10] == b'T'
            && w[13] == b':'
            && w[16] == b':'
            && w[19] == b'Z'
            && w[0..4].iter().all(|b| b.is_ascii_digit())
            && w[5..7].iter().all(|b| b.is_ascii_digit())
            && w[8..10].iter().all(|b| b.is_ascii_digit())
            && w[11..13].iter().all(|b| b.is_ascii_digit())
            && w[14..16].iter().all(|b| b.is_ascii_digit())
            && w[17..19].iter().all(|b| b.is_ascii_digit())
        {
            return std::str::from_utf8(w).ok();
        }
    }
    None
}

fn parse_text_line(line_number: usize, line: &str) -> Result<ParsedLogEvent, MalformedLogRecord> {
    let trimmed = line.trim();
    let ts = extract_utc_timestamp(trimmed).unwrap_or("").to_string();

    // Extract bracketed severity like [ERROR], [WARN], [INFO]
    let mut severity = String::new();
    if let Some(start) = trimmed.find('[') {
        if let Some(rel_end) = trimmed[start + 1..].find(']') {
            let candidate = trimmed[start + 1..start + 1 + rel_end].trim();
            if !candidate.is_empty() && candidate.len() <= 16 {
                severity = candidate.to_string();
            }
        }
    }

    if ts.is_empty() && severity.is_empty() {
        return Err(MalformedLogRecord {
            line_number,
            raw: trimmed.to_string(),
            error: "Unrecognized log format: missing timestamp and severity".to_string(),
        });
    }

    // Attempt to extract service token (either `[service]` or `service:`)
    let mut service = String::new();
    let mut message = trimmed.to_string();
    if let Some(sev_end) = trimmed.find(']') {
        let after_sev = trimmed[sev_end + 1..].trim_start();
        if let Some(after_bracket) = after_sev.strip_prefix('[') {
            if let Some(svc_end) = after_bracket.find(']') {
                service = after_bracket[..svc_end].trim().to_string();
                message = after_bracket[svc_end + 1..].trim().to_string();
            }
        } else if let Some(colon) = after_sev.find(':') {
            let cand = after_sev[..colon].trim();
            if !cand.is_empty() && !cand.contains(' ') {
                service = cand.to_string();
                message = after_sev[colon + 1..].trim().to_string();
            }
        }
    }

    Ok(ParsedLogEvent {
        line_number,
        timestamp: ts,
        severity,
        service,
        message,
        format: "text".to_string(),
        raw_fields: None,
    })
}

/// Parses mixed JSONL and AEGIS text log lines into structured records,
/// explicitly surfacing malformed lines rather than dropping them silently.
pub fn parse_logs(raw: &str) -> ParseLogsResult {
    let mut records = Vec::new();
    let mut malformed = Vec::new();
    let mut total_lines = 0usize;

    for (idx, line) in raw.lines().enumerate() {
        let line_number = idx + 1;
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        total_lines += 1;

        if trimmed.starts_with('{') {
            match serde_json::from_str::<Value>(trimmed) {
                Ok(Value::Object(map)) => {
                    let timestamp = map
                        .get("timestamp")
                        .or_else(|| map.get("ts"))
                        .or_else(|| map.get("time"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    let severity = map
                        .get("severity")
                        .or_else(|| map.get("level"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("INFO")
                        .to_string();
                    let service = map
                        .get("service")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    let message = map
                        .get("message")
                        .or_else(|| map.get("msg"))
                        .or_else(|| map.get("error"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    records.push(ParsedLogEvent {
                        line_number,
                        timestamp,
                        severity,
                        service,
                        message,
                        format: "jsonl".to_string(),
                        raw_fields: Some(Value::Object(map)),
                    });
                }
                Ok(_) => malformed.push(MalformedLogRecord {
                    line_number,
                    raw: trimmed.to_string(),
                    error: "JSON value is not an object".to_string(),
                }),
                Err(e) => malformed.push(MalformedLogRecord {
                    line_number,
                    raw: trimmed.to_string(),
                    error: format!("Invalid JSON: {e}"),
                }),
            }
        } else {
            match parse_text_line(line_number, trimmed) {
                Ok(ev) => records.push(ev),
                Err(err) => malformed.push(err),
            }
        }
    }

    ParseLogsResult {
        records,
        malformed,
        total_lines,
    }
}
