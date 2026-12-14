use super::*;
fn seconds(n: u64) -> Duration {
    Duration::from_secs(n)
}

fn expired(tracker: &mut Tracker, now: Duration) -> Vec<(u128, u32)> {
    let mut losses = vec![];
    tracker.expire(now, |id, mask| losses.push((id, mask)));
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
            services: vec![],
        },
        recv,
    );
}
