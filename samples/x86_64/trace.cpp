// Call tracing: analyze follows direct calls and joins source, depth, and models.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -g -std=c++20 %s -o %t.bin
// RUN: perf analyze %t.bin:'trace_caller(int)' -e index,assembly-intel,source-debug,depth,latency,throughput
// RUN: perf analyze %t.bin:'trace_caller(int)' --mode=trace -e index,assembly-intel,depth,latency,throughput --data.arg0=3
// TIP: pin --mode=disassemble or trace; add --data.arg0=3 or --filter 'depth > 0'

[[gnu::noinline]] auto trace_leaf(int x) noexcept -> int { return x * 3 + 1; }

[[gnu::noinline]] auto trace_caller(int x) noexcept -> int {
    return trace_leaf(x) + trace_leaf(x + 1);
}

auto main() -> int { return trace_caller(3); }
