// Heap-backed sorting: pointer-and-length input, data scaling, and in-place writes.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 %s -o %t.o
// RUN: perf benchmark %t.o:sort_bench -m throughput -e duration_time --data.arg1=16 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.sort.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.sort.json
// RUN: perf benchmark %t.o:sort_bench -m throughput -e duration_time --data.arg1='[8,16,32]' --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.scale.json
// RUN: perf view -e duration_time/operations -g data.rsi --stat min,median -- %t.scale.json
// TIP: pin -m throughput, --branch=predictable, or --dcache=hot; vary --data.arg1='[8,16,32,64]'

#[no_mangle]
pub unsafe extern "C" fn sort_bench(values: *mut u64, count: i64) -> u64 {
    let mut i = 1i64;
    while i < count {
        let key = *values.offset(i as isize);
        let mut j = i;
        while j > 0 && *values.offset((j - 1) as isize) > key {
            *values.offset(j as isize) = *values.offset((j - 1) as isize);
            j -= 1;
        }
        *values.offset(j as isize) = key;
        i += 1;
    }
    if count > 0 {
        *values
    } else {
        0
    }
}
