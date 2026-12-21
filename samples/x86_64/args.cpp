// Entry-point arguments: benchmark main with -- ARGS and --env.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 %s -o %t.bin
// RUN: perf benchmark %t.bin:main -m latency -e duration_time --env SAMPLE_MODE=1 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native -- /hello /world --flag
// TIP: pin -m latency for entry-point parsing; add --env or --json to inspect the argv layout

#include <cstddef>
#include <span>

auto main(int argc, char** argv) -> int {
    const auto args = std::span{
        argv, argc > 0 ? static_cast<std::size_t>(argc) : std::size_t{0}};
    return !args.empty() && args[0] != nullptr && args.back() != nullptr ? 0 : 1;
}
