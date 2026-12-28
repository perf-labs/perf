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
// RUN: gcc -O3 -std=c2x -c prefetch.c -o prefetch.c.o
// RUN: perf benchmark prefetch.c.o:chase_plain -m throughput -n plain --icache=hot --itlb=hot --config.backend.loop.runs=1 --config.backend.samples=2 --config.backend.iterations=3 --json > prefetch.plain.json
// RUN: perf benchmark prefetch.c.o:chase_prefetch -m throughput -n prefetch --icache=hot --itlb=hot --config.backend.loop.runs=1 --config.backend.samples=2 --config.backend.iterations=3 --json > prefetch.prefetch.json
// RUN: perf compare --baseline plain -e duration_time/operations -- prefetch.plain.json prefetch.prefetch.json
// RUN: perf analyze prefetch.c.o:chase_prefetch -e index,assembly-intel --config.backend.explore.steps=128 --config.backend.explore.states=32
// TIP: prefetching the node 32 steps ahead hides dependent L2 latency in the pointer chase; -m throughput compares per-call throughput; tune the distance and node count; --config.backend.loop.runs=1 keeps the noisy trace quick (raise it for minimum-of-runs)

#include <stdint.h>

struct Node {
    uint64_t value;
    const struct Node* next;
    const struct Node* ahead;
};

[[nodiscard]] static inline uint64_t step(const uint64_t value, const uint64_t mask) {
    return (value * 1664525ull + 1013904223ull) & mask;
}

[[nodiscard]] [[gnu::noinline]] uint64_t chase_plain(void) {
    const long count = 512;
    const uint64_t mask = (uint64_t)count - 1;
    struct Node nodes[512];
    for (long i = 0; i < count; ++i) {
        nodes[i].value = (uint64_t)i * 3 + 1;
        nodes[i].next = &nodes[step((uint64_t)i, mask)];
    }
    const struct Node* current = &nodes[0];
    uint64_t sum = 0;
    for (long i = 0; i < count; ++i) {
        sum += current->value;
        current = current->next;
    }
    return sum;
}

[[nodiscard]] [[gnu::noinline]] uint64_t chase_prefetch(void) {
    const long count = 512;
    const uint64_t mask = (uint64_t)count - 1;
    const uint64_t distance = 32;
    uint64_t a_pow = 1;
    uint64_t c_pow = 0;
    for (uint64_t d = 0; d < distance; ++d) {
        a_pow *= 1664525ull;
        c_pow = c_pow * 1664525ull + 1013904223ull;
    }
    struct Node nodes[512];
    for (long i = 0; i < count; ++i) {
        nodes[i].value = (uint64_t)i * 3 + 1;
        nodes[i].next = &nodes[step((uint64_t)i, mask)];
        nodes[i].ahead = &nodes[(a_pow * (uint64_t)i + c_pow) & mask];
    }
    const struct Node* current = &nodes[0];
    uint64_t sum = 0;
    for (long i = 0; i < count; ++i) {
        __builtin_prefetch(current->ahead, 0, 3);
        sum += current->value;
        current = current->next;
    }
    return sum;
}
