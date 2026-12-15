use crate::pipeline::Pipeline;
use std::fmt;
use std::io::Write;
use uuid::Uuid;
use uuid_simd::{format_hyphenated, AsOut, AsciiCase};

// Keep a separate buffer per processor. Formatting under stdout's shared
// lock would serialize unrelated pipelines. Bound the work between writes
// even when an expiry tick reports an entire window's worth of losses.
const CHUNK: usize = 64 * 1024;

pub(super) struct EventIds<'a>(pub(super) &'a [Uuid]);

impl fmt::Display for EventIds<'_> {
    fn fmt(&self, target: &mut fmt::Formatter<'_>) -> fmt::Result {
        // Keep the normal formatter for tiny lists.
        if self.0.len() < 4 {
            return fmt::Debug::fmt(self.0, target);
        }
        const IDS: usize = 64;
        // The normal UUID list is "[id, id, ...]". Submit a group of IDs
        // at a time to the logger, preserving a single record per batch.
        let mut text = [[0; 38]; IDS];
        target.write_str("[")?;
        for (index, group) in self.0.chunks(IDS).enumerate() {
            if index > 0 {
                target.write_str(", ")?;
            }
            for (slot, id) in text.iter_mut().zip(group) {
                let (uuid, separator) = slot.split_first_chunk_mut::<36>().unwrap();
                let _ = format_hyphenated(id.as_bytes(), uuid.as_out(), AsciiCase::Lower);
                separator.copy_from_slice(b", ");
            }
            let ids = &text.as_flattened()[..group.len() * 38 - 2];
            target.write_str(std::str::from_utf8(ids).map_err(|_| fmt::Error)?)?;
        }
        target.write_str("]")
    }
}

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
            // Reserve before growing the window. A long-lived allocation at
            // the top of the heap during the first loss burst can pin freed
            // pages below it. Allow room for one typical line past CHUNK.
            bytes: Vec::with_capacity(CHUNK + 256),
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

    pub(super) fn completion(&mut self, id: Uuid, mask: u32) {
        // Tracking and metrics are independent of the volume of success logs.
        if self.pipeline.log_completions {
            self.line(id, mask);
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
    fn metadata_lists_match_uuid_debug_output_at_every_group_boundary() {
        let mut ids = vec![Uuid::nil(), Uuid::max(), Uuid::nil()];
        ids.extend(
            (0..13_000_u128).map(|n| {
                Uuid::from_u128(n.wrapping_mul(0xdee0_deed_c8b4_80ee_880a_1574_e973_1635))
            }),
        );
        for len in (0..=132).chain([4096, 5000, 12_999, 13_000]) {
            let batch = &ids[..len];
            assert_eq!(EventIds(batch).to_string(), format!("{batch:?}"));
        }
    }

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
