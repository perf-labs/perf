// Counter methods: pure and stateful variants.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 %s -o %t.o
// RUN: perf benchmark %t.o:counter_mix -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:counter_accumulate --data.arg0=0x4200000000 --data.arg1=1000 '--data[0x4200000000:]=1' '--data[0x4200000008:]=3' -m throughput --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin -m throughput for the loop, --branch=predictable for the condition, or --dcache=hot for the state; add -e cycles

#[repr(C)]
pub struct Counter {
    pub value: i64,
    pub step: i64,
}

impl Counter {
    #[no_mangle]
    pub extern "C" fn counter_mix(x: i64) -> i64 {
        let mut h = x;
        for _ in 0..8 {
            h = h
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            h ^= ((h as u64) >> 33) as i64;
        }
        h
    }

    #[no_mangle]
    pub unsafe extern "C" fn counter_accumulate(this: *mut Counter, n: i64) -> i64 {
        let mut result = (*this).value;
        let mut i = 0i64;
        while i < n {
            result += (*this).value;
            (*this).value += (*this).step;
            i += 1;
        }
        result
    }
}
