#[macro_use]
extern crate log;
#[macro_use]
extern crate crossbeam_channel;

mod config;
mod ids;
mod metrics;
mod pipeline;
mod processor;

use actix_web::{get, post, web, App, HttpResponse, HttpServer};
use crossbeam_channel::{Sender, TrySendError};
use env_logger::{Builder, Target};
use log::LevelFilter;
use metrics::PipelineMetrics;
use processor::EventBatch;
use serde::Deserialize;
use serde_json::json;
use std::collections::HashMap;
use uuid::Uuid;

const MAX_BODY_BYTES: usize = 512 * 1024;

#[get("/")]
async fn health_handler() -> HttpResponse {
    HttpResponse::Ok().json(json!({
        "status": "pass", "version": concat!("v", env!("CARGO_PKG_VERSION")), "service_id": "nomarch"
    }))
}

#[derive(Deserialize)]
struct EventRequest {
    pipeline: String,
    service: String,
    #[serde(default)]
    meta: HashMap<String, Vec<String>>,
    // Serde parses directly into the vector we move to the processor. This
    // avoids allocating a String per ID and a second vector for parsed IDs.
    #[serde(deserialize_with = "ids::deserialize")]
    events: Vec<Uuid>,
}

struct Route {
    metrics: PipelineMetrics,
    limited: bool,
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
        }
    }
}

type Routes = HashMap<String, Route>;

#[post("/events")]
async fn event_handler(req: web::Json<EventRequest>, routes: web::Data<Routes>) -> HttpResponse {
    let Some(route) = routes.get(&req.pipeline) else {
        return HttpResponse::NotFound().json(json!({"error": "pipeline not found"}));
    };
    let Some(&service_mask) = route.services.get(&req.service) else {
        return HttpResponse::NotFound().json(json!({"error": "service not found"}));
    };
    if req.events.is_empty() {
        return HttpResponse::BadRequest().json(json!({"error": "events cannot be empty"}));
    }

    let req = req.into_inner();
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
        meta: req.meta,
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
    cfg.app_data(
        web::JsonConfig::default()
            .limit(MAX_BODY_BYTES)
            .error_handler(|err, _| {
                let status = actix_web::ResponseError::status_code(&err);
                let body = match &err {
                    actix_web::error::JsonPayloadError::Deserialize(source) => json!({
                        "error": "invalid request body", "line": source.line(), "column": source.column()
                    }),
                    _ => json!({"error": status.canonical_reason()}),
                };
                let response = HttpResponse::build(status).json(body);
                actix_web::error::InternalError::from_response(err, response).into()
            }),
    )
    .service(event_handler)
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
    let registry = web::Data::new(metrics::registry().map_err(std::io::Error::other)?);
    let mut routes = Routes::new();
    for pipeline in config.pipelines {
        let metrics =
            PipelineMetrics::new(&registry, &pipeline.name).map_err(std::io::Error::other)?;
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
    let routes = web::Data::new(routes);
    info!("listening on {}", listener.local_addr()?);
    HttpServer::new(move || {
        App::new()
            .app_data(registry.clone())
            .app_data(routes.clone())
            .configure(api)
    })
    .listen(listener)?
    .run()
    .await
}

#[cfg(test)]
mod api_tests;
