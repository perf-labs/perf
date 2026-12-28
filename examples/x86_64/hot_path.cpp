// The MIT License (MIT)
//
// Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -I ../../lib hot_path.cpp -o hot_path.bin
// RUN: perf profile -f hot_begin..hot_end -e duration_time --json --output hot_path.profile.json -- ./hot_path.bin 1000
// RUN: perf view -e duration_time/operations -g name --stat median -- hot_path.profile.json
// RUN: perf benchmark hot_path.bin:hot_begin..hot_end --data.arg0=1000 -m throughput -n hot --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3
// TIP: one PERF_LABEL pair in run() spans encode/transform/reduce: profile times the whole hot path in a single run and the region benchmarks on its own (arg0 is the count, still in rdi at hot_begin); finish() after hot_end leaves patch room for the profiler detour (no nop padding); no config pins: perf sweeps and prunes branch/cache tiers itself

#include <perf/perf.h>
#include <cstdint>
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
    auto total = std::uint64_t{0};
    for (auto i = long{0}; i < count; ++i) {
        total += mix(static_cast<std::uint64_t>(i), 0x9e3779b97f4a7c15ULL);
    }
    return total;
}

[[nodiscard]] [[gnu::hot, gnu::noinline]] auto transform(const long count) noexcept -> std::uint64_t {
    auto state = std::uint64_t{0x243f6a8885a308d3ULL};
    for (auto i = long{0}; i < count; ++i) {
        state = mix(state ^ static_cast<std::uint64_t>(i), 0xbf58476d1ce4e5b9ULL);
    }
    return state;
}

[[nodiscard]] [[gnu::hot, gnu::noinline]] auto reduce(const long count) noexcept -> std::uint64_t {
    auto total = std::uint64_t{0x13198a2e03707344ULL};
    for (auto i = long{0}; i < count; ++i) {
        total = (total >> 3) ^ (total * 3 + static_cast<std::uint64_t>(i));
    }
    return total;
}

[[nodiscard]] [[gnu::noinline]] auto finish(const std::uint64_t value) noexcept -> std::uint64_t {
    return value ^ (value >> 33);
}

[[nodiscard]] [[gnu::hot, gnu::noinline]] auto run(const long count) noexcept -> std::uint64_t {
    PERF_LABEL(hot_begin);
    auto total = std::uint64_t{0};
    for (auto repeat = 0; repeat < 10; ++repeat) {
        total += encode(count);
        total ^= transform(count);
        total += reduce(count);
    }
    PERF_LABEL(hot_end);
    return finish(total);
}

auto main(const int argc, char** argv) -> int {
    const auto count = argc > 1 ? std::atol(argv[1]) : 1000;
    return run(count) == 0;
}
