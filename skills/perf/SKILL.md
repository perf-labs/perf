---
name: perf
description: "Performance-engineering study"
---

# Performance-engineering study

Improve the latency or throughput of `<workload>`, one change at a time, loading
the task-specific skill for each step. The deliverable is the changed code plus
**one notebook** (`<study>.ipynb`) that follows the contract below
exactly. The notebook is the report: if a cell is not needed to follow the
argument, it does not belong in it.

## Workflow

Setup, once: characterize and (only with user approval) tune the system with [`perf-system`](perf-system/SKILL.md); 
verify the events you need — including `topdown-*` if you plan to use it — with [`perf-list`](perf-list/SKILL.md).

Then loop, in this order, one hypothesis per iteration:

1. **Hypothesis** — name the bound and the mechanism, and predict which metric and which slot/counter will move, and by what falsifier you will reject it.
2. **Baseline** — measure the unmodified target. Always; never compare against a remembered number.
3. **Diff** — one code change (or one binary rewrite with [`perf-optimize`](perf-optimize/SKILL.md)).
4. **Build** — compile with optimizations and the target architecture.
5. **Test** — the project's own tests for the touched code.
6. **Benchmark** — candidate with *identical* arguments to baseline.
7. **Compare** — statistical verdict with [`perf-compare`](perf-compare/SKILL.md).
8. **Analyze** — understand *why* with [`perf-analyze`](perf-analyze/SKILL.md).
9. **Profile** — verify live with [`perf-profile`](perf-profile/SKILL.md), [`perf-stat`](perf-stat/SKILL.md), and [`perf-record`](perf-record/SKILL.md).
10. **Optimize** — apply data-driven binary rewrites with [`perf-optimize`](perf-optimize/SKILL.md).

## Notebook contract

Non-negotiable. A notebook that violates any rule is not done.

1. **Small cells, one action.** One `perf.*` measurement, plot, compare,
   analyze, or profile call per code cell. Code cells are ≤12 lines; markdown
   cells are ≤3 lines. No helper functions, no loops over targets/configs.
2. **No blobs, no nesting.** Never nest perf calls. Assign each result to a
   named variable (`baseline`, `challenger`) in its own cell, then use
   the variable in the next cell.
3. **Bare expressions display.** A display cell is a bare final expression:
   `df`, `perf.plot(df, ...)`, `perf.compare(...)`, `perf.analyze(...)`.
   Never `display(...)`, `Image(...)`, `plt.*`, or `savefig`.
4. **Python API for perf, shell for build/diff/test.** All perf work is
   `import perf` + `perf.benchmark` / `perf.analyze` / `perf.compare` /
   `perf.plot` / `perf.profile` / `perf.system.*` / `perf.optimize`. Shell
   cells are only for compiling, showing/applying the diff, and running tests.
5. **No pinning.** Do not pass scalar `config` values. Omit `config` and take
   the default sweep from `src/perf/cfg.ini`; `perf.compare` matches baseline and
   candidate per config group. Exception: sweep one axis as a *list*
   (`config={"dcache": ["hot", "cold"]}`), everything else default.
6. **Data synthesis.** Prefer symbolic benchmarking (omit `data`). If the
   target needs inputs, build them in their own cell and pass `data=...` to
   `perf.benchmark` / `perf.analyze`. Do not use `PERF_LABEL`; measure a
   function, symbol, or explicit region instead.
7. **Every result gets a reading; the notebook gets a verdict.** After each
   result, one markdown cell, ≤2 sentences, citing the actual number. The
   last cell is the verdict.
8. **Self-contained and rerunnable.** Fresh kernel, top to bottom, relative
   paths only, no `/tmp/...`.
9. **Learn from studies/experiments** - Don't create a new study each time, iterate instead.
10. **Code checkout** - Ensure each code change, diff has assosicated hash so that it can be
    reporducable in the future.

## Notebook template

Build the notebook cell by cell in this order. Fill `<...>` from the real
workload and real output — never leave placeholders.

| Type | Cell                                                                                                         |
| ---- | ------------------------------------------------------------------------------------------------------------ |
| md   | # <study>: <prompt> - <mode> <target>                                                                        |
| code | `import perf, pandas as pd`                                                                                  |
| code | Agent model info (model, version)                                                                            |
| code | `perf.system.info()`                                                                                         |
| code | `perf.system.tune(profile="<mode>")`                                                                         |
| code | `perf.plot(perf.benchmark("<target>", event=["topdown-*"], groupby=["file", "name", "mode"]))`               |
| md   | `## Hypothesis` - up to 5 bullet points: bound, mechanism, predicted move, falsifier, expectations           |
| md   | `## Baseline`                                                                                                |
| code | `baseline = perf.benchmark("<target>", name="baseline", mode=["<mode>"], event=["<events>"])`                |
|      | `baseline`                                                                                                   |
| code | `perf.analyze("<target>")`                                                                                   |
| code | `perf.plot(baseline, groupby=["file", "name", "mode"])`                                                      |
| md   | `Summary: up to 5 bullet points`                                                                             |
| md   | `## Diff`                                                                                                    |
| code | `!git --no-pager diff -- <files...>`                                                                         |
| code | `%%writefile <name>.patch` (or `%%writefile <file>`)                                                         |
| code | `!patch -p1 < <name>.patch`                                                                                  |
| code | `!<build command with optimizations>`                                                                        |
| md   | `## Test`                                                                                                    |
| code | `!<project test command>`                                                                                    |
| md   | `## Benchmark`                                                                                               |
| code | `opt_<name> = perf.benchmark("<opt_<name> target>", name="opt_<name>", mode=["<mode>"], event=["<events>"])` |
| code | `df = pd.concat([baseline, opt_<name>])`                                                                     |
| code | `cmp = perf.compare(df, baseline="baseline")`                                                                |
| code | `cmp`                                                                                                        |
| code | `perf.plot(df, groupby=["file", "name", "mode"])`                                                            |                                                                                        |
| md   | `Summary: up to 5 bullet points`                                                                             |
| md   | `## Analyze`                                                                                                 |
| code | `mca = perf.analyze("<opt_<name> target>")`                                                                  |
|      | `mca`                                                                                                        |
| md   | `Summary: per-instruction, llvm-mca, ...`                                                                    |
| md   | `## Verify (ensure correlation)`                                                                             |
| code | `df = perf.profile(["<target:main>"], event=["<events>"], filter=["<target>"])`                              |
| code | `perf.plot(df, groupby=["file", "name", "mode"])`                                                            |
| md   | `Summary: up to 5 bullet points: result, accept/reject/stop/iterate`                                         |
| ...  | Optional: binary rewrite - `perf.optimize` → `perf.compare` → `perf.analyze` → `perf.profile`                |
| ...  | Optional: next experiment                                                                                    |

Notes:

- `<mode>`: latency, throughput or both (for profile both is performance)
- `<target>`: function or region taken directly from the binary (use [code markers](../../lib/README.md) only when functions or regions are insufficient).
- `<experiments>`: one or many experiments build on each other.
- `<events>`: use appropriate performance counters and metrics for the workload — e.g. `cycles`, `instructions`, `@ipc`, `@topdown`.
- `<data>`: when symbolic exploration is insufficient, synthesize `data={...}`.

## Before delivering

- The notebook runs top-to-bottom in a fresh kernel using only relative paths.
- Baseline is measured, not remembered; use `perf.compare` for the verdict.
- Compile commands include `-O3 -march=native` (or the project's optimization
  and architecture flags).
- No code markers in the final code.
- No scalar pin.
- No `display(`, `plt.`, `savefig`, `Image(`, `!perf`, `/tmp/`, or nested perf calls.
- Every code cell ≤12 lines with one perf call; every markdown cell ≤3 lines.
- Hypothesis precedes candidate benchmark; a Analysis with a real number follows each result; Verdict is last. Tests run and passed.

## Python API

This skill is Python-first: `import perf`. See [`src/README.md`](../../src/README.md#api).
