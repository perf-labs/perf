// Code markers: perf_label regions, live profiling, and region benchmarking.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 -C opt-level=3 -C panic=abort %s -o %t.bin
// RUN: perf benchmark %t.bin:loop_begin..loop_end --data.arg0=100 -m throughput -e duration_time --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.region.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.region.json
// RUN: perf analyze %t.bin:work -e index,assembly-intel,latency,throughput
// TIP: pin -m throughput or --branch=predictable; try -f loop_begin..loop_end

include!("../../lib/perf/perf.rs");

#[inline(never)]
#[no_mangle]
pub extern "C" fn work(n: i32) -> i32 {
    let mut sum = 0i32;
    perf_label!(loop_begin);
    let mut i = 0i32;
    while i < n {
        sum += i;
        i += 1;
    }
    perf_label!(loop_end);
    sum
}

fn main() {
    let _ = work(100);
}
