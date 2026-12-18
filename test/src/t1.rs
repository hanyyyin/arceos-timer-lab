use crate::{common::*, observe};
use alloc::{sync::Arc, vec::Vec};
use axstd::println;
use kspin::SpinNoIrq;

struct Case {
    name: &'static str,
    ms: u64,
    percent: usize,
    workers: usize,
    batch: usize,
}

impl Case {
    fn early(&self, index: usize) -> bool {
        match self.percent {
            100 => true,
            50 => index % 2 == 0,
            _ => false,
        }
    }
}

struct Sample {
    request: usize,
    when: u64,
    early: bool,
    heap: usize,
    stale: usize,
}

type Samples = Arc<SpinNoIrq<Vec<Sample>>>;

fn record(rows: &Samples, request: usize, early: bool) {
    let when = mono();
    let counts = observe::with(|s| s.counts);
    rows.lock().push(Sample {
        request,
        when,
        early,
        heap: counts.heap,
        stale: counts.stale(),
    });
}

fn paced(case: &'static Case, n: usize, rows: &Samples) -> (u64, Vec<Arc<Slot>>) {
    let mut slots = Vec::new();
    for i in 0..case.workers {
        let slot = Arc::new(Slot::new());
        let child = slot.clone();
        let rows = rows.clone();
        worker(move || {
            for index in (i..n).step_by(case.workers) {
                child.gate.wait();
                let early = !child.wait(index + 1, case.ms * MS);
                assert_eq!(early, case.early(index), "wrong wake source");
                record(&rows, index + 1, early);
            }
            child.gate.wait();
        });
        slots.push(slot);
    }
    await_condition(|| slots.iter().all(|s| !s.gate.is_empty()));
    let start = mono();
    let base = wall();
    for first in (0..n).step_by(case.batch) {
        let due = base + first as u64 * 50 * MS;
        until(due);
        assert!(wall() < due + 50 * MS, "missed dispatch slot");
        let batch = first..first + case.batch;
        for j in batch.clone() {
            assert!(slots[j % case.workers].gate.notify_one(false));
        }
        // A batch is only concurrent if all its workers have actually blocked.
        await_condition(|| {
            batch
                .clone()
                .all(|j| !slots[j % case.workers].queue.is_empty())
        });
        for j in batch {
            if case.early(j) {
                slots[j % case.workers].notify(j + 1);
            }
        }
        axtask::yield_now();
    }
    await_condition(|| rows.lock().len() == n);
    (start, slots)
}

pub fn run(n: usize) {
    // pace_500 is also the one-worker concurrency control.
    static CASES: &[Case] = &[
        Case {
            name: "pace_100",
            ms: 100,
            percent: 100,
            workers: 1,
            batch: 1,
        },
        Case {
            name: "pace_500",
            ms: 500,
            percent: 100,
            workers: 1,
            batch: 1,
        },
        Case {
            name: "pace_1000",
            ms: 1000,
            percent: 100,
            workers: 1,
            batch: 1,
        },
        Case {
            name: "ratio_0",
            ms: 500,
            percent: 0,
            workers: 16,
            batch: 1,
        },
        Case {
            name: "ratio_50",
            ms: 500,
            percent: 50,
            workers: 16,
            batch: 1,
        },
        Case {
            name: "ratio_100",
            ms: 500,
            percent: 100,
            workers: 16,
            batch: 1,
        },
        Case {
            name: "batch_4",
            ms: 500,
            percent: 100,
            workers: 4,
            batch: 4,
        },
        Case {
            name: "batch_16",
            ms: 500,
            percent: 100,
            workers: 16,
            batch: 16,
        },
        Case {
            name: "continuous",
            ms: 500,
            percent: 100,
            workers: 1,
            batch: 0,
        },
    ];
    for case in CASES {
        observe::begin();
        let rows = Arc::new(SpinNoIrq::new(Vec::with_capacity(n)));
        let (start, slots) = if case.batch == 0 {
            let out = rows.clone();
            let start = mono();
            let slot = burst(n, case.ms * MS, None, move |i| record(&out, i, true));
            (start, alloc::vec![slot])
        } else {
            paced(case, n, &rows)
        };
        let before = observe::with(|s| s.counts);
        assert_eq!(before.heap, before.stale());
        until(before.deadline + 100 * MS);
        let trace = observe::finish();
        assert_eq!(trace.counts.heap, 0, "background timers failed to drain");
        for slot in &slots {
            release(slot);
        }
        let rows = Arc::try_unwrap(rows).ok().unwrap().into_inner();
        assert_eq!(rows.len(), n);
        let elapsed = rows.last().unwrap().when - start;
        let early = rows.iter().filter(|r| r.early).count();
        let name = case.name;
        println!(
            "LAB,t1,{name},{},{},{},{},{n},{early},{},{elapsed},{}",
            case.ms, case.percent, case.workers, case.batch, before.peak, trace.counts.heap
        );
        for (i, r) in rows.iter().enumerate() {
            println!(
                "LAB,request,{name},{},{},{},{},{},{}",
                i + 1,
                r.request,
                r.when - start,
                r.early as u8,
                r.heap,
                r.stale
            );
        }
    }
}
