// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 layout.rs -o layout.rs.o
// RUN: perf benchmark layout.rs.o:hot_sum --data.arg0=1000 --func.align=16 --func.order=native -m latency -n native --json layout.native.json
// RUN: perf benchmark layout.rs.o:hot_sum --data.arg0=1000 --func.align=64 --func.order=random -m latency -n random --json layout.random.json
// RUN: perf view -e duration_time/operations -g name,config.func.align,config.func.order --stat min,median -- layout.native.json layout.random.json
// RUN: perf compare -g mode -e duration_time/operations -- layout.native.json layout.random.json
// RUN: perf benchmark layout.rs.o:hot_sum --data.arg0=1000 --icache=hot,cold -m latency | perf view -e duration_time/operations -g config.icache --stat min,median
// RUN: perf analyze layout.rs.o:hot_sum -e index,address,size,assembly-intel
// TIP: --func.align/--func.order lay out and align functions in the emulated ELF; --icache steers the code page's L1i residency; pin --branch=predictable for faster runs; --code.align is the asm-snippet/label equivalent (see spec.s); pipe analyze to perf plot -t cfg

#[inline(never)]
#[no_mangle]
pub extern "C" fn hot_sum(n: usize) -> u64 {
    const fn mix(x: u64) -> u64 {
        let z = x.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        let z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        z ^ (z >> 31)
    }
    let mut sum = 0u64;
    let mut i = 0usize;
    while i < n {
        let value = mix(i as u64);
        sum = sum.wrapping_add(value ^ (i as u64));
        i += 1;
    }
    sum
}

#[inline(never)]
#[no_mangle]
pub extern "C" fn cold_a(x: i64) -> i64 {
    x.wrapping_mul(7).wrapping_add(3)
}

#[inline(never)]
#[no_mangle]
pub extern "C" fn cold_b(x: i64) -> i64 {
    x.wrapping_mul(11).wrapping_sub(5)
}

#[inline(never)]
#[no_mangle]
pub extern "C" fn cold_c(x: i64) -> i64 {
    x.wrapping_mul(13).wrapping_add(9)
}
