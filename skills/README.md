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

Performance-engineering study.

| Skill                                            | Command / use when                                                         |
| ------------------------------------------------ | -------------------------------------------------------------------------- |
| [`perf`](perf/SKILL.md)                          | End-to-end workflow                                                        |

Performance-engineering skills, combining [linux-perf](https://perfwiki.github.io/main) with [perf-labs/perf](https://github.com/perf-labs/perf).

| Skill                                            | Command / use when                                                         |
| ------------------------------------------------ | -------------------------------------------------------------------------- |
| [`perf-system`](perf/perf-system/SKILL.md)       | `perf system` - `info/tune/test`                                           |
| [`perf-list`](perf/perf-list/SKILL.md)           | `perf list` - supported `events`                                           |
| [`perf-probe`](perf/perf-probe/SKILL.md)         | `perf probe` - uprobe tracepoints for `perf stat`/`perf record`/`perf top` |
| [`perf-top`](perf/perf-top/SKILL.md)             | `perf top` - live sampling of a process or CPUs                            |
| [`perf-stat`](perf/perf-stat/SKILL.md)           | `perf stat` - stats of process counters                                    |
| [`perf-profile`](perf/perf-profile/SKILL.md)     | `perf profile` - trace `regions/functions` in a live process               |
| [`perf-benchmark`](perf/perf-benchmark/SKILL.md) | `perf benchmark` - symbolic benchmarking                                   |
| [`perf-record`](perf/perf-record/SKILL.md)       | `perf record` - sampled profiles                                           |
| [`perf-report`](perf/perf-report/SKILL.md)       | `perf report` - sample attribution                                         |
| [`perf-annotate`](perf/perf-annotate/SKILL.md)   | `perf annotate` - per-instruction sample annotations                       |
| [`perf-analyze`](perf/perf-analyze/SKILL.md)     | `perf analyze` - per-instruction `disassembly/decompile/debug`             |
| [`perf-compare`](perf/perf-compare/SKILL.md)     | `perf compare` - statistical verification                                  |
| [`perf-optimize`](perf/perf-optimize/SKILL.md)   | `perf optimize` - data-guided binary rewrites                              |
| [`perf-view`](perf/perf-view/SKILL.md)           | `perf view` - filter, group, sort, aggregate                               |
| [`perf-plot`](perf/perf-plot/SKILL.md)           | `perf plot` - `ECDF/box/bar/hist/cfg/...` plots                            |

## Install

```sh
cp -r skills/perf <AGENT>/skills/
```

## Example

```text
@perf optimize <target> for p99 latency
@perf-system check whether this system is ready to benchmark <workload>
@perf-list verify @topdown and @ipc support before profiling <workload>
@perf-profile trace the hot function in <workload>
@perf-record profile <workload> and find the hottest functions
@perf-benchmark measure <hot path> cycles in <workload>
@perf-analyze explain the top-down bottlenecks in the <workload> profile
@perf-optimize rewrite the hottest function in <binary> and verify the speedup
@perf-compare verify whether the <candidate> numbers beat <baseline>
```
