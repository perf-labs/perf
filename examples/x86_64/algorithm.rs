// The MIT License (MIT)
//
// Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --crate-type=cdylib -C opt-level=3 -C panic=abort algorithm.rs -o algorithm.so
// RUN: perf benchmark algorithm.so:sum_chain --data.arg0=4096 -m latency -n chain --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > algorithm.chain.json
// RUN: perf benchmark algorithm.so:sum_pairs --data.arg0=4096 -m latency -n pairs --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > algorithm.pairs.json
// RUN: perf compare -g mode -e duration_time/operations -- algorithm.chain.json algorithm.pairs.json
// RUN: perf benchmark algorithm.so:sum_serial --data.arg0=16384 --thread.affinity=none -m latency -n serial --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > algorithm.serial.json
// RUN: perf benchmark algorithm.so:sum_parallel --data.arg0=16384 --thread.affinity=none -m latency -n parallel --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > algorithm.parallel.json
// RUN: perf compare -g mode -e duration_time/operations -- algorithm.serial.json algorithm.parallel.json
// RUN: perf benchmark algorithm.so:count_hash --data.arg0=50000 -m latency -n hash --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > algorithm.hash.json
// RUN: perf benchmark algorithm.so:count_btree --data.arg0=50000 -m latency -n btree --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > algorithm.btree.json
// RUN: perf compare -g mode -e duration_time/operations -- algorithm.hash.json algorithm.btree.json
// RUN: perf benchmark algorithm.so:sort_unstable --data.arg0=30000 -m latency -n unstable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > algorithm.unstable.json
// RUN: perf benchmark algorithm.so:sort_stable --data.arg0=30000 -m latency -n stable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > algorithm.stable.json
// RUN: perf compare -g mode -e duration_time/operations -- algorithm.unstable.json algorithm.stable.json
// RUN: perf benchmark algorithm.so:string_hash --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput -n string --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3
// RUN: perf analyze algorithm.so:count_hash -e index,assembly-intel,source-decompile-rust --data.arg0=1000 --config.backend.explore.steps=128 --config.backend.explore.states=32
// TIP: Accumulator owns the four partial sums (one dependency chain vs ILP lanes) and Histogram owns the counts map; sweep --data.arg0='[1000,50000,1000000]'; string_hash shows --data[ADDR:]=text; threads need --thread.affinity=none; no config pins: perf sweeps and prunes branch/cache tiers itself

use std::collections::{BTreeMap, HashMap};

struct Accumulator {
    partials: [f64; 4],
}

impl Accumulator {
    fn new() -> Self {
        Self { partials: [0.0; 4] }
    }

    fn add_range(&mut self, begin: usize, end: usize, passes: usize) {
        let [s0, s1, s2, s3] = &mut self.partials;
        for _ in 0..passes {
            let mut x = begin as f64 + 0.5;
            let mut i = begin;
            while i + 3 < end {
                *s0 += x * x;
                *s1 += (x + 1.0) * (x + 1.0);
                *s2 += (x + 2.0) * (x + 2.0);
                *s3 += (x + 3.0) * (x + 3.0);
                x += 4.0;
                i += 4;
            }
            while i < end {
                *s0 += x * x;
                x += 1.0;
                i += 1;
            }
        }
    }

    fn total(&self) -> f64 {
        let [s0, s1, s2, s3] = self.partials;
        (s0 + s1) + (s2 + s3)
    }
}

struct Histogram {
    counts: HashMap<u64, usize>,
}

impl Histogram {
    fn new() -> Self {
        Self { counts: HashMap::new() }
    }

    fn add(&mut self, key: u64) {
        *self.counts.entry(key).or_insert(0) += 1;
    }

    fn distinct(&self) -> usize {
        self.counts.len()
    }
}

struct OrderedHistogram {
    counts: BTreeMap<u64, usize>,
}

impl OrderedHistogram {
    fn new() -> Self {
        Self { counts: BTreeMap::new() }
    }

    fn add(&mut self, key: u64) {
        *self.counts.entry(key).or_insert(0) += 1;
    }

    fn distinct(&self) -> usize {
        self.counts.len()
    }
}

fn key_of(index: usize) -> u64 {
    (index as u64).wrapping_mul(2_654_435_761) % 1024
}

#[no_mangle]
pub extern "C" fn sum_chain(count: i64) -> f64 {
    let end = count.max(0) as usize;
    let mut sum = 0.0;
    let mut x = 0.5;
    let mut i = 0usize;
    while i < end {
        sum += x * x;
        x += 1.0;
        i += 1;
    }
    sum
}

#[no_mangle]
pub extern "C" fn sum_pairs(count: i64) -> f64 {
    let end = count.max(0) as usize;
    let mut accumulator = Accumulator::new();
    accumulator.add_range(0, end, 1);
    accumulator.total()
}

#[no_mangle]
pub extern "C" fn sum_serial(count: i64) -> f64 {
    let end = count.max(0) as usize;
    let mut accumulator = Accumulator::new();
    accumulator.add_range(0, end, 64);
    accumulator.total()
}

#[no_mangle]
pub extern "C" fn sum_parallel(count: i64) -> f64 {
    let end = count.max(0) as usize;
    let chunk = end.div_ceil(4).max(1);
    std::thread::scope(|scope| {
        let handles: Vec<_> = (0..end)
            .step_by(chunk)
            .map(|begin| {
                let part_end = (begin + chunk).min(end);
                scope.spawn(move || {
                    let mut accumulator = Accumulator::new();
                    accumulator.add_range(begin, part_end, 64);
                    accumulator.total()
                })
            })
            .collect();
        handles
            .into_iter()
            .map(|handle| handle.join().unwrap())
            .sum()
    })
}

#[no_mangle]
pub extern "C" fn count_hash(count: i64) -> usize {
    let end = count.max(0) as usize;
    let mut histogram = Histogram::new();
    for index in 0..end {
        histogram.add(key_of(index));
    }
    histogram.distinct()
}

#[no_mangle]
pub extern "C" fn count_btree(count: i64) -> usize {
    let end = count.max(0) as usize;
    let mut histogram = OrderedHistogram::new();
    for index in 0..end {
        histogram.add(key_of(index));
    }
    histogram.distinct()
}

fn sort_values(count: usize) -> Vec<i64> {
    (0..count)
        .map(|i| (i as i64).wrapping_mul(2_654_435_761) % 1_000_003 - 500_000)
        .collect()
}

#[no_mangle]
pub extern "C" fn sort_unstable(count: i64) -> i64 {
    let mut values = sort_values(count.max(0) as usize);
    values.sort_unstable();
    values.iter().sum()
}

#[no_mangle]
pub extern "C" fn sort_stable(count: i64) -> i64 {
    let mut values = sort_values(count.max(0) as usize);
    values.sort();
    values.iter().sum()
}

#[no_mangle]
pub unsafe extern "C" fn string_hash(text: *const u8, length: usize) -> u64 {
    let bytes = unsafe { std::slice::from_raw_parts(text, length) };
    let mut hash = 1_469_598_103_934_665_603u64;
    for &byte in bytes {
        hash ^= byte as u64;
        hash = hash.wrapping_mul(1_099_511_628_211);
    }
    hash
}
