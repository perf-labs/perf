---
name: perf-benchmark
description: "Measure the isolated cost of an x86-64 snippet, function, label, or region with perf benchmark, controlling mode, config axes, inputs, and backend for controlled A/B experiments."
---

# Isolated benchmarking with perf benchmark

Use `perf benchmark` when you need the cost of a **specific target** — a raw
assembly snippet, an object/binary symbol, a `PERF_LABEL` region, or an
assembly source label/region — with controlled caches, TLB, branch behavior,
inputs, alignment, and repetition. For whole-program counting use
[`stat`](../perf-stat/SKILL.md); for whole-program sampling/attribution use
[`record`](../perf-record/SKILL.md) → [`report`](../perf-report/SKILL.md)/[`annotate`](../perf-annotate/SKILL.md);
for marked points in a live application use [`profile`](../perf-profile/SKILL.md); for a
statistical verdict use [`compare`](../perf-compare/SKILL.md).

## Choose the target

A target is one `CODE` argument:

| Target                               | Example                                   |
| ------------------------------------ | ----------------------------------------- |
| raw Intel-syntax asm snippet         | `'imul eax, 42'`                          |
| assembly source symbol               | `foo.s:foo`                               |
| assembly source region               | `fizz.s:fizz_buzz..fizz_end`              |
| object/archive/binary symbol         | `work.o:work`, `lib.a:func`, `a.out:func` |
| binary label region                  | `a.out:hot_begin..hot_end`                |
| binary region with offsets           | `a.out:func..func+0x20`                   |
| address range                        | `a.out:0x401000..0x401020`                |
| shared-library symbol                | `./libwork.so:func`                       |
| program entry point (with `-- ARGS`) | `/usr/bin/tree:main -- /path/to/dir`      |

List targets before naming one:

```sh
perf benchmark a.out --list
perf benchmark a.out:foo --list        # regex filter
perf benchmark foo.s --list
```

Benchmark the code **as compiled**. Build an object or archive and target its
symbol/region: `gcc/g++ -c`, `rustc --crate-type staticlib`, `zig build-obj`.
Do not add `volatile`, a sink, `noinline`, PIE flags, or a synthetic `main`
just to make a target survive. Use `PERF_LABEL(name)` around suspect regions
(`lib/perf/perf.h` for C/C++, `lib/perf/perf.rs`, `lib/perf/perf.zig`); labels
emit no instructions and a `foo_begin..foo_end` pair is one measurable region.
A driver is only for live `perf profile`, and then it is ordinary application
code that calls the real function.

A benchmark target must be callable on its own; a program target must be
position-independent. A non-PIE executable is refused when its mapped range
cannot be placed safely; benchmark the function/region instead. Program
arguments go after `--`; `--data.rdi`, `--data.rsi`, and `--data.rdx` are
refused there because the process ABI sets them.

## Modes: latency vs throughput

| Mode         | What is measured                                                               | Row meaning                                        |
| ------------ | ------------------------------------------------------------------------------ | -------------------------------------------------- |
| `latency`    | One target call/snippet per loop trip; dependency-chain/critical-path question | One row per timed call (`operations` is 1 per row) |
| `throughput` | `backend.loop.count` copies per loop trip; iteration-throughput question       | One row per sample, the minimum of whole-loop runs |

Throughput repeats the target `backend.loop.count` times per trip and includes
that factor in `operations`. The throughput row is the minimum over
`backend.loop.runs` for deterministic workloads (the mean for unpredictable
branch runs), while latency reports every trip. Read **per-operation** values
(`cycles/operations`, `instructions/operations`, `duration_time/operations`)
and the derived `instructions/cycles` (IPC). Never compare a latency row
against a throughput row as if they answered the same question.

```sh
perf benchmark 'imul eax, 42' -m latency -e cycles,duration_time
perf benchmark 'imul eax, 42' -m throughput -e cycles,duration_time
perf benchmark a.out:func -m latency -e cycles -e 'topdown-*'
```

Comma-separated events share one measurement; repeated `-e` is a separate
measurement. Use separate `-e` groups when events cannot share counters. The
default event is configured in `[benchmark] event` (`etc/perfconfig`); pass
`cycles` explicitly for core cycles when RDPMC is available.

Process memory events are benchmark-only and need no PMU: `peak-rss` (`VmHWM`),
`rss` (`VmRSS`), `peak-vsize`, `vsize`, `rss-anon`, `rss-file`, `rss-shmem`,
`vm-data`, `vm-stack`, `vm-exe`, `vm-lib`, `vm-pte`, `vm-swap`, `vm-lck`,
`vm-pin`, and `hugepages` (all of them via `@mem`). Values are bytes of growth
over the baseline captured for the measurement; `peak-rss` resets the kernel
high-water mark before every run, so runs/config sweeps do not accumulate
earlier peaks. `perf profile` rejects memory events.

```sh
perf benchmark a.out:func -m latency -e peak-rss,rss
```

## Inputs and exploration

Without `--data`, perf-labs symbolically explores the target with angr to find
inputs for each path. Inputs are configured with `--data` (JSON string/file plus
dotted overrides):

```sh
perf benchmark a.out:func --data.rdi=15
perf benchmark a.out:func --data.rdi='[1,3,5]'
perf benchmark 'mov rax, [rdi]' --data.rdi=0x42000000000 '--data[0x42000000000]=123'
perf benchmark a.out:func --data.rdi=0x42000000000 '--data[0x42000000000:]=hello'
```

- Registers are 64-bit; `arg0`..`arg3` alias `rdi,rsi,rdx,rcx` (`arg4`/`arg5` map to
  harness-reserved `r8`/`r9` and cannot be set).
- Scalars are fixed; lists are sampled per iteration (`predictable` cycles,
  `unpredictable` randomizes). Scalar `--data.rdi=1` concretizes that register
  during symbolic exploration, so it follows only the matching path instead of
  expanding the full solution space.
- `--data[ADDR]=VALUE` writes one word and pins it across iterations, including
  inside the randomized stack and heap regions; `--data[ADDR:]=BYTES` writes a
  byte range from a string or byte list.
- Harness-owned registers (`rsp`, `rip`, `r8`–`r10`, `flags`) cannot be set.
- `--setup`/`--teardown` run once before/after the measurement loop:
  `FILE:SYMBOL` of the benchmarked file, or an asm snippet for a snippet
  benchmark. `--env KEY=VALUE` (repeatable) sets target environment variables
  next to `argv` (arguments after `--`).
- Use `--debug` to print resolved config, found solutions, synthesized data,
  full harness assembly, and per-run results to stderr.

## Pin the controlled experiment

The shipped `etc/perfconfig` sweeps several axes by default (mode, branch,
dcache, icache, dtlb, itlb, code alignment, func layout). Inspect the defaults
through `perf benchmark -h` and [`etc/README.md`](../../etc/README.md);
do not rely on a default sweep as a controlled A/B.

A canonical pinned invocation for a binary function:

```sh
PIN=(
  --backend loop
  --config.backend.loop.runs=10
  --config.backend.seed=0
  --config.branch=predictable
  --config.dcache=hot
  --config.dtlb=hot
  --config.icache=hot
  --config.itlb=hot
  --config.code.align=16
  --config.func.align=16
  --config.func.order=original
  --config.thread.affinity=0
)

perf benchmark a.old:fizz_buzz -n old -m latency -e cycles,instructions \
  --data.arg0=1000000 "${PIN[@]}" --json > old.json
perf benchmark a.new:fizz_buzz -n new -m latency -e cycles,instructions \
  --data.arg0=1000000 "${PIN[@]}" --json > new.json
perf compare -b old -e cycles/operations,instructions/operations -- old.json new.json
```

Targets that cannot observe an axis skip it; explicit data keeps cache/branch
axes. When loop-trip count affects the workload, pin
`--config.backend.iterations` too. Use the same target/mode/events/backend and
the same binary for config-sensitivity observations; for a code A/B keep `PIN`
identical and change only the binary.

### Config controls

Defaults live in `etc/perfconfig`; the accepted keys are documented in
[`etc/README.md`](../../etc/README.md) and
[`bin/README.md`](../../bin/README.md).

| Axis / key                 | Accurate meaning                                                                                                                                  |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `mode` / `-m`              | `latency`, `throughput`, or both; combines with config alternatives                                                                               |
| `backend` / `--backend`    | `loop` or `unroll` (latency-only differential; N vs 2N snippets or N calls vs N `ret` stubs); default from config                                 |
| `backend.loop.*`           | `count` copies per throughput trip, `probes`, `runs` minima, `target` calibration error                                                           |
| `backend.unroll.*`         | `count`, `probes`, `runs`, `target` for unroll differential                                                                                       |
| `backend.seed/samples`     | RNG seed and number of throughput samples (`samples` rows per side)                                                                               |
| `backend.iterations.*`     | Loop trip count: fixed integer or `{min,max}` window chosen by probes                                                                             |
| `backend.external.*`       | `lib` (model libs), `stdout`/`stderr` passthrough; keep output off when JSON owns stdout                                                          |
| `backend.explore.*`        | Symbolic exploration `steps`, `states`, `branches`, `time_budget` (`0` = unlimited; `time_budget` seconds otherwise)                              |
| `branch`                   | `predictable`, `unpredictable`, bool, or dict with prediction and per-memory/register overrides                                                   |
| `dcache`                   | `hot`/`warm`/`cool`/`cold`, `0..100`, or dict with `hit_rate`, `L1`/`L2`/`L3` and address/register overrides                                      |
| `icache`, `dtlb`, `itlb`   | `hot`/`warm`/`cool`/`cold`, `0..100`, or dict with `hit_rate` and address/register overrides                                                      |
| `code.align`               | Measured-code alignment for snippets, labels, binary functions, and binary regions (`native` or explicit power of two >= 1; `1` emits no padding) |
| `func.align`, `func.order` | Function alignment power of two >= 1 and `original`/`random` order for binaries                                                                   |
| `stack`                    | `size` (bytes), `align` (`native` or power of two >= 1)                                                                                           |
| `heap`                     | `size` (`auto` grows to fit inferred input bounds, or bytes >= 8)                                                                                 |
| `thread`                   | Placement alternatives; each entry has `affinity`, `numa`, `priority`; counters pin to PMU CPUs                                                   |

Cache/TLB semantics worth knowing before interpreting numbers:

- `dcache` spreads addresses by greedy quotas across the hierarchy:
  `hot` → L1d, `warm` → L2, `cool` → L3, `cold` → DRAM; a hit-rate/dict form
  allocates L1, then L2 of the remainder, then L3, then DRAM.
- `icache`, `dtlb`, and `itlb` only distinguish resident (`hot`) from evicted
  (any other level or rate below 100). x86-64 has no user-mode L1i flush;
  `icache` steers through the data hierarchy and translation. TLB eviction
  toggles PTEs with a ring-3 `mprotect` syscall (per trip in latency mode, once
  before the loop in throughput); ring 3 cannot execute `invlpg`. Placement is
  best-effort: replacement policy, other load, SMT, and virtualization can move
  lines, and without `cldemote` the `clflushopt` + `prefetcht2` fallback can
  leave L2/L3 latencies similar.
- `branch` steering selects a model/list entry per trip: `predictable` uses a
  stable repeating pattern, `unpredictable` uses a fresh random table each run.
- `thread.affinity` pins execution; `numa` sets memory policy; `priority` sets
  nice. On hybrid CPUs, a CPU disjoint from the requested PMU's CPUs is an
  error; top-down events may exist only on one core type.

## Observing sweeps vs testing a change

A config sweep (`--config.dcache=hot,cold`) is an **observation** of
sensitivity; it is not proof that a code change improved anything. Use
`perf view` grouped by the swept axis to see the effect, then formulate a
mechanism and measure a binary/code change with a single pinned config:

```sh
perf benchmark 'mov rax, [rdi]' -m latency -e cycles,L1-dcache-load-misses,LLC-load-misses \
  --data.rdi=0x42000000000 '--data[0x42000000000]=123' \
  --config.dcache=hot,cold --json > cache.json
perf view -e 'cycles/operations' -g 'config.dcache' --stat min,median,p99 -- cache.json
```

Use `perf analyze` for instruction-level models/source and `perf optimize` for
hotness-guided binary rewrites. Use `perf compare` on separate envelopes for
the verdict; never infer a verdict from a sweep table alone.

## Top-down attribution with `perf benchmark`

Use this section to **name the dominant bottleneck before editing code**. The
four level-1 slots — retiring, bad-spec, fe-bound, be-bound — share one
`slots` leader and are percentages of that leader. Collect all four together,
read them as a set, and confirm the suspected mechanism with raw counters and
disassembly. Do not guess a bound the PMU does not export.

```sh
# PIN is the pinned config defined above
perf benchmark work.o:work -n v1 -m throughput -e 'topdown-*' \
  --data.arg0=1000 "${PIN[@]}" --json > v1-topdown.json

perf view -e 'topdown-retiring,topdown-bad-spec,topdown-fe-bound,topdown-be-bound' \
  -g 'file,name,mode' --stat median -- v1-topdown.json
```

- `topdown-*` expands to `topdown-retiring`, `topdown-bad-spec`,
  `topdown-fe-bound`, `topdown-be-bound`, and the `slots` leader.
- `perf benchmark` reads the top-down group outside the timed loop after a
  `duration_time` run; it needs PMU support and permission for the events but
  not distinct RDPMC indices. Use `-m throughput` (or treat the columns as
  whole-target attribution, not per-trip latency). Keep top-down events in
  their own `-e` group; do not mix them with non-topdown events in the same
  group (`-e cycles -e 'topdown-*'` is two measurements).
- If the PMU does not export top-down events, the command fails with
  `unknown event`, **not** zeros. Check `perf list | grep -Ei
  'topdown|slots'` ([`list`](../perf-list/SKILL.md)); on a hybrid CPU check both
  `cpu_core/...` and `cpu_atom/...` (top-down may exist only on one core type).
  Pin a CPU of the PMU you intend to measure, or name the PMU event
  explicitly.
- If top-down is unavailable, leave top-down fields `null`/absent and fall
  back to raw counters (`cycles,instructions,branch-misses,
  L1-dcache-load-misses,LLC-load-misses,dTLB-load-misses,iTLB-load-misses`,
  etc.). Say explicitly that the bound was not measured.
- On a healthy host, the four percentages sum near 100% when all four slots
  are exported. Read the row as a whole rather than cherry-picking one slot.

### Top-down workflow

1. **Measure all four level-1 slots** on the unchanged baseline and candidate,
   on the same pinned config.
2. **Name the dominant slot** and the hypothesis it suggests.
3. **Measure the raw counters that discriminate it** (branch misses, cache/TLB
   miss rates, IPC, stall cycles, etc.).
4. **Find the instructions** with [`analyze`](../perf-analyze/SKILL.md) (or
   [`record`](../perf-record/SKILL.md) + [`report`](../perf-report/SKILL.md) for whole-program
   samples).
5. **Turn the mechanism into one controlled experiment** (one code change or
   one observation axis); predict both the cost metric and the slot that
   should move.
6. **Evaluate with [`compare`](../perf-compare/SKILL.md)** on the cost metric and check
   that the slot and raw counters moved in the predicted direction. If they
   did not, reject the hypothesis even if the noise looks favourable.

For whole-process top-down slots use `perf stat --topdown`
([`stat`](../perf-stat/SKILL.md#top-down-with-perf-stat)); for marked live points use
`perf profile -e 'topdown-*'` ([`profile`](../perf-profile/SKILL.md)). Keep scope, CPU/PMU,
and workload identical when comparing; never compare a whole-program top-down
mix to an isolated target's mix and call it a mechanism.

### Recommended config experiment order

Define the fixed axes (`PIN` above minus `branch`, `dcache`, and `dtlb`):

```sh
AXES=(
  --backend loop
  --config.backend.loop.runs=10
  --config.backend.seed=0
  --config.icache=hot
  --config.itlb=hot
  --config.code.align=16
  --config.func.align=16
  --config.func.order=original
  --config.thread.affinity=0
)
```

Vary one axis and keep the rest pinned:

```sh
# branch
perf benchmark work.o:work -m throughput -e cycles,branch-misses \
  --config.branch=predictable,unpredictable --config.dcache=hot --config.dtlb=hot \
  "${AXES[@]}"

# caches
perf benchmark work.o:work -m throughput -e cycles,L1-dcache-load-misses,LLC-load-misses \
  --config.branch=predictable --config.dcache=hot,cold --config.dtlb=hot \
  "${AXES[@]}"

# TLB
perf benchmark work.o:work -m throughput -e cycles,dTLB-load-misses \
  --config.branch=predictable --config.dcache=hot --config.dtlb=hot,cold \
  "${AXES[@]}"
```

Config sweeps are **observations**, not a speedup verdict; use a single pinned
config and `perf compare` for a code change.

### Signal and experiment tables

| Signal                                                   | Meaning / next discriminator                                    |
| -------------------------------------------------------- | --------------------------------------------------------------- |
| IPC far below machine width                              | dependency chain or port pressure; inspect latency/throughput   |
| `branch-misses` high per branch                          | unpredictable control flow; bad speculation                     |
| `L1-dcache-load-misses` >> `LLC-load-misses`             | L1 capacity/conflict, not DRAM                                  |
| `dcache=cold` >> `dcache=hot`                            | working set does not fit L1                                     |
| `dtlb=cold` gap >> `dtlb=hot` gap                        | page-walk bound; fewer/huge pages, better locality              |
| `topdown-fe-bound` high with a small `itlb` gap          | decoder/branch density/instruction footprint, not TLB           |
| `topdown-be-bound` high                                  | memory/back-end bound; split with cache/TLB/dependency evidence |
| `topdown-retiring` high with low IPC                     | issue width or a dependency chain                               |
| `topdown-retiring` near machine width / no dominant slot | stop; do not optimize noise                                     |
| `null` / unsupported slot                                | raw counters only; do not invent a bottleneck                   |

| Dominant slot                        | First observation                              | Experiment                                               | Accept when                                               |
| ------------------------------------ | ---------------------------------------------- | -------------------------------------------------------- | --------------------------------------------------------- |
| `bad-spec`                           | `branch-misses`; predictable vs unpredictable  | `--config.branch=predictable,unpredictable`              | unpredictable is significantly slower and bad-spec rises  |
| `fe-bound` with an icache gap        | `icache=hot` vs `cold`, iTLB, code size        | `--config.icache=hot,cold`                               | cold is significantly slower and fe-bound rises           |
| `fe-bound` with alignment/layout gap | code alignment, function order, hotness        | one code change (`perf optimize ... --opt layout,align`) | change clears `perf compare` and fe-bound/icache improves |
| `be-bound` with a dcache gap         | L1d misses vs LLC misses                       | `--config.dcache=hot,cold`                               | cold is significantly slower and L1d misses rise          |
| `be-bound` with a dtlb gap           | `dtlb=hot` vs `cold`, dTLB misses              | observation only; test a code change that reduces pages  | change clears `perf compare` and dTLB misses fall         |
| `be-bound` without cache/TLB gap     | per-instruction latency, IPC                   | `perf analyze`; one code change                          | change clears `perf compare` and IPC/field moves          |
| `retiring` with low IPC              | latency vs throughput, per-instruction latency | one code change; `perf analyze`                          | change clears `perf compare` and IPC rises                |
| `retiring` near machine width        | no dominant slot                               | stop; do not optimize noise                              | no experiment is justified                                |
| `null` / unsupported                 | raw counters only                              | do not guess a bottleneck                                | only a measured code change is accepted                   |

## Reading results

| Column                        | Meaning                                                                                   |
| ----------------------------- | ----------------------------------------------------------------------------------------- |
| `file`/`name`/`mode`          | Identity of the run                                                                       |
| `config.*`                    | Every non-backend config parameter that produced the row, fully resolved to scalar values |
| `data.*`                      | Scalar/explored inputs; latency rows carry the slot input                                 |
| `operations`                  | Denominator for every ratio; `1` in a latency row, loop factor in throughput              |
| `cycles`, `instructions`, ... | Measured counters; `null` means unread, not zero                                          |
| `latency`, `throughput`, ...  | Costs in `perf analyze`, not measured counters                                            |

The resolved backend and its `seed`/`samples`/`iterations` remain in the pandas
frame as `df.attrs["config"]["backend"]`. `@config` expands to the standard
benchmark parameters used by group-by defaults; use `data.*` for data columns.
Store artifacts with `--json --output FILE` (or `--json > FILE`); inspect with
`perf view` and `perf plot`, then decide with `perf compare`.

## Pitfalls

- **Mixing modes or populations.** Latency and throughput answer different
  questions; `perf compare` matches runs on `mode`, config, and `data.*`.
- **Unpinned default sweep.** The shipped config sweeps branch/cache/TLB/code/
  func axes; a table with many config columns is not a single A/B.
- **Per-call overhead vs loop cost.** Check latency vs throughput; use the
  explicit unroll differential for sub-timer snippets.
- **Percentiles from one sample.** Latency reports one row per trip; throughput
  takes minima over runs per sample, so sample count controls power.
- **Zero is a measurement; null is not.** Zero deltas are kept; negative timer
  noise is clamped; raw fallback applies only when corrected values are unread.
- **Cache state you did not choose.** Pin `dcache`/`dtlb`; remember `icache`
  cold is best-effort via the data hierarchy, not an L1i flush.
- **Attributing harness cost to the target.** Harness overhead is subtracted
  differentially; a large target prologue is still target cost.
- **Changing inputs with the code.** Keep `--data` identical; a new list/value
  changes the group identity (`data.*`).
- **Model as measurement.** `perf analyze` latency/throughput are static models.
- **Inventing a top-down bound.** Missing/unexported top-down events fail with
  `unknown event` or `null`, not zeros; report the capability gap and use raw
  counters. Read all four slots together (they sum near 100% when supported)
  rather than cherry-picking one, and use explicit PMUs/CPU on hybrid systems.
- **Mixing top-down scopes.** `perf benchmark` top-down is whole-target
  attribution outside the timed loop; do not compare it directly to a
  whole-process `perf stat` mix or call either per-trip latency.
- **Target stdout in JSON.** Keep `--config.backend.external.stdout=false` (and
  think about stderr) so the JSON on stdout stays clean; use `--output FILE` to
  write JSON to a file independently of target stdout, or redirect `>`.

See [`bin/README.md`](../../bin/README.md),
[`TUTORIAL.md`](../../TUTORIAL.md),
[`examples/README.md`](../../examples/README.md), and
[`studies/README.md`](../../studies/README.md) for worked examples.
