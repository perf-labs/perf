---
name: perf-record
description: "Capture statistical whole-program profiles with linux-perf perf record: fixed frequency or period, call graphs, PID/CPU attachment, buffers/lost samples, dynamic probe events, memory-access sampling with perf mem/c2c, perf.data integration with perf analyze/optimize, and links to report and annotate."
---

# Sampling with `perf record`

Use `perf record` to capture **statistical samples** across a whole process into
`perf.data`, then read them with [`report`](../perf-report/SKILL.md) and
[`annotate`](../perf-annotate/SKILL.md). Sampling gives attribution across startup,
libraries, syscalls, and hot symbols without code changes. For exact isolated
target cost use [`benchmark`](../perf-benchmark/SKILL.md); for marked live points use
[`profile`](../perf-profile/SKILL.md); for whole-process counters without attribution use
[`stat`](../perf-stat/SKILL.md).

## Record a workload

Pin the workload and choose the event explicitly. Verify event names/PMUs with
[`list`](../perf-list/SKILL.md) (`perf list`); prefer `:u` when permissions are limited
(see [`system`](../perf-system/SKILL.md)).

```sh
# 999 Hz cycle samples with call graph, user-space only
taskset -c 0 perf record -g -F 999 -e cycles:u -o perf.data -- ./app --work 100

# fixed-period sampling (mutually exclusive with -F)
perf record -g -c 100000 -e cycles:u -o perf.data -- ./app

# attach to a PID for 5 s, or record on CPU 0
perf record -p 12345 -g -F 999 -e cycles:u -o perf.data -- sleep 5
perf record -C 0 -g -F 999 -e cycles:u -o perf.data -- ./app

# frame-pointer-less binaries: DWARF unwind (larger/slower; use stack size)
perf record --call-graph dwarf,16384 -F 999 -e cycles:u -o perf.data -- ./app
```

- `-g` records call chains (default frame-pointer unwinding). Use
  `--call-graph dwarf` when frame pointers are omitted (compile with debug
  info); `--call-graph lbr` uses hardware LBR on supported CPUs/perf builds for
  low-overhead call stacks. Wrong/unavailable unwind mode yields poor stacks,
  not accurate attribution.
- `-F` is samples/second; `-c` is a fixed event period. Use one, not both.
  Higher rates improve resolution but add overhead and can drop samples; check
  `perf report` for lost samples. `perf_event_max_sample_rate` /
  `perf_event_mlock_kb` and buffer sizes affect recording (see
  [`system`](../perf-system/SKILL.md)).
- Record `-e cycles:u` for user-space CPU attribution; `cycles` (kernel+user)
  needs permissions. `perf record` with no `-e` uses a default event that may
  vary by host/perf; specify it explicitly.
- Compile with symbols (`-g` for DWARF/source, frame pointers, or record with
  `--call-graph dwarf` for unwinding). Missing symbols appear as `[unknown]`;
  kernel addresses may be hidden by `kptr_restrict`. Inline functions require
  DWARF to attribute to source.
- On hybrid CPUs, unqualified event names can expand across `cpu_core` and
  `cpu_atom`; name the PMU explicitly or pin to a CPU of the desired PMU.

## Dynamic events and top-down

- **Tracepoints and probes:** record tracepoints, or dynamic kprobe/uprobe
  events created with [`probe`](../perf-probe/SKILL.md). After `perf probe --add=...`,
  record the event by its probe name (`probe:<event>` for kprobes,
  `probe_<basename>:<event>` for uprobes; confirm with `perf probe --list`).
  Dynamic events are useful for off-CPU, syscall, and specific-code-path
  questions, but they do not replace cycle/miss sampling for CPU hot spots.
- **Off-CPU and scheduler:** for gaps not explained by CPU cycles, consider
  tracepoints, software events (`task-clock`, `context-switches`,
  `page-faults`), or `perf trace`/`perf sched` when included in your perf
  build. Host/build support and permissions vary; verify availability.
- **Top-down:** recording `slots` plus the four `topdown-*` events captures
  raw sample periods for those events, not the normalized four-slot
  percentages; on some PMUs/perf builds top-down recording is rejected in
  per-thread mode and requires system-wide `-a`. For slot attribution use
  `perf stat --topdown` on the whole process
  ([`stat`](../perf-stat/SKILL.md#top-down-with-perf-stat)) or
  `perf benchmark -e 'topdown-*'` on an isolated target
  ([`benchmark`](../perf-benchmark/SKILL.md)); for marked live points use
  `perf profile -e 'topdown-*'` ([`profile`](../perf-profile/SKILL.md)).

## Memory access sampling: `perf mem` and `perf c2c`

Use `perf mem` when you need **sampled memory operations** — load/store
addresses, symbols, and latency-like fields — rather than aggregate cache miss
counts. For cache/TLB hit-rate counters use [`stat`](../perf-stat/SKILL.md) or controlled
target experiments in [`benchmark`](../perf-benchmark/SKILL.md); for dynamic tracepoint
events see [`probe`](../perf-probe/SKILL.md).

```sh
perf mem record -o mem.data -- ./app
perf mem report --stdio -i mem.data

# loads only (default: loads and stores)
perf mem record -t load -o mem.data -- ./app
perf mem report --stdio -i mem.data

# pin the workload and keep the command/artifact
taskset -c 0 perf mem record -o mem.data -- ./app --work 100
```

`perf mem record` runs a command and gathers memory-operation data; it passes
through `perf record` options (for example `-g`, `-F`, `-C`). `perf mem report`
displays the result with the memory-access view and accepts report formatting
options such as `--stdio` and `-i`.

- **Hardware support required.** `perf mem` relies on hardware memory sampling
  (Intel PEBS/IBS/HITM or an equivalent PMU feature) and perf build support.
  It can fail or return nothing in VMs/containers or on CPUs without the
  required PMU features. Verify support before interpreting empty output; do
  not report "no memory problem" from a failed/unsupported capture.
- **Latency is not pure load latency.** On Intel, the reported memory latency
  is use-latency, which includes pipeline queueing delays in addition to the
  memory-subsystem latency. Compare like fields/modes, not a mix of timestamps
  and latencies.
- **Sample weights, not exact counts.** As with all sampling, rows are sampled
  accesses; skid, sampling period, and lost samples apply. Use the symbol/
  address attribution to locate candidates, not as a precise per-load cycle
  measurement.
- **Permissions and symbols.** Recording needs PMU/perf permission (see
  [`system`](../perf-system/SKILL.md)); missing symbols produce `[unknown]` rows. Keep
  the binary/build with symbols/debug info, and keep CPU/PMU scope explicit on
  hybrid systems.
- **Load/store filter.** Default records loads and stores; `-t load` or
  `-t store` changes the population. Keep the filter identical across compared
  runs.

### False sharing and `perf c2c`

`perf c2c` extends memory sampling with cacheline/HITM analysis to find
cacheline false sharing and cross-core cache transfers. It depends on hardware
memory-sampling/HITM support and perf build support; it may be unavailable in
VMs/containers.

```sh
perf c2c record -g -o c2c.data -- ./app
perf c2c report --stdio -i c2c.data
```

If `perf c2c` is unsupported or empty, report the capability gap; verify false
sharing with an explicit benchmark/config experiment or a targeted code change
rather than fabricating a HITM result.

- `perf mem`/`perf c2c` answer **which accesses/addresses** were sampled and
  where they occurred; they do not by themselves show that a code change is
  faster. Treat memory samples as observations, not a verdict; use repeated
  controlled runs and [`compare`](../perf-compare/SKILL.md).
- `perf stat` counters (`L1-dcache-load-misses`, `LLC-load-misses`,
  `dTLB-load-misses`, ...) quantify miss rates for the whole process
  ([`stat`](../perf-stat/SKILL.md)); `perf benchmark` with a controlled
  `dcache`/`dtlb` sweep (or a pin only when explicitly requested) and
  cache/TLB events isolates a target ([`benchmark`](../perf-benchmark/SKILL.md)).
- For instruction-level candidates, join a `perf.data` capture with
  `perf analyze` ([`analyze`](../perf-analyze/SKILL.md)) and use `perf optimize` only when
  measured hotness justifies a rewrite ([`optimize`](../perf-optimize/SKILL.md)).

## Read and export `perf.data`

Use [`report`](../perf-report/SKILL.md) for symbol/call-graph attribution,
[`annotate`](../perf-annotate/SKILL.md) for instruction/source rows, the `perf mem`/
`perf c2c` workflow above for memory accesses, or export raw samples:

```sh
perf script -i perf.data -F comm,pid,tid,time,period,event,ip,sym,dso > samples.txt
perf diff perf.old.data perf.new.data   # exploratory sample-weight delta only
```

`perf script -F ...` exports one sample per line with the chosen field list;
fields include `comm,pid,tid,time,cpu,period,event,ip,sym,dso,addr,...`.
perf-labs `perf.data.samples/parse/metrics/query` uses `perf script` under the
hood for the default field set. `perf diff` is a quick orientation tool and
**does not** replace controlled repeated runs and [`compare`](../perf-compare/SKILL.md).

## Feed `perf.data` into perf-labs

### Join samples onto disassembly: `perf analyze -- perf.data`

```sh
perf record -e cycles:u -c 100000 -o perf.data -- ./work 100 1000
perf analyze work:work -e index,address,size,assembly-intel,cycles \
  --data.arg0=1000 -- perf.data
```

- `perf analyze` maps samples to the target instructions by address and joins
  their summed sample `period` values. Samples that cannot map to the target
  are left out with a warning; the joined `cycles` column is joined sample
  weight, not a normalized cycle count. Use it to find candidate instructions,
  then form a hypothesis and test with `perf benchmark` + `perf compare`.
- The same join accepts benchmark/profile/analyze JSON envelopes and result
  tables; see [`analyze`](../perf-analyze/SKILL.md) and
  [`bin/README.md`](../../../bin/README.md#perf-analyze).

### Hotness-guided rewrites: `perf optimize -- perf.data`

```sh
perf optimize ./app --list -- perf.data
perf optimize ./app --dry-run -- perf.data
perf optimize ./app -o ./app.opt --opt peephole,branch,layout,align -- perf.data
```

`perf optimize` accepts `benchmark`/`profile`/`analyze` JSON, a directory of
results, or `perf.data` (parsed via `perf script`). Hotness comes from the
provided data, so capture data for the binary you are optimizing. See
[`optimize`](../perf-optimize/SKILL.md).

`perf.data` parsing inside perf-labs shells out to system `perf script` (found
on `PATH`, then `/usr/bin/perf`, `/usr/sbin/perf`); install a compatible
linux-perf for those workflows. If system `perf` is missing, use JSON/DataFrame
inputs and call `perf-<command>` directly.

## Pitfalls

- **Sampling is not a verdict.** A sample profile tells you where to look; it
  does not show that a code change is faster. Form a mechanism, predict a
  metric, change one variable, and verify with `perf compare`.
- **Wrong unwind mode.** Bad call graphs misattribute inclusive costs; check
  stacks in `perf report` and rebuild with frame pointers/DWARF if needed.
- **Lost samples and buffer overflow.** High `-F`, small buffers, or locked
  memory limits lose samples; inspect report warnings and adjust.
- **Scope consistency.** Keep CPU affinity, event set, sampling mode, workload
  arguments, system tuning, and PMU/core type identical between baseline and
  candidate.
- **Assuming RDPMC.** `perf record`/`perf stat` do not need perf-labs RDPMC,
  but timed perf-labs benchmark/profile hardware events do.
- **`perf.data` from a different binary/build.** Joined counters and hotness
  are keyed by addresses/symbols; recollection is required when the binary
  changes.

See [`bin/README.md`](../../../bin/README.md#linux-perf-interop),
[`src/README.md`](../../../src/README.md), and
[`TUTORIAL.md`](../../../TUTORIAL.md).

## Python API

No perf-labs Python API; `perf record` is a linux-perf/CLI command.
See [`bin/README.md`](../../../bin/README.md).
