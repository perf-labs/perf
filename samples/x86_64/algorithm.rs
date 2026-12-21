// String algorithms: hash, scan, and in-place reversal.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 %s -o %t.o
// RUN: perf benchmark %t.o:string_hash --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:count_vowels --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:reverse_chars --data.arg0=0x4200000000 --data.arg1=20 '--data[0x4200000000:]=abcdefghijklmnopqrst' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot for byte accesses or --branch=predictable for loops; add -e cycles

#[no_mangle]
pub unsafe extern "C" fn string_hash(text: *const u8, length: usize) -> u64 {
    let mut hash = 1469598103934665603u64;
    let mut i = 0usize;
    while i < length {
        hash ^= *text.add(i) as u64;
        hash = hash.wrapping_mul(1099511628211);
        i += 1;
    }
    hash
}

#[no_mangle]
pub unsafe extern "C" fn count_vowels(text: *const u8, length: usize) -> usize {
    let mut count = 0usize;
    let mut i = 0usize;
    while i < length {
        let c = *text.add(i);
        if c == b'a' || c == b'e' || c == b'i' || c == b'o' || c == b'u' {
            count += 1;
        }
        i += 1;
    }
    count
}

#[no_mangle]
pub unsafe extern "C" fn reverse_chars(text: *mut u8, length: usize) {
    if length > 1 {
        let mut i = 0usize;
        while i < length / 2 {
            let j = length - 1 - i;
            let tmp = *text.add(i);
            *text.add(i) = *text.add(j);
            *text.add(j) = tmp;
            i += 1;
        }
    }
}
