---
name: perf-stat
description: "Whole-process counting with linux-perf perf stat: pinned repetitions, grouped events, per-core/per-thread and CSV output, software events, event availability checks, and top-down level-1 slot attribution."
---

# Whole-process counting with `perf stat`

Use `perf stat` for **whole-process counters and rates**: cycles, instructions,
cache/TLB misses, branch misses, syscalls, and software events. It counts
startup, I/O, the allocator, libraries, and kernel time as included by the
event scope, so it answers a different question from isolated target cost. Use
[`benchmark`](../perf-benchmark/SKILL.md) for controlled target cost, [`record`](../perf-record/SKILL.md)
+ [`report`](../perf-report/SKILL.md)/[`annotate`](../perf-annotate/SKILL.md) for attribution, and
[`compare`](../perf-compare/SKILL.md) for a statistical verdict.

## Count a workload

Verify event names and PMU support first with [`list`](../perf-list/SKILL.md) (`perf list`).
Pin the workload and measure repeatedly. Prefer user-space events (`:u`) when
permissions are limited; kernel counts need privileges/`perf_event_paranoid`
policy (see [`system`](../perf-system/SKILL.md)).

```sh
taskset -c 0 perf stat -r 5 \
  -e cycles:u,instructions:u,branch-misses:u,cache-misses:u,cache-references:u \
  -- ./app --work 100

# grouped events are scheduled together when possible
taskset -c 0 perf stat -r 5 -e '{cycles:u,instructions:u,branch-misses:u}' \
  -- ./app

# software/system view when CPU counters are unavailable or off-CPU work matters
perf stat -e task-clock,context-switches,cpu-migrations,page-faults -- ./app

# per-core/per-thread need system-wide (-a) or live -p/-t targets
perf stat -a --per-core -e cycles,instructions -- sleep 1
perf stat -a --per-thread -e cycles,instructions -- sleep 1
perf stat -x, -e cycles,instructions -- ./app
```

- Use `--` before the command. `taskset -c 0` pins the process; do not compare
  runs on different CPUs, frequency states, or SMT siblings.
- `-r N` runs the workload N times and reports averages/variance; `--table`
  shows per-run details. Counting includes startup, I/O, allocator, and
  library code — it is the whole-program question, not an isolated function.
- Group syntax `'{a,b,c}'` makes the kernel try to schedule events together.
  If there are not enough counters, perf may multiplex; the report shows
  `[x.xx%]` enabled/running percentages. Do not interpret scaled/multiplexed
  counts as exact.
- Use `-I 1000` (ms) for interval samples and `--interval-count`, `--summary`
  as needed. Avoid noisy background load; run enough repetitions.
- `perf stat` ratios (IPC, miss rates) should be computed from events measured
  on the same run/time window; raw counts from runs of different duration are
  not comparable.
- Use explicit PMU names on hybrid CPUs when unqualified names expand across
  `cpu_core` and `cpu_atom`; see [`list`](../perf-list/SKILL.md).
- For off-CPU/syscall-heavy programs, software events and tracepoints (including
  dynamic events from [`probe`](../perf-probe/SKILL.md)) may explain the gap left by CPU
  cycle counts.

## Top-down with `perf stat`

Top-down names the dominant microarchitectural bottleneck before a line edit.
The four level-1 slots (`retiring`, `bad-spec`, `fe-bound`, `be-bound`) share
one `slots` leader and are percentages of that leader. Collect all four
together and read them as a set. Check what this system/perf build exports:

```sh
perf list | grep -Ei 'topdown|slots'
perf stat --topdown -- ./app          # supported on some x86 hosts/builds
perf stat --topdown -a -- sleep 1     # system-wide mode if required by the PMU/build
perf stat -e 'slots,topdown-retiring,topdown-bad-spec,topdown-fe-bound,topdown-be-bound' \
  -- ./app
```

`perf stat --topdown` may default to one PMU on a hybrid host; explicit
`cpu_core/...` or `cpu_atom/...` events and CPU pinning avoid mixing core
types. On some builds/PMUs `--topdown` requires system-wide mode (`-a`) or
fails/produces no slots per-thread; the explicit `slots,topdown-...` event
group works where the PMU supports it. Metric groups (`perf stat -M TopdownL1`)
are host/perf-build dependent and may require system-wide mode (`-a`) or fail
per-thread (`Invalid event ... enable system wide`). Do not assume a metric
group exists; check `perf list` / `perf stat -h`.

- If the PMU does not export top-down events, the command fails with
  `unknown event`, **not** zeros. Leave top-down fields `null`/absent and fall
  back to raw counters (`cycles,instructions,branch-misses,
  L1-dcache-load-misses,LLC-load-misses,dTLB-load-misses,iTLB-load-misses`,
  etc.). Say explicitly that the bound was not measured.
- On a healthy host with all four slots exported, the percentages sum near
  100%. Read the row as a whole rather than cherry-picking one slot.
- `perf stat` top-down percentages describe the process/CPU scope and time
  window of that command. Keep scope, CPU/PMU, and workload identical when
  comparing; do not compare a whole-program top-down mix to an isolated
  target's mix and call it a mechanism.
- Measure the unchanged baseline and candidate, name the dominant slot, then
  confirm the suspected mechanism with raw counters and disassembly. Use the
  controlled experiment workflow and signal/experiment tables in
  [`benchmark`](../perf-benchmark/SKILL.md#top-down-attribution-with-perf-benchmark) for
  isolated targets, and `perf analyze` for instructions.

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

For controlled target-level top-down use `perf benchmark -e 'topdown-*'`
(see [`benchmark`](../perf-benchmark/SKILL.md)); for marked live points use
`perf profile -e 'topdown-*'` (see [`profile`](../perf-profile/SKILL.md)).

## Pitfalls

- **Permission failures are not zeros.** With a restrictive
  `perf_event_paranoid`, user-space `:u` events may work while system-wide and
  kernel counting fail. Report the failure; do not substitute a guess.
- **Multiplexed counts are scaled estimates.** Check the enabled/running
  percentages and avoid claiming exact counts when counters multiplex.
- **Mismatched windows.** Compare rates computed from events in the same run,
  not raw counts from runs of different duration.
- **Hybrid PMUs.** Unqualified event names can expand across `cpu_core` and
  `cpu_atom`; some events may be `<not counted>` or exist on only one type.
  Pin to a CPU of the desired PMU or name the PMU event explicitly.
- **Version mismatch.** Use linux-perf matching the running kernel; event
  names and PMU exposure are host-specific.
- **Sampling is not a verdict.** A stat run tells you where to look; use
  enough repetitions and [`compare`](../perf-compare/SKILL.md) semantics before accepting
  a change.

See [`bin/README.md`](../../../bin/README.md), [`src/README.md`](../../../src/README.md),
and [`TUTORIAL.md`](../../../TUTORIAL.md).

## Python API

No perf-labs Python API; `perf stat` is a linux-perf/CLI command.
See [`bin/README.md`](../../../bin/README.md).
