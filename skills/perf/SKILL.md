---
name: perf
description: "Entry point for the whole evidence-driven performance-engineering loop on x86-64 Linux using the perf-* skills: preflight the host, observe and attribute the cost, recall prior experiments, hypothesize, predict, run one controlled experiment, decide with perf compare, record the verdict, and route every command to the appropriate perf-* skill."
---

# Performance engineering loop

Use this skill to run the complete closed loop: **observe → recall →
hypothesize → predict → experiment → evaluate → remember → decide**. Load the
sibling skill that owns each command before running it; this skill owns the
sequence, controls, evidence rules, and experiment record.

> **Measure, predict, test, and record — do not guess.**

## Skills used by the loop

| Skill                                          | Use for                                                                                            |
| ---------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| [`perf-system`](../perf-system/SKILL.md)       | Host inventory, tuning/rollback, PMU/RDPMC permissions, known-answer `perf system test`            |
| [`perf-list`](../perf-list/SKILL.md)           | Verify events, PMUs, metrics, top-down support, and hybrid event names before measuring            |
| [`perf-stat`](../perf-stat/SKILL.md)           | Whole-process counters/rates, repeated/grouped runs, software events, `perf stat --topdown`        |
| [`perf-top`](../perf-top/SKILL.md)             | Quick interactive live hot-spot orientation (not a saved artifact)                                 |
| [`perf-record`](../perf-record/SKILL.md)       | Statistical whole-process sampling, call graphs, `perf mem`/`perf c2c`, `perf.data`                |
| [`perf-report`](../perf-report/SKILL.md)       | Symbol/call-graph attribution from `perf.data`; self vs inclusive cost                             |
| [`perf-annotate`](../perf-annotate/SKILL.md)   | Instruction/source sample annotation inside a hot symbol                                           |
| [`perf-probe`](../perf-probe/SKILL.md)         | Dynamic kprobe/uprobe tracepoints for `stat`/`record`/`top`                                        |
| [`perf-benchmark`](../perf-benchmark/SKILL.md) | Isolated target cost, pinned config/input controls, top-down attribution, canonical `PIN`          |
| [`perf-profile`](../perf-profile/SKILL.md)     | Live marker/function/region timing and counters without recompilation                              |
| [`perf-analyze`](../perf-analyze/SKILL.md)     | Disassembly, instruction models, source/DWARF, `perf.data` counter joins, `llvm-mca`, CFGs, proofs |
| [`perf-optimize`](../perf-optimize/SKILL.md)   | Hotness-guided ELF rewrites (`peephole`, `branch`, `layout`, `align`) with equivalence fallback    |
| [`perf-compare`](../perf-compare/SKILL.md)     | Statistical A/B verdicts and symbolic equivalence proofs                                           |
| [`perf-view`](../perf-view/SKILL.md)           | Reshape, filter, group, aggregate, and project saved/piped results                                 |
| [`perf-plot`](../perf-plot/SKILL.md)           | ECDF/distribution/scaling charts and analyze CFG plots                                             |

## Choose a route

| Starting question                         | Route through skills                                                                                                                             |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| New host or session                       | `perf-system` → `perf-list` → `perf-system info/status/test`                                                                                     |
| Why is the whole application slow?        | `perf-stat` / `perf-top` / `perf-record` → `perf-report` / `perf-annotate` → `perf-benchmark` / `perf-profile` → `perf-analyze` → `perf-compare` |
| What does this function or region cost?   | `perf-benchmark` with `PIN` → `perf-view` → change one variable → `perf-compare`                                                                 |
| Does it cost this much in the real app?   | `perf-profile` → compare with isolated `perf-benchmark` (and `perf-stat` for whole-program)                                                      |
| Memory-bound or false sharing?            | `perf-record` (`perf mem` / `perf c2c`) → `perf-stat` / `perf-benchmark` with cache/TLB events and `PIN`                                         |
| Can the binary improve without a rebuild? | `perf-optimize` (hotness from data for this ELF) → `perf-analyze` proof → `perf-benchmark` → `perf-compare`                                      |
| Is this change faster?                    | `perf-benchmark` with identical `PIN` on both sides → `perf-compare` → `perf-view` / `perf-plot` for inspection                                  |
| Event unsupported or missing?             | `perf-list` / `perf-system`; fall back to raw counters or report the capability gap                                                              |
| Need dynamic/off-CPU events?              | `perf-probe` → `perf-stat` / `perf-record` / `perf-report`                                                                                       |
| Inspect or present results                | `perf-view` for tables, `perf-plot` for charts; `perf-compare` only for verdicts                                                                 |

## The loop

| Step        | Question                                                   | Artifact / skill                                                                         |
| ----------- | ---------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| OBSERVE     | What is the host, target, and current cost?                | `perf-system`, `perf-list`, `perf-benchmark`, `perf-stat`, `perf-record`, `perf-profile` |
| RECALL      | What did we already measure on this state?                 | append-only experiment ledger                                                            |
| HYPOTHESIZE | What single mechanism explains the dominant bound?         | top-down slots, raw counters, samples, `perf-analyze` disassembly/models                 |
| PREDICT     | Which metric moves, in which direction, by what threshold? | written reasoning record                                                                 |
| EXPERIMENT  | What one variable changes?                                 | one pinned benchmark observation or one code/binary change                               |
| EVALUATE    | Is the delta real and in the predicted direction?          | `perf-compare` (statistics or symbolic equivalence)                                      |
| REMEMBER    | What is the verdict and where is the evidence?             | append-only ledger record                                                                |
| DECIDE      | Accept, reject, or inconclusive; what next?                | reasoning record and next bottleneck                                                     |

Evidence hierarchy — never promote a weaker item to a stronger one:

1. a measured artifact (`benchmark`, `profile`, `compare`, `perf.data`) and its path;
2. a measured counter or top-down slot in that artifact;
3. a modelled instruction property (`perf analyze` latency/throughput), labelled as a model;
4. a hypothesis or expectation, which is not evidence.

## Invariants

1. **Recall before hypothesize.** Query the ledger for the same state before proposing a change; do not retry a rejected hypothesis without new evidence.
2. **Cite the field.** Name artifact and field, e.g. `topdown-be-bound=61.2` or `disassembly[7].latency=5` (model). `perf compare` is the verdict artifact.
3. **No run without a prediction.** State metric, direction, and threshold; "it should be faster" is not a prediction.
4. **No number without unit, denominator, and artifact.** Report `cycles/operations`, `ns/operation`, `IPC`, `p50`/`p99`, and its file; a bare `cycles` total is not evidence.
5. **No conclusion without `perf compare`.** Tables, medians, plots, and `perf diff` are observations, not significance tests.
6. **No accepted change without a mechanism.** A significant delta plus a top-down/counter/sample/disassembly explanation is a result; a delta alone is coincidence.
7. **Never invent data.** `null`/`NaN` means unread/untestable, not `0`; label models as models.
8. **Top-down before line-level.** Establish the dominant level-1 slot and raw-counter evidence first; if the PMU does not export top-down events, say so and use raw counters.
9. **One variable per experiment.** Do not combine a code change with a config change, or sweep two axes and read the corner.
10. **Pin the system and respect permissions.** Baseline and candidate share host, tuning profile, governor/frequency, SMT/THP/ASLR state, affinity, NUMA, mode, events, target, inputs, and backend. `duration_time` needs no PMU; timed hardware events need user-space RDPMC; top-down needs PMU support.

## 1. Preflight and observe

Follow [`perf-system`](../perf-system/SKILL.md) for host control and rollback,
and [`perf-list`](../perf-list/SKILL.md) before naming any event. Run once per
host/session and keep the artifacts in the experiment directory:

```sh
EXP=".perf/experiments/$(date -u +%Y%m%dT%H%M%S)-work"
mkdir -p "$EXP"

perf system info --json "$EXP/env.json"
perf system status --json "$EXP/status.json"        # restorable current profile
perf system test --cpu 0 --json "$EXP/selftest.json"
perf list | grep -Ei 'topdown|slots'                # capability check, not a guess
```

- If you tune the host, use one profile for the entire baseline/candidate
  comparison and restore it at the end with
  `perf system tune --profile="$EXP/status.json"`.
- `perf system status --profile=latency` / `--dry-run` inspect or plan changes;
  missing/unavailable controls must be reported, not assumed.
- Verify event support and hybrid PMU names with `perf list`; a missing
  top-down event fails with `unknown event`, not zeros.

## 2. Define the controlled experiment

Use the canonical `PIN` from
[`perf-benchmark`](../perf-benchmark/SKILL.md); keep it identical for a code
A/B and change exactly one allowed scope/axis for an observation:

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
```

The shipped config sweeps branch/cache/TLB/code/func axes by default, so never
treat a default sweep as a controlled A/B. Pin `--config.backend.samples` and
`--config.backend.iterations` when sample count or loop-trip count affects the
workload. On hybrid CPUs, choose a CPU capable of the intended PMU and keep it.

There is no single state file. Build the record from actual artifacts:

| Field                    | Source                                                                |
| ------------------------ | --------------------------------------------------------------------- |
| target, mode, operations | benchmark/profile envelope (`file`, `name`, `mode`, `operations`)     |
| binary identity          | `file` label and ELF hash; collect data for the exact binary/build    |
| inputs and controls      | resolved `config.*` and `data.*` in the envelope                      |
| environment              | `info.cpu`, `info.hostname`, `info.system`, `perf system info/status` |
| top-down                 | `perf benchmark -e 'topdown-*'` or `perf stat --topdown`              |
| disassembly              | `perf analyze --json` records                                         |
| hotness                  | `perf optimize --list --json` records                                 |
| verdict                  | `perf compare --json` records                                         |

A result belongs to the exact binary, host, tuning profile, inputs, target
region, mode, and event set that produced it; a new build or host is a new state.

### Canonical isolated A/B

Use [`perf-benchmark`](../perf-benchmark/SKILL.md) for target/mode/event details
and [`perf-compare`](../perf-compare/SKILL.md) for statistics:

```sh
perf benchmark a.old:fizz_buzz -n old -m latency -e cycles,instructions \
  --data.arg0=1000000 "${PIN[@]}" --json "$EXP/old.json"
perf benchmark a.new:fizz_buzz -n new -m latency -e cycles,instructions \
  --data.arg0=1000000 "${PIN[@]}" --json "$EXP/new.json"
perf compare -b old -e cycles/operations,instructions/operations \
  --json "$EXP/compare.json" -- "$EXP/old.json" "$EXP/new.json"
```

- Keep target form, mode, events, backend, data, and `PIN` identical; change
  only the binary for a code A/B. For a config observation, keep the binary
  identical and vary one axis, then inspect with `perf view -g 'config.<axis>'`.
- Config sweeps are observations; because `perf compare` matches groups on
  config/data/mode, use a single pinned config for an A/B verdict.
- Build the code as compiled (`gcc/g++ -c`, `rustc --crate-type staticlib`,
  `zig build-obj`) and target its symbol or `PERF_LABEL` region; do not add
  synthetic drivers/`volatile`/`noinline`/PIE flags just to make a target
  survive. List targets with `perf benchmark FILE --list` before naming one.

## 3. Attribute: top-down and per-instruction evidence

Use [`perf-benchmark`](../perf-benchmark/SKILL.md#top-down-attribution-with-perf-benchmark)
for isolated targets, [`perf-stat`](../perf-stat/SKILL.md#top-down-with-perf-stat)
for whole processes, [`perf-profile`](../perf-profile/SKILL.md) for marked live
points, and [`perf-record`](../perf-record/SKILL.md) +
[`perf-report`](../perf-report/SKILL.md)/
[`perf-annotate`](../perf-annotate/SKILL.md) for unmarked whole-program sampling.

```sh
# Isolated target: collect all four level-1 slots and read them as a set
perf benchmark work.o:work -n v1 -m throughput -e 'topdown-*' \
  --data.arg0=1000 "${PIN[@]}" --json "$EXP/v1-topdown.json"
perf view -e 'topdown-retiring,topdown-bad-spec,topdown-fe-bound,topdown-be-bound' \
  -g 'file,name,mode' --stat median -- "$EXP/v1-topdown.json"
```

1. Measure all four level-1 slots on the unchanged baseline and candidate.
2. Name the dominant slot and its hypothesis; keep top-down in its own `-e`
   group when combining with other events.
3. Measure the raw counters that discriminate it: `branch-misses`,
   `L1-dcache-load-misses`, `LLC-load-misses`, `dTLB-load-misses`,
   `iTLB-load-misses`, `cycles`, `instructions`, etc.
4. Find the instructions with `perf analyze` (or `record` + `report`/`annotate`
   for whole-program samples).
5. Predict both the cost metric and the slot/counter that should move.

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

| Dominant slot                           | First observation                              | Experiment                                               | Accept when                                               |
| --------------------------------------- | ---------------------------------------------- | -------------------------------------------------------- | --------------------------------------------------------- |
| `bad-spec`                              | `branch-misses`; predictable vs unpredictable  | `--config.branch=predictable,unpredictable`              | unpredictable is significantly slower and bad-spec rises  |
| `fe-bound` with an icache gap           | `icache=hot` vs `cold`, iTLB, code size        | `--config.icache=hot,cold`                               | cold is significantly slower and fe-bound rises           |
| `fe-bound` with an alignment/layout gap | code alignment, function order, hotness        | one code change (`perf optimize ... --opt layout,align`) | change clears `perf compare` and fe-bound/icache improves |
| `be-bound` with a dcache gap            | L1d misses vs LLC misses                       | `--config.dcache=hot,cold`                               | cold is significantly slower and L1d misses rise          |
| `be-bound` with a dtlb gap              | `dtlb=hot` vs `cold`, dTLB misses              | observation only; test a code change that reduces pages  | change clears `perf compare` and dTLB misses fall         |
| `be-bound` without cache/TLB gap        | per-instruction latency, IPC                   | `perf analyze`; one code change                          | change clears `perf compare` and IPC/field moves          |
| `retiring` with low IPC                 | latency vs throughput, per-instruction latency | one code change; `perf analyze`                          | change clears `perf compare` and IPC rises                |
| `retiring` near machine width           | no dominant slot                               | stop; do not optimize noise                              | no experiment is justified                                |
| `null` / unsupported                    | raw counters only                              | do not guess a bottleneck                                | only a measured code change is accepted                   |

For whole-program attribution, keep scope consistent: do not compare a
whole-process top-down mix with an isolated target's mix and call it a mechanism.

## 4. Choose the intervention

### Isolated target and live code

```sh
# Isolated latency/throughput with the same pinned config
perf benchmark a.out:func -m throughput -e cycles,instructions \
  --data.arg0=1000 "${PIN[@]}" --json "$EXP/bench.json"

# Live marked points in the real process
perf profile --list -- ./app
perf profile -f work -e cycles,branch-misses --json "$EXP/profile.json" -- ./app 100 1000
perf view -e 'cycles/operations' -g 'name,mode' --stat min,median,p90,p99 -- "$EXP/profile.json"
```

`perf benchmark` answers controlled isolated cost; `perf profile` answers real
in-process cost at marked labels/functions/regions. Both are observations until
an A/B is decided with `perf compare`.

### Whole-program sampling

Use [`perf-record`](../perf-record/SKILL.md),
[`perf-report`](../perf-report/SKILL.md), and
[`perf-annotate`](../perf-annotate/SKILL.md):

```sh
taskset -c 0 perf record -g -F 999 -e cycles:u -o "$EXP/perf.data" -- ./app --work 100
perf report -i "$EXP/perf.data" --stdio --sort symbol --percent-limit 0.5
perf annotate -i "$EXP/perf.data" --stdio -s work --source --show-nr-samples
```

Join samples onto disassembly with `perf analyze -- perf.data`; joined weights
are sample periods, not normalized cycles. Check lost samples and symbol
coverage before relying on hot-symbol order.

### Instruction analysis and binary rewrite

Use [`perf-analyze`](../perf-analyze/SKILL.md) after a bound is known, then
[`perf-optimize`](../perf-optimize/SKILL.md) only when measured hotness justifies
an ELF rewrite:

```sh
perf analyze a.out:func \
  -e index,address,size,assembly-intel,latency,throughput,source \
  --data.arg0=1000 --json "$EXP/analyze.json"

# Hotness for this exact ELF, then a validated rewrite
perf optimize ./app --list --json "$EXP/hot.json" -- "$EXP/bench.json"
perf optimize ./app -o ./app.opt --opt peephole,branch,layout,align -- "$EXP/bench.json"

# Prove changed code only when equivalence is expected, then measure speed
perf analyze ./app:hot -e assembly-intel --json "$EXP/old.asm.json"
perf analyze ./app.opt:hot -e assembly-intel --json "$EXP/new.asm.json"
perf compare --json "$EXP/proof.json" -- "$EXP/old.asm.json" "$EXP/new.asm.json"
```

- `perf analyze` latency/throughput/uops/ports are uops.info **models**; source
  and DWARF fields depend on debug info.
- `perf optimize` requires non-empty data for the **same binary**; check its
  report for skipped layout/align or unproven rewrite fallbacks.
- A symbolic proof establishes semantics, **not speed**; benchmark the original
  and optimized binaries with identical `PIN` and use statistical `perf compare`.

## 5. Evaluate with `perf compare`

`perf compare` is the only significance test; fix `--alpha` and `--correction`
before looking at results (defaults in `etc/perfconfig [compare]`, see
[`etc/README.md`](../../etc/README.md)). Do not substitute an external t-test,
bootstrap, or median difference. Use [`perf-compare`](../perf-compare/SKILL.md)
for field semantics and symbolic proofs.

| Compare result                                                  | Verdict                                                   |
| --------------------------------------------------------------- | --------------------------------------------------------- |
| `significant: true`, desired direction, mechanism/slot moved    | candidate for `accept`                                    |
| `significant: false`, or no finite `p_value`/`p_adjusted`       | `inconclusive`; report "no measurable difference"         |
| `significant: true`, opposite direction                         | `reject`                                                  |
| `<2` usable samples/side, no shared mode, or below `n_required` | `inconclusive`; collect more data                         |
| binary, host, config, inputs, or mode changed unexpectedly      | invalid comparison; re-baseline and record `inconclusive` |

`diff` is signed percentage change: negative is faster for cost metrics
(`cycles/operations`, `duration_time/operations`, `instructions/operations`),
positive is faster for rate/IPC metrics (`@ipc`, `instructions/cycles`). Report
`diff`, `ci_low`/`ci_high`, `p_adjusted`, `alpha`, `n_a`/`n_b`, and
`n_required`, not the p-value alone. A non-significant delta is not proof of
equality.

## 6. Remember and decide

Keep one append-only JSONL ledger per project and raw envelopes as the source
of truth:

```text
.perf/experiments/<id>/     # env, status, selftest, old, new, topdown, analyze, compare
.perf/experiments.jsonl     # one verdict record per line
```

Record at least:

```json
{
  "id": "20261112T002500-fizz-H1",
  "timestamp": "2026-11-12T00:25:00Z",
  "target": "a.out:fizz_buzz",
  "mode": "latency",
  "metric": "cycles/operations",
  "binary": "a.out@b04f8237",
  "config": {"dcache": "hot", "branch": "predictable"},
  "data": {"rdi": 1000000},
  "hypothesis_id": "H-1",
  "result_delta": -12.4,
  "ci": [-13.8, -11.1],
  "p_value": 0.0001,
  "p_adjusted": 0.0001,
  "verdict": "accept",
  "command": "perf benchmark ...; perf compare ...",
  "artifacts": [".perf/experiments/20261112T002500-fizz-H1/compare.json"],
  "notes": "mispredict removed"
}
```

`verdict` is `accept`, `reject`, or `inconclusive`; `result_delta`/`p_value`
are `null` for exploratory or incomparable runs. Recall before a new hypothesis
and append after every run; never rewrite earlier records:

```sh
jq -c --arg target "$TARGET" \
  'select(.target == $target)' .perf/experiments.jsonl
printf '%s\n' "$RECORD_JSON" >> .perf/experiments.jsonl
```

| Ledger finding                                  | Action                                                     |
| ----------------------------------------------- | ---------------------------------------------------------- |
| `accept`, same binary/config/data/system        | reuse the conclusion; do not re-run                        |
| `reject`, same state and hypothesis             | do not retry; change the mechanism                         |
| `inconclusive`                                  | not evidence; retry only after fixing the cause in `notes` |
| same bottleneck/system, different binary/inputs | treat as a prior; revalidate on the current state          |
| no match                                        | form a new hypothesis; do not invent a past result         |

Write the reasoning record before the experiment; if a line cannot be filled,
do not run:

```text
Recall:         <ledger records for this state, or "none">
Observation:    <artifact field> = <value> (<spread>) under <host>
Interpretation: <bound/mechanism> because <topdown/counter/analyze evidence>
Hypothesis:     H-<n>: If <single change>, then <metric> should <direction>
                by <threshold>, while <control metric> stays within <range>
Falsifier:      <observation that would reject the hypothesis>
Experiment:     <one axis or one code change>, <samples>, <exact command>
Evidence:       perf compare: diff=<...>, CI=[...], p_adjusted=<...>, significant=<...>
Mechanism:      <topdown/counter/analyze confirmation or refutation>
Verdict:        accept | reject | inconclusive
Artifacts:      <env.json, old.json, new.json, compare.json, ...>
Memory:         <experiment id / ledger line>
```

## 7. Stop, clean up, and report

Stop when the goal is met, hypotheses for the dominant bound are exhausted, or
the counters needed to discriminate the next hypothesis do not exist. Budget
about six experiments per bottleneck; two consecutive `inconclusive` results
mean the state or measurement is incomplete, not that the code cannot be
optimized. Report PMU/top-down capability gaps instead of inventing events.

Restore affinity, priority, NUMA binding, and any saved tuning profile
(`perf system tune --profile=FILE`), and remove scratch binaries/data after
accepting or rejecting a candidate.

Report exact commands and artifact paths, units and denominators, sample count
and spread, the `perf compare` verdict, mechanism evidence (top-down/counter/
sample/disassembly), environment, and what remains unexplained:

```text
fizz_buzz(n=1e6), latency, cpu 0, 26732 loop trips
state:        a.out@b04f8237, performance profile, kernel 6.x
topdown old:  retiring 24%  bad-spec 21%  fe-bound 11%  be-bound 44%
topdown new:  retiring 71%  bad-spec  9%  fe-bound 10%  be-bound 10%
baseline old: 10.00 cycles/op  p10 9  p50 10  p90 11  (n=26732)
candidate new: 6.00 cycles/op  p10 5  p50 6   p90 7   (n=26732)
compare:      diff -40.0% [-41.2, -38.6], p_adjusted=1e-5, significant at alpha=0.05
mechanism:    the hot mispredict is gone; bad-spec 21% -> 9%
artifacts:    .perf/experiments/.../{old,new,topdown,analyze,compare}.json
verdict:      accept; ledger id H-1
```

## Quick reference

| Question                                  | Command / skill                                                                                                        |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| What is this machine?                     | `perf system info` — [`perf-system`](../perf-system/SKILL.md)                                                          |
| Are events/top-down supported?            | `perf list` — [`perf-list`](../perf-list/SKILL.md)                                                                     |
| What does a snippet/function/region cost? | `perf benchmark TARGET -m latency\|throughput -e cycles,instructions` — [`perf-benchmark`](../perf-benchmark/SKILL.md) |
| Does it depend on input?                  | `--data.arg0=1` / `--data.arg0='[1,3,5]'` (observation)                                                                |
| Branch mispredicts?                       | `--config.branch=predictable,unpredictable` with `branch-misses`                                                       |
| Cache bound?                              | `--config.dcache=hot,warm,cool,cold` with `L1-dcache-load-misses,LLC-load-misses`                                      |
| TLB bound?                                | `--config.dtlb=hot,cold` with `dTLB-load-misses,iTLB-load-misses`                                                      |
| Microarchitectural bound?                 | `-e 'topdown-*'`                                                                                                       |
| Whole-program counters?                   | `taskset -c 0 perf stat -r 5 -e cycles:u,instructions:u -- ./app` — [`perf-stat`](../perf-stat/SKILL.md)               |
| Which symbols/instructions are hot?       | `perf record` → `perf report` → `perf annotate` — [`perf-record`](../perf-record/SKILL.md)                             |
| Live marked label/region cost?            | `perf profile -f work -e cycles --json live.json -- ./app` — [`perf-profile`](../perf-profile/SKILL.md)                |
| Which instructions explain the bound?     | `perf analyze a.out:func` — [`perf-analyze`](../perf-analyze/SKILL.md)                                                 |
| Rewrite the binary from hotness?          | `perf optimize ./app -- bench.json` — [`perf-optimize`](../perf-optimize/SKILL.md)                                     |
| Is the change real?                       | `perf compare -b old -- old.json new.json` — [`perf-compare`](../perf-compare/SKILL.md)                                |
| Inspect/aggregate/chart results?          | `perf view` / `perf plot` — [`perf-view`](../perf-view/SKILL.md), [`perf-plot`](../perf-plot/SKILL.md)                 |

Defaults live in `etc/perfconfig` (installed as `perf/perfconfig`); read them
with `perf <command> -h` rather than duplicating them. Common metric aliases
include `@ipc`, `@cpi`, `@branch-miss-rate`, `@cache-miss-rate`,
`@l1-dcache-miss-rate`, `@llc-miss-rate`, `@dtlb-miss-rate`,
`@cycles-per-operation`, `@instructions-per-operation`, and
`@duration-per-operation`. `--json [FILE]` writes a reusable envelope; keep
`--config.backend.external.stdout=false` when `--json` must own stdout.

## Pitfalls across skills

- **Unpinned default sweep.** The shipped config sweeps branch/cache/TLB/code/
  func axes; pin the axes you are not studying, and don't read a sweep corner as
  a code-change verdict.
- **Latency measured as throughput.** Compare like modes; they answer different
  questions and `perf compare` matches on mode.
- **Percentiles from one sample.** Throughput takes minima over
  `backend.<name>.runs` samples (`--config.backend.samples`); latency reports one
  row per trip. Check `n_required`.
- **Model or sample weight reported as measurement.** `perf analyze`
  latency/throughput/uops/ports are models; joined samples are weights, not
  normalized cycles.
- **Proof as speed.** Symbolic equivalence via `perf compare` on analyze
  envelopes does not measure runtime; benchmark both sides.
- **Wrong data for the binary.** `perf.data` and optimize hotness are keyed by
  address/symbol; recollect after rebuilds and use data for the same ELF.
- **Reusing state blindly.** A past number belongs to its exact binary, host,
  tuning profile, config, data, and mode; recall and revalidate.
- **No PMU/RDPMC or missing top-down.** Use `duration_time`/raw counters or
  report the capability gap; never fabricate an event or a bound.
- **Target stdout corrupting JSON.** Use `--json FILE` or keep target
  stdout/stderr off when JSON owns stdout.

See [`skills/README.md`](../README.md), [`bin/README.md`](../../bin/README.md),
[`src/README.md`](../../src/README.md), [`etc/README.md`](../../etc/README.md),
and [`TUTORIAL.md`](../../TUTORIAL.md) for full references and worked examples.
