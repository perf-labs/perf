// String algorithms: hash, scan, and in-place reversal.
// REQUIRES: x86_64, zig
// RUN: zig build-obj -O ReleaseFast %s -femit-bin=%t.o
// RUN: perf benchmark %t.o:string_hash --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:count_vowels --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:reverse_chars --data.arg0=0x4200000000 --data.arg1=20 '--data[0x4200000000:]=abcdefghijklmnopqrst' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot for byte accesses or --branch=predictable for loops; add -e cycles

export fn string_hash(text: [*]const u8, length: usize) u64 {
    var hash: u64 = 1469598103934665603;
    var i: usize = 0;
    while (i < length) : (i += 1) {
        hash ^= text[i];
        hash *%= 1099511628211;
    }
    return hash;
}

export fn count_vowels(text: [*]const u8, length: usize) usize {
    var count: usize = 0;
    var i: usize = 0;
    while (i < length) : (i += 1) {
        const c = text[i];
        if (c == 'a' or c == 'e' or c == 'i' or c == 'o' or c == 'u') {
            count += 1;
        }
    }
    return count;
}

export fn reverse_chars(text: [*]u8, length: usize) void {
    if (length > 1) {
        var i: usize = 0;
        while (i < length / 2) : (i += 1) {
            const j = length - 1 - i;
            const tmp = text[i];
            text[i] = text[j];
            text[j] = tmp;
        }
    }
}
