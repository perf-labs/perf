// Call tracing: analyze follows direct calls and joins source, depth, and models.
// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -g -std=c17 %s -o %t.bin
// RUN: perf analyze %t.bin:trace_caller -e index,assembly-intel,source-debug,depth,latency,throughput
// RUN: perf analyze %t.bin:trace_caller --mode=trace -e index,assembly-intel,depth,latency,throughput --data.arg0=3
// TIP: pin --mode=disassemble or trace; add --data.arg0=3 or --filter 'depth > 0'

__attribute__((noinline)) int trace_leaf(int x) { return x * 3 + 1; }

__attribute__((noinline)) int trace_caller(int x) {
    return trace_leaf(x) + trace_leaf(x + 1);
}

int main(void) { return trace_caller(3); }
