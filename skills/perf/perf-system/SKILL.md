---
name: perf-system
description: "Characterize, stabilize, and validate an x86-64 Linux system for performance measurement with perf-labs/perf and linux-perf. Use for CPU topology, permissions/rdpmc checks, system tuning/rollback, known-answer tests, and ensuring baseline/candidate share the same system state."
---

# System control and validation

## Preflight

Run once per host/session, before measuring. Record the artifacts.

```sh
uname -r                                      # Linux 6.x expected; x86-64 + glibc
perf system info --json > env.json              # topology, current CPU frequency, caches
perf system status                            # read-only: values tune would set
perf system status --profile=latency          # a specific profile
perf system status --json > current.json        # capture current values for rollback
perf system tune --dry-run                    # plan; writes nothing, no sudo
perf system tune --dry-run --profile=latency
perf system tune --user --dry-run             # user-available settings only
perf system tune --profile=latency            # apply (may re-exec through sudo)
perf system tune --profile=current.json       # restore captured profile
perf system test --cpu 0 --json > selftest.json   # measured vs documented/model values
```

`perf system tune` writes system state. Always save the current state first with
`perf system status --json --output current.json` (or `--json > current.json`)
and restore with `perf system tune --profile=current.json` after the session.
Use one tuning profile for the entire baseline/candidate experiment;
never change governor, frequency, turbo, SMT, THP, ASLR, affinity, NUMA policy,
or kernel between baseline and candidate.

`perf system status --json` with no `--profile`/override writes the current
values as a restorable JSON profile. With `--profile=NAME` or
`--profile.KEY=VALUE`, it writes that resolved profile instead. JSON profile
files merge over stock settings; `--profile.KEY=VALUE` overrides one leaf.

## PMU, RDPMC, and permissions

```sh
cat /proc/sys/kernel/perf_event_paranoid
cat /proc/sys/kernel/perf_event_mlock_kb
cat /proc/sys/kernel/kptr_restrict
for f in /sys/devices/{cpu,cpu_core,cpu_atom}/rdpmc; do
  [ -e "$f" ] && printf '%s: %s\n' "$f" "$(cat "$f")"
done
```

| Check                 | Meaning                                                                                                                              |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `duration_time`       | In-process `rdtsc`; needs no PMU, `perf_event_open`, `rdpmc`, or root. It is elapsed wall time (ns).                                 |
| hardware events       | Need a working PMU, `perf_event_open`, and PMU support for the event; user-space events need `:u`/privileges                         |
| user-space RDPMC      | Required for timed hardware events in `perf benchmark` and events in `perf profile`; `perf system tune` sets it                      |
| `rdpmc` sysfs         | `0` disables user-space RDPMC; `2` enables it (`1` is restricted). `perf system tune --profile=performance` writes `2` when exposed. |
| `topdown-*`           | Needs a PMU exporting the top-down events (and a supported CPU/perf build); otherwise `unknown event`, not zeros                     |
| `perf_event_paranoid` | Kernel/perf policy gates event access; loosening it requires root/`CAP_PERFMON`; `perf system tune` lowers it                        |
| `kptr_restrict`       | Hides kernel symbols/addresses when set; affects kernel symbol attribution, not user-space counters                                  |
| `perf_event_mlock_kb` | Limits locked perf buffers; raise it (or use root) if `perf record` reports ENOMEM/mmap failures                                     |

`perf benchmark` obtains `topdown-*` as one grouped read outside the timed loop
after a `duration_time` run, so it does not need a distinct RDPMC index for
those counters, but it still needs PMU support and permission. Timed counter
events in `benchmark` and all non-`duration_time` events in `profile` need
distinct scheduled RDPMC indices; too many simultaneous events (typically more
than 6–7, fewer with target baselines) raise an error.

The `perf system test` known-answer checks measure the host against documented
or modelled values in areas including clock, decode width, ROB/BTB/TLB, cache
sizes/load/bandwidth, branch accuracy/penalty, and ALU/FP instruction models.
It requires working hardware counters (including `cycles`) and a uops.info model
for the host architecture; missing counters/models or failed checks produce
`attrs["ok"] == False` and a non-zero exit status. A failing self-test is an
environment problem, not a target hypothesis: fix it (permissions, PMU
passthrough, BIOS/VM, tuning) and re-run.

## Profiles

`perf system tune` supports named profiles and JSON profiles:

| Profile       | Character / use                                                                 |
| ------------- | ------------------------------------------------------------------------------- |
| `performance` | Default: performance governor, max frequency, RDPMC on, low-noise perf settings |
| `latency`     | Low jitter: turbo/SMT off, isolation/watchdogs/THP/NUMA off, IRQ affinity       |
| `throughput`  | Sustained: turbo/SMT on, THP always, lower swappiness                           |
| `powersave`   | Low power: powersave governor, power EPP, min frequency, no turbo               |

Read the actual resolved settings with `perf system status --profile=PROFILE`;
missing controls report `unavailable`, `unsupported`, `denied`, or `failed`
rather than silently succeeding. Kernel boot arguments (`isolcpus`,
`rcu_nocbs`, `nohz_full`), power source, and other read-only checks are
reported for visibility and cannot be changed by `tune`.

`sudo` is used only by `perf system tune` (unless already root). `--dry-run` and
`--user` never escalate; `--user` shows/applies only settings available without
sudo. Python `perf.system.tune()` never escalates.

## Linux-perf system checks

```sh
command -v perf && perf --version
perf list | grep -E 'cycles|instructions|topdown|slots' | head
```

- Keep the linux-perf tool version compatible with the running kernel; event
  names, top-down metrics, and PMU exposure are host-specific.
- On hybrid CPUs, inspect/select the PMU explicitly (`cpu_core/...` vs
  `cpu_atom/...`). A CPU affinity chosen for a PMU must be disjoint from other
  PMUs' CPUs or counts can be `<not counted>` or fail.
- For `perf.data` parsing inside perf-labs commands, system `perf` with the
  `script` subcommand must be on `PATH` (or at `/usr/bin/perf` or
  `/usr/sbin/perf`). Without it, use perf-labs JSON/DataFrame inputs and call
  `perf-<command>` directly.
- The `perf` wrapper dispatches perf-labs subcommands to `perf-<command>` and
  leaves linux-perf subcommands (`stat`, `record`, `report`, `annotate`,
  `script`, `mem`, `c2c`, `diff`, `list`, `top`, …) to linux-perf.

## Runtime requirements and limits

| Requirement                                      | Needed for                                                                               |
| ------------------------------------------------ | ---------------------------------------------------------------------------------------- |
| x86-64 Linux, glibc, `/proc`, `/sys`             | all commands                                                                             |
| Python 3.12+ and package deps                    | all commands                                                                             |
| RWX anonymous `mmap` and `fork`                  | `benchmark`, `profile`, `system test`                                                    |
| `ptrace` on a child                              | `profile` (startup-only; container/Yama policies can block it)                           |
| C/C++ compiler driver (`$CXX`/`$CC`/`g++`/`gcc`) | `.o`/`.a` targets (perf-labs links a temporary driver)                                   |
| Hardware PMU + `perf_event_open`                 | hardware events, top-down, `system test`                                                 |
| User-space RDPMC index                           | timed benchmark counters, profile events                                                 |
| uops.info XML (network or cache)                 | `analyze` cost columns and `system test` comparisons; `PERF_UOPS_XML=off` disables fetch |
| Writable temp directory                          | profile ring file and `.o`/`.a` linking                                                  |
| `sudo`/root                                      | `perf system tune` writes; `perf_event_paranoid`/RDPMC/kernel counting changes           |

`perf.data` inputs require system `perf script`; analyze models support Intel
Nehalem–Arrow Lake/Emerald Rapids and AMD Zen–Zen 5, selected with
`config.arch=<name or brand>` or `native`. A missing PMU or model leaves
model columns blank or fails the self-test; it never produces fabricated
numbers.

## Session hygiene

- Capture `perf system info --json --output env.json`,
  `perf system status --json --output current.json`, and
  `perf system test --cpu 0 --json --output selftest.json` in the experiment
  directory.
- Freeze and record one tuning profile for the whole experiment. Keep affinity,
  NUMA policy, and nice priority identical across baseline and candidate.
- Restore the saved profile after tuning, clean up scratch binaries/data, and
  record any host condition that could not be controlled (VM, container,
  shared machine, external load).

## Python API

`perf.system.info(...)`, `perf.system.status(...)`, `perf.system.tune(...)`,
`perf.system.test(...)`. See [`src/README.md`](../../../src/README.md#api).
