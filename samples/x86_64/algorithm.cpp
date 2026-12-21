// String algorithms: hash, scan, and in-place reversal.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -c %s -o %t.o
// RUN: perf benchmark %t.o:'string_hash(char const*, unsigned long)' --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:'count_vowels(char const*, unsigned long)' --data.arg0=0x4200000000 --data.arg1=44 '--data[0x4200000000:]=the quick brown fox jumps over the lazy dog' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:'reverse_chars(char*, unsigned long)' --data.arg0=0x4200000000 --data.arg1=20 '--data[0x4200000000:]=abcdefghijklmnopqrst' -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot for byte accesses or --branch=predictable for loops; add -e cycles

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <span>
#include <string_view>

[[nodiscard]] auto string_hash(const char* text, std::size_t length)
    -> std::uint64_t {
    auto hash = std::uint64_t{1469598103934665603ULL};
    for (const auto c : std::string_view{text, length}) {
        hash ^= static_cast<unsigned char>(c);
        hash *= 1099511628211ULL;
    }
    return hash;
}

[[nodiscard]] auto count_vowels(const char* text, std::size_t length)
    -> std::size_t {
    constexpr auto is_vowel = [](char c) noexcept {
        return c == 'a' || c == 'e' || c == 'i' || c == 'o' || c == 'u';
    };
    return static_cast<std::size_t>(
        std::ranges::count_if(std::string_view{text, length}, is_vowel));
}

void reverse_chars(char* text, std::size_t length) {
    std::ranges::reverse(std::span{text, length});
}
