// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --crate-type=cdylib -C opt-level=3 -C panic=abort spinlock.rs -o spinlock.so
// RUN: perf benchmark spinlock.so:atomic_contention --thread.affinity=none -m latency -n atomic --icache=hot --itlb=hot --json spinlock.atomic.json
// RUN: perf benchmark spinlock.so:spinlock_contention --thread.affinity=none -m latency -n spinlock --icache=hot --itlb=hot --json spinlock.spinlock.json
// RUN: perf view -e duration_time/operations -g name --stat median -- spinlock.atomic.json spinlock.spinlock.json
// RUN: perf benchmark spinlock.so:packed_contention --thread.affinity=none -m latency -n packed --icache=hot --itlb=hot --json spinlock.packed.json
// RUN: perf benchmark spinlock.so:padded_contention --thread.affinity=none -m latency -n padded --icache=hot --itlb=hot --json spinlock.padded.json
// RUN: perf view -e duration_time/operations -g name --stat median -- spinlock.packed.json spinlock.padded.json
// RUN: perf compare --baseline packed -e duration_time/operations -- spinlock.packed.json spinlock.padded.json
// TIP: std::thread::scope and std::sync::atomic stay in the standard library; #[repr(align(64))] gives each counter its own cache line; --thread.affinity=none spreads the two workers across CPUs; add -e L1-dcache-load-misses,LLC-load-misses to see coherence traffic

use std::hint::spin_loop;
use std::sync::atomic::{AtomicBool, AtomicI64, Ordering};
use std::thread;

struct Spinlock {
    locked: AtomicBool,
    value: AtomicI64,
}

impl Spinlock {
    fn new() -> Self {
        Self {
            locked: AtomicBool::new(false),
            value: AtomicI64::new(0),
        }
    }

    fn increment(&self, value: i64) -> i64 {
        while self.locked.swap(true, Ordering::Acquire) {
            spin_loop();
        }
        let mut next = self.value.load(Ordering::Relaxed);
        for i in 0..64 {
            next = next * 3 + value + i;
        }
        self.value.store(next, Ordering::Relaxed);
        self.locked.store(false, Ordering::Release);
        next
    }
}

#[no_mangle]
pub extern "C" fn atomic_contention() -> i64 {
    let counter = AtomicI64::new(0);
    thread::scope(|scope| {
        let worker = || {
            let mut sum = 0;
            for _ in 0..2048 {
                sum += counter.fetch_add(1, Ordering::Relaxed) + 1;
            }
            sum
        };
        let first = scope.spawn(worker);
        let second = scope.spawn(worker);
        first.join().unwrap() + second.join().unwrap()
    })
}

#[no_mangle]
pub extern "C" fn spinlock_contention() -> i64 {
    let lock = Spinlock::new();
    thread::scope(|scope| {
        let worker = || {
            let mut sum = 0;
            for _ in 0..2048 {
                sum += lock.increment(1);
            }
            sum
        };
        let first = scope.spawn(worker);
        let second = scope.spawn(worker);
        first.join().unwrap() + second.join().unwrap()
    })
}

struct PackedCounters {
    counters: [AtomicI64; 2],
}

#[repr(align(64))]
struct PaddedSlot {
    value: AtomicI64,
}

struct PaddedCounters {
    slots: [PaddedSlot; 2],
}

#[no_mangle]
pub extern "C" fn packed_contention() -> i64 {
    let counters = PackedCounters {
        counters: [AtomicI64::new(0), AtomicI64::new(0)],
    };
    thread::scope(|scope| {
        let counters = &counters;
        for index in 0..2usize {
            scope.spawn(move || {
                for _ in 0..4096 {
                    counters.counters[index].fetch_add(1, Ordering::Relaxed);
                }
            });
        }
    });
    counters.counters[0].load(Ordering::Relaxed) + counters.counters[1].load(Ordering::Relaxed)
}

#[no_mangle]
pub extern "C" fn padded_contention() -> i64 {
    let counters = PaddedCounters {
        slots: [PaddedSlot { value: AtomicI64::new(0) }, PaddedSlot { value: AtomicI64::new(0) }],
    };
    thread::scope(|scope| {
        let counters = &counters;
        for index in 0..2usize {
            scope.spawn(move || {
                for _ in 0..4096 {
                    counters.slots[index].value.fetch_add(1, Ordering::Relaxed);
                }
            });
        }
    });
    counters.slots[0].value.load(Ordering::Relaxed) + counters.slots[1].value.load(Ordering::Relaxed)
}
