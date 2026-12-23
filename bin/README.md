# perf(1)

Symbolic benchmarking, profiling, and per-instruction analysis on x86-64 Linux.

## Synopsis

```sh
perf system info|status|tune|test [OPTIONS]
perf profile [OPTIONS] -- COMMAND ...
perf benchmark [CODE] [OPTIONS] [-- ARGS...]
perf compare [OPTIONS] [-- DATA ...]
perf analyze [CODE] [OPTIONS] [-- DATA ...]
perf optimize EXEC [OPTIONS] -- DATA ...
perf view [OPTIONS] [-- DATA ...]
perf plot [OPTIONS] [-- DATA ...]
```

Installed as `perf-<command>`. Linux `perf` dispatches to those binaries by name; the
examples below use `perf <command>`.

| Command          | Purpose                                        |
| ---------------- | ---------------------------------------------- |
| `perf system`    | inspect, tune, and validate the host           |
| `perf profile`   | trace labels and functions in a live process   |
| `perf benchmark` | measure snippets, symbols, regions, and labels |
| `perf compare`   | test whether two runs differ significantly     |
| `perf analyze`   | disassemble, model cost, and join counters     |
| `perf optimize`  | rewrite an ELF from measured hotness           |
| `perf view`      | aggregate saved or piped measurements          |
| `perf plot`      | chart measurements and control-flow graphs     |

Targets are `FILE:SYMBOL`, `FILE:begin..end`, `FILE:LABEL` for assembly, or a raw
assembly snippet. `FILE` may be an executable, object, archive, or shared library. A
bare `FILE` is not a target; use `--list`.

Shared-library symbols and glibc indirect functions (`strlen`, `memcpy`, ...) resolve to
the implementation the loader installed. Read-only library targets keep all explored
cases; stateful or writing targets without `--data` try generic scalar, pointer, format,
and locale candidates in a throwaway child and use the first one that returns. A library
target whose explored models fault during measurement is retried the same way.

## Common options

| Option                | Meaning                                                                                                                                   |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `--json [FILE]`       | JSON envelope to FILE, or to stdout without FILE                                                                                          |
| `-i`, `--interactive` | IPython session with `df`                                                                                                                 |
| `-e EVENT`            | columns, counters, or expressions (comma-separated/repeatable)                                                                            |
| `-f FILTER`           | pandas query filter                                                                                                                       |
| `--list`              | list targets/functions instead of running                                                                                                 |
| `-q`, `--quiet`       | hide the progress bar on stderr (shown by default on a terminal during benchmark/analyze/compare/optimize/profile, labelled `name/stage`) |

`-e` accepts expressions such as `instructions/cycles`. A repeated `-e` is a separate
measurement; a comma keeps events in one measurement. Wildcards like `topdown-*` expand.

Config overrides work with or without the `config.` prefix when the name is not a
native option: `--dtlb=hot` is `--config.dtlb=hot`, `--dcache.L1=hit_rate:100` is
`--config.dcache.L1=hit_rate:100`, and `--layout.align=64` is
`--config.layout.align=64`. Native options keep priority: `perf benchmark --mode` is the benchmark mode;
`mode` is an analyze-only config key.

## perf system

```sh
perf system info
perf system info -e cpu,core,L1d
perf system status --profile=latency
perf system status --profile=latency --profile.aslr=true
perf system status --json current.json
perf system tune
perf system tune --dry-run --profile=powersave
perf system tune --profile=current.json
perf system test --cpu 0 --config.iterations=50
```

### perf system info

CPU topology, pinned frequency, and cache sizes.

### perf system status

Checks a profile without writing; `status` is the value `tune` would set.
`--user` shows only settings available without sudo (never escalates).

### perf system tune

Applies `performance` by default; `--dry-run` shows the plan.
`--user` applies only settings available without sudo (never re-execs
through sudo and shows only user-available settings).

### perf system test

Runs architecture-specific known-answer checks; exits zero only when all pass.
The clock check compares against the effective `scaling_max_freq`, so a host
with turbo disabled is validated against its non-turbo ceiling.

### Profiles

`performance`, `powersave`, `latency`, `throughput`. JSON profiles merge over the stock
settings; `--profile.KEY=VALUE` overrides any leaf.

```sh
perf system tune --profile=latency --profile.aslr=true --profile.cpu_frequency=max
```

Save current values before tuning:

```sh
perf system status --json current.json
perf system tune --profile=latency
perf system tune --profile=current.json
```

Tunables include governor, EPP, CPU frequency, turbo/boost, SMT, ASLR, watchdogs,
NUMA balancing, THP/defrag, KSM, swappiness, perf limits, IRQ balance/affinity, and
read-only isolation checks (`isolcpus`, `rcu_nocbs`, `nohz_full`). Missing controls
report `unavailable` or `unsupported`.

## perf profile

```sh
perf profile --list -- ./a.out
perf profile -f hot -f cold -e cycles,branch-misses --json p.json -- ./a.out
perf profile -f func -- ./a.out
perf profile -f hot_begin..hot_end -e cycles -- ./a.out
perf profile -f hot -e 'topdown-*' -- ./a.out
```

- Patches labels, functions, hex addresses, and `begin..end` regions with `rdpmc`/`rdtsc`
  detours; no recompilation and no syscall per hit. Endpoints accept
  `+OFFSET`/`-OFFSET`, e.g. `func..func+0x20`.
- `-e` defaults to `duration_time` (`rdtsc`); pass `-e cycles` for core-cycle counts
  (requires user-space `rdpmc`).
- `-f` defaults to `main`; repeat it for several targets (`--list` without `-f`
  lists everything).
- A function target patches its entry and uses a shadow stack for returns.
- Hits record `tid`; group with `tid` or use `cycles/operations/threads`.
- `--buffer-size N` sets ring slots (default `65536`).

## perf benchmark

```sh
perf benchmark 'imul eax, 0' -e cycles
perf benchmark 'mov rax, [rdi]' --data.rdi=0x42000000000 '--data[0x42000000000]=123'
perf benchmark a.out:func -e cycles,instructions
perf benchmark a.out:hot_begin..hot_end
perf benchmark a.out:func..func+0x20
perf benchmark a.out:0x401000..0x401020
perf benchmark foo.s:label -m latency
perf benchmark /usr/bin/tree:main -m latency -- /path/to/folder
perf benchmark /usr/lib/x86_64-linux-gnu/libstdc++.so.6:'std::__cxx11::basic_string<char, std::char_traits<char>, std::allocator<char> >::size() const'
```

| Option            | Meaning                                                     |
| ----------------- | ----------------------------------------------------------- |
| `-m MODE`         | `latency`, `throughput`, or both (default: both)            |
| `--backend`       | `loop` or `unroll`                                          |
| `--config ...`    | JSON file plus dotted overrides                             |
| `--data ...`      | JSON file/string plus dotted overrides                      |
| `--setup CODE`    | run once before the loop                                    |
| `--teardown CODE` | run once after the loop                                     |
| `--env KEY=VALUE` | environment variable for the target                         |
| `--debug`         | print config, solutions, data, assembly, and runs to stderr |

### Modes

| Mode         | Reports                                                                   | Default backend |
| ------------ | ------------------------------------------------------------------------- | --------------- |
| `latency`    | one row per loop trip                                                     | `loop`          |
| `throughput` | one row per sample, minimum of whole-loop runs (mean for `unpredictable`) | `loop`          |

Throughput repeats the target `backend.loop.count` times per trip (default `16`);
`operations` includes that factor.

### Config

```sh
perf benchmark a.out:func --config.dcache=cold,hot
perf benchmark a.out:func --config.branch=predictable,unpredictable
perf benchmark a.out:func --config.stack.size=4096,8192 --config.stack.align=16,64
perf benchmark a.out:func --config.backend=loop,unroll
perf benchmark a.out:func --config.backend.iterations=1000 --config.backend.samples=20
perf benchmark a.out:func --config.backend.seed=123
perf benchmark a.out:func --config.thread.affinity=0
```

| Key                                                  | Meaning                                                                               |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `dcache`, `icache`, `dtlb`, `itlb`                   | cache/TLB residency: `hot`, `warm`, `cool`, `cold`, or `0..100`                       |
| `branch`                                             | `predictable`, `unpredictable`, bool, dict, or list                                   |
| `code`                                               | measured-code alignment (asm snippets and labels)                                     |
| `stack`                                              | `size`, `align`, `mode` (`random`, `zero`, `fixed`)                                   |
| `heap`                                               | `size`, `mode`                                                                        |
| `func`                                               | `align`, `order` (`native`, `random`) for binary functions                            |
| `thread`                                             | placement alternatives; each alternative is a list of concurrent threads              |
| `backend`                                            | `loop`, `unroll`, per-mode map, options, and `seed`/`samples`/`iterations`/`external` |
| `backend.external.lib`                               | model shared libraries with angr (default `true`)                                     |
| `backend.external.stdout`, `backend.external.stderr` | pass target output through                                                            |

`hot` = L1, `warm` = L2, `cool` = L3, `cold` = DRAM. A number is a hit-rate shorthand.
`backend.iterations` defaults to a `100..1_000_000` calibration window;
`backend.samples` defaults to `100`. Explicit `--backend`/`--config.backend` wins over
the `loop` default. Config keys that a target cannot observe are pruned.

Default config:

```json
{
  "branch": ["predictable", "unpredictable"],
  "dcache": ["hot", "warm", "cool", "cold"],
  "icache": ["hot", "cold"],
  "dtlb": ["hot", "cold"],
  "itlb": ["hot", "cold"],
  "code": [{"align": 1}, {"align": 16}],
  "stack": [{"size": "auto", "align": "auto", "mode": "random"}],
  "heap": [{"size": "auto", "mode": "random"}],
  "func": [{"align": 16, "order": "native"}],
  "thread": [[{"numa": null, "affinity": null, "priority": "normal"}]],
  "backend": {
    "loop": {"count": 16, "probes": 3, "runs": 10, "target": 0.01},
    "unroll": {"count": 5, "probes": 3, "runs": 10, "target": 0.01},
    "seed": 0,
    "samples": 100,
    "iterations": {"min": 100, "max": 1000000},
    "external": {"lib": true, "stdout": false, "stderr": false}
  }
}
```

### Data

```sh
perf benchmark a.out:func --data.rdi=15
perf benchmark a.out:func --data.rdi='[1,3,5]'
perf benchmark 'mov rax, [rdi]' --data.rdi=0x42000000000 '--data[0x42000000000]=123'
perf benchmark a.out:func --data.rdi=0x42000000000 '--data[0x42000000000:]=hello'
```

```json
{
  "regs": {"rdi": 15, "rsi": [1, 2, 3]},
  "mem": {"0x42000000000": 123, "0x42000000000:": "hello"}
}
```

- Registers are 64-bit; `arg0`..`arg5` alias `rdi,rsi,rdx,rcx,r8,r9`.
- Scalars are fixed; lists are sampled per iteration (`predictable` cycles,
  `unpredictable` randomizes).
- `--data[ADDR]=VALUE` writes one word.
- `--data[ADDR:]=BYTES` writes bytes from a string or byte list; string output renders as
  text in tables, groups, and plots.
- Harness-owned registers (`rsp`, `rip`, `r8`-`r10`, `flags`) cannot be set.
- Without `--data`, symbolic exploration finds inputs that reach each path.
  Scalar `--data` (for example `--data.rdi=1`) concretizes that register during
  exploration, so it follows only the matching path instead of expanding the full
  symbolic solution space.

```sh
perf benchmark 'mov al, [rdi]' --data.rdi=0x4200000000 '--data[0x4200000000:]=hello'
perf benchmark /usr/lib/x86_64-linux-gnu/libc.so.6:strlen --data.rdi=0x4200000000 '--data[0x4200000000:]=x1234'
```

### Program arguments

Everything after `--` is passed to the target. `FILE` becomes `argv[0]` unless supplied;
`argc`, `argv`, and `envp` follow the System V ABI.

```sh
perf benchmark /usr/bin/tree:main -m latency -- /path/to/folder
perf benchmark a.out:main -m latency --env LANG=C.UTF-8 -- /path/to/folder --help
```

With `--`, `--data.rdi`, `--data.rsi`, and `--data.rdx` are refused because the ABI sets
them.

## perf analyze

```sh
perf analyze a.out:func
perf analyze a.out:func -e index,assembly-intel,latency
perf analyze a.out:func -e assembly-intel | llvm-mca
perf analyze a.out:func -e depth,assembly-intel
perf analyze a.out:func -e assembly-intel,source
perf analyze a.out:func -e assembly-intel,field-name,field-offset,field-size
perf analyze a.out:func -e assembly-intel -e latency
perf analyze a.out:func --filter 'latency > 4'
perf analyze a.out:func --filter '15 in `data.rdi`'
perf analyze a.out:func --config.mode=disassemble
perf analyze a.out:func --config.mode=trace
perf analyze a.out:func -- per.data profile.json
```

- `--config.mode=auto|disassemble|trace|explore` selects the analysis work:
  `disassemble` lists the target bytes only, `trace` follows jumps and direct
  calls, and `explore` traces control flow then adds symbolic state and `data.*`
  columns. `auto` keeps exploration when the target has calls, branches, memory
  access, setup/teardown, or a faulting instruction, and otherwise skips it.
- One row per instruction in flow order; `latency`/`throughput`/`uops`/`ports`
  are [uops.info](https://uops.info) models, not counters. `--config.arch=SKX`
  selects the target microarchitecture by native name or brand alias
  (`haswell`, `alderlake`); `auto`/`native` detects the host. The XML is
  downloaded and cached on first use; unavailable entries stay blank.
- `data.*` columns come from the same exploration as `perf benchmark`.
- `field-name`, `field-offset` and `field-size` map a memory operand to the DWARF
  struct field it touches, e.g. `record.value`, `item->pair.second` or
  `catalog.items[1].pos.y`, with the field offset and declared size in bytes.
  They stay blank when the object carries no DWARF information or the operand
  cannot be tied to a field.
- `source` uses DWARF when available, otherwise the angr decompiler with the
  detected language, and is shown as a column. Use `source-debug` for DWARF and
  `source-decompile-c`, `source-decompile-go`, or `source-decompile-rust` to
  force a decompiler language (use `perf plot -t cfg` for the graph). Multiple
  source events can be combined as separate columns, and repeated `-e` flags
  are combined.
- `inputs=`/`-- DATA` joins benchmark, profile, or `perf.data` counters by address.
- `assembly-intel` and `assembly-att` select the disassembly syntax. A lone
  assembly column is displayed with an `.intel_syntax` or `.att_syntax` header.
- `depth` is the branch nesting level (`0`, `1`, `2`, ...).
- Columns that never hold a value (for example `field-name` without DWARF data)
  are hidden from the table but remain in the DataFrame and `--json` output.
- `--config.explore.steps|states|branches|timeout` bounds symbolic exploration
  for `benchmark`, `analyze`, `optimize`, and `compare` (defaults and upper
  limits: `steps` 4096, `states` 512, `branches` 128, `timeout` 30.0s); values
  above those limits fail validation. The `*_max` cache keys (`projects_max`,
  `explore_cache_max`, `solve_cache_max`, `static_table_cache_max`) bound shared
  caches. All are configurable via config file or CLI.
- With only an assembly event selected the table header is already
  `.intel_syntax` or `.att_syntax`, so the output is a valid `llvm-mca` script.
- `perf plot` requires `address`, `size`, and `assembly-intel` or
  `assembly-att` columns (from analyze output or JSON):
  `perf analyze a.out:func -e address,size,assembly-intel | perf plot`.
- Analyze output is also viewable on its own: `perf analyze a.out:func | perf view`
  renders the same table, and `perf analyze ... --json analyze.json` followed by
  `perf view -- analyze.json` separates analysis from viewing. Add `-e` to `perf
  view` to select columns or evaluate an expression over the analyzed rows.

## perf compare

```sh
perf benchmark a.out:func -e cycles --json old.json
perf benchmark b.out:func -e cycles --json new.json
perf compare -- old.json new.json
perf compare -e cycles/operations --baseline old -- old.json new.json
perf compare -e '@ipc,@branch-miss-rate,@cache-miss-rate' -- old.json new.json
perf compare --sort-by=diff -- old.json new.json
perf compare --sort-by=-p_adjusted -g mode,@config,@data -- old.json new.json
perf compare --alpha 0.05 --correction holm -- old.json new.json
perf compare --filter "mode == 'latency'" -- old.json new.json
```

Welch t-tests (mean and geometric mean), permutation tests, and BCa bootstrap intervals.
The verdict uses the intersection-union rule: every finite p-value must reject.
`p_adjusted` applies `holm` (default), `bh`, or `none`. Runs match on the
`-g/--group-by` keys (default `mode` plus the standard config/data parameters),
not on name or binary.
`diff < 0` means the challenger is faster. `--sort-by` sorts the verdict table and
JSON records by comma-separated columns (`diff`, `p_adjusted`, `event`, `challenger`,
...); prefix a column with `-` or suffix it with `:desc` for descending.

Progress tracks `prepare`, `compare`, and `adjust`.

Analyze outputs are compared by proof, not statistics:

```sh
perf analyze a.out:func -e assembly-intel --json a.json
perf analyze b.out:func -e assembly-intel --json b.json
perf compare -- a.json b.json
perf compare --json verdict.json -- a.json b.json
perf compare --config.explore.timeout=2 -- a.json b.json
```

The two `analyze --json` envelopes are decoded to bytes (or assembly) and
`perf.mca.prove` checks that every path has the same registers, flags,
vectors, and memory. The table reports `equivalent`/`proven`/`status`/`reason`;
`--json` writes the same verdict records.

## perf optimize

```sh
perf optimize a.out -- data/
perf optimize a.out -o b.out --opt peephole,branch -- data/
perf optimize a.out -o b.out --opt layout --config.layout.align=64 -- data/
perf optimize a.out --dry-run -- data/
perf optimize a.out --list --json -- data/
```

- Requires data from benchmark/profile/analyze JSON, a directory of results, or
  `perf.data`.
- `peephole` and `branch` preserve function size.
- `layout`/`align` reorder functions and fix references; non-PIE and unsafe images keep
  their original layout.
- Output defaults to `EXEC.opt<EXT>` (`a.out` -> `a.opt.out`).
- Passes: `peephole`, `branch`, `layout`, `align` (default all).
- Progress tracks `collect`, `discover`, each selected pass, `verify`, and `write`.

## perf view

```sh
perf benchmark a.out:func -e cycles,instructions --json bench.json
perf view -- bench.json
perf view --stat p50,p99 -e cycles/instructions -- bench.json
perf view -e '@ipc/operations,@branch-miss-rate,@cache-miss-rate' \
  --stat min,median,p99 -- bench.json
perf view -e 'cycles/operations,instructions/operations,@ipc' \
  -g 'name,mode' --stat min,median,p99 --sort-by=-cycles/operations -- bench.json
perf view -e 'data*' -s '' -- bench.json
perf benchmark a.out:func | perf view
perf analyze a.out:func | perf view
perf analyze a.out:func --json analyze.json
perf view -- analyze.json
perf view -e assembly-intel,latency -- analyze.json
perf view -e 'size/latency' -- analyze.json
```

Defaults: group by `file,name,mode` plus the standard config/data parameters;
aggregate with
`min,median,p10,p50,p90,p99,max`; show per-operation duration. Use `-s ''` for raw rows.
Analyze input is shown as the instruction table by default; `-e` selects columns or
evaluates expressions over the analyzed rows.
`--sort-by` sorts after aggregation by comma-separated columns; prefix a column with
`-` or suffix it with `:desc` for descending.

Metric aliases compose inside `-e` expressions and with pandas calls:

```sh
perf benchmark a.out:func -m latency,throughput \
  -e cycles,instructions,branch-instructions,branch-misses,cache-references,cache-misses \
  --config.branch=predictable,unpredictable --config.dcache=hot,cold --json bench.json
perf view -e '@ipc/operations,@branch-miss-rate,@cache-miss-rate' \
  -g 'file,name,mode,config.branch,config.dcache' --stat min,median,p90,p99 -- bench.json
perf view -e '@ipc.clip(0, 1),@cpi.round(2)' --stat min,median -- bench.json
perf view -i -e '@ipc,@branch-miss-rate,@cycles-per-operation' -- bench.json
```

In the `-i` pandas shell, `df` is the row frame (with evaluated event columns):

```py
df.groupby(["name", "mode"])["cycles"].quantile([0.5, 0.9, 0.99])
(df["instructions"] / df["cycles"]).groupby(df["name"]).median()
df.query("config.branch == 'unpredictable'")[["cycles", "instructions"]].median()
df.assign(cycles_per_op=df["cycles"] / df["operations"]).groupby("name")[
    "cycles_per_op"
].median()
```

`perf compare -i` gives the sorted verdict frame:

```py
df[df.significant][["event", "challenger", "diff", "p_adjusted"]]
df.sort_values("diff")[["event", "challenger", "diff", "p_adjusted"]]
```

## perf plot

```sh
perf plot -- bench.json
perf plot --config.backend=window -- bench.json
perf plot --type ecdf --type bar -e cycles -e instructions -- bench.json
perf benchmark a.out:func | perf plot
perf analyze a.out:func | perf plot -t cfg
perf analyze a.out:func -e address,size,assembly-intel | perf plot -t cfg
perf plot -t cfg -- analyze.json
perf plot -t ecdf -e cycles -g '' -- bench.json
```

Chart types: `auto`, `ecdf`, `hist`, `kde`, `rug`, `box`, `boxen`, `violin`, `strip`,
`swarm`, `bar`, `point`, `scatter`, `line`, `cfg`. `auto` chooses `cfg`, `line`, or
`ecdf`. Overlaying `ecdf` with `hist` or `kde` draws the ECDF on a secondary right-hand
axis so both scales stay readable. ECDF charts draw dotted vertical lines at each
group's min, median, and max and label their values at the top of the chart.
Combine types generically: `+` overlays on the
same axes (`-t ecdf+hist`), `,` puts separate axes side-by-side in the same row
(`-t ecdf,hist`), repeated `-t` starts a new row (`-t ecdf -t hist`), and any
combination works (`-t ecdf+hist+line -t bar`). Terminal output uses sixel when
available, otherwise ASCII or matplotlib.

## Events

- Core: `cycles`, `instructions`, `cache-references`, `cache-misses`,
  `branch-instructions`, `branch-misses`, `bus-cycles`, `ref-cycles`,
  `stalled-cycles-frontend`, `stalled-cycles-backend`.
- Cache/TLB: `L1-dcache-*`, `L1-icache-*`, `LLC-*`, `dTLB-*`, `iTLB-*`,
  `branch-*`, `node-*`.
- Software/aliases: `duration_time` (default for `benchmark` and `profile`; `rdtsc`),
  `idle-cycles-frontend`, `idle-cycles-backend`.
- Raw `rXXXX` events and sysfs PMU events work.
- Modifiers: `:u`, `:k`, `:h`, `:G`, `:H`, `:p`/`:pp`/`:ppp`.
- `topdown-*` expands to the four top-down slots.

```sh
perf benchmark a.out:func -e cycles --event instructions
perf benchmark a.out:func -e 'topdown-*'
perf profile -f main -e 'topdown-*' -- ./a.out
```

## Output

Every command supports `--json [FILE]`. Without `--json`, commands print tables and write
no files. `--json` writes to stdout; `--json FILE` writes that file. `perf optimize
--output PATH` writes the optimized binary. JSON envelopes carry `config`, `data`, and
`info` with every row; `config` includes every parameter that produced the run, with
`auto` expanded to the effective value (for example, `stack.size` and `heap.size` are
byte counts).

## .perfconfig

The nearest `.perfconfig` from the current directory up to the home directory is read.
Sections are command names: `benchmark`, `analyze`, `optimize`, `view`, `plot`, `compare`,
`system`, `profile`. Config keys use their unprefixed names (`dcache`, `mode`,
`layout.align`).

```ini
[benchmark]
mode = latency,throughput
event = duration_time
dcache = cold
explore.steps = 4096
explore.states = 512
explore.branches = 128
explore.timeout = 30.0

[analyze]
mode = auto
event = index,address,encoding,size,latency,throughput,uops,ports,depth,assembly-intel,data.*,field.*,source
explore.steps = 4096
explore.states = 512
explore.branches = 128
explore.timeout = 30.0

[compare]
event = duration_time/operations
group-by = mode,@config,@data
alpha = 0.05

[optimize]
opt = peephole,branch,layout,align
layout.align = 64
explore.steps = 4096
explore.states = 512
explore.branches = 128
explore.timeout = 30.0

[view]
stat = min,median,p10,p50,p90,p99,max

[plot]
type = auto
group-by = file,name,mode,@config,@data
logx = true
```

Keys are long options without `--`; dotted overrides are accepted. A repeated key is
injected repeatedly, like a repeated CLI flag. Explicit CLI flags win. `#` and `;` start
comments. Flag booleans accept `true`/`false`.

Event group aliases use the Linux-perf-style `@name` syntax. Define them globally at
the top of the file, then use them in config values or on the command line:

```ini
@core = cycles,instructions
@frontend = @core,branch-misses
@mem = cache-references,cache-misses

[benchmark]
event = @core
```

```sh
perf benchmark a.out:func -e @frontend
perf analyze a.out:func -e @asm
perf view -e @mem -- bench.json
```

Aliases can reference other aliases. A modifier applies to every expanded event, so
`@core:u` becomes `cycles:u,instructions:u`.

Metric aliases also use the `@name` syntax and map a name to an expression, so they
compose with each other and with surrounding expressions:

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

The shipped `.perfconfig` defines
`@core`, `@cache`, `@branch`, `@memory`, `@tlb`, `@stalls`, `@topdown`, `@hw`,
`@sw`, `@config`, and the assembly shorthands `@asm`/`@asm-intel` and
`@asm-att`. `@config` expands to the standard benchmark
parameters used by `group-by` defaults and the benchmark DataFrame output. It also
defines common metrics such as `@ipc`, `@cpi`, `@branch-miss-rate`,
`@cache-miss-rate`, `@l1-dcache-miss-rate`, `@llc-miss-rate`, `@dtlb-miss-rate`,
`@itlb-miss-rate`, and stall/per-operation rates.

## Resources

- [linux-perf](https://perfwiki.github.io/main) - Linux perf documentation
- [ipython](https://ipython.org) - Interactive Python shell
- [matplotlib](https://matplotlib.org) - Python plotting library
- [markdown](https://en.wikipedia.org/wiki/Markdown) - Markdown markup language
- [json](https://en.wikipedia.org/wiki/JSON) - JSON data interchange format
- [sixel](https://en.wikipedia.org/wiki/Sixel) - Terminal graphics format
