use crate::pipeline::Pipeline;
use std::io::Write;
use uuid::Uuid;
use uuid_simd::{format_hyphenated, AsOut, AsciiCase};

// Keep a separate buffer per processor. Formatting under stdout's shared
// lock would serialize unrelated pipelines. Bound the work between writes
// even when an expiry tick reports an entire window's worth of losses.
const CHUNK: usize = 64 * 1024;

// A prime slot count lets any bit distinguish two otherwise equal masks.
// Always compare the entire mask before reusing a line.
const SUFFIXES: usize = 7;
#[derive(Default)]
struct Suffix {
    mask: Option<u32>,
    text: Vec<u8>,
}

pub(super) struct Reports<'a, W> {
    pipeline: &'a Pipeline,
    required: u32,
    complete: String,
    incomplete: String,
    quoted_names: Vec<String>,
    sink: W,
    bytes: Vec<u8>,
    second: Option<i64>,
    prefix: Vec<u8>,
    suffixes: [Suffix; SUFFIXES],
}

// Format four bytes in display order. All 32 positions, including the
// leading zeroes, are part of the existing report format.
fn mask_digits(mask: u32) -> [u8; 32] {
    const BITS: [[u8; 8]; 256] = {
        let mut table = [[b'0'; 8]; 256];
        let mut value = 0;
        while value < 256 {
            let mut bit = 0;
            while bit < 8 {
                table[value][7 - bit] += ((value >> bit) & 1) as u8;
                bit += 1;
            }
            value += 1;
        }
        table
    };
    let mut digits = [0; 32];
    for (chunk, byte) in digits
        .as_chunks_mut::<8>()
        .0
        .iter_mut()
        .zip(mask.to_be_bytes())
    {
        *chunk = BITS[byte as usize];
    }
    digits
}

impl<'a, W: Write> Reports<'a, W> {
    pub(super) fn new(pipeline: &'a Pipeline, sink: W) -> Self {
        Self {
            pipeline,
            required: pipeline.required_services_mask(),
            complete: format!(" completed pipeline {:?} : 0b", pipeline.name),
            incomplete: format!(" did not complete pipeline {:?} : 0b", pipeline.name),
            quoted_names: pipeline
                .services
                .iter()
                .map(|s| format!("{:?}", s.name))
                .collect(),
            sink,
            // Reserve before growing the window. A long-lived allocation at
            // the top of the heap during the first loss burst can pin freed
            // pages below it. Allow room for one typical line past CHUNK.
            bytes: Vec::with_capacity(CHUNK + 256),
            second: None,
            prefix: Vec::new(),
            suffixes: Default::default(),
        }
    }

    // Keep cold formatting work out of the common cache-hit path in line().
    #[inline(never)]
    fn format_suffix(&mut self, mask: u32, slot: usize) {
        let mut missing = self.required & !mask;
        let prefix = if missing == 0 {
            &self.complete
        } else {
            &self.incomplete
        };
        let cached = &mut self.suffixes[slot];
        let digits = mask_digits(mask);
        if let Some(prev) = cached.mask.replace(mask) {
            if self.required & !prev == missing {
                // An optional worker changed the mask but the list of
                // required names in this slot is still correct.
                cached.text[prefix.len()..prefix.len() + 32].copy_from_slice(&digits);
                return;
            }
        }
        cached.text.clear();
        cached.text.extend_from_slice(prefix.as_bytes());
        cached.text.extend_from_slice(&digits);
        if missing != 0 {
            cached.text.extend_from_slice(b" missing [");
            loop {
                let index = missing.trailing_zeros() as usize;
                cached
                    .text
                    .extend_from_slice(self.quoted_names[index].as_bytes());
                missing &= missing - 1;
                if missing == 0 {
                    break;
                }
                cached.text.extend_from_slice(b", ");
            }
            cached.text.push(b']');
        }
        cached.text.push(b'\n');
    }

    pub(super) fn completion(&mut self, id: Uuid, mask: u32) {
        // Tracking and metrics are independent of the volume of success logs.
        if self.pipeline.log_completions {
            self.line(id, mask);
        }
    }

    #[inline(never)]
    fn stamp(&mut self) {
        let now = jiff::Timestamp::now();
        if self.second != Some(now.as_second()) {
            self.prefix.clear();
            write!(self.prefix, "[{now:.0} INFO  nomarch::processor] event id ").unwrap();
            self.second = Some(now.as_second());
        }
    }

    pub(super) fn line(&mut self, id: Uuid, mask: u32) {
        // Timestamp a chunk when its first line is ready. Every flush,
        // including the last one in a batch, starts a fresh clock sample.
        if self.bytes.is_empty() {
            self.stamp();
        }
        // Optional branches can alternate on consecutive lines. The mask
        // determines both the completion text and any missing service names.
        let slot = mask as usize % SUFFIXES;
        if self.suffixes[slot].mask != Some(mask) {
            self.format_suffix(mask, slot);
        }
        self.bytes.extend_from_slice(&self.prefix);
        let mut uuid = [0; 36];
        self.bytes.extend_from_slice(format_hyphenated(
            id.as_bytes(),
            uuid.as_out(),
            AsciiCase::Lower,
        ));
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
        assert!(pipeline.log_completions);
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

    #[test]
    fn varied_masks_match_the_original_debug_format_in_service_order() {
        use crate::pipeline::Service;
        let pipeline = Pipeline {
            name: "fan-out\n\"α\"\\beta".into(),
            max_seconds_to_reach_end: 2,
            max_tracked_events: None,
            log_completions: true,
            log_metadata: true,
            services: (0..32)
                .map(|i| Service {
                    name: format!("worker {i}\n\\\t\"🚀\u{0000}"),
                    required: i % 4 != 2,
                    children: Vec::new(),
                })
                .collect(),
        };
        let required = pipeline.required_services_mask();
        let mut reports = Reports::new(&pipeline, Vec::new());
        // Exercise the top bit, optional-only changes and different sets
        // of required names competing for the same cache slot.
        let masks = IntoIterator::into_iter([
            required,
            required | 0x444, // Optional bits 2, 6 and 10 add a multiple of 7.
            u32::MAX,
            required ^ 1,
            required ^ 8,
            required ^ 1,
            1 << 31,
            1,
            0,
        ])
        .chain((0_u32..4096).map(|i| i.wrapping_mul(0x9e3779b9)));
        for mask in masks {
            reports.line(Uuid::nil(), mask);
            reports.flush();
            let output = std::str::from_utf8(&reports.sink).unwrap();
            let names: Vec<_> = pipeline
                .services
                .iter()
                .enumerate()
                .filter(|(i, s)| s.required && mask & (1 << i) == 0)
                .map(|(_, s)| s.name.as_str())
                .collect();
            let expected = if names.is_empty() {
                format!(" completed pipeline {:?} : {mask:#034b}\n", pipeline.name)
            } else {
                format!(
                    " did not complete pipeline {:?} : {mask:#034b} missing {names:?}\n",
                    pipeline.name
                )
            };
            assert!(output.ends_with(&expected), "{:#034b}: {}", mask, output);
            assert_eq!(output.lines().count(), 1);
            reports.sink.clear();
        }
    }

    #[test]
    fn quiet_successes_still_count_and_expired_losses_still_name_the_missing_service() {
        use super::super::Tracker;
        use std::time::Duration;
        let pipeline: Pipeline = serde_json::from_str(
            r#"{
            "name":"p","max_seconds_to_reach_end":1,"log_completions":false,
            "services":[
                {"name":"a","required":true,"children":["b"]},
                {"name":"b","required":true,"children":[]}
            ]}"#,
        )
        .unwrap();
        let mut reports = Reports::new(&pipeline, Vec::new());
        let window = Duration::from_secs(1);
        let mut tracker = Tracker::new(window, pipeline.required_services_mask());
        let success = Uuid::from_u128(1);
        let loss = Uuid::from_u128(2);
        for (ids, service) in [(vec![success, loss], 1), (vec![success, success], 2)] {
            tracker.observe_batch(window, ids, service, |id, mask| {
                reports.completion(id, mask)
            });
        }
        tracker.expire(window * 2, |id, mask| reports.line(id, mask));
        reports.flush();
        assert_eq!(tracker.counts.completed, 1);
        assert_eq!(tracker.counts.incomplete, 1);
        assert_eq!(tracker.counts.expired, 2);
        let output = String::from_utf8(reports.sink).unwrap();
        assert_eq!(output.lines().count(), 1);
        assert!(output.contains(&format!("{loss} did not complete")));
        assert!(output.contains(r#"missing ["b"]"#));
    }
}
