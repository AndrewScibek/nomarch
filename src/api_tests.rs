use super::*;
use actix_web::{http::StatusCode, test};
use crossbeam_channel::{bounded, Receiver, TryRecvError};
use uuid::Uuid;

const ID: &str = "550e8400-e29b-41d4-a716-446655440000";

fn fixture() -> (web::Data<Routes>, Receiver<EventBatch>) {
    let (sender, receiver) = bounded(1);
    let pipeline = serde_json::from_value(json!({
        "name": "demo", "max_seconds_to_reach_end": 10,
        "services": [
            {"name":"start","children":["end"],"required":true},
            {"name":"end","children":[],"required":true}
        ]
    }))
    .unwrap();
    let route = Route::new(
        &pipeline,
        sender,
        PipelineMetrics::new(&prometheus::Registry::new(), &pipeline).unwrap(),
    );
    (
        web::Data::new(Routes::new(HashMap::from([("demo".to_string(), route)]))),
        receiver,
    )
}

fn post_events() -> test::TestRequest {
    test::TestRequest::post().uri("/events")
}

#[actix_web::test]
async fn metadata_logging_is_a_per_pipeline_choice_after_full_validation() {
    let mut routes = HashMap::new();
    let registry = web::Data::new(metrics::registry().unwrap());
    let (sender, receiver) = bounded(1);
    for (name, enabled) in [
        ("default", None),
        ("quiet", Some(false)),
        ("verbose", Some(true)),
    ] {
        let mut value = json!({
            "name":name,
            "max_seconds_to_reach_end":10,
            "services":[{"name":"worker","children":[],"required":true}],
            "log_completions":false
        });
        if let Some(flag) = enabled {
            value["log_metadata"] = json!(flag);
        }
        let pipeline = serde_json::from_value(value).unwrap();
        let metrics = PipelineMetrics::new(&registry, &pipeline).unwrap();
        routes.insert(
            name.to_owned(),
            Route::new(&pipeline, sender.clone(), metrics),
        );
    }
    let app = test::init_service(
        App::new()
            .app_data(registry)
            .app_data(web::Data::new(Routes::new(routes)))
            .configure(api),
    )
    .await;
    let response =
        test::call_and_read_body(&app, test::TestRequest::get().uri("/metrics").to_request()).await;
    let settings = std::str::from_utf8(&response).unwrap();
    for (name, logged) in [("default", true), ("quiet", false), ("verbose", true)] {
        assert!(settings.lines().any(|line| line
            == format!(
                r#"nomarch_metadata_logging_enabled{{pipeline="{name}"}} {}"#,
                u8::from(logged)
            )));
        assert!(settings
            .lines()
            .any(|line| line
                == format!(r#"nomarch_completion_logging_enabled{{pipeline="{name}"}} 0"#)));
        for count in [1, 128] {
            let mut payload = json!({"pipeline":name, "service":"worker", "events":vec![ID; count],
                                    "meta":{"tags":["x","y"]}});
            let accepted =
                test::call_service(&app, post_events().set_json(&payload).to_request()).await;
            assert_eq!(accepted.status(), StatusCode::OK);
            let batch = receiver.try_recv().unwrap();
            assert_eq!(batch.events.len(), count);
            assert_eq!(batch.meta.is_some(), logged);
            if let Some(meta) = batch.meta {
                assert_eq!(meta["tags"], ["x", "y"]);
            }
            payload["meta"] = json!({"tags":["x",5]});
            let bad = test::call_service(&app, post_events().set_json(&payload).to_request()).await;
            assert_eq!(bad.status(), StatusCode::BAD_REQUEST);
            assert!(receiver.is_empty());
        }
    }
}

#[actix_web::test]
async fn no_metadata_output_still_rejects_a_malformed_last_tag_before_admission() {
    let (sender, receiver) = bounded(1);
    let pipeline = serde_json::from_value(json!({
        "name":"quiet", "max_seconds_to_reach_end":10, "log_metadata":false,
        "services":[{"name":"a","children":[],"required":true}]
    }))
    .unwrap();
    let metrics = PipelineMetrics::new(&prometheus::Registry::new(), &pipeline).unwrap();
    let route = Route::new(&pipeline, sender, metrics);
    let routes = Routes::new(HashMap::from([(pipeline.name, route)]));
    assert!(!routes.keep_metadata);
    let app = test::init_service(App::new().app_data(web::Data::new(routes)).configure(api)).await;
    let mut payload = json!({
        "pipeline":"quiet", "service":"a", "events":[ID],
        "meta":{"tags":vec!["build\u{2192}test"; 8192]}
    });
    let response = test::call_service(&app, post_events().set_json(&payload).to_request()).await;
    assert_eq!(response.status(), StatusCode::OK);
    let batch = receiver.try_recv().unwrap();
    assert_eq!(batch.events, vec![Uuid::parse_str(ID).unwrap()]);
    assert!(batch.meta.is_none());

    payload["meta"]["tags"][8191] = json!(42);
    let body = serde_json::to_string_pretty(&payload).unwrap();
    let reference = serde_json::from_str::<request::EventRequest>(&body).unwrap_err();
    let bad = post_events()
        .insert_header(("content-type", "application/json"))
        .set_payload(body)
        .to_request();
    let response = test::call_service(&app, bad).await;
    assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    let error: serde_json::Value = test::read_body_json(response).await;
    assert_eq!(error["line"], reference.line());
    assert_eq!(error["column"], reference.column());
    assert!(receiver.is_empty());
}

#[actix_web::test]
async fn accepts_batches_with_and_without_metadata() {
    let (routes, receiver) = fixture();
    let app = test::init_service(App::new().app_data(routes).configure(api)).await;
    let mut body = json!({"pipeline":"demo","service":"end","events":[ID,Uuid::nil().to_string()]});
    for _ in 0..2 {
        let response = test::call_service(&app, post_events().set_json(&body).to_request()).await;
        assert_eq!(response.status(), StatusCode::OK);
        assert_eq!(
            test::read_body_json::<serde_json::Value, _>(response).await,
            json!({})
        );
        let batch = receiver.try_recv().unwrap();
        assert_eq!(batch.service_mask, 2);
        assert_eq!(
            batch.events,
            vec![Uuid::parse_str(ID).unwrap(), Uuid::nil()]
        );
        assert_eq!(batch.meta.is_some(), body.get("meta").is_some());
        body["meta"] = json!({"source":["example"]});
    }
}

#[actix_web::test]
async fn invalid_batches_never_reach_the_queue() {
    let (routes, receiver) = fixture();
    let app = test::init_service(App::new().app_data(routes).configure(api)).await;
    for (pipeline, service, events, status) in [
        ("demo", "start", json!([ID, "bad"]), StatusCode::BAD_REQUEST),
        ("demo", "start", json!([]), StatusCode::BAD_REQUEST),
        ("unknown", "start", json!([ID]), StatusCode::NOT_FOUND),
        ("demo", "unknown", json!([ID]), StatusCode::NOT_FOUND),
    ] {
        let body = json!({"pipeline":pipeline,"service":service,"events":events});
        let response = test::call_service(&app, post_events().set_json(body).to_request()).await;
        assert_eq!(response.status(), status);
        let error: serde_json::Value = test::read_body_json(response).await;
        assert!(error["error"].is_string());
        if events.as_array().unwrap().len() == 2 {
            assert_eq!(error["line"], 1);
            assert!(error["column"].as_u64().unwrap() > 0);
        }
        assert!(matches!(receiver.try_recv(), Err(TryRecvError::Empty)));
    }
}

#[actix_web::test]
async fn rejects_malformed_and_oversize_json() {
    let (routes, receiver) = fixture();
    let app = test::init_service(App::new().app_data(routes).configure(api)).await;
    for (payload, status) in [
        ("{".into(), StatusCode::BAD_REQUEST),
        (
            "x".repeat(MAX_BODY_BYTES + 1),
            StatusCode::PAYLOAD_TOO_LARGE,
        ),
    ] {
        let request = post_events()
            .insert_header(("content-type", "application/json"))
            .set_payload(payload)
            .to_request();
        let response = test::call_service(&app, request).await;
        assert_eq!(response.status(), status);
        let error: serde_json::Value = test::read_body_json(response).await;
        assert!(error["error"].is_string());
    }
    assert!(receiver.is_empty());
}

#[actix_web::test]
async fn overloaded_and_closed_queues_return_service_unavailable() {
    let (routes, receiver) = fixture();
    let app = test::init_service(App::new().app_data(routes).configure(api)).await;
    let request = || {
        post_events()
            .set_json(json!({"pipeline":"demo","service":"start","events":[ID]}))
            .to_request()
    };
    assert_eq!(
        test::call_service(&app, request()).await.status(),
        StatusCode::OK
    );
    let full = test::call_service(&app, request()).await;
    assert_eq!(full.status(), StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(full.headers().get("retry-after").unwrap(), "1");
    drop(receiver);
    let closed = test::call_service(&app, request()).await;
    assert_eq!(closed.status(), StatusCode::SERVICE_UNAVAILABLE);
}

#[actix_web::test]
async fn capped_pipeline_accepts_retries_and_rejects_whole_overflow_batches() {
    let pipeline: pipeline::Pipeline = serde_json::from_value(json!({
        "name":"demo","max_seconds_to_reach_end":60,"max_tracked_events":2,
        "services":[{"name":"start","children":[],"required":true}]
    }))
    .unwrap();
    let metrics = PipelineMetrics::new(&prometheus::Registry::new(), &pipeline).unwrap();
    let (sender, worker) = processor::start(pipeline.clone(), metrics.clone());
    let route = Route::new(&pipeline, sender, metrics.clone());
    let routes = web::Data::new(Routes::new(HashMap::from([(pipeline.name, route)])));
    let app = test::init_service(App::new().app_data(routes).configure(api)).await;
    let b = Uuid::from_u128(2).to_string();
    let c = Uuid::from_u128(3).to_string();
    for (ids, status, rejections) in [
        (json!([ID, ID, ID]), StatusCode::OK, 0),
        (json!([ID, b, c]), StatusCode::SERVICE_UNAVAILABLE, 1),
        (json!([c, c]), StatusCode::OK, 1),
        (json!([c, ID]), StatusCode::OK, 1),
        (json!([b]), StatusCode::SERVICE_UNAVAILABLE, 2),
    ] {
        let request = post_events()
            .set_json(json!({"pipeline":"demo","service":"start","events":ids}))
            .to_request();
        let response = test::call_service(&app, request).await;
        assert_eq!(response.status(), status);
        assert_eq!(metrics.limit_rejected.get(), rejections);
    }
    drop(app);
    worker.join().unwrap();
}

#[actix_web::test]
async fn scrape_identifies_configured_limits_and_time_only_retention_before_traffic() {
    let registry = web::Data::new(metrics::registry().unwrap());
    let mut routes = HashMap::new();
    for (name, window, limit) in [
        ("capped", 90, Some(123_456)),
        ("uncapped", 3_600, None),
        ("large", u64::MAX, Some(usize::MAX)),
    ] {
        let pipeline: pipeline::Pipeline = serde_json::from_value(json!({
            "name":name,"max_seconds_to_reach_end":window,"max_tracked_events":limit,
            "services":[{"name":"not-a-label","children":[],"required":true}]
        }))
        .unwrap();
        let metrics = PipelineMetrics::new(&registry, &pipeline).unwrap();
        routes.insert(name.into(), Route::new(&pipeline, bounded(1).0, metrics));
    }
    let app = test::init_service(
        App::new()
            .app_data(web::Data::new(Routes::new(routes)))
            .app_data(registry)
            .configure(api),
    )
    .await;
    let request = test::TestRequest::get().uri("/metrics").to_request();
    let body = test::call_and_read_body(&app, request).await;
    let text = std::str::from_utf8(&body).unwrap();
    assert!(!text.contains("not-a-label"));
    for (metric, capped, uncapped, large) in [
        (
            "nomarch_tracking_limit_events",
            123_456,
            0,
            usize::MAX as f64,
        ),
        (
            "nomarch_tracking_window_seconds",
            90,
            3_600,
            u64::MAX as f64,
        ),
    ] {
        assert!(text
            .lines()
            .any(|line| line == format!("# TYPE {metric} gauge")));
        assert_eq!(
            text.lines().filter(|line| line.starts_with(metric)).count(),
            3
        );
        for (pipeline, value) in [
            ("capped", capped as f64),
            ("uncapped", uncapped as f64),
            ("large", large),
        ] {
            let sample = format!(r#"{metric}{{pipeline="{pipeline}"}} {value}"#);
            assert!(
                text.lines().any(|line| line == sample),
                "missing {}",
                sample
            );
        }
    }
}

#[actix_web::test]
async fn scrape_reports_queue_pressure_without_request_data() {
    let registry = web::Data::new(metrics::registry().unwrap());
    let config = |name: &str| {
        serde_json::from_value(json!({
            "name":name, "max_seconds_to_reach_end":10,
            "services":[{"name":"a","children":[],"required":true}]
        }))
        .unwrap()
    };
    let pipeline = config("demo");
    let metrics = PipelineMetrics::new(&registry, &pipeline).unwrap();
    let other = PipelineMetrics::new(&registry, &config("other")).unwrap();
    let (sender, receiver) = bounded(1);
    let route = Route::new(&pipeline, sender, metrics);
    let routes = web::Data::new(Routes::new(HashMap::from([("demo".into(), route)])));
    let app = test::init_service(
        App::new()
            .app_data(routes)
            .app_data(registry)
            .configure(api),
    )
    .await;
    let request = || {
        post_events().set_json(json!({"pipeline":"demo","service":"a","events":[ID],"meta":{"private":["hidden"]}})).to_request()
    };
    for _ in 0..2 {
        test::call_service(&app, request()).await;
    }
    let unknown = post_events()
        .set_json(json!({"pipeline":"unconfigured","service":"a","events":[ID]}))
        .to_request();
    test::call_service(&app, unknown).await;
    let scrape = || test::TestRequest::get().uri("/metrics").to_request();
    let response = test::call_service(&app, scrape()).await;
    assert_eq!(response.status(), StatusCode::OK);
    assert!(response
        .headers()
        .get("content-type")
        .unwrap()
        .to_str()
        .unwrap()
        .starts_with("text/plain"));
    let body = String::from_utf8(test::read_body(response).await.to_vec()).unwrap();
    for value in [ID, "private", "hidden", "unconfigured"] {
        assert!(!body.contains(value));
    }
    assert!(body.contains(r#"nomarch_queued_batches{pipeline="demo"} 1"#));
    assert!(body.contains(r#"nomarch_queue_full_total{pipeline="demo"} 1"#));
    assert!(body.contains(r#"nomarch_queue_full_total{pipeline="other"} 0"#));
    assert!(body.contains(r#"nomarch_completion_logging_enabled{pipeline="demo"} 1"#));
    assert!(body.contains(r#"nomarch_metadata_logging_enabled{pipeline="demo"} 1"#));
    assert_eq!(other.queue_full.get(), 0);
    drop(receiver);
    test::call_service(&app, request()).await;
    let body = test::call_and_read_body(&app, scrape()).await;
    assert!(std::str::from_utf8(&body)
        .unwrap()
        .contains(r#"nomarch_unavailable_total{pipeline="demo"} 1"#));
}

#[actix_web::test]
async fn json_media_types_and_large_batches_preserve_atomic_validation() {
    let (routes, receiver) = fixture();
    let app = test::init_service(App::new().app_data(routes).configure(api)).await;
    let json = json!({"pipeline":"demo","service":"end","events":vec![ID; 13_000]}).to_string();
    for typ in [
        "application/json; charset=utf-8",
        "application/vnd.test+json",
    ] {
        let req = post_events()
            .insert_header(("content-type", typ))
            .set_payload(json.clone())
            .to_request();
        let response = test::call_service(&app, req).await;
        assert_eq!(response.status(), StatusCode::OK);
        assert_eq!(receiver.try_recv().unwrap().events.len(), 13_000);
    }
    let req = post_events()
        .insert_header(("content-type", "text/plain"))
        .set_payload(json.clone())
        .to_request();
    let response = test::call_service(&app, req).await;
    assert_eq!(response.status(), StatusCode::UNSUPPORTED_MEDIA_TYPE);
    let mut corrupt = json.into_bytes();
    let end = corrupt
        .windows(ID.len())
        .rposition(|w| w == ID.as_bytes())
        .unwrap();
    corrupt[end] = b'g';
    let req = post_events()
        .insert_header(("content-type", "application/json"))
        .set_payload(corrupt)
        .to_request();
    let response = test::call_service(&app, req).await;
    assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    let error: serde_json::Value = test::read_body_json(response).await;
    assert_eq!(error["line"], 1);
    assert!(error["column"].as_u64().unwrap() >= end as u64);
    assert!(receiver.is_empty());
}

#[actix_web::test]
async fn preserves_metadata_and_validates_the_last_pretty_printed_id_before_admission() {
    let (routes, receiver) = fixture();
    let app = test::init_service(App::new().app_data(routes).configure(api)).await;
    let send = |body: String| {
        post_events()
            .insert_header(("content-type", "application/json"))
            .set_payload(body)
            .to_request()
    };
    let ids: Vec<_> = (0..128).map(Uuid::from_u128).collect();
    let mut payload = json!({
        "pipeline": "demo", "service": "end", "events": ids,
        "meta": {"tags": ["branch[2]", "deploy"]}
    });
    let body = serde_json::to_string_pretty(&payload).unwrap();
    assert_eq!(
        test::call_service(&app, send(body)).await.status(),
        StatusCode::OK
    );
    let batch = receiver.try_recv().unwrap();
    assert_eq!(batch.events, ids);
    assert_eq!(batch.meta.unwrap()["tags"], ["branch[2]", "deploy"]);

    payload["events"][ids.len() - 1] = json!("not-a-uuid");
    let body = serde_json::to_string_pretty(&payload).unwrap();
    let expected = serde_json::from_str::<request::EventRequest>(&body).unwrap_err();
    assert!(expected.line() > ids.len());
    let response = test::call_service(&app, send(body)).await;
    assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    let error: serde_json::Value = test::read_body_json(response).await;
    assert_eq!(error["line"], expected.line());
    assert_eq!(error["column"], expected.column());
    assert!(receiver.is_empty());
}

#[actix_web::test]
async fn enforces_decoded_limit_for_fragmented_and_compressed_bodies() {
    use actix_web::dev::Payload;
    use flate2::{write::GzEncoder, Compression};
    use std::io::Write;

    let (routes, receiver) = fixture();
    let app = test::init_service(App::new().app_data(routes).configure(api)).await;
    let mut bytes = json!({"pipeline":"demo","service":"start","events":[ID]})
        .to_string()
        .into_bytes();
    for compressed in [false, true] {
        for size in [MAX_BODY_BYTES, MAX_BODY_BYTES + 1] {
            // The valid JSON ends in the first chunk. Only EOF proves that
            // the trailing whitespace fits in the request limit.
            bytes.resize(size, b' ');
            let mut request = post_events().insert_header(("content-type", "application/json"));
            let data = if compressed {
                request = request.insert_header(("content-encoding", "gzip"));
                let mut gzip = GzEncoder::new(Vec::new(), Compression::fast());
                gzip.write_all(&bytes).unwrap();
                gzip.finish().unwrap()
            } else {
                bytes.clone()
            };
            let mut request = request.to_request();
            let chunks: Vec<_> = data
                .chunks(257)
                .map(|b| Ok(web::Bytes::copy_from_slice(b)))
                .collect();
            *request.payload() = Payload::Stream {
                payload: Box::pin(futures_util::stream::iter(chunks)),
            };
            let response = test::call_service(&app, request).await;
            if size == MAX_BODY_BYTES {
                assert_eq!(response.status(), StatusCode::OK);
                assert_eq!(
                    receiver.try_recv().unwrap().events,
                    [Uuid::parse_str(ID).unwrap()]
                );
            } else {
                assert_eq!(response.status(), StatusCode::PAYLOAD_TOO_LARGE);
                assert!(receiver.is_empty());
            }
        }
    }
}
