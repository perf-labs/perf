// Memory hierarchy: contiguous versus strided traversal of heap-backed input.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -c %s -o %t.o
// RUN: perf benchmark %t.o:'sum_strided(unsigned long const*, long, long)' -e duration_time --data.arg1=64 --data.arg2=512 --json %t.memory_cache.json -m latency --dcache=hot,warm,cool,cold --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf view -e duration_time/operations -g config.dcache --stat min,median -- %t.memory_cache.json
// RUN: perf plot --backend=ascii --figure.figsize='[5,3]' -e duration_time/operations -g config.dcache -t bar -- %t.memory_cache.json
// RUN: perf benchmark %t.o:'sum_contiguous(unsigned long const*, long)' -e duration_time --data.arg1=64 --json %t.memory_contiguous.json -m throughput --dcache=hot --branch=predictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot or --dtlb=hot for memory accesses; use -m latency or -m throughput; try --heap.mode=zero

#include <cstddef>
#include <cstdint>
#include <span>

[[nodiscard]] auto sum_contiguous(const std::uint64_t* values,
                                  std::int64_t count) -> std::uint64_t {
    auto sum = std::uint64_t{0};
    if (count > 0) {
        for (const auto value :
             std::span{values, static_cast<std::size_t>(count)}) {
            sum += value;
        }
    }
    return sum;
}

[[nodiscard]] auto sum_strided(const std::uint64_t* values, std::int64_t count,
                               std::int64_t stride) -> std::uint64_t {
    const auto* base = reinterpret_cast<const std::byte*>(values);
    auto sum = std::uint64_t{0};
    for (std::int64_t i = 0; i < count; ++i) {
        sum += *reinterpret_cast<const std::uint64_t*>(base + i * stride);
    }
    return sum;
}
