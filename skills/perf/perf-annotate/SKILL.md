---
name: perf-annotate
description: "Per-instruction sample annotation with linux-perf perf annotate: source interleaving, sample counts/periods, symbol selection, disassembly syntax, debug-info requirements, and limitations of sample weights on instructions."
---

# Instruction/source annotation with `perf annotate`

Use `perf annotate` to see **where recorded samples landed inside a symbol**:
disassembly interleaved with source (when debug info is available) and sample
percentages/periods. It is the bridge from [`report`](../perf-report/SKILL.md) hot symbols
to the specific instructions and then [`analyze`](../perf-analyze/SKILL.md) models,
disassembly, or proofs. For the record step see [`record`](../perf-record/SKILL.md).

## Basic use

```sh
# annotate one symbol from perf.data
perf annotate -i perf.data --stdio -s work
perf annotate -i perf.data --stdio -s work --source
perf annotate -i perf.data --stdio -s work --show-nr-samples

# show sample counts, or show summed period alongside percentages
perf annotate -i perf.data --stdio -s work --source --show-nr-samples
perf annotate -i perf.data --stdio -s work --show-total-period

# limit/format the display
perf annotate -i perf.data --stdio -s work --percent-limit 1
perf annotate -i perf.data --stdio -s work --disassembler-style intel
perf annotate -i perf.data --stdio -s work --skip-missing
```

| Option                       | Meaning                                                                                       |
| ---------------------------- | --------------------------------------------------------------------------------------------- |
| `-i`, `--input FILE`         | Input `perf.data`                                                                             |
| `-s`, `--symbol SYMBOL`      | Symbol to annotate (needed when the capture covers more than one symbol)                      |
| `--stdio`                    | Plain text output (otherwise interactive TUI)                                                 |
| `--source`                   | Interleave source with assembly when readable (default where supported)                       |
| `-l`, `--print-line`         | Print matching source lines (may be slow)                                                     |
| `-n`, `--show-nr-samples`    | Show a sample-count column (mutually exclusive with `--show-total-period`)                    |
| `--show-total-period`        | Show summed period as well as percentages (mutually exclusive with `-n`)                      |
| `--percent-limit N`          | Hide lines below the percent threshold                                                        |
| `--percent-type TYPE`        | `local-period`, `global-period`, or `hits` semantics for percentages (see `perf annotate -h`) |
| `--disassembler-style STYLE` | Disassembly syntax/format (e.g. `intel`)                                                      |
| `--skip-missing`             | Skip symbols with missing source/debug information instead of failing                         |
| `-k`, `--vmlinux FILE`       | Kernel image for kernel symbol/source annotation                                              |
| `--symfs DIR`                | Look up debug/source files under a different root                                             |

## What the numbers mean

- **Sample weights, not exact cycles.** The percentages and periods are
  recorded sample weights (and sample counts with `-n`) for the selected
  event(s). Sampling skid, period granularity, multiplexing, and dropped
  samples make per-instruction values approximate; a high row means "samples
  landed here", not "this instruction took exactly N cycles".
- **Source interleaving needs debug info.** `--source` works when debug
  info/source paths are available; without DWARF you still get disassembly with
  sample annotations. Inline functions require DWARF to attribute to source.
- **Symbols first.** If `perf annotate` reports a missing/unknown symbol or
  empty annotation, verify the capture has symbols and the name matches
  (`perf report` can list symbols); examine `-k`/`--symfs`/build IDs and
  symbol versions. `[unknown]` means unresolved symbols, not zero cost.
- **Hybrid PMUs and events.** Annotations mix only the events in the capture;
  if multiple events/PMUs were recorded, keep them separate when interpreting
  instruction weights. Record with a single well-chosen event when comparing
  instruction-level attribution.
- **Top-down scope.** `perf annotate` annotates recorded sample events, not
  top-down slot percentages. For slot attribution use
  `perf stat --topdown` ([`stat`](../perf-stat/SKILL.md#top-down-with-perf-stat)) or
  `perf benchmark -e 'topdown-*'` ([`benchmark`](../perf-benchmark/SKILL.md)); for
  modeled instruction latency/throughput use [`analyze`](../perf-analyze/SKILL.md).

## From annotation to a change

1. Use [`report`](../perf-report/SKILL.md) to choose the hot symbol and check self cost.
2. Annotate it to find candidate instructions/source lines carrying samples.
3. Check the mechanism with `perf analyze` (disassembly, branches, DWARF
   fields, modeled latency/throughput, our joined counters) and form a
   falsifiable prediction.
4. Change one variable, re-record/annotate to confirm the mechanism moved, and
   decide with [`compare`](../perf-compare/SKILL.md) on repeated controlled measurements.

## Pitfalls

- **Treating annotation as a cycle-accurate profile.** Percentages are sample
  shares under the recording's period and skid; use fixed-period/precise
  sampling where supported and repeat the measurement.
- **Missing debug info interpreted as correct source.** Without DWARF/source,
  `--source` cannot show source truth; use disassembly and label it as such.
- **Wrong symbol or build.** Annotations are tied to the binary/build ID in
  `perf.data`; annotate the same binary you recorded and keep symbols/debug
  info available.
- **Comparing two annotations directly.** Use identical event, scope, sample
  rate, binary, and workload; otherwise differences may be sampling/scope
  rather than code cost. Verify with `perf compare`.

See [`bin/README.md`](../../../bin/README.md),
[`TUTORIAL.md`](../../../TUTORIAL.md), and [`record`](../perf-record/SKILL.md).

## Python API

No perf-labs Python API; `perf annotate` is a linux-perf/CLI command.
See [`bin/README.md`](../../../bin/README.md).
