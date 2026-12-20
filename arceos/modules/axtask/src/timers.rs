use alloc::collections::BTreeMap;
use core::sync::atomic::{AtomicU64, Ordering};

use kernel_guard::{NoOp, NoPreemptIrqSave};
use lazyinit::LazyInit;
use timer_list::{TimeValue, TimerEvent};

use axhal::time::wall_time;

#[cfg(feature = "timer-probe")]
use crate::timer_probe::{Event, emit};
use crate::{AxTaskRef, CurrentTask, select_run_queue};

static TIMER_TICKET_ID: AtomicU64 = AtomicU64::new(1);

// Sort by deadline first. Distinct tickets let equal deadlines coexist and
// let the waiter remove its own entry without searching through other tasks.
type TimerKey = (TimeValue, u64);

percpu_static! {
    TIMER_LIST: LazyInit<BTreeMap<TimerKey, AxTaskRef>> = LazyInit::new(),
}

struct TaskWakeupEvent {
    ticket_id: u64,
    task: AxTaskRef,
}

/// Identity of one timed wait. Kept on the waiter's stack, without a task reference.
pub(super) struct Alarm {
    key: TimerKey,
    #[cfg(feature = "smp")]
    cpu_id: usize,
}

impl Alarm {
    /// Finish a timed wait after the wait queue lock has been released.
    pub(super) fn finish(self, curr: &CurrentTask, timed_out: bool) {
        let _guard = NoPreemptIrqSave::new();
        if !timed_out {
            self.cancel_local();
        }
        // Also invalidates an event left on another CPU after migration.
        curr.timer_ticket_expired();
    }

    /// Called with local interrupts and preemption disabled.
    fn cancel_local(&self) {
        #[cfg(feature = "smp")]
        if self.cpu_id != axhal::percpu::this_cpu_id() {
            return;
        }

        TIMER_LIST.with_current(|list| {
            #[cfg(feature = "timer-probe")]
            let watch = crate::timer_probe::scan_deadline();
            #[cfg(feature = "timer-probe")]
            let start = (watch != 0).then(axhal::time::wall_time_nanos);
            // A notification and expiry can race. If already popped, there is
            // no reference to release or removal to report a second time.
            if let Some(_task) = list.remove(&self.key) {
                #[cfg(feature = "timer-probe")]
                emit(Event::Remove {
                    id: _task.id().as_u64(),
                    ticket: self.key.1,
                });
            }
            #[cfg(feature = "timer-probe")]
            if let Some(start) = start {
                let end = axhal::time::wall_time_nanos();
                if start <= watch && watch < end {
                    emit(Event::Scan { start, end });
                }
            }
        });
    }
}

impl TimerEvent for TaskWakeupEvent {
    fn callback(self, _now: TimeValue) {
        // Ignore the timer event if timeout was set but not triggered
        // (wake up by `WaitQueue::notify()`).
        // Judge if this timer event is still valid by checking the ticket ID.
        if self.task.timer_ticket() != self.ticket_id {
            // Timer ticket ID is not matched.
            // Just ignore this timer event and return.
            return;
        }

        // Timer ticket match.
        select_run_queue::<NoOp>(&self.task).unblock_task(self.task, true)
    }
}

/// Register an alarm on the current CPU with local IRQs and preemption disabled.
pub(super) fn set_alarm_wakeup(deadline: TimeValue, task: AxTaskRef) -> Alarm {
    TIMER_LIST.with_current(|timer_list| {
        let ticket_id = TIMER_TICKET_ID.fetch_add(1, Ordering::AcqRel);
        task.set_timer_ticket(ticket_id);
        #[cfg(feature = "timer-probe")]
        let id = task.id().as_u64();
        let key = (deadline, ticket_id);
        let previous = timer_list.insert(key, task);
        debug_assert!(previous.is_none());
        #[cfg(feature = "timer-probe")]
        emit(Event::Insert {
            id,
            ticket: ticket_id,
            deadline: deadline.as_nanos() as u64,
        });
        Alarm {
            key,
            #[cfg(feature = "smp")]
            cpu_id: axhal::percpu::this_cpu_id(),
        }
    })
}

pub fn check_events() {
    loop {
        let now = wall_time();
        let ((_, ticket_id), task) = {
            // Safety: IRQs are disabled. Release the entry before the callback.
            let list = unsafe { TIMER_LIST.current_ref_mut_raw() };
            let Some(first) = list.first_entry() else {
                break;
            };
            if first.key().0 > now {
                break;
            }
            first.remove_entry()
        };
        #[cfg(feature = "timer-probe")]
        emit(Event::Remove {
            id: task.id().as_u64(),
            ticket: ticket_id,
        });
        TaskWakeupEvent { ticket_id, task }.callback(now);
    }
}

pub fn init() {
    TIMER_LIST.with_current(|timer_list| {
        timer_list.init_once(BTreeMap::new());
    });
}
