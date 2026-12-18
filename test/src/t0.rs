use crate::{common::*, observe};
use alloc::sync::Arc;
use axstd::println;

pub fn run() {
    for (case, early, repeat) in [
        ("timeout", false, false),
        ("notify", true, false),
        ("rearm", true, true),
    ] {
        observe::begin();
        let slot = Arc::new(Slot::new());
        let child = slot.clone();
        worker(move || {
            let timed_out = child.wait(1, 200 * MS);
            let returned = wall();
            let w = observe::with(|s| s.workers[0]);
            assert_eq!(timed_out, !early);
            assert_eq!(returned < w.deadline, early);
            assert_eq!(w.wakes, 1);
            if repeat {
                assert!(child.wait(2, 500 * MS));
                let w = observe::with(|s| s.workers[0]);
                assert!(wall() >= w.deadline && w.wakes == 2);
            }
            child.gate.wait();
        });
        await_condition(|| !slot.queue.is_empty());
        let first = observe::with(|s| s.workers[0].deadline);
        if early {
            delay(20);
            slot.notify(1);
            axtask::yield_now();
        }
        until(first + 2 * TICK);
        if repeat {
            assert_eq!(slot.queue.len(), 1, "old event interrupted the new wait");
            let next = observe::with(|s| s.workers[0]);
            assert!(next.deadline > first && next.wakes == 1);
            until(next.deadline + 2 * TICK);
        }
        await_condition(|| !slot.gate.is_empty());
        let trace = observe::finish();
        let wakes = trace.workers[0].wakes;
        assert_eq!(wakes, if repeat { 2 } else { 1 });
        release(&slot);
        println!("LAB,t0,{case},{wakes},PASS");
    }
}
