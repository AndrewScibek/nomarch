use crate::MAX_BODY_BYTES;
use actix_web::{
    dev::Decompress,
    error::JsonPayloadError,
    http::header::{ContentLength, Header},
    mime, web, HttpMessage, HttpRequest, HttpResponse, ResponseError,
};
use futures_util::TryStreamExt;
use serde::Deserialize;
use serde_json::{json, value::RawValue};
use std::collections::HashMap;
use uuid::Uuid;
use uuid_simd::UuidExt;

#[derive(Deserialize, Debug, PartialEq)]
pub(super) struct EventRequest<T = Vec<Uuid>> {
    pub pipeline: String,
    pub service: String,
    #[serde(default)]
    pub meta: HashMap<String, Vec<String>>,
    pub events: T,
}

pub(super) async fn read(
    request: &HttpRequest,
    payload: web::Payload,
) -> Result<EventRequest, JsonPayloadError> {
    // Preserve Actix's JSON media types, decompression and size errors.
    if !matches!(request.mime_type(), Ok(Some(m)) if m.subtype() == mime::JSON || m.suffix() == Some(mime::JSON))
    {
        return Err(JsonPayloadError::ContentType);
    }
    let limit = MAX_BODY_BYTES;
    let length = ContentLength::parse(request).map_or(0, |length| length.0);
    if length > limit {
        return Err(JsonPayloadError::OverflowKnownLength { length, limit });
    }
    let mut stream = Decompress::from_headers(payload, request.headers()).limit(limit);
    // The length header is only a sizing hint. Enforce the decoded limit on
    // every chunk, including uncompressed requests with no Content-Length.
    let Some(first) = stream.try_next().await? else {
        return parse(&[]).map_err(JsonPayloadError::Deserialize);
    };
    let mut size = first.len();
    if size > limit {
        return Err(JsonPayloadError::Overflow { limit });
    }
    let mut joined = Vec::new();
    while let Some(chunk) = stream.try_next().await? {
        size += chunk.len();
        if size > limit {
            return Err(JsonPayloadError::Overflow { limit });
        }
        if joined.is_empty() {
            joined.reserve_exact(length.max(size));
            joined.extend_from_slice(&first);
        }
        joined.extend_from_slice(&chunk);
    }
    // Most small requests arrive in one piece. Parse those in place, after
    // seeing EOF, with no additional payload allocation or copy.
    parse(if joined.is_empty() { &first } else { &joined }).map_err(JsonPayloadError::Deserialize)
}

pub(super) fn error_response(error: JsonPayloadError) -> HttpResponse {
    let status = error.status_code();
    let body = match error {
        JsonPayloadError::Deserialize(source) => json!({
            "error": "invalid request body", "line": source.line(), "column": source.column()
        }),
        _ => json!({"error": status.canonical_reason()}),
    };
    HttpResponse::build(status).json(body)
}

fn parse(body: &[u8]) -> serde_json::Result<EventRequest> {
    match compact(body) {
        Some(request) => Ok(request),
        None => serde_json::from_slice(body),
    }
}

fn compact(body: &[u8]) -> Option<EventRequest> {
    // Bound the search and the scratch copy. A small batch, large metadata,
    // or multiple arrays can use the general decoder without any restrictions.
    const EDGE: usize = 512;
    if body.len() < 2 * EDGE {
        return None;
    }
    let open = body[..EDGE].iter().position(|&c| c == b'[')?;
    let close = body.len()
        - 1
        - body[body.len() - EDGE..]
            .iter()
            .rev()
            .position(|&c| c == b']')?;
    let mut envelope = [0; 2 * EDGE];
    let end = open + 1 + (body.len() - close);
    envelope[..=open].copy_from_slice(&body[..=open]);
    envelope[open + 1..end].copy_from_slice(&body[close..]);

    // Parse the original fields with the candidate array reduced to []. A
    // bracket may belong to a string, nested object or ignored field. Only
    // decode UUIDs if Serde borrowed these exact bytes for the events field.
    let header: EventRequest<&RawValue> = serde_json::from_slice(&envelope[..end]).ok()?;
    if !std::ptr::eq(header.events.get().as_bytes(), &envelope[open..open + 2]) {
        return None;
    }
    let mut values = &body[open + 1..=close];
    let mut events = Vec::with_capacity(values.len() / 39);
    loop {
        // A quoted 36-byte UUID and a comma or closing bracket. UUID
        // validation also rules out control bytes, quotes and escapes.
        let (item, rest) = values.split_at_checked(39)?;
        if item[0] != b'"' || item[37] != b'"' {
            return None;
        }
        events.push(Uuid::parse_hyphenated(&item[1..37]).ok()?);
        match item[38] {
            b',' => values = rest.strip_prefix(b" ").unwrap_or(rest),
            b']' if rest.is_empty() => break,
            _ => return None,
        }
    }
    Some(EventRequest {
        pipeline: header.pipeline,
        service: header.service,
        meta: header.meta,
        events,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_all_uuid_forms_and_json_escapes() {
        let id = Uuid::from_u128(0x7b074f61_91d6_44f6_88ee_838a324668b2);
        let json = format!(
            r#"{{"pipeline":"p","service":"s","events":["{id}","{}","{}","{}","{}","{}"]}}"#,
            id.simple(),
            id.braced(),
            id.urn(),
            id.to_string().to_ascii_uppercase(),
            id.to_string().replace('-', r"\u002d")
        );
        let request = parse(json.as_bytes()).unwrap();
        assert_eq!(request.events, vec![id; 6]);
    }

    #[test]
    fn rejects_non_strings_and_invalid_bytes_instead_of_admitting_partial_data() {
        let json = |value: &str| {
            format!(
                r#"{{"pipeline":"p","service":"s","events":["{}",{value}]}}"#,
                Uuid::nil()
            )
        };
        // Reject both binary and textual UUIDs represented as JSON arrays.
        let array = format!("[{}]", ["48"; 32].join(","));
        let binary = format!("[{}]", ["0"; 16].join(","));
        for value in [
            &array[..],
            &binary[..],
            "null",
            r#""\ud800""#,
            r#""invalid""#,
        ] {
            assert!(parse(json(value).as_bytes()).is_err());
        }
        let mut bytes = json(&format!(r#""{}""#, Uuid::nil())).into_bytes();
        let last_digit = bytes.len() - 4;
        bytes[last_digit] = 0xff;
        assert!(parse(&bytes).is_err());
    }

    fn array() -> String {
        (0..37)
            .map(|n| format!(r#""{}""#, Uuid::from_u128(n)))
            .collect::<Vec<_>>()
            .join(",")
    }

    #[test]
    fn compact_and_general_decoders_agree_on_complete_requests() {
        for events in [array(), array().replace(',', ", ")] {
            let json =
                format!(r#"{{"events":[{events}],"service":"s","meta":{{}},"pipeline":"\u0070"}}"#);
            let expected: EventRequest = serde_json::from_str(&json).unwrap();
            assert_eq!(compact(json.as_bytes()).unwrap(), expected);
            assert_eq!(parse(json.as_bytes()).unwrap(), expected);
        }
    }

    #[test]
    fn unrelated_arrays_and_brackets_never_substitute_for_events() {
        let ids = array();
        for json in [
            format!(r#"{{"pipeline":"p","service":"s","extra":[{ids}],"events":null}}"#),
            format!(r#"{{"pipeline":"p","service":"s","extra":{{"events":[{ids}]}},"events":[]}}"#),
            format!(r#"{{"pipeline":"[p]","service":"s","events":[{ids}]}}"#),
            format!(r#"{{"pipeline":"p","service":"s","meta":{{"x":[{ids}]}},"events":[]}}"#),
            format!(r#"{{"pipeline":"p","service":"s","events":[{ids}],"events":[]}}"#),
            format!(r#"{{"pipeline":"p","service":"s","events":[{ids}]}}false"#),
            format!(r#"{{"pipeline":"p","service":"s","events":[{ids},]}}"#),
            format!(
                r#"{{"pipeline":"p","service":"s","events":[{}]}}"#,
                ids.replace('-', r"\u002d")
            ),
        ] {
            let bytes = json.as_bytes();
            assert!(compact(bytes).is_none());
            assert_eq!(parse(bytes).ok(), serde_json::from_slice(bytes).ok());
        }
    }

    #[test]
    fn accelerated_uuid_validation_matches_the_general_parser() {
        let original = *b"7B074F61-91d6-44F6-88ee-838a324668b2";
        for i in 0..original.len() {
            for byte in 0..=u8::MAX {
                let mut input = original;
                input[i] = byte;
                assert_eq!(
                    Uuid::parse_hyphenated(input).ok(),
                    Uuid::try_parse_ascii(&input).ok(),
                    "position {i}, byte {byte}"
                );
            }
        }
    }

    #[test]
    fn changing_a_byte_anywhere_in_a_batch_matches_serde() {
        let mut json =
            format!(r#"{{"pipeline":"p","service":"s","events":[{}]}}"#, array()).into_bytes();
        for offset in 0..json.len() {
            let original = json[offset];
            json[offset] = [0, 255, b'\\', b'"', b',', b'F', b']'][offset % 7];
            let result = parse(&json).map_err(|e| (e.line(), e.column()));
            let reference = serde_json::from_slice(&json).map_err(|e| (e.line(), e.column()));
            assert_eq!(result, reference, "byte {}", offset);
            json[offset] = original;
        }
    }
}
