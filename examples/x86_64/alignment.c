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

// REQUIRES: x86_64, clang
// RUN: clang -O3 -std=c2x -g alignment.c -o alignment.c.bin
// RUN: ./alignment.c.bin 1000 > alignment.c.expected
// RUN: perf profile -f stage_hot --json --output alignment.c.hot.json -- ./alignment.c.bin 100000 > /dev/null
// RUN: perf optimize alignment.c.bin --list -- alignment.c.hot.json
// RUN: perf optimize alignment.c.bin -o alignment.c.opt --opt peephole,branch,layout,align --json > alignment.c.report.json -- alignment.c.hot.json
// RUN: python3 -c "import json; r=json.load(open('alignment.c.report.json')); hot=next(f for f in r['functions'] if f['name']=='stage_hot'); cold=next(f for f in r['functions'] if f['name']=='cold_a'); assert r['layout'] and not r['layout_skipped'] and hot['new_address'] < cold['new_address'] and hot['new_address'] % 64 == 0, r; print('REWRITTEN')"
// RUN: ./alignment.c.opt 1000 > alignment.c.actual
// RUN: diff alignment.c.expected alignment.c.actual
// RUN: perf analyze alignment.c.bin:cold_a -e encoding,assembly-intel --json > alignment.c.before.json --config.backend.explore.steps=128 --config.backend.explore.states=32
// RUN: perf analyze alignment.c.opt:cold_a -e encoding,assembly-intel --json > alignment.c.after.json --config.backend.explore.steps=128 --config.backend.explore.states=32
// RUN: perf compare --json > alignment.c.proof.json -- alignment.c.before.json alignment.c.after.json
// RUN: python3 -c "import json; r=json.load(open('alignment.c.proof.json'))[0]; assert r['proven'] and r['equivalent'], r; print('EQUIVALENT')"
// TIP: [[gnu::aligned(64)]] aligns the function and local scratch buffer; [[clang::code_align(64)]] aligns the hot loop; optimize layout,align reorders hot functions first and aligns them; analyze before/after + compare proves equivalence; --func.order=original,random emulates reordering during benchmarking (see layout.rs)

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

[[nodiscard]] [[gnu::noinline, gnu::aligned(16)]] uint64_t cold_a(const uint64_t value) {
    return value * 7 + 3;
}

[[nodiscard]] [[gnu::noinline, gnu::aligned(16)]] uint64_t cold_b(const uint64_t value) {
    return value * 11 - 5;
}

[[nodiscard]] [[gnu::noinline, gnu::aligned(64)]] uint64_t stage_hot(const uint64_t value, const long count) {
    [[gnu::aligned(64)]] uint64_t scratch[8] = {0};
    uint64_t state = value ^ 0x9e3779b97f4a7c15ULL;
    [[clang::code_align(64)]]
    for (long i = 0; i < count; ++i) {
        state ^= state >> 33;
        state *= 0xff51afd7ed558ccdULL;
        state ^= state >> 33;
        scratch[(uint64_t)i & 7] += state;
    }
    return state + scratch[0] + scratch[7];
}

int main(const int argc, const char** argv) {
    const long count = argc > 1 ? atol(argv[1]) : 10000;
    uint64_t acc = 0x243f6a8885a308d3ULL;
    for (long i = 0; i < count; ++i) {
        acc += stage_hot(acc, 8);
        if ((i & 255) == 0) {
            acc ^= cold_a(acc) + cold_b(acc);
        }
    }
    printf("%llu\n", (unsigned long long)acc);
    return 0;
}
