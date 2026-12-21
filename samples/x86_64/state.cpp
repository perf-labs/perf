// Stateful globals initialized with --setup and reset with --teardown.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 %s -o %t.bin
// RUN: perf benchmark %t.bin:'state_work(long)' -m throughput -e duration_time --data.arg0=10 --setup %t.bin:'state_setup()' --teardown %t.bin:'state_teardown()' --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.state.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.state.json
// TIP: pin -m throughput or --dcache=hot; add -e cycles or --debug

#include <cstdint>

namespace {
std::int64_t state_value{0};
}

void state_setup() noexcept { state_value = 42; }

void state_teardown() noexcept { state_value = 0; }

[[nodiscard]] auto state_work(std::int64_t input) noexcept -> std::int64_t {
    return input + state_value;
}

int main() { return 0; }
