// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c2x -c inline.c -o inline.c.o
// RUN: perf benchmark inline.c.o:apply_slow --data.arg1=64 -m throughput -n slow --json inline.c.slow.json
// RUN: perf benchmark inline.c.o:apply_fast --data.arg1=64 -m throughput -n fast --json inline.c.fast.json
// RUN: perf compare --baseline slow -e duration_time/operations -- inline.c.slow.json inline.c.fast.json
// RUN: perf analyze inline.c.o:apply_slow -e index,assembly-intel,latency
// TIP: analyze apply_fast to see the call disappear; pin --branch=predictable for faster runs; try [[gnu::always_inline]], templates, or -flto

#include <stdint.h>

[[nodiscard]] [[gnu::noinline]] int64_t scale_slow(const int64_t x) {
    return x * 3 + 1;
}

[[nodiscard]] [[gnu::always_inline]] static inline int64_t scale_fast(const int64_t x) {
    return x * 3 + 1;
}

[[nodiscard]] int64_t apply_slow(const int64_t* values, const int64_t count) {
    int64_t sum = 0;
    for (int64_t i = 0; i < count; ++i) {
        sum += scale_slow(values[i]);
    }
    return sum;
}

[[nodiscard]] int64_t apply_fast(const int64_t* values, const int64_t count) {
    int64_t sum = 0;
    for (int64_t i = 0; i < count; ++i) {
        sum += scale_fast(values[i]);
    }
    return sum;
}
