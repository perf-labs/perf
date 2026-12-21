// String algorithms: hash, scan, and in-place reversal.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -std=c17 -c %s -o %t.o
// RUN: perf benchmark %t.o:string_hash --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:count_vowels --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:reverse_chars --data.arg0=0x4200000000 --data.arg1=20 '--data[0x4200000000:]=abcdefghijklmnopqrst' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot for byte accesses or --branch=predictable for loops; add -e cycles

#include <stddef.h>
#include <stdint.h>

uint64_t string_hash(const char* text, size_t length) {
    uint64_t hash = 1469598103934665603ULL;
    for (size_t i = 0; i < length; ++i) {
        hash ^= (unsigned char)text[i];
        hash *= 1099511628211ULL;
    }
    return hash;
}

size_t count_vowels(const char* text, size_t length) {
    size_t count = 0;
    for (size_t i = 0; i < length; ++i) {
        const char c = text[i];
        count += (c == 'a' || c == 'e' || c == 'i' || c == 'o' || c == 'u');
    }
    return count;
}

void reverse_chars(char* text, size_t length) {
    if (length > 1) {
        for (size_t i = 0; i < length / 2; ++i) {
            const char tmp = text[i];
            text[i] = text[length - 1 - i];
            text[length - 1 - i] = tmp;
        }
    }
}
