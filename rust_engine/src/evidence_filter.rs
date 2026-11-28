//! Evidence pattern filtering & aggregation with exact behavioral parity
//! to `agents/log_analyst.py:analyze_logs`.

use std::collections::HashMap;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;
use serde::{Deserialize, Serialize};

use crate::log_parser::{extract_utc_timestamp, ParsedLogEvent};

pub const DEFAULT_PATTERNS: [&str; 9] = [
    "connection pool exhausted",
    "NullPointerException",
    "OutOfMemoryError",
    "timeout connecting",
    "HikariPool",
    "Directory index forbidden by rule",
    "POSSIBLE BREAK-IN ATTEMPT",
    "Failed password for invalid user",
    "Invalid user",
];

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ErrorPatternSummary {
    pub error: String,
    pub count: usize,
    pub first_seen: String,
    pub last_seen: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct LogAnalysisResult {
    pub patterns: Vec<ErrorPatternSummary>,
    pub top_error: String,
    pub total_errors: usize,
    pub success: bool,
    pub failure_reason: String,
}

/// Zero-allocation ASCII case-insensitive substring check.
#[inline]
fn contains_ignore_ascii_case(haystack: &str, needle: &str) -> bool {
    let h = haystack.as_bytes();
    let n = needle.as_bytes();
    if n.is_empty() {
        return true;
    }
    if h.len() < n.len() {
        return false;
    }
    h.windows(n.len()).any(|w| w.eq_ignore_ascii_case(n))
}

struct PatternAccum {
    order: usize,
    count: usize,
    first_seen: Option<String>,
    last_seen: Option<String>,
}

struct LogAggregator {
    accum: HashMap<&'static str, PatternAccum>,
    next_order: usize,
}

impl LogAggregator {
    fn new() -> Self {
        Self {
            accum: HashMap::with_capacity(DEFAULT_PATTERNS.len()),
            next_order: 0,
        }
    }

    #[inline]
    fn process_line(&mut self, line: &str) {
        if !(line.contains("[ERROR]") || line.contains("[WARN]")) {
            return;
        }
        for &pattern in &DEFAULT_PATTERNS {
            if contains_ignore_ascii_case(line, pattern) {
                let ts = extract_utc_timestamp(line).unwrap_or("");
                let entry = self.accum.entry(pattern).or_insert_with(|| {
                    let ord = self.next_order;
                    self.next_order += 1;
                    PatternAccum {
                        order: ord,
                        count: 0,
                        first_seen: None,
                        last_seen: None,
                    }
                });
                entry.count += 1;
                match &entry.first_seen {
                    None => entry.first_seen = Some(ts.to_string()),
                    Some(cur) if ts < cur.as_str() => entry.first_seen = Some(ts.to_string()),
                    _ => {}
                }
                match &entry.last_seen {
                    None => entry.last_seen = Some(ts.to_string()),
                    Some(cur) if ts > cur.as_str() => entry.last_seen = Some(ts.to_string()),
                    _ => {}
                }
                break;
            }
        }
    }

    fn finish(self) -> LogAnalysisResult {
        let mut items: Vec<(&'static str, PatternAccum)> = self.accum.into_iter().collect();
        // Match Python's `sorted(error_counts.items(), key=lambda x: -x[1])` (stable sort by count desc)
        items.sort_by(|a, b| b.1.count.cmp(&a.1.count).then_with(|| a.1.order.cmp(&b.1.order)));

        let mut total_errors = 0usize;
        let patterns: Vec<ErrorPatternSummary> = items
            .into_iter()
            .map(|(err, acc)| {
                total_errors += acc.count;
                ErrorPatternSummary {
                    error: err.to_string(),
                    count: acc.count,
                    first_seen: acc.first_seen.unwrap_or_default(),
                    last_seen: acc.last_seen.unwrap_or_default(),
                }
            })
            .collect();

        let top_error = patterns.first().map(|p| p.error.clone()).unwrap_or_default();
        LogAnalysisResult {
            patterns,
            top_error,
            total_errors,
            success: true,
            failure_reason: String::new(),
        }
    }
}

/// Analyze a log file on disk with streaming buffered I/O.
pub fn analyze_log_file<P: AsRef<Path>>(path: P) -> LogAnalysisResult {
    let p = path.as_ref();
    let file = match File::open(p) {
        Ok(f) => f,
        Err(_) => {
            return LogAnalysisResult {
                patterns: Vec::new(),
                top_error: String::new(),
                total_errors: 0,
                success: false,
                failure_reason: format!("Log file not found: {}", p.display()),
            };
        }
    };

    let mut reader = BufReader::with_capacity(64 * 1024, file);
    let mut agg = LogAggregator::new();
    let mut line = String::with_capacity(256);

    loop {
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) => break,
            Ok(_) => agg.process_line(&line),
            Err(e) => {
                return LogAnalysisResult {
                    patterns: Vec::new(),
                    top_error: String::new(),
                    total_errors: 0,
                    success: false,
                    failure_reason: format!("Failed reading log file {}: {e}", p.display()),
                };
            }
        }
    }

    agg.finish()
}

/// Analyze in-memory log text.
pub fn analyze_log_text(raw: &str) -> LogAnalysisResult {
    let mut agg = LogAggregator::new();
    for line in raw.lines() {
        agg.process_line(line);
    }
    agg.finish()
}

/// Filter parsed events by minimum severity ("error", "warning", etc.) or pattern match.
pub fn filter_evidence(events: &[ParsedLogEvent], min_severity: &str) -> Vec<ParsedLogEvent> {
    let min_rank = severity_rank(min_severity);
    events
        .iter()
        .filter(|ev| severity_rank(&ev.severity) >= min_rank)
        .cloned()
        .collect()
}

fn severity_rank(sev: &str) -> u8 {
    match sev.trim().to_ascii_uppercase().as_str() {
        "CRITICAL" | "FATAL" | "P1" => 4,
        "ERROR" | "ERR" | "HIGH" | "P2" => 3,
        "WARN" | "WARNING" | "MEDIUM" | "P3" => 2,
        "INFO" | "LOW" | "P4" => 1,
        _ => 0,
    }
}
