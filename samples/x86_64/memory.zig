// Memory hierarchy: contiguous versus strided traversal of heap-backed input.
// REQUIRES: x86_64, zig
// RUN: zig build-obj -O ReleaseFast %s -femit-bin=%t.o
// RUN: perf benchmark %t.o:sum_strided -e duration_time --data.arg1=64 --data.arg2=512 --json %t.memory_cache.json -m latency --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf view -e duration_time/operations -g config.dcache --stat min,median -- %t.memory_cache.json
// RUN: perf plot --backend=ascii --figure.figsize='[5,3]' -e duration_time/operations -g config.dcache -t bar -- %t.memory_cache.json
// RUN: perf benchmark %t.o:sum_contiguous -e duration_time --data.arg1=64 --json %t.memory_contiguous.json -m throughput --dcache=hot --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot or --dtlb=hot for memory accesses; use -m latency or -m throughput; try --heap.mode=zero

export fn sum_contiguous(values: [*]const u64, count: i64) u64 {
    var sum: u64 = 0;
    var i: i64 = 0;
    while (i < count) : (i += 1) {
        sum +%= values[@intCast(i)];
    }
    return sum;
}

export fn sum_strided(values: [*]const u64, count: i64, stride: i64) u64 {
    var sum: u64 = 0;
    var i: i64 = 0;
    while (i < count) : (i += 1) {
        const offset: usize = @intCast(i * stride);
        const ptr: *const u64 = @ptrFromInt(@intFromPtr(values) + offset);
        sum +%= ptr.*;
    }
    return sum;
}
