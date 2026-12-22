// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c2x -c prefetch.c -o prefetch.c.o
// RUN: perf benchmark prefetch.c.o:chase_plain -m throughput -n plain --icache=hot --itlb=hot --config.backend.loop.runs=1 --json prefetch.plain.json
// RUN: perf benchmark prefetch.c.o:chase_prefetch -m throughput -n prefetch --icache=hot --itlb=hot --config.backend.loop.runs=1 --json prefetch.prefetch.json
// RUN: perf compare --baseline plain -e duration_time/operations -- prefetch.plain.json prefetch.prefetch.json
// RUN: perf analyze prefetch.c.o:chase_prefetch -e index,assembly-intel
// TIP: prefetching the node 32 steps ahead hides dependent L2 latency in the pointer chase; -m throughput compares per-call throughput; tune the distance and node count; --config.backend.loop.runs=1 keeps the noisy trace quick (raise it for minimum-of-runs); pin --branch=predictable --dcache=hot for faster runs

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
    const long count = 4096;
    const uint64_t mask = (uint64_t)count - 1;
    struct Node nodes[4096];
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
    const long count = 4096;
    const uint64_t mask = (uint64_t)count - 1;
    const uint64_t distance = 32;
    uint64_t a_pow = 1;
    uint64_t c_pow = 0;
    for (uint64_t d = 0; d < distance; ++d) {
        a_pow *= 1664525ull;
        c_pow = c_pow * 1664525ull + 1013904223ull;
    }
    struct Node nodes[4096];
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
