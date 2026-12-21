// External shared-library targets: glibc ifunc symbols.
// REQUIRES: x86_64, system-libc
// RUN: perf benchmark %libc:strlen -m latency -e duration_time --data.arg0=0x4200000000 '--data[0x4200000000:]=hello' --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf benchmark %libc:abs -m latency -e duration_time --data.arg0=42 --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin -m latency or --dcache=hot; try %libc:memcpy or --list

int libc_targets_anchor(void) { return 0; }
