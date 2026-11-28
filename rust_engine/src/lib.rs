//! AEGIS Rust Processing Engine v0.1
//!
//! High-performance log parsing, normalization, deduplication, and evidence filtering.

pub mod deduplicator;
pub mod evidence_filter;
pub mod ledger_index;
pub mod log_parser;
pub mod normalizer;

#[cfg(feature = "python")]
mod python_bindings {
    use pyo3::exceptions::PyValueError;
    use pyo3::prelude::*;
    use pyo3::types::{PyDict, PyList};

    /// Maximum allowed byte length for string-based PyO3 inputs (32 MiB).
    /// File-based `analyze_log_file` streams via BufReader and is not subject to this cap.
    const MAX_PAYLOAD_BYTES: usize = 32 * 1024 * 1024;

    fn check_payload_size(input: &str, fn_name: &str) -> PyResult<()> {
        if input.len() > MAX_PAYLOAD_BYTES {
            return Err(PyValueError::new_err(format!(
                "{fn_name} payload size ({} bytes) exceeds maximum allowed ({MAX_PAYLOAD_BYTES} bytes)",
                input.len()
            )));
        }
        Ok(())
    }

    use crate::deduplicator::deduplicate_events as rs_deduplicate_events;
    use crate::evidence_filter::{
        analyze_log_file as rs_analyze_log_file, analyze_log_text as rs_analyze_log_text,
        filter_evidence as rs_filter_evidence, LogAnalysisResult,
    };
    use crate::ledger_index::{
        check_applied_fix_exists as rs_check_applied_fix_exists,
        clear_ledger_cache as rs_clear_ledger_cache,
        find_applied_fix_by_operation_json as rs_find_applied_fix_by_operation_json,
        find_validation_records_json as rs_find_validation_records_json, LedgerError,
    };
    use crate::log_parser::{parse_logs as rs_parse_logs, ParsedLogEvent};
    use crate::normalizer::normalize_events as rs_normalize_events;

    fn analysis_to_py<'py>(py: Python<'py>, res: LogAnalysisResult) -> PyResult<Bound<'py, PyDict>> {
        let dict = PyDict::new(py);
        let list = PyList::empty(py);
        for p in res.patterns {
            let item = PyDict::new(py);
            item.set_item("error", p.error)?;
            item.set_item("count", p.count)?;
            item.set_item("first_seen", p.first_seen)?;
            item.set_item("last_seen", p.last_seen)?;
            list.append(item)?;
        }
        dict.set_item("patterns", list)?;
        dict.set_item("top_error", res.top_error)?;
        dict.set_item("total_errors", res.total_errors)?;
        dict.set_item("success", res.success)?;
        dict.set_item("failure_reason", res.failure_reason)?;
        Ok(dict)
    }

    #[pyfunction]
    fn analyze_log_file<'py>(py: Python<'py>, log_path: &str) -> PyResult<Bound<'py, PyDict>> {
        let res = rs_analyze_log_file(log_path);
        analysis_to_py(py, res)
    }

    #[pyfunction]
    fn analyze_log_lines<'py>(py: Python<'py>, raw: &str) -> PyResult<Bound<'py, PyDict>> {
        check_payload_size(raw, "analyze_log_lines")?;
        let res = rs_analyze_log_text(raw);
        analysis_to_py(py, res)
    }

    #[pyfunction]
    fn parse_logs(raw: &str) -> PyResult<String> {
        check_payload_size(raw, "parse_logs")?;
        let res = rs_parse_logs(raw);
        serde_json::to_string(&res).map_err(|e| PyValueError::new_err(e.to_string()))
    }

    #[pyfunction]
    fn normalize_events(events_json: &str) -> PyResult<String> {
        check_payload_size(events_json, "normalize_events")?;
        let events: Vec<ParsedLogEvent> =
            serde_json::from_str(events_json).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let res = rs_normalize_events(&events);
        serde_json::to_string(&res).map_err(|e| PyValueError::new_err(e.to_string()))
    }

    #[pyfunction]
    fn deduplicate_events(events_json: &str) -> PyResult<String> {
        check_payload_size(events_json, "deduplicate_events")?;
        let events: Vec<ParsedLogEvent> =
            serde_json::from_str(events_json).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let res = rs_deduplicate_events(&events);
        serde_json::to_string(&res).map_err(|e| PyValueError::new_err(e.to_string()))
    }

    #[pyfunction]
    #[pyo3(signature = (events_json, min_severity="WARN"))]
    fn filter_evidence(events_json: &str, min_severity: &str) -> PyResult<String> {
        check_payload_size(events_json, "filter_evidence")?;
        let events: Vec<ParsedLogEvent> =
            serde_json::from_str(events_json).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let res = rs_filter_evidence(&events, min_severity);
        serde_json::to_string(&res).map_err(|e| PyValueError::new_err(e.to_string()))
    }

    fn map_ledger_err(err: LedgerError) -> PyErr {
        PyValueError::new_err(err.to_string())
    }

    #[pyfunction]
    fn find_validation_records(vpath: &str, incident_id: &str, proposal_id: &str) -> PyResult<String> {
        rs_find_validation_records_json(vpath, incident_id, proposal_id).map_err(map_ledger_err)
    }

    #[pyfunction]
    #[pyo3(signature = (fpath, proposal_id="", approval_id=""))]
    fn check_applied_fix_exists(
        fpath: &str,
        proposal_id: &str,
        approval_id: &str,
    ) -> PyResult<(bool, String)> {
        rs_check_applied_fix_exists(fpath, proposal_id, approval_id).map_err(map_ledger_err)
    }

    #[pyfunction]
    fn find_applied_fix_by_operation(fpath: &str, operation_id: &str) -> PyResult<Option<String>> {
        rs_find_applied_fix_by_operation_json(fpath, operation_id).map_err(map_ledger_err)
    }

    #[pyfunction]
    fn clear_ledger_cache() {
        rs_clear_ledger_cache();
    }

    #[pymodule]
    fn aegis_rust_engine(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add_function(wrap_pyfunction!(analyze_log_file, m)?)?;
        m.add_function(wrap_pyfunction!(analyze_log_lines, m)?)?;
        m.add_function(wrap_pyfunction!(parse_logs, m)?)?;
        m.add_function(wrap_pyfunction!(normalize_events, m)?)?;
        m.add_function(wrap_pyfunction!(deduplicate_events, m)?)?;
        m.add_function(wrap_pyfunction!(filter_evidence, m)?)?;
        m.add_function(wrap_pyfunction!(find_validation_records, m)?)?;
        m.add_function(wrap_pyfunction!(check_applied_fix_exists, m)?)?;
        m.add_function(wrap_pyfunction!(find_applied_fix_by_operation, m)?)?;
        m.add_function(wrap_pyfunction!(clear_ledger_cache, m)?)?;
        Ok(())
    }
}
