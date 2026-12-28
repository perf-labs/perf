---
name: perf-report
description: "Read sample attribution from perf.data with linux-perf perf report: sorting and grouping by symbol/DSO/comm, inclusive vs self cost, call graphs, hierarchy, filtering limits, symbols/debug info, and sampling caveats."
---

# Reading samples with `perf report`

Use `perf report` for **symbol and call-graph attribution** from a
[`perf record`](../perf-record/SKILL.md) capture: which symbols, DSOs, comms, and call paths
own the recorded samples. For instruction/source rows use
[`annotate`](../perf-annotate/SKILL.md); for live quick orientation use
[`top`](../perf-top/SKILL.md); for whole-process counts/rates use [`stat`](../perf-stat/SKILL.md).

## Basic use

```sh
perf report -i perf.data --stdio --sort comm,dso,symbol --percent-limit 0.5
perf report -i perf.data --stdio -g graph,0.5,caller
perf report -i perf.data --stdio --no-children --sort symbol
perf report -i perf.data --stdio --hierarchy
perf report -i perf.data --stdio --stats
perf report -i perf.data --stdio --header-only
```

`--stdio` writes the text report instead of opening the TUI. `-i/--input`
selects the `perf.data` file; with no explicit input perf searches the current
directory.

## Reading the output

- **Percentages are sample weights**, relative to the recorded period/event,
  not necessarily normalized cycles per instruction. Sampling skid and coarse
  period mean per-instruction/per-symbol percentages are approximate; use a
  fixed period and/or precise events/PEBS where supported for finer
  attribution.
- **`--children` (default) shows inclusive costs including callees;** use
  `--no-children` for self cost. A symbol high in the inclusive list may just
  own the callpath; check self cost and the call graph before blaming it.
- **Sort keys choose the question.** `--sort symbol` groups by symbol;
  `--sort comm,dso,symbol` separates processes/libraries; `--sort
  comm,dso,symbol` plus `--percent-limit 0.5` hides tiny entries. Use
  `--hierarchy` for an expandable call-tree view in the TUI/report.
- **Call graphs depend on how you recorded.** `-g graph,0.5,caller` prints the
  recorded callchain view; `--children`/`--no-children` and the recorded unwind
  mode (frame pointer, DWARF, LBR) change what inclusive costs mean. Poor
  unwind mode yields poor stacks, not accurate attribution.
- **Missing symbols and debug info.** Missing symbols appear as `[unknown]`;
  fix by preserving symbols, installing debug info, and supplying
  `--symfs`/`-k` for the matching kernel. Kernel addresses may be hidden by
  `kptr_restrict`. Inline functions require DWARF to attribute to source.
- **Lost samples/stats.** Check `--stats`/warnings when samples may have been
  dropped or buffers overflowed; adjust `record` rate/buffer settings and
  recollect rather than trusting incomplete attribution.
- **Hybrid PMUs.** If events expand across `cpu_core` and `cpu_atom`, report
  rows are from whichever PMU was recorded; keep CPU/PMU scope explicit.
- **Top-down.** `perf report` shows sample attribution for recorded events.
  Recording top-down events gives raw sample weights, not the four normalized
  level-1 slot percentages (and may require system-wide `-a`); use
  [`stat`](../perf-stat/SKILL.md) (`perf stat --topdown`) or [`benchmark`](../perf-benchmark/SKILL.md)
  (`perf benchmark -e 'topdown-*'`) for slot attribution.

## Report → annotate → verdict

1. Use `perf report` to find hot symbols and call paths; check self vs
   inclusive cost and symbol coverage.
2. Open the hot symbol with [`annotate`](../perf-annotate/SKILL.md) for instruction/source
   sample rows.
3. Form a falsifiable mechanism hypothesis; measure a controlled change with
   [`benchmark`](../perf-benchmark/SKILL.md) and decide with [`compare`](../perf-compare/SKILL.md).
   A sample report is an observation, not evidence that a code change is
   faster.

## Pitfalls

- **Treating percentages as exact cycles.** Weights are sample-based; skid,
  multiplexing, and lost samples make them approximate.
- **Comparing report output across changed binaries or scopes.** Symbols,
  inline attribution, PMU type, CPU affinity, and workload must match when
  comparing captures; a `perf diff` symbol delta is exploratory only.
- **Reading only inclusive costs.** A hot inclusive parent can hide the real
  self-cost leaf; switch with `--no-children` and inspect the graph.
- **Missing symbols interpreted as idle/unaccounted.** `[unknown]` means
  symbols/debug info were unavailable, not that the code did no work.
- **Using a report as a significance test.** Use repeated controlled runs and
  [`compare`](../perf-compare/SKILL.md).

See [`bin/README.md`](../../../bin/README.md),
[`TUTORIAL.md`](../../../TUTORIAL.md), and
[`record`](../perf-record/SKILL.md) for `perf.data` creation and export.

## Python API

No perf-labs Python API; `perf report` is a linux-perf/CLI command.
See [`bin/README.md`](../../../bin/README.md).
