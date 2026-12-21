// Numeric loop kernels.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -c %s -o %t.o
// RUN: perf benchmark %t.o:'sum_squares(long)' --data.arg0=1000 -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin -m throughput for loops or --dcache=hot for the dot product; add -e cycles

#include <cstddef>
#include <cstdint>
#include <ranges>
#include <span>
#include <utility>

[[nodiscard]] auto sum_squares(std::int64_t n) -> std::int64_t {
    auto sum = std::int64_t{0};
    for (const auto i : std::views::iota(std::int64_t{0}, n)) {
        sum += i * i;
    }
    return sum;
}

[[nodiscard]] auto fib_iter(std::int64_t n) -> std::int64_t {
    auto a = std::int64_t{0};
    auto b = std::int64_t{1};
    for (const auto i : std::views::iota(std::int64_t{0}, n)) {
        static_cast<void>(i);
        const auto next = a + b;
        a = std::exchange(b, next);
    }
    return a;
}

[[nodiscard]] auto dot_product(const double* a, const double* b,
                               std::int64_t n) -> double {
    auto sum = 0.0;
    const auto count = static_cast<std::size_t>(n > 0 ? n : 0);
    const auto av = std::span{a, count};
    const auto bv = std::span{b, count};
    for (const auto i : std::views::iota(std::size_t{0}, av.size())) {
        sum += av[i] * bv[i];
    }
    return sum;
}
