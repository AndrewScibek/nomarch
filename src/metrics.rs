use crate::Routes;
use actix_web::{get, web, HttpResponse};
use prometheus::core::Collector;
use prometheus::{
    Encoder, Gauge, Histogram, HistogramOpts, IntCounter, IntGauge, Opts, Registry, TextEncoder,
};
use std::sync::{Arc, Mutex};

mod cache;
use cache::{Cache, Input};

pub struct Exporter {
    cache: Mutex<Cache>,
    #[cfg(target_os = "linux")]
    process: Registry,
    registry: Registry,
}

impl Exporter {
    pub fn new() -> prometheus::Result<Self> {
        #[cfg(target_os = "linux")]
        let process = Registry::new();
        #[cfg(target_os = "linux")]
        process.register(Box::new(
            prometheus::process_collector::ProcessCollector::for_self(),
        ))?;
        Ok(Self {
            cache: Mutex::default(),
            #[cfg(target_os = "linux")]
            process,
            registry: Registry::new(),
        })
    }

    fn add<M: Collector + Clone + 'static>(
        &self,
        pipeline: &Arc<str>,
        metric: &M,
        input: fn(M) -> Input,
    ) -> prometheus::Result<()> {
        // Keep the registry's duplicate and descriptor checks at startup.
        self.registry.register(Box::new(metric.clone()))?;
        self.cache
            .lock()
            .unwrap()
            .insert(pipeline.clone(), input(metric.clone()));
        Ok(())
    }

    fn pipeline_bytes(
        &self,
        routes: &Routes,
        encoder: &TextEncoder,
    ) -> prometheus::Result<Vec<u8>> {
        // Only scrapes share this lock. Queue gauges belong to this scrape,
        // and processors can keep publishing new samples throughout it.
        let mut cache = self
            .cache
            .lock()
            .map_err(|_| prometheus::Error::Msg("metrics cache unavailable".into()))?;
        for route in routes.pipelines.values() {
            route.metrics.queued.set(route.sender.len() as i64);
        }
        cache.render(encoder)
    }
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

#[cfg(test)]
impl PipelineMetrics {
    pub fn isolated(config: &crate::pipeline::Pipeline) -> Self {
        Exporter::new().unwrap().register(config).unwrap()
    }
}

impl Exporter {
    pub fn register(
        &mut self,
        config: &crate::pipeline::Pipeline,
    ) -> prometheus::Result<PipelineMetrics> {
        let pipeline = config.name.as_str();
        let key = Arc::<str>::from(pipeline);
        let opts = |name: &str, help: &str| Opts::new(name, help).const_label("pipeline", pipeline);
        let counter = |name, help| -> prometheus::Result<IntCounter> {
            let metric = IntCounter::with_opts(opts(name, help))?;
            self.add(&key, &metric, Input::Counter)?;
            Ok(metric)
        };
        let gauge = |name, help| -> prometheus::Result<IntGauge> {
            let metric = IntGauge::with_opts(opts(name, help))?;
            self.add(&key, &metric, Input::Gauge)?;
            Ok(metric)
        };
        // Only the exporter needs these immutable settings. Gauge values
        // are f64, so even a u64 window above i64::MAX stays positive.
        let setting = |name, help, value| -> prometheus::Result<()> {
            let metric = Gauge::with_opts(opts(name, help))?;
            metric.set(value);
            self.add(&key, &metric, Input::Setting)
        };
        setting(
            "nomarch_completion_logging_enabled",
            "Whether this pipeline writes individual completion reports.",
            f64::from(config.log_completions),
        )?;
        setting(
            "nomarch_metadata_logging_enabled",
            "Whether this pipeline writes nonempty request metadata with its UUIDs.",
            f64::from(config.log_metadata),
        )?;
        setting(
            "nomarch_tracking_limit_events",
            "Maximum live IDs including completions. Zero means no ID limit.",
            config.max_tracked_events.map_or(0, |n| n.get()) as f64,
        )?;
        setting(
            "nomarch_tracking_window_seconds",
            "Time each ID stays tracked from its first observation.",
            config.max_seconds_to_reach_end as f64,
        )?;
        let histogram = HistogramOpts::new(
            "nomarch_batch_processing_seconds",
            "Time processing accepted batches including report writes, excluding queue wait and expiry.",
        );
        let batch_time =
            Histogram::with_opts(histogram.const_label("pipeline", pipeline).buckets(vec![
                1e-6, 5e-6, 1e-5, 5e-5, 1e-4, 5e-4, 1e-3, 5e-3, 0.01, 0.05, 0.1, 0.5, 1.0,
            ]))?;
        self.add(&key, &batch_time, Input::Histogram)?;
        Ok(PipelineMetrics {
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

// The Linux process collector in prometheus 0.14 divides integer ticks by
// ticks per second before exporting. At low load, entire scrape intervals
// then appear idle. Replace just this sample on the scrape path, leaving the
// standard series name, labels and other process statistics intact.
#[cfg(target_os = "linux")]
fn precise_cpu(samples: &mut [prometheus::proto::MetricFamily]) {
    use rustix::time::{clock_gettime, ClockId};
    if let Some(family) = samples
        .iter_mut()
        .find(|family| family.name() == "process_cpu_seconds_total")
    {
        let cpu = clock_gettime(ClockId::ProcessCPUTime);
        let mut counter = prometheus::proto::Counter::default();
        counter.set_value(cpu.tv_sec as f64 + cpu.tv_nsec as f64 * 1e-9);
        if let Some(sample) = family.mut_metric().first_mut() {
            sample.set_counter(counter);
        }
    }
}

#[get("/metrics")]
async fn scrape(routes: web::Data<Routes>, exporter: web::Data<Exporter>) -> HttpResponse {
    let encoder = TextEncoder::new();
    let Ok(body) = exporter.pipeline_bytes(&routes, &encoder) else {
        return HttpResponse::InternalServerError().finish();
    };
    #[cfg(target_os = "linux")]
    let body = {
        let mut body = body;
        let mut samples = exporter.process.gather();
        precise_cpu(&mut samples);
        if encoder.encode(&samples, &mut body).is_err() {
            return HttpResponse::InternalServerError().finish();
        }
        body
    };
    HttpResponse::Ok()
        .content_type(encoder.format_type())
        .body(body)
}

#[cfg(all(test, target_os = "linux"))]
#[test]
fn cpu_sample_includes_fractional_seconds() {
    let exporter = Exporter::new().unwrap();
    let mut samples = exporter.process.gather();
    let clock = || {
        let time = rustix::time::clock_gettime(rustix::time::ClockId::ProcessCPUTime);
        time.tv_sec as f64 + time.tv_nsec as f64 * 1e-9
    };
    let before = clock();
    precise_cpu(&mut samples);
    let after = clock();
    let family = samples
        .iter()
        .find(|f| f.name() == "process_cpu_seconds_total")
        .unwrap();
    assert_eq!(family.get_metric().len(), 1);
    let value = family.get_metric()[0].get_counter().get_value();
    assert!((before..=after).contains(&value));
}

#[cfg(test)]
mod tests;
