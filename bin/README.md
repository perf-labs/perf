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

Configuration, defaults, config-file layering, and config aliases are documented in
[Config reference](../src/README.md#config).

Targets are `FILE:SYMBOL`, `FILE:begin..end`, `FILE:LABEL` for assembly, or a raw
assembly snippet. `FILE` may be an executable, object, archive, or shared library. A
bare `FILE` is not a target; use `--list`.

Shared-library symbols and glibc indirect functions (`strlen`, `memcpy`, ...) resolve to
the implementation the loader installed. For a shared-library call target without
`--data`, perf-labs probes generic zero/pointer argument candidates (up to 16 on
x86-64, each in a short-lived forked child) until one returns, solely to select safe
inputs for exploration; return values, timing, and counters from the probe are
discarded. Analyzed snippets, executables, explicit-data targets, and
`disassemble`/`trace` modes never run the target. `perf benchmark` shares this
safe-input probe and also retries faulting measurement models with safe inputs.

## Common options

Options shared by most commands; see each command section for the supported subset.

| Option                | Meaning                                                                                                                                                        |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--json`              | write JSON to stdout instead of the table (default output; combine with `--output FILE` to save)                                                               |
| `--output FILE`       | write output (table, chart, or JSON) to FILE instead of stdout (`-` means stdout)                                                                              |
| `-i`, `--interactive` | IPython session with `df`                                                                                                                                      |
| `-e EVENT`            | events, columns, or expressions (comma-separated/repeatable)                                                                                                   |
| `-f FILTER`           | pandas query filter (`view`, `compare`, `plot`); `profile` uses `-f` for symbols                                                                               |
| `--list`              | list targets/functions instead of running (`benchmark`, `analyze`, `profile`, `optimize`)                                                                      |
| `-q`, `--quiet`       | hide the progress bar on stderr (shown by default on a terminal during benchmark/analyze/compare/optimize/profile, labelled `file:name@stage` (file optional)) |

`-e` is command-specific: `benchmark` and `profile` read events (a repeated `-e` is a
separate measurement; a comma keeps events in one measurement), while `analyze`, `view`,
`compare`, and `plot` accept columns and expressions such as `instructions/cycles`.
Wildcards like `topdown-*` expand.

## perf system

```sh
perf system info
perf system info -e cpu,core,L1d
perf system status --profile=latency
perf system status --profile=latency --profile.aslr=true
perf system status --json > current.json
perf system tune
perf system tune --dry-run --profile=powersave
perf system tune --profile=current.json
perf system test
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
`--cpu CPU` selects a CPU id or comma-separated CPU ids (for example
`--cpu 0` or `--cpu 0,1,2`; repeatable) and defaults to `[system] cpu = 0`.
Iteration and sample counts are not set by `perf system test`; they use the
benchmark defaults. The clock check compares against the effective
`scaling_max_freq`, so a host with turbo disabled is validated against its
non-turbo ceiling.

### Profiles

`performance`, `powersave`, `latency`, `throughput`. JSON profiles merge over the stock
settings; `--profile.KEY=VALUE` overrides any leaf.

```sh
perf system tune --profile=latency --profile.aslr=true --profile.cpu_frequency=max
```

Save current values before tuning:

```sh
perf system status --json > current.json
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
perf profile -f hot -f cold -e cycles,branch-misses --json --output p.json -- ./a.out
perf profile -f func -- ./a.out
perf profile -f hot_begin..hot_end -e cycles -- ./a.out
perf profile -f hot -e 'topdown-*' -- ./a.out
```

- Patches labels, functions, hex addresses, and `begin..end` regions with `rdpmc`/`rdtsc`
  detours; no recompilation and no syscall per hit. Endpoints accept
  `+OFFSET`/`-OFFSET`, e.g. `func..func+0x20`.
- `-e`, `-f`, and `--buffer-size` default from `[profile]` in `src/perf/cfg.ini`
  (the shipped event is `duration_time` via `rdtsc`; pass `-e cycles` for
  core-cycle counts, which requires user-space `rdpmc`). Repeat `-f` for several
  targets (`--list` without `-f` lists everything).
- A function target patches its entry and uses a shadow stack for returns.
- Hits record `tid`; group with `tid` or use `cycles/operations/threads`.
- `--buffer-size N` sets ring slots (default from `[profile] buffer-size`).

## perf benchmark

```sh
perf benchmark 'imul eax, 0' -e cycles
perf benchmark 'mov rax, [rdi]' --data.rdi=0x42000000000 '--data[0x42000000000]=123'
perf benchmark a.out:func -e cycles,instructions
perf benchmark a.out:hot_begin..hot_end
perf benchmark a.out:func..func+0x20
perf benchmark a.out:0x401000..0x401020
perf benchmark foo.s:label -m latency
perf benchmark /usr/bin/tree:main -m latency --argv /path/to/folder
perf benchmark /usr/lib/x86_64-linux-gnu/libstdc++.so.6:'std::__cxx11::basic_string<char, std::char_traits<char>, std::allocator<char> >::size() const'
```

| Option            | Meaning                                                        |
| ----------------- | -------------------------------------------------------------- |
| `-m MODE`         | `latency`, `throughput`, or both (default from perfconfig)     |
| `--backend`       | `loop` or `unroll`                                             |
| `--config ...`    | JSON/perfconfig file, inline JSON, `-` stdin, dotted overrides |
| `--data ...`      | JSON file/string plus dotted overrides                         |
| `--setup CODE`    | run once before the loop                                       |
| `--teardown CODE` | run once after the loop                                        |
| `--env KEY=VALUE` | environment variable for the target                            |
| `--debug`         | print config, solutions, data, assembly, and runs to stderr    |

### Modes

| Mode         | Reports                                                                   | Default backend |
| ------------ | ------------------------------------------------------------------------- | --------------- |
| `latency`    | one row per loop trip                                                     | `loop`          |
| `throughput` | one row per sample, minimum of whole-loop runs (mean for `unpredictable`) | `loop`          |

Throughput repeats the target `backend.loop.count` times per trip (from
`src/perf/cfg.ini`); `operations` includes that factor.

### Data

```sh
perf benchmark a.out:func --data.rdi=15
perf benchmark a.out:func --data.rdi='[1,3,5]'
perf benchmark 'mov rax, [rdi]' --data.rdi=0x42000000000 '--data[0x42000000000]=123'
perf benchmark a.out:func --data.rdi=0x42000000000 '--data[0x42000000000:]=hello'
```

```json
{
  "reg": {"rdi": 15, "rsi": [1, 2, 3]},
  "mem": {"0x42000000000": 123, "0x42000000000:": "hello"}
}
```

- Registers are 64-bit; `arg0`..`arg3` alias `rdi,rsi,rdx,rcx` (`arg4`/`arg5` map to
  harness-reserved `r8`/`r9` and cannot be set).
- Scalars are fixed; lists are sampled per iteration (`predictable` cycles,
  `unpredictable` randomizes).
- `--data[ADDR]=VALUE` writes one word; values inside the randomized stack or
  heap regions stay pinned across iterations.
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

Use `--argv` (repeatable) to pass target arguments. `FILE` becomes `argv[0]` unless
supplied; `argc`, `argv`, and `envp` follow the System V ABI. Use `--env KEY=VALUE`
(repeatable) for environment variables. This applies to benchmark and analyze entry
points.

```sh
perf benchmark /usr/bin/tree:main -m latency --argv /path/to/folder
perf benchmark a.out:main -m latency --env LANG=C.UTF-8 --argv /path/to/folder --argv --help
perf analyze /usr/bin/uname:main --argv -a
```

With `--argv`, `--data.rdi`, `--data.rsi`, and `--data.rdx` are refused because the ABI
sets them.

## perf analyze

```sh
perf analyze a.out:func
perf analyze a.out:func -e index,assembly-intel,latency
perf analyze a.out:func -e assembly-intel | llvm-mca
perf analyze a.out:func -e depth,assembly-intel
perf analyze a.out:func -e assembly-intel,source
perf analyze a.out:func -e assembly-intel,field-name,field-offset,field-size
perf analyze a.out:func -e assembly-intel -e latency
perf analyze a.out:func | perf view --filter 'latency > 4'
perf analyze a.out:func --json | perf view --filter '15 in `data.rdi`'
perf analyze a.out:func --config.mode=disassemble
perf analyze a.out:func --config.mode=trace
perf analyze a.out:func -- perf.data profile.json
```

- One row per instruction in flow order; `latency`/`throughput`/`uops`/`ports`
  are architecture models, not counters.
- `data.*` columns come from the same exploration as `perf benchmark`; for entry
  points, `--argv`/`--env` (or `--data.rdi/rsi/rdx`) concretize arguments.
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
- `inputs=`/`-- DATA` joins per-instruction counters (`perf.data`, analyze
  frames with `ip`/`address` plus counters) by address; benchmark/profile
  frames contribute only `file`/`name` identity, not counters.
- `assembly-intel` and `assembly-att` select the disassembly syntax. A lone
  assembly column is displayed with an `.intel_syntax` or `.att_syntax` header.
- `depth` is the branch nesting level (`0`, `1`, `2`, ...).
- Columns that never hold a value (for example `field-name` without DWARF data)
  are hidden from the table but remain in the DataFrame and `--json` output.
- With only an assembly event selected the table header is already
  `.intel_syntax` or `.att_syntax`, so the output is a valid `llvm-mca` script.
- `perf plot` requires `address`, `size`, and `assembly-intel` or
  `assembly-att` columns (from analyze output or JSON):
  `perf analyze a.out:func -e address,size,assembly-intel | perf plot`.
- Analyze output is also viewable on its own: `perf analyze a.out:func | perf view`
  renders the same table, and `perf analyze ... --json > analyze.json` followed by
  `perf view -- analyze.json` separates analysis from viewing. Add `-e` to `perf
  view` to select columns or evaluate an expression over the analyzed rows.

## perf compare

```sh
perf benchmark a.out:func -e cycles,instructions \
  -e branch-instructions,branch-misses -e cache-references,cache-misses \
  -n old --json > old.json
perf benchmark b.out:func -e cycles,instructions \
  -e branch-instructions,branch-misses -e cache-references,cache-misses \
  -n new --json > new.json
perf compare --baseline old -- old.json new.json
perf compare -e cycles/operations --baseline old -- old.json new.json
perf compare -e '@ipc,@branch-miss-rate,@cache-miss-rate' -- old.json new.json
perf compare --sort-by=diff -- old.json new.json
perf compare --sort-by=-p_adjusted -g mode,@config,data.* -- old.json new.json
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
perf analyze a.out:func -e assembly-intel --json > a.json
perf analyze b.out:func -e assembly-intel --json > b.json
perf compare -- a.json b.json
perf compare --json > verdict.json -- a.json b.json
perf compare --config.backend.explore.time_budget=2 -- a.json b.json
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
- `-o/--output-binary PATH` sets the optimized binary path; default is
  `EXEC.opt<EXT>` (`a.out` -> `a.opt.out`). `--output FILE` writes the report
  (table or `--json`) to FILE instead of stdout.
- Passes: `peephole`, `branch`, `layout`, `align` (default all).
- Progress tracks `collect`, `discover`, each selected pass, `verify`, and `write`.

## perf view

```sh
perf benchmark a.out:func -e cycles,instructions \
  -e branch-instructions,branch-misses -e cache-references,cache-misses \
  --data.arg0=15 --json > bench.json
perf view -- bench.json
perf view --stat p50,p99 -e cycles/instructions -- bench.json
perf view -e '@ipc/operations,@branch-miss-rate,@cache-miss-rate' \
  --stat min,median,p99 -- bench.json
perf view -e 'cycles/operations,instructions/operations,@ipc' \
  -g 'name,mode' --stat min,median,p99 --sort-by=-cycles/operations -- bench.json
perf view -e 'data*' -s '' -- bench.json
perf benchmark a.out:func | perf view
perf analyze a.out:func | perf view
perf analyze a.out:func --json > analyze.json
perf view -- analyze.json
perf view -e assembly-intel,latency -- analyze.json
perf view -e 'size/latency' -- analyze.json
```

Defaults: group by `file,name,mode` plus the standard config/data parameters;
aggregate with
`min,median,p10,p50,p90,p99,max`; show every measured event per operation
(`auto/operations`). Use `-s ''` for raw rows.
Analyze input is shown as the instruction table by default; `-e` selects columns or
evaluates expressions over the analyzed rows.
`--sort-by` sorts after aggregation by comma-separated columns; prefix a column with
`+` (ascending) or `-` (descending), or suffix it with `:asc`/`:desc`.

Event and metric aliases are documented in [Config reference](../src/README.md#config).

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
- Process memory (benchmark): `peak-rss` (`VmHWM`), `rss` (`VmRSS`),
  `peak-vsize` (`VmPeak`), `vsize` (`VmSize`), `rss-anon`, `rss-file`,
  `rss-shmem`, `vm-data`, `vm-stack`, `vm-exe`, `vm-lib`, `vm-pte`, `vm-swap`,
  `vm-lck`, `vm-pin`, `hugepages`. Values are bytes and report growth over the
  process baseline captured for the measurement; `peak-rss` resets the kernel
  high-water mark before every run so repeated runs/config sweeps do not
  accumulate earlier peaks. Memory events are benchmark-only and need no PMU.
  `@mem` expands to all process memory events.
- Raw `rXXXX` events and sysfs PMU events work.
- Modifiers: `:u`, `:k`, `:h`, `:G`, `:H`, `:p`/`:pp`/`:ppp`.
- `topdown-*` expands to the four top-down slots.

```sh
perf benchmark a.out:func -e cycles --event instructions
perf benchmark a.out:func -e peak-rss,rss
perf benchmark a.out:func -e 'topdown-*'
perf profile -f main -e 'topdown-*' -- ./a.out
```

## Output

Every command supports `--json` and `--output FILE`. Without `--output`, commands
write their normal output to stdout; `--output FILE` writes that same output
(table, chart, or JSON) to FILE (`--output -` means stdout). Shell redirection
such as `perf benchmark ... --json > bench.json` is equivalent for commands
whose targets do not write stdout; `perf profile --json --output profile.json
-- ./app` keeps the profiled program's stdout separate from the JSON file.
Without `--json`, commands print tables and write no result files. `perf
optimize -o/--output-binary PATH` writes the optimized binary. JSON envelopes
carry `config`, `data`, and `info` with every row; `config` includes every
parameter that produced the run as resolved scalars (for example,
`heap.size=auto` is a byte count and `native` alignments are byte values).

## linux-perf interop

`perf <command>` dispatches perf-labs subcommands (`system`, `profile`,
`benchmark`, `analyze`, `compare`, `view`, `plot`, `optimize`) to
`perf-<command>` and leaves linux-perf subcommands (`stat`, `record`, `report`,
`annotate`, `script`, `top`, `diff`, `mem`, `c2c`, `list`, …) to linux-perf.
Without linux-perf, call `perf-<command>` directly.

```sh
# whole-program counting, sampling, and attribution
taskset -c 0 perf stat -r 5 -e cycles:u,instructions:u,branch-misses:u -- ./a.out
taskset -c 0 perf record -g -F 999 -e cycles:u -o perf.data -- ./a.out
perf report -i perf.data --stdio --sort comm,dso,symbol --percent-limit 0.5
perf annotate -i perf.data --stdio -s func --source
perf script -i perf.data -F comm,pid,tid,time,period,event,ip,sym,dso

# join linux-perf samples with instruction rows or use them for hotness
perf analyze a.out:func -e index,address,size,assembly-intel,cycles -- perf.data
perf optimize a.out -- perf.data
```

`perf.data` parsing uses system `perf script` (found on `PATH`, then
`/usr/bin/perf`, `/usr/sbin/perf`). Joined sample weights are not normalized
cycle counts; unmapped samples are reported and left out. See
[skills/perf/perf-record/SKILL.md](../skills/perf/perf-record/SKILL.md),
[skills/perf/perf-report/SKILL.md](../skills/perf/perf-report/SKILL.md),
[skills/perf/perf-annotate/SKILL.md](../skills/perf/perf-annotate/SKILL.md),
[skills/perf/perf-stat/SKILL.md](../skills/perf/perf-stat/SKILL.md), and
[skills/README.md](../skills/README.md) for full workflows.

## Resources

- [linux-perf](https://perfwiki.github.io/main) - Linux perf documentation
- [ipython](https://ipython.org) - Interactive Python shell
- [matplotlib](https://matplotlib.org) - Python plotting library
- [markdown](https://en.wikipedia.org/wiki/Markdown) - Markdown markup language
- [json](https://en.wikipedia.org/wiki/JSON) - JSON data interchange format
- [sixel](https://en.wikipedia.org/wiki/Sixel) - Terminal graphics format
