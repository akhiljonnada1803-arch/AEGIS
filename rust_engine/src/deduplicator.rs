//! Deterministic, order-preserving event deduplication.

use std::collections::HashSet;
use serde::{Deserialize, Serialize};
use crate::log_parser::ParsedLogEvent;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct DeduplicateResult {
    pub events: Vec<ParsedLogEvent>,
    pub duplicates_removed: usize,
}

/// Deduplicates events by (timestamp, severity, service, message) while preserving first-seen order.
pub fn deduplicate_events(events: &[ParsedLogEvent]) -> DeduplicateResult {
    let mut seen: HashSet<(&str, &str, &str, &str)> = HashSet::with_capacity(events.len());
    let mut out = Vec::with_capacity(events.len());
    let mut duplicates_removed = 0usize;

    for ev in events {
        let key = (
            ev.timestamp.as_str(),
            ev.severity.as_str(),
            ev.service.as_str(),
            ev.message.as_str(),
        );
        if seen.insert(key) {
            out.push(ev.clone());
        } else {
            duplicates_removed += 1;
        }
    }

    DeduplicateResult {
        events: out,
        duplicates_removed,
    }
}
