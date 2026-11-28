//! Optional event normalization preserving original timestamps, timezones, and severity semantics.

use serde::{Deserialize, Serialize};
use crate::log_parser::ParsedLogEvent;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct NormalizedEvent {
    pub line_number: usize,
    pub timestamp: String,
    pub severity: String,
    pub raw_severity: String,
    pub service: String,
    pub message: String,
    pub format: String,
}

/// Normalizes severity classification while preserving original timestamp/timezone strings verbatim.
pub fn normalize_severity(raw: &str) -> &'static str {
    match raw.trim().to_ascii_uppercase().as_str() {
        "CRITICAL" | "FATAL" | "P1" | "SEV-1" | "SEV1" => "critical",
        "ERROR" | "ERR" | "HIGH" | "P2" | "SEV-2" | "SEV2" => "error",
        "WARN" | "WARNING" | "MEDIUM" | "DEGRADED" | "P3" => "warning",
        "INFO" | "NOTICE" | "LOW" | "P4" => "info",
        "DEBUG" | "TRACE" => "debug",
        _ => "unknown",
    }
}

pub fn normalize_events(events: &[ParsedLogEvent]) -> Vec<NormalizedEvent> {
    events
        .iter()
        .map(|ev| NormalizedEvent {
            line_number: ev.line_number,
            timestamp: ev.timestamp.clone(),
            severity: normalize_severity(&ev.severity).to_string(),
            raw_severity: ev.severity.clone(),
            service: ev.service.trim().to_string(),
            message: ev.message.trim().to_string(),
            format: ev.format.clone(),
        })
        .collect()
}
