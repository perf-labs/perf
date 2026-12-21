// Stateful globals initialized with --setup and reset with --teardown.
// REQUIRES: x86_64, zig
// RUN: zig build-exe -O ReleaseFast -fPIE %s -femit-bin=%t.bin
// RUN: perf benchmark %t.bin:state_work -m throughput -e duration_time --data.arg0=10 --setup %t.bin:state_setup --teardown %t.bin:state_teardown --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.state.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.state.json
// TIP: pin -m throughput or --dcache=hot; add -e cycles or --debug

var state_value: i64 = 0;

export fn state_setup() void {
    state_value = 42;
}

export fn state_teardown() void {
    state_value = 0;
}

export fn state_work(input: i64) i64 {
    return input + state_value;
}

pub fn main() void {
    state_setup();
    _ = state_work(1);
    state_teardown();
}
