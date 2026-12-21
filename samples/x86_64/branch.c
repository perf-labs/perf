// Branch prediction: conditional versus branchless selection.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 -c %s -o %t.o
// RUN: perf benchmark %t.o:branchy -e duration_time --data.arg0='[0,1]' --json %t.branchy.json -m throughput --branch=predictable,unpredictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf view -e duration_time/operations -g config.branch --stat min,median -- %t.branchy.json
// RUN: perf benchmark %t.o:branchless -e duration_time --data.arg0='[0,1]' --json %t.branchless.json -m throughput --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf compare --baseline branchy -g mode -e duration_time/operations -- %t.branchy.json %t.branchless.json
// RUN: perf analyze %t.o:branchy -e index,assembly-intel,latency,throughput --data.arg0=1
// TIP: pin --branch=predictable (or unpredictable) for the condition or -m throughput; add -e cycles,branch-misses

#include <stdint.h>

int64_t branchy(int64_t x) {
    if (x & 1) {
        return x * 3 + 1;
    }
    return x * 2 + 5;
}

int64_t branchless(int64_t x) {
    const int64_t mask = -(x & 1);
    return ((x * 3 + 1) & mask) | ((x * 2 + 5) & ~mask);
}
