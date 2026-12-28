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

// REQUIRES: x86_64, g++, pmu
// RUN: g++ -O3 -std=c++20 -c branch.cpp -o branch.cpp.o
// RUN: perf benchmark branch.cpp.o:branchy --branch=predictable -m throughput -e cycles,branch-instructions,branch-misses --config.backend.samples=2 --config.backend.iterations=3 --json > branch.cpp.predictable.json
// RUN: perf benchmark branch.cpp.o:branchy --branch=unpredictable -m throughput -e cycles,branch-instructions,branch-misses --config.backend.samples=2 --config.backend.iterations=3 --json > branch.cpp.unpredictable.json
// RUN: perf benchmark branch.cpp.o:branchless -m throughput -e cycles,branch-instructions,branch-misses --config.backend.samples=2 --config.backend.iterations=3 --json > branch.cpp.branchless.json
// RUN: perf view -e 'cycles/operations,branch-misses' -g name,config.branch --stat median -- branch.cpp.predictable.json branch.cpp.unpredictable.json branch.cpp.branchless.json
// RUN: perf compare -g mode -e cycles/operations -- branch.cpp.predictable.json branch.cpp.unpredictable.json
// RUN: perf compare -g mode -e cycles/operations -- branch.cpp.unpredictable.json branch.cpp.branchless.json
// RUN: perf analyze branch.cpp.o:branchless -e index,assembly-intel,latency --config.backend.explore.steps=128 --config.backend.explore.states=32
// TIP: --branch=predictable,unpredictable sweeps both; pin --branch=predictable to focus on layout; branchless has no branch config to observe; analyze branchy to see the jump

#include <cstdint>

[[nodiscard]] auto branchy(const std::int64_t value) noexcept -> std::int64_t {
    auto result = std::int64_t{0};
    if (value > 0) {
        for (auto i = 0; i < 4; ++i) {
            result = result * 3 + value + i;
        }
    } else {
        for (auto i = 0; i < 4; ++i) {
            result = result * 5 - value + i;
        }
    }
    return result;
}

[[nodiscard]] auto branchless(const std::int64_t value) noexcept -> std::int64_t {
    constexpr auto positive_scale = std::int64_t{3};
    constexpr auto negative_scale = std::int64_t{7};
    const auto mask = value > 0 ? ~std::int64_t{0} : std::int64_t{0};
    const auto positive = value * positive_scale + 1;
    const auto negative = value * negative_scale - 1;
    return (positive & mask) | (negative & ~mask);
}
