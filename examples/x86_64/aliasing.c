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
// RUN: gcc -O3 -std=c2x -c aliasing.c -o aliasing.c.o
// RUN: perf benchmark aliasing.c.o:scan_alias --data.arg1=14 --data.arg2=4092 -m latency -n alias --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > aliasing.alias.json
// RUN: perf benchmark aliasing.c.o:scan_alias --data.arg1=14 --data.arg2=4160 -m latency -n padded --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > aliasing.padded.json
// RUN: perf compare -g mode --baseline alias -e duration_time/operations -- aliasing.alias.json aliasing.padded.json
// TIP: 4092 is 4096 - sizeof(float), so the next iteration's load of b[i + 1] has the same low 12 address bits as the previous store to a[i] (4 KiB aliasing); 4160 avoids it; count * stride sizes the heap buffer automatically

#include <stdint.h>

[[nodiscard]] [[gnu::noinline]] float scan_alias(float* values, const long count, const long offset) {
    float* a = values;
    float* b = (float*)((char*)values + offset);
    for (long pass = 0; pass < 128; ++pass) {
        for (long i = 0; i < count; ++i) {
            a[i] += b[i];
        }
    }
    return a[0];
}
