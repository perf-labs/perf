// Entry-point arguments: benchmark main with -- ARGS and --env.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 %s -o %t.bin
// RUN: perf benchmark %t.bin:main -m latency -e duration_time --env SAMPLE_MODE=1 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native -- /hello /world --flag
// TIP: pin -m latency for entry-point parsing; add --env or --json to inspect the argv layout

int main(int argc, char** argv) {
    return argc > 0 && argv && argv[0] ? 0 : 1;
}
