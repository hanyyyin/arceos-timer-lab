//! Put a normal sleeper and a stream of cancellations on the same CPU.
use crate::{common::*, observe};
use alloc::sync::Arc;
use axstd::println;
use axtask::WaitQueue;
use core::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use core::time::Duration;

const SAMPLES: usize = 8;
const LEAD: u64 = 500_000;

fn sample(live: usize, index: usize, cancel: bool) {
    observe::begin();
    // Drain previous short waits and learn the next programmed interrupt.
    delay(20);
    let queue = Arc::new(WaitQueue::new());
    let stop = Arc::new(AtomicBool::new(false));
    let finished = Arc::new(AtomicBool::new(false));
    let count = Arc::new(AtomicUsize::new(0));
    let due = observe::with(|s| {
        s.probe_id = axtask::current().id().as_u64();
        s.armed
    });
    axtask::timer_probe::watch_scan(due);
    let q = queue.clone();
    let quit = stop.clone();
    let done = finished.clone();
    let calls = count.clone();
    let busy = axtask::spawn(move || {
        // Stay runnable in both arms. In FIFO the just-awakened probe needs
        // a scheduling opportunity even if the current task is only spinning.
        while wall() + LEAD < due {
            core::hint::spin_loop();
        }
        while !quit.load(Ordering::Acquire) {
            if cancel {
                assert!(!q.wait_timeout(Duration::from_millis(10)));
                calls.fetch_add(1, Ordering::Relaxed);
            } else {
                axtask::yield_now();
            }
        }
        done.store(true, Ordering::Release);
    });
    let notifier = axtask::spawn(move || {
        while !finished.load(Ordering::Acquire) {
            if cancel {
                queue.notify_one(false);
            }
            axtask::yield_now();
        }
    });
    assert!(wall() + LEAD < due, "missed overlap setup");
    until(due);
    let returned = wall();
    stop.store(true, Ordering::Release);
    axtask::timer_probe::watch_scan(0);
    let trace = observe::finish();
    busy.join();
    notifier.join();
    let wake = trace.wake.unwrap();
    let (start, end) = trace.scan.unwrap_or_default();
    let n = count.load(Ordering::Relaxed);
    assert_eq!(wake.programmed, due);
    assert_eq!(n > 0, cancel);
    let mode = if cancel { "cancel" } else { "yield" };
    println!(
        "LAB,overlap,{live},{mode},{index},{n},{due},{},{},{},{},{returned},{start},{end}",
        wake.programmed, wake.entry, wake.ready, wake.end
    );
}

pub fn run() {
    for live in [0, 1024] {
        let deadline = wall() + 1_100 * MS;
        let finished = crate::scan::sleepers(live, deadline);
        for i in 0..SAMPLES {
            // Alternate the order of the two arms.
            sample(live, i, i % 2 == 0);
            sample(live, i, i % 2 != 0);
        }
        assert!(wall() + 2 * TICK < deadline);
        assert_eq!(finished.load(Ordering::Acquire), 0);
        until(deadline + 2 * TICK);
        await_condition(|| finished.load(Ordering::Acquire) == live);
    }
}
