use super::*;
use crate::{pipeline::Pipeline, processor::EventBatch, Route};
use crossbeam_channel::{bounded, Receiver};
use serde_json::json;
use std::collections::HashMap;

fn config(name: &str) -> Pipeline {
    serde_json::from_value(json!({
        "name": name, "max_seconds_to_reach_end": 10, "max_tracked_events": 20,
        "log_completions": false,
        "services": [{"name":"start", "children":[], "required":true}]
    }))
    .unwrap()
}

fn fixture() -> (Exporter, Routes, PipelineMetrics, Receiver<EventBatch>) {
    let mut exporter = Exporter::new().unwrap();
    let pipeline = config("quotes \"\\\n,λ");
    let metrics = exporter.register(&pipeline).unwrap();
    let (tx, rx) = bounded(2);
    let route = Route::new(&pipeline, tx, metrics.clone());
    exporter.register(&config("another")).unwrap();
    let routes = Routes::new(HashMap::from([(pipeline.name, route)]));
    (exporter, routes, metrics, rx)
}

fn assert_matches_registry(exporter: &Exporter, routes: &Routes) -> Vec<u8> {
    let encoder = TextEncoder::new();
    let current = exporter.pipeline_bytes(routes, &encoder).unwrap();
    let mut full = Vec::new();
    encoder
        .encode(&exporter.registry.gather(), &mut full)
        .unwrap();
    assert_eq!(
        String::from_utf8_lossy(&current),
        String::from_utf8_lossy(&full)
    );
    assert_eq!(exporter.pipeline_bytes(routes, &encoder).unwrap(), current);
    current
}

#[test]
fn each_mutable_field_invalidates_the_previous_output() {
    let (exporter, routes, metrics, _) = fixture();
    let mut previous = assert_matches_registry(&exporter, &routes);
    let mut check_change = || {
        let current = assert_matches_registry(&exporter, &routes);
        assert_ne!(current, previous);
        previous = current;
    };
    for counter in [
        &metrics.added,
        &metrics.updated,
        &metrics.completed,
        &metrics.expired,
        &metrics.incomplete,
        &metrics.suppressed,
        &metrics.queue_full,
        &metrics.limit_rejected,
        &metrics.unavailable,
    ] {
        counter.inc();
        check_change();
    }
    for tracked in [13, 0, 13] {
        metrics.tracked.set(tracked);
        check_change();
    }
    for seconds in [0., 0.000002, 0.1, 1., 8.] {
        metrics.batch_time.observe(seconds);
        check_change();
    }
    let batch_time = metrics.batch_time.local();
    batch_time.observe(0.0025);
    batch_time.observe(0.25);
    batch_time.flush();
    check_change();
}

#[test]
fn queue_depth_follows_the_channel_even_without_published_counters() {
    let (exporter, routes, metrics, rx) = fixture();
    let empty = assert_matches_registry(&exporter, &routes);
    let route = routes.pipelines.values().next().unwrap();
    route
        .sender
        .try_send(EventBatch {
            admission: None,
            service_mask: 1,
            events: vec![],
            meta: None,
        })
        .unwrap();
    let queued = assert_matches_registry(&exporter, &routes);
    assert_eq!(metrics.queued.get(), 1);
    assert_ne!(empty, queued);
    rx.try_recv().unwrap();
    assert_eq!(assert_matches_registry(&exporter, &routes), empty);
    assert_eq!(metrics.queued.get(), 0);
}

#[test]
fn exact_scalar_format_for_large_and_signed_values() {
    let (exporter, routes, metrics, _) = fixture();
    assert_matches_registry(&exporter, &routes);
    for value in [1_u64, 10, 1 << 53, (1 << 53) + 1, (1 << 53) + 2, u64::MAX] {
        metrics.added.inc_by(value - metrics.added.get());
        metrics.tracked.set(value as i64);
        assert_matches_registry(&exporter, &routes);
    }
    metrics.tracked.set(i64::MIN);
    assert_matches_registry(&exporter, &routes);
}

#[test]
fn adding_pipelines_keeps_one_header_and_all_settings_per_family() {
    let mut exporter = Exporter::new().unwrap();
    let routes = Routes::new(HashMap::new());
    for name in ["middle", "last", "zulu", "alpha"] {
        let metrics = exporter.register(&config(name)).unwrap();
        metrics.added.inc();
        let body = assert_matches_registry(&exporter, &routes);
        let text = std::str::from_utf8(&body).unwrap();
        assert_eq!(
            text.matches("# HELP nomarch_events_added_total ").count(),
            1
        );
        assert!(text.contains(&format!(
            r#"nomarch_tracking_window_seconds{{pipeline="{name}"}} 10"#
        )));
    }
}

#[test]
fn large_responses_limit_the_total_cached_bytes() {
    let mut exporter = Exporter::new().unwrap();
    let metrics = exporter.register(&config(&"x".repeat(40_000))).unwrap();
    let routes = Routes::new(HashMap::new());
    let bytes = assert_matches_registry(&exporter, &routes);
    assert!(bytes.len() > cache::MAX_CACHED_BYTES);
    let retained = exporter.cache.lock().unwrap().retained();
    assert!(retained <= cache::MAX_CACHED_BYTES);
    metrics.added.inc();
    assert_ne!(assert_matches_registry(&exporter, &routes), bytes);
}
