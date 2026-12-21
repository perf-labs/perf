// Counter methods: pure and stateful variants.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -c %s -o %t.o
// RUN: perf benchmark %t.o:'Counter::mix(long) const' -m throughput --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %t.o:'Counter::accumulate(long)' --data.arg0=0x4200000000 --data.arg1=1000 '--data[0x4200000000:]=1' '--data[0x4200000008:]=3' -m throughput --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin -m throughput for the loop, --branch=predictable for the condition, or --dcache=hot for the state; add -e cycles

#include <cstdint>
#include <utility>

struct Counter {
    using value_type = std::int64_t;

    value_type value{0};
    value_type step{1};

    [[nodiscard]] auto mix(value_type x) const noexcept -> value_type;
    [[nodiscard]] auto accumulate(value_type n) noexcept -> value_type;
};

auto Counter::mix(value_type x) const noexcept -> value_type {
    auto h = x;
    for (int i = 0; i < 8; ++i) {
        h = h * std::int64_t{6'364'136'223'846'793'005LL} +
            std::int64_t{1'442'695'040'888'963'407LL};
        h ^= h >> 33;
    }
    return h;
}

auto Counter::accumulate(value_type n) noexcept -> value_type {
    auto result = value;
    for (value_type i = 0; i < n; ++i) {
        result += std::exchange(value, value + step);
    }
    return result;
}
