// Numeric loop kernels.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 %s -o %t.o
// RUN: perf benchmark %t.o:sum_squares --data.arg0=1000 -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin -m throughput for loops or --dcache=hot for the dot product; add -e cycles

#[no_mangle]
pub extern "C" fn sum_squares(n: i64) -> i64 {
    let mut sum = 0i64;
    let mut i = 0i64;
    while i < n {
        sum = sum.wrapping_add(i.wrapping_mul(i));
        i += 1;
    }
    sum
}

#[no_mangle]
pub extern "C" fn fib_iter(n: i64) -> i64 {
    let mut a = 0i64;
    let mut b = 1i64;
    let mut i = 0i64;
    while i < n {
        let next = a.wrapping_add(b);
        a = b;
        b = next;
        i += 1;
    }
    a
}

#[no_mangle]
pub unsafe extern "C" fn dot_product(a: *const f64, b: *const f64, n: i64) -> f64 {
    let mut sum = 0.0;
    let mut i = 0i64;
    while i < n {
        sum += *a.offset(i as isize) * *b.offset(i as isize);
        i += 1;
    }
    sum
}
