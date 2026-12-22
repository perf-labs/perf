// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -I ../../lib hot_path.cpp -o hot_path.bin
// RUN: perf profile --list -- ./hot_path.bin
// RUN: perf profile -f encode_begin..encode_end -f transform_begin..transform_end -f reduce_begin..reduce_end -e duration_time --json hot_path.profile.json -- ./hot_path.bin 1000
// RUN: perf view -e duration_time/operations -g name --stat median -- hot_path.profile.json
// RUN: perf benchmark hot_path.bin:encode_begin..encode_end --data.arg0=1000 -m throughput -n encode --icache=hot --itlb=hot
// RUN: perf benchmark hot_path.bin:transform_begin..transform_end --data.arg0=1000 -m throughput -n transform --icache=hot --itlb=hot
// RUN: perf benchmark hot_path.bin:reduce_begin..reduce_end --data.arg0=1000 -m throughput -n reduce --icache=hot --itlb=hot
// RUN: perf benchmark hot_path.bin:main --icache=hot --itlb=hot -m latency -- 10000
// TIP: profile labels several functions in one run into JSON and pass it to perf view; [[gnu::hot]] places hot functions in .text.hot and [[gnu::always_inline]] folds the small mix helper; benchmark each labeled region or main with -- ARGS; pin --branch=predictable --dcache=hot for faster runs

#include <perf/perf.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

[[nodiscard]] [[gnu::hot, gnu::always_inline]] inline auto mix(std::uint64_t state, const std::uint64_t salt) noexcept -> std::uint64_t {
    state ^= salt;
    state ^= state >> 33;
    state *= 0xff51afd7ed558ccdULL;
    state ^= state >> 33;
    state *= 0xc4ceb9fe1a85ec53ULL;
    state ^= state >> 33;
    return state;
}

[[nodiscard]] [[gnu::hot, gnu::noinline]] auto encode(const long count) noexcept -> std::uint64_t {
    PERF_LABEL(encode_begin);
    auto total = std::uint64_t{0};
    for (auto i = long{0}; i < count; ++i) {
        total += mix(static_cast<std::uint64_t>(i), 0x9e3779b97f4a7c15ULL);
    }
    PERF_LABEL(encode_end);
    asm volatile("nop\n\tnop\n\tnop\n\tnop\n\tnop");
    return total;
}

[[nodiscard]] [[gnu::hot, gnu::noinline]] auto transform(const long count) noexcept -> std::uint64_t {
    PERF_LABEL(transform_begin);
    auto state = std::uint64_t{0x243f6a8885a308d3ULL};
    for (auto i = long{0}; i < count; ++i) {
        state = mix(state ^ static_cast<std::uint64_t>(i), 0xbf58476d1ce4e5b9ULL);
    }
    PERF_LABEL(transform_end);
    asm volatile("nop\n\tnop\n\tnop\n\tnop\n\tnop");
    return state;
}

[[nodiscard]] [[gnu::hot, gnu::noinline]] auto reduce(const long count) noexcept -> std::uint64_t {
    PERF_LABEL(reduce_begin);
    auto total = std::uint64_t{0x13198a2e03707344ULL};
    for (auto i = long{0}; i < count; ++i) {
        total = (total >> 3) ^ (total * 3 + static_cast<std::uint64_t>(i));
    }
    PERF_LABEL(reduce_end);
    asm volatile("nop\n\tnop\n\tnop\n\tnop\n\tnop");
    return total;
}

auto main(const int argc, char** argv) -> int {
    const auto count = argc > 1 ? std::atol(argv[1]) : 1000;
    auto total = std::uint64_t{0};
    for (auto repeat = 0; repeat < 10; ++repeat) {
        total += encode(count);
        total ^= transform(count);
        total += reduce(count);
    }
    std::printf("%llu\n", static_cast<unsigned long long>(total));
}
