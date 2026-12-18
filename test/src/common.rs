use crate::observe;
use alloc::sync::Arc;
use axtask::WaitQueue;
use core::sync::atomic::{AtomicUsize, Ordering};
use core::time::Duration;

pub use axhal::time::{monotonic_time_nanos as mono, wall_time_nanos as wall};
pub const MS: u64 = 1_000_000;
pub const TICK: u64 = 1_000_000_000 / axconfig::TICKS_PER_SEC as u64;

pub fn until(ns: u64) {
    axtask::sleep_until(Duration::from_nanos(ns));
}

pub fn delay(ms: u64) {
    until(wall() + ms * MS);
}

pub fn await_condition(mut check: impl FnMut() -> bool) {
    let limit = mono() + 3_000 * MS;
    while !check() {
        assert!(mono() < limit, "worker handshake timed out");
        axtask::yield_now();
    }
}

pub fn worker(f: impl FnOnce() + Send + 'static) {
    let task = axtask::spawn(f);
    // FIFO on one CPU: no child can run before we yield.
    observe::watch(task.id().as_u64());
    drop(task);
}

pub struct Slot {
    pub gate: WaitQueue,
    pub queue: WaitQueue,
    pub round: AtomicUsize,
}

impl Slot {
    pub fn new() -> Self {
        Self {
            gate: WaitQueue::with_capacity(1),
            queue: WaitQueue::with_capacity(1),
            round: AtomicUsize::new(0),
        }
    }

    pub fn wait(&self, round: usize, timeout: u64) -> bool {
        self.round.store(round, Ordering::Release);
        self.queue.wait_timeout(Duration::from_nanos(timeout))
    }

    pub fn notify(&self, round: usize) {
        assert_eq!(self.round.load(Ordering::Acquire), round);
        assert!(self.queue.notify_one(false), "notification missed");
    }
}

/// The same one-worker handshake drives T1's continuous requests and T3.
/// Returning from wait immediately starts the next request, without a dispatch gate.
pub fn burst(
    n: usize,
    timeout: u64,
    deadline: Option<u64>,
    mut on_return: impl FnMut(usize) + Send + 'static,
) -> Arc<Slot> {
    let slot = Arc::new(Slot::new());
    let child = slot.clone();
    worker(move || {
        for i in 1..=n {
            let duration = deadline.map_or(timeout, |d| d.checked_sub(wall()).expect("late setup"));
            assert!(!child.wait(i, duration), "unexpected timeout");
            on_return(i);
        }
        child.gate.wait(); // remain alive until the observation window ends
    });
    for i in 1..=n {
        await_condition(|| !slot.queue.is_empty());
        slot.notify(i);
        axtask::yield_now();
    }
    await_condition(|| !slot.gate.is_empty());
    slot
}

pub fn release(slot: &Slot) {
    assert!(slot.gate.notify_one(false));
    axtask::yield_now();
}
