// Branch prediction: conditional versus branchless selection.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -c %s -o %t.o
// RUN: perf benchmark %t.o:'branchy(long)' -e duration_time --data.arg0='[0,1]' --json %t.branchy.json -m throughput --branch=predictable,unpredictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf view -e duration_time/operations -g config.branch --stat min,median -- %t.branchy.json
// RUN: perf benchmark %t.o:'branchless(long)' -e duration_time --data.arg0='[0,1]' --json %t.branchless.json -m throughput --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf compare --baseline 'branchy(long)' -g mode -e duration_time/operations -- %t.branchy.json %t.branchless.json
// RUN: perf analyze %t.o:'branchy(long)' -e index,assembly-intel,latency,throughput --data.arg0=1
// TIP: pin --branch=predictable (or unpredictable) for the condition or -m throughput; add -e cycles,branch-misses

#include <cstdint>

[[nodiscard]] auto branchy(std::int64_t x) noexcept -> std::int64_t {
    if ((x & 1) != 0) {
        return x * 3 + 1;
    }
    return x * 2 + 5;
}

[[nodiscard]] auto branchless(std::int64_t x) noexcept -> std::int64_t {
    constexpr auto low_mask = [](std::int64_t value) noexcept {
        return -static_cast<std::int64_t>((value & 1) != 0);
    };
    const auto mask = low_mask(x);
    return ((x * 3 + 1) & mask) | ((x * 2 + 5) & ~mask);
}
