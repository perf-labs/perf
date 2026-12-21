// Call tracing: analyze follows direct calls and joins decompiled source, depth, and models.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 -C opt-level=3 -C debuginfo=2 -C panic=abort %s -o %t.bin
// RUN: perf analyze %t.bin:trace_caller -e index,assembly-intel,source-decompile-rust,depth,latency,throughput
// RUN: perf analyze %t.bin:trace_caller --mode=trace -e index,assembly-intel,depth,latency,throughput --data.arg0=3
// TIP: pin --mode=disassemble or trace; add --data.arg0=3 or --filter 'depth > 0'

#[inline(never)]
#[no_mangle]
pub extern "C" fn trace_leaf(x: i32) -> i32 {
    x * 3 + 1
}

#[inline(never)]
#[no_mangle]
pub extern "C" fn trace_caller(x: i32) -> i32 {
    trace_leaf(x) + trace_leaf(x + 1)
}

fn main() {
    let _ = std::hint::black_box(trace_caller(3));
}
