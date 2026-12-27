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

Reusable performance-engineering skills for **x86-64 Linux**, combining
[linux-perf](https://perfwiki.github.io/main) with **perf-labs/perf**. Load the
task-specific file below; every file follows the same rule: **measure, predict,
test, and record — do not guess.**

Defaults live only in `etc/perfconfig` (installed as `perf/perfconfig`); read
them through `perf.cfg` / `perf <command> -h`. See
[`etc/README.md`](../etc/README.md) for keys, aliases, and layering.

| Skill                                       | Command / use when                                                                                      |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| [`perf-system`](perf-system/SKILL.md)       | `perf system` — characterize, tune, and validate the system; PMU/RDPMC permissions and self-test        |
| [`perf-stat`](perf-stat/SKILL.md)           | `perf stat` — whole-process counters/rates, grouped/repeated runs, software events, top-down slots      |
| [`perf-top`](perf-top/SKILL.md)             | `perf top` — quick interactive live sampling of a process or CPUs                                       |
| [`perf-record`](perf-record/SKILL.md)       | `perf record` — sampled profiles, call graphs, `perf mem`/`c2c`, probe/dynamic events, `perf.data` flow |
| [`perf-report`](perf-report/SKILL.md)       | `perf report` — symbol/call-graph sample attribution, inclusive/self cost, hierarchy                    |
| [`perf-annotate`](perf-annotate/SKILL.md)   | `perf annotate` — per-instruction/source sample annotations                                             |
| [`perf-probe`](perf-probe/SKILL.md)         | `perf probe` — dynamic kprobe/uprobe tracepoints for `stat`/`record`/`top`                              |
| [`perf-list`](perf-list/SKILL.md)           | `perf list` — discover events/PMUs/metrics and verify top-down or hybrid support                        |
| [`perf-benchmark`](perf-benchmark/SKILL.md) | `perf benchmark` — isolated target cost, config/input control, top-down attribution                     |
| [`perf-profile`](perf-profile/SKILL.md)     | `perf profile` — trace marked labels/functions/regions in a live process                                |
| [`perf-analyze`](perf-analyze/SKILL.md)     | `perf analyze` — disassembly, models, source/DWARF, counter joins, `llvm-mca`, CFGs, proofs             |
| [`perf-optimize`](perf-optimize/SKILL.md)   | `perf optimize` — hotness-guided ELF rewrites (`peephole`, `branch`, `layout`, `align`)                 |
| [`perf-compare`](perf-compare/SKILL.md)     | `perf compare` — statistical verdicts and symbolic equivalence proofs                                   |
| [`perf-view`](perf-view/SKILL.md)           | `perf view` — reshape, filter, group, aggregate, and project saved/piped results                        |
| [`perf-plot`](perf-plot/SKILL.md)           | `perf plot` — ECDF/distribution/scaling charts and analyze CFG plots                                    |

## Approaches

- **New system:** `system` → `list` → `perf system info/status/test`.
- **Why is the application slow?** `stat`/`top`/`record` → `report`/`annotate` → `benchmark`/`profile` → `analyze` → `benchmark` + `compare`.
- **Is this change faster?** `benchmark`/`profile` (with pinned config) → `compare`; use `view`/`plot` to inspect results.
- **Memory:** `record` (`perf mem`/`c2c`) → `stat`/`benchmark`.
- **Binary rewrite:** `optimize` → `benchmark` → `compare`.
- **Event availability:** `list`; **dynamic events:** `probe`; **verdicts:** `compare`.
