// Stateful globals initialized with --setup and reset with --teardown.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 -C opt-level=3 -C panic=abort %s -o %t.bin
// RUN: perf benchmark %t.bin:state_work -m throughput -e duration_time --data.arg0=10 --setup %t.bin:state_setup --teardown %t.bin:state_teardown --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.state.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.state.json
// TIP: pin -m throughput or --dcache=hot; add -e cycles or --debug

static mut STATE_VALUE: i64 = 0;

#[inline(never)]
#[no_mangle]
pub extern "C" fn state_setup() {
    unsafe {
        STATE_VALUE = 42;
    }
}

#[inline(never)]
#[no_mangle]
pub unsafe extern "C" fn state_teardown() {
    STATE_VALUE = 0;
}

#[inline(never)]
#[no_mangle]
pub unsafe extern "C" fn state_work(input: i64) -> i64 {
    input + STATE_VALUE
}

fn main() {
    unsafe {
        state_setup();
        let _ = std::hint::black_box(state_work(1));
        state_teardown();
    }
}
