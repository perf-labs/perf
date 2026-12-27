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
[linux-perf](https://perfwiki.github.io/main) with **perf-labs/perf**. Start
with [`perf`](perf/SKILL.md) for the full evidence-driven loop, then load the
task-specific skill below.

| Skill                                       | Command / use when                                                                                      |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| [`perf`](perf/SKILL.md)                     | Whole performance-engineering loop — preflight, observe, attribute, experiment, compare, record, decide |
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

## Example

Install all skills, including the entry-point [`perf`](perf/SKILL.md) skill,
from the repository root:

| Agent / LLM | Directory                    | Command                                                                                            |
| ----------- | ---------------------------- | -------------------------------------------------------------------------------------------------- |
| Claude Code | `~/.claude/skills/`          | `mkdir -p ~/.claude/skills && cp -r skills/perf skills/perf-* ~/.claude/skills/`                   |
| Codex       | `~/.codex/skills/`           | `mkdir -p ~/.codex/skills && cp -r skills/perf skills/perf-* ~/.codex/skills/`                     |
| OpenCode    | `~/.config/opencode/skills/` | `mkdir -p ~/.config/opencode/skills && cp -r skills/perf skills/perf-* ~/.config/opencode/skills/` |
| Cursor      | `~/.cursor/skills/`          | `mkdir -p ~/.cursor/skills && cp -r skills/perf skills/perf-* ~/.cursor/skills/`                   |
| Gemini CLI  | `~/.gemini/skills/`          | `mkdir -p ~/.gemini/skills && cp -r skills/perf skills/perf-* ~/.gemini/skills/`                   |

Then ask your agent to run the loop below on a workload. It mirrors the evidence-driven loop in [`perf`](perf/SKILL.md):
**observe → recall → hypothesize → predict → experiment → evaluate → remember → decide**, then repeat on the next bottleneck.

Use the perf skills on (`<workload>`):

1. **Preflight** — [`perf-system`](perf-system/SKILL.md) and
   [`perf-list`](perf-list/SKILL.md): characterize and tune the host for
   reliable measurements (`perf system info/status/test`), then verify event,
   PMU, and top-down support before naming a counter.
2. **Observe** — measure the current cost, top-down slots, and raw counters:
   - Whole process: [`perf-stat`](perf-stat/SKILL.md) (top-down, latency vs
     throughput), [`perf-top`](perf-top/SKILL.md) for live orientation, and
     [`perf-record`](perf-record/SKILL.md) → [`perf-report`](perf-report/SKILL.md)
     / [`perf-annotate`](perf-annotate/SKILL.md) for sampled attribution.
   - Isolated target: [`perf-benchmark`](perf-benchmark/SKILL.md) with the
     canonical `PIN`.
   - Live marked labels, functions, or regions:
     [`perf-profile`](perf-profile/SKILL.md).
   - Dynamic events, if needed: [`perf-probe`](perf-probe/SKILL.md).
3. **Recall, hypothesize, and predict** — check the experiment ledger for prior
   results on this state, explain the dominant bound with
   [`perf-analyze`](perf-analyze/SKILL.md), and write down which metric moves,
   in which direction, and by what threshold before experimenting.
4. **Experiment** — benchmark the baseline with
   [`perf-benchmark`](perf-benchmark/SKILL.md) using `PIN`; change exactly one
   variable (a source change, or [`perf-optimize`](perf-optimize/SKILL.md) for
   hotness-guided ELF rewrites); benchmark the challenger with the identical
   `PIN`.
5. **Evaluate** — decide with [`perf-compare`](perf-compare/SKILL.md)
   (statistical verdict or symbolic equivalence). Use
   [`perf-view`](perf-view/SKILL.md) and [`perf-plot`](perf-plot/SKILL.md) to
   inspect or present results, not to declare a winner.
6. **Remember, decide, and repeat** — append the verdict (`accept`, `reject`,
   or `inconclusive`) and its evidence to the ledger, confirm the mechanism,
   then loop back to step 2 for the next bottleneck. Stop when the goal is met
   or the dominant bound is exhausted.
7. **Clean up and report** — restore the system profile and affinity, and
   report exact commands, artifact paths, units, verdict, mechanism, and
   remaining gaps.
