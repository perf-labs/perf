// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -g -std=c2x -c memory.c -o memory.c.o
// RUN: perf benchmark memory.c.o:sum_strided -m latency --data.arg1=128 --data.arg2=512 --dcache=hot,warm,cool,cold --dtlb=hot --icache=hot --itlb=hot | perf view -e duration_time/operations -g config.dcache --stat min,median
// RUN: perf benchmark memory.c.o:sum_strided -m latency --data.arg1=128 --data.arg2=512 --dcache=hot,warm,cool,cold --dtlb=hot --icache=hot --itlb=hot | perf plot --backend=ascii --figure.figsize='[5,3]' -e duration_time/operations -g config.dcache -t bar
// RUN: perf benchmark memory.c.o:sum_scores --data.arg1=64 --dcache=hot --dtlb=hot --icache=hot --itlb=hot -m throughput -n aos --json memory.c.aos.json
// RUN: perf benchmark memory.c.o:sum_scores_soa --data.arg1=64 --dcache=hot --dtlb=hot --icache=hot --itlb=hot -m throughput -n soa --json memory.c.soa.json
// RUN: perf compare --baseline aos -e duration_time/operations -- memory.c.aos.json memory.c.soa.json
// RUN: perf benchmark memory.c.o:sum_conflict --data.arg1=14 --data.arg2=4096 -m latency -n conflict --dcache=hot --dtlb=hot --icache=hot --itlb=hot --json memory.c.conflict.json
// RUN: perf benchmark memory.c.o:sum_conflict --data.arg1=14 --data.arg2=4160 -m latency -n padded --dcache=hot --dtlb=hot --icache=hot --itlb=hot --json memory.c.padded.json
// RUN: perf compare -g mode --baseline conflict -e duration_time/operations -- memory.c.conflict.json memory.c.padded.json
// RUN: perf analyze memory.c.o:sum_scores -e index,assembly-intel,field-name,field-offset,field-size,source-debug
// TIP: sweep --dtlb=hot,cold for page walks and --dcache=hot,warm,cool,cold for cache tiers; 4096-byte stride maps every line to the same L1 set while 4160 spreads them across sets; alignas(64) the hot field; add -e L1-dcache-load-misses,LLC-load-misses

#include <stdint.h>

typedef struct {
    int64_t score;
    double x;
    double y;
    double z;
} Point;

[[nodiscard]] uint64_t sum_strided(const uint64_t* values, const int64_t count, const int64_t stride) {
    const char* base = (const char*)values;
    uint64_t sum = 0;
    for (int64_t i = 0; i < count; ++i) {
        sum += *(const uint64_t*)(base + i * stride);
    }
    return sum;
}

[[nodiscard]] int64_t sum_scores(const Point* points, const int64_t count) {
    int64_t sum = 0;
    for (int64_t i = 0; i < count; ++i) {
        sum += points[i].score;
    }
    return sum;
}

[[nodiscard]] int64_t sum_scores_soa(const int64_t* scores, const int64_t count) {
    int64_t sum = 0;
    for (int64_t i = 0; i < count; ++i) {
        sum += scores[i];
    }
    return sum;
}

[[nodiscard]] uint64_t sum_conflict(uint64_t* values, const int64_t count, const int64_t stride) {
    const char* base = (const char*)values;
    uint64_t sum = 0;
    for (int64_t pass = 0; pass < 512; ++pass) {
        for (int64_t i = 0; i < count; ++i) {
            uint64_t* slot = (uint64_t*)(base + i * stride);
            *slot += (uint64_t)pass;
            sum += *slot;
        }
    }
    return sum;
}
