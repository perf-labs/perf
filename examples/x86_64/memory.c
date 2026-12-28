// The MIT License (MIT)
//
// Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -g -std=c2x -c memory.c -o memory.c.o
// RUN: perf benchmark memory.c.o:sum_strided -m latency --data.arg1=128 --data.arg2=512 --dcache=hot,warm,cool,cold --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > memory.c.sweep.json
// RUN: perf view -e duration_time/operations -g config.dcache --stat min,median -- memory.c.sweep.json
// RUN: perf plot --backend=ascii --figure.figsize='[5,3]' -e duration_time/operations -g config.dcache -t bar -- memory.c.sweep.json
// RUN: perf benchmark memory.c.o:sum_scores --data.arg1=64 --dcache=hot --dtlb=hot --icache=hot --itlb=hot -m throughput -n aos --config.backend.samples=2 --config.backend.iterations=3 --json > memory.c.aos.json
// RUN: perf benchmark memory.c.o:sum_scores_soa --data.arg1=64 --dcache=hot --dtlb=hot --icache=hot --itlb=hot -m throughput -n soa --config.backend.samples=2 --config.backend.iterations=3 --json > memory.c.soa.json
// RUN: perf compare --baseline aos -e duration_time/operations -- memory.c.aos.json memory.c.soa.json
// RUN: perf benchmark memory.c.o:sum_conflict --data.arg1=14 --data.arg2=4096 -m latency -n conflict --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > memory.c.conflict.json
// RUN: perf benchmark memory.c.o:sum_conflict --data.arg1=14 --data.arg2=4160 -m latency -n padded --dcache=hot --dtlb=hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > memory.c.padded.json
// RUN: perf compare -g mode --baseline conflict -e duration_time/operations -- memory.c.conflict.json memory.c.padded.json
// RUN: perf analyze memory.c.o:sum_scores -e index,assembly-intel,field-name,field-offset,field-size,source-debug --config.backend.explore.steps=128 --config.backend.explore.states=32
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
    for (int64_t pass = 0; pass < 16; ++pass) {
        for (int64_t i = 0; i < count; ++i) {
            uint64_t* slot = (uint64_t*)(base + i * stride);
            *slot += (uint64_t)pass;
            sum += *slot;
        }
    }
    return sum;
}
