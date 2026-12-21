// Dependency chains: serial versus paired accumulators with identical results.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 -c %s -o %t.o
// RUN: perf benchmark %t.o:reduce_chain -n chain -e duration_time --data.arg0=1000 --json %t.reduce_chain.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:reduce_pairs -n pairs -e duration_time --data.arg0=1000 --json %t.reduce_pairs.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf compare --baseline chain -e duration_time/operations -- %t.reduce_chain.json %t.reduce_pairs.json
// RUN: perf analyze %t.o:reduce_chain -e index,assembly-intel,latency,throughput --data.arg0=64
// TIP: pin -m throughput for the loop or --branch=predictable for the loop condition; add -e cycles,instructions,@ipc

#include <stdint.h>

uint64_t reduce_chain(int64_t n) {
    uint64_t sum = 0;
    for (int64_t i = 0; i < n; ++i) {
        const uint64_t v = (uint64_t)i;
        sum += v * v + 3 * v + 1;
    }
    return sum;
}

uint64_t reduce_pairs(int64_t n) {
    uint64_t a = 0;
    uint64_t b = 0;
    int64_t i = 0;
    for (; i + 1 < n; i += 2) {
        const uint64_t v = (uint64_t)i;
        const uint64_t w = (uint64_t)(i + 1);
        a += v * v + 3 * v + 1;
        b += w * w + 3 * w + 1;
    }
    if (i < n) {
        const uint64_t v = (uint64_t)i;
        a += v * v + 3 * v + 1;
    }
    return a + b;
}
