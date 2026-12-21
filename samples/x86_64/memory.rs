// Memory hierarchy: contiguous versus strided traversal of heap-backed input.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 %s -o %t.o
// RUN: perf benchmark %t.o:sum_strided -e duration_time --data.arg1=64 --data.arg2=512 --json %t.memory_cache.json -m latency --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf view -e duration_time/operations -g config.dcache --stat min,median -- %t.memory_cache.json
// RUN: perf plot --backend=ascii --figure.figsize='[5,3]' -e duration_time/operations -g config.dcache -t bar -- %t.memory_cache.json
// RUN: perf benchmark %t.o:sum_contiguous -e duration_time --data.arg1=64 --json %t.memory_contiguous.json -m throughput --dcache=hot --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot or --dtlb=hot for memory accesses; use -m latency or -m throughput; try --heap.mode=zero

#[no_mangle]
pub unsafe extern "C" fn sum_contiguous(values: *const u64, count: i64) -> u64 {
    let mut sum = 0u64;
    let mut i = 0i64;
    while i < count {
        sum = sum.wrapping_add(*values.offset(i as isize));
        i += 1;
    }
    sum
}

#[no_mangle]
pub unsafe extern "C" fn sum_strided(values: *const u64, count: i64, stride: i64) -> u64 {
    let base = values as *const u8;
    let mut sum = 0u64;
    let mut i = 0i64;
    while i < count {
        let ptr = base.offset((i * stride) as isize) as *const u64;
        sum = sum.wrapping_add(ptr.read_unaligned());
        i += 1;
    }
    sum
}
