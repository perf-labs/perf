// Dependency chains: serial versus paired accumulators with identical results.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -c %s -o %t.o
// RUN: perf benchmark %t.o:'reduce_chain(long)' -n chain -e duration_time --data.arg0=1000 --json %t.reduce_chain.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:'reduce_pairs(long)' -n pairs -e duration_time --data.arg0=1000 --json %t.reduce_pairs.json -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf compare --baseline chain -e duration_time/operations -- %t.reduce_chain.json %t.reduce_pairs.json
// RUN: perf analyze %t.o:'reduce_chain(long)' -e index,assembly-intel,latency,throughput --data.arg0=64
// TIP: pin -m throughput for the loop or --branch=predictable for the loop condition; add -e cycles,instructions,@ipc

#include <cstdint>
#include <ranges>

namespace {

constexpr auto term(std::uint64_t v) noexcept -> std::uint64_t {
    return v * v + 3 * v + 1;
}

}  // namespace

[[nodiscard]] auto reduce_chain(std::int64_t n) -> std::uint64_t {
    auto sum = std::uint64_t{0};
    for (const auto i : std::views::iota(std::int64_t{0}, n)) {
        sum += term(static_cast<std::uint64_t>(i));
    }
    return sum;
}

[[nodiscard]] auto reduce_pairs(std::int64_t n) -> std::uint64_t {
    auto a = std::uint64_t{0};
    auto b = std::uint64_t{0};
    auto i = std::int64_t{0};
    for (; i + 1 < n; i += 2) {
        a += term(static_cast<std::uint64_t>(i));
        b += term(static_cast<std::uint64_t>(i + 1));
    }
    if (i < n) {
        a += term(static_cast<std::uint64_t>(i));
    }
    return a + b;
}
