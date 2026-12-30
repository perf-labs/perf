---
name: perf-plot
description: "Chart saved or piped benchmark, profile, and analyze results with perf plot: ECDF, histogram, KDE, rug, box, violin, bar, point, scatter, line, and CFG charts, type layout grammar, x/y axes, grouping, filters, config overrides, and JSON output."
---

# Charting results with `perf plot`

`perf plot` visualizes **already collected** frames from `perf benchmark`,
`perf profile`, and `perf analyze` envelopes, piped command output, and result
tables. It does not measure runs or decide significance. Use [`view`](../perf-view/SKILL.md)
for tables/aggregation, [`compare`](../perf-compare/SKILL.md) for verdicts, and the
producing command skill for measurement semantics.

## Basic use

```sh
perf benchmark a.out:func -e cycles,instructions --json > bench.json
perf plot -- bench.json

# pipe directly from a producer
perf benchmark a.out:func | perf plot

# ECDF of a single metric; one line/group across the plot
perf plot -t ecdf -e cycles -g '' -- bench.json

# chart an analyze envelope as a control-flow graph (CFG)
perf analyze a.out:func --json > analyze.json
perf plot -t cfg -- analyze.json
perf analyze a.out:func -e address,size,assembly-intel | perf plot -t cfg

# emit the plotted records instead of drawing
perf plot --json -- bench.json
```

## Options

| Option                  | Meaning                                                                                                                                                                                       |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-e`, `--event SPEC`    | Metric/expression(s) to plot; each metric gets its own chart, with all groups/variants (baseline/challenger) combined on it (`auto/operations` expands to every measured event per operation) |
| `-x`, `--xaxis COL`     | X-axis column (default `time`); `data.*`/`config.*` columns are available per run                                                                                                             |
| `-y`, `--yaxis COL`     | Y-axis column, overriding the event (default: the event itself)                                                                                                                               |
| `-t`, `--type TYPE`     | Chart type(s) and layout (`auto`, `ecdf`, `hist`, `kde`, `rug`, `box`, `boxen`, `violin`, `strip`, `swarm`, `bar`, `point`, `scatter`, `line`, `cfg`)                                         |
| `-g`, `--group-by KEYS` | Grouping for hues; default `file,name,mode` plus config/data parameters; `-g ''` draws one series/scaling line                                                                                |
| `-f`, `--filter EXPR`   | Pandas query filter applied to rows (same syntax as `perf view`)                                                                                                                              |
| `--config CONFIG`       | Plot config JSON or perfconfig file, inline JSON, or `-` stdin (matplotlib style/rcParams, `backend`, `logx`/`logy`, figure options)                                                          |
| `--sort-by COLS`        | Sort plotted records by columns; `+`/`-` prefix sets ascending/descending (e.g. `--sort-by=-cycles,+name`)                                                                                    |
| `--json`                | Write plotted JSON records to stdout instead of drawing charts                                                                                                                                |
| `--output FILE`         | Write output to FILE instead of stdout (`-` means stdout)                                                                                                                                     |
| `-i`, `--interactive`   | Open IPython with `perf`, `df`, and `plt`                                                                                                                                                     |

Defaults come from `[plot]` in `src/perf/cfg.ini` (see
[`src/README.md`](../../../src/README.md)); `--config.KEY=VALUE` overrides a
key, and `--KEY=VALUE` is shorthand unless `KEY` is a native option (for
example `--backend=sixel`, `--logx=true`). `--json` writes the processed rows
used for plotting, which is useful to inspect inputs in non-graphical contexts.

## Chart types and layout grammar

`auto` (the default) chooses `cfg` for analyze rows with `address`, `size`, and
`assembly-intel`/`assembly-att` columns, `line` for scaling over an x-axis
parameter, and `ecdf` otherwise.

```sh
# compare distributions and categories
perf plot -t ecdf -e cycles -- bench.json
perf plot -t ecdf+hist -e cycles -- bench.json
perf plot -t ecdf,hist -e cycles -- bench.json
perf plot --type ecdf --type bar -e cycles -e instructions -- bench.json

# scaling over an input/config axis
perf benchmark a.out:func -e cycles --data.rsi='[1,2,4]' --json > scale.json
perf plot -t line -x data.rsi -y cycles -- scale.json

# per-group series, log axes, analytics
perf plot -t ecdf -e 'cycles/operations' -g 'name,mode' -- bench.json
perf plot -t kde --config.logx=true -e 'cycles/operations' -- bench.json
```

- `+` overlays chart types on the same axes (e.g. `-t ecdf+hist`; ECDF gets a
  secondary axis with `hist`/`kde`).
- `,` places chart types in separate axes in the same row (e.g. `-t ecdf,hist`).
- Repeated `-t` starts a new row (e.g. `-t ecdf -t hist`), and combinations
  work (`-t ecdf+hist+line -t bar`).
- Metrics from `-e` (comma-separated or repeated) are charted separately per
  metric; the same metric across groups/variants is combined on one chart. The
  default event is `auto/operations` over whatever events the data contains.
- `-t cfg` requires instruction rows with `address`, `size`, and
  `assembly-intel` or `assembly-att` columns; an analyze envelope contains
  these by default, while a narrowed pipe must include them.

Terminal rendering uses sixel when available, otherwise ASCII (if available) or
matplotlib; the interactive backend can be selected with plot config (for
example `--backend=ascii` or `--backend=sixel`). For saved image/SVG/PNG output
use the Python API `perf.plot(..., output=PATH)` (see
[`src/README.md#perfplot`](../../../src/README.md#perfplot)).

## Grouping, filtering, and inputs

```sh
perf plot -t bar -e cycles -g 'name,mode' -- bench.json
perf plot -t ecdf -e cycles --filter 'config.dcache == "cold"' -- bench.json
perf plot -t ecdf -e cycles -g '' --config.style=dark_background -- bench.json
```

- Grouping controls hues and series; `-g ''` produces a single line/series,
  useful for scaling plots over `data.*` or `config.*`.
- `-x`/`-y` accept columns present in the frame, including `data.*` and
  `config.*`; missing columns fail instead of silently plotting nothing.
- Event expressions and aliases follow the same rules as `perf view` (see
  [`view`](../perf-view/SKILL.md)); dependencies must be present in the input data.
- Analyze JSON defaults to CFG via `auto` when geometry/assembly columns are
  present; force `-t ecdf`/`-t hist` etc. when charting modeled costs
  (`latency`, `throughput`, ...) instead.

## Pitfalls

- **A chart is not a verdict.** Visual differences are not significance;
  report `perf compare` statistics and the mechanism instead.
- **Analyzing the wrong frame.** Benchmark/profile rows carry measured samples
  and config/data fields; analyze rows carry instruction fields and modeled
  columns. Pick an event/axis appropriate to the frame type.
- **CFG missing columns.** `-t cfg` fails or cannot draw without `address`,
  `size`, and assembly columns; keep them when filtering/selecting analyze
  output.
- **Terminal vs file output.** The CLI draws charts or emits JSON records to
  stdout; use `--output FILE` (or redirect with `>` for JSON/text) to save them.
  Use the Python API `perf.plot(..., output=...)` for image files, and do not
  assume sixel support.
- **Wrong layout grammar.** `+` overlays types, `,` separates columns in one
  row, and repeated `-t` starts a new row; check the rendered layout or use
  `--json` to inspect rows.
- **Overplotting/noisy series.** High-cardinality groups or many samples can
  obscure distributions; filter (`-f`) or group deliberately, and check the
  row/group selection with `perf view` before charting.

See [`bin/README.md`](../../../bin/README.md#perf-plot),
[`src/README.md`](../../../src/README.md), and
[`TUTORIAL.md`](../../../TUTORIAL.md).

## Python API

`perf.plot(...)`. See [`src/README.md`](../../../src/README.md#api).
