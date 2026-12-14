#[macro_use]
extern crate log;
#[macro_use]
extern crate crossbeam_channel;

mod config;
mod grace_period;
mod pipeline;
mod processor;

use actix_web::{get, post, web, App, HttpResponse, HttpServer};
use crossbeam_channel::{Sender, TrySendError};
use env_logger::{Builder, Target};
use log::LevelFilter;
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
    events: Vec<String>,
}

struct Route {
    services: HashMap<String, u32>,
    sender: Sender<EventBatch>,
}

impl Route {
    fn new(pipeline: &pipeline::Pipeline, sender: Sender<EventBatch>) -> Self {
        let services = pipeline
            .services
            .iter()
            .enumerate()
            .map(|(index, service)| (service.name.clone(), 1 << index))
            .collect();
        Self { services, sender }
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

    // Validate the entire batch before handing off any IDs. Clients can fix
    // the offending entry and retry without guessing which IDs were accepted.
    let mut events = Vec::with_capacity(req.events.len());
    for (index, raw) in req.events.iter().enumerate() {
        let Ok(uuid) = Uuid::parse_str(raw) else {
            return HttpResponse::BadRequest()
                .json(json!({"error": "invalid UUID", "index": index}));
        };
        events.push(uuid.as_u128());
    }

    match route.sender.try_send(EventBatch {
        service_mask,
        events,
    }) {
        Ok(()) => {
            if !req.meta.is_empty() {
                info!("event ids {:?} meta {:?}", req.events, req.meta);
            }
            HttpResponse::Ok().json(json!({}))
        }
        Err(TrySendError::Full(_)) => HttpResponse::ServiceUnavailable()
            .insert_header(("Retry-After", "1"))
            .json(json!({"error": "pipeline queue full"})),
        Err(TrySendError::Disconnected(_)) => {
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
                let response =
                    HttpResponse::build(status).json(json!({"error": status.canonical_reason()}));
                actix_web::error::InternalError::from_response(err, response).into()
            }),
    )
    .service(health_handler)
    .service(event_handler);
}

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    Builder::new()
        .filter(None, LevelFilter::Info)
        .target(Target::Stdout)
        .init();

    let config = config::load()?;
    info!("loaded configuration version {}", config.version);
    let address = std::env::var("NOMARCH_BIND").unwrap_or_else(|_| "0.0.0.0:8080".into());
    let listener = std::net::TcpListener::bind(&address)?;
    let mut routes = Routes::new();
    for pipeline in config.pipelines {
        let sender = processor::start(pipeline.clone());
        routes.insert(pipeline.name.clone(), Route::new(&pipeline, sender));
    }
    let routes = web::Data::new(routes);
    info!("listening on {}", listener.local_addr()?);
    HttpServer::new(move || App::new().app_data(routes.clone()).configure(api))
        .listen(listener)?
        .run()
        .await
}

#[cfg(test)]
mod api_tests;
