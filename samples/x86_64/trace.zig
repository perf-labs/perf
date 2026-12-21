// Call tracing: analyze follows direct calls and joins source, depth, and models.
// REQUIRES: x86_64, zig
// RUN: zig build-exe -O ReleaseFast %s -femit-bin=%t.bin
// RUN: perf analyze %t.bin:trace_caller -e index,assembly-intel,source-debug,depth,latency,throughput
// RUN: perf analyze %t.bin:trace_caller --mode=trace -e index,assembly-intel,depth,latency,throughput --data.arg0=3
// TIP: pin --mode=disassemble or trace; add --data.arg0=3 or --filter 'depth > 0'

export fn trace_leaf(x: i32) i32 {
    return x * 3 + 1;
}

export fn trace_caller(x: i32) i32 {
    return trace_leaf(x) + trace_leaf(x + 1);
}

pub fn main() void {
    _ = trace_caller(3);
}
