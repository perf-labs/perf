// Numeric loop kernels.
// REQUIRES: x86_64, zig
// RUN: zig build-obj -O ReleaseFast %s -femit-bin=%t.o
// RUN: perf benchmark %t.o:sum_squares --data.arg0=1000 -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin -m throughput for loops or --dcache=hot for the dot product; add -e cycles

export fn sum_squares(n: i64) i64 {
    var sum: i64 = 0;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        sum +%= i *% i;
    }
    return sum;
}

export fn fib_iter(n: i64) i64 {
    var a: i64 = 0;
    var b: i64 = 1;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        const next = a +% b;
        a = b;
        b = next;
    }
    return a;
}

export fn dot_product(a: [*]const f64, b: [*]const f64, n: i64) f64 {
    var sum: f64 = 0.0;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        const idx: usize = @intCast(i);
        sum += a[idx] * b[idx];
    }
    return sum;
}
