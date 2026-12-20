//! Host-only control for Scan. Count allocations by the tree alone, not by tasks.
#![feature(allocator_api, btreemap_alloc)]

use std::alloc::{AllocError, Allocator, Global, Layout};
use std::cell::Cell;
use std::collections::BTreeMap;
use std::ptr::NonNull;
use std::time::Duration;

#[derive(Default)]
struct Counts {
    alloc: Cell<usize>,
    free: Cell<usize>,
}

#[derive(Clone, Copy)]
struct Counting<'a>(&'a Counts);

// SAFETY: all copies use Global and pass through the original pointer and layout.
unsafe impl Allocator for Counting<'_> {
    fn allocate(&self, layout: Layout) -> Result<NonNull<[u8]>, AllocError> {
        let block = Global.allocate(layout)?;
        self.0.alloc.set(self.0.alloc.get() + 1);
        Ok(block)
    }

    unsafe fn deallocate(&self, ptr: NonNull<u8>, layout: Layout) {
        self.0.free.set(self.0.free.get() + 1);
        unsafe { Global.deallocate(ptr, layout) }
    }
}

fn main() {
    println!("live,requests,allocations,deallocations");
    for live in [0, 64, 255, 256, 257, 1024] {
        let counts = Counts::default();
        let mut timers = BTreeMap::new_in(Counting(&counts));
        // As in Scan, warm up the queue, then insert equal-deadline sleepers
        // in ticket order. A word stands in for each task reference.
        let warm = (Duration::ZERO, 0_u64);
        timers.insert(warm, 0_usize);
        timers.remove(&warm);
        for id in 1..=live {
            timers.insert((Duration::from_millis(500), id), id as usize);
        }
        counts.alloc.set(0);
        counts.free.set(0);
        for i in 1..=512 {
            let key = (Duration::from_millis(750), live + i);
            assert!(timers.insert(key, i as usize).is_none());
            assert_eq!(timers.remove(&key), Some(i as usize));
        }
        assert_eq!(timers.len(), live as usize);
        println!("{live},512,{},{}", counts.alloc.get(), counts.free.get());
    }
}
