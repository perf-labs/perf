#!/bin/bash
#
# The MIT License (MIT)
#
# Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

set -euo pipefail

# info
perf system info | tee "${PERF_SYSTEM_INFO_LOG:-/dev/null}"
perf system info -e cpu,core,L1d | tee system-info.log
grep -q 'cpu.*core.*L1d' system-info.log

perf system tune --profile=latency --profile.aslr=true --profile.cpu_frequency=max --dry-run | tee -a "${PERF_SYSTEM_TUNE_LOG:-/dev/null}"
perf system tune --profile=throughput --dry-run | tee -a "${PERF_SYSTEM_TUNE_LOG:-/dev/null}"
perf system tune | tee -a "${PERF_SYSTEM_TUNE_LOG:-/dev/null}"
perf system status | tee "${PERF_SYSTEM_STATUS_LOG:-/dev/null}"
perf system test | tee "${PERF_SYSTEM_TEST_LOG:-/dev/null}"

# benchmark
perf benchmark rdtsc
perf benchmark 'imul eax, 42' -m latency -e duration_time
perf benchmark 'mov eax, 42' -m throughput -e duration_time --json snippet.json
perf benchmark 'mov eax, 42' -m latency,throughput -e duration_time
perf benchmark 'mov eax, 42' -e cycles,instructions
perf benchmark 'mov eax, 42' -e cycles --event instructions
perf benchmark 'mov eax, 42' -e 'topdown-*'
perf benchmark 'imul eax, 42' -m latency -e cycles --backend unroll
perf benchmark 'mov rax, [rdi]' -m throughput -e cycles --backend loop
perf benchmark 'mov eax, ebx' --setup 'mov ebx, 1' -e cycles
perf benchmark 'mov rax, [rdi]' -e cycles --data.rdi=0x42000000000 --data[0x42000000000]=123
perf benchmark 'mov eax, 42' -e cycles --config.dcache=hot,cold | tee dcache.log
grep -q 'config.dcache' dcache.log
grep -qw 'hot' dcache.log
grep -qw 'cold' dcache.log
perf benchmark 'mov eax, 42' -e cycles --config.branch=predictable,unpredictable
perf benchmark 'mov eax, 42' -e cycles --config.code.align=1,16
perf benchmark 'mov eax, 42' -e cycles --config.backend.seed=123
perf benchmark 'mov eax, 42' -e cycles --config.thread.affinity=0
perf benchmark 'mov eax, 42' -e cycles --config.stack.size=4096
perf benchmark 'mov rax, [rdi]' -e cycles --config.heap.size=4096
perf benchmark 'mov eax, [rdi]' -e cycles --data.rdi=0x42000000000 --data[0x42000000000]=42 --config.dcache.L1='[{hit_rate:100},{hit_rate:50}]'
perf benchmark 'mov eax, 42' -e cycles --debug

cat > fizz.cpp <<'EOF'
#include <perf/perf.h>

extern "C" [[nodiscard]] auto func(int n) -> const char* {
    auto r = "Unknown";
    if (n % 15 == 0) r = "FizzBuzz";
    else if (n % 3 == 0) r = "Fizz";
    else if (n % 5 == 0) r = "Buzz";
    return r;
}

extern "C" [[nodiscard]] auto hot(int n) -> int {
    auto s = 0;
    PERF_LABEL(hot_begin);
    for (int i = 0; i < n; ++i) {
        s += i;
    }
    PERF_LABEL(hot_end);
    return s;
}
EOF

cat > fizz_main.cpp <<'EOF'
extern "C" auto func(int n) -> const char*;
extern "C" auto hot(int n) -> int;
int main(int argc, const char**) {
    return func(argc + 14)[0] + hot(argc + 99);
}
EOF

g++ -O3 -I lib -c -o fizz.o fizz.cpp
g++ -O3 -c -o fizz_main.o fizz_main.cpp
g++ -o fizz fizz_main.o fizz.o

perf benchmark fizz.o --list | tee fizz-list.log
grep -q 'label.*hot_begin' fizz-list.log
grep -q 'label.*hot_end' fizz-list.log
grep -q 'func.* func' fizz-list.log
perf benchmark fizz.o:hot -m latency -e duration_time --data.arg0=100 --json hot.json
grep -q '"name": "hot' hot.json
grep -q '"duration_time"' hot.json
grep -q '"config"' hot.json
perf benchmark fizz.o:hot_begin..hot_end -m latency -e cycles --data.arg0=100
perf benchmark fizz.o:func -m latency -e cycles --data.arg0=15
perf benchmark fizz.o:func..func+0x20 -m latency -e cycles --data.arg0=15
perf benchmark fizz.o:func -e cycles --data.arg0='[1,3,5]'

cat > work.cpp <<'EOF'
extern "C" auto work(int n) -> int {
    auto s = 0;
    for (auto i = 0; i < n; ++i) {
        s += i;
    }
    return s;
}
EOF

cat > work_main.cpp <<'EOF'
extern "C" auto work(int n) -> int;
int main(int argc, const char**) {
    return work(argc);
}
EOF

g++ -O3 -c -o work.o work.cpp
g++ -O3 -c -o work_main.o work_main.cpp
g++ -o work work_main.o work.o
perf benchmark work.o:work -m latency -e duration_time --data.rdi=100 --json work.json
grep -q '"name": "work' work.json
grep -q '"duration_time"' work.json
perf benchmark work.o:work -m throughput -e cycles --data.rdi=100
perf benchmark work.o:work -e cycles --data.rdi=100

cat > asm.s <<'EOF'
.text
.globl asm_bench
.type asm_bench, @function
asm_bench:
  mov eax, 42
asm_end:
  ret
.size asm_bench, .-asm_bench
EOF

perf benchmark asm.s:asm_bench -e cycles
perf benchmark asm.s:asm_bench..asm_end -e cycles

cat > member.cpp <<'EOF'
#include <perf/perf.h>

struct counter {
    long member(long n);
    long value{};
    long step{};
};

long counter::member(long n) {
    PERF_LABEL(member_begin);
    auto s = 0;
    for (long i = 0; i < n; ++i) {
        s += value; value += step;
    }
    PERF_LABEL(member_end);
    return s;
}

counter global{0, 3};
void setup() { global.value = 1; }
void teardown() { global.value = 0; }
EOF

g++ -O3 -I lib -c -o member.o member.cpp
g++ -O3 -shared -o libwork.so work.cpp

perf benchmark "member.o:counter::member(long)" -m latency -e cycles --setup member.o:setup --teardown member.o:teardown --data.rdi=0x42000000000 --data.rsi=100 --data[0x42000000000:]=1 --data[0x42000000008:]=3
perf benchmark libwork.so:work -e cycles --data.rdi=100
perf benchmark $(whereis libc.so | awk '{print $2}'):strlen -m latency -e cycles
perf benchmark $(whereis libc.so | awk '{print $2}'):strstr
perf benchmark $(whereis libc.so | awk '{print $2}'):memcpy
perf benchmark $(whereis libc.so | awk '{print $2}'):memmove
perf benchmark $(whereis libc.so | awk '{print $2}'):qsort
perf benchmark $(whereis libc.so | awk '{print $2}'):bsearch
perf benchmark $(whereis libc.so | awk '{print $2}'):printf
perf benchmark $(whereis libc.so | awk '{print $2}'):abs
perf benchmark $(whereis libc.so | awk '{print $2}'):atoi
perf benchmark $(whereis libc.so | awk '{print $2}'):atof
perf benchmark $(whereis libc.so | awk '{print $2}'):atol
perf benchmark $(whereis libc.so | awk '{print $2}'):strtol

# profile
perf profile -f hot -e cycles --json profile.json -- ./fizz
grep -q '"name": "hot"' profile.json
grep -q '"address"' profile.json
perf profile -f func -f hot -e cycles --json profile-multi.json -- ./fizz
grep -q '"name": "func"' profile-multi.json
grep -q '"name": "hot"' profile-multi.json
perf profile -f hot_begin..hot_end -e cycles --json profile-region.json -- ./fizz
grep -q '"name": "hot_begin..hot_end"' profile-region.json
perf profile -f hot -e cycles --buffer-size 1024 --json profile-buf.json -- ./fizz
perf profile -f hot -e cycles --json /dev/null -- ./fizz
perf profile -f work -e cycles --json profile-work.json -- ./work
grep -q '"name": "work"' profile-work.json

# view
perf view -e 'duration_time/operations' -s min,median,max -- hot.json | tee view-table.log
grep -q 'duration_time/operations' view-table.log
grep -q 'median' view-table.log
perf view -e 'duration_time/operations' -s min,median,p99 -- snippet.json
perf view -f 'mode == "latency"' -- hot.json
perf view -e 'data*' -s '' -- hot.json
perf view -g '' -s '' -- work.json
perf view --json view.json -- work.json
grep -q '"stat": "median"' view.json
grep -q '"duration_time/operations"' view.json
perf view -- view.json
perf view -- profile.json
perf view -- profile-multi.json
perf view -- profile-region.json
perf view -- profile-buf.json
perf view -- profile-work.json
mkdir -p results
cp hot.json snippet.json work.json results/ 2>/dev/null || true
perf view -- results/
perf benchmark 'mov eax, 42' -m latency -e duration_time | perf view -e 'duration_time/operations' -s min,median,p99

# plot
perf plot --config.backend=ascii -e 'duration_time/operations' -t hist -- hot.json
perf plot --config.backend=ascii -t ecdf+bar -- hot.json
perf plot --config.backend=ascii -t ecdf,bar -- hot.json
perf plot --config.backend=ascii -t ecdf -t hist -- hot.json
perf plot --config.backend=ascii -t ecdf+hist+line -t bar -- hot.json
perf plot --config.backend=ascii -t line -t scatter -t point -- hot.json
perf plot --config.backend=ascii -e 'duration_time/operations' -x time -y 'duration_time/operations' --config.logx=true --config.logy=true -- hot.json
perf plot --config.backend=ascii -g file,mode -f 'mode == "latency"' -- hot.json
perf plot --config.backend=ascii -e 'duration_time/operations' -- hot.json > plot-ascii.log
grep -q 'fizz' plot-ascii.log
perf plot -t boxen --config.backend=ascii -- hot.json > plot-boxen.log
grep -q 'fizz' plot-boxen.log
perf plot --json plot.json -- hot.json
grep -q '"duration_time"' plot.json
grep -q '"config.dcache"' plot.json
perf plot --config.backend=ascii -- profile.json

# compare
perf benchmark 'mov eax, 42' -m latency -e duration_time -n base --json base.json
perf benchmark 'mov eax, 42' -m latency -e duration_time -n cand --json cand.json
perf compare --baseline base -- base.json cand.json | tee compare-table.log
grep -q 'config.dcache' compare-table.log
perf compare --json compare.json --baseline base -- base.json cand.json
grep -q '"baseline": "base' compare.json
grep -q '"challenger": "cand' compare.json
grep -q '"config.dcache"' compare.json
perf compare -e 'duration_time/operations' -f 'mode == "latency"' --alpha 0.01 -- base.json cand.json

# analyze
perf analyze 'mov eax, 42' -e assembly-intel,latency,throughput
perf analyze 'mov eax, 42' -e assembly-intel | llvm-mca
perf analyze fizz.o:hot --data.arg0=100 -e assembly-intel,latency,throughput
perf analyze fizz.o:hot_begin..hot_end --data.arg0=100
perf analyze fizz.o:func..func+0x20 --data.arg0=15 -e assembly-intel
perf analyze fizz.o:func -e 'assembly-intel,data*' --data.arg0=15
perf analyze fizz.o:hot --filter 'latency > 1'
perf analyze fizz.o:hot --data.arg0=100 --filter '100 in `data.rdi`'
perf analyze "member.o:counter::member(long)" --data.rdi=0x42000000000 --data.rsi=100
perf analyze asm.s:asm_bench
perf analyze fizz.o:hot -- profile.json
perf analyze fizz.o:hot -- hot.json
perf analyze fizz.o:hot --data.arg0=100 -e assembly-intel,latency,throughput --json analyze.json
grep -q '"assembly-intel"' analyze.json
grep -q '"latency"' analyze.json
grep -q '"throughput"' analyze.json
perf analyze 'mov eax, 42' -e assembly-intel,latency,throughput --json analyze-mov.json
grep -q '"assembly-intel": "mov eax, 0x2a"' analyze-mov.json
perf analyze $(whereis libc.so | awk '{print $2}'):abs
perf analyze $(whereis libc.so | awk '{print $2}'):strlen --config.mode=disassemble
perf analyze $(whereis libc.so | awk '{print $2}'):strlen --config.mode=trace
perf analyze $(whereis libc.so | awk '{print $2}'):strlen --config.mode=explore

perf view -- analyze.json

cat > debug.cpp <<'EOF'
auto func(int x) -> int {
    auto sum = 0;
    for (auto i = 0; i < 4; i++) {
        if (x > 2) {
            sum += x * i;
        } else {
            sum -= i;
        }
    }
    return sum;
}
EOF
g++ -O3 -g -c -o debug.o debug.cpp

perf analyze debug.o:func -e index,assembly-intel,source-debug
perf analyze debug.o:func -e index,assembly-intel,source-decompile-c
perf record -e cycles:u -c 100000 -o perf.data -- ./work
perf analyze work:work -- perf.data

perf analyze 'mov eax, 42' -e assembly-intel --json analyze-a.json
perf analyze 'mov eax, 42' -e assembly-intel --json analyze-b.json
perf compare -- analyze-a.json analyze-b.json | tee compare-analyze.log
grep -q 'proven equivalent' compare-analyze.log
perf compare --json compare-analyze.json -- analyze-a.json analyze-b.json
grep -q '"proven": true' compare-analyze.json
perf analyze 'mov eax, 43' -e assembly-intel --json analyze-c.json
perf compare -- analyze-a.json analyze-c.json | tee compare-analyze-diff.log
grep -q 'not equivalent' compare-analyze-diff.log
perf analyze 'mov eax, 42' -e assembly-intel --json analyze-a.json --config.explore.steps=4096
perf compare --config.explore.timeout=2 -- analyze-a.json analyze-b.json | tee compare-analyze-cfg.log
grep -q 'proven equivalent' compare-analyze-cfg.log

# optimize
perf optimize work --list -- work.json | tee optimize-list.log
grep -q 'hotness' optimize-list.log
grep -q 'work' optimize-list.log
perf optimize work --dry-run -- work.json | tee optimize-dry.log
grep -q 'peephole, branch, layout, align' optimize-dry.log
perf optimize work --output work.opt -- work.json
perf optimize work --output work.peephole --opt peephole -- work.json
perf optimize work --output work.branch --opt branch -- work.json
perf optimize work --output work.layout --opt layout -- work.json
perf optimize work --output work.align --opt align --config.layout.align=64 -- work.json
perf optimize work --output work.all --opt peephole,branch,layout,align -- work.json
perf optimize work --output work.hot --opt layout --config.layout.order=hot-first -- work.json profile-work.json
perf optimize work --output work.report -- work.json
perf optimize work --config.opt=peephole,branch --output work.config -- work.json

# run
perf stat -e cycles,instructions -- ./work
taskset -c 1 perf stat -e cycles,instructions -- ./work

./work.opt
./work.peephole
./work.branch
./work.layout
./work.align
./work.all
./work.hot
./work.config
./work.report
