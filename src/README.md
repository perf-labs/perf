## Architecture

`import perf` is the public API. 
The `bin/` layer parses arguments, prints tables, and writes JSON; most behavior lives in `src/perf/`.

```mermaid
flowchart TD
    cli["bin/ - argument parsing and formatting"] --> api["perf - src/perf/"]
    api --> bench["bench.py<br/>harness / measure / rdpmc"]
    api --> mca["mca.py<br/>analyze / prove / explore / solve / disassemble / decompile"]
    api --> opt["opt.py<br/>hotness / optimize"]
    api --> prof["prof.py<br/>ptrace"]
    api --> cmp["cmp.py<br/>statistical tests"]
    api --> plot["plot.py<br/>sixel / matplotlib"]
    api --> data["data.py<br/>perf.data"]
    api --> cfg["cfg.py<br/>config"]
    api --> info["info.py<br/>metadata / info"]
    api --> tune["tune.py<br/>profiles"]
    api --> core["core.py<br/>jit"]
    bench --> mca
    bench --> core
    bench --> cfg
    bench --> arch["arch/x86_64.py<br/>asm, cache/TLB, optimizer"]
    bench --> elf["exec.py<br/>map, relocate, run"]
    bench --> data
    mca --> bench
    mca --> core
    mca --> arch
    mca --> elf
    mca --> data
    mca --> dbg["dbg.py<br/>DWARF fields / source lines"]
    mca --> info
    plot --> bench
    plot --> cfg
    plot --> cmp
    plot --> data
    data --> cfg
    prof --> core
    prof --> arch
    prof --> elf
    prof --> bench
    opt --> arch
    opt --> cfg
    tune --> cfg
```


| Module     | Owns                                                         |
| ---------- | ------------------------------------------------------------ |
| `bench.py` | defaults, validation, config expansion, harness, measurement |
| `mca.py`   | symbolic exploration, solving, disassembly                   |
| `dbg.py`   | DWARF fields, source lines, debug-info detection             |
| `core.py`  | events, paging, JIT, process primitives                      |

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
- A transient Rich progress bar on stderr (`name/mode`, removed when done) tracks the `mode x config` combinations until the result frame is built; on by default only on a terminal (`quiet=True`/`--quiet` disables it), so piped/JSON output stays clean.
- A latency frame has one row per loop trip. A throughput frame has one row per sample,
  the minimum of `backend.<name>.runs` whole-loop runs (the mean for `unpredictable`
  branch runs).
- Read `cycles/operations` for per-operation cost.
- Targets that cannot observe an axis skip it: no branches drops `branch`, no memory
  drops `dcache`/`dtlb`. Explicit `data` keeps them.
- Non-PIE executables are refused when they cannot be mapped safely.
- Shared libraries and glibc indirect functions resolve to the loaded implementation.
  Read-only library targets keep all explored cases; stateful, writing, or call-heavy
  targets without `data` try generic scalar, pointer, format, and locale candidates in a
  child and use the first safe one. A model that faults during measurement is retried the
  same way.

### analyze

- A transient progress bar on stderr (`name/stage`, removed when done) tracks the required stages (`disassemble`/`trace`, `explore`, `debug`, `fields`, `decompile`) through result assembly; `quiet=True`/`--quiet` disables it.
- One row per instruction; `latency`/`throughput`/`uops`/`ports` come from
  [uops.info](https://uops.info), not counters. `config.arch` selects the target
  microarchitecture by native name or brand alias (default: detect the host,
  e.g. `--config.arch=SKX` or `--config.arch=haswell`).
- `config={"mode": "auto"}` is the default. `disassemble` lists target bytes
  only, `trace` follows jumps and direct calls, and `explore` traces control
  flow then performs symbolic exploration. `auto` explores only when the target
  has calls, branches, memory access, setup/teardown, or a faulting instruction.
- Default columns: `index`, `address`, `encoding`, `size`, `latency`,
  `throughput`, `uops`, `ports`, `depth`, `assembly-intel`, and `data.*`.
- `event=["assembly-intel"]` or `event=["assembly-att"]` selects the syntax;
  a lone assembly column is displayed with an `.intel_syntax` or `.att_syntax`
  header.
- `depth` is the branch nesting level (`0`, `1`, `2`, ...).
- Table output hides columns that are empty for every row; the DataFrame and
  JSON output keep them.
- `event=["source"]` adds a source column; repeated events are combined.
- `event=["field-name", "field-offset", "field-size"]` names the DWARF struct
  field a memory operand touches, with its byte offset and declared size.
- `source` picks DWARF when readable, otherwise decompiles with the detected
  language. `source-debug`, `source-decompile-c`, `source-decompile-go`, and
  `source-decompile-rust` force one backend.
- `inputs=` joins benchmark/profile/perf.data frames by address.

### prove

- `prove(left, right)` symbolically explores two asm snippets from the same
  initial machine state and proves that every path has the same registers,
  flags, vector registers, and memory effects.
- Inputs are symbolic by default. Pass `data={"regs": ..., "mem": ...}` to
  constrain them, `flags=False`/`vectors=False` to narrow the observable state,
  and `base=` for `bytes` inputs.
- The result is truthy only when equivalence is proven. A counterexample model
  is available in `result.counterexample`, and inconclusive runs report
  `result.status == "inconclusive"`.

### optimize

- A transient progress bar on stderr (`name/stage`) tracks `collect`, `discover`, the selected `peephole`/`branch`/`layout` passes, `verify`, and `write` through result assembly; `quiet=True`/`--quiet` disables it.
- Passes: `peephole`, `branch`, `layout`, `align`.
- Data is required; missing or unusable data raises an error.
- Peephole/branch keep function size. Each changed function is proven
  equivalent to its original with symbolic exploration before it is kept;
  unproven rewrites fall back to the original bytes.
- Layout/align move whole functions and fix references.
- Non-PIE binaries and unsafe images keep their original layout.
- Output defaults to `EXEC.opt<EXT>`.

### profile

- A transient progress bar on stderr (`name/stage`) tracks `resolve`, `setup`, and `patch` before the tracked app runs, then closes before releasing it; `quiet=True`/`--quiet` disables it.
- Starts under `ptrace`, patches tracked addresses, and records `rdpmc`/`rdtsc` deltas
  through a shared ring buffer.
- Targets are labels, functions, hex addresses, or `begin..end` regions; endpoints
  accept `+OFFSET`/`-OFFSET`, e.g. `func..func+0x20`.
- The CLI and Python API default to `main`; pass `-f`/`filter=` to track
  other symbols.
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
- `ecdf` charts draw dotted vertical median lines per group.
- `type=["hist+ecdf"]` overlays both on the same axes; the ECDF uses a
  secondary right-hand axis. Use `+` to overlay, `,` for side-by-side axes in
  the same row (`["ecdf,hist"]`), and repeated list items for new rows
  (`[["ecdf"], ["hist"]]` or `["ecdf", "hist"]`). Any combination works, e.g.
  `["ecdf+hist+line", "bar"]`.

### compare

- A transient progress bar on stderr (`comparing/stage`) tracks `prepare`, `compare`, and `adjust` through result assembly; `quiet=True`/`--quiet` disables it.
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
- `status --json FILE` captures current values so `tune --profile=FILE` restores them.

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
| `perf.data`      | read and query `perf.data`                    |

- `perf.benchmark` frames are indexed by `file`, `name`, and `mode`.
- Other frames use a row index.
- Inputs and metadata live in `df.attrs` (`config`, `data`, `info`, `payload`, `debug`,
  `decompile`).
- Benchmark frames provide `df.to_json()` for the complete envelope.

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
    "regs": {"rdi": 15, "rsi": [1, 2, 3]},
    "mem": {"0x4200000000": 123, "0x4200000100:": "hello"},
}
```

- Scalars are fixed; lists are sampled per iteration (`predictable` cycles,
  `unpredictable` randomizes).
- `{"0xADDR:": "bytes"}` writes a byte range.
- `arg0`, `arg1`, ... alias the integer argument registers.
- Harness-owned registers (`r8`-`r10`, `rsp`, `rip`, and `flags`) cannot be set.

### event

```py
event = "cycles"
event = ["cycles", "instructions"]
event = [["cycles"], ["instructions"]]
event = "topdown-*"
```

Both `benchmark` and `profile` default to `duration_time` (`rdtsc`); pass
`cycles` explicitly for core-cycle counts (requires user-space `rdpmc`).
Repeated groups are separate measurements; comma groups share one measurement.

### config

Default config, before the target prunining:

```json
{
  "thread": [[{"numa": null, "affinity": null, "priority": "normal"}]],
  "branch": ["predictable", "unpredictable"],
  "dcache": ["hot", "warm", "cool", "cold"],
  "icache": ["hot", "cold"],
  "dtlb": ["hot", "cold"],
  "itlb": ["hot", "cold"],
  "code": [{"align": 1}, {"align": 16}],
  "stack": [{"size": "auto", "align": "auto", "mode": "random"}],
  "heap": [{"size": "auto", "mode": "random"}],
  "func": [{"align": 16, "order": "native"}],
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

| Key                      | Meaning                                                                                                                                                                                                                                                                             |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread`                 | placement alternatives; each alternative is a list of concurrent threads with `numa`, `affinity`, and `priority`                                                                                                                                                                    |
| `branch`                 | `predictable`, `unpredictable`, bool, or dict with `prediction` and per-`mem`/`regs` overrides                                                                                                                                                                                      |
| `dcache`                 | `hot`/`warm`/`cool`/`cold`, `0..100`, or dict with `hit_rate`, `L1`/`L2`/`L3`, and address/register overrides                                                                                                                                                                       |
| `icache`, `dtlb`, `itlb` | `hot`/`warm`/`cool`/`cold`, `0..100`, or dict with `hit_rate` and address/register overrides                                                                                                                                                                                        |
| `code`                   | measured-code alignment; power of two >= 1 (asm snippets and labels)                                                                                                                                                                                                                |
| `stack`                  | `size` (`auto` = 2 MiB, or bytes), `align` (`auto` = 16, or power of two), `mode` (`random`, `zero`, `fixed`)                                                                                                                                                                       |
| `heap`                   | `size` (`auto` or bytes), `mode` (`random`, `zero`, `fixed`)                                                                                                                                                                                                                        |
| `func`                   | `align` (power of two) and `order` (`native`, `random`) for binary functions                                                                                                                                                                                                        |
| `backend`                | `loop`/`unroll`, a per-mode map, options `count`, `probes`, `runs`, `target`, and settings `seed` (integer or `random`), `samples`, `iterations` (pinned count or `{"min", "max"}`), `external` (`lib` for model shared libraries, `stdout`/`stderr` for target output passthrough) |

Result frames and JSON envelopes carry every non-backend config parameter that produced each row;
the resolved backend stays in the pandas `attrs["config"]["backend"]`.
`auto` values are expanded to the effective value, so `stack.size` and `heap.size` are
byte counts rather than placeholders.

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

See the [CLI reference](../bin/README.md#config) for dotted overrides, per-address overrides, and cache/TLB hit-rate forms.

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
    filter=None,
    quiet=False,
) -> pd.DataFrame
```

```py
disasm = perf.analyze("a.out:func")
disasm = perf.analyze("a.out:func", event=["index", "assembly-intel", "latency"])
disasm = perf.analyze(
    "a.out:func", event=["assembly-intel", "field-name", "field-offset", "field-size"]
)
disasm = perf.analyze("a.out:func", inputs=bench, filter="cycles > 100")
disasm = perf.analyze("a.out:func", filter="15 in `data.rdi`")
disasm = perf.analyze(
    "a.out:func",
    event=["assembly-intel", "source-decompile-go"],
)
```

## perf.profile

```py
perf.profile(cmd, event=None, filter=None, buffer_size=65536, quiet=False) -> pd.DataFrame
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
    alpha=0.05,
    on=None,
    variant=None,
    filter=None,
    correction="holm",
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
perf.system.info(fields=None)
perf.system.status(profile=None, *, overrides=None, user=False)
perf.system.tune(profile=None, *, overrides=None, dry_run=False, user=False)
perf.system.test(cpu=None, iterations=20, samples=1)
```

```py
info = perf.system.info(event=["cpu", "freq", "L1d", "L2", "L3"])
perf.system.status("latency")
perf.system.status(overrides={"swappiness": 0})
perf.system.tune(dry_run=True)
perf.system.tune("latency", overrides={"swappiness": 0})
checks = perf.system.test(cpu=0, iterations=20)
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
| `perf.data.region(begin, end=None)`             | normalized region tuple               |

```py
raw = perf.data.samples("perf.data")
table = perf.data.parse(["perf.data"])
filtered = perf.data.query(table, "cycles > 100")
region = perf.data.region("hot_begin", "hot_end")
```

# How it works

## 1. Harness around the target

- `latency` times one call per iteration.
- `throughput` times the whole loop.
- `r8` is the trip count; `r10` is the output cursor; `{t0}`/`{t1}` read counters.
- Data registers are reloaded from the per-iteration table.
- Only the target's instructions are reported; harness cost is subtracted.

```asm
mov r8, [rdi]
.perfloop:
    ; steer data and cache/TLB state
    ; read t0
    ; guard + call target
    ; read t1
    dec r8
    jnz .perfloop
```

For `throughput`, the timed loop repeats the target `backend.loop.count` times so loop
control does not dominate sub-cycle operations.

## 2. Counters without syscalls

`duration_time` uses `rdtsc`/`rdtscp`; other events use `rdpmc` (grant access once with
`perf system tune --profile=latency`).

```asm
push rcx
lfence
rdtsc
shl rdx, 32
or rax, rdx
mov r11, rax
lfence
pop rcx
```

- `loop` subtracts an empty snippet or a `ret` stub. Sub-timer snippets and
  repeat-safe, register-only binary calls (no memory, calls, stateful
  instructions, or unstable branch inputs) are measured as a chain: snippets
  use a 64-copy chain, while safe binary calls use a paired 512-copy chain
  whose calls are serialized with `cpuid` and restore live-in input registers.
  `unroll` measures N versus 2N.
- A binary chain alternates target and `ret`-stub loop trips in the same loop
  and subtracts adjacent samples, so timer quantization and CPU-frequency
  drift cancel; it is skipped for regions, memory/call/stateful code, and
  unpredictable or varying branch inputs.
- Latency overhead calibration averages the lowest 90% of overhead samples,
  matching the minimum-over-runs aggregation and preventing timer quantisation
  from canceling short targets to zero.
- For throughput, timing events report the minimum over whole-loop runs and count
  events the mean; `unpredictable` branch runs average every event instead.
- `unpredictable` runs draw fresh random inputs.
- `iterations` defaults to a `100..1_000_000` calibration window; `samples` defaults to
  `100`.

## 3. Inputs are discovered

- Exploration lifts the target to VEX IR and runs angr.
- Functions use `call_state`; regions/snippets use `blank_state` plus a mapped stack.
- Registers start symbolic; explicit data constrains them.
- Memory reads/writes are recorded, and one run covers every discovered path.
- The solver produces concrete registers and memory models.
- Each state is replayed once before measuring; a state that does not return is dropped.
- `perf analyze` reports the same states in `data.*` columns.
- String byte ranges keep character metadata, so tables, groups, and plots show text.
- Without explicit data, read-only library targets keep every explored case; stateful or
  writing targets try generic scalar/pointer inputs in a child and use the first safe
  candidate.

## 4. Cache, TLB, and branch state

- `evict()` assigns `L1d`, `L2`, `L3`, `DRAM`, `L1i`, `TLBd`, and `TLBi` tiers.
- `hot` keeps data in L1; `cold` flushes to DRAM.
- Per-tier hit rates and per-address/register overrides split addresses across tiers.
- Latency steers per trip; throughput establishes state once before the loop.
- TLB tiers use ring-3 `mprotect` PTE toggles.
- `branch` pins or randomizes the discovered data states:
  - `predictable`: contiguous blocks per state.
  - `unpredictable`: random samples per trip.

## 5. Live profiling without a harness

- `perf profile` patches tracked addresses with a direct jump to a trampoline.
- The trampoline records counter deltas into a shared ring buffer.
- The red zone is reserved before pushes.
- Function-entry patches use a per-thread shadow stack for returns.
- Overwritten instructions are relocated with RIP-relative and short-branch fixups.
