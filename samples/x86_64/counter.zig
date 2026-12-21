// Counter methods: pure and stateful variants.
// REQUIRES: x86_64, zig
// RUN: zig build-obj -O ReleaseFast %s -femit-bin=%t.o
// RUN: perf benchmark %t.o:counter_mix -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:counter_accumulate --data.arg0=0x4200000000 --data.arg1=1000 '--data[0x4200000000:]=1' '--data[0x4200000008:]=3' -m throughput --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin -m throughput for the loop, --branch=predictable for the condition, or --dcache=hot for the state; add -e cycles

const Counter = extern struct {
    value: i64,
    step: i64,
};

export fn counter_mix(x: i64) i64 {
    var h: i64 = x;
    var i: u32 = 0;
    while (i < 8) : (i += 1) {
        h = h *% 6364136223846793005 +% 1442695040888963407;
        h ^= h >> 33;
    }
    return h;
}

export fn counter_accumulate(self: *Counter, n: i64) i64 {
    var result = self.value;
    var i: i64 = 0;
    while (i < n) : (i += 1) {
        result += self.value;
        self.value += self.step;
    }
    return result;
}
