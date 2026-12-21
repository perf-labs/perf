// Counter methods: pure and stateful variants.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 -c %s -o %t.o
// RUN: perf benchmark %t.o:counter_mix -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:counter_accumulate --data.arg0=0x4200000000 --data.arg1=1000 '--data[0x4200000000:]=1' '--data[0x4200000008:]=3' -m throughput --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin -m throughput for the loop, --branch=predictable for the condition, or --dcache=hot for the state; add -e cycles

#include <stdint.h>

typedef struct {
    int64_t value;
    int64_t step;
} Counter;

int64_t counter_mix(int64_t x) {
    int64_t h = x;
    for (int i = 0; i < 8; ++i) {
        h = h * 6364136223846793005LL + 1442695040888963407LL;
        h ^= h >> 33;
    }
    return h;
}

int64_t counter_accumulate(Counter* self, int64_t n) {
    int64_t result = self->value;
    for (int64_t i = 0; i < n; ++i) {
        result += self->value;
        self->value += self->step;
    }
    return result;
}
