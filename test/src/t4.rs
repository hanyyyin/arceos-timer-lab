use crate::{common::*, observe};
use alloc::sync::Arc;
use axstd::println;
use axtask::WaitQueue;
use core::time::Duration;

const TASKS: usize = 32;

pub fn run() {
    for timed in [false, true] {
        observe::begin();
        let gate = Arc::new(WaitQueue::with_capacity(1));
        let child = gate.clone();
        let helper = axtask::spawn(move || child.wait());
        observe::with(|s| s.helper = helper.id().as_u64());
        drop(helper);
        let queues = Arc::new(core::array::from_fn::<_, TASKS, _>(|_| {
            WaitQueue::with_capacity(1)
        }));
        for i in 0..TASKS {
            let q = queues.clone();
            worker(move || {
                if timed {
                    assert!(!q[i].wait_timeout(Duration::from_secs(2)));
                } else {
                    q[i].wait();
                }
            });
        }
        await_condition(|| !gate.is_empty() && queues.iter().all(|q| !q.is_empty()));
        for q in queues.iter() {
            assert!(q.notify_one(false));
        }
        await_condition(|| observe::with(|s| s.workers.iter().all(|w| w.exit != 0)));
        let zero = observe::with(|s| s.workers.iter().map(|w| w.exit).max().unwrap());
        let offset = axhal::time::epochoffset_nanos();
        until(zero + offset + 2_500 * MS);
        assert!(gate.notify_one(false));
        axtask::yield_now();
        until(zero + offset + 3_000 * MS);
        let trace = observe::finish();
        assert!(trace.helper_exit >= zero + 2_500 * MS);
        let case = if timed { "timed" } else { "plain" };
        println!("LAB,t4,{case},{}", trace.helper_exit - zero);
        for w in trace.workers {
            assert_eq!(w.wakes, 1);
            let relative = |ns: u64| -> i64 { ns as i64 - zero as i64 };
            // Empty timestamps represent censored observations, including unreleased stacks.
            let time = |ns| {
                if ns == 0 {
                    alloc::string::String::new()
                } else {
                    alloc::format!("{}", relative(ns))
                }
            };
            let deadline = w.deadline.saturating_sub(offset);
            let bytes = if w.freed == 0 {
                axconfig::TASK_STACK_SIZE
            } else {
                w.bytes
            };
            println!(
                "LAB,task,{case},{},{},{},{},{},{bytes}",
                w.id,
                relative(w.exit),
                time(deadline),
                time(w.dropped),
                time(w.freed)
            );
        }
    }
}
