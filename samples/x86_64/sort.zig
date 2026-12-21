// Heap-backed sorting: pointer-and-length input, data scaling, and in-place writes.
// REQUIRES: x86_64, zig
// RUN: zig build-obj -O ReleaseFast %s -femit-bin=%t.o
// RUN: perf benchmark %t.o:sort_bench -m throughput -e duration_time --data.arg1=16 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.sort.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.sort.json
// RUN: perf benchmark %t.o:sort_bench -m throughput -e duration_time --data.arg1='[8,16,32]' --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.scale.json
// RUN: perf view -e duration_time/operations -g data.rsi --stat min,median -- %t.scale.json
// TIP: pin -m throughput, --branch=predictable, or --dcache=hot; vary --data.arg1='[8,16,32,64]'

export fn sort_bench(values: [*]u64, count: i64) u64 {
    var i: i64 = 1;
    while (i < count) : (i += 1) {
        const key = values[@intCast(i)];
        var j = i;
        while (j > 0 and values[@intCast(j - 1)] > key) : (j -= 1) {
            values[@intCast(j)] = values[@intCast(j - 1)];
        }
        values[@intCast(j)] = key;
    }
    if (count > 0) {
        return values[0];
    }
    return 0;
}
