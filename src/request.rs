use crate::MAX_BODY_BYTES;
use actix_web::{
    dev::Decompress,
    error::JsonPayloadError,
    http::header::{ContentLength, Header},
    mime, web, HttpMessage, HttpRequest, HttpResponse, ResponseError,
};
use futures_util::TryStreamExt;
use serde::{de::DeserializeOwned, Deserialize};
use serde_json::{json, value::RawValue};
use std::collections::HashMap;
use uuid::Uuid;
use uuid_simd::UuidExt;

mod metadata;
type Tags = HashMap<String, Vec<String>>;

#[derive(Deserialize, Debug, PartialEq)]
pub(super) struct EventRequest<T = Vec<Uuid>, M = Tags> {
    pub pipeline: String,
    pub service: String,
    #[serde(default)]
    pub meta: M,
    pub events: T,
}

pub(super) async fn read(
    request: &HttpRequest,
    payload: web::Payload,
    keep_metadata: bool,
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
    let body: &[u8] = if joined.is_empty() { &first } else { &joined };
    parse_for(body, keep_metadata).map_err(JsonPayloadError::Deserialize)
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

fn parse_for(body: &[u8], keep_metadata: bool) -> serde_json::Result<EventRequest> {
    if keep_metadata {
        return parse(body);
    }
    let checked = decode::<metadata::Validated>(body)?;
    Ok(EventRequest {
        pipeline: checked.pipeline,
        service: checked.service,
        meta: Tags::new(),
        events: checked.events,
    })
}

fn parse(body: &[u8]) -> serde_json::Result<EventRequest> {
    decode(body)
}

fn decode<M: Default + DeserializeOwned>(
    body: &[u8],
) -> serde_json::Result<EventRequest<Vec<Uuid>, M>> {
    match compact::<M>(body) {
        Some(request) => Ok(request),
        None => serde_json::from_slice(body),
    }
}

fn skip_whitespace(mut input: &[u8]) -> &[u8] {
    // JSON permits exactly these four bytes between tokens.
    while let [b' ' | b'\n' | b'\r' | b'\t', rest @ ..] = input {
        input = rest;
    }
    input
}

fn compact<M: Default + DeserializeOwned>(body: &[u8]) -> Option<EventRequest<Vec<Uuid>, M>> {
    // Bound the search and scratch copy. A small batch or large metadata
    // can use the general decoder without restrictions.
    const EDGE: usize = 512;
    if body.len() < 2 * EDGE {
        return None;
    }
    // A list of canonical UUIDs has no internal brackets. Search outwards
    // from the middle so arrays in metadata on either side stay intact.
    let open = memchr::memrchr(b'[', &body[..EDGE])?;
    let tail = body.len() - EDGE;
    let close = tail + memchr::memchr(b']', &body[tail..])?;
    let mut envelope = [0; 2 * EDGE];
    let end = open + 1 + (body.len() - close);
    envelope[..=open].copy_from_slice(&body[..=open]);
    envelope[open + 1..end].copy_from_slice(&body[close..]);

    // Parse the original fields with the candidate array reduced to []. A
    // bracket may belong to a string, nested object or ignored field. Only
    // decode UUIDs if Serde borrowed these exact bytes for the events field.
    let header: EventRequest<&RawValue, M> = serde_json::from_slice(&envelope[..end]).ok()?;
    if !std::ptr::eq(header.events.get().as_bytes(), &envelope[open..open + 2]) {
        return None;
    }
    let mut values = &body[open + 1..=close];
    let mut events = Vec::with_capacity(values.len() / 39);
    // Consume the common run of quoted UUIDs followed by commas. The
    // remainder starts at the first different layout or the last UUID.
    while let Some((item, rest)) = values.split_first_chunk::<39>() {
        if item[0] != b'"' || !item.ends_with(b"\",") {
            break;
        }
        events.push(Uuid::parse_hyphenated(&item[1..37]).ok()?);
        values = rest.strip_prefix(b" ").unwrap_or(rest);
    }
    finish_array(values, &mut events)?;
    Some(EventRequest {
        pipeline: header.pipeline,
        service: header.service,
        meta: header.meta,
        events,
    })
}

// Keep the variable-width loop separate from the common fixed-width run.
// Always require one more UUID, so a trailing comma cannot end the array.
#[inline(never)]
fn finish_array(mut values: &[u8], events: &mut Vec<Uuid>) -> Option<()> {
    loop {
        // UUID validation also rules out control bytes, quotes and escapes.
        let (item, rest) = skip_whitespace(values).split_at_checked(38)?;
        if item[0] != b'"' || item[37] != b'"' {
            return None;
        }
        events.push(Uuid::parse_hyphenated(&item[1..37]).ok()?);
        match skip_whitespace(rest) {
            [b',', rest @ ..] => values = rest,
            [b']'] => return Some(()),
            _ => return None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn compare_ignored_tags(body: &[u8]) {
        let expected = serde_json::from_slice::<EventRequest>(body)
            .map(|mut decoded| {
                decoded.meta.clear();
                decoded
            })
            .map_err(|e| (e.classify(), e.line(), e.column()));
        let actual = parse_for(body, false).map_err(|e| (e.classify(), e.line(), e.column()));
        assert_eq!(actual, expected);
    }

    #[test]
    fn discarding_tags_checks_every_string_and_preserves_error_positions() {
        for batch in [format!(r#""{}""#, Uuid::nil()), array()] {
            for meta in [
                r#"{}"#,
                r#"{"a":[],"b":["","x"],"a":["again"]}"#,
                r#"{"\u03bb":["\n","hello 🦆","\ud800\udc00"]}"#,
                r#"{"k":["bad\uD800"]}"#,
                r#"{"k":["x"],"k":["x",false]}"#,
                r#"{"k":["x",false],"k":["x"]}"#,
                r#"{"k":["ok",{}]}"#,
                r#"{"k":[["a"]]}"#,
                r#"{"k":[null]}"#,
                r#"{"k":"x"}"#,
                r#"{"k":null}"#,
                r#"{"a":["x"],"k":123.5}"#,
                r#"{"key\q":[]}"#,
                "[]",
                "null",
                "false",
                "0",
            ] {
                let fields = format!(r#""pipeline":"p","service":"s","events":[{batch}]"#);
                for body in [
                    format!("{{\n\"meta\":{meta},\n{fields}}}"),
                    format!("{{{fields},\n\"meta\":{meta}}}"),
                    format!(r#"["p","s",{meta},[{batch}]]"#),
                ] {
                    compare_ignored_tags(body.as_bytes());
                }
            }
        }
        let mut body = br#"{"pipeline":"p","service":"s","meta":{"k":["x"]},"events":[]}"#.to_vec();
        for i in 0..body.len() {
            let original = body[i];
            for byte in [0, 0x80, 0xff, b'"', b'\\', b'[', b']'] {
                body[i] = byte;
                compare_ignored_tags(&body);
            }
            body[i] = original;
        }
    }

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
    fn event_arrays_can_have_whitespace_and_neighboring_arrays() {
        let events = array();
        for separator in [",", ", ", ",\n    ", " \r\n,\t  "] {
            let body = events.replace(',', separator);
            for json in [
                format!(
                    r#"{{"pipeline":"[p]","meta":{{"job":["[old]","new"]}},"events":[{body}],"service":"s"}}"#
                ),
                format!(
                    r#"{{"events":[  {body}  ],"meta":{{"job":["[]"]}},"service":"s","pipeline":"p"}}"#
                ),
                format!(
                    r#"{{"other":[[1,2]],"pipeline":"p","events":[{body}],"service":"s","also":[[]]}}"#
                ),
            ] {
                let expected: EventRequest = serde_json::from_str(&json).unwrap();
                assert_eq!(compact(json.as_bytes()).unwrap(), expected);
            }
        }
    }

    #[test]
    fn invalid_separators_and_late_errors_still_report_the_original_location() {
        for bad in [
            "\u{000b}",
            "\u{000c}",
            "\u{00a0}",
            "\0",
            "//ignore\n",
            ",",
            "]",
        ] {
            for events in [
                format!("{bad}{}", array()),
                format!("{}\n{bad},\n{}", array(), array()),
                format!("{},\r\n{bad}{}", array(), array()),
                format!("{}\n{bad}", array()),
            ] {
                let json = format!(
                    r#"{{"pipeline":"p","events":[{events}],"service":"s","meta":{{"k":[]}}}}"#
                );
                let got = parse(json.as_bytes()).unwrap_err();
                let expected = serde_json::from_str::<EventRequest>(&json).unwrap_err();
                assert_eq!(got.to_string(), expected.to_string());
            }
        }
    }

    #[test]
    fn unrelated_arrays_and_brackets_never_substitute_for_events() {
        let ids = array();
        for json in [
            format!(r#"{{"pipeline":"p","service":"s","extra":[{ids}],"events":null}}"#),
            format!(r#"{{"pipeline":"p","service":"s","extra":{{"events":[{ids}]}},"events":[]}}"#),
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
            assert!(compact::<Tags>(bytes).is_none());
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
