use super::*;
use std::collections::HashSet;

fn seconds(n: u64) -> Duration {
    Duration::from_secs(n)
}

impl Tracker {
    fn observe(&mut self, now: Duration, id: u128, service: u32) -> Option<u32> {
        let mut completed = None;
        self.observe_batch(now, vec![Uuid::from_u128(id)], service, |_, mask| {
            completed = Some(mask)
        });
        completed
    }
}

fn expired(tracker: &mut Tracker, now: Duration) -> Vec<(u128, u32)> {
    let mut losses = vec![];
    tracker.expire(now, |id, mask| losses.push((id.as_u128(), mask)));
    losses
}

#[test]
fn completes_out_of_order_once_even_with_optional_and_retried_services() {
    let mut tracker = Tracker::new(seconds(10), 0b101);
    assert_eq!(tracker.observe(seconds(0), 42, 4), None);
    assert_eq!(tracker.observe(seconds(1), 42, 4), None);
    assert_eq!(tracker.observe(seconds(2), 42, 1), Some(5));
    assert_eq!(tracker.observe(seconds(3), 42, 2), None);
    assert_eq!(tracker.observe(seconds(4), 42, 1), None);
    assert_eq!(tracker.expiry.len(), 1);
    assert_eq!(tracker.counts.completed, 1);
    assert!(expired(&mut tracker, seconds(10)).is_empty());
    assert!(tracker.seen.is_empty());
}

#[test]
fn all_optional_pipeline_completes_on_first_observation() {
    let mut tracker = Tracker::new(seconds(10), 0);
    assert_eq!(tracker.observe(seconds(0), 1, 1 << 31), Some(1 << 31));
    assert_eq!(tracker.observe(seconds(1), 1, 1), None);
    assert!(expired(&mut tracker, seconds(10)).is_empty());
}

#[test]
fn updates_do_not_move_deadlines_or_expire_younger_ids() {
    let mut tracker = Tracker::new(seconds(10), 7);
    tracker.observe(seconds(10), 1, 1);
    tracker.observe(seconds(11), 2, 4);
    tracker.observe(seconds(19), 1, 2);
    assert!(expired(&mut tracker, seconds(20) - Duration::from_nanos(1)).is_empty());
    assert_eq!(expired(&mut tracker, seconds(20)), vec![(1, 3)]);
    assert_eq!(tracker.seen.len(), 1);
    // Reuse at the deadline starts a fresh window, without the old bits.
    assert_eq!(tracker.observe(seconds(20), 1, 4), None);
    assert_eq!(expired(&mut tracker, seconds(21)), vec![(2, 4)]);
    assert_eq!(expired(&mut tracker, seconds(30)), vec![(1, 4)]);
    assert!(tracker.seen.is_empty() && tracker.expiry.is_empty());
}

#[test]
fn only_distinct_completions_shorten_warmup_and_never_reclassify_startup_events() {
    let mut tracker = Tracker::new(seconds(10), 3);
    for id in [1, 1, 1, 2] {
        tracker.observe(seconds(0), id, 1);
        tracker.observe(seconds(0), id, 2);
    }
    tracker.observe(seconds(1), 4, 2);
    tracker.observe(seconds(2), 3, 1);
    tracker.observe(seconds(2), 3, 2);
    tracker.observe(seconds(3), 5, 2);
    assert_eq!(expired(&mut tracker, seconds(13)), vec![(5, 2)]);
    assert_eq!(tracker.counts.completed, 3);
    assert_eq!(tracker.counts.suppressed, 1);
    assert_eq!(tracker.counts.incomplete, 1);
}

#[test]
fn grace_ends_after_one_window_even_without_successes() {
    let mut tracker = Tracker::new(seconds(10), 3);
    tracker.observe(seconds(9), 1, 1);
    tracker.observe(seconds(10), 2, 1);
    assert_eq!(expired(&mut tracker, seconds(20)), vec![(2, 1)]);
    assert_eq!(tracker.counts.suppressed, 1);
}

#[test]
fn processor_exits_cleanly_when_senders_drop() {
    let (send, recv) = bounded(1);
    drop(send);
    process(
        Pipeline {
            name: "demo".into(),
            max_seconds_to_reach_end: 1,
            max_tracked_events: None,
            log_completions: true,
            log_metadata: true,
            services: vec![],
        },
        recv,
        PipelineMetrics::new(&prometheus::Registry::new(), "demo").unwrap(),
    );
}

#[test]
fn burst_capacity_is_released_even_with_survivors() {
    let mut tracker = Tracker::new(seconds(5), 3);
    for first in 0..2048 {
        let ids = (0..8).map(|n| Uuid::from_u128(first * 8 + n)).collect();
        tracker.observe_batch(seconds(0), ids, 1, |_, _| panic!());
    }
    tracker.observe(seconds(4), 20_000, 1);
    assert!(expired(&mut tracker, seconds(5)).is_empty());
    tracker.trim();
    assert_eq!(tracker.seen.len(), 1);
    assert_eq!(tracker.expiry.len(), 1);
    assert!(tracker.seen.capacity() < 4096);
    assert!(tracker.expiry.capacity() < 1024);
    assert_eq!(tracker.observe(seconds(6), 20_000, 2), Some(3));
    assert!(expired(&mut tracker, seconds(9)).is_empty());
    assert!(tracker.seen.is_empty() && tracker.expiry.is_empty());
}

#[test]
fn mixed_batches_only_schedule_new_ids() {
    let mut tracker = Tracker::new(seconds(1), 3);
    let a = Uuid::from_u128(1);
    let b = Uuid::from_u128(2);
    tracker.observe_batch(seconds(1), vec![a, a], 1, |_, _| panic!());
    let mut completed = vec![];
    tracker.observe_batch(Duration::from_millis(1500), vec![a, b, a, b], 2, |id, _| {
        completed.push(id)
    });
    assert_eq!(completed, vec![a]);
    assert_eq!(tracker.seen.len(), 2);
    assert!(expired(&mut tracker, seconds(2)).is_empty());
    assert_eq!(expired(&mut tracker, seconds(3)), vec![(2, 2)]);
}

#[test]
fn capacity_returns_at_expiry() {
    let mut tracker = Tracker::new(seconds(1), 1);
    tracker.observe(seconds(0), 1, 1);
    let next = [Uuid::from_u128(2)];
    assert!(!tracker.seen.fits(&next, 1));
    assert!(expired(&mut tracker, seconds(1)).is_empty());
    assert!(tracker.seen.fits(&next, 1));
}

#[test]
fn compact_expiry_preserves_nanoseconds_and_large_internal_batches() {
    assert!(std::mem::size_of::<Expiry>() <= 16);
    let mut tracker = Tracker::new(seconds(1), 3);
    let n = usize::from(u16::MAX) + 2;
    let ids = (0..n).map(|i| Uuid::from_u128(i as u128)).collect();
    let first = seconds(1) + Duration::from_nanos(999_999_999);
    tracker.observe_batch(first, ids, 1, |_, _| panic!());
    assert_eq!(tracker.expiry.len(), 2);
    assert_eq!(tracker.counts.added, n);
    assert_eq!(tracker.counts.updated, 0);
    let deadline = first + seconds(1);
    assert!(expired(&mut tracker, deadline - Duration::from_nanos(1)).is_empty());
    let losses = expired(&mut tracker, deadline);
    assert_eq!(losses.len(), n);
    assert!(losses.into_iter().eq((0..n).map(|i| (i as u128, 1))));
    assert_eq!(tracker.counts.expired, n);
    assert!(tracker.seen.is_empty());
}

#[test]
fn batch_counts_include_retries_and_preserve_startup_classification() {
    let mut tracker = Tracker::new(seconds(2), 1);
    let ids = [1, 2, 1, 3, 4, 2].map(Uuid::from_u128);
    let mut hits = Vec::new();
    tracker.observe_batch(seconds(0), ids.to_vec(), 1, |id, _| hits.push(id.as_u128()));
    assert_eq!(hits, [1, 2, 3, 4]);
    assert_eq!(tracker.warmup_remaining, 0);
    assert_eq!(tracker.counts.added, 4);
    assert_eq!(tracker.counts.updated, 2);
    assert_eq!(tracker.counts.completed, 4);
    tracker.observe(seconds(1), 5, 2);
    assert_eq!(expired(&mut tracker, seconds(3)), vec![(5, 2)]);
}

#[test]
fn fully_completed_expiry_respects_younger_ids_and_allows_reuse() {
    let mut tracker = Tracker::new(seconds(2), 3);
    for i in 0..3 {
        tracker.observe(seconds(i), i as u128, 2);
        tracker.observe(seconds(i), i as u128, 1);
    }
    assert_eq!(tracker.pending, 0);
    assert!(expired(&mut tracker, seconds(2)).is_empty());
    assert_eq!(tracker.seen.len(), 2);
    assert_eq!(tracker.counts.expired, 1);
    assert!(expired(&mut tracker, seconds(4)).is_empty());
    assert_eq!(tracker.counts.expired, 3);
    assert!(tracker.seen.is_empty() && tracker.expiry.is_empty());
    assert_eq!(tracker.observe(seconds(4), 0, 1), None);
    assert_eq!(tracker.pending, 1);
    assert_eq!(expired(&mut tracker, seconds(6)), [(0, 1)]);
    assert_eq!(tracker.pending, 0);
}

#[test]
fn a_full_drain_still_reports_losses_and_suppresses_warmup_ids() {
    let mut tracker = Tracker::new(seconds(2), 3);
    tracker.observe(seconds(0), 1, 1);
    for id in 2..=4 {
        tracker.observe(seconds(0), id, 1);
        tracker.observe(seconds(0), id, 2);
        tracker.observe(seconds(1), id, 1);
    }
    tracker.observe(seconds(1), 5, 2);
    assert_eq!(tracker.pending, 2);
    assert_eq!(expired(&mut tracker, seconds(3)), [(5, 2)]);
    assert_eq!(tracker.counts.suppressed, 1);
    assert_eq!(tracker.counts.expired, 5);
    assert_eq!(tracker.pending, 0);
}

#[test]
fn sliding_window_matches_a_reference_map_through_churn() {
    // Use plain timestamps and a separate insertion order as the oracle.
    // Non-aligned batch sizes exercise partial drains, growth, and ID reuse.
    let window = seconds(1);
    let mut tracker = Tracker::new(window, 0b101);
    let mut reference = HashMap::<Uuid, (Duration, u32)>::new();
    let mut order = VecDeque::new();
    let mut random = 13_u64;
    let mut expected_completed = 0;
    let mut expected_expired = 0;
    let mut expected_added = 0;
    let mut observations = 0;

    for round in 0..=350 {
        // Start outside warmup so every incomplete ID should produce a report.
        let now = window + Duration::from_millis(round * 43);
        let mut losses = vec![];
        while let Some(&id) = order.front() {
            let (first, mask) = reference[&id];
            if now < first + window {
                break;
            }
            order.pop_front();
            reference.remove(&id);
            expected_expired += 1;
            if mask & 5 != 5 {
                losses.push((id.as_u128(), mask));
            }
        }
        assert_eq!(expired(&mut tracker, now), losses);
        let size = if round % 67 == 0 { 9001 } else { 439 };
        let service = 1 << (round % 3);
        let ids: Vec<_> = (0..size)
            .map(|_| {
                random = random.wrapping_mul(6364136223846793005).wrapping_add(1);
                Uuid::from_u128(((random >> 32) % 15_013) as u128)
            })
            .collect();
        let new: HashSet<_> = ids
            .iter()
            .filter(|id| !reference.contains_key(id))
            .collect();
        let exact = reference.len() + new.len();
        assert!(tracker.seen.fits(&ids, exact));
        if !new.is_empty() {
            assert!(!tracker.seen.fits(&ids, exact - 1));
        }
        let mut expected = Vec::new();
        for &id in &ids {
            let (_, mask) = reference.entry(id).or_insert_with(|| {
                expected_added += 1;
                order.push_back(id);
                (now, 0)
            });
            if *mask & 5 != 5 {
                *mask |= service;
                if *mask & 5 == 5 {
                    expected.push((id, *mask));
                }
            }
        }
        let mut reports = Vec::new();
        observations += ids.len();
        tracker.observe_batch(now, ids, service, |id, mask| reports.push((id, mask)));
        assert_eq!(reports, expected);
        expected_completed += expected.len();
        tracker.trim();
        assert_eq!(tracker.seen.len(), order.len());
        assert_eq!(tracker.counts.completed, expected_completed);
        assert_eq!(tracker.counts.expired, expected_expired);
        assert_eq!(tracker.counts.added, expected_added);
        assert_eq!(tracker.counts.updated, observations - expected_added);
    }
    let expected: Vec<_> = order
        .into_iter()
        .filter_map(|id| {
            let mask = reference[&id].1;
            (mask & 5 != 5).then_some((id.as_u128(), mask))
        })
        .collect();
    assert_eq!(expired(&mut tracker, seconds(30)), expected);
    assert_eq!(tracker.pending, 0);
    assert!(tracker.seen.is_empty());
}

#[test]
fn concurrent_batches_compete_for_whole_slots_and_can_retry_when_full() {
    // Seven disjoint pairs fit. Replaying a winning pair in reverse order
    // must still succeed, even when a producer also duplicates one ID.
    let pipeline: Pipeline = serde_json::from_value(serde_json::json!({
        "name": "capped", "max_seconds_to_reach_end": 60,
        "max_tracked_events": 14, "log_completions": false,
        "services": [
            {"name":"start","children":["end"],"required":true},
            {"name":"end","children":[],"required":true}
        ]
    }))
    .unwrap();
    let metrics = PipelineMetrics::new(&prometheus::Registry::new(), &pipeline.name).unwrap();
    let (sender, worker) = start(pipeline, metrics.clone());
    let submit = |service_mask, events| {
        let (reply, decision) = tokio::sync::oneshot::channel();
        sender
            .send(EventBatch {
                admission: Some(reply),
                service_mask,
                events,
                meta: None,
            })
            .unwrap();
        decision.blocking_recv().unwrap()
    };
    let barrier = std::sync::Barrier::new(16);
    let admitted = thread::scope(|scope| {
        let mut jobs = Vec::new();
        for pair in 0..16 {
            let barrier = &barrier;
            jobs.push(scope.spawn(move || {
                let a = Uuid::from_u128(pair * 2);
                let b = Uuid::from_u128(pair * 2 + 1);
                barrier.wait();
                let accepted = submit(1, vec![a, b]);
                assert_eq!(submit(2, vec![b, a, b]), accepted);
                accepted
            }));
        }
        jobs.into_iter()
            .map(|job| job.join().unwrap())
            .filter(|&ok| ok)
            .count()
    });
    assert_eq!(admitted, 7);
    assert_eq!(metrics.limit_rejected.get(), 2 * (16 - 7));
    drop(sender);
    worker.join().unwrap();
}
