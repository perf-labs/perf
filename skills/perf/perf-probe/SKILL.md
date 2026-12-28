---
name: perf-probe
description: "Define dynamic kprobe/uprobe tracepoint events with linux-perf perf probe (add, list, delete, line/vars/funcs), record or count them with perf stat/record/top, and account for debuginfo and privilege requirements."
---

# Dynamic tracepoints with `perf probe`

Use `perf probe` to define **dynamic tracepoint events** at kernel or user-space
functions, lines, offsets, and return points without recompiling the target.
Probe events can be counted with [`stat`](../perf-stat/SKILL.md), sampled with
[`record`](../perf-record/SKILL.md)/[`top`](../perf-top/SKILL.md), and reported with
[`report`](../perf-report/SKILL.md)/[`annotate`](../perf-annotate/SKILL.md). They answer targeted
event-frequency/off-CPU questions and complement cycle/miss sampling — they are
not a replacement for CPU hot-spot attribution.

## Define and inspect probes

```sh
# discover probe points and variables
perf probe --funcs
perf probe --funcs 'do_sys*'
perf probe -x ./app --funcs
perf probe --line 'do_sys_open'
perf probe -x ./app --line 'work'
perf probe --vars 'do_sys_open'
perf probe --vars 'do_sys_open' --externs

# add probes: kernel function, source line, return probe, user-space function
perf probe --add='do_sys_open'
perf probe --add='schedule:12 cpu'               # line/local var needs target debuginfo
perf probe --add='do_sys_open%return'
perf probe -x ./app --add='work'
perf probe -x ./app --add='work%return'
perf probe -x ./app --add='work count=%ax:s32'   # register argument/type expression

# inspect/delete defined events
perf probe --list
perf probe --list='work*'
perf probe --del='probe:do_sys_open'
perf probe -x ./app --del='probe_app:work'
```

- Kernel probes use group `probe` by default (event name `probe:NAME`); user
  probes use `probe_<basename>` (confirm the exact event with
  `perf probe --list`). `--add=GROUP:EVENT=FUNC` names the group/event
  explicitly.
- Probe syntax supports function entry, `+OFFSET`, source line `:RLN`/`:ALN`,
  `%return`, lazy patterns (`FUNC;PATTERN`), local variables/members/registers
  (`[NAME=]LOCALVAR|$retval|%REG|@SYMBOL[:TYPE]`), `string`, signed/unsigned
  and hex integer casts, and SDT events.
- `--funcs`, `--line`, and `--vars` help you avoid inventing function/variable
  names. `--dry-run` shows what would be added; `--definition` prints the
  trace-event definition without installing it; `--cache` stores probe
  definitions for reuse.
- Variables, struct members, and source lines need debug info for the target
  (DWARF for user binaries; vmlinux/debuginfo for kernel with `-k`/`-m`/`-s`).
  Symbol/offset probes need less (or no) debug info.

## Measure probe events

```sh
# count probe hits for a whole process
perf stat -e probe:do_sys_open -- ./app

# record samples for a probe event with callchains
perf record -g -e probe_app:work -o perf.data -- ./app
perf report -i perf.data --stdio

# watch a probe live
perf top -e probe:do_sys_open --pid 12345
```

- Probe hits are event occurrences; they count/sample how often the point is
  reached. They do not measure cycles/instructions at that point unless paired
  with appropriate counter events and scope. For exact region cost use
  [`benchmark`](../perf-benchmark/SKILL.md) or [`profile`](../perf-profile/SKILL.md).
- Use probe arguments/types to enrich sampled records, but remember arguments
  are captured at probe time and may be truncated/cast per the declared type;
  sample periods/skid still apply.
- Keep probe definitions identical across baseline/candidate measurements, and
  remove them after the experiment (`perf probe --del=...`) so later runs do
  not inherit hidden probe events or overhead.

## Permissions and limits

- `perf probe --add/--del/--list` depend on ftrace/tracefs and kallsyms;
  adding/deleting/listing probes generally needs root or `CAP_PERFMON`/
  `CAP_SYS_ADMIN`, and tracefs access. User-space probes do not need kallsyms
  but still need tracefs/permissions.
- `kptr_restrict=2` can prevent probe resolution from kallsyms; readable
  debuginfo files are required for line/variable probes. Missing debug info
  usually gives "not found"/no probe points rather than a silent fallback.
- Probe event names can collide with existing events; `--force` overwrites
  existing names, so prefer unique names and check `perf probe --list`.

## Pitfalls

- **Confusing probe frequency with cost.** A frequently hit probe is not
  necessarily expensive; it may be cheap or off the critical path. Use
  counters/profile/benchmark to measure cost.
- **Assuming debug info is present.** Line/variable probes fail or find no
  variables without DWARF; use function/offset probes or install debug info.
- **Leaving probes behind.** Remove them after the experiment; check
  `perf probe --list` before recording and clean up on the target.
- **Wrong event name/group.** Uprobe and kprobe groups differ
  (`probe_<basename>` vs `probe`); verify with `perf probe --list` and
  [`list`](../perf-list/SKILL.md) before recording/stat.
- **Treating probe hits as a verdict.** Use a controlled A/B and
  [`compare`](../perf-compare/SKILL.md) to decide whether a change helped.

See [`bin/README.md`](../../../bin/README.md) and the `perf-probe(1)` man
page for the full probe syntax.

## Python API

No perf-labs Python API; `perf probe` is a linux-perf/CLI command.
See [`bin/README.md`](../../../bin/README.md).
