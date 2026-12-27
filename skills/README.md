<!--
The MIT License (MIT)

Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
-->

# Skills

Reusable performance-engineering skills, combining [linux-perf](https://perfwiki.github.io/main) with [perf-labs/perf](https://github.com/perf-labs/perf). 
Start with the end-to-end workflow in [`perf`](perf/SKILL.md).

| Skill                                       | Command / use when                                                                                                   |
| ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| [`perf`](perf/SKILL.md)                     | End-to-end workflow — tune, verify events, profile, benchmark, analyze, and optimize one change at a time            |
| [`perf-system`](perf-system/SKILL.md)       | `perf system` — characterize, tune, and validate the system; PMU/RDPMC permissions and self-test                     |
| [`perf-stat`](perf-stat/SKILL.md)           | `perf stat` — whole-process counters/rates, grouped/repeated runs, software events, top-down slots                   |
| [`perf-top`](perf-top/SKILL.md)             | `perf top` — quick interactive live sampling of a process or CPUs                                                    |
| [`perf-record`](perf-record/SKILL.md)       | `perf record` — sampled profiles, call graphs, `perf mem`/`perf c2c`, dynamic probe events, and the `perf.data` flow |
| [`perf-report`](perf-report/SKILL.md)       | `perf report` — symbol/call-graph sample attribution, inclusive/self cost, hierarchy                                 |
| [`perf-annotate`](perf-annotate/SKILL.md)   | `perf annotate` — per-instruction/source sample annotations                                                          |
| [`perf-probe`](perf-probe/SKILL.md)         | `perf probe` — dynamic kprobe/uprobe tracepoints for `perf stat`/`perf record`/`perf top`                            |
| [`perf-list`](perf-list/SKILL.md)           | `perf list` — discover events/PMUs/metrics and verify top-down or hybrid support                                     |
| [`perf-benchmark`](perf-benchmark/SKILL.md) | `perf benchmark` — isolated target cost, config/input control, top-down attribution                                  |
| [`perf-profile`](perf-profile/SKILL.md)     | `perf profile` — trace marked labels/functions/regions in a live process                                             |
| [`perf-analyze`](perf-analyze/SKILL.md)     | `perf analyze` — disassembly, models, source/DWARF, counter joins, `llvm-mca`, CFGs, proofs                          |
| [`perf-optimize`](perf-optimize/SKILL.md)   | `perf optimize` — hotness-guided ELF rewrites (`peephole`, `branch`, `layout`, `align`)                              |
| [`perf-compare`](perf-compare/SKILL.md)     | `perf compare` — statistical verdicts and symbolic equivalence proofs                                                |
| [`perf-view`](perf-view/SKILL.md)           | `perf view` — reshape, filter, group, aggregate, and project saved/piped results                                     |
| [`perf-plot`](perf-plot/SKILL.md)           | `perf plot` — ECDF/distribution/scaling charts and `perf analyze` CFG plots                                          |

## Install

```sh
cp -r skills/perf* ~/.<AGENT>/skills/
```

## Example

```text
@perf optimize examples/*/hot_path.cpp for p99 latency
@perf-system check whether this system is ready to benchmark <workload>
@perf-list verify @topdown and @ipc support before profiling <workload>
@perf-profile trace the hot function in <workload>
@perf-record profile <workload> and find the hottest functions
@perf-benchmark measure <hot path> cycles in <workload>
@perf-analyze explain the top-down bottlenecks in the <workload> profile
@perf-optimize rewrite the hottest function in <binary> and verify the speedup
@perf-compare verify whether the <candidate> numbers beat <baseline>
```
