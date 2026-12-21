// Branch prediction: conditional versus branchless selection.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 %s -o %t.o
// RUN: perf benchmark %t.o:branchy -e duration_time --data.arg0='[0,1]' --json %t.branchy.json -m throughput --branch=predictable,unpredictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf view -e duration_time/operations -g config.branch --stat min,median -- %t.branchy.json
// RUN: perf benchmark %t.o:branchless -e duration_time --data.arg0='[0,1]' --json %t.branchless.json -m throughput --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf compare --baseline branchy -g mode -e duration_time/operations -- %t.branchy.json %t.branchless.json
// RUN: perf analyze %t.o:branchy -e index,assembly-intel,latency,throughput --data.arg0=1
// TIP: pin --branch=predictable (or unpredictable) for the condition or -m throughput; add -e cycles,branch-misses

#[no_mangle]
pub extern "C" fn branchy(x: i64) -> i64 {
    if x & 1 != 0 {
        x.wrapping_mul(3).wrapping_add(1)
    } else {
        x.wrapping_mul(2).wrapping_add(5)
    }
}

#[no_mangle]
pub extern "C" fn branchless(x: i64) -> i64 {
    let mask = -(x & 1);
    let a = x.wrapping_mul(3).wrapping_add(1);
    let b = x.wrapping_mul(2).wrapping_add(5);
    (a & mask) | (b & !mask)
}
