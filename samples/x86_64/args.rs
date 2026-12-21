// Entry-point arguments: benchmark main with -- ARGS and --env.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 -C opt-level=3 -C panic=abort %s -o %t.bin
// RUN: perf benchmark %t.bin:main -m latency -e duration_time --env SAMPLE_MODE=1 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native -- /hello /world --flag
// TIP: pin -m latency for entry-point parsing; add --env or --json to inspect the argv layout

#![no_main]

#[no_mangle]
pub extern "C" fn main(argc: i32, argv: *const *const u8) -> i32 {
    if argc > 0 && !argv.is_null() && unsafe { !(*argv).is_null() } {
        0
    } else {
        1
    }
}
