// Code markers: PERF_LABEL regions, live profiling, and region benchmarking.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=gnu17 -I %S/../../lib %s -o %t.bin
// RUN: perf profile -f work -e duration_time --json %t.func.json -- %t.bin
// RUN: perf profile -f loop_begin..loop_end -e duration_time --json %t.region.json -- %t.bin
// RUN: perf benchmark %t.bin:loop_begin..loop_end --data.arg0=100 -m throughput -e duration_time --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf view -e duration_time/operations -g name --stat min,median -- %t.func.json %t.region.json
// TIP: pin -m throughput or --branch=predictable; try -f work or -f loop_begin..loop_end

#include "perf/perf.h"

__attribute__((noinline)) int work(int n) {
    int sum = 0;
    PERF_LABEL(loop_begin);
    for (int i = 0; i < n; ++i) {
        sum += i;
    }
    PERF_LABEL(loop_end);
    return sum;
}

int main(void) { return work(100) == 4950 ? 0 : 1; }
