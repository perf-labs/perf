// Shared-library target: build a .so and benchmark an exported symbol.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 -fPIC -shared %s -o %t.so
// RUN: perf benchmark %t.so:shared_add -m throughput -e duration_time --data.arg0=15 --data.arg1=27 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.shared.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.shared.json
// TIP: pin -m throughput or --dcache=hot; add -e cycles or --list

#include <stdint.h>

uint64_t shared_add(uint64_t a, uint64_t b) { return a + b; }
