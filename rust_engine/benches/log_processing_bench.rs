use criterion::{black_box, criterion_group, criterion_main, Criterion};
use std::path::Path;

use aegis_rust_engine::evidence_filter::analyze_log_file;
use aegis_rust_engine::log_parser::parse_logs;

fn bench_stress_test_10k(c: &mut Criterion) {
    let stress_path = Path::new("../data/incidents/stress_test_10k/app.log");
    if stress_path.exists() {
        c.bench_function("analyze_log_file_stress_test_10k", |b| {
            b.iter(|| analyze_log_file(black_box(stress_path)))
        });

        let raw = std::fs::read_to_string(stress_path).expect("read stress_test_10k");
        c.bench_function("parse_logs_stress_test_10k", |b| {
            b.iter(|| parse_logs(black_box(&raw)))
        });
    }
}

criterion_group!(benches, bench_stress_test_10k);
criterion_main!(benches);
