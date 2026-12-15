use crate::pipeline::Pipeline;
use std::io::Write;
use uuid::Uuid;

// Keep a separate buffer per processor. Formatting under stdout's shared
// lock would serialize unrelated pipelines. Bound the work between writes
// even when an expiry tick reports an entire window's worth of losses.
const CHUNK: usize = 64 * 1024;

// A prime number of slots lets optional bits anywhere in a 32-bit mask
// change the slot. Always compare the whole mask before reusing its text.
const SUFFIXES: usize = 7;
#[derive(Default)]
struct Suffix {
    mask: Option<u32>,
    text: Vec<u8>,
}

pub(super) struct Reports<'a, W> {
    pipeline: &'a Pipeline,
    required: u32,
    missing: Vec<&'a str>,
    sink: W,
    bytes: Vec<u8>,
    second: Option<i64>,
    prefix: Vec<u8>,
    suffixes: [Suffix; SUFFIXES],
}

impl<'a, W: Write> Reports<'a, W> {
    pub(super) fn new(pipeline: &'a Pipeline, sink: W) -> Self {
        Self {
            pipeline,
            required: pipeline.required_services_mask(),
            missing: Vec::new(),
            sink,
            bytes: Vec::new(),
            second: None,
            prefix: Vec::new(),
            suffixes: Default::default(),
        }
    }

    fn format_suffix(&mut self, mask: u32, slot: usize) {
        let cached = &mut self.suffixes[slot];
        cached.mask = Some(mask);
        cached.text.clear();
        if mask & self.required == self.required {
            writeln!(
                cached.text,
                " completed pipeline {:?} : {mask:#034b}",
                self.pipeline.name
            )
            .unwrap();
        } else {
            self.missing.clear();
            self.missing.extend(
                self.pipeline
                    .services
                    .iter()
                    .enumerate()
                    .filter(|(index, service)| service.required && mask & (1 << index) == 0)
                    .map(|(_, service)| service.name.as_str()),
            );
            writeln!(
                cached.text,
                " did not complete pipeline {:?} : {mask:#034b} missing {:?}",
                self.pipeline.name, self.missing
            )
            .unwrap();
        }
    }

    pub(super) fn line(&mut self, id: Uuid, mask: u32) {
        // Timestamp a chunk when its first line is ready. Every flush,
        // including the last one in a batch, starts a fresh clock sample.
        if self.bytes.is_empty() {
            let now = jiff::Timestamp::now();
            if self.second != Some(now.as_second()) {
                self.prefix.clear();
                write!(self.prefix, "[{now:.0} INFO  nomarch::processor] event id ").unwrap();
                self.second = Some(now.as_second());
            }
        }
        // Optional branches can alternate on consecutive lines. The mask
        // determines both the completion text and any missing service names.
        let slot = mask as usize % SUFFIXES;
        if self.suffixes[slot].mask != Some(mask) {
            self.format_suffix(mask, slot);
        }
        self.bytes.extend_from_slice(&self.prefix);
        let mut uuid = Uuid::encode_buffer();
        self.bytes
            .extend_from_slice(id.hyphenated().encode_lower(&mut uuid).as_bytes());
        self.bytes.extend_from_slice(&self.suffixes[slot].text);
        if self.bytes.len() >= CHUNK {
            self.flush();
        }
    }

    pub(super) fn flush(&mut self) {
        if !self.bytes.is_empty() {
            // Keep reporting best-effort like env_logger. Never retain an
            // unbounded backlog if the output stream fails.
            let _ = self.sink.write_all(&self.bytes);
            self.bytes.clear();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn changing_masks_and_chunk_boundaries_preserve_every_line() {
        let pipeline: Pipeline = serde_json::from_str(
            r#"{
            "name":"example","max_seconds_to_reach_end":1,"services":[
                {"name":"a","required":true,"children":[]},
                {"name":"b","required":true,"children":[]},
                {"name":"c","required":false,"children":[]},
                {"name":"d","required":false,"children":[]}
            ]}"#,
        )
        .unwrap();
        let mut reports = Reports::new(&pipeline, Vec::new());
        // 1 and 8 collide, as do 3 and 10. Exercise eviction across chunks.
        let masks = [3, 3, 1, 2, 2, 7, 8, 10];
        for i in 0..1800 {
            reports.line(Uuid::from_u128(i as u128), masks[i % masks.len()]);
        }
        assert!(!reports.sink.is_empty());
        assert!(reports.bytes.len() < CHUNK);
        reports.flush();
        let output = String::from_utf8(reports.sink).unwrap();
        let lines: Vec<_> = output.lines().collect();
        assert_eq!(lines.len(), 1800);
        for (i, line) in lines.iter().enumerate() {
            let (timestamp, record) = line.split_once(" INFO  nomarch::processor] ").unwrap();
            assert!(timestamp
                .strip_prefix('[')
                .unwrap()
                .parse::<jiff::Timestamp>()
                .is_ok());
            let mask = masks[i % masks.len()];
            let id = Uuid::from_u128(i as u128);
            let expected = match mask {
                1 | 2 | 10 => format!(
                    "event id {id} did not complete pipeline \"example\" : {mask:#034b} missing {:?}",
                    [if mask == 1 { "b" } else { "a" }]
                ),
                8 => format!(
                    "event id {id} did not complete pipeline \"example\" : {mask:#034b} missing [\"a\", \"b\"]"
                ),
                _ => format!("event id {id} completed pipeline \"example\" : {mask:#034b}"),
            };
            assert_eq!(record, expected);
        }
    }
}
