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

## Architecture

`import perf` is the public API.
Every module declares its exports in a sorted `__all__`; helper names are
private and prefixed with `_`. The `bin/` layer parses arguments, prints tables,
and writes JSON; most behavior lives in `src/perf/`.

```mermaid
flowchart TD
    cli["bin/ - argument parsing and formatting"] --> api["perf - src/perf/"]
    api --> bench["bench.py<br/>harness / measure / rdpmc"]
    api --> mca["mca.py<br/>analyze / prove / explore / solve / disassemble / decompile"]
    api --> opt["opt.py<br/>hotness / optimize"]
    api --> prof["prof.py<br/>ptrace"]
    api --> cmp["cmp.py<br/>compare / statistical tests"]
    api --> plot["plt.py<br/>sixel / matplotlib"]
    api --> data["data.py<br/>perf.data"]
    api --> cfg["cfg.py<br/>config"]
    api --> sysmod["sys.py<br/>system profiles / tune / test"]
    api --> pmc["pmc.py<br/>events, paging, JIT, process primitives"]
    bench --> mca
    bench --> pmc
    bench --> cfg
    bench --> arch["arch/x86_64<br/>asm, cache/TLB, optimizer"]
    bench --> elf["elf.py<br/>map, relocate, run"]
    bench --> data
    mca --> bench
    mca --> pmc
    mca --> arch
    mca --> elf
    mca --> data
    mca --> dbg["dwarf.py<br/>DWARF fields / source lines"]
    plot --> bench
    plot --> cfg
    plot --> cmp
    plot --> data
    data --> cfg
    prof --> pmc
    prof --> arch
    prof --> elf
    prof --> bench
    opt --> arch
    opt --> cfg
    sysmod --> cfg
```


| Module                    | Owns                                                         |
| ------------------------- | ------------------------------------------------------------ |
| `arch/x86_64/__init__.py` | x86-64 instruction/cost/asm model                            |
| `bench.py`                | defaults, validation, config expansion, harness, measurement |
| `mca.py`                  | symbolic exploration, solving, disassembly                   |
| `pmc.py`                  | perf events, paging, JIT, process primitives                 |
| `sys.py`                  | system profiles, tuning, system tests                        |
| `elf.py`                  | ELF mapping, relocation, execution                           |
| `dwarf.py`                | DWARF fields, source lines, debug-info detection             |
| `cmp.py`                  | compare / statistical tests                                  |
| `opt.py`                  | hotness / optimize                                           |
| `prof.py`                 | ptrace profiling                                             |

Benchmark pipeline:

1. Expand `config x mode` combinations.
2. Map the ELF, apply relocations, lay out the stack.
3. Explore with angr to find inputs for each path.
4. Synthesize per-iteration registers and memory.
5. Build the harness loop: steering, priming, counters, guard.
6. Assemble, map, and run the target once in a child.
7. Refuse runs that fault, exit, replace the process, or never return.
8. Collect overhead and real runs, then combine records.

`analyze` reuses exploration and disassembles instead of measuring. `profile` patches a
live process without a harness. `compare`, `plot`, and `view` consume the DataFrame the
other commands produce.

## Command map

| Command     | Python entry point | Responsibility                           |
| ----------- | ------------------ | ---------------------------------------- |
| `benchmark` | `perf.benchmark`   | explore, synthesize inputs, JIT, measure |
| `analyze`   | `perf.analyze`     | explore and disassemble; modeled cost    |
| `optimize`  | `perf.optimize`    | hotness-guided ELF rewrites              |
| `profile`   | `perf.profile`     | live ptrace + rdpmc detours              |
| `compare`   | `perf.compare`     | Welch, bootstrap, permutation tests      |
| `plot`      | `perf.plot`        | sixel/ASCII/matplotlib charts and CFGs   |
| `view`      | CLI only           | reshape and aggregate a DataFrame        |
| `system`    | `perf.system.*`    | CPU info, tuning, known-answer checks    |

## Notes

### benchmark

- `mode` defaults to both `latency` and `throughput`.
- A transient Rich progress bar on stderr (`file:name@mode`, or `name@mode` when there is no file, removed when done) tracks the `mode x config` combinations until the result frame is built; on by default only on a terminal (`quiet=True`/`--quiet` disables it), so piped/JSON output stays clean.
- A latency frame has one row per loop trip. A throughput frame has one row per sample,
  the minimum of `backend.<name>.runs` whole-loop runs (the mean for `unpredictable`
  branch runs).
- Read `cycles/operations` for per-operation cost.
- Process memory events such as `peak-rss` and `rss` report bytes above the
  measurement baseline and are non-accumulating across runs/config sweeps.
- Targets that cannot observe an axis skip it: no branches drops `branch`, no memory
  drops `dcache`/`dtlb`. Explicit `data` keeps them.
- Non-PIE executables are refused when they cannot be mapped safely.
- Shared libraries and glibc indirect functions resolve to the loaded implementation.
  Read-only targets without calls keep all explored cases; without `data`, call-heavy
  targets try zero/pointer argument candidates in a forked child before exploration,
  and no-state or writing targets try them after exploration. A model that faults
  during measurement is retried the same way.

### analyze

- A transient progress bar on stderr (`file:name@stage`, or `name@stage` when there is no file, removed when done) tracks the required stages (`disassemble`/`trace`, `explore`, `debug`, `fields`, `decompile`) through result assembly; `quiet=True`/`--quiet` disables it.
- One row per instruction; `latency`/`throughput`/`uops`/`ports` come from
  [uops.info](https://uops.info), not counters. `config.arch` selects the target
  microarchitecture by native name or brand alias (default: detect the host,
  e.g. `--config.arch=SKX` or `--config.arch=haswell`).
- `[analyze] mode` defaults from `src/perf/cfg.ini`. `disassemble` lists target
  bytes only, `trace` follows jumps and direct calls, and `explore` traces
  control flow then performs symbolic exploration. `auto` explores only when
  the target has calls, branches, memory access, setup/teardown, or a faulting
  instruction.
- Default columns come from `[analyze] event` in `src/perf/cfg.ini`.
- `event=["assembly-intel"]` or `event=["assembly-att"]` selects the syntax;
  a lone assembly column is displayed with an `.intel_syntax` or `.att_syntax`
  header.
- `depth` is the branch nesting level (`0`, `1`, `2`, ...).
- Table output hides columns that are empty for every row; the DataFrame and
  JSON output keep them.
- `event=["source"]` adds a source column; repeated events and multiple source
  events are combined, with each source event in its own column.
- `event=["field-name", "field-offset", "field-size"]` names the DWARF struct
  field a memory operand touches, with its byte offset and declared size.
- `source` picks DWARF when readable, otherwise decompiles with the detected
  language. `source-debug`, `source-decompile-c`, `source-decompile-go`, and
  `source-decompile-rust` force one backend.
- `inputs=` joins per-instruction frames (`perf.data`, analyze frames with
  `ip`/`address` plus counters) by address; benchmark/profile frames
  contribute only `file`/`name` identity, not counters.

### prove

- `prove(left, right)` symbolically explores two asm snippets from the same
  initial machine state and proves that every path has the same registers,
  flags, vector registers, and memory effects.
- Inputs are symbolic by default. Pass `data={"reg": ..., "mem": ...}` to
  constrain them, `flags=False`/`vectors=False` to narrow the observable state,
  and `base=` for `bytes` inputs.
- The result is truthy only when equivalence is proven. A counterexample model
  is available in `result.counterexample`, and inconclusive runs report
  `result.status == "inconclusive"`. When exploration exhausts a budget, the
  result also names it in `result.exhausted` (with the effective limits in
  `result.budget`) and `result.reason`/`result.hint` suggest the fix: increase
  that `backend.explore.*` budget, or concretize scalar/memory inputs to limit
  the explored solution space.

### optimize

- A transient progress bar on stderr (`file@stage`) tracks `collect`, `discover`, the selected `peephole`/`branch`/`layout` passes, `verify`, and `write` through result assembly; `quiet=True`/`--quiet` disables it.
- Passes: `peephole`, `branch`, `layout`, `align`.
- Data is required; missing or unusable data raises an error.
- Peephole/branch keep function size. Each changed function is proven
  equivalent to its original with symbolic exploration before it is kept;
  unproven rewrites fall back to the original bytes.
- Layout/align move whole functions and fix references.
- Non-PIE binaries and unsafe images keep their original layout.
- Output defaults to `EXEC.opt<EXT>`.

### profile

- A transient progress bar on stderr (`file@stage`) tracks `resolve`, `setup`, and `patch` before the tracked app runs, then closes before releasing it; `quiet=True`/`--quiet` disables it.
- Starts under `ptrace`, patches tracked addresses, and records `rdpmc`/`rdtsc` samples
  through a shared ring buffer; pairing hits produces the deltas.
- Targets are labels, functions, hex addresses, or `begin..end` regions; endpoints
  accept `+OFFSET`/`-OFFSET`, e.g. `func..func+0x20`.
- Before forking, each patched target is validated to lie in an executable
  segment of the main executable and on an instruction boundary; non-code and
  mid-instruction addresses are rejected.
- Targets default from `[profile] filter` in `src/perf/cfg.ini`; pass
  `-f`/`filter=` to track other symbols.
- The JSON envelope is in `df.attrs["payload"]`.

### view and plot

- `view` reshapes and aggregates; `plot` charts.
- `view` and `compare` accept `--sort-by` columns (comma-separated; `-` prefix or
  `:desc` suffix for descending).
- Terminal output uses sixel, else ASCII, else matplotlib (Agg when writing a file).
- `config={"backend": "window"}` opens a GUI backend.
- `type=["cfg"]` draws a control-flow graph from analyze rows with `address`,
  `size`, and `assembly-intel` or `assembly-att` columns.
- `type=["auto"]` chooses `cfg`, `line`, or `ecdf` from the data.
- `ecdf` charts draw dotted vertical min, median, and max lines per group, with
  their values labelled at the top.
- `type=["hist+ecdf"]` overlays both on the same axes; the ECDF uses a
  secondary right-hand axis. Use `+` to overlay, `,` for side-by-side axes in
  the same row (`["ecdf,hist"]`), and repeated list items for new rows
  (`[["ecdf"], ["hist"]]` or `["ecdf", "hist"]`). Any combination works, e.g.
  `["ecdf+hist+line", "bar"]`.

### compare

- A transient progress bar on stderr (`compare@stage`) tracks `prepare`, `diff`, and `adjust` through result assembly; `quiet=True`/`--quiet` disables it.
- Welch t-tests on the mean and geometric mean, plus permutation tests.
- `p_value` is the maximum of the finite tests; `p_adjusted` applies `holm`, `bh`, or
  `none`.
- `ci_low`/`ci_high` are BCa bootstrap intervals; `n_required` is the per-side count for
  80% power.
- Runs match on `mode` and every `data.*` and `config.*` value, not on name or
  binary.
- Untestable groups stay as `inconclusive` rows with `NaN` statistics.

### system

- `info`: CPU topology from sysfs.
- `status`: tuning values for a profile without writing.
- `tune`: apply `performance`, `powersave`, `latency`, `throughput`, or a JSON profile.
- `test`: known-answer checks; `attrs["ok"]` is true only when all pass.
- `status --json --output current.json` (or `status --json > current.json`) captures current values so `tune --profile=FILE` restores them.

# API

```py
import pandas as pd
import perf

old = perf.benchmark("a.old:func", name="old", mode=["latency"], event=["cycles"])
new = perf.benchmark("a.new:func", name="new", mode=["latency"], event=["cycles"])

disasm = perf.analyze("a.new:func", inputs=new)
perf.compare(pd.concat([old, new]), baseline="old")
perf.plot(new, type=["ecdf"], event=["cycles"])
```

| API              | Purpose                                       |
| ---------------- | --------------------------------------------- |
| `perf.benchmark` | measure a snippet, function, or region        |
| `perf.analyze`   | disassemble, model cost, join measurements    |
| `perf.prove`     | prove two snippets equivalent symbolically    |
| `perf.profile`   | trace labels and functions in a live process  |
| `perf.compare`   | test whether result sets differ significantly |
| `perf.optimize`  | rewrite an ELF using measured hotness         |
| `perf.plot`      | plot frames and control-flow graphs           |
| `perf.system`    | inspect, tune, and validate the host          |
| `perf.info`      | read ELF metadata and CPU information         |
| `perf.data` | read and query benchmark/profile data         |

- `perf.benchmark` frames are indexed by `file`, `name`, and `mode`.
- Other frames use a row index.
- Inputs and metadata live in `df.attrs` (`config`, `data`, `info`, `payload`, `debug`,
  `decompile`).
- Benchmark frames provide `df.to_json()` for the complete envelope, with
  `info.cpu`, `info.hostname`, and the current `info.system` status.

## Shared arguments

### target

```py
{"asm": "mov eax, 42"}
{"file": "a.out", "symbol": "func"}
{"file": "a.out", "region": ["hot_begin", "hot_end"]}
{"file": "foo.s", "symbol": "foo"}
"a.out:func"
"a.out:hot_begin..hot_end"
"a.out:func..func+0x20"
"a.out:0x401000..0x401020"
```

Region endpoints accept `+OFFSET`/`-OFFSET` (`0x20` or `32`), so a function can
be measured up to an interior address without a label.

Raw snippets use Intel syntax. A bare file is not a target; list its symbols with
`perf benchmark FILE --list`.

### data

```py
data = {
    "reg": {"rdi": 15, "rsi": [1, 2, 3]},
    "mem": {"0x4200000000": 123, "0x4200000100:": "hello"},
}
```

- Scalars are fixed; lists are sampled per iteration (`predictable` cycles,
  `unpredictable` randomizes).
- `{"0xADDR:": "bytes"}` writes a byte range.
- `arg0`..`arg3` alias `rdi,rsi,rdx,rcx`; `arg4`/`arg5` map to harness-owned `r8`/`r9`.
- Harness-owned registers (`r8`-`r10`, `rsp`, `rip`, and `flags`) cannot be set.

### event

```py
event = "cycles"
event = ["cycles", "instructions"]
event = [["cycles"], ["instructions"]]
event = "topdown-*"
```

Both `benchmark` and `profile` default to the `[benchmark]`/`[profile] event`
in `src/perf/cfg.ini`; pass `cycles` explicitly for core-cycle counts (requires
user-space `rdpmc`).
Repeated groups are separate measurements; comma groups share one measurement.

Process memory events are benchmark-only and need no PMU: `peak-rss` (`VmHWM`),
`rss` (`VmRSS`), `peak-vsize` (`VmPeak`), `vsize` (`VmSize`), `rss-anon`,
`rss-file`, `rss-shmem`, `vm-data`, `vm-stack`, `vm-exe`, `vm-lib`, `vm-pte`,
`vm-swap`, `vm-lck`, `vm-pin`, and `hugepages`. Values are bytes of growth over
the baseline captured for each measurement; each run resets the peak RSS
high-water mark so runs and config sweeps do not accumulate prior peaks.

### config

All default values live in `src/perf/cfg.ini`; see [Config](#config) for layering
and syntax. The `config` dict accepts these keys (or a subset as overrides):

| Key                      | Meaning                                                                                                                                                                                                                                                                             |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread`                 | placement alternatives; each alternative is a list of concurrent threads with `numa`, `affinity`, and `priority`                                                                                                                                                                    |
| `branch`                 | `predictable`, `unpredictable`, bool, or dict with `prediction` and per-`mem`/`reg` overrides                                                                                                                                                                                      |
| `dcache`                 | `hot`/`warm`/`cool`/`cold`, `0..100`, or dict with `hit_rate`, `L1`/`L2`/`L3`, and address/register overrides                                                                                                                                                                       |
| `icache`, `dtlb`, `itlb` | `hot`/`warm`/`cool`/`cold`, `0..100`, or dict with `hit_rate` and address/register overrides                                                                                                                                                                                        |
| `code`                   | measured-code alignment: `native` (arch preferred) or an explicit power of two >= 1 (`1` emits no padding); applies to snippets, labels, binary functions, and binary regions                                                                                                       |
| `stack`                  | `size` (bytes, default from perfconfig), `align` (`native` = arch ABI alignment, or a power of two >= 1)                                                                                                                                                                            |
| `heap`                   | `size` (`auto` = grows to fit input count/stride with a 4 KiB fallback, or explicit bytes >= 8)                                                                                                                                                                                     |
| `func`                   | `align` (power of two >= 1) and `order` (`original`, `random`) for binary functions                                                                                                                                                                                                 |
| `backend`                | `loop`/`unroll`, a per-mode map, options `count`, `probes`, `runs`, `target`, and settings `seed` (integer or `random`), `samples`, `iterations` (pinned count or `{"min", "max"}`), `external` (`lib` for model shared libraries, `stdout`/`stderr` for target output passthrough) |

Result frames and JSON envelopes carry every non-backend config parameter that produced each row;
the resolved backend stays in the pandas `attrs["config"]["backend"]`.
All config output values are resolved scalars: `auto` and `native` placeholders are never
emitted in result columns or JSON (native alignments become byte values and
`heap.size=auto` becomes the maximum heap bytes used, including grown buffers).
`thread` fields accept `none` to leave `affinity` or `numa` unset.

```py
config = {
    "backend": {
        "latency": "unroll",
        "throughput": "loop",
        "seed": 123,
        "samples": 100,
        "iterations": {"min": 100, "max": 1_000_000},
    },
    "branch": ["predictable", "unpredictable"],
    "dcache": ["hot", "cold"],
    "thread": {"affinity": 0},
}
```

See the [CLI reference](../bin/README.md) and
[config reference](#config) for dotted overrides, per-address
overrides, and cache/TLB hit-rate forms.

## perf.benchmark

```py
perf.benchmark(
    target=None,
    name=None,
    *,
    mode=None,
    config=None,
    data=None,
    event=None,
    setup=None,
    teardown=None,
    argv=None,
    env=None,
    backend=None,
    debug=False,
    quiet=False,
) -> pd.DataFrame
```

```py
bench = perf.benchmark(
    "a.out:func",
    mode=["latency"],
    event=["cycles", "instructions"],
    config={
        "backend": {"seed": 123},
        "branch": "unpredictable",
        "dcache": ["hot", "cold"],
    },
)
bench[["cycles", "instructions"]]
bench.to_json(indent=2)
```

Run `main` with arguments:

```py
bench = perf.benchmark(
    "/usr/bin/tree:main",
    mode=["latency"],
    argv=["/usr/bin/tree", "/path/to/folder"],
    env=["LANG=C.UTF-8"],
)
```

## perf.analyze

```py
perf.analyze(
    target=None,
    name=None,
    *,
    event=None,
    inputs=None,
    config=None,
    data=None,
    setup=None,
    teardown=None,
    debug=False,
    quiet=False,
) -> pd.DataFrame
```

```py
disasm = perf.analyze("a.out:func")
disasm = perf.analyze("a.out:func", event=["index", "assembly-intel", "latency"])
disasm = perf.analyze(
    "a.out:func", event=["assembly-intel", "field-name", "field-offset", "field-size"]
)
disasm = perf.analyze("a.out:func", inputs=bench)
filtered = perf.data.query(disasm, "cycles > 100")
filtered = perf.data.query(disasm, "15 in `data.rdi`")
disasm = perf.analyze(
    "a.out:func",
    event=["assembly-intel", "source-decompile-go"],
)
```

## perf.profile

```py
perf.profile(cmd, event=None, filter=None, buffer_size=None, quiet=False) -> pd.DataFrame
```

```py
trace = perf.profile(
    ["./a.out", "--help"],
    event=["cycles", "instructions"],
    filter=["hot_begin..hot_end"],
)
trace = perf.profile(
    "./a.out",
    event=["cycles"],
    filter=["main", "work_begin..work_end", "0x401000"],
)
```

## perf.compare

```py
perf.compare(
    df,
    event=None,
    baseline=None,
    alpha=None,
    variant=None,
    filter=None,
    correction=None,
    groupby=None,
    quiet=False,
) -> pd.DataFrame
```

```py
old = perf.benchmark("a.old:func", name="old", mode=["latency"], event=["cycles"])
new = perf.benchmark("a.new:func", name="new", mode=["latency"], event=["cycles"])
result = perf.compare(
    pd.concat([old, new]),
    event=["cycles/operations"],
    baseline="old",
    alpha=0.05,
)
result = perf.compare(
    pd.concat([old, new]),
    baseline="old",
    filter="mode == 'latency'",
)
result = perf.compare(
    pd.concat([old, new]),
    baseline="old",
    groupby="mode,data.*,config.*",
)
```

## perf.optimize

```py
perf.optimize(
    exec=None,
    output=None,
    data=None,
    opt=None,
    config=None,
    dry_run=False,
    debug=False,
    quiet=False,
) -> pd.DataFrame
```

```py
bench = perf.benchmark("a.out:hot", mode=["throughput"], event=["cycles"])
plan = perf.optimize("a.out", data=bench, opt=["peephole", "branch"], dry_run=True)
optimized = perf.optimize(
    "a.out",
    output="a.out.opt",
    data=[bench],
    opt=["peephole", "branch", "layout"],
    config={"layout": {"align": 32, "order": "hot-first"}},
)
```

## perf.plot

```py
perf.plot(
    df,
    type=None,
    event=None,
    xaxis=None,
    yaxis=None,
    groupby=None,
    config=None,
    output=None,
    filter=None,
) -> list[str]
```

Type grammar (identical for CLI `-t` and Python `type=`):

| Input                      | Layout                                        |
| -------------------------- | --------------------------------------------- |
| repeated `-t` / list items | new rows (separate subplot rows, same figure) |
| `,` within one `-t`        | new columns (separate axes, same row)         |
| `+` within one column      | overlay on the same axes                      |

```py
perf.plot(bench, type=["ecdf", "hist"], event=["cycles"])
# -> [[["ecdf"]], [["hist"]]]  (new rows, same figure)

perf.plot(bench, type=["ecdf,hist"], event=["cycles"])
# -> [[["ecdf"], ["hist"]]]  (same row, separate axes)

perf.plot(bench, type=["ecdf+hist"], event=["cycles"])
# -> [[["ecdf", "hist"]]]  (same axes, ECDF on a secondary axis)

perf.plot(bench, type=["ecdf+hist+line", "bar"], event=["cycles"])
# -> [[["ecdf", "hist", "line"]], [["bar"]]]
```

The equivalent CLI is `-t ecdf -t hist`, `-t ecdf,hist`, `-t ecdf+hist`,
and `-t ecdf+hist+line -t bar`. `;` also splits rows.

```py
perf.plot(bench, type=["ecdf"], event=["cycles"])
perf.plot(bench, type=["line"], xaxis="iterations", yaxis="cycles")
perf.plot(disasm, type=["cfg"], output="cfg.svg")
perf.plot(bench, type=["ecdf"], output="charts/")
perf.plot.config = {"style": "dark_background", "figure.figsize": [12, 6]}
```

## perf.system

```py
perf.system.info(event=None)
perf.system.status(profile=None, *, overrides=None, user=False)
perf.system.tune(profile=None, *, overrides=None, dry_run=False, user=False)
perf.system.test(cpu=None)
```

```py
info = perf.system.info(event=["cpu", "freq", "L1d", "L2", "L3"])
perf.system.status("latency")
perf.system.status(overrides={"swappiness": 0})
perf.system.tune(dry_run=True)
perf.system.tune("latency", overrides={"swappiness": 0})
checks = perf.system.test(cpu=0)
assert checks.attrs["ok"]
```

## perf.info

| Function                        | Returns                                                   |
| ------------------------------- | --------------------------------------------------------- |
| `perf.info.metadata(file)`      | `kind`, `begin`, `end`, `size`, `name` per label/function |
| `perf.info.asm_labels(file)`    | `(name, offset, size)` tuples for asm source              |
| `perf.info.cpuinfo(event=None)` | CPU table used by `system.info`                           |
| `perf.info.format_hz(hz)`       | short frequency string such as `2.7Ghz`                   |
| `perf.info.hostname()`          | host name                                                 |

```py
meta = perf.info.metadata("a.out")
functions = meta[meta["kind"] == "func"]
labels = perf.info.asm_labels("snippet.s")
perf.info.format_hz(2_700_000_000)
```

## perf.data

| Function                                        | Returns                               |
| ----------------------------------------------- | ------------------------------------- |
| `perf.data.samples(path, bin=None, fields=...)` | long `perf script` rows               |
| `perf.data.parse(paths, bin=None)`              | wide event table                      |
| `perf.data.metrics(df, events=None)`            | pivot long samples into event columns |
| `perf.data.query(df, expression)`               | pandas query with list-aware `data.*` |
| `perf.data.region(target, end=None)`            | normalized region tuple               |

```py
raw = perf.data.samples("perf.data")
table = perf.data.parse(["perf.data"])
filtered = perf.data.query(table, "cycles > 100")
region = perf.data.region("hot_begin", "hot_end")
```

## Config

The single source of defaults is the shipped [`src/perf/cfg.ini`](perf/cfg.ini) file
(installed as `perf/perfconfig` in the package).

### Layers and precedence

Config is merged key-by-key in this order (later wins):

1. installed default config (`src/perf/cfg.ini` in source, `perf/cfg.ini` in the package)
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

### File format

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

### Usage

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

### Sections and keys

Keys below are the accepted names; default values live only in
`src/perf/cfg.ini`.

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

### Aliases

Aliases are defined globally at the top of `src/perf/cfg.ini` or a local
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

# How it works

## Harness

```mermaid
flowchart LR
    cfg["config × mode"] --> map["map ELF /<br/>lay out stack"]
    map --> explore["angr exploration<br/>paths → models"]
    explore --> table["per-trip input table"]
    table --> build["assemble harness<br/>+ JIT page"]
    build --> probe["fork: run once"]
    probe --> cal["probe runs<br/>choose N"]
    cal --> oh["overhead at N"]
    cal --> real["target runs at N"]
    oh --> comb["subtract + aggregate"]
    real --> comb
```

`rdi` points at `struct Args { u64 iterations, inputs, outputs, data_ptr; }`. The prologue saves
callee-saved registers and aligns `rsp`.

**Latency** times one target call per trip:

```asm
    mov r8,  [rdi]        ; trip counter N (counts down)
    mov r9,  [rdi + 8]    ; reserved
    mov r10, [rdi + 16]   ; output cursor
    xor edi, edi          ; target rdi defaults to 0
    {setup}               ; setup calls / argv frame / initial data
.perfloop:
    {data}                ; per-trip values + cache/TLB steering
    {stack_refresh}       ; binary stack reset (random)
    {t0}                  ; read start counters
    {data2}               ; reload model, explicit and argv registers
    {code}                ; snippet, or binary call wrapper
    {t1}                  ; read stop counters, store delta at [r10]
    dec r8
    jnz .perfloop
    {tlb}                 ; restore mprotect protections
    {teardown}
```

**Throughput** times the whole loop and repeats the target `backend.loop.count` times per trip
(from `src/perf/cfg.ini`):

```asm
    {setup}
    {data}                ; steer caches/TLB once; static values written here
    {t0}
    {data2}
.perfloop:
    {data_iter}           ; per-trip value writes + register reload
    {code}                ; target × loop.count
    dec r8
    jnz .perfloop
    {t1}
    {tlb}
    {teardown}
```

Binary targets are called through a wrapper so their ABI calls work; repeated throughput calls
reload inputs between copies (`inter_reload`):

```asm
    push r8
    push r9
    push r10
    push r11
    mov rax, TARGET
    call rax
    lfence                ; latency only
    pop r11
    pop r10
    pop r9
    pop r8
```

| Harness resource      | Use                                                                                                                       |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `r8`                  | trip counter; also selects target/stub in a paired chain and TLB/PTE parity                                               |
| `r9`                  | reserved (`Args.inputs` slot)                                                                                             |
| `r10`                 | output cursor; `t1` stores `n_events` qwords and advances by `8 * n_events`                                               |
| `rsp`, `rip`, `flags` | stack, instruction pointer, flags                                                                                         |
| timing baselines      | chosen from callee-saved `rbx`, `rbp`, `r12`–`r15` plus `r11`; a single free event prefers `r11`, guarded runs exclude it |

`data` may not set `r8`–`r10`, `rsp`, `rip`, or `flags`. A guard is emitted when the target
may call, for every binary target, or when the target/data touches `r8`–`r10`:

```asm
    push r8
    push r9
    push r10
    push rbx              ; one callee-saved baseline per event
    ; guard_asm inserts lea rsp, [rsp - 8] when the saved count is odd
    lea rsp, [rsp - 128]  ; keep the target's red zone clear
    ...
    lea rsp, [rsp + 128]
    pop rbx
    pop r10
    pop r9
    pop r8
```

Loop latency appends a dependency sink when the snippet reads memory and writes a register; the
overhead run uses the same sink so it cancels:

```asm
    test rax, rax         ; GPR sink; por / vorps / vpord for xmm / ymm / zmm
```

Models and explicit data become one 64-bit column per trip; `r8` counts down through the columns:

```asm
    mov rdi, [REG_TABLE + r8*8]   ; prime_asm: one load per modelled register
    mov r13, [VALUE_ROW + r8*8]   ; _value_write_loop: restore one memory cell
    mov [TARGET_ADDR], r13
```

- Values are sampled per trip: predictable cycles the list in order, unpredictable picks randomly
  from the seeded RNG and refreshes the table on every run.
- `setup`/`teardown`, argv, heap buffers, and explicit scalar memory are written before the loop.
- Stack and heap are always initialized with random bytes; explicit `--data[addr]=...` values
  inside either region are pinned and preserved across per-trip refreshes.
- In throughput, static memory values are written once before `t0`; `data_iter` still reloads
  registers each trip and rewrites memory values when they vary.

## Performance counters

`duration_time` (the default) reads the TSC; other events use `rdpmc` with the perf-event index
(`perf system tune --profile=latency` enables user-space `rdpmc`). A single `duration_time` read
pair looks like this:

```asm
start:  push rcx
        pushfq
        lfence
        rdtsc
        shl rdx, 32
        or rax, rdx
        mov r11, rax
        lfence
        popfq
        pop rcx
end:    push rcx
        pushfq
        rdtscp
        shl rdx, 32
        or rax, rdx
        lfence
        sub rax, r11
        mov [r10], rax
        add r10, 8
        lfence
        popfq
        pop rcx
```

Any other event reads its counter index:

```asm
start:  mov ecx, INDEX
        lfence
        rdpmc
        lfence
        shl rdx, 32
        or rax, rdx
        mov BASELINE, rax
        lfence
end:    mov ecx, INDEX
        lfence
        rdpmc
        lfence
        shl rdx, 32
        or rax, rdx
        sub rax, BASELINE
        mov [r10], rax
        add r10, 8
        lfence
```

- Both variants are wrapped in `push rcx; pushfq ... popfq; pop rcx`; multi-event timings save
  each event in its own baseline, then write consecutive qwords at `[r10 + 8*i]` and add `8*n`.
- `duration_time` rows are converted to nanoseconds using the detected TSC frequency (CPU
  frequency fallback); read `cycles/operations` for per-operation cost.
- Throughput rows carry `operations = iterations * loop.count`; latency rows carry
  `operations = 1`.

**Overhead subtraction.** Each run computes `max(raw - overhead, 0)` per event. The overhead harness
is the aligned empty body (or latency sink) for snippets, the same call sequence around a `ret` stub
for binary calls, and runs at the same iteration count:

| Overhead calibration                                                          | Aggregation                                                                          |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| latency: mean of the lowest `n - max(1, n // 10)` samples (all when `n < 10`) | latency rows: one row per loop trip                                                  |
| throughput: take the minimum row                                              | throughput rows: one row per sample (`samples`), one sample = `runs` whole-loop runs |

| Branch config | Timing events (cycles, duration, …) | Count events (instructions, misses, …) |
| ------------- | ----------------------------------- | -------------------------------------- |
| predictable   | minimum over runs                   | mean over runs                         |
| unpredictable | mean over runs                      | mean over runs                         |

**Low-signal latency chains.** When loop latency is below timer resolution, the target is repeated
inside each trip and divided back out:

```mermaid
flowchart TD
    L["latency result below threshold"] -->|"snippet: median ≤ 2 cycles<br/>differential_safe"| S["64-copy chain"]
    L -->|"binary: median ≤ 10 cycles<br/>repeat-safe function"| B["paired 512-copy chain"]
```

```asm
; snippet chain: (snippet + sink) × 64 per trip
.perfloop:
    {t0}
    {snippet}; {sink}; {snippet}; {sink}; ... 64 copies ...
    {t1}
    dec r8
    jnz .perfloop
; overhead run: sink × 64; row = (main - overhead) / 64
```

```asm
; paired binary chain: target and ret-stub alternate by trip parity
    mov rbp, TARGET
    mov rbx, STUB
    test r8b, 1
    cmovnz rbp, rbx
    ; repeated 512 times per trip (registers saved/restored around each copy)
    push <live-in regs + rbp>
    mov rax, rbp
    call rax
    xor eax, eax
    cpuid                 ; serialize calls
    pop <live-in regs + rbp>
```

```text
trip:   target      stub       target      stub
r8:     even        odd        even        odd
        [512×]      [512×]     [512×]      [512×]
delta:  └──────── target - stub ───────┘  → row / 512
```

- `differential_safe` requires no memory operands, `lock`, `rep`, stateful instruction, branch,
  call, `ret`, or interrupt.
- A repeat-safe function is a region-free function returning via `ret`, with only caller-saved GPRs
  and no memory (except `lea`), calls, stateful/faulting instructions, vector/segment/stack use, or
  live flags. Branches also require a stable `branch="predictable"` config and non-varying inputs.
  The live-in GPRs are restored around every call.
- Paired-chain measurements subtract adjacent target/stub trips in the same loop, so timer
  quantization and frequency drift cancel. Regions, memory/call/stateful code, and unpredictable or
  varying branch inputs skip the chain.

**Unroll.** `backend="unroll"` is latency-only: a snippet subtracts an `N`-copy run from a `2N`-copy
run; a binary call subtracts an `N`-call `ret`-stub baseline from `N` target calls; the result is
divided by `N`.

Default calibration knobs: `probes=3`, `runs=10`, `target=0.01`, `iterations=100..1_000_000`,
`samples=100`, `loop.count=16`, `unroll.count=5`. Probe samples choose `N`, clipped to the
`iterations` window.

## Symbolic exploration

```mermaid
flowchart TD
    T["target"] -->|"function entry"| F["angr call_state"]
    T -->|"region / asm snippet"| B["angr blank_state<br/>+ mapped stack + return sentinel"]
    F --> S["symbolic GPRs (not rsp/rip)<br/>explicit scalar data constrained"]
    B --> S
    S --> E["simgr explores paths<br/>records branches + reads/writes"]
    E --> R["found / active / deadended states"]
    R --> V["solve per state<br/>split symbolic return If-values"]
    V --> M["models: {reg, reads, writes}"]
```

- Snippets are loaded with `load_shellcode`; regions and functions are lifted from the ELF.
- Exploration stops at a return instruction/end address, after leaving the mapped world, or at the
  `backend.explore.*` budgets (`steps`, `states`, `branches` default `0` =
  unlimited; `time_budget` is in seconds, with `0` = unlimited, default from
  `src/perf/cfg.ini`). Collected states are `found`,
  `active`, and `deadended` (plus non-unmapped `errored` states in `analyze`).
- Unconstrained snippet GPRs are pinned to mapped scratch pages; explicit register/memory scalars
  are concretized as solver constraints and initial memory stores, so defined inputs such as
  `rdi=1` restrict exploration to the matching path. List inputs are not
  constrained by `explore`; `benchmark` explores with the first value and
  samples all values per trip at measurement time.
- Memory reads/writes are recorded as `(address, length, value)` expressions; `solve` picks
  concrete register values with a minimum-value search, evaluates the access expressions, and
  collapses duplicate accesses per address (writes keep the last value). A symbolic return `If`
  is split into one model per concrete return value.
- `perf.analyze` annotates each executed instruction with `data.<reg>` input values and
  `data.0xADDR` values at the accessing memory instruction. Byte ranges (`0xADDR: "text"`) and
  argv/env on entry labels carry character metadata (and benchmark also marks stack accesses of
  `str*`/`basename`/`dirname` targets), so `data.0xADDR` table columns render as text.

**Replay and safe inputs.**

```mermaid
flowchart TD
    A["models from exploration"] -->|"binary: replay once in forked child<br/>with reg + reads/writes"| B["returning models kept"]
    B -->|"none return"| C["retry reg-only models<br/>first returning model kept"]
    C -->|"still none return"| D["keep original models<br/>harness probe still guards"]
```

```text
without explicit data:
  binary has detected calls          → try generic candidates before exploration
  after exploration: no states or    → try generic candidates
                     any state writes
  otherwise                          → keep the explored models
```

A generic candidate sets each candidate argument register (on x86-64: `rdi`, `rsi`, `rdx`, `rcx`;
harness registers are skipped) to `0` or a pointer to a zeroed mapped page whose `+0x10` holds a
recursive-mutex marker (`1`). The candidate is run once in a forked child; the first one that
returns is cached and used. Entry labels also synthesize argv/env strings with character metadata.

## CPU/OS control

Data cache steering spreads `N` addresses down the hierarchy by greedy quotas (`r1` is the L1d
rate, `r2` the L2 rate of what remains, `r3` the L3 rate of what remains; the rest falls to DRAM):

```text
dcache="hot"  → L1d=100, L2=0,   L3=0     dcache="warm" → L1d=0, L2=100, L3=0
dcache="cool" → L1d=0,   L2=0,   L3=100   dcache="cold" → L1d=0, L2=0,   L3=0
dcache={"L1": 50, "L2": 50}  →  L1d 50% · L2 25% · DRAM 25%

L1d  = floor(N * r1 / 100)
L2   = floor(remaining * r2 / 100)
L3   = floor(remaining * r3 / 100)
DRAM = remainder
```

```asm
; tier actions emitted by evict() (followed by 16 × pause)
L1d:   mov rax, [addr]; mfence
L2:    mov r12, addr; clflushopt [r12]; mfence; prefetcht1 [r12]
L3:    mov rax, [addr]; mfence; mov r12, addr; cldemote [r12]
       ; without CLDEMOTE: clflushopt [r12]; mfence; prefetcht2 [r12]
DRAM:  mov r12, addr; clflushopt [r12]; mfence
L1i:   mov r12, addr; clflushopt [r12]; mfence   ; when icache rate < 100
```

Per-address overrides pin an address to a tier; register overrides resolve to accessed addresses
in `[pointer, pointer + 0x1000)` (or the pointer itself if no accesses are known). `hot` instruction
cache and TLB tiers emit no eviction.

TLB tiers toggle the PTE protection each trip with a ring-3 `mprotect` syscall; after the loop,
`{tlb}` restores `PROT_RWX`:

```asm
; per-trip TLB eviction (saved/restored around the block)
    mov rdi, PAGE
    mov rsi, PAGES * 4096
    mov rdx, 7             ; PROT_RWX
    mov rax, r8
    and rax, 1
    shl rax, 2             ; TLBd: 7 ↔ 3 (RW); TLBi uses shl 1: 7 ↔ 5 (RX)
    sub rdx, rax
    mov rax, 10            ; __NR_mprotect
    syscall
```

- Latency steers caches and TLB every trip; throughput steers them once before the loop with TLBs
  set to their target protection (no parity toggling). Dynamic values are still rewritten per trip.
- Branch steering picks a model or list entry per trip:

```text
predictable        unpredictable (fresh random table each run)
models:  [A A A A | B B B B]    models:  [B A B A | A ...]
lists:   [0 1 2 0 1 2 ...]      lists:   [2 0 1 2 ...]
```

- Per-register/address `branch` overrides choose the distribution for that input; a predictable
  branch address pins its dependency registers/memory to one model.

## JIT

`perf.profile` attaches with ptrace, patches tracked addresses, then detaches; the child runs at
full speed and records into a shared ring:

```mermaid
flowchart LR
    fork["fork + PTRACE_TRACEME"] --> stop["stop at exec entry<br/>int3 trap, freeze regs"]
    stop --> map["map shared ring<br/>+ 1 MiB trampoline cave"]
    map --> blob["write detours +<br/>relocated originals"]
    blob --> patch["patch 5-byte jmp<br/>at label/entry points"]
    patch --> run["detach; child runs"]
    run --> read["RingReader:<br/>last capacity hits"]
    read --> pair["pair hits, subtract<br/>calibrated overhead"]
```

Ring layout (`buffer_size` from `[profile] buffer-size`, rounded to a power-of-two capacity):

```text
header (64 B): magic u64 | head u64 | capacity u64 | stride u64 | n_events u64
slot at seq & (capacity - 1):
  +0 point_id u32 | +4 tid u32 | +8 seq u64 | +16 event[0] u64 | +24 event[1] u64 ...
```

```asm
; slot writer inside a trampoline (absolute samples, one per event)
    mov rax, 1
    lock xadd qword ptr [ring + HEAD], rax   ; rax = old head = sequence
    push rax                                 ; keep seq
    mov rcx, rax
    and rcx, MASK
    ; rcx *= stride
    lea r11, [ring + DATA_OFF + rcx]
    mov dword ptr [r11 + 0], POINT_ID
    ; optional: mov eax, fs:[TID_OFF]; mov [r11 + 4], eax
    lfence
    rdtsc                                    ; or: mov ecx, INDEX; rdpmc
    shl rdx, 32
    or rax, rdx
    mov [r11 + 16 + 8*i], rax
    ...
    pop rax
    mov [r11 + 8], rax                       ; seq
```

A label/region detour saves flags, records the hit, runs the relocated original instructions, and
jumps back (the patch overwrites whole instructions covering at least 5 bytes; leftover bytes are
NOP-filled):

```asm
point:  jmp tramp
...
tramp:
    lea rsp, [rsp - 128]     ; keep leaf code's red zone intact
    pushfq
    ; save rax, rcx, rdx, r11; record slot; restore them
    popfq
    lea rsp, [rsp + 128]
    <relocated original insns>
    jmp point + patch_len
```

Function tracking patches the entry and installs an exit trampoline; the original return address is
moved to a thread-indexed shadow stack (`fs:[tid_off] & 63` selects one of 64 stacks):

```text
caller:   call func          pushes return address R
func+0:   jmp entry_tramp
entry:    record entry point
          shadow[tid] ← R    push R on shadow stack
          [rsp] = exit       replace function return address
          <relocated prologue>
          jmp func + patch_len
func:     ... ret            pops exit trampoline address
exit:     record exit point
          R = shadow[tid]    pop shadow stack
          [rsp - 8] = R
          jmp [rsp - 8]      back to caller, rsp balanced
```

Relocation rules for the overwritten bytes:

| Original                    | Rewrite                                                                                                        |
| --------------------------- | -------------------------------------------------------------------------------------------------------------- |
| direct branch/call          | recompute rel8/rel32; internal targets remap to relocated addresses                                            |
| short branch out of range   | widen `jmp rel8` / `jcc rel8` to rel32; other short branch opcodes refuse                                      |
| RIP-relative memory operand | rewrite disp32 for the new location (internal targets remap)                                                   |
| patch point                 | needs ≥5 bytes of complete instructions; points may not overlap; a region point must fit before the region end |

Pairing and calibration:

```text
region (begin..end)     explicit pair tag
function                entry + exit matched by symbol
*_begin / *_end         matched by prefix (stacked)
plain labels/addresses  consecutive hits paired by sequence per tid

row = max(end_sample - begin_sample - overhead[kind], 0)
overhead[kind] = median of 64 detour-pair trials in a forked child on the tracked CPU
```

`duration_time` rows are scaled to nanoseconds with the detected TSC frequency.
The default filter comes from `[profile] filter`; a function name produces an
entry+exit pair, while labels, hex addresses, and `begin..end` regions track one
point or an explicit pair.

## Requirements

| Requirement                                              | Needed for                                                                                         | Notes                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| -------------------------------------------------------- | -------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Linux x86-64; `/proc` and `/sys` mounted                 | all commands                                                                                       | Accepts `x86-64`, `x86_64`, or `amd64`; other architectures raise `unsupported architecture`. Fixed mappings use `MAP_FIXED_NOREPLACE` (Linux 4.17+).                                                                                                                                                                                                                                                                                                              |
| glibc (`libc.so.6`)                                      | all commands                                                                                       | Loaded directly via `ctypes`; other libc implementations are unsupported.                                                                                                                                                                                                                                                                                                                                                                                          |
| Python 3.12+ and dependencies pinned in `pyproject.toml` | all commands                                                                                       | `pip install perf-labs`; CLI scripts use `#!/usr/bin/env python3`, so `python3` must be on `PATH` (or put `bin/` on `PATH` in a checkout).                                                                                                                                                                                                                                                                                                                         |
| RWX `mmap` and `fork`                                    | `benchmark`, `profile`, `system test`                                                              | The JIT harness, mapped ELF/data pages, and profile trampolines use anonymous `PROT_READ`/`PROT_WRITE`/`PROT_EXEC` mappings. W^X, SELinux, seccomp, or container policies that forbid RWX mappings or forking fail even with `duration_time`.                                                                                                                                                                                                                      |
| `ptrace` on a child process                              | `profile`                                                                                          | Startup-only tracing of the command it launches; container/seccomp/Yama policies may block it. The target must be an executable (shared libraries are rejected), and patch points must be in executable segments on instruction boundaries with at least 5 bytes of whole instructions to replace.                                                                                                                                                                 |
| x86-64 `rdtsc`/`rdtscp`                                  | `duration_time` (default event)                                                                    | TSC reads are in-process and converted to ns via CPUID leaf `0x15`, then a short calibration, then CPU frequency. Needs no PMU, `perf_event_open`, `rdpmc`, or root; this is elapsed wall time, not core cycles.                                                                                                                                                                                                                                                   |
| PMU and `perf_event_open`                                | hardware events (including `topdown-*`)                                                            | Own-process, user-space counters by default (`exclude_kernel`, `exclude_hv`). The host PMU must support the event and kernel policy must permit it; VMs without PMU passthrough cannot supply counters.                                                                                                                                                                                                                                                            |
| User-space `rdpmc` with exposed index                    | timed hardware events                                                                              | Requires `/sys/devices/*/rdpmc` set to `1` or `2` where present, a permitting `perf_event_paranoid`, and a distinct scheduled index per timed event. Software events other than `duration_time` expose no `rdpmc` index and are rejected. In `benchmark`, `topdown-*` grouped counters are read after a `duration_time` run and need no `rdpmc` index (`profile` still needs indices for them).                                                                    |
| `clflushopt` (optional `cldemote`)                       | cache/TLB steering                                                                                 | Emitted eviction code uses `clflushopt`; `cldemote` is used when `/proc/cpuinfo` advertises it. Ring 3 cannot execute `invlpg`.                                                                                                                                                                                                                                                                                                                                    |
| C/C++ compiler driver: `$CXX`, `$CC`, `g++`, or `gcc`    | `.o` / `.a` targets                                                                                | Relocatable objects and archives are linked with a tiny driver into a temporary executable (`-pie -fPIE`, then `-fno-pie -no-pie`); raises if none is found.                                                                                                                                                                                                                                                                                                       |
| System `perf` (`linux-perf`) with `script`               | `perf.data` inputs; optional `perf <command>` aliases                                              | `perf.data` parsing shells out to `perf script` (looked up on `PATH`, then `/usr/bin/perf`, `/usr/sbin/perf`). Without it, use JSON/DataFrame data and call `perf-<command>` directly. Upstream `perf` dispatches unknown `perf <command>` to `perf-<command>` on `PATH`.                                                                                                                                                                                          |
| Network or local uops.info XML                           | `analyze` cost columns (`latency`, `throughput`, `uops`, `ports`); `system test` comparison values | Models Intel Nehalem–Arrow Lake/Emerald Rapids (incl. SKX/CLX and Atom) and AMD Zen–Zen 5; select with `config.arch=<name or brand>` or `native`. First use downloads `instructions.xml` (~140 MB) to `PERF_UOPS_CACHE` (default `$XDG_CACHE_HOME` or `~/.cache`, under `perf-labs/uops.info`); set `PERF_UOPS_XML` to a path, URL, or `off`. Costs are modeled, not measured on the modeled CPU; unknown arch/offline leaves columns blank and disassembly works. |
| `sudo` or root                                           | `perf system tune` writes                                                                          | CLI re-execs through `sudo` unless already root or using `--dry-run`/`--user`; Python API never escalates. Missing drivers/services (`msr`, `systemd`/`service`, cpufreq, IRQ affinity) make settings unavailable/unsupported.                                                                                                                                                                                                                                     |
| Writable temp directory                                  | `profile` ring; `.o`/`.a` linking                                                                  | `profile` creates a temporary shared ring file and linking uses a temporary directory.                                                                                                                                                                                                                                                                                                                                                                             |

### Limits

| Area                     | Limits                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Permissions              | Unprivileged when kernel/container policy allows: `duration_time` benchmark/profile, `analyze`, `optimize`, `view`/`compare`/`plot` on saved data, `system info`/`status`, and `tune --dry-run`/`--user`. Kernel/hypervisor counting (`:k`/`:h`) needs root or `CAP_PERFMON` (Linux 5.8+). Root is required to change `rdpmc`/`perf_event_paranoid` and for most `system tune` writes.                                                                                                                                                                                                                                                                                                                                                                          |
| Simultaneous events      | A timed benchmark group supports at most 7 events, fewer when the loop needs a guard or callee-saved baselines (binary/call targets, or code using baseline/reserved registers; typically 6). Timed events need distinct scheduled `rdpmc` indices and available PMU counters; excess/aliased events raise an error. `topdown-*` reads one group outside the timed loop. `profile` has no 7-register cap but is still limited by available PMU indices.                                                                                                                                                                                                                                                                                                         |
| Executables              | 64-bit x86-64 ELF only (`optimize` rejects other machines/classes). `benchmark` runs the JIT harness and mapped ELF/shared-library copies in the current Python process: non-PIE executables run only if their linked address range is free, else they are refused (rebuild with `-fPIE -pie`); `optimize` skips layout/align for non-PIE or unsafe images. Shared libraries named in `DT_NEEDED` must be loadable by the host loader.                                                                                                                                                                                                                                                                                                                          |
| Exploration              | Defaults come from `backend.explore.*` in `src/perf/cfg.ini` for all commands including `optimize` (`steps`, `states`, `branches` default `0` = unlimited; `time_budget` is timeout seconds, with `0` = unlimited). Paths that need more than the configured budget, or stateful/call-heavy code angr cannot follow, can be inconclusive; such failures name the exhausted budget and suggest increasing it or concretizing inputs (`result.hint`/`exhausted`/`budget` for `prove`; a stderr warning for `analyze`). Explicit scalar data such as `rdi=1` (and explicit memory values) concretizes inputs and limits the explored solution space, while without explicit data call-heavy/writing targets retry generic zero/pointer candidates in a forked child. |
| Cache/TLB steering       | `dcache` has L1/L2/L3/DRAM quotas or rates; `icache`, `dtlb`, and `itlb` only distinguish resident (`hot`) from evicted (any other level or rate below 100). Placement is best-effort: replacement policy, other load, SMT, and virtualization can move lines; ring 3 cannot `invlpg`. Without `cldemote`, the `clflushopt` + `prefetcht2` fallback can leave L2 and L3 latencies similar.                                                                                                                                                                                                                                                                                                                                                                      |
| CPU placement and tuning | `thread` sets affinity, NUMA memory policy, and nice priority; affinity disjoint from a PMU's CPUs is an error, while NUMA/nice failures warn. Counters are pinned to the PMU's CPUs (`cpu_core`/`cpu_atom` on hybrid). Frequency/SMT/turbo/MSR/IRQ controls only work through `perf system tune` when the host exposes them; kernel boot arguments and power source are read-only.                                                                                                                                                                                                                                                                                                                                                                             |
| `system test`            | Requires working hardware counters (including `cycles`) and a uops.info model for the host architecture. Missing counters/models or failed checks return `attrs["ok"] == False` and a non-zero exit status.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |

### Architectures

| Command     | [`x86_64`](perf/arch/x86_64/) | [`aarch_64`](perf/arch/aarch_64/) | [`riscv_64`](perf/arch/riscv_64/) |
| ----------- | ----------------------------- | --------------------------------- | --------------------------------- |
| `system`    | ◐                             | ◐                                 | ◐                                 |
| `profile`   | ◐                             | ✗                                 | ✗                                 |
| `benchmark` | ◐                             | ✗                                 | ✗                                 |
| `analyze`   | ✓                             | ✓                                 | ✓                                 |
| `compare`   | ✓                             | ✓                                 | ✓                                 |
| `optimize`  | ✓                             | ✗                                 | ✗                                 |

Legend: ✓ always supported · ◐ supported if host (host arch = target arch) · ✗ not supported.

## Resources

- [angr](https://angr.io/) - Binary analysis
- [linux-perf](https://perfwiki.github.io/main) - Linux profiling
- [uops](https://uops.info/xml.html) - Instruction latency and throughput information
- [pmu](https://perfmon-events.intel.com) - Performance Monitoring Events
- [llvm-mca](https://llvm.org/docs/CommandGuide/llvm-mca.html) - LLVM Machine Code Analyzer
- [capstone](https://www.capstone-engine.org) - Disassembly framework
- [keystone](https://www.keystone-engine.org) - Assembler framework
- [elf-tools](https://github.com/eliben/pyelftools) - ELF and DWARF parsing library
- [z3-solver](https://github.com/Z3Prover/z3) - SMT solver
- [pandas](https://pandas.pydata.org) - Data analysis library
