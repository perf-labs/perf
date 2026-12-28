<!--
The MIT License (MIT)

Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
-->

# Config

The single source of defaults is the shipped [`etc/perfconfig`](perfconfig) file
(installed as `perf/perfconfig`). Do not duplicate default values in code, CLI
help, or docs: read them through `perf.cfg`.

## Layers and precedence

Config is merged key-by-key in this order (later wins):

1. installed `perfconfig` (`etc/perfconfig`)
2. the first local `.perfconfig` found by walking up from the current directory:
   the search stops at `$HOME` when the directory is under it (so files above
   home are never read); otherwise it walks to the filesystem root and then
   falls back to `~/.perfconfig`
3. explicit `--config FILE` (JSON object or perfconfig INI section; also
   inline JSON object or `-` for stdin; commands that accept it)
4. CLI flags and `--config.KEY=VALUE` overrides
5. Python API `config=` dict overrides

A local `.perfconfig` overrides the installed defaults key-by-key, and explicit
CLI or Python `config=` values override the file. Nested dicts merge key-by-key;
lists and scalars are replaced as whole values when overridden. Dotted
perfconfig keys such as `backend.explore.steps` or `layout.align` update only
that leaf; dotted keys inside list-backed containers (`code`, `stack`, `heap`,
`func`, `thread`) pin the first alternative and update the leaf.

`--config FILE` is distinct from `--config.KEY=VALUE`: the former takes a file
path (or inline JSON or `-` for stdin), the latter is a dotted override.
`--config FILE` auto-detects JSON by `.json` suffix or a leading `{`; otherwise
it parses the command's section from perfconfig INI syntax. Unknown config keys
are rejected. `--config.KEY=VALUE` values try JSON first (`null`, quoted
strings, arrays) and fall back to perfconfig shorthand (`cold,hot`,
`hit_rate:100`, `0x1000`).

## File format

`~/.perfconfig` and `.perfconfig` are INI files whose sections are command names:
`benchmark`, `analyze`, `optimize`, `view`, `plot`, `compare`, `system`, and
`profile`. Keys are unprefixed long option names or config keys (`event`, `mode`,
`stat`, `dcache`, `layout.align`).

```ini
[benchmark]
dcache = cold
backend.explore.time_budget = 5.0

[view]
stat = [min, median, p99]
```

Value syntax:

- `key = value` — scalar; dotted keys path into nested config objects.
- `key = [a, b, c]` — list.
- `key = (a, b)` — tuple.
- `key = {a: 1, b: true}` — dict.
- `true`/`false`, integers (including `0x...`), and floats are parsed by type;
  bare words are ordinary strings (`none` is a regular string).
- `#` and `;` start comments.
- A repeated key is injected repeatedly, like a repeated CLI flag.
- Keys starting with `config.` are not special in config files; use unprefixed
  names.

Config keys that match native CLI options set those options; remaining keys are
consumed as config overrides by the command implementation (or passed through
for `[system]` `profile.*` tuning overrides). Native options keep priority:
`perf benchmark --mode` is the benchmark mode, while `[analyze] mode` is the
analyze config key.

## CLI and Python parity

CLI flags and Python API config produce the same effective settings: both layer
over the same files and override keys the same way.

```sh
perf benchmark a.out:func --config.dcache=cold,hot
perf benchmark a.out:func --config.backend.explore.time_budget=5
perf benchmark a.out:func --config '{"dcache": "cold"}'
perf benchmark a.out:func --config - < config.json
perf analyze a.out:func --config.mode=trace
perf optimize a.out --config.layout.align=64 -- data/
perf compare --config.backend.explore.time_budget=2 -- a.json b.json
perf view -e @ipc --stat median -- bench.json
perf plot --config.logx=false -- bench.json
```

```py
import perf

perf.benchmark("a.out:func", config={"dcache": ["cold", "hot"]})
perf.analyze("a.out:func", config={"mode": "trace"})
perf.optimize("a.out", data="data/", config={"layout": {"align": 64}})
perf.compare(df, alpha=0.01, correction="bh")
perf.plot(df, config={"logx": False})
```

CLI shorthand: a leading `--KEY=VALUE` is rewritten to `--config.KEY=VALUE`
when `KEY` is not a native option, so `--dtlb=hot` equals
`--config.dtlb=hot`, and `--dcache.L1=hit_rate:100` equals
`--config.dcache.L1=hit_rate:100`. Native options always win.

## Sections and keys

Keys below are the accepted names; default values live only in
`etc/perfconfig`.

- Lines ending with `\` continue on the next line; leading indentation on the
  continuation is ignored. This keeps long aliases such as `@config` readable.

- `[benchmark]`: `event`, `mode`, `dcache`, `icache`, `dtlb`, `itlb`, `branch`,
  `code`, `stack`, `heap`, `func`, `thread`, `backend.*`.
  `dcache`/`icache`/`dtlb`/`itlb` accept `hot`, `warm`, `cool`, `cold`, or a
  hit-rate number. `code` supports `align` (`native` on architectures that
  define one, or an explicit power of two >= 1; `1` emits no padding; applies to
  snippets, labels, binary functions, and binary regions). `stack` supports
  `size` (bytes) and `align` (`native` or a power of two >= 1). `heap` supports
  `size` (`auto`, which grows to fit inferred input bounds with a 4 KiB
  fallback, or explicit bytes). `func` supports `align` (power of two >= 1) and
  `order` (`original`, `random`). Stack and heap are initialized with random
  data; explicit `--data[addr]=...` values in those regions are pinned.
  Resolved `config.*` values are always scalars: native alignments become byte
  values and `heap.size=auto` becomes the maximum heap bytes used.
  `thread` lists concurrent thread placements per alternative; `none` leaves
  `affinity` or `numa` unset. `backend` holds
  `loop.*`, `unroll.*`, `seed`, `samples`, `iterations.*`, `external.*`, and
  `explore.*`. Config keys a target cannot observe are pruned.
- `[analyze]`: `event`, `mode` (`auto`, `disassemble`, `trace`, `explore`),
  `arch` (`native` or a uops.info architecture/brand; no `auto`/`host` aliases),
  plus the benchmark keys above.
- `[compare]`: `event`, `group-by`, `sort-by` (default `-diff`), `alpha`,
  `correction` (`holm`, `bh`,
  `none`), `power`, `resamples`, `permutations`, and `backend.explore.*`.
- `[optimize]`: `opt`, `layout.align`, `layout.order`, `backend.explore.*`.
- `[view]`: `event`, `group-by`, `stat`.
- `[plot]`: `type`, `event` (default `auto/operations`), `group-by`, `backend`,
  `style`, `figure.figsize`, `logx`,
  `logy`, and matplotlib rcParams keys such as `axes.grid` and `grid.alpha`.
- `[profile]`: `buffer-size`, `event`, `filter`.
- `[system]`: `test` (path to the system test script, `{arch}` expands),
  `cpu` (CPU id or comma-separated CPU ids; default `0`), `json` (boolean;
  emit JSON to stdout), `output` (write output to a file instead of stdout),
  `profile` (default tuning profile name), and `profile.*` tuning overrides.
  `perf system test` accepts `--cpu <cpu>` to override the CPU list; it leaves
  the iteration and sample counts to the benchmark defaults.
- `backend.explore.steps|states|branches|time_budget`: symbolic exploration
  bounds for `benchmark`, `analyze`, `optimize`, and `compare`; `0` steps, states,
  branches, or `time_budget` are unlimited, otherwise `time_budget` is a time
  limit in seconds.
  Cache sizes are internal constants, not configuration.

## Aliases

Aliases are defined globally at the top of `etc/perfconfig` or a local
`.perfconfig` and are available on every CLI/Python entry point.

Event group aliases use Linux-perf-style `@name` syntax:

```ini
@core = cycles,instructions
@frontend = @core,branch-misses
@mem-events = peak-rss,rss

[benchmark]
event = @core
```

```sh
perf benchmark a.out:func -e @frontend
perf analyze a.out:func -e @asm
perf view -e @mem-events -- bench.json
```

Aliases can reference other aliases. A modifier applies to every expanded event,
so `@core:u` becomes `cycles:u,instructions:u`.

Metric aliases map a name to an expression and compose with each other and with
surrounding expressions:

```ini
@ipc = (instructions/cycles)
@branch-miss-rate = (branch-misses/branch-instructions)
@ipc-per-operation = (@ipc/operations)
```

```sh
perf view -e @ipc -- bench.json
perf compare -e @branch-miss-rate -- baseline.json challenger.json
perf view -e @ipc/operations -- bench.json
perf view -e '@ipc/operations,@branch-miss-rate,@cache-miss-rate' \
  --stat min,median,p99 -- bench.json
perf view -e '@ipc.clip(0, 1),@cpi.round(2)' --stat min,median,p90 -- bench.json
perf compare -e '@ipc,@branch-miss-rate,@cache-miss-rate' \
  --sort-by=diff -- baseline.json challenger.json
perf view -i -e '@ipc,@branch-miss-rate' -- bench.json
```

In the `-i` pandas shell, `df` has raw rows and evaluated event columns such as
`df["cycles"]` and `df["instructions"]`; compute with pandas directly:

```py
df.assign(ipc=df["instructions"] / df["cycles"]).groupby("name")["ipc"].median()
df.groupby(["name", "mode"])["cycles"].quantile([0.5, 0.9, 0.99])
df.query("config.branch == 'unpredictable'").groupby("name")["branch-misses"].median()
```

The shipped `perfconfig` defines event groups (`@hw`, `@sw`, `@core`, `@cache`,
`@branch`, `@memory`, `@mem`, `@tlb`, `@stalls`, `@topdown`), assembly shorthands
(`@asm`, `@asm-intel`, `@asm-att`), `@config` for the standard benchmark
parameters used by `group-by` defaults, and common metric aliases (`@ipc`,
`@cpi`, `@branch-miss-rate`, `@cache-miss-rate`, `@l1-dcache-miss-rate`,
`@llc-miss-rate`, `@dtlb-miss-rate`, `@itlb-miss-rate`, stall rates, and
per-operation rates).
