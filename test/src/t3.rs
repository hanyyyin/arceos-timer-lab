use crate::{common::*, observe};
use axstd::println;

pub fn run() {
    for n in [0, 256, 2048] {
        observe::begin();
        delay(20); // anchor to a real timer IRQ
        let target = observe::with(|s| {
            s.target = s.checkpoint + 2_000 * MS + TICK / 2;
            s.probe_id = axtask::current().id().as_u64();
            s.target
        });
        let slot = burst(n, 0, Some(target), |_| {});
        assert!(wall() + TICK < target, "setup overlapped observation");
        let due = target + MS;
        until(due);
        let returned = wall();
        assert!(returned >= due);
        observe::with(|s| {
            s.resumed = true;
            // The following drain sleep must not be counted as the probe.
            s.probe_id = 0;
        });
        until(target + 6 * TICK);
        let trace = observe::finish();
        release(&slot);
        assert_eq!(trace.ticks.iter().filter(|t| t.probe).count(), 1);
        assert_eq!(trace.workers[0].wakes, n);
        assert_eq!(trace.counts.heap, 0);
        let wake = trace.wake.unwrap();
        println!(
            "LAB,latency,{n},{due},{},{},{},{},{returned}",
            wake.programmed, wake.entry, wake.ready, wake.end
        );
        println!("LAB,t3,{n},{},{}", due - target, returned - target);
        for tick in trace.ticks {
            println!(
                "LAB,tick,{n},{},{},{},{},{}",
                tick.wall as i64 - target as i64,
                tick.stale,
                tick.check_ns,
                tick.irq_ns,
                tick.probe as u8
            );
        }
    }
}
