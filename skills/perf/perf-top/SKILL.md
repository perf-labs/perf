---
name: perf-top
description: "Interactive live sampling with linux-perf perf top for quick whole-process or CPU-wide hot-spot orientation: event selection, PID/CPU targeting, call graphs, symbol resolution, and when to switch to perf record or perf profile."
---

# Live sampling with `perf top`

Use `perf top` for **quick interactive orientation**: which symbols and DSOs
are consuming samples in a running process or on one or more CPUs right now.
It is a terminal UI, not a reproducible artifact. For scripts, saved
`perf.data`, symbol-level call graphs, and instruction annotations use
[`record`](../perf-record/SKILL.md) → [`report`](../perf-report/SKILL.md)/[`annotate`](../perf-annotate/SKILL.md);
for exact marker costs use [`profile`](../perf-profile/SKILL.md); for controlled target
cost use [`benchmark`](../perf-benchmark/SKILL.md).

## Basic use

Check available events/PMUs with [`list`](../perf-list/SKILL.md) (`perf list`) first.
Prefer user-space events (`:u`) when permissions are limited; kernel symbols
may be hidden by `kptr_restrict` and kernel counting needs privileges
(see [`system`](../perf-system/SKILL.md)).

```sh
# live top on a process (interactive TUI)
perf top -e cycles:u --pid 12345
perf top -e cycles:u -g -p 12345

# sample at a fixed rate and show sample counts
perf top -e cycles:u -F 999 -p 12345 -n

# one CPU, or system-wide
perf top -e cycles:u -C 0
perf top -a -e cycles:u

# sort/limit the visible columns
perf top -e cycles:u -s comm,dso,symbol
perf top -e cycles:u --percent-limit 1.0
```

| Option                    | Meaning                                                                                     |
| ------------------------- | ------------------------------------------------------------------------------------------- |
| `-e`, `--event EVENT`     | Event selector; use `perf list` for names and PMUs                                          |
| `-p`, `--pid PID`         | Profile an existing process                                                                 |
| `-t`, `--tid TID`         | Profile an existing thread                                                                  |
| `-C`, `--cpu CPU`         | Monitor listed CPUs                                                                         |
| `-a`, `--all-cpus`        | System-wide collection from all CPUs                                                        |
| `-F`, `--freq N`          | Sampling frequency in samples/second (`max` allowed); `-c` sets a fixed period instead      |
| `-c`, `--count N`         | Fixed event period to sample; do not set both `-F` and `-c` for the same purpose            |
| `-g`                      | Enable call-graph recording/display (`--call-graph` selects fp/dwarf/lbr and print options) |
| `-s`, `--sort KEYS`       | Sort by keys such as `comm,dso,symbol,pid,cpu`                                              |
| `-n`, `--show-nr-samples` | Show a column with the number of samples                                                    |
| `-d`, `--delay N`         | Refresh delay in seconds                                                                    |
| `-E`, `--entries N`       | Limit displayed entries                                                                     |
| `-K` / `-U`               | Hide kernel / user symbols                                                                  |
| `-M intel`                | Disassembler style (e.g. Intel syntax)                                                      |
| `--children`              | Accumulate child callchain overhead in the display                                          |
| `--hierarchy`             | Show entries in a hierarchy                                                                 |
| `--comms`, `--dsos`       | Restrict display to listed comms/DSOs                                                       |

## Reading and constraints

- **Samples are statistical.** `perf top` percentages are sample weights in
  the current refresh window, not exact cycles or a mechanism. High sample
  counts can alias neighboring instructions due to sampling skid; use
  `perf record` + `perf annotate` when instruction-level precision matters.
- **Unwind/symbol quality matters.** Missing symbols appear as `[unknown]`;
  preserve symbols/debug info and provide vmlinux/symfs if needed. Wrong or
  unavailable call-graph mode yields poor stacks, not accurate attribution.
- **Frequency and overhead.** Higher `-F` improves resolution but adds
  overhead and can drop samples. Check for lost-samples warnings and tune
  buffer/mmap pages if needed (see [`system`](../perf-system/SKILL.md)).
- **Scope.** `-p PID` sees only that process; `-C CPU` sees tasks scheduled
  there; `-a` is system-wide and needs permission. Keep scope, CPU/PMU, and
  event set consistent when comparing observations.
- **Hybrid PMUs.** Unqualified events can expand across `cpu_core` and
  `cpu_atom`; name the PMU explicitly or pin to a CPU of the intended PMU.
- **Top-down.** `perf top` is for hot-spot attribution, not slot percentages.
  Use `perf stat --topdown` for whole-process slot attribution
  ([`stat`](../perf-stat/SKILL.md#top-down-with-perf-stat)) or
  `perf benchmark -e 'topdown-*'` for a controlled target
  ([`benchmark`](../perf-benchmark/SKILL.md)).
- **Dynamic events.** Tracepoints created with [`probe`](../perf-probe/SKILL.md) can be
  selected by event name in `perf top` once defined, but `perf top` is an
  observation tool; verify a change with a controlled benchmark or profile
  and `perf compare`.

## Pitfalls

- **Using the TUI as evidence.** No saved artifact, changing window, and
  sample noise make `perf top` unsuitable as a measurement verdict.
- **Assuming a per-instruction count.** It reports function/symbol sample
  shares; use `perf annotate` for instruction rows.
- **Attaching without permission.** Restricted `perf_event_paranoid` or
  missing `CAP_PERFMON` can block process/system-wide sampling; do not report
  an empty or failed run as "no hot spots".
- **Wrong event.** With no `-e`, linux-perf chooses a default event that may
  vary by host/build; specify it explicitly and verify with `perf list`.

See [`bin/README.md`](../../../bin/README.md) and
[`TUTORIAL.md`](../../../TUTORIAL.md).

## Python API

No perf-labs Python API; `perf top` is a linux-perf/CLI command.
See [`bin/README.md`](../../../bin/README.md).
