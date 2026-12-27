---
name: perf
description: "End-to-end performance-engineering workflow: tune and validate the system, verify event availability, profile top-down, benchmark the hot path, analyze the results, optimize one change at a time on measured evidence, and record every experiment so results are reproducible and reusable. Use when improving the latency or throughput of a workload."
---

# Performance-engineering workflow

Use the perf skills to improve the latency/throughput of `<workload>`,
following these steps in order and loading the task-specific skill for each
step.

## Workflow

1. **Tune the system and verify event availability.** Tune the system with
   [`perf-system`](../perf-system/SKILL.md), and verify that the events needed
   are available with [`perf-list`](../perf-list/SKILL.md).
2. **Profile top-down microarchitectural events** with
   [`perf-stat`](../perf-stat/SKILL.md) or [`perf-top`](../perf-top/SKILL.md):
   - For **latency**, profile the hot regions/functions with
     [`perf-profile`](../perf-profile/SKILL.md).
   - For **throughput**, sample the hot functions with
     [`perf-record`](../perf-record/SKILL.md).
3. **Benchmark the hot path** with [`perf-benchmark`](../perf-benchmark/SKILL.md).
4. **Analyze and inspect the results** with
   [`perf-analyze`](../perf-analyze/SKILL.md),
   [`perf-report`](../perf-report/SKILL.md),
   [`perf-view`](../perf-view/SKILL.md), and
   [`perf-plot`](../perf-plot/SKILL.md).
5. **Optimize based on the data,** making a single code change — or rewriting
   a binary — with [`perf-optimize`](../perf-optimize/SKILL.md).
6. **Record the experiment and learn from it.** Store the results and all
   experiment details (see [Recording experiments](#recording-experiments)),
   and consult past experiments before starting the next one.

## Non-negotiable principles

- **Optimize the right thing.** Always distinguish latency from throughput,
  and the hot path from the real bottlenecks.
- **Answer "what if", not just the happy path.** Always consider what happens
  beyond the expected case.
- **Know your hardware.** Always share the system information obtained with
  [`perf-system`](../perf-system/SKILL.md).
- **Control the noise.** Always tune the system for benchmarking/profiling —
  the benchmark should control the noise, not let the noise control the
  benchmark.
- **Use appropriate counters and metrics.** Always use the appropriate
  performance counters and metrics (for example `@topdown` and `@ipc`).
- **Verify hypotheses.** Always verify the hypotheses and
  understand the assembly, data, and results — hardware execution is the
  truth.
- **Never be biased.** Performance is not a number: do not settle on a single
  execution; explore the best, the real, and the worst possible executions.
- **Make results reproducible.** Record everything needed to rerun the
  experiment exactly — system state, config, inputs, seed, and placement. It
  is easy to produce wrong data without doing anything obviously wrong: an
  uncontrolled frequency, cache/TLB state, input, or background load silently
  invalidates the numbers, so a conclusion that cannot be reproduced must not
  be trusted.
- **Never claim an improvement without evidence.** Never claim a performance
  improvement without statistical verification with
  [`perf-compare`](../perf-compare/SKILL.md) and profiling in real
  environments — if you can't measure it, you can't improve it.

## Notes

- To add dynamic events, use [`perf-probe`](../perf-probe/SKILL.md).
- To add code markers, use [`lib/perf`](../../lib/perf).
- Store every experiment — system, hypothesis, artifacts, and all details needed to reproduce experiment in `.perf/experiments/` directory, and learn from past experiments.

## Resources

### References

- [CLI reference](../../bin/README.md)
- [Config reference](../../etc/README.md)
- [Python API](../../src/README.md#api)
- [Code markers](../../lib/README.md)
- [How it works](../../src/README.md#how-it-works)
- [Tutorial](../../TUTORIAL.md)
- [Examples](../../examples/README.md)
- [Studies](../../studies/README.md)

### Publications

- [Measuring workloads with toplev](https://github.com/andikleen/pmu-tools/wiki/toplev-manual)
- [Software Optimization Resources](https://www.agner.org/optimize)
- [Performance Analysis and Tuning on Modern CPUs](https://github.com/dendibakh/perf-book/releases)
- [Algorithms for Modern Hardware](https://en.algorithmica.org/hpc)
- [CPU Performance Engineering](https://github.com/usamahz/cpu-performance-engineering)

### Specifications

- [Intel Software Developer's Manual](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html)
- [AMD Reference Manual](https://docs.amd.com)
- [ARM Architecture Reference Manual](https://developer.arm.com/documentation/ddi0487/latest)
- [Nvidia Reference Manual](https://docs.nvidia.com)
- [RISC-V Ratified Specifications](https://docs.riscv.org)
- [ABI, DWARF, ELF](https://refspecs.linuxbase.org)
- [Kernel](https://docs.kernel.org)
