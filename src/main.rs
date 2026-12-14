use goose::prelude::*;
use serde::Serialize;
use std::{env, process::ExitCode, sync::Arc};
use uuid::Uuid;

// 39 bytes per hyphenated UUID including quotes and delimiter. Leave room
// for the envelope under Nomarch's 512 KiB limit.
const MAX_BATCH: usize = 13_000;
const CASES: [(&str, &str, &[&str]); 4] = [
    ("Pipeline 1 Complete", "pipeline1", &["step1", "step2"]),
    ("Pipeline 1 Missing", "pipeline1", &["step2"]),
    (
        "Pipeline 2 Complete",
        "pipeline2",
        &["step2", "step3", "step4a", "step4b", "step5"],
    ),
    ("Pipeline 2 Missing", "pipeline2", &["step2"]),
];

#[derive(Serialize)]
struct CheckIn<'a> {
    pipeline: &'a str,
    service: &'a str,
    events: &'a [Uuid],
    // Older servers require the field even when there is no metadata.
    meta: Metadata,
}

#[derive(Serialize)]
struct Metadata {}

fn batch_size(raw: &str) -> Result<usize, String> {
    raw.parse::<usize>()
        .ok()
        .filter(|n| (1..=MAX_BATCH).contains(n))
        .ok_or_else(|| format!("NOMARCH_BATCH_SIZE must be 1 to {MAX_BATCH}"))
}

fn accepted(status: u16, body: &[u8]) -> bool {
    status == 200
        && (body == b"{}"
            || matches!(
                serde_json::from_slice::<serde_json::Value>(body),
                Ok(serde_json::Value::Object(fields)) if fields.is_empty()
            ))
}

async fn run_case(
    user: &mut GooseUser,
    name: &str,
    pipeline: &str,
    services: &[&str],
    size: usize,
) -> TransactionResult {
    let events: Vec<_> = (0..size).map(|_| Uuid::new_v4()).collect();
    for service in services {
        let payload = CheckIn {
            pipeline,
            service,
            events: &events,
            meta: Metadata {},
        };
        let builder = user
            .get_request_builder(&GooseMethod::Post, "/events")?
            .json(&payload);
        let request = GooseRequest::builder()
            .method(GooseMethod::Post)
            .path("/events")
            .name(name)
            .set_request_builder(builder)
            .build();
        let mut result = user.request(request).await?;
        let response = match result.response {
            Ok(response) => response,
            Err(_) => return user.set_failure("transport error", &mut result.request, None, None),
        };
        let status = response.status().as_u16();
        match response.bytes().await {
            Ok(body) if accepted(status, &body) => (),
            _ => return user.set_failure("check-in rejected", &mut result.request, None, None),
        }
    }
    Ok(())
}

#[tokio::main]
async fn main() -> Result<ExitCode, Box<dyn std::error::Error>> {
    let size = match env::var("NOMARCH_BATCH_SIZE") {
        Ok(raw) => batch_size(&raw)?,
        Err(env::VarError::NotPresent) => 1,
        Err(e) => return Err(e.into()),
    };
    let mut workload = scenario!("push_events");
    for (name, pipeline, services) in CASES {
        let send: TransactionFunction =
            Arc::new(move |user| Box::pin(run_case(user, name, pipeline, services, size)));
        workload = workload.register_transaction(Transaction::new(send).set_name(name));
    }

    let metrics = GooseAttack::initialize()?
        .register_scenario(workload)
        .set_default(GooseDefault::Host, "http://127.0.0.1:8080")?
        .set_default(GooseDefault::Users, 4)?
        .set_default(GooseDefault::NoTelnet, true)?
        .execute()
        .await?;
    let requests: usize = metrics.requests.values().map(|r| r.success_count).sum();
    let failures: usize = metrics.requests.values().map(|r| r.fail_count).sum();
    let successful: usize = metrics
        .transactions
        .iter()
        .flatten()
        .map(|t| t.success_count)
        .sum();
    let failed: usize = metrics
        .transactions
        .iter()
        .flatten()
        .map(|t| t.fail_count)
        .sum();
    println!(
        "{}",
        serde_json::json!({
            "batch_size":size,
            "accepted_requests":requests,
            "failed_requests":failures,
            "accepted_check_ins":requests * size,
            "successful_transactions":successful,
            "failed_transactions":failed,
            "ids_in_successful_transactions":successful * size,
        })
    );
    Ok(
        if failures == 0 && failed == 0 && requests > 0 && successful > 0 {
            ExitCode::SUCCESS
        } else {
            ExitCode::FAILURE
        },
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn error_bodies_are_failures_even_when_http_succeeds() {
        assert!(accepted(200, b"{}"));
        assert!(accepted(200, b"{ }\n"));
        for body in [r#"{"error":"service not found"}"#, "null", "[]", "bad", ""] {
            assert!(!accepted(200, body.as_bytes()));
        }
        assert!(!accepted(503, b"{}"));
    }

    #[test]
    fn valid_batches_fit_the_server_limit() {
        for invalid in ["0", "13001", "abc", "-1"] {
            assert!(batch_size(invalid).is_err());
        }
        assert_eq!(batch_size("1").unwrap(), 1);
        let ids = vec![Uuid::nil(); batch_size("13000").unwrap()];
        let payload = CheckIn {
            pipeline: "pipeline2",
            service: "step4b",
            events: &ids,
            meta: Metadata {},
        };
        let bytes = serde_json::to_vec(&payload).unwrap();
        assert!(bytes.len() < 512 * 1024);
        let json: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
        assert_eq!(json["meta"], serde_json::json!({}));
        assert_eq!(json["events"].as_array().unwrap().len(), MAX_BATCH);
    }
}
