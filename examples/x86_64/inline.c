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
// RUN: gcc -O3 -std=c2x -c inline.c -o inline.c.o
// RUN: perf benchmark inline.c.o:apply_slow --data.arg1=64 -m throughput -n slow --config.backend.samples=2 --config.backend.iterations=3 --json > inline.c.slow.json
// RUN: perf benchmark inline.c.o:apply_fast --data.arg1=64 -m throughput -n fast --config.backend.samples=2 --config.backend.iterations=3 --json > inline.c.fast.json
// RUN: perf compare --baseline slow -e duration_time/operations -- inline.c.slow.json inline.c.fast.json
// TIP: try [[gnu::always_inline]], templates, or -flto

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
