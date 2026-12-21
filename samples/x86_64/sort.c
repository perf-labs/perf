// Heap-backed sorting: pointer-and-length input, data scaling, and in-place writes.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 -c %s -o %t.o
// RUN: perf benchmark %t.o:sort_bench -m throughput -e duration_time --data.arg1=16 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.sort.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.sort.json
// RUN: perf benchmark %t.o:sort_bench -m throughput -e duration_time --data.arg1='[8,16,32]' --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.scale.json
// RUN: perf view -e duration_time/operations -g data.rsi --stat min,median -- %t.scale.json
// TIP: pin -m throughput, --branch=predictable, or --dcache=hot; vary --data.arg1='[8,16,32,64]'

#include <stdint.h>

uint64_t sort_bench(uint64_t* values, int64_t count) {
    for (int64_t i = 1; i < count; ++i) {
        const uint64_t key = values[i];
        int64_t j = i - 1;
        while (j >= 0 && values[j] > key) {
            values[j + 1] = values[j];
            --j;
        }
        values[j + 1] = key;
    }
    return count > 0 ? values[0] : 0;
}
