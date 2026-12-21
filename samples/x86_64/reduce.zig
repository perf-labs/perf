// Dependency chains: serial versus paired accumulators with identical results.
// REQUIRES: x86_64, zig
// RUN: zig build-obj -O ReleaseFast %s -femit-bin=%t.o
// RUN: perf benchmark %t.o:reduce_chain -n chain -e duration_time --data.arg0=1000 --json %t.reduce_chain.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:reduce_pairs -n pairs -e duration_time --data.arg0=1000 --json %t.reduce_pairs.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf compare --baseline chain -e duration_time/operations -- %t.reduce_chain.json %t.reduce_pairs.json
// RUN: perf analyze %t.o:reduce_chain -e index,assembly-intel,latency,throughput --data.arg0=64
// TIP: pin -m throughput for the loop or --branch=predictable for the loop condition; add -e cycles,instructions,@ipc

fn term(v: u64) u64 {
    return (v *% v) +% (3 *% v) +% 1;
}

export fn reduce_chain(n: i64) u64 {
    var sum: u64 = 0;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        sum +%= term(@intCast(i));
    }
    return sum;
}

export fn reduce_pairs(n: i64) u64 {
    var a: u64 = 0;
    var b: u64 = 0;
    var i: i64 = 0;
    while (i + 1 < n) : (i += 2) {
        a +%= term(@intCast(i));
        b +%= term(@intCast(i + 1));
    }
    if (i < n) {
        a +%= term(@intCast(i));
    }
    return a +% b;
}
