use crate::pipeline::Pipeline;
use crossbeam_channel::{bounded, tick, Receiver, Sender};
use std::collections::{HashMap, VecDeque};
use std::thread;
use std::time::{Duration, Instant};
use uuid::Uuid;

const MAX_CHANNEL_BUFFER: usize = 1_000_000;
const WARMUP_COMPLETIONS: usize = 3;

pub struct EventBatch {
    pub service_mask: u32,
    pub events: Vec<u128>,
}

struct Expiry {
    id: u128,
    first_seen: Duration,
    warming_up: bool,
}

#[derive(Default)]
struct Counts {
    added: usize,
    updated: usize,
    completed: usize,
    expired: usize,
    incomplete: usize,
    suppressed: usize,
}

struct Tracker {
    window: Duration,
    required: u32,
    seen: HashMap<u128, u32>,
    // The single consumer assigns monotonic times. Every ID has exactly one
    // entry and updates never extend its deadline, so only the front can be due.
    expiry: VecDeque<Expiry>,
    warmup_remaining: usize,
    counts: Counts,
}

impl Tracker {
    fn new(window: Duration, required: u32) -> Self {
        Self {
            window,
            required,
            seen: HashMap::new(),
            expiry: VecDeque::new(),
            warmup_remaining: WARMUP_COMPLETIONS,
            counts: Counts::default(),
        }
    }

    // Returns the observed mask exactly once, on the transition to complete.
    // Keep completed IDs until expiry so duplicates and optional services
    // cannot start a second, apparently incomplete event.
    fn observe(&mut self, now: Duration, id: u128, service: u32) -> Option<u32> {
        let seen = self.seen.entry(id).or_default();
        if *seen == 0 {
            self.expiry.push_back(Expiry {
                id,
                first_seen: now,
                warming_up: now < self.window && self.warmup_remaining > 0,
            });
            self.counts.added += 1;
        } else {
            self.counts.updated += 1;
            if *seen & self.required == self.required {
                return None;
            }
        }
        *seen |= service;
        if *seen & self.required != self.required {
            return None;
        }

        self.warmup_remaining = self.warmup_remaining.saturating_sub(1);
        self.counts.completed += 1;
        Some(*seen)
    }

    fn expire(&mut self, now: Duration, mut report_missing: impl FnMut(u128, u32)) {
        while let Some(event) = self.expiry.front() {
            if now - event.first_seen < self.window {
                break;
            }
            let event = self.expiry.pop_front().unwrap();
            let seen = self.seen.remove(&event.id).unwrap();
            self.counts.expired += 1;
            if seen & self.required != self.required {
                // Decide eligibility at first sight. Warming up later cannot
                // retroactively make a partial startup event a legitimate loss.
                if event.warming_up {
                    self.counts.suppressed += 1;
                } else {
                    self.counts.incomplete += 1;
                    report_missing(event.id, seen);
                }
            }
        }
    }
}

pub fn start(pipeline: Pipeline) -> Sender<EventBatch> {
    let (send, recv) = bounded(MAX_CHANNEL_BUFFER);
    thread::spawn(move || process(pipeline, recv));
    send
}

fn process(pipeline: Pipeline, recv: Receiver<EventBatch>) {
    let start = Instant::now();
    let mut tracker = Tracker::new(
        Duration::from_secs(pipeline.max_seconds_to_reach_end),
        pipeline.required_services_mask(),
    );
    let ticker = tick(Duration::from_secs(1));
    loop {
        let batch = select! {
            recv(recv) -> msg => match msg {
                Ok(batch) => Some(batch),
                Err(_) => break,
            },
            recv(ticker) -> _ => None,
        };
        // Check deadlines before applying the next batch, even between ticks.
        let now = start.elapsed();
        tracker.expire(now, |id, seen| {
            let missing: Vec<_> = pipeline
                .services
                .iter()
                .enumerate()
                .filter(|(index, service)| service.required && seen & (1 << index) == 0)
                .map(|(_, service)| service.name.as_str())
                .collect();
            info!(
                "event id {} did not complete pipeline {:?} : {:#034b} missing {:?}",
                Uuid::from_u128(id),
                pipeline.name,
                seen,
                missing
            );
        });

        if let Some(batch) = batch {
            for id in batch.events {
                if let Some(seen) = tracker.observe(now, id, batch.service_mask) {
                    info!(
                        "event id {} completed pipeline {:?} : {:#034b}",
                        Uuid::from_u128(id),
                        pipeline.name,
                        seen
                    );
                }
            }
        } else {
            let c = std::mem::take(&mut tracker.counts);
            if c.expired + c.added + c.updated > 0 {
                info!("pipeline {:?}: added {}, updated {}, completed {}, expired {}, incomplete {}, suppressed {}",
                    pipeline.name, c.added, c.updated, c.completed, c.expired, c.incomplete, c.suppressed);
            }
        }
    }
}

#[cfg(test)]
mod tests;
