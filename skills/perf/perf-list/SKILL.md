---
name: perf-list
description: "Discover events, PMUs, metrics, and tracepoints with linux-perf perf list; verify top-down/PMU support and explicit hybrid event names before using perf stat, record, top, probe, benchmark, or profile."
---

# Discovering events with `perf list`

Use `perf list` before naming an event or PMU in any measurement command:
[`stat`](../perf-stat/SKILL.md), [`record`](../perf-record/SKILL.md), [`top`](../perf-top/SKILL.md),
[`probe`](../perf-probe/SKILL.md), [`benchmark`](../perf-benchmark/SKILL.md), or
[`profile`](../perf-profile/SKILL.md). Event names, PMU exposure, and metrics are
host/perf-build-specific; never invent an event name or assume a feature exists.

## Basic use

```sh
# show available events
perf list
perf list hw                  # hardware events
perf list sw                  # software events
perf list cache               # cache events
perf list pmu                 # PMU events
perf list tracepoint          # tracepoints
perf list metric              # metrics/metric groups
perf list sdt                 # statically defined tracepoints (if present)

# filter by event glob or show descriptions/details
perf list 'topdown-*'
perf list cycles
perf list -d cycles           # extra event descriptions
perf list -v cycles           # longer descriptions
perf list --details           # event name/expression details
perf list --unit cpu_core     # limit output to one PMU

# machine-readable output (where supported)
perf list --json > events.json
```

Topic keywords and exact options vary slightly by linux-perf version; if a
category/flag is unsupported, use plain `perf list` and grep/check
`perf list -h`.

## Reading event names and PMUs

- Output entries may list aliases and explicit PMU forms, for example
  `cycles` and `cpu_core/cycles/`, or `topdown-retiring`,
  `cpu_core/topdown-retiring/`, and `cpu_atom/topdown-retiring/`.
- On hybrid CPUs, unqualified events can expand across `cpu_core` and
  `cpu_atom`; pin to a CPU of the intended PMU or name `cpu_core/...` /
  `cpu_atom/...` explicitly. Some events exist on only one core type, and
  cross-PMU groups can fail or return `<not counted>`.
- Event output includes unit/scale/description hints; `--unit` limits output
  to one PMU when supported. `perf list --json` is useful for scripts but its
  JSON schema can differ across perf versions; verify fields.
- Modifiers (`:u`, `:k`, `:h`, `:G`, `:H`, `:p`/`:pp`/`:ppp`) and raw events
  (`rXXXX`) follow perf event syntax. perf-labs aliases (`@core`, `@topdown`,
  `@ipc`, ...) are separate aliases defined in `src/perf/cfg.ini`, not output of
  `perf list`; see [`src/README.md`](../../../src/README.md#aliases).

## Verify support before relying on an event

`perf list` reports names the build knows; opening an event can still fail for
permissions, PMU availability, hybrid placement, or lack of counters.

```sh
perf list | grep -Ei 'topdown|slots'
perf stat -e slots,topdown-retiring,topdown-bad-spec,topdown-fe-bound,topdown-be-bound -- ./app
perf stat -e cycles:u -- ./app
```

- If topdown events are listed but `perf stat --topdown` fails per-thread or
  needs system-wide mode, follow the caveats in [`stat`](../perf-stat/SKILL.md); if the
  events are not exported, report the capability gap and fall back to raw
  counters — never report unknown events as zero.
- If a counter command fails with permission/PMU errors, report the failure;
  do not substitute an unmeasured event or value. See [`system`](../perf-system/SKILL.md)
  for `perf_event_paranoid`, `kptr_restrict`, RDPMC, and tuning.

## Pitfalls

- **Assuming `perf list` proves schedulability.** Names in the list can still
  fail to open/multiplex; verify with a small `perf stat` run on the target
  host and PMU.
- **Mixing core types on hybrid CPUs.** Unqualified event names may aggregate
  core and atom PMUs; check the expanded event names and pin explicitly.
- **Confusing metric names with events.** `perf list metric` shows metrics/
  groups (host/perf-build dependent; some require system-wide mode); they are
  not portable event names for perf-labs `-e`.
- **Version mismatch.** Use linux-perf matching the running kernel; otherwise
  listed event names, metrics, and `perf script` output may not match.
- **Guessing missing events.** If a feature/event is absent, say so and use
  software/raw alternatives or fix the environment; do not fabricate a name.

See [`bin/README.md`](../../../bin/README.md),
[`src/README.md`](../../../src/README.md), and
[`TUTORIAL.md`](../../../TUTORIAL.md).

## Python API

No perf-labs Python API; `perf list` is a linux-perf/CLI command.
See [`bin/README.md`](../../../bin/README.md).
