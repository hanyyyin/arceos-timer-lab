use crate::{common::*, observe};
use alloc::sync::Arc;
use axstd::println;
use core::sync::atomic::Ordering;
use core::time::Duration;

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
    condition_wait();
    same_deadline();
}

fn same_deadline() {
    observe::begin();
    let slot = Arc::new(Slot::new());
    let child = slot.clone();
    worker(move || {
        assert!(!child.wait(1, 200 * MS));
        child.gate.wait();
    });
    await_condition(|| !slot.queue.is_empty());
    // Use the registered deadline, not three separately computed durations.
    let due = observe::with(|s| s.workers[0].deadline);
    for _ in 0..2 {
        worker(move || {
            until(due);
            assert!(wall() >= due);
        });
    }
    await_condition(|| observe::with(|s| s.counts.heap == 3));
    observe::with(|s| assert!(s.workers.iter().all(|w| w.deadline == due)));
    slot.notify(1);
    await_condition(|| !slot.gate.is_empty());
    assert!(wall() < due);
    observe::with(|s| {
        // Lazy and eager controls can differ in stale count, but not live count.
        assert_eq!(s.counts.heap - s.counts.stale(), 2);
        assert_eq!(s.workers[0].wakes, 1);
        assert!(s.workers[1..].iter().all(|w| w.wakes == 0));
    });
    until(due + 2 * TICK);
    await_condition(|| observe::with(|s| s.workers[1..].iter().all(|w| w.exit != 0)));
    let trace = observe::finish();
    assert_eq!(trace.counts.heap, 0);
    assert!(trace.workers.iter().all(|w| w.wakes == 1));
    release(&slot);
    println!("LAB,t0,same_deadline,3,PASS");
}

fn condition_wait() {
    observe::begin();
    let slot = Arc::new(Slot::new());
    let child = slot.clone();
    worker(move || {
        let timeout = Duration::from_millis(200);
        assert!(
            !child
                .queue
                .wait_timeout_until(timeout, || { child.round.load(Ordering::Acquire) == 2 })
        );
        assert!(wall() < observe::with(|s| s.workers[0].deadline));
        assert!(child.queue.wait_timeout_until(timeout, || false));
        assert!(wall() >= observe::with(|s| s.workers[0].deadline));
        child.gate.wait();
    });
    await_condition(|| !slot.queue.is_empty());
    let deadline = observe::with(|s| s.workers[0].deadline);
    for round in 1..=2 {
        slot.round.store(round, Ordering::Release);
        slot.notify(round);
        if round == 1 {
            // The first notification must leave the original alarm armed.
            await_condition(|| !slot.queue.is_empty());
            observe::with(|s| {
                assert_eq!(s.workers[0].deadline, deadline);
                assert_eq!(s.counts.heap, 1);
                assert_eq!(s.counts.stale(), 0);
            });
        }
    }
    await_condition(|| !slot.gate.is_empty());
    let trace = observe::finish();
    let wakes = trace.workers[0].wakes;
    assert_eq!(wakes, 3);
    assert_eq!(trace.counts.heap, 0);
    release(&slot);
    println!("LAB,t0,condition,{wakes},PASS");
}
