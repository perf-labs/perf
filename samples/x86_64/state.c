// Stateful globals initialized with --setup and reset with --teardown.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 %s -o %t.bin
// RUN: perf benchmark %t.bin:state_work -m throughput -e duration_time --data.arg0=10 --setup %t.bin:state_setup --teardown %t.bin:state_teardown --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.state.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.state.json
// TIP: pin -m throughput or --dcache=hot; add -e cycles or --debug

#include <stdint.h>

static int64_t state_value = 0;

void state_setup(void) { state_value = 42; }

void state_teardown(void) { state_value = 0; }

int64_t state_work(int64_t input) { return input + state_value; }

int main(void) { return 0; }
