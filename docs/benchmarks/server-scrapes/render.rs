#[cfg(target_os = "linux")]
#[test]
#[ignore]
fn compare_series() {
    use rustix::time::{clock_gettime, ClockId};
    use std::{fs::File, io::Write};

    // Compare identical in-memory metric values. This is a rendering cost
    // test, independent of HTTP, process statistics and pipeline tick timing.
    let mut rows = File::create(std::env::var_os("NOMARCH_RENDER_CSV").unwrap()).unwrap();
    writeln!(
        rows,
        "pipelines,pattern,round,iterations,registry_ns,reuse_ns"
    )
    .unwrap();
    fn now() -> i64 {
        let t = clock_gettime(ClockId::ThreadCPUTime);
        t.tv_sec * 1_000_000_000 + t.tv_nsec
    }
    // Mutations are synthetic and make no claim about admission or expiry.
    fn change(metrics: &[PipelineMetrics], tick: usize, pattern: &str) {
        let amount = match pattern {
            "quiet" => return,
            "rejected" => return metrics[tick % metrics.len()].limit_rejected.inc(),
            "one" => 1,
            "half" => metrics.len() / 2,
            "each" | "all" => metrics.len(),
            _ => unreachable!(),
        };
        for i in 0..amount {
            let sample = &metrics[(i + tick) % metrics.len()];
            sample.added.inc_by(80);
            sample.updated.inc_by(70);
            sample.completed.inc_by(60);
            sample.tracked.set((tick % 5 + 200) as i64);
            sample.expired.inc_by(70);
            sample.incomplete.inc_by(10);
            sample
                .batch_time
                .observe([0.000001, 0.000003, 0.0005, 0.03, 0.7, 1.25][tick % 6]);
            if pattern == "all" {
                sample.suppressed.inc();
                sample.queue_full.inc();
                sample.unavailable.inc();
                sample.limit_rejected.inc();
            }
        }
    }
    let encoder = TextEncoder::new();
    for (n, count) in [(2usize, 700), (32, 120), (128, 42)] {
        for state in ["quiet", "rejected", "one", "half", "each", "all"] {
            let mut exporter = Exporter::new().unwrap();
            let mut routes = HashMap::new();
            let mut inputs = Vec::new();
            for i in (0..n).rev() {
                let name = format!("test-worker-{i:03}");
                let pipeline = config(&name);
                let metrics = exporter.register(&pipeline).unwrap();
                routes.insert(name, Route::new(&pipeline, bounded(2).0, metrics.clone()));
                inputs.push(metrics);
            }
            let routes = Routes::new(routes);
            // Establish the steady state and check every metric against
            // the unmodified library encoder before collecting timings.
            for i in 0..24 {
                change(&inputs, i, state);
                assert_matches_registry(&exporter, &routes);
            }
            let full = || {
                for route in routes.pipelines.values() {
                    route.metrics.queued.set(route.sender.len() as i64);
                }
                let mut bytes = Vec::new();
                encoder
                    .encode(&exporter.registry.gather(), &mut bytes)
                    .unwrap();
                bytes
            };
            for round in 1..=8usize {
                let (mut standard, mut actual) = (0, 0);
                for i in 0..count {
                    let tick = i + round * count;
                    change(&inputs, tick, state);
                    let start = now();
                    // Alternate first place on every pair. Compare bytes only
                    // after both thread-clock samples have been taken.
                    let (a, b) = if tick % 2 == 0 {
                        let reference = full();
                        let mid = now();
                        let output = exporter.pipeline_bytes(&routes, &encoder).unwrap();
                        let end = now();
                        standard += mid - start;
                        actual += end - mid;
                        (reference, output)
                    } else {
                        let output = exporter.pipeline_bytes(&routes, &encoder).unwrap();
                        let mid = now();
                        let reference = full();
                        let end = now();
                        standard += end - mid;
                        actual += mid - start;
                        (reference, output)
                    };
                    assert!(a == b, "changed: n={} tick={} state={}", n, tick, state);
                }
                writeln!(rows, "{n},{state},{round},{count},{standard},{actual}").unwrap();
            }
        }
    }
}
