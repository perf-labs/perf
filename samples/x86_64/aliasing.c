// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c2x -c aliasing.c -o aliasing.c.o
// RUN: perf benchmark aliasing.c.o:scan_alias --data.arg1=14 --data.arg2=4092 -m latency -n alias --icache=hot --itlb=hot --json aliasing.alias.json
// RUN: perf benchmark aliasing.c.o:scan_alias --data.arg1=14 --data.arg2=4160 -m latency -n padded --icache=hot --itlb=hot --json aliasing.padded.json
// RUN: perf compare -g mode --baseline alias -e duration_time/operations -- aliasing.alias.json aliasing.padded.json
// RUN: perf analyze aliasing.c.o:scan_alias -e index,assembly-intel
// TIP: 4092 is 4096 - sizeof(float), so the next iteration's load of b[i + 1] has the same low 12 address bits as the previous store to a[i] (4 KiB aliasing); 4160 avoids it; count * stride sizes the heap buffer automatically; pin --branch=predictable --dcache=hot for faster runs

#include <stdint.h>

[[nodiscard]] [[gnu::noinline]] float scan_alias(float* values, const long count, const long offset) {
    float* a = values;
    float* b = (float*)((char*)values + offset);
    for (long pass = 0; pass < 1024; ++pass) {
        for (long i = 0; i < count; ++i) {
            a[i] += b[i];
        }
    }
    return a[0];
}
