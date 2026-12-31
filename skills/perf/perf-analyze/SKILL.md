---
name: perf-analyze
description: "Instruction-level analysis with perf analyze: disassembly, uops.info latency/throughput/uops/ports models, source/DWARF fields, symbolic exploration data, counter joins from perf.data or perf-labs artifacts, llvm-mca, CFG plots, and symbolic equivalence proofs."
---

# Instruction-level analysis with perf analyze

`perf analyze` **does not benchmark the target**. It lists instructions in flow
order, explores paths/models symbolically, annotates data and source/DWARF
fields, and joins saved counter samples by address. For a shared-library call
target without explicit `--data`, it may probe generic zero/pointer argument
candidates in short-lived forked children until one returns, solely to choose a
safe exploration input; it does not use or report the probe's timing or return
value. Snippets, executables/objects, explicit-data targets, and
`disassemble`/`trace` modes never run the target. Use it to find and explain
candidate instructions after a dominant bound is known, then test a code change
with `perf benchmark` + `perf compare`. It is not evidence that a counter moved.

## Basic use

```sh
perf analyze a.out:func
perf analyze a.out:func -e index,address,size,assembly-intel,latency,throughput
perf analyze a.out:func --data.arg0=15
perf analyze a.out:func --json > analyze.json
perf analyze a.out:func --list
perf analyze 'mov eax, 42; add eax, 0x8888888; ret'
perf analyze foo.s:fizz..fizz_end
```

Targets use the same forms as `perf benchmark`: `FILE:SYMBOL`,
`FILE:begin..end`, `FILE:LABEL` for asm sources, or a raw Intel-syntax snippet.
A bare file is not a target; use `--list`. Shared-library symbols and glibc
indirect functions (`strlen`, `memcpy`, ...) resolve to the loaded
implementation. `config.mode` is `auto` (explores only when the target has
calls, branches, memory access, setup/teardown, or a faulting instruction),
`disassemble` (target bytes only), `trace` (follows jumps and direct calls), or
`explore` (trace then symbolic exploration); the default comes from
`[analyze] mode`. Default columns come from `[analyze] event` in
`src/perf/cfg.ini`; select explicit columns with `-e`. `--setup`/`--teardown`
run `FILE:SYMBOL` of the analyzed file (or an asm snippet for a snippet target)
before/after the symbol during exploration.

## What the columns mean

| Column / event                                           | Meaning and caveats                                                                                  |
| -------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `index`, `address`, `size`                               | Instruction order, address, and byte size                                                            |
| `encoding`                                               | Instruction bytes/encoding                                                                           |
| `assembly-intel`, `assembly-att`                         | Disassembly syntax; a lone assembly column gets `.intel_syntax`/`.att_syntax` header                 |
| `latency`, `throughput`                                  | uops.info **models**, in cycles (latency) / cycles per instruction (throughput); not measurements    |
| `uops`, `ports`                                          | uops.info model fields; blank when model/arch unknown                                                |
| `depth`                                                  | Branch nesting level (`0`, `1`, `2`, ...)                                                            |
| `source`, `source-debug`, `source-decompile-{c,go,rust}` | DWARF/source or decompiler pseudocode column; multiple source events can be combined                 |
| `field-name`, `field-offset`, `field-size`               | DWARF struct field touched by a memory operand (nested structs/arrays included); blank without DWARF |
| `data.*`                                                 | Concrete/synthesized input values from the same exploration as `perf benchmark`                      |
| joined events from inputs                                | Measured counter/sample weights joined by `ip`/address from `-- DATA` inputs                         |

The cost model is static: it does **not** include cache misses, branch
mispredictions, port conflicts with surrounding code, or dynamic frequency.
Label model values as models in hypotheses and reports.

Select the modeled microarchitecture with `--config.arch=<name|brand>` (for
example `SKX`, `ADL-P`, `ZEN4`, `haswell`, `alderlake`) or `native` for
the host. The first use downloads/caches uops.info XML (~140 MB) under
`PERF_UOPS_CACHE`/`$XDG_CACHE_HOME`/`~/.cache/perf-labs/uops.info`; set
`PERF_UOPS_XML` to a local path/URL or `off` to disable. Unknown architecture
or offline mode leaves model columns blank while disassembly still works.

## Source, fields, and data

```sh
# source interleaving: DWARF when available, else decompiler
perf analyze a.out:func -e index,assembly-intel,source --data.arg0=15
perf analyze a.out:func -e source-debug
perf analyze a.out:func -e source-decompile-c
perf analyze a.out:func -e source-decompile-go
perf analyze a.out:func -e source-decompile-rust

# DWARF struct fields
perf analyze a.out:global_price -e index,assembly-intel,field-name,field-offset,field-size

# filter the instruction table with pandas expressions
perf analyze a.out:func | perf view --filter 'latency > 0.5'
perf analyze a.out:func --json | perf view --filter '15 in `data.rdi`'
```

- Columns empty for every row are hidden from the **table** but remain in the
  DataFrame and `--json` output.
- `source` uses DWARF when readable and otherwise decompiles with detected
  language; `source-debug` forces DWARF and `source-decompile-c/go/rust` force
  a decompiler backend. Decompiler pseudocode is not source truth and can
  mismatch the original language (e.g. Rust pseudocode for C++).
- Repeated `-e` flags are combined; a single expression can select columns or
  evaluate e.g. `size/latency`.
- `data.*` cells can be lists; test membership on JSON/pandas output (pipe
  `--json` so list cells remain lists, or use `perf view --filter`).
- `--output FILE` writes the table or `--json` envelope to FILE instead of
  stdout (`-` means stdout).
- Explicit scalar data (`--data.rdi=1`) concretizes the exploration to the
  matching path; implicit inputs are symbolic. For entry-point targets, pass
  `--argv` / `--env` (repeatable; same as benchmark) or `--data.rdi/rsi/rdx`.
  Exploration budgets are
  `backend.explore.steps|states|branches|time_budget` (0 = unlimited) and
  `backend.explore.time_budget` is in seconds when nonzero; if exhausted, increase the relevant
  budget or constrain inputs. Symbolic exploration can be inconclusive on
  stateful/call-heavy code angr cannot follow.

## Joining measured counters

`-- DATA` accepts `perf.data` (parsed via system `perf script`; see
[`record`](../perf-record/SKILL.md)), `perf analyze --json` envelopes, and other
per-instruction frames carrying `ip`/`address` plus counters; multiple such
inputs are joined by address. Benchmark/profile envelopes are not
per-instruction frames: they contribute only the `file`/`name` identity, and
asking for a counter column from them is an unknown-column error.

```sh
# from perf record sampling (see record.md)
perf record -e cycles:u -c 100000 -o perf.data -- ./work 100 1000
perf analyze work:work -e index,address,size,assembly-intel,cycles \
  --data.arg0=1000 -- perf.data
```

Warnings report samples that could not be mapped onto the target; those
samples are left out. Joined `cycles` values are summed sample weights/periods,
not normalized cycle counts, and sampling skid applies. Use the join to locate
hot instructions, not as a per-instruction cycle model.

## llvm-mca and CFG plots

```sh
perf analyze a.out:func -e assembly-intel | llvm-mca -mcpu=alderlake -iterations=1
perf analyze a.out:func -e assembly-att | llvm-mca -mcpu=alderlake

perf analyze a.out:func -e address,size,assembly-intel | perf plot -t cfg
perf analyze a.out:func --json > analyze.json
perf view -e assembly-intel,latency -- analyze.json
perf plot -t cfg -- analyze.json
```

A lone assembly column produces a valid `llvm-mca` script. `perf plot`
requires `address`, `size`, and `assembly-intel` or `assembly-att` columns for
CFG plots. `perf view` renders saved/piped analyze output and evaluates
expressions over instruction rows.

## Proving equivalence

```sh
perf analyze a.old:func -e assembly-intel --json > old.json
perf analyze a.new:func -e assembly-intel --json > new.json
perf compare --json > proof.json -- old.json new.json
```

`perf compare` on two analyze envelopes uses symbolic proof (`perf.mca.prove`),
checking that every path has the same registers, flags, vector registers, and
memory effects (inputs can be constrained; exploration budgets apply). Reports
`equivalent`/`proven`/`status`/`reason`; truthiness/proven means equivalence on
all explored paths, while inconclusive names exhausted budgets/bounds. A proof
is semantics, not speed; benchmark the change for cost.

## Analysis workflow

1. Start from a measured dominant bound (top-down slot in [`benchmark`](../perf-benchmark/SKILL.md)
   or [`stat`](../perf-stat/SKILL.md), cache misses, branch misses, or [`record`](../perf-record/SKILL.md)
   samples) — not from a random instruction.
2. Use `perf analyze` to inspect the relevant instructions, dependency chains,
   modeled latency/throughput, branch depth, source, and DWARF fields.
3. Write a falsifiable prediction for a code change and a control metric.
4. Build the change, benchmark old vs new with identical arguments on both
   sides (default sweep; explicit pinning only in a narrowed investigation),
   and decide with `perf compare`.
5. Confirm the mechanism with counters/top-down (and/or a proof when the change
   is semantic-preserving binary rewriting).

## Pitfalls

- **Model vs measurement.** `latency`/`throughput`/`uops`/`ports` are uops.info
  models, not counter readings; static MCA lacks cache/mispredict effects.
- **Not a runtime check.** Analyze does not benchmark or validate the target
  on your inputs; its only native execution is the shared-library safe-input
  probe above, which selects a non-faulting exploration input without using the
  result or timing. It cannot validate runtime behavior, inputs that depend on
  external state, syscalls, or I/O.
- **Assembly-only vs explored flow.** Mode `auto` may skip exploration when the
  target has no branches/calls/memory; force `mode=explore` only when you accept
  the cost, and check for budget exhaustion.
- **Missing debug info.** `field-*` and source can be blank or decompiled when
  DWARF is absent; `source-debug` then shows nothing rather than guessing.
- **Wrong modeled architecture.** `config.arch` defaults to the host model; set
  it explicitly when analyzing for another microarchitecture and label it as a
  model for that target.
- **Treating joined sample weights as exact cycles.** Sample period/skid and
  unmapped samples make the join approximate.
- **Using `perf compare` proof as a speed claim.** It establishes equivalence,
  not performance.

See [`bin/README.md`](../../../bin/README.md#perf-analyze) and
[`src/README.md`](../../../src/README.md#api) for options and Python API.

## Python API

`perf.analyze(...)`. See [`src/README.md`](../../../src/README.md#api).
