use aegis_rust_engine::deduplicator::deduplicate_events;
use aegis_rust_engine::evidence_filter::{analyze_log_file, analyze_log_text, filter_evidence};
use aegis_rust_engine::log_parser::parse_logs;
use aegis_rust_engine::normalizer::normalize_events;

#[test]
fn test_malformed_json_and_mixed_logs_not_silently_dropped() {
    let raw = r#"
{"timestamp":"2026-11-20T08:50:01Z","severity":"ERROR","service":"checkout-api","message":"NullPointerException in cart"}
{bad json line
42
2026-11-20T08:50:02Z [WARN] registration-api: HikariPool-1 - Connection is not available
unrecognized line without timestamp or level
"#;
    let parsed = parse_logs(raw);
    assert_eq!(parsed.records.len(), 2);
    assert_eq!(parsed.malformed.len(), 3);
    assert_eq!(parsed.malformed[0].line_number, 3);
    assert!(parsed.malformed[0].error.contains("Invalid JSON"));
    assert_eq!(parsed.malformed[1].line_number, 4);
    assert_eq!(parsed.malformed[2].line_number, 6);
}

#[test]
fn test_normalization_preserves_timestamps_and_timezones() {
    let raw = r#"{"timestamp":"2026-11-20T08:50:01+05:30","severity":"P1","service":"apache-service","message":"Directory index forbidden by rule"}"#;
    let parsed = parse_logs(raw);
    let norm = normalize_events(&parsed.records);
    assert_eq!(norm.len(), 1);
    assert_eq!(norm[0].timestamp, "2026-11-20T08:50:01+05:30");
    assert_eq!(norm[0].severity, "critical");
    assert_eq!(norm[0].raw_severity, "P1");
}

#[test]
fn test_deduplicator_preserves_order_and_counts_duplicates() {
    let raw = "\
2026-11-20T08:50:01Z [ERROR] svc: boom\n\
2026-11-20T08:50:02Z [WARN] svc: warn1\n\
2026-11-20T08:50:01Z [ERROR] svc: boom\n";
    let parsed = parse_logs(raw);
    let dedup = deduplicate_events(&parsed.records);
    assert_eq!(dedup.events.len(), 2);
    assert_eq!(dedup.duplicates_removed, 1);
    assert_eq!(dedup.events[0].severity, "ERROR");
    assert_eq!(dedup.events[1].severity, "WARN");
}

#[test]
fn test_evidence_filter_matches_python_pattern_order_and_timestamps() {
    let raw = "\
2026-11-20T08:50:01Z [INFO] svc: connection pool exhausted ignored because INFO\n\
2026-11-20T08:50:05Z [ERROR] svc: connection pool exhausted\n\
2026-11-20T08:50:02Z [WARN] svc: CONNECTION POOL EXHAUSTED early\n\
2026-11-20T08:50:09Z [ERROR] svc: NullPointerException happened\n";
    let res = analyze_log_text(raw);
    assert!(res.success);
    assert_eq!(res.top_error, "connection pool exhausted");
    assert_eq!(res.total_errors, 3);
    assert_eq!(res.patterns.len(), 2);
    assert_eq!(res.patterns[0].count, 2);
    assert_eq!(res.patterns[0].first_seen, "2026-11-20T08:50:02Z");
    assert_eq!(res.patterns[0].last_seen, "2026-11-20T08:50:05Z");
}

#[test]
fn test_missing_file_returns_failure() {
    let res = analyze_log_file("nonexistent/path/app.log");
    assert!(!res.success);
    assert!(res.failure_reason.contains("Log file not found"));
}

#[test]
fn test_filter_evidence_by_severity() {
    let raw = "\
2026-11-20T08:50:01Z [INFO] svc: ok\n\
2026-11-20T08:50:02Z [WARN] svc: slow\n\
2026-11-20T08:50:03Z [ERROR] svc: fail\n";
    let parsed = parse_logs(raw);
    let filtered = filter_evidence(&parsed.records, "WARN");
    assert_eq!(filtered.len(), 2);
}
