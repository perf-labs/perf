---
name: perf-profile
description: "Trace marked labels, functions, hex addresses, and begin..end regions in a live x86-64 process with perf profile (startup-only ptrace + rdpmc/rdtsc detours) without recompilation."
---

# Live marker and function profiling

Use `perf profile` when you want exact repeated timing/counter deltas at
**known points** in a live application — `PERF_LABEL` regions, function
entry/exit, hex addresses, or `begin..end` regions — without a harness and
without recompiling. For whole-program hot spots that you have not marked, use
linux-perf sampling ([`record`](../perf-record/SKILL.md) → [`report`](../perf-report/SKILL.md) /
[`annotate`](../perf-annotate/SKILL.md)); for whole-program counters use [`stat`](../perf-stat/SKILL.md);
for isolated target cost use [`benchmark`](../perf-benchmark/SKILL.md).

## How it works

- Starts the command under `ptrace`, patches tracked addresses at startup with
  `rdpmc`/`rdtsc` detours, then detaches; the child runs at full speed with no
  syscall per hit.
- Samples are written to a shared ring buffer. Hits record `tid`; pair hits
  produce `end - begin - calibrated_overhead` deltas (floored at zero).
- Region targets (`begin..end`) use an explicit pair; function targets patch
  entry and install an exit trampoline using a per-thread shadow stack; labels
  ending `_begin`/`_end` are paired by prefix; plain labels/addresses pair
  consecutive hits per `tid`.
- `duration_time` uses `rdtsc` and is scaled to ns; hardware events such as
  `cycles` use `rdpmc` and need user-space RDPMC available.

## Commands

```sh
# discover symbols/labels usable in the executable
perf profile --list -- ./app
perf profile --list -f work -- ./app          # regex filter

# track a function (entry + exit) and/or regions/labels
perf profile -f work -e cycles -- ./app 100 1000
perf profile -f work_begin..work_end -e cycles,branch-misses \
  --json --output profile.json -- ./app 100 1000
perf profile -f work -f work_begin..work_end -e cycles \
  --json --output multi.json -- ./app
perf profile -f main -e 'topdown-*' -- ./app
perf profile -f 0x401160 -e cycles --json --output addr.json -- ./app
perf profile -f work -e cycles --buffer-size 262144 -- ./app
```

| Option            | Meaning                                                                                                 |
| ----------------- | ------------------------------------------------------------------------------------------------------- |
| `-f`, `--filter`  | track symbol/label/hex/region; repeatable; default from `[profile] filter` in `src/perf/cfg.ini`          |
| `-e`, `--event`   | comma-separated events (default from `[profile] event`; `duration_time` via `rdtsc`; others need RDPMC) |
| `--buffer-size N` | ring slots, rounded up to a power of two; default from `[profile] buffer-size`                          |
| `--list`          | list executable symbols/labels (`-f` filters by regex); requires `-- ./exe`                             |
| `--json`          | write JSON envelope to stdout                                                                           |
| `--output FILE`   | write output to FILE instead of stdout (`-` means stdout); keeps target stdout separate                 |
| `-q`, `--quiet`   | hide terminal progress bar on stderr                                                                    |

Output rows are paired deltas per point/thread; group with `perf view` by
`name`, `mode`, `tid`, etc.:

```sh
perf view -e 'cycles/operations' -g 'name,mode' \
  --stat min,median,p90,p99 -- profile.json
perf view -e 'cycles/operations' -g 'name,tid' \
  --stat median -- profile.json
```

`perf profile` accepts `topdown-*` and adds the `slots` leader automatically.
Unlike `perf benchmark` (which reads top-down as one group outside the timed
loop), profiled top-down counters use distinct RDPMC indices and need a PMU
that exports them; on hybrid CPUs name the PMU event explicitly or pin to a
CPU of the intended PMU. The per-point columns are event deltas at tracked
points, not normalized level-1 slot percentages; use [`stat`](../perf-stat/SKILL.md) or
[`benchmark`](../perf-benchmark/SKILL.md#top-down-attribution-with-perf-benchmark) for
normalized slot attribution.

For live multi-threaded programs, hits carry `tid`; grouping by `tid` shows
per-thread behavior and is preferable to collapsing threads.

## Target rules and limits

- `-- ./COMMAND [ARGS...]` must be an executable; **shared libraries are
  rejected**. Profile an executable that calls the code.
- Patch points must lie in an executable segment of the **main executable**,
  on an instruction boundary, and cover at least 5 bytes of complete
  instructions (a region point must fit before the region end). Overlapping
  points are rejected; non-code or mid-instruction addresses are rejected.
- Stripped binaries lose labels/function entry pins; preserve symbols and
  `.perf.label` when the target is marked. `PERF_LABEL(name)` emits zero
  instructions; `begin..end` endpoints accept `+OFFSET`/`-OFFSET`.
- The filtered set is validated before fork; if no track points remain,
  `perf profile` exits with an error naming the filter. Pass `-f` for ordinary
  binaries that do not have the default `main` or marked labels.
- The ring buffer keeps the most recent capacity hits; long-running or
  high-frequency targets can overflow it. Increase `--buffer-size` and record
  the command line and workload with the artifact.
- `perf profile` is not a sampling profiler: only tracked points are measured.
  It cannot attribute unmarked code, inlined library internals, or kernel time.
  Use linux-perf [`record`](../perf-record/SKILL.md) / [`report`](../perf-report/SKILL.md) /
  [`annotate`](../perf-annotate/SKILL.md) for broad attribution, then add labels/regions or
  an isolated benchmark for the specific hot target.
- Do not add `noinline`/`volatile`/synthetic drivers just to profile; use real
  application code and `PERF_LABEL` markers around suspect regions.

## Relating live profile to isolated benchmark

Profile shows cost in the real process (real inputs, allocator, threads,
cache state); `perf benchmark` shows controlled isolated cost. Use both when
their numbers disagree:

```sh
perf profile -f work -e cycles --json --output live.json -- ./app 100 1000
perf benchmark work.o:work -m throughput -e cycles --data.arg0=1000 --json > iso.json
perf view -e 'cycles/operations' --stat min,median -- live.json iso.json
```

`perf profile` results are live observations; for a statistically tested A/B,
measure the changed code with `perf benchmark` + `perf compare` (or compare
whole-program runs with linux-perf [`stat`](../perf-stat/SKILL.md) / [`record`](../perf-record/SKILL.md)
plus enough repetitions and `perf compare` where the data supports it). See
[`bin/README.md`](../../../bin/README.md#perf-profile) and
[`lib/README.md`](../../../lib/README.md).

## Python API

`perf.profile(...)`. See [`src/README.md`](../../../src/README.md#api).
