// Dependency chains: serial versus paired accumulators with identical results.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 %s -o %t.o
// RUN: perf benchmark %t.o:reduce_chain -n chain -e duration_time --data.arg0=1000 --json %t.reduce_chain.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:reduce_pairs -n pairs -e duration_time --data.arg0=1000 --json %t.reduce_pairs.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf compare --baseline chain -e duration_time/operations -- %t.reduce_chain.json %t.reduce_pairs.json
// RUN: perf analyze %t.o:reduce_chain -e index,assembly-intel,latency,throughput --data.arg0=64
// TIP: pin -m throughput for the loop or --branch=predictable for the loop condition; add -e cycles,instructions,@ipc

fn term(v: u64) -> u64 {
    v.wrapping_mul(v)
        .wrapping_add(3u64.wrapping_mul(v))
        .wrapping_add(1)
}

#[no_mangle]
pub extern "C" fn reduce_chain(n: i64) -> u64 {
    let mut sum = 0u64;
    let mut i = 0i64;
    while i < n {
        sum = sum.wrapping_add(term(i as u64));
        i += 1;
    }
    sum
}

#[no_mangle]
pub extern "C" fn reduce_pairs(n: i64) -> u64 {
    let mut a = 0u64;
    let mut b = 0u64;
    let mut i = 0i64;
    while i + 1 < n {
        a = a.wrapping_add(term(i as u64));
        b = b.wrapping_add(term((i + 1) as u64));
        i += 2;
    }
    if i < n {
        a = a.wrapping_add(term(i as u64));
    }
    a.wrapping_add(b)
}
