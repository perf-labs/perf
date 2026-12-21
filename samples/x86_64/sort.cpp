// Heap-backed sorting: pointer-and-length input, data scaling, and in-place writes.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -c %s -o %t.o
// RUN: perf benchmark %t.o:'sort_bench(unsigned long*, long)' -m throughput -e duration_time --data.arg1=16 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.sort.json
// RUN: perf view -e duration_time/operations --stat min,median -- %t.sort.json
// RUN: perf benchmark %t.o:'sort_bench(unsigned long*, long)' -m throughput -e duration_time --data.arg1='[8,16,32]' --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native --json %t.scale.json
// RUN: perf view -e duration_time/operations -g data.rsi --stat min,median -- %t.scale.json
// TIP: pin -m throughput, --branch=predictable, or --dcache=hot; vary --data.arg1='[8,16,32,64]'

#include <cstddef>
#include <cstdint>
#include <span>

[[nodiscard]] auto sort_bench(std::uint64_t* values, std::int64_t count)
    -> std::uint64_t {
    if (count <= 0) {
        return 0;
    }
    const auto view =
        std::span{values, static_cast<std::size_t>(count)};
    for (auto i = std::size_t{1}; i < view.size(); ++i) {
        const auto key = view[i];
        auto j = i;
        while (j > 0 && view[j - 1] > key) {
            view[j] = view[j - 1];
            --j;
        }
        view[j] = key;
    }
    return view.front();
}
