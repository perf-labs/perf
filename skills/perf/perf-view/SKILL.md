---
name: perf-view
description: "Reshape, filter, group, aggregate, and project saved or piped benchmark, profile, and analyze results with perf view: event expressions and metric aliases, group-by and stats, sorting, pandas filters, JSON output, and interactive df."
---

# Reshaping and aggregating results with `perf view`

`perf view` renders, filters, groups, and aggregates **already collected**
measurements: `perf benchmark`/`perf profile`/`perf analyze` JSON envelopes,
piped command output, result tables, and `perf.data`-derived frames. It never
runs a target or decides whether a change is significant. Use
[`plot`](../perf-plot/SKILL.md) for charts, [`compare`](../perf-compare/SKILL.md) for statistical or
equivalence verdicts, and the producing command skill for measurement details.

## Basic use

```sh
perf benchmark a.out:func -e cycles,instructions --json > bench.json
perf view -- bench.json

# project/compute a metric and summarize it
perf view --stat p50,p99 -e cycles/instructions -- bench.json

# summarize profile samples by marker/thread
perf view -e 'cycles/operations' -g 'name,tid' --stat median -- profile.json

# inspect an analyze envelope as an instruction table
perf analyze a.out:func --json > analyze.json
perf view -- analyze.json
perf view -e assembly-intel,latency -- analyze.json
perf view -e 'size/latency' -- analyze.json

# pipe directly from another command
perf benchmark a.out:func | perf view
perf analyze a.out:func | perf view
```

`perf view` accepts one or more paths after `--`, or reads a piped frame from
stdin. Without paths or stdin it looks for result data in the current
directory. Analyze input is rendered as the instruction table by default; `-e`
selects columns or evaluates expressions over instruction rows.
Benchmark/profile input is aggregated by default.

## Options

| Option                  | Meaning                                                                                                   |
| ----------------------- | --------------------------------------------------------------------------------------------------------- |
| `-e`, `--event SPEC`    | Columns/expressions to show/aggregate; comma-separated or repeated; `*` expands a pattern (e.g. `data*`)  |
| `-g`, `--group-by KEYS` | Pandas groupby keys; default `file,name,mode` plus config/data parameters; `config.*`/`data.*` expand     |
| `-f`, `--filter EXPR`   | Pandas query filter applied to rows, e.g. `--filter 'config.dcache == "cold"'`                            |
| `-s`, `--stat SPEC`     | Aggregation functions; default `min,median,p10,p50,p90,p99,max`; pass `''` for raw rows                   |
| `--sort-by COLS`        | Sort rows by comma-separated columns; `+`/`-` prefix sets ascending/descending (or suffix `:asc`/`:desc`) |
| `--json`                | Write JSON records to stdout instead of the table                                                         |
| `--output FILE`         | Write output to FILE instead of stdout (`-` means stdout)                                                 |
| `-i`, `--interactive`   | Open IPython with `perf` and the result frame `df`                                                        |

Defaults for `-e`, `-g`, and `-s` come from `[view]` in `src/perf/cfg.ini` (see
[`src/README.md`](../../../src/README.md)). Every name in `-e` must exist in
the data (or be a computable expression); missing events fail with the
available column list rather than producing an empty column.

## Expressions and aliases

Arithmetic expressions and metric aliases compose over available columns:

```sh
perf view -e 'cycles/operations,instructions/operations,@ipc' \
  -g 'name,mode' --stat min,median,p99 \
  --sort-by=-cycles/operations -- bench.json

perf view -e '@ipc,@branch-miss-rate,@cache-miss-rate' \
  --stat median -- bench.json

# aliases compose with pandas methods
perf view -e '@ipc.clip(0, 1)' -- bench.json

# analyze instruction expressions
perf view -e 'size/latency' -- analyze.json
```

- Metric aliases (`@ipc`, `@branch-miss-rate`, `@cache-miss-rate`, ...) are
  defined in `src/perf/cfg.ini`; see [`src/README.md`](../../../src/README.md#aliases).
  They evaluate only when the columns they reference are present in the data.
- `-e` names must match existing columns after expression evaluation; a
  missing dependency fails with `events not found in data: ...; available:
  ...`.
- `perf view` can compare a group's mean using `<group>.<metric>` syntax as
  shown by `perf view -h`; verify the group identifier in `df` first.

## Grouping, filtering, and sorting

```sh
# group by a swept config axis
perf view -e 'cycles/operations' -g 'config.dcache' \
  --stat min,median,p99 -- cache.json

# filter rows before/at load
perf view --filter 'config.dcache == "cold"' -- bench.json
perf view --filter 'data.rdi > 1' -- bench.json

# analyze pandas expressions over instruction fields
perf analyze a.out:func --json | perf view --filter 'latency > 0.5'
perf analyze a.out:func --json | perf view --filter '15 in `data.rdi`'
```

- `@config` in `-g` expands to the standard benchmark config columns; use
  `data.*` explicitly for all data columns (there is no `@data` event alias).
  `-g ''` disables grouping and yields raw rows.
- Benchmark/profile variant `name` labels can include a hash suffix (for
  example `fizz_buzz-2ccc5e82`); inspect `name` or filter on stable
  config/data/metric columns instead of assuming an exact bare name.
- `-s ''` disables aggregation and yields raw rows; combine with explicit `-e`
  columns such as `-e 'data*'` for per-run inputs.
- Grouping by config/data identity splits rows into separate groups; to compare
  baseline and challenger across those keys, use [`compare`](../perf-compare/SKILL.md) and
  its `-g` semantics instead of reading a view table as a verdict.
- `--sort-by` applies to the displayed/aggregated columns; prefix `+` or `-` for
  ascending/descending (e.g. `--sort-by=-cycles/operations` or
  `--sort-by=-name,+diff`). Quote the argument if it contains shell
  metacharacters. `-e auto/operations` expands to every event available in the
  data divided by `operations`.

## JSON output and interactive use

```sh
perf view --json --output summary.json -e cycles/operations --stat p50,p99 -- bench.json
perf view -i -- bench.json
```

`--json` writes the same records shown in the table to stdout; combine with
`--output FILE` (or redirect with `>`) to save a reusable JSON file. `-i` opens
IPython with `perf` and the current result frame as `df` for ad hoc pandas
analysis; changes in the interactive session are not written back to artifacts.

## Pitfalls

- **Not a verdict.** `perf view` tables, medians, and plots are observations.
  Use `perf compare` for significance/equivalence and report the compare
  fields.
- **Name mismatch.** Expressions/aliases fail if their referenced columns were
  not recorded or were renamed; collect the needed events or select existing
  columns using the error's available-column list.
- **Accidental aggregation or raw mixing.** Default grouping collapses samples
  by config/data identity; use `-g ''` or `-s ''` deliberately when raw rows are
  intended.
- **Null/missing means unread.** Missing counter values are not zero; report
  them as unknown and keep denominators (`operations`) with per-operation
  metrics.
- **Mixing analyze and benchmark columns.** Analyze rows carry instruction
  columns (`address`, `latency`, `throughput`, `data.*`, ...); benchmark rows
  carry measured counters and envelopes. Apply expressions appropriate to the
  frame type and confirm `perf view -h`/column availability.
- **Profile thread grouping.** For live multi-threaded profile data, group by
  `tid` when per-thread behavior matters rather than collapsing all threads.

See [`bin/README.md`](../../../bin/README.md#perf-view),
[`src/README.md`](../../../src/README.md), and
[`TUTORIAL.md`](../../../TUTORIAL.md).

## Python API

No perf-labs Python API; `perf view` is CLI-only.
See [`bin/README.md`](../../../bin/README.md).
