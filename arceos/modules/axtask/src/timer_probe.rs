//! Optional observation points for the external timer workload.
//! The observer may run with interrupts disabled. Never block, allocate or print.

use core::sync::atomic::{AtomicU64, Ordering};
use lazyinit::LazyInit;

/// Numeric identities only, so tracing cannot keep tasks or stacks alive.
pub enum Event {
    /// A wakeup event was inserted into the timer queue.
    Insert {
        /// ID of the waiting task.
        id: u64,
        /// Ticket assigned to this wait.
        ticket: u64,
        /// Absolute wall-clock deadline in nanoseconds.
        deadline: u64,
    },
    /// The task cleared its ticket. The event may still be queued.
    Invalidate {
        /// ID of the task that cleared its ticket.
        id: u64,
        /// Previous ticket value, or zero if it was already clear.
        ticket: u64,
    },
    /// An event left the timer queue, whether or not its ticket is still valid.
    Remove {
        /// ID of the task referenced by the event.
        id: u64,
        /// Ticket stored in the removed event.
        ticket: u64,
    },
    /// ID of a blocked task that transitioned to ready.
    Ready(u64),
    /// ID of a task that entered the exited state.
    Exit(u64),
    /// Destruction of a task with a kernel stack has begun.
    DropTask {
        /// ID of the task being destroyed.
        id: u64,
        /// Stack base address used to match the subsequent [`Event::FreeStack`].
        stack: usize,
    },
    /// A kernel stack was returned to the allocator.
    FreeStack {
        /// Former stack base address, for identification only.
        stack: usize,
        /// Size of the released allocation in bytes.
        bytes: usize,
    },
    /// Time spent checking timer events during this tick, in nanoseconds.
    Checked(u64),
    /// A local cancellation scan spanned the selected timer deadline.
    Scan {
        /// Wall clock before entering TimerList::cancel, in nanoseconds.
        start: u64,
        /// Wall clock just after TimerList::cancel, in nanoseconds.
        end: u64,
    },
    /// Timing of the timer interrupt callback.
    Tick {
        /// Wall-clock time at callback entry in nanoseconds.
        wall: u64,
        /// Deadline programmed for the NEXT interrupt, on the same clock as wall.
        next: u64,
        /// Monotonic time spent updating the timer and processing the tick, in nanoseconds.
        elapsed: u64,
    },
}

static WATCH: AtomicU64 = AtomicU64::new(0);

/// Select a wall-clock deadline to check for scan overlap in the single-core test.
/// Zero disables scan timing.
pub fn watch_scan(deadline: u64) {
    WATCH.store(deadline, Ordering::Relaxed);
}

/// Read the selected deadline without calling the observer on every scan.
pub fn scan_deadline() -> u64 {
    WATCH.load(Ordering::Relaxed)
}

static OBSERVER: LazyInit<fn(Event)> = LazyInit::new();

/// Register once at application startup.
pub fn install(observer: fn(Event)) {
    OBSERVER.init_once(observer);
}

/// Deliver an event synchronously if an observer has been installed.
#[inline]
pub fn emit(event: Event) {
    if let Some(observer) = OBSERVER.get() {
        observer(event);
    }
}
