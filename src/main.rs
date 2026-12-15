#[macro_use]
extern crate log;
#[macro_use]
extern crate crossbeam_channel;

mod config;
mod metrics;
mod pipeline;
mod processor;
mod request;

use actix_web::{get, post, web, App, HttpRequest, HttpResponse, HttpServer};
use crossbeam_channel::{Sender, TrySendError};
use env_logger::{Builder, Target};
use log::LevelFilter;
use metrics::PipelineMetrics;
use processor::EventBatch;
use serde_json::json;
use std::collections::HashMap;

const MAX_BODY_BYTES: usize = 512 * 1024;

#[get("/")]
async fn health_handler() -> HttpResponse {
    HttpResponse::Ok().json(json!({
        "status": "pass", "version": concat!("v", env!("CARGO_PKG_VERSION")), "service_id": "nomarch"
    }))
}

struct Route {
    metrics: PipelineMetrics,
    limited: bool,
    log_metadata: bool,
    services: HashMap<String, u32>,
    sender: Sender<EventBatch>,
}

impl Route {
    fn new(
        pipeline: &pipeline::Pipeline,
        sender: Sender<EventBatch>,
        metrics: PipelineMetrics,
    ) -> Self {
        let services = pipeline
            .services
            .iter()
            .enumerate()
            .map(|(index, service)| (service.name.clone(), 1 << index))
            .collect();
        Self {
            metrics,
            services,
            sender,
            limited: pipeline.max_tracked_events.is_some(),
            log_metadata: pipeline.log_metadata,
        }
    }
}

struct Routes {
    pipelines: HashMap<String, Route>,
    keep_metadata: bool,
}

impl Routes {
    fn new(pipelines: HashMap<String, Route>) -> Self {
        // Decide once for this immutable configuration. Even one pipeline
        // that needs its tags requires the ordinary decoder on this server.
        let keep_metadata = pipelines.values().any(|route| route.log_metadata);
        Self {
            pipelines,
            keep_metadata,
        }
    }
}

#[post("/events")]
async fn event_handler(
    request: HttpRequest,
    payload: web::Payload,
    routes: web::Data<Routes>,
) -> HttpResponse {
    let req = match request::read(&request, payload, routes.keep_metadata).await {
        Ok(req) => req,
        Err(error) => return request::error_response(error),
    };
    let Some(route) = routes.pipelines.get(&req.pipeline) else {
        return HttpResponse::NotFound().json(json!({"error": "pipeline not found"}));
    };
    let Some(&service_mask) = route.services.get(&req.service) else {
        return HttpResponse::NotFound().json(json!({"error": "service not found"}));
    };
    if req.events.is_empty() {
        return HttpResponse::BadRequest().json(json!({"error": "events cannot be empty"}));
    }

    // Only the processor knows which IDs already occupy slots. Capped routes
    // await its decision asynchronously. Uncapped routes avoid allocating a
    // reply channel and can acknowledge as soon as the batch is queued.
    let (admission, decision) = if route.limited {
        let (tx, rx) = tokio::sync::oneshot::channel();
        (Some(tx), Some(rx))
    } else {
        (None, None)
    };
    match route.sender.try_send(EventBatch {
        admission,
        service_mask,
        events: req.events,
        // The request was fully validated. Drop unused tags here so they
        // occupy neither a queue slot's heap storage nor the admission wait.
        meta: (route.log_metadata && !req.meta.is_empty()).then_some(req.meta),
    }) {
        Ok(()) => {
            if let Some(decision) = decision {
                match decision.await {
                    Ok(true) => (),
                    Ok(false) => {
                        return HttpResponse::ServiceUnavailable()
                            .insert_header(("Retry-After", "1"))
                            .json(json!({"error": "pipeline event limit reached"}))
                    }
                    Err(_) => {
                        route.metrics.unavailable.inc();
                        return HttpResponse::ServiceUnavailable()
                            .json(json!({"error": "pipeline unavailable"}));
                    }
                }
            }
            // Every accepted batch returns the same JSON. Reuse the static
            // bytes instead of building and serializing an empty object.
            HttpResponse::Ok()
                .content_type("application/json")
                .body("{}")
        }
        Err(TrySendError::Full(_)) => {
            route.metrics.queue_full.inc();
            HttpResponse::ServiceUnavailable()
                .insert_header(("Retry-After", "1"))
                .json(json!({"error": "pipeline queue full"}))
        }
        Err(TrySendError::Disconnected(_)) => {
            route.metrics.unavailable.inc();
            HttpResponse::ServiceUnavailable().json(json!({"error": "pipeline unavailable"}))
        }
    }
}

fn api(cfg: &mut web::ServiceConfig) {
    cfg.service(event_handler)
        .service(health_handler)
        .service(metrics::scrape);
}

fn main() -> std::io::Result<()> {
    let mut processors = Vec::new();
    // Release the HTTP workers and their queue senders first. Each processor
    // can then finish its accepted batches and drop its tracking window.
    let mut result = actix_web::rt::System::new().block_on(serve(&mut processors));
    for worker in processors {
        if worker.join().is_err() && result.is_ok() {
            result = Err(std::io::Error::other("pipeline processor panicked"));
        }
    }
    result
}

async fn serve(processors: &mut Vec<std::thread::JoinHandle<()>>) -> std::io::Result<()> {
    Builder::new()
        .filter(None, LevelFilter::Info)
        .target(Target::Stdout)
        .init();

    let config = config::load()?;
    info!("loaded configuration version {}", config.version);
    let address = std::env::var("NOMARCH_BIND").unwrap_or_else(|_| "0.0.0.0:8080".into());
    let listener = std::net::TcpListener::bind(&address)?;
    let mut exporter = metrics::Exporter::new().map_err(std::io::Error::other)?;
    let mut routes = HashMap::new();
    for pipeline in config.pipelines {
        let metrics = exporter
            .register(&pipeline)
            .map_err(std::io::Error::other)?;
        let (sender, worker) = processor::start(pipeline.clone(), metrics.clone());
        processors.push(worker);
        routes.insert(
            pipeline.name.clone(),
            Route::new(&pipeline, sender, metrics),
        );
    }
    // Build the immutable route table once outside the worker factory.
    // Each worker clones a shared handle, keeping configuration copies and
    // service-name scans out of the request path.
    let routes = web::Data::new(Routes::new(routes));
    let exporter = web::Data::new(exporter);
    info!("listening on {}", listener.local_addr()?);
    HttpServer::new(move || {
        App::new()
            .app_data(exporter.clone())
            .app_data(routes.clone())
            .configure(api)
    })
    .listen(listener)?
    .run()
    .await
}

#[cfg(test)]
mod api_tests;
