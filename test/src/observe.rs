//! Single-core observer. Task handles must never escape into these records.
use crate::common::{TICK, mono, wall};
use alloc::vec::Vec;
use axtask::timer_probe::Event;
use kspin::SpinNoIrq;

#[derive(Default, Clone, Copy)]
pub struct Worker {
    pub id: u64,
    ticket: u64, // 0 if no live timer. Old entries may still be in the heap.
    pub deadline: u64,
    pub wakes: usize,
    pub exit: u64,
    pub dropped: u64,
    stack: usize,
    pub freed: u64,
    pub bytes: usize,
}

#[derive(Default, Clone, Copy)]
pub struct Counts {
    pub heap: usize,
    valid: usize,
    pub peak: usize,
    pub deadline: u64,
}
impl Counts {
    pub fn stale(&self) -> usize {
        self.heap - self.valid
    }
}

pub struct TickSample {
    pub wall: u64,
    pub stale: usize,
    pub removals: usize,
    pub check_ns: u64,
    pub irq_ns: u64,
    pub probe: bool,
}

#[derive(Clone, Copy)]
pub struct Wake {
    pub programmed: u64,
    pub entry: u64,
    pub ready: u64,
    pub end: u64,
}

#[derive(Default)]
pub struct Trace {
    pub workers: Vec<Worker>,
    pub counts: Counts,
    pub ticks: Vec<TickSample>,
    pub checkpoint: u64,
    pub armed: u64,
    pub wake: Option<Wake>,
    pub scan: Option<(u64, u64)>,
    pub helper: u64,
    pub helper_exit: u64,
    pub target: u64,
    pub probe_id: u64,
    pub resumed: bool,
    pub measure_expiry: bool,
    removals: usize,
    stale_pops: usize,
    check_ns: u64,
    ready: u64,
}

static STATE: SpinNoIrq<Option<Trace>> = SpinNoIrq::new(None);

pub fn begin() {
    let trace = Trace {
        workers: Vec::with_capacity(32),
        ticks: Vec::with_capacity(128),
        ..Trace::default()
    };
    assert!(STATE.lock().replace(trace).is_none());
}

pub fn with<R>(f: impl FnOnce(&mut Trace) -> R) -> R {
    f(STATE.lock().as_mut().unwrap())
}

pub fn finish() -> Trace {
    STATE.lock().take().unwrap()
}

pub fn watch(id: u64) {
    with(|s| {
        assert!(s.workers.len() < s.workers.capacity());
        s.workers.push(Worker {
            id,
            ..Worker::default()
        });
    });
}

pub fn record(event: Event) {
    use Event::*;
    let mut guard = STATE.lock();
    let Some(s) = guard.as_mut() else { return };
    let c = &mut s.counts;
    match event {
        Insert {
            id,
            ticket,
            deadline,
        } => {
            if let Some(w) = s.workers.iter_mut().find(|w| w.id == id) {
                assert_eq!(w.ticket, 0);
                w.ticket = ticket;
                w.deadline = deadline;
                c.deadline = c.deadline.max(deadline);
                c.heap += 1;
                c.valid += 1;
            }
        }
        Invalidate { id, ticket } => {
            if let Some(w) = s.workers.iter_mut().find(|w| w.id == id) {
                // A timeout also clears the task ticket, after removal.
                if ticket != 0 && ticket == w.ticket {
                    w.ticket = 0;
                    c.valid -= 1;
                    c.peak = c.peak.max(c.stale());
                }
            }
        }
        Remove { id, ticket } => {
            if s.measure_expiry {
                s.removals += 1;
            }
            if let Some(w) = s.workers.iter_mut().find(|w| w.id == id) {
                c.heap = c.heap.checked_sub(1).unwrap();
                if w.ticket == ticket {
                    w.ticket = 0;
                    c.valid -= 1;
                } else {
                    s.stale_pops += 1;
                }
            }
        }
        Ready(id) => {
            if id == s.probe_id {
                s.ready = wall();
            }
            if let Some(w) = s.workers.iter_mut().find(|w| w.id == id) {
                w.wakes += 1;
            }
        }
        Checked(ns) => s.check_ns = ns,
        Scan { start, end } => s.scan = Some((start, end)),
        Tick {
            wall,
            next,
            elapsed,
        } => {
            // The preceding tick programmed this interrupt. Include ticks outside
            // the display window so that the first captured sample is valid.
            if s.ready != 0 {
                assert!(s.armed != 0 && s.wake.is_none());
                s.wake = Some(Wake {
                    programmed: s.armed,
                    entry: wall,
                    ready: s.ready,
                    end: wall + elapsed,
                });
            }
            s.armed = next;
            s.checkpoint = wall;
            if s.measure_expiry
                || (s.target != 0
                    && wall >= s.target - TICK
                    && (wall <= s.target + 5 * TICK || !s.resumed))
            {
                assert!(s.ticks.len() < s.ticks.capacity(), "tick buffer overflow");
                s.ticks.push(TickSample {
                    wall,
                    stale: s.stale_pops,
                    removals: s.removals,
                    check_ns: s.check_ns,
                    irq_ns: elapsed,
                    probe: s.ready != 0,
                });
            }
            s.ready = 0;
            s.removals = 0;
            s.stale_pops = 0;
        }
        Exit(id) => {
            if id == s.helper {
                s.helper_exit = mono();
            }
            if let Some(w) = s.workers.iter_mut().find(|w| w.id == id) {
                w.exit = mono();
            }
        }
        DropTask { id, stack } => {
            if let Some(w) = s.workers.iter_mut().find(|w| w.id == id) {
                w.dropped = mono();
                w.stack = stack;
            }
        }
        FreeStack { stack, bytes } => {
            if let Some(w) = s
                .workers
                .iter_mut()
                .find(|w| w.stack == stack && w.freed == 0)
            {
                w.bytes = bytes;
                w.freed = mono();
            }
        }
    }
}
