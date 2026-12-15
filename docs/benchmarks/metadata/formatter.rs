//! Isolate the cost of formatting the metadata log on Linux.
//! Copy into src/bin/formatter.rs in a temporary checkout for this test.
#[allow(dead_code)]
#[path = "../pipeline.rs"]
mod pipeline;
#[allow(dead_code)]
#[path = "../processor/reports.rs"]
mod reports;

use env_logger::{Builder, Target};
use log::{info, LevelFilter};
use reports::EventIds;
use rustix::time::{clock_gettime, ClockId};
use std::collections::HashMap;
use std::hint::black_box;
use std::io::{self, Write};
use std::sync::atomic::{AtomicU64, Ordering};
use uuid::Uuid;

static BYTES: AtomicU64 = AtomicU64::new(0);

struct CountBytes;

impl Write for CountBytes {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        black_box(bytes);
        BYTES.fetch_add(bytes.len() as u64, Ordering::Relaxed);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

fn cpu() -> i128 {
    let sample = clock_gettime(ClockId::ProcessCPUTime);
    i128::from(sample.tv_sec) * 1_000_000_000 + i128::from(sample.tv_nsec)
}

fn emit(group: bool, events: &[Uuid], tags: &HashMap<String, Vec<String>>) {
    if group {
        info!(target: "nomarch::processor", "event ids {} meta {:?}", EventIds(events), tags);
    } else {
        info!(target: "nomarch::processor", "event ids {:?} meta {:?}", events, tags);
    }
}

fn main() {
    Builder::new()
        .filter(None, LevelFilter::Info)
        .target(Target::Pipe(Box::new(CountBytes)))
        .init();
    let ids: Vec<_> = (0..13_000_u128)
        .map(|n| Uuid::from_u128(n.wrapping_mul(0xdee0_deed_c8b4_80ee_880a_1574_e973_1635)))
        .collect();
    let tags = HashMap::from([("tags".into(), vec!["job[1]".into(), "test".into()])]);
    println!("pair,ids,batches,build,bytes,cpu_ns");
    let mut sizes = [1, 3, 4, 8, 16, 32, 64, 128, 256, 1000, 5000, 13000];
    for pair in 1..=12 {
        for size in sizes {
            let events = &ids[..size];
            assert_eq!(format!("{events:?}"), EventIds(events).to_string());
            let batches = (500_000 / size).clamp(100, 40_000);
            emit(false, events, &tags);
            emit(true, events, &tags);
            let mut expected = None;
            let first = pair % 2 == 0;
            for grouped in [first, !first] {
                BYTES.store(0, Ordering::Relaxed);
                let start = cpu();
                for _ in 0..batches {
                    emit(grouped, black_box(events), black_box(&tags));
                }
                let elapsed = cpu() - start;
                let bytes = BYTES.load(Ordering::Relaxed);
                assert!(bytes >= (batches * size * 38) as u64);
                assert_eq!(bytes, *expected.get_or_insert(bytes));
                let build = if grouped { "candidate" } else { "control" };
                println!("{pair},{size},{batches},{build},{bytes},{elapsed}");
            }
        }
        sizes.rotate_left(1);
    }
}
