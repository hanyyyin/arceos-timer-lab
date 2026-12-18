//! Optional observation points for the external timer workload.
//! The observer may run with interrupts disabled. Never block, allocate or print.

use lazyinit::LazyInit;

/// Numeric identities only, so tracing cannot keep tasks or stacks alive.
pub enum Event {
    Insert { id: u64, ticket: u64, deadline: u64 },
    Invalidate { id: u64, ticket: u64 },
    Remove { id: u64, ticket: u64 },
    Ready(u64),
    Exit(u64),
    DropTask { id: u64, stack: usize },
    FreeStack { stack: usize, bytes: usize },
    Checked(u64),
    Tick { wall: u64, elapsed: u64 },
}

static OBSERVER: LazyInit<fn(Event)> = LazyInit::new();

/// Register once at application startup.
pub fn install(observer: fn(Event)) {
    OBSERVER.init_once(observer);
}

#[inline]
pub fn emit(event: Event) {
    if let Some(observer) = OBSERVER.get() {
        observer(event);
    }
}
