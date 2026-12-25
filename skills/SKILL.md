---
name: perf-labs-perf
description: "Entry point, evidence-driven method, and skill index for perf-labs/perf and linux-perf performance engineering on x86-64 Linux: experiment loop, invariants, ledger, command/config/event reference, targets, output semantics, and pitfalls."
---

# Performance engineering with perf-labs/perf

Reusable performance-engineering skills for **x86-64 Linux**, combining
[linux-perf](https://perfwiki.github.io/main) with **perf-labs/perf**. Load the
task-specific file below; every file follows the same rule: **measure, predict,
test, and record — do not guess.**

Defaults live only in `etc/perfconfig` (installed as `perf/perfconfig`); read
them through `perf.cfg` / `perf <command> -h`. See
[`etc/README.md`](../etc/README.md) for keys, aliases, and layering.

## Skills

| Skill                                      | Command / use when                                                                                      |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------- |
| [`perf/system.md`](perf/system.md)         | `perf system` — characterize, tune, and validate the system; PMU/RDPMC permissions and self-test        |
| [`perf/stat.md`](perf/stat.md)             | `perf stat` — whole-process counters/rates, grouped/repeated runs, software events, top-down slots      |
| [`perf/top.md`](perf/top.md)               | `perf top` — quick interactive live sampling of a process or CPUs                                       |
| [`perf/record.md`](perf/record.md)         | `perf record` — sampled profiles, call graphs, `perf mem`/`c2c`, probe/dynamic events, `perf.data` flow |
| [`perf/report.md`](perf/report.md)         | `perf report` — symbol/call-graph sample attribution, inclusive/self cost, hierarchy                    |
| [`perf/annotate.md`](perf/annotate.md)     | `perf annotate` — per-instruction/source sample annotations                                             |
| [`perf/probe.md`](perf/probe.md)           | `perf probe` — dynamic kprobe/uprobe tracepoints for `stat`/`record`/`top`                              |
| [`perf/list.md`](perf/list.md)             | `perf list` — discover events/PMUs/metrics and verify top-down or hybrid support                        |
| [`perf/benchmark.md`](perf/benchmark.md)   | `perf benchmark` — isolated target cost, config/input control, top-down attribution                     |
| [`perf/profile.md`](perf/profile.md)       | `perf profile` — trace marked labels/functions/regions in a live process                                |
| [`perf/analyze.md`](perf/analyze.md)       | `perf analyze` — disassembly, models, source/DWARF, counter joins, `llvm-mca`, CFGs, proofs             |
| [`perf/optimize.md`](perf/optimize.md)     | `perf optimize` — hotness-guided ELF rewrites (`peephole`, `branch`, `layout`, `align`)                 |
| [`perf/compare.md`](perf/compare.md)       | `perf compare` — statistical verdicts and symbolic equivalence proofs                                   |
| [`perf/view.md`](perf/view.md)             | `perf view` — reshape, filter, group, aggregate, and project saved/piped results                        |
| [`perf/plot.md`](perf/plot.md)             | `perf plot` — ECDF/distribution/scaling charts and analyze CFG plots                                    |

Typical routes:

- **New system:** `system` → `list` → `perf system info/status/test`.
- **Why is the application slow?** `stat`/`top`/`record` → `report`/`annotate` →
  `benchmark`/`profile` → `analyze` → `benchmark` + `compare`.
- **Is this change faster?** `benchmark`/`profile` (with pinned config) →
  `compare`; use `view`/`plot` to inspect results.
- **Memory:** `record` (`perf mem`/`c2c`) → `stat`/`benchmark`.
- **Binary rewrite:** `optimize` → `benchmark` → `compare`.
- **Event availability:** `list`; **dynamic events:** `probe`; **verdicts:**
  `compare`.

When a skill names a file, option, or counter, verify it against
[`bin/README.md`](../bin/README.md),
[`src/README.md`](../src/README.md),
[`etc/README.md`](../etc/README.md), and the lit suites under
`../tests/x86_64` and `../samples`; do not invent behavior or availability.
If linux-perf is not installed, call `perf-<command>` directly; when both are
installed, `perf <command>` dispatches perf-labs subcommands to
`perf-<command>` and leaves linux-perf subcommands (`stat`, `top`, `record`,
`report`, `annotate`, `script`, `mem`, `probe`, `list`, ...) to linux-perf.

## Evidence-driven method

Your value is not command recall; it is answering three questions without
inventing either the hypothesis or the number: **what do we already know, what
would falsify this, and what did we actually measure?**

```text
OBSERVE ──► RECALL ──► HYPOTHESIZE ──► PREDICT ──► EXPERIMENT
   ▲                                                    │
   └── DECIDE ◄── REMEMBER ◄── EVALUATE ◄───────────────┘
```

- **OBSERVE:** record the system, target, and current cost.
- **RECALL:** query the experiment ledger before proposing anything.
- **HYPOTHESIZE:** name one mechanism for the dominant bound from measured
  evidence (top-down slots, counters, samples, disassembly).
- **PREDICT:** state metric, direction, and threshold before running.
- **EXPERIMENT:** change one variable (one axis or one code change), with
  identical controls otherwise.
- **EVALUATE:** use `perf compare` on the cost metric and require the mechanism
  to move in the predicted direction.
- **REMEMBER / DECIDE:** append the verdict and artifacts; accept, reject, or
  report inconclusive and move to the next bound.

Evidence hierarchy (never promote a weaker item to a stronger one):

1. a measured artifact (`benchmark`, `profile`, `compare`, `perf.data`) and its path;
2. a measured counter or top-down slot in that artifact;
3. a modelled instruction property (`perf analyze` latency/throughput), labelled
   as a model;
4. a hypothesis or expectation, which is not evidence.

### Invariants and ground rules

1. **Recall before hypothesis.** Reuse an accepted result for the same state;
   do not retry a rejected hypothesis without new evidence.
2. **Cite the field.** Name artifact and field, e.g. `topdown-be-bound=61.2` or
   `disassembly[7].latency=5`; `perf compare` is the verdict artifact.
3. **No run without a prediction.** State expected metric, direction, and
   threshold; "it should be faster" is not a prediction.
4. **No number without unit, denominator, and artifact.** Report
   `cycles/operations`, `ns/operation`, `IPC`, `p50`/`p99` and its file; a bare
   `cycles` total is not evidence.
5. **No conclusion without `perf compare`.** Side-by-side tables, medians, or
   `perf diff` symbol deltas are observations, not significance tests.
6. **No accepted change without a mechanism.** A significant delta plus a
   top-down/counter/sample/disassembly explanation is a result; a delta alone
   is coincidence.
7. **Never invent data.** `null`/`NaN` means unread/untestable, not `0`; label
   models as models.
8. **Top-down before line-level.** Establish the dominant level-1 slot and its
   raw-counter evidence first. If the PMU does not export top-down events, say
   so and use raw counters; do not guess a bound.
9. **One variable per experiment.** Do not mix a code change with a config
   change or sweep two axes and read the corner; keep all other controls equal.
10. **Pin the system and respect permissions.** Baseline and candidate share
    the same system, tuning, governor/frequency, SMT/THP/ASLR state, affinity,
    mode, events, target, inputs, and backend. `duration_time` needs no PMU;
    hardware events need `perf_event_open` (and timed perf-labs
    benchmark/profile events need user-space RDPMC). Missing PMU/top-down
    events are errors or `null`, never guesses.

## Experiments, controls, and verdict

Build the experiment record from actual artifacts and keep each next to its
command line: target/mode/operations, binary identity (`file` hash), `config.*`
and `data.*`, environment (`info.*`, `perf system info/status`), top-down
columns, analyze records, hotness, and compare verdicts.

```sh
# PIN is the pinned flag array defined in perf/benchmark.md
EXP=".perf/experiments/$(date -u +%Y%m%dT%H%M%S)-fizz"
mkdir -p "$EXP"

perf system info --json "$EXP/env.json"
perf system status --json "$EXP/status.json"
perf system test --json "$EXP/selftest.json"

perf benchmark a.old:fizz_buzz -n old -m latency -e cycles,instructions \
  "${PIN[@]}" --json "$EXP/old.json"
perf benchmark a.new:fizz_buzz -n new -m latency -e cycles,instructions \
  "${PIN[@]}" --json "$EXP/new.json"
perf compare -b old --json "$EXP/compare.json" -- "$EXP/old.json" "$EXP/new.json"
```

For a config experiment keep the binary identical and change one axis in
`PIN`; for a code experiment keep `PIN` identical and change only the binary.
Pin `--config.backend.iterations` when loop-trip count affects the workload.
Read results with units/denominators; `perf compare` is the verdict.

`perf compare` is the only significance test: do not substitute an external
t-test, bootstrap, or median diff. Fix `--alpha` and `--correction` before the
run; defaults are in `etc/perfconfig`. `diff` is signed percentage change;
negative is faster for cost metrics (`cycles/operations`,
`duration_time/operations`), positive is faster for rate/IPC metrics.

| Compare result                                                  | Verdict                                           |
| --------------------------------------------------------------- | ------------------------------------------------- |
| `significant: true`, desired direction, mechanism moved         | candidate for `accept`                            |
| `significant: false` or no finite `p_value`/`p_adjusted`        | `inconclusive`; report "no measurable difference" |
| `significant: true`, opposite direction                         | `reject`                                          |
| `<2` usable samples/side, no shared mode, or below `n_required` | `inconclusive`; collect more data                 |
| environment or binary changed between sides                     | invalid; re-baseline and record `inconclusive`    |

See [`perf/compare.md`](perf/compare.md) for field semantics (Welch t-tests,
log-scale/permutation tests, BCa CIs, `p_value`/`p_adjusted`, `n_required`) and
symbolic equivalence proofs for analyze envelopes.

### Ledger, reasoning record, and reporting

Keep one append-only JSONL ledger per project with raw envelopes kept as source
of truth:

```text
.perf/experiments/<id>/    # env, status, old, new, topdown, analyze, compare
.perf/experiments.jsonl    # one verdict record per line
```

Record at least `id`, `timestamp`, `target`, `mode`, `metric`, `binary`,
`config`, `data`, `result_delta`, `p_value`, `verdict`, `command`, `artifacts`,
and `notes`; `verdict` is `accept`, `reject`, or `inconclusive`, and
`result_delta`/`p_value` are `null` for exploratory/incomparable runs. Recall
before a new hypothesis and append after every run (never rewrite):

```sh
jq -c --arg target "$TARGET" \
  'select(.target == $target)' .perf/experiments.jsonl
printf '%s\n' "$RECORD_JSON" >> .perf/experiments.jsonl
```

| Finding                                         | Action                                                     |
| ----------------------------------------------- | ---------------------------------------------------------- |
| `accept`, same binary/config/data/system        | reuse the conclusion; do not re-run                        |
| `reject`, same state and hypothesis             | do not retry; change the mechanism                         |
| `inconclusive`                                  | not evidence; retry only after fixing the cause in `notes` |
| same bottleneck/system, different binary/inputs | treat as a prior; revalidate on the current state          |
| no match                                        | form a new hypothesis; do not invent a past result         |

Before running, fill the reasoning record; if a line cannot be filled, do not
run:

```text
Recall:         <ledger records for this state, or "none">
Observation:    <artifact field> = <value> (<spread>) under <system>
Hypothesis:     H-<n>: If <single change>, then <metric> should <direction>
                by <threshold>, while <control metric> stays within <range>
Falsifier:      <observation that would reject the hypothesis>
Experiment:     <one axis or one code change>, <samples>, <exact command>
Evidence:       perf compare: diff=<...>, CI=[...], p=<...>, significant=<...>
Mechanism:      <topdown/analyze confirmation or refutation>
Verdict:        accept | reject | inconclusive
Artifacts:      <env.json, old.json, new.json, compare.json, ...>
Memory:         <experiment id / ledger line>
```

Stop when the goal is met, hypotheses for the dominant bound are exhausted, or
the needed counters do not exist. Budget ~six experiments per bottleneck; two
consecutive `inconclusive` results mean the state/measurement is incomplete.
Report PMU capability gaps instead of inventing events, and restore affinity,
priority, NUMA binding, and any saved tuning profile (`perf system tune
--profile=FILE`); remove scratch binaries. Report exact commands/artifact
paths, units/denominators, sample count/spread, compare verdict, mechanism
evidence, environment, and what remains unexplained.

## Commands, targets, and options

Common options: `--json [FILE]` writes a JSON envelope to FILE/stdout; `-i`
opens IPython with `df`; `-e` selects events/columns/expressions
(comma-separated groups share a measurement; repeated `-e` is a separate
measurement; wildcards such as `topdown-*` expand); `-f` is a pandas query
filter; `-g/--group-by` selects grouping columns; `--sort-by` sorts view/compare
rows (`-col` or `col:desc` for descending); `-q/--quiet` hides progress.

Target forms:

```sh
perf benchmark 'imul eax, 42'                       # raw Intel-syntax asm snippet
perf benchmark foo.s:label                          # assembly source symbol
perf benchmark fizz.s:fizz_buzz..fizz_end           # assembly source region
perf benchmark work_c.o:func                        # object/archive/binary symbol
perf benchmark a.out:hot_begin..hot_end             # PERF_LABEL region
perf benchmark a.out:func..func+0x20                # region endpoints with offsets
perf benchmark a.out:0x401000..0x401020             # address range
perf benchmark ./libwork.so:func                    # shared-library symbol
perf benchmark /usr/bin/tree:main -- DIR            # program entry point + argv
```

- List before naming: `perf benchmark FILE --list`, `perf benchmark FILE:regex
  --list`, `perf analyze FILE --list`, `perf profile --list -- ./exe`.
- `PERF_LABEL(name)` markers (`../lib/perf/perf.h`, `perf.rs`, `perf.zig`) emit
  no instructions; `.perf.label` carries pairs; `foo_begin..foo_end` is one
  region and `--list` warns when `foo_end` precedes `foo_begin`.
- Build objects with `gcc/g++ -c`, `rustc --crate-type staticlib`, `zig
  build-obj`; do not add synthetic `main`/`volatile`/`noinline`/PIE flags merely
  to make a target survive. Non-PIE executable program targets may be refused.
- Everything after `--` is target program argv; `--data.rdi/rsi/rdx` are
  refused there because the process ABI sets them.

## Events and metric aliases

```sh
perf benchmark a.out:func -e cycles,instructions
perf benchmark a.out:func -e cycles -e 'topdown-*'   # two measurements
perf view -e '@ipc,@branch-miss-rate,@cache-miss-rate' -- bench.json
perf compare -e cycles/operations --sort-by=diff -- old.json new.json
```

- Core: `cycles`, `instructions`, `cache-references`, `cache-misses`,
  `branch-instructions`, `branch-misses`, `bus-cycles`, `ref-cycles`,
  `stalled-cycles-frontend`, `stalled-cycles-backend`.
- Cache/TLB: `L1-dcache-*`, `L1-icache-*`, `LLC-*`, `dTLB-*`, `iTLB-*`,
  `branch-*`, `node-*`.
- Time/software: `duration_time` (`rdtsc`, ns; no PMU), `idle-cycles-frontend`,
  `idle-cycles-backend`, `task-clock`, `context-switches`, `cpu-migrations`,
  `page-faults`, faults.
- Process memory (benchmark only, no PMU): `peak-rss` (`VmHWM`), `rss`
  (`VmRSS`), `peak-vsize`, `vsize`, `rss-anon`, `rss-file`, `rss-shmem`,
  `vm-data`, `vm-stack`, `vm-exe`, `vm-lib`, `vm-pte`, `vm-swap`, `vm-lck`,
  `vm-pin`, `hugepages`; `@mem` expands to all of them. Values are bytes of
  growth over the per-measurement baseline; `peak-rss` resets before every run.
  `perf profile` rejects memory events.
- Raw `rXXXX`, kernel PMU names (`cpu/.../`, `cpu_core/.../`, `cpu_atom/.../`)
  and sysfs PMU events work where supported. `topdown-*` expands to the four
  level-1 slots plus the `slots` leader; `perf benchmark`/`perf profile` support
  the wildcard, while linux-perf `perf stat` uses the explicit
  `slots,topdown-...` event group (see
  [`perf/stat.md`](perf/stat.md#top-down-with-perf-stat)).
- Modifiers: scope `:u`, `:k`, `:h`, `:G`, `:H`; precision `:p`/`:pp`/`:ppp`.
  Other modifiers are rejected by perf-labs.
- Aliases are defined in `etc/perfconfig`: event groups (`@hw`, `@sw`, `@core`,
  `@cache`, `@branch`, `@memory`, `@mem`, `@tlb`, `@stalls`, `@topdown`, `@asm`,
  `@asm-intel`, `@asm-att`, `@config`) and metric expressions (`@ipc`, `@cpi`,
  `@branch-miss-rate`, cache/TLB miss rates, stall rates, per-operation rates).
  Aliases compose inside `-e` expressions and with pandas methods
  (e.g. `@ipc.clip(0, 1)`). `@config` expands to standard benchmark parameters;
  use `data.*` for data columns.

## Config and output semantics

Precedence (later wins): installed `perfconfig` < first local `.perfconfig`
found walking up from cwd (search stops at `$HOME` under home; otherwise walks
to root then falls back to `~/.perfconfig`) < `--config FILE` JSON < CLI flags /
`--config.KEY=VALUE` < Python `config=` dict. Layers merge key-by-key; dotted
keys update one leaf (inside list-backed containers they pin the first
alternative and update that leaf); list/scalar overrides replace the whole
value. Sections are command names (`[benchmark]`, `[analyze]`, `[compare]`,
`[optimize]`, `[view]`, `[plot]`, `[profile]`, `[system]`); keys are unprefixed
long option/config names. CLI shorthand `--KEY=VALUE` equals
`--config.KEY=VALUE` unless `KEY` is a native option.

- Benchmark frames are indexed by `file`, `name`, `mode`; JSON envelopes carry
  `config`, `data`, and `info` (`info.cpu`, `info.hostname`, `info.system`) with
  every row; non-backend config parameters that produced each row are expanded
  (`auto` becomes effective, e.g. `stack.size`/`heap.size` bytes). Resolved
  backend stays in `df.attrs["config"]["backend"]`.
- `null`/blank means unread, not `0`. `operations` is the per-operation
  denominator (`1` for latency rows; throughput includes
  `backend.loop.count`). Duration events convert to ns and per-operation
  duration is shown by default.
- `perf view` groups by `file,name,mode` plus config/data parameters and
  summarizes `min,median,p10,p50,p90,p99,max`; `-s ''` gives raw rows, `-g ''`
  disables grouping, `-e` projects/computes expressions
  ([`perf/view.md`](perf/view.md)). `perf plot` plots `<event>/operations`;
  `auto` chooses `ecdf`, `cfg`, or `line`; combine types with `+` (overlay same
  axes), `,` (separate axes same row), repeated `-t` (new rows); `-t cfg`
  needs `address`, `size`, and assembly columns
  ([`perf/plot.md`](perf/plot.md)).
- `perf compare` defaults come from `[compare]` in `etc/perfconfig`; runs
  match on grouping keys (`mode` plus config/data parameters), not name or
  binary.

## Pitfalls

- **Latency measured as throughput** — compare like modes; don't merge
  populations answering different questions.
- **Unpinned default sweep** — pin axes you are not testing; shipped config
  sweeps several axes.
- **Per-call overhead mistaken for loop cost** — inspect latency vs throughput;
  use explicit unroll differential for sub-timer snippets.
- **Percentiles from one sample** — throughput takes minima over runs; latency
  reports one row per trip; collect enough samples/trips.
- **Zero vs null** — zero is a measurement; `null` is unread. Zero deltas are
  kept; negative timer noise clamps; raw fallback only for unread counters.
- **Cache/TLB state not controlled** — pin `dcache`/`dtlb`/`itlb`; `icache`
  cold is best-effort via the data hierarchy, not an L1i flush.
- **Harness cost or moved labels** — harness overhead is subtracted
  differentially, a large target prologue is still target cost; re-list after
  region changes.
- **Governor/frequency/SMT drift or reusing state** — re-baseline in the same
  session; restore saved tuning; a past number belongs to its exact
  binary/system/config/data/state.
- **Model or sample weight reported as measurement** — `perf analyze`
  latency/throughput/uops/ports are uops.info models; joined samples are
  weights, not normalized cycles.
- **Target stdout corrupting JSON** — keep `--config.backend.external.stdout=false`
  when `--json` owns stdout, or write `--json FILE`.
- **No PMU/RDPMC or missing topdown** — use `duration_time`/raw counters or
  report the capability gap; never fabricate an event. Non-PIE targets may be
  refused; benchmark a function/region instead.

## Documentation and development

| Document                                    | Contents                                              |
| ------------------------------------------- | ----------------------------------------------------- |
| [`README.md`](../README.md)                 | Project overview and quick start                      |
| [`TUTORIAL.md`](../TUTORIAL.md)             | End-to-end walkthrough with examples                  |
| [`bin/README.md`](../bin/README.md)         | CLI reference                                         |
| [`src/README.md`](../src/README.md)         | Python API, internals, requirements, limits           |
| [`etc/README.md`](../etc/README.md)         | Config layers, keys, aliases, metric expressions      |
| [`lib/README.md`](../lib/README.md)         | `PERF_LABEL` markers for C/C++, Rust, and Zig         |
| [`samples/README.md`](../samples/README.md) | Runnable microarchitecture samples (`lit`)            |
| [`studies/README.md`](../studies/README.md) | Top-down analysis notebooks                           |
| [`tests/README.md`](../tests/README.md)     | Test, lint, and coverage commands                     |

Development loop: `pytest --cov`, `lit -v -j2 --timeout 600 tests/x86_64`,
`ruff check src tests bin`, `ruff format --check src tests bin`,
`python -m pylint src tests bin/perf-* bin/x86_64/perf-system-test`, and
papermill over `studies/**/*.ipynb` (in place to refresh checked-in outputs).
Keep Python code blocks in every `*.md` format-clean.
