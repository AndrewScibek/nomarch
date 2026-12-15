//! Reuse the Prometheus text for individual pipeline samples. Registration
//! fixes the label, type and bucket boundaries. Process metrics bypass this
//! cache and the event handler and processors never take its lock.

use prometheus::{
    core::Collector, proto::Metric, Encoder, Gauge, Histogram, IntCounter, IntGauge, TextEncoder,
};
use std::{collections::BTreeMap, io::Write, sync::Arc};

pub(super) const MAX_CACHED_BYTES: usize = 1024 * 1024;

pub(super) enum Input {
    Counter(IntCounter),
    Gauge(IntGauge),
    Histogram(Histogram),
    Setting(Gauge),
}

#[derive(Clone, Copy, PartialEq)]
enum Value {
    Scalar(f64),
    Batches(u64),
    Fixed,
}

impl Input {
    fn current(&self) -> Value {
        match self {
            Self::Counter(c) => Value::Scalar(c.get() as f64),
            Self::Gauge(g) => Value::Scalar(g.get() as f64),
            // Histograms only accumulate. A change to the sum or any
            // bucket also increments the observation count.
            Self::Histogram(h) => Value::Batches(h.get_sample_count()),
            Self::Setting(_) => Value::Fixed,
        }
    }

    fn published(&self, metric: &Metric) -> Value {
        match self {
            Self::Counter(_) => Value::Scalar(metric.get_counter().get_value()),
            Self::Gauge(_) => Value::Scalar(metric.get_gauge().get_value()),
            Self::Histogram(_) => Value::Batches(metric.get_histogram().get_sample_count()),
            Self::Setting(_) => Value::Fixed,
        }
    }

    fn collector(&self) -> &dyn Collector {
        match self {
            Self::Counter(c) => c,
            Self::Gauge(g) => g,
            Self::Histogram(h) => h,
            Self::Setting(g) => g,
        }
    }
}

#[derive(Default)]
pub(super) struct Cache {
    // Match Registry::gather's order by family name and sole label value.
    families: BTreeMap<String, BTreeMap<Arc<str>, Sample>>,
    last_len: usize,
}

impl Cache {
    pub(super) fn insert(&mut self, pipeline: Arc<str>, input: Input) {
        let name = input.collector().desc()[0].fq_name.clone();
        self.families.entry(name).or_default().insert(
            pipeline,
            Sample {
                input,
                encoded: None,
            },
        );
    }

    pub(super) fn render(&mut self, encoder: &TextEncoder) -> prometheus::Result<Vec<u8>> {
        // Reserve room for the Linux process collector's seven samples.
        let mut body = Vec::with_capacity(self.last_len + 1536);
        let mut scratch = Vec::new();
        for family in self.families.values_mut() {
            for (index, sample) in family.values_mut().enumerate() {
                sample.append(encoder, &mut body, &mut scratch, index == 0)?;
            }
        }
        self.last_len = body.len().min(MAX_CACHED_BYTES);
        Ok(body)
    }

    #[cfg(test)]
    pub(super) fn retained(&self) -> usize {
        self.families
            .values()
            .flat_map(|f| f.values())
            .filter_map(|sample| sample.encoded.as_ref())
            .map(|entry| entry.bytes.len())
            .sum()
    }
}

struct Sample {
    input: Input,
    encoded: Option<Encoded>,
}

struct Encoded {
    value: Value,
    first: bool,
    bytes: Box<[u8]>,
}

impl Encoded {
    // A scalar row ends with the escaped label, a space and a number.
    // Fall back to the encoder if that format changes.
    fn scalar_prefix(&self) -> Option<&[u8]> {
        let space = memchr::memrchr(b' ', &self.bytes)?;
        let prefix = &self.bytes[..=space];
        prefix.ends_with(b"} ").then_some(prefix)
    }
}

impl Sample {
    fn append(
        &mut self,
        encoder: &TextEncoder,
        body: &mut Vec<u8>,
        scratch: &mut Vec<u8>,
        first: bool,
    ) -> prometheus::Result<()> {
        let start = body.len();
        let value = if let Some(old) = self.encoded.as_ref().filter(|entry| entry.first == first) {
            let current = self.input.current();
            if current == old.value {
                body.extend_from_slice(&old.bytes);
                if body.len() > MAX_CACHED_BYTES {
                    self.encoded = None;
                }
                return Ok(());
            }
            match (current, old.scalar_prefix()) {
                (Value::Scalar(number), Some(prefix)) => {
                    body.extend_from_slice(prefix);
                    writeln!(body, "{}", number)?;
                    current
                }
                _ => self.encode(encoder, body, scratch, first)?,
            }
        } else {
            self.encode(encoder, body, scratch, first)?
        };
        self.encoded = (body.len() <= MAX_CACHED_BYTES).then(|| Encoded {
            value,
            first,
            bytes: body[start..].into(),
        });
        Ok(())
    }

    fn encode(
        &self,
        encoder: &TextEncoder,
        body: &mut Vec<u8>,
        scratch: &mut Vec<u8>,
        first: bool,
    ) -> prometheus::Result<Value> {
        let families = self.input.collector().collect();
        scratch.clear();
        encoder.encode(&families, scratch)?;
        let mut bytes = scratch.as_slice();
        // Every pipeline has identical HELP and TYPE lines for a family.
        // Keep them on the first sample only.
        if !first {
            while bytes.starts_with(b"#") {
                let end = memchr::memchr(b'\n', bytes).expect("newline after metric descriptor");
                bytes = &bytes[end + 1..];
            }
        }
        body.extend_from_slice(bytes);
        // Save what was actually encoded. The processor may already
        // have published another update during encoding.
        Ok(self.input.published(&families[0].get_metric()[0]))
    }
}
