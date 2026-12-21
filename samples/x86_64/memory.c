// Memory hierarchy: contiguous versus strided traversal of heap-backed input.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 -c %s -o %t.o
// RUN: perf benchmark %t.o:sum_strided -e duration_time --data.arg1=64 --data.arg2=512 --json %t.memory_cache.json -m latency --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf view -e duration_time/operations -g config.dcache --stat min,median -- %t.memory_cache.json
// RUN: perf plot --backend=ascii --figure.figsize='[5,3]' -e duration_time/operations -g config.dcache -t bar -- %t.memory_cache.json
// RUN: perf benchmark %t.o:sum_contiguous -e duration_time --data.arg1=64 --json %t.memory_contiguous.json -m throughput --dcache=hot --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot or --dtlb=hot for memory accesses; use -m latency or -m throughput; try --heap.mode=zero

#include <stdint.h>

uint64_t sum_contiguous(const uint64_t* values, int64_t count) {
    uint64_t sum = 0;
    for (int64_t i = 0; i < count; ++i) {
        sum += values[i];
    }
    return sum;
}

uint64_t sum_strided(const uint64_t* values, int64_t count, int64_t stride) {
    const char* base = (const char*)values;
    uint64_t sum = 0;
    for (int64_t i = 0; i < count; ++i) {
        sum += *(const uint64_t*)(base + i * stride);
    }
    return sum;
}
