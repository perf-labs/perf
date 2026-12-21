// Shared-library target: build a dynamic library and benchmark an exported symbol.
// REQUIRES: x86_64, zig
// RUN: zig build-lib -dynamic -O ReleaseFast %s -femit-bin=%t.so
// RUN: perf benchmark %t.so:shared_add -m throughput -e duration_time --data.arg0=15 --data.arg1=27 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.shared.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.shared.json
// TIP: pin -m throughput or --dcache=hot; add -e cycles or --list

export fn shared_add(a: u64, b: u64) u64 {
    return a +% b;
}
