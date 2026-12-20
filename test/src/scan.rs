//! Early returns with live timers, plus checks and expiry without cancellations.
use crate::{common::*, observe};
use alloc::sync::Arc;
use axstd::println;
use axtask::WaitQueue;
use core::sync::atomic::{AtomicUsize, Ordering};
use core::time::Duration;

const REQUESTS: usize = 512;

pub fn sleepers(live: usize, deadline: u64) -> Arc<AtomicUsize> {
    let started = Arc::new(AtomicUsize::new(0));
    let finished = Arc::new(AtomicUsize::new(0));
    for _ in 0..live {
        let started = started.clone();
        let finished = finished.clone();
        drop(axtask::spawn_raw(
            move || {
                started.fetch_add(1, Ordering::Release);
                until(deadline);
                assert!(wall() >= deadline, "background woke early");
                finished.fetch_add(1, Ordering::Release);
            },
            Default::default(),
            16 * 1024,
        ));
    }
    // Single-core FIFO: the caller regains control after the sleepers block.
    await_condition(|| started.load(Ordering::Acquire) == live);
    finished
}

pub fn run() {
    let queue = WaitQueue::new();
    for live in [0, 64, 256, 1024] {
        // Warm up the foreground path and let any lazy timers drain.
        for _ in 0..16 {
            assert!(!queue.wait_timeout_until(Duration::from_millis(30), || true));
        }
        delay(60);
        let deadline = wall() + 500 * MS;
        let finished = sleepers(live, deadline);
        observe::begin();
        // Watch only the foreground task, so observer lookup cost stays constant.
        observe::watch(axtask::current().id().as_u64());
        let timeout = Duration::from_millis(750);
        let start = mono();
        for _ in 0..REQUESTS {
            assert!(!queue.wait_timeout_until(timeout, || true));
        }
        let elapsed = mono() - start;
        assert!(wall() < deadline, "background expired during measurement");
        assert_eq!(finished.load(Ordering::Acquire), 0);
        let counts = observe::with(|s| s.counts);
        assert_eq!(counts.heap, counts.stale());
        assert!(counts.deadline > deadline);
        until(counts.deadline + 2 * TICK);
        await_condition(|| finished.load(Ordering::Acquire) == live);
        assert_eq!(observe::finish().counts.heap, 0);
        println!("LAB,scan,{live},{REQUESTS},{elapsed},{}", counts.stale());
    }
    natural_expiry();
}

fn natural_expiry() {
    for n in [1, 64, 256, 1024] {
        let due = wall() + 300 * MS;
        // The driver is the last sleeper. No extra timer or cancellation
        // participates in the measurement, even in the one-event control.
        let finished = sleepers(n - 1, due);
        observe::begin();
        observe::with(|s| s.measure_expiry = true);
        assert!(wall() + 12 * TICK < due);
        until(due);
        assert!(wall() >= due);
        let trace = observe::finish();
        await_condition(|| finished.load(Ordering::Acquire) == n - 1);
        let index = trace.ticks.iter().position(|t| t.removals > 0).unwrap();
        let tick = &trace.ticks[index];
        assert_eq!(tick.removals, n);
        assert!(index >= 8);
        let idle_ns: u64 = trace.ticks[index - 8..index]
            .iter()
            .map(|t| t.check_ns)
            .sum();
        println!(
            "LAB,expiry,{n},8,{idle_ns},{},{},{}",
            tick.removals, tick.check_ns, tick.irq_ns
        );
    }
}
