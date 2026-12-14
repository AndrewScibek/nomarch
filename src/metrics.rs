use crate::Routes;
use actix_web::{get, web, HttpResponse};
use prometheus::{
    Encoder, Histogram, HistogramOpts, IntCounter, IntGauge, Opts, Registry, TextEncoder,
};

pub fn registry() -> prometheus::Result<Registry> {
    let registry = Registry::new();
    #[cfg(target_os = "linux")]
    registry.register(Box::new(
        prometheus::process_collector::ProcessCollector::for_self(),
    ))?;
    Ok(registry)
}

// Construct handles once for configured pipelines. Never create labels from
// incoming IDs, arbitrary request paths, unknown routes or metadata.
#[derive(Clone)]
pub struct PipelineMetrics {
    pub added: IntCounter,
    pub updated: IntCounter,
    pub completed: IntCounter,
    pub expired: IntCounter,
    pub incomplete: IntCounter,
    pub suppressed: IntCounter,
    pub tracked: IntGauge,
    pub queue_full: IntCounter,
    pub limit_rejected: IntCounter,
    pub unavailable: IntCounter,
    pub batch_time: Histogram,
    queued: IntGauge,
}

impl PipelineMetrics {
    pub fn new(registry: &Registry, pipeline: &str) -> prometheus::Result<Self> {
        let opts = |name: &str, help: &str| Opts::new(name, help).const_label("pipeline", pipeline);
        let counter = |name, help| -> prometheus::Result<IntCounter> {
            let metric = IntCounter::with_opts(opts(name, help))?;
            registry.register(Box::new(metric.clone()))?;
            Ok(metric)
        };
        let gauge = |name, help| -> prometheus::Result<IntGauge> {
            let metric = IntGauge::with_opts(opts(name, help))?;
            registry.register(Box::new(metric.clone()))?;
            Ok(metric)
        };
        let histogram = HistogramOpts::new(
            "nomarch_batch_processing_seconds",
            "Time processing accepted batches including report writes, excluding queue wait and expiry.",
        );
        let batch_time =
            Histogram::with_opts(histogram.const_label("pipeline", pipeline).buckets(vec![
                1e-6, 5e-6, 1e-5, 5e-5, 1e-4, 5e-4, 1e-3, 5e-3, 0.01, 0.05, 0.1, 0.5, 1.0,
            ]))?;
        registry.register(Box::new(batch_time.clone()))?;
        Ok(Self {
            added: counter(
                "nomarch_events_added_total",
                "New IDs admitted to the tracking window.",
            )?,
            updated: counter(
                "nomarch_events_updated_total",
                "Check-ins for IDs already tracked, including retries.",
            )?,
            completed: counter(
                "nomarch_events_completed_total",
                "IDs that reached all required services.",
            )?,
            expired: counter(
                "nomarch_events_expired_total",
                "IDs removed at expiry including completed IDs.",
            )?,
            incomplete: counter(
                "nomarch_events_incomplete_total",
                "Incomplete IDs reported at expiry.",
            )?,
            suppressed: counter(
                "nomarch_events_suppressed_total",
                "Incomplete IDs exempt from reporting during warmup.",
            )?,
            tracked: gauge(
                "nomarch_tracked_events",
                "IDs retained for tracking and deduplication.",
            )?,
            queued: gauge(
                "nomarch_queued_batches",
                "Batches waiting for the processor at scrape time.",
            )?,
            queue_full: counter(
                "nomarch_queue_full_total",
                "Batches rejected because the processor queue was full.",
            )?,
            limit_rejected: counter(
                "nomarch_limit_rejected_total",
                "Batches rejected by the tracked ID limit.",
            )?,
            unavailable: counter(
                "nomarch_unavailable_total",
                "Batches with an unavailable processor or lost admission reply.",
            )?,
            batch_time,
        })
    }
}

#[get("/metrics")]
async fn scrape(routes: web::Data<Routes>, registry: web::Data<Registry>) -> HttpResponse {
    for route in routes.values() {
        route.metrics.queued.set(route.sender.len() as i64);
    }
    let encoder = TextEncoder::new();
    let mut body = Vec::new();
    if encoder.encode(&registry.gather(), &mut body).is_err() {
        return HttpResponse::InternalServerError().finish();
    }
    HttpResponse::Ok()
        .content_type(encoder.format_type())
        .body(body)
}
