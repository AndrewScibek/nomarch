mod reports;

use crate::metrics::PipelineMetrics;
use crate::pipeline::Pipeline;
use crossbeam_channel::{bounded, tick, Receiver, Sender};
use std::collections::{HashMap, HashSet, VecDeque};
use std::thread;
use std::time::{Duration, Instant};
use uuid::Uuid;

// Crossbeam reserves slots for EventBatch values up front, even when idle.
// Each occupied slot also owns heap buffers for UUIDs and metadata. Limiting
// slots bounds queued requests separately from IDs in the tracking window.
const MAX_CHANNEL_BUFFER: usize = 64;
const WARMUP_COMPLETIONS: usize = 3;

pub struct EventBatch {
    pub admission: Option<tokio::sync::oneshot::Sender<bool>>,
    pub service_mask: u32,
    pub events: Vec<Uuid>,
    pub meta: HashMap<String, Vec<String>>,
}

// A one-ID request needs its own expiry record. Keeping seconds and the
// nanosecond remainder separately removes Duration's trailing padding and
// lets the count and warmup flag share it (16 bytes per record on 64-bit).
struct Expiry {
    seconds: u64,
    nanos: u32,
    count: u16,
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

/// Each live UUID appears once in the lookup table and once in arrival order.
/// This second copy buys ordered expiry without a scan of the lookup table.
/// At batch boundaries, the sum of expiry counts equals ids.len() and seen.len().
///
/// For example, [A, B, A] followed by [B, C] stores [A, B, C] with counts
/// [2, 1]. Only the first two IDs expire when the first group's window closes.
struct Tracker {
    window: Duration,
    required: u32,
    seen: HashMap<Uuid, u32>,
    // The single consumer assigns monotonic times. Every ID has exactly one
    // entry and updates never extend its deadline, so only the front can be due.
    expiry: VecDeque<Expiry>,
    ids: VecDeque<Uuid>,
    // IDs still waiting for required services, including warmup IDs.
    pending: usize,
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
            ids: VecDeque::new(),
            pending: 0,
            warmup_remaining: WARMUP_COMPLETIONS,
            counts: Counts::default(),
        }
    }

    // The consumer owns the table, so checking and applying a batch cannot
    // race another producer. Only count distinct new IDs near the limit.
    fn fits(&self, ids: &[Uuid], limit: usize) -> bool {
        let available = limit.saturating_sub(self.seen.len());
        // The raw length is an upper bound on new IDs. In the common case
        // this skips both a second pass over the batch and a temporary set.
        if ids.len() <= available {
            return true;
        }
        if available == 0 {
            // At capacity the first unknown ID is enough to reject the batch.
            return ids.iter().all(|id| self.seen.contains_key(id));
        }
        let mut new = HashSet::new();
        for id in ids {
            if !self.seen.contains_key(id) && new.insert(id) && new.len() > available {
                return false;
            }
        }
        true
    }

    // Pack new IDs into one deque. Holding entire request vectors here
    // would pin separate allocations from every HTTP worker for the full window.
    fn observe_batch(
        &mut self,
        now: Duration,
        ids: Vec<Uuid>,
        service: u32,
        mut report_complete: impl FnMut(Uuid, u32),
    ) {
        let warming_up = now < self.window && self.warmup_remaining > 0;
        let before = self.ids.len();
        let observations = ids.len();
        let mut completed = 0;
        for id in ids {
            // Each validated service sets one nonzero bit. Zero therefore
            // marks a fresh entry without a separate contains_key lookup.
            let seen = self.seen.entry(id).or_default();
            if *seen == 0 {
                self.ids.push_back(id);
            } else if *seen & self.required == self.required {
                // Keep the completed mask until expiry. Removing it now would
                // let a retry schedule the same ID again and report a false loss.
                continue;
            }
            *seen |= service;
            if *seen & self.required == self.required {
                completed += 1;
                report_complete(id, *seen);
            }
        }
        // Deque growth counts only new IDs. Every other check-in, including
        // a repeat inside this batch, is an update. Apply totals once after
        // the loop so every new ID shares the batch's warmup snapshot.
        let count = self.ids.len() - before;
        self.counts.added += count;
        self.counts.updated += observations - count;
        self.counts.completed += completed;
        self.pending += count;
        self.pending -= completed;
        self.warmup_remaining = self.warmup_remaining.saturating_sub(completed);
        // Every valid HTTP batch fits in one u16 (512 KiB, at least 32
        // hex digits per UUID). Split larger internal batches without
        // truncating their length or changing their observation time.
        let mut remaining = count;
        while remaining > 0 {
            let chunk = remaining.min(u16::MAX as usize);
            self.expiry.push_back(Expiry {
                seconds: now.as_secs(),
                nanos: now.subsec_nanos(),
                warming_up,
                count: chunk as u16,
            });
            remaining -= chunk;
        }
    }

    fn expire(&mut self, now: Duration, mut report_missing: impl FnMut(Uuid, u32)) {
        // Compute the latest eligible observation once for the whole drain.
        // Subtraction also handles windows too large to add to an instant.
        let Some(cutoff) = now.checked_sub(self.window) else {
            return;
        };
        let cutoff = (cutoff.as_secs(), cutoff.subsec_nanos());
        // When a completed burst ages out in full, there are no loss reports
        // to emit and no younger IDs to preserve. Clear the table in one pass
        // instead of hashing every UUID again solely to remove it.
        if self.pending == 0
            && self
                .expiry
                .back()
                .is_some_and(|last| (last.seconds, last.nanos) <= cutoff)
        {
            self.counts.expired += self.ids.len();
            self.seen.clear();
            self.ids.clear();
            self.expiry.clear();
            return;
        }
        while let Some(batch) = self.expiry.front() {
            if (batch.seconds, batch.nanos) > cutoff {
                break;
            }
            let batch = self.expiry.pop_front().unwrap();
            let count = usize::from(batch.count);
            self.counts.expired += count;
            // Draining a deque prefix advances its head without copying the
            // survivors. Each ID pays for one removal over its entire window.
            for id in self.ids.drain(..count) {
                let seen = self.seen.remove(&id).unwrap();
                if seen & self.required != self.required {
                    self.pending -= 1;
                    if batch.warming_up {
                        self.counts.suppressed += 1;
                    } else {
                        self.counts.incomplete += 1;
                        report_missing(id, seen);
                    }
                }
            }
        }
    }

    // Shrinking can rehash live IDs or move the deque, so check once per tick.
    // Trigger above 4x occupancy and target 2x to avoid resizing on every
    // small fluctuation. The absolute thresholds spare small collections.
    fn trim(&mut self) {
        if self.seen.capacity() > 4096.max(self.seen.len() * 4) {
            self.seen.shrink_to(self.seen.len() * 2);
        }
        if self.ids.capacity() > 4096.max(self.ids.len() * 4) {
            self.ids.shrink_to(self.ids.len() * 2);
        }
        if self.expiry.capacity() > 1024.max(self.expiry.len() * 4) {
            self.expiry.shrink_to(self.expiry.len() * 2);
        }
    }
}

pub fn start(
    pipeline: Pipeline,
    metrics: PipelineMetrics,
) -> (Sender<EventBatch>, thread::JoinHandle<()>) {
    let (send, recv) = bounded(MAX_CHANNEL_BUFFER);
    let worker = thread::spawn(move || process(pipeline, recv, metrics));
    (send, worker)
}

fn process(pipeline: Pipeline, recv: Receiver<EventBatch>, metrics: PipelineMetrics) {
    let start = Instant::now();
    let mut tracker = Tracker::new(
        Duration::from_secs(pipeline.max_seconds_to_reach_end),
        pipeline.required_services_mask(),
    );
    let mut reports = reports::Reports::new(&pipeline, std::io::stdout());
    // Observe in thread-local storage and merge once per tick alongside counts.
    let batch_time = metrics.batch_time.local();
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
        tracker.expire(now, |id, seen| reports.line(id, seen));
        reports.flush();
        if let Some(batch) = batch {
            if let Some(limit) = pipeline.max_tracked_events {
                let accepted = tracker.fits(&batch.events, limit.get());
                // Sending the reply wakes the HTTP worker. Publish a rejection
                // first so a scrape after its 503 cannot miss this decision.
                if !accepted {
                    metrics.limit_rejected.inc();
                }
                if let Some(reply) = batch.admission {
                    let _ = reply.send(accepted);
                }
                if !accepted {
                    continue;
                }
            }
            let started = Instant::now();
            if !batch.meta.is_empty() {
                info!("event ids {:?} meta {:?}", batch.events, batch.meta);
            }
            tracker.observe_batch(now, batch.events, batch.service_mask, |id, seen| {
                reports.line(id, seen)
            });
            // Flush even a single completion before waiting for the next request.
            reports.flush();
            batch_time.observe(started.elapsed().as_secs_f64());
        } else {
            tracker.trim();
            let c = std::mem::take(&mut tracker.counts);
            if c.expired + c.added + c.updated > 0 {
                // Publish the existing per-tick counts in bulk. No shared
                // counters or label lookups in the per-UUID loops.
                batch_time.flush();
                metrics.added.inc_by(c.added as u64);
                metrics.updated.inc_by(c.updated as u64);
                metrics.completed.inc_by(c.completed as u64);
                metrics.expired.inc_by(c.expired as u64);
                metrics.incomplete.inc_by(c.incomplete as u64);
                metrics.suppressed.inc_by(c.suppressed as u64);
                metrics.tracked.set(tracker.seen.len() as i64);
                info!("pipeline {:?}: added {}, updated {}, completed {}, expired {}, incomplete {}, suppressed {}",
                    pipeline.name, c.added, c.updated, c.completed, c.expired, c.incomplete, c.suppressed);
            }
        }
    }
}

#[cfg(test)]
mod tests;
