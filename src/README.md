## Architecture

One library, eight commands. Most command behavior lives in `src/perf/` and is
re-exported from `perf`: `import perf` is the public API. The `bin/` layer parses
arguments, formats tables, and implements `--json`.

```mermaid
flowchart TD
    cli["bin/ - argument parsing and formatting"] --> api["perf - src/perf/"]
    api --> bench["bench.py<br/>config + harness + measure"]
    api --> mca["mca.py<br/>analyze / angr explore / solve / disassemble"]
    api --> opt["opt.py<br/>hotness / ELF rewrite"]
    api --> prof["prof.py<br/>ptrace + rdpmc detours"]
    api --> cmp["cmp.py<br/>Welch t / bootstrap / perm"]
    api --> plot["plot.py<br/>sixel / matplotlib"]
    api --> data["data.py<br/>perf.data io + regions"]
    api --> cfg["cfg.py<br/>config parsing + generic helpers"]
    api --> info["info.py<br/>labels / functions / cpuinfo"]
    api --> tune["tune.py<br/>profiles / sysfs + procfs"]
    api --> core["core.py<br/>events, paging, JIT, processes"]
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
| `cfg.py`   | `.perfconfig`, option injection, config normalization        |
| `mca.py`   | symbolic exploration, solving, disassembly                   |
| `core.py`  | events, paging, JIT, process primitives                      |

### `benchmark` pipeline

1. Expand `config x cache x mode` into combinations.
2. Map the ELF, apply relocations, and lay out the stack.
3. `explore`: use `angr` to find inputs that reach each path.
4. Synthesize per-iteration register and memory values.
5. Build the harness loop: steering, priming, counters, guard.
6. Assemble, map, and write `/tmp/perf-pid.map` (opened `O_NOFOLLOW`).
7. Run the target once in a throwaway child. Refuse it if it faults, exits,
   replaces the process, or never returns.
8. Collect the overhead baseline and the real runs, then combine records.

`analyze` reuses exploration but disassembles instead of measuring. `profile`
patches the running process and uses no harness. `compare`, `plot`, and `view`
consume the DataFrame the other commands produce.

### Command responsibilities

| Command                   | Python entry point | Responsibility                                                         |
| ------------------------- | ------------------ | ---------------------------------------------------------------------- |
| [`benchmark`](#benchmark) | `perf.benchmark`   | Explore, synthesize inputs, JIT the harness, measure                   |
| [`analyze`](#analyze)     | `perf.analyze`     | Explore and disassemble; modelled cost, no counters                    |
| [`optimize`](#optimize)   | `perf.optimize`    | Hotness-guided ELF rewrites                                            |
| [`profile`](#profile)     | `perf.profile`     | Live `ptrace` + `rdpmc` detours, no harness                            |
| [`compare`](#compare)     | `perf.compare`     | Welch t-tests, bootstrap intervals, permutation tests                  |
| [`plot`](#view--plot)     | `perf.plot`        | Sixel/ASCII terminal plots, matplotlib charts, or Graphviz CFGs        |
| [`view`](#view--plot)     | CLI only           | Reshape and aggregate a DataFrame                                      |
| [`system`](#system)       | `perf.system.*`    | CPU info, tuning status, tuning, snapshot restore, known-answer checks |

### Per-command notes

#### `benchmark`

- `mode` defaults to both `latency` and `throughput`; each is measured against
  every config combination. Entry points (`main`, `_main`, `__main`, `wmain`,
  `WinMain`) use one throughput config and single-call batches because they are
  not re-entrant; latency still uses the normal sweep.
- A latency frame has one row per loop trip. A throughput frame has one row per
  sample, the minimum of `backend.<name>.runs` whole-loop runs. Read
  `cycles/operations` through `perf view`.
- A target that cannot observe an axis is pruned before measuring: no
  conditional branches drops `branch` sweeps; no data-memory accesses drops
  `dcache`/`dtlb` sweeps. Explicit `data` and model memory keep them.
- Non-PIE executables are typically linked at `0x400000`, where the measuring
  process already lives; mapping them is refused instead of overwriting the
  process.

#### `analyze`

- Reuses exploration, then disassembles the target: one row per instruction.
- `latency` / `throughput` come from OSACA, not from a counter. No JIT, no run.
- Default columns: `file`, `name`, `index`, `address`, `encoding`, `size`,
  `latency`, `throughput`, `assembly`, every `data.*` state column, and all
  joined counters. `index` comes first. The shipped `.perfconfig` selects
  `index,address,encoding,size,latency,throughput,assembly,data.*` plus
  `source` on its own line, so the CLI defaults to that selection.
- `event=` selects a different set; `"*"` selects all; an unknown name errors.
- `args=` joins a benchmark or profile frame; `filter=` queries the result.
- The `event` name `source` adds a source column when selected:
  - `event=["source"]` renders a source-line-ordered listing.
  - `event=["assembly,source"]` or `event=["assembly", "source"]` groups
    instructions under their source lines instead of repeating the same line
    in a column, so each instruction stays with the line that produced it.
  - `config={"source": {"backend": "auto"}}` uses DWARF debug info when
    available and falls back to the angr decompiler (`CFGFast(normalize=True)`
    + `Decompiler`); `debug` and `decompile` force one backend.
  - A language suffix selects the decompiler output language: `decompile.c`,
    `decompile.go`, `decompile.rs` (also `.rust`), and the same under `auto`
    (`auto.c`, `auto.go`, `auto.rs`); a bare `auto` or `decompile` means `.c`.
  - The requested language is in `df.attrs["decompile_language"]`.
  - The latest mapped source line is used, closing braces are skipped when a
    better line is available, and each source line is shown once.
  - The listing includes lines between mapped ones that produced no
    instruction, so compiler reordering cannot scramble the function.
  - The full pseudocode is also in `df.attrs["decompile"]`.
- The listing covers every instruction the target disassembles to. Exploration
  only supplies state columns, so an unfollowed call cannot truncate it.

#### `optimize`

- Applies measured-data-guided passes to an ELF: `peephole`, `branch`, `layout`,
  `align`. Data is required (`data=` in Python, `DATA` after `--` on the CLI);
  missing or unusable data raises an error.
- Peephole/branch are address-stable; `layout`/`align` remap every reference.
- Peepholes: optimal NOPs, same-size `mov r,r`, `xchg r,r`, `lea r,[r]`,
  `lea r,[r*1]`, `shift r,0`, `movabs` shrinking.
- Branch passes fold and invert conditional branches.
- Reachability filtering keeps embedded data and padding out of rewrites;
  layout rewrites whole functions and fills uncovered `.text` gaps.
- Hotness can come from benchmark, profile, `perf.data`, or analyze frames.
- `opt.py` owns function discovery, hotness aggregation, layout, and fixups for
  rel32 branches, RIP-relative memory, RELA/RELR addends, `.eh_frame`, the
  `.eh_frame_hdr` lookup table, symbol tables, and the entry point.
- Binary with indirect jumps, absolute `.text` addresses, text relocations, or
  exception tables keeps its original layout. Non-PIE skips `layout`/`align`.
  Fixup or verification failure falls back to the original image.
- Output defaults to `EXEC.opt<EXT>` (`a.opt.out`). Passes and layout come from
  `config` (`opt`, `layout.align`, `layout.order`) merged over defaults.
- Result columns: `name,address,new_address,size,new_size,hotness,moved`; pass
  stats and fixup counts are in `attrs`.

#### `profile`

- Starts the program under `ptrace`, patches an `int3` at the entry, and
  redirects tracked addresses to `rdpmc` detours.
- Detours append to a ring buffer shared through a sparse temporary file mapped
  into the child. A hit costs no signal and no syscall in the child.
- Targets are labels, function names, hex addresses, or `begin..end` regions.
  The CLI requires `--filter`; Python defaults `filter` to `main`.
- A label or region endpoint gets a trampoline, so the filter costs nothing per
  instruction.
- `buffer_size=` mirrors `--buffer-size`. The result frame carries the JSON
  envelope in `attrs["payload"]`; the CLI writes it for `--json [FILE]`.

#### `view` / `plot`

- `view` reshapes and aggregates a DataFrame; `plot` draws it.
- Terminal capability is queried once and cached: sixel, else ASCII; otherwise
  matplotlib (Agg to a file when `output=` is set). `config={"backend":
  "window"}` explicitly selects a GUI backend (`qtagg`, `tkagg`, GTK, Wx, or
  macOS) so an interactive window is shown.
- A malformed split/table JSON payload (length mismatch) yields an empty frame.
- `data.*` alias resolution covers register, canonical, and `argN` spellings.
- `type=["cfg"]` draws a control-flow graph:
  - Analyze rows must provide `address`, `size`, and an assembly column
    (`assembly`, `.intel_syntax`, `.att_syntax`, `disassembly`, or `text`);
    rows without all three are not rendered as a CFG.
  - A binary path uses `CFGFast(normalize=True)`.
  - `config={"cfg": "emulated"}` uses `CFGEmulated(keep_state=True)`;
    `dynamic`, `emu`, `cfgemulated`, `cfg-emulated`, and `cfg_emulated` are
    accepted as `emulated`.
  - `config.cfg` applies to binaries only; row-derived graphs are always static.
  - Graphical backends (sixel, GUI) draw a compact layered graph with a small
    monospace font, straight edges, and dark-theme black boxes with white text.
  - Image files keep the Graphviz DOT-rendered output; `.dot`/`.gv` files keep
    the source. ASCII output is a compact block-and-edge listing.
  - `df.attrs["flow_graph"]` supplies a ready graph.
- `type=["auto"]` is the default (also settable as `[plot] type = auto` in
  `.perfconfig`) and picks the chart from the data: analyze/disassembly
  rows with the required CFG columns and flow graphs use `cfg`, an explicit
  multi-value `xaxis` uses `line`, and benchmark or profile samples use `ecdf`.
  An explicit `-t`/`type=` overrides the automatic choice.

#### `compare`

- Two-sided Welch t-tests on the arithmetic mean and on the log scale
  (geometric mean), plus distribution-free permutation tests of both. The
  verdict is an intersection-union test: every finite p-value must reject, so
  the reported `p_value = max(p_mean, p_gmean, p_perm_mean, p_perm_gmean)`.
  Welch tests use the t distribution and do not assume equal variances; the
  permutation tests do not rely on the central limit theorem.
- `ci_low`/`ci_high` are BCa bootstrap intervals of the percentage effect, not
  normal-approximation intervals. They remain usable for noisy, skewed
  benchmark samples.
- `n_a`, `n_b`, and `n_required` report usable samples and the per-side sample
  count needed for 80% power to detect the observed effect. A fixed 30-sample
  rule is no longer used; small samples yield wide intervals and a permutation
  p-value floor rather than a significance claim.
- `p_value` is the raw combined p-value; `p_adjusted` applies the requested
  multiple-comparison correction (`holm` by default, `bh` for FDR, or `none`).
  `significant` means `p_adjusted < alpha`.
- Runs match on `mode` and every `data.*` value, not on benchmark name or
  binary. Different builds and names can be compared.
- Benchmark names carry a `-<8hex>` run-id suffix. Matching strips it only when
  it is exactly 8 hex characters: `func-1a2b3c4d` matches `func`;
  `func-zzzzzzzz` does not.
- Comparisons that cannot be evaluated (fewer than two usable samples, disjoint
  modes, failed test) are shown as `inconclusive` rows with `NaN` statistics
  instead of being dropped; a group with no challenger still shows its baseline.
- `diff` is `-` when not significant, else a signed percentage (`-` faster,
  `+` slower). A shown value therefore implies significance.

#### `system`

- `system info` reports CPU topology from sysfs.
- `system status` reports the tuning values for a profile
  (`performance` by default) without writing anything. It returns
  `setting,path,status`; `status` is the value `tune` would set, not a
  `tuned`/`untuned` verdict. Missing/unsupported controls and read failures
  report `unavailable`/`unsupported`/`denied`/`failed`.
- `system status --json FILE` writes a JSON tuning profile. Without `--profile`
  it captures the current values, so `system tune --profile=FILE` restores them;
  with `--profile` it writes that resolved profile.
- `system tune` applies `performance` by default. It has no hidden snapshot
  state; keep a profile file when you need to roll back.
- Presets:
  | Profile       | Intent                                                       |
  | ------------- | ------------------------------------------------------------ |
  | `performance` | Shared performance subset used by latency/throughput         |
  | `latency`     | Low jitter                                                   |
  | `throughput`  | Sustained throughput                                         |
  | `powersave`   | Powersave governor, `power` EPP, minimum frequency, no turbo |
  JSON profiles merge over the stock settings; `--profile.KEY=VALUE` overrides
  any leaf.
- Covered settings: governor, EPP, CPU frequency, turbo/boost, user-space
  `rdpmc`, SMT, ASLR, NMI/watchdog, NUMA balancing, THP/defrag, KSM,
  swappiness, stat interval, timer migration, perf limits,
  `perf_event_paranoid`, `kptr_restrict`, `sched_autogroup_enabled`,
  `sched_rt_runtime_us`, IRQ balance/affinity, power supply, `isolcpus`,
  `rcu_nocbs`, and `nohz_full`.
- `power_supply`, `isolcpus`, `rcu_nocbs`, and `nohz_full` are read-only checks:
  a mismatch is reported as `unsupported`, not written.
- `perf.system.test` runs the architecture-specific known-answer checks
  (`perf-system-test`) and returns the results frame; `attrs["ok"]` is true only
  when every check is within its documented range.
- `perf benchmark FILE --list` (also `perf analyze FILE --list` and
  `perf profile --list -- FILE`) lists `.perf.label` sections and functions.

# API

`import perf` is the public Python API. Measurement functions return a pandas
`DataFrame`; results can be passed directly between `perf.analyze`,
`perf.compare`, `perf.plot`, and `perf.optimize`.

```py
import pandas as pd
import perf

old = perf.benchmark("a.old:func", name="old", mode=["latency"], event=["cycles"])
new = perf.benchmark("a.new:func", name="new", mode=["latency"], event=["cycles"])

disasm = perf.analyze("a.new:func", args=new)
perf.compare(pd.concat([old, new]), baseline="old")
perf.plot(new, type=["ecdf"], event=["cycles"])
```

| API                                | Purpose                                                       |
| ---------------------------------- | ------------------------------------------------------------- |
| [`perf.benchmark`](#perfbenchmark) | Measure a snippet, function, or region with hardware counters |
| [`perf.analyze`](#perfanalyze)     | Disassemble and model per-instruction cost; join measurements |
| [`perf.profile`](#perfprofile)     | Trace labels and functions in a live process                  |
| [`perf.compare`](#perfcompare)     | Test whether result sets differ significantly                 |
| [`perf.optimize`](#perfoptimize)   | Rewrite an ELF using measured hotness                         |
| [`perf.plot`](#perfplot)           | Plot result frames and control-flow graphs                    |
| [`perf.system`](#perfsystem)       | Inspect, tune, and validate the host                          |
| [`perf.info`](#perfinfo)           | Read ELF metadata and CPU information                         |
| [`perf.data`](#perfdata)           | Read and query `perf.data`                                    |

- `perf.benchmark` frames are indexed by `file`, `name`, and `mode`.
- Other frames use a row index.
- Frames carry their inputs and metadata in `df.attrs` (for example `config`,
  `data`, `info`, `payload`, `debug`, and `decompile`).
- `perf.benchmark` frames also provide `df.to_json()` for the complete JSON
  envelope.

## Shared arguments

### `target`

`perf.benchmark` and `perf.analyze` take one `target`: a short string or a dict.

| Form                                                    | Meaning                      |
| ------------------------------------------------------- | ---------------------------- |
| `{"asm": "mov eax, 42"}`                                | Raw asm snippet, no file     |
| `{"file": "a.out", "symbol": "func"}`                   | Function of a binary         |
| `{"file": "a.out", "region": ["hot_begin", "hot_end"]}` | Region of a binary           |
| `{"file": "foo.s", "symbol": "foo"}`                    | Label of an assembly source  |
| `{"file": "foo.s", "region": ["foo", "bar"]}`           | Region of an assembly source |
| `"mov eax, 42"`                                         | Short asm snippet            |
| `"a.out:func"`                                          | Short function form          |
| `"a.out:hot_begin..hot_end"`                            | Short region form            |
| `"a.out:0x401000..0x401020"`                            | Address range of a binary    |

Raw snippets are Intel syntax. Mixed dict keys are rejected, and a bare file is
not a target; list its symbols with `perf benchmark FILE --list`.

### `data`

Input data constrains symbolic exploration and overrides synthesized values.

- Flat (`{"rdi": 15}`) and grouped (`{"regs": {...}, "mem": {...}}`) forms work.
- Keys are register names, `argN` aliases, or memory addresses.
- Scalars are fixed; lists are sampled per iteration.
- `{"0x4200000000:": "bytes"}` writes a byte range;
  `{"0x4200000000": 123}` writes one value.

```py
data = {
    "regs": {"rdi": 15, "rsi": [1, 2, 3]},
    "mem": {"0x4200000000": 123, "0x4200000100:": "hello"},
}
```

`arg0`, `arg1`, ... alias the integer argument registers. Harness-owned
registers such as `rsp`, `rip`, `r8`, and `r10` cannot be set.

### `event`

An event selects a counter or a result column. Events accept names, groups, and
wildcards:

```py
event = "cycles"  # one event
event = ["cycles", "instructions"]  # measured together
event = [["cycles"], ["instructions"]]  # separate measurements
event = "topdown-*"  # wildcard expansion
```

`perf.benchmark` defaults to `duration_time`; `perf.profile` defaults to
`cycles`. `perf.analyze` and `perf.plot` use `event` to select columns, and
`perf.compare` uses it to select metrics.

### `config`

- `config` is the same object as the CLI's `--config`.
- A dict is merged over the defaults.
- A list expands to every combination (the Cartesian product).
- A single value runs once.
- See the [CLI reference](../bin/README.md#config) for every nested form.

| Key                      | Values                                                                |
| ------------------------ | --------------------------------------------------------------------- |
| `seed`                   | Integer or string; `"random"` for a fresh seed per run                |
| `samples`                | Throughput samples per series (default `100`)                         |
| `iterations`             | Scalar trip count, or `{"min": ..., "max": ...}` for auto-calibration |
| `backend`                | `"loop"`, `"unroll"`, a per-mode map, or a list to sweep              |
| `backend.<name>.probes`  | Calibration runs (default `3`)                                        |
| `backend.<name>.runs`    | Measurement runs (default `10`)                                       |
| `backend.<name>.target`  | Target relative standard error (default `0.01`)                       |
| `backend.loop.count`     | Target copies per throughput trip (default `16`)                      |
| `backend.unroll.count`   | Unroll differential factor (default `5`)                              |
| `branch`                 | `predictable` / `unpredictable`, bool, dict, or list                  |
| `dcache`                 | `hot` / `warm` / `cool` / `cold`, hit rate, level map, or override    |
| `icache`, `dtlb`, `itlb` | Single-tier forms of the same cache/TLB selectors                     |
| `code`                   | `[{"align": <power-of-two>}]`                                         |
| `stack`                  | `size`, `align`, and `mode` (`random`, `zero`, `fixed`)               |
| `heap`                   | `size` and `mode`                                                     |
| `func`                   | `align` and `order` (`as-is` or `random`)                             |
| `thread`                 | `numa`, `affinity`, and `priority` alternatives                       |
| `external`               | `lib`, `stdout`, and `stderr`; booleans or lists to sweep             |
| `source.backend`         | `auto`, `debug`, or `decompile` for `perf.analyze(event=["source"])`  |
| `assembly.syntax`        | `intel` (default) or `att` for the `assembly` column                  |

Cache/TLB shortcuts:

- A number is a hit-rate shorthand: `{"dcache": 50}` means 50% L1d.
- `dcache` has `L1`, `L2`, and `L3`; `icache`, `dtlb`, and `itlb` have `L1`.
- Register and address overrides apply to the memory a register points at:
  `{"dcache": {"L1": {"arg0": "cold"}}}`.

```py
config = {
    "seed": 123,
    "samples": 100,
    "iterations": {"min": 100, "max": 16_384},
    "backend": {"latency": "unroll", "throughput": "loop"},
    "branch": ["predictable", "unpredictable"],
    "dcache": ["hot", "cold"],
}
```

## `perf.benchmark`

### Synopsis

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
    auto_backend=False,
    debug=False,
) -> pd.DataFrame
```

- The target is explored symbolically first, so branches and input-dependent
  paths are covered.
- A harness loop is JIT-compiled around it.
- `mode`:
  - `["latency"]` reports one row per loop trip.
  - `["throughput"]` reports one row per sample.
  - Both is the default.
- `backend`:
  - Usually leave it unset.
  - `"loop"` calls the target once per trip.
  - `"unroll"` measures a differential of N versus 2N copies for very short
    snippets.
  - `auto_backend=True` applies the CLI's cache-aware choice automatically.
- `setup` and `teardown`:
  - Run once before and after the measurement loop.
  - Accept `FILE:SYMBOL` or a snippet.
- `argv`:
  - Full argument list, including `argv[0]`.
  - Sets `rdi`, `rsi`, and `rdx`; do not also set them in `data`.
- `env` is a list of `KEY=VALUE` strings.
- `debug=True` prints the resolved config, states, synthesized data, and runs
  to stderr.
- Returns rows with `file`, `name`, `mode`, `operations`, `data.*`, `config.*`,
  and counter columns; `name` labels the run.

### Example

```py
bench = perf.benchmark(
    "a.out:func",
    mode=["latency"],
    event=["cycles", "instructions"],
    config={
        "seed": 123,
        "branch": "unpredictable",
        "dcache": ["hot", "cold"],
    },
)

bench[["cycles", "instructions"]]
bench.to_json(indent=2)
```

Sweeping two config values returns both variants in one frame:

```py
bench = perf.benchmark(
    "a.out:func",
    mode=["latency", "throughput"],
    config={"dcache": ["hot", "cold"], "branch": ["predictable", "unpredictable"]},
)
```

Run a `main` function with program arguments:

```py
bench = perf.benchmark(
    "/usr/bin/tree:main",
    mode=["latency"],
    argv=["/usr/bin/tree", "/path/to/folder"],
    env=["LANG=C.UTF-8"],
)
```

## `perf.analyze`

### Synopsis

```py
perf.analyze(
    target=None,
    name=None,
    *,
    event=None,
    args=None,
    config=None,
    data=None,
    setup=None,
    teardown=None,
    filter=None,
) -> pd.DataFrame
```

- Disassembles the target and adds modelled latency and throughput from OSACA.
- Returns one row per instruction; no harness is run.
- `event` selects the output columns:
  - The default includes `file`, `name`, `index`, `address`, `encoding`,
    `size`, `latency`, `throughput`, `assembly`, and all `data.*` columns.
  - `"*"` selects everything.
  - Expressions such as `instructions/cycles` are evaluated.
  - `config={"assembly": {"syntax": "att"}}` renders AT&T syntax instead of the
    default Intel syntax.
- `event=["source"]` adds a DWARF or decompiled source column:
  - Combining `assembly` and `source` interleaves source lines between
    instructions.
  - Select the backend with `config={"source": {"backend": "debug"}}`,
    `"decompile"`, or `"auto"`, optionally with a language suffix such as
    `decompile.go`.
- `args` joins a benchmark, profile, or `perf.data` frame on instruction
  address.
- `filter` is a pandas query applied after the join; `data.*` cells are lists,
  so test membership with `in`.
- Source listings are also available in `df.attrs["decompile"]`.

### Example

```py
disasm = perf.analyze("a.out:func")
disasm = perf.analyze(
    "a.out:func",
    event=["index", "assembly", "latency", "throughput"],
)

# join measured counters onto the listing
disasm = perf.analyze("a.out:func", args=bench)
disasm = perf.analyze(
    "a.out:func",
    args=perf.data.parse(["perf.data"]),
    filter="cycles > 100",
)

# inspect the input state that reaches a path
disasm = perf.analyze("a.out:func", filter="15 in `data.rdi`")

# source annotation
disasm = perf.analyze(
    "a.out:func",
    event=["assembly", "source"],
    config={"source": {"backend": "decompile.go"}},
)
```

## `perf.profile`

### Synopsis

```py
perf.profile(
    cmd,
    event=None,
    filter=None,
    buffer_size=65536,
) -> pd.DataFrame
```

- Runs a command under `ptrace` and patches tracked addresses with counter
  detours.
- No recompilation or harness is needed.
- `cmd` is a command list or a shell string.
- `filter` is a label, function name, hex address, `(begin, end)` pair,
  `"begin..end"` string, or `perf.data.region(...)`; it defaults to `main`.
- `event` defaults to `cycles`.
- `buffer_size` is the size of the shared hit ring.
- Returns one row per tracked hit or region pair with `name`, `iteration`,
  `operations`, the requested counters, and `file`/`mode` columns.
- The complete JSON envelope is in `df.attrs["payload"]`.

### Example

```py
trace = perf.profile(
    ["./a.out", "--help"],
    event=["cycles", "instructions"],
    filter=["hot_begin..hot_end"],
)

perf.plot(trace, event=["cycles"])
```

Track several points at once:

```py
trace = perf.profile(
    "./a.out",
    event=["cycles"],
    filter=["main", "work_begin..work_end", "0x401000"],
)
```

## `perf.compare`

### Synopsis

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
) -> pd.DataFrame
```

- Compares variants with Welch t-tests, permutation tests, and BCa bootstrap
  intervals on the mean and geometric mean.
- At least two usable samples per side are needed to estimate variance; there is
  no fixed 30-sample threshold.
- `baseline` defaults to the first variant in sort order; pass it explicitly.
- `variant` is detected from `name`, `file`, or the data source unless given.
- `on` selects grouping columns and defaults to `mode` plus every `data.*`
  value, so runs match on the same benchmark conditions rather than on binary
  or name.
- With no `event`, every per-operation metric is compared.
- `filter` narrows the input before grouping.
- `correction` adjusts p-values across all rows: `holm` (default), `bh`, or
  `none`.
- Returns one row per event and group with `event`, `baseline`, `challenger`,
  `mode`, `diff`, `ci_low`, `ci_high`, `p_value`, `p_adjusted`, `alpha`,
  `significant`, `n_a`, `n_b`, and `n_required`.
- `diff` is a signed percentage; negative means the challenger is faster.
- `n_required` is the per-side sample count needed for 80% power against the
  observed effect.
- Rows that cannot be tested (too few samples, disjoint modes, failed test) are
  kept as `inconclusive` with `NaN` statistics.

### Example

```py
old = perf.benchmark("a.old:func", name="old", mode=["latency"], event=["cycles"])
new = perf.benchmark("a.new:func", name="new", mode=["latency"], event=["cycles"])

result = perf.compare(
    pd.concat([old, new]),
    event=["cycles/operations"],
    baseline="old",
    alpha=0.05,
)
```

Compare a named subset:

```py
result = perf.compare(
    pd.concat([old, new]),
    baseline="old",
    filter="mode == 'latency'",
)
```

## `perf.optimize`

### Synopsis

```py
perf.optimize(
    exec=None,
    output=None,
    data=None,
    opt=None,
    config=None,
    dry_run=False,
) -> pd.DataFrame
```

- Rewrites an ELF with measured-data-guided passes.
- `data` is required and must be non-empty: pass a benchmark, profile, or
  analyze frame, a JSON file, a directory of results, or a `perf.data` file.
  Missing or unusable data raises `ValueError`.
- `opt` selects passes from `peephole`, `branch`, `layout`, and `align`; it
  defaults to all of them.
- `config` accepts `{"layout": {"align": 16, "order": "hot-first" | "as-is"}}`.
- `output` defaults to `EXEC.opt<EXT>`.
- `dry_run=True` computes the plan without writing.
- Returns one row per function with `name`, `address`, `new_address`, `size`,
  `new_size`, `hotness`, and `moved`.
- Pass statistics and fixup counts are in `df.attrs`.
- Layout and alignment need a PIE binary:
  - Non-PIE binaries keep their original layout.
  - Binaries with exception tables keep their original layout.
  - Functions that cannot be moved safely keep their original layout.
  - The reason is in `df.attrs["layout_skipped"]`.

### Example

```py
bench = perf.benchmark("a.out:hot", mode=["throughput"], event=["cycles"])

plan = perf.optimize(
    "a.out",
    data=bench,
    opt=["peephole", "branch"],
    dry_run=True,
)

optimized = perf.optimize(
    "a.out",
    output="a.out.opt",
    data=[bench],
    opt=["peephole", "branch", "layout"],
    config={"layout": {"align": 32, "order": "hot-first"}},
)
```

## `perf.plot`

### Synopsis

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

- Plots a result frame or a control-flow graph.
- `type` is a chart name or list: `auto`, `ecdf`, `point`, `scatter`, `line`,
  `hist`, `bar`, `box`, `boxen`, `rug`, `kde`, `violin`, `strip`, `swarm`, or
  `cfg`.
- The default `auto` uses `cfg` for disassembly/analyze rows, `line` when
  `xaxis` is set, and `ecdf` otherwise.
- With no `event`, `duration_time` is charted when present; otherwise every
  measured event is charted.
- `groupby` defaults to the frame identity.
- `filter` is applied before plotting.
- With `output=`, the chart is written to a file or directory and the written
  paths are returned.
- Without `output=`, it is shown using the terminal or an interactive backend.
- `config` accepts matplotlib rcParams plus `style`, `backend`, `logx`, `logy`,
  and `cfg` (`static` or `emulated`); set a global default with
  `perf.plot.config = {...}`.

### Example

```py
perf.plot(bench, type=["ecdf"], event=["cycles"])
perf.plot(bench, type=["line"], xaxis="iterations", yaxis="cycles")
perf.plot(disasm, type=["cfg"], output="cfg.svg")
perf.plot(bench, type=["ecdf"], output="charts/")
```

```py
perf.plot.config = {"style": "dark_background", "figure.figsize": [12, 6]}
```

## `perf.system`

### `perf.system.info`

```py
perf.system.info(fields=None) -> pd.DataFrame
```

- Reports CPU topology, frequency, and cache sizes.
- `fields` selects columns from `cpu`, `core`, `numa`, `arch`, `platform`,
  `vendor`, `model`, `family`, `stepping`, `freq`, `L1i`, `L1d`, `L2`, and
  `L3`.

```py
info = perf.system.info(fields=["cpu", "freq", "L1d", "L2", "L3"])
print(perf.info.format_hz(info["freq"].iloc[0]))
```

### `perf.system.status`

```py
perf.system.status(profile=None, *, overrides=None) -> pd.DataFrame
```

- Reports what tuning would set without writing anything.
- `profile` defaults to `performance`; `powersave` reports the low-power
  profile.
- `overrides` is a dict or a list of `"key=value"` strings.
- Returns `setting`, `path`, and `status`, where `status` is the value `tune`
  would apply (or `unavailable`/`unsupported`/`denied`/`failed`).
- `df.attrs["profile"]` holds the current values as a JSON-ready tuning profile.

```py
perf.system.status("latency")
perf.system.status(overrides={"swappiness": 0})
```

### `perf.system.tune`

```py
perf.system.tune(profile=None, *, overrides=None, dry_run=False) -> pd.DataFrame
```

- Applies a tuning profile; `profile` defaults to `performance`.
- Profiles: `performance`, `powersave`, `latency`, `throughput`, or a JSON
  profile file.
- `overrides` is a dict or a list of `"key=value"` strings.
- `dry_run=True` shows the plan without writing.
- Returns `setting`, `path`, `before`, and `after`.

```py
perf.system.tune(dry_run=True)
perf.system.tune("latency", overrides={"swappiness": 0})
perf.system.tune(overrides=["governor=performance", "aslr=false"])
```

### `perf.system.test`

```py
perf.system.test(cpu=None, iterations=20, samples=1) -> pd.DataFrame
```

- Runs the architecture-specific known-answer checks.
- `cpu` defaults to the first online CPU.
- Returns one row per check with `property`, `measured`, `documented`, `unit`,
  `delta`, `status`, `detail`, and `source`.
- `df.attrs["ok"]` is true only when every check passes.

```py
checks = perf.system.test(cpu=0, iterations=20)
assert checks.attrs["ok"]
```

## `perf.info`

| Function                         | Returns                                                   |
| -------------------------------- | --------------------------------------------------------- |
| `perf.info.metadata(file)`       | `kind`, `begin`, `end`, `size`, `name` per label/function |
| `perf.info.asm_labels(file)`     | `(name, offset, size)` tuples for an asm source           |
| `perf.info.cpuinfo(fields=None)` | The CPU table used by `perf.system.info`                  |
| `perf.info.format_hz(hz)`        | Short frequency string such as `2.7Ghz`                   |
| `perf.info.hostname()`           | Host name                                                 |

```py
meta = perf.info.metadata("a.out")
functions = meta[meta["kind"] == "func"]
labels = perf.info.asm_labels("snippet.s")
perf.info.format_hz(2_700_000_000)
```

## `perf.data`

| Function                                        | Returns                                             |
| ----------------------------------------------- | --------------------------------------------------- |
| `perf.data.samples(path, bin=None, fields=...)` | Long `perf script` rows                             |
| `perf.data.parse(paths, bin=None)`              | Wide event table from one or more `perf.data` files |
| `perf.data.metrics(df, events=None)`            | Pivot long samples into one column per event        |
| `perf.data.query(df, expression)`               | Pandas query with list-aware `data.*` support       |
| `perf.data.region(begin, end=None)`             | Normalized `(begin, end)` region tuple              |

```py
raw = perf.data.samples("perf.data")
table = perf.data.parse(["perf.data"])
filtered = perf.data.query(table, "cycles > 100")
region = perf.data.region("hot_begin", "hot_end")
```

`perf.data.samples` requires the system `perf` binary; use `bin=` to point at a
different one. `perf.data.parse` adds a `file` column when several files are
given.

## Examples

```py
import perf

# info
print(perf.system.info())

# tune
perf.system.tune()
print(perf.system.status())

# validate
print(perf.system.test())

# profile
df = perf.profile(["./a.out"], event=["cycles"], filter=["hot_begin..hot_end"])

# benchmark
df = perf.benchmark("rdtsc")
df = perf.benchmark("imul eax, 0", event=["cycles"])
df = perf.benchmark("snippet.s:label", mode=["latency"])
df = perf.benchmark("a.out:func", event=["cycles", "instructions"])
df = perf.benchmark("a.out:func", event=["L1-dcache-load-misses"])
df = perf.benchmark("a.out:func", event=["topdown-*"])
df = perf.benchmark("a.out:0x401000..0x401020")
df = perf.benchmark("a.out:hot_begin..hot_end")
df = perf.benchmark("mov rax, [rdi]", data={"rdi": 0x42000000000, "0x42000000000": 123})
df = perf.benchmark("/usr/bin/tree:main", mode=["latency"])
df = perf.benchmark("/usr/lib/llvm-20/lib/libc++.so:std::__1::to_string(int)")

# compare
v1 = perf.benchmark("clang.out:func_v1")
v2 = perf.benchmark("gcc.out:func_v2")
print(perf.compare(pd.concat([v1, v2]), baseline="func_v1"))

# analyze
df = perf.analyze("a.out:func")
df = perf.analyze("a.out:func", event=["assembly"])
df = perf.analyze("a.out:func", event=["index", "assembly", "data*"])
df = perf.analyze("a.out:func", filter="latency > 4")
df = perf.analyze("a.out:func", filter="15 in `data.rdi`")
df = perf.analyze("a.out:func", data=[perf.data.parse(["perf.data"])])

# optimize
df = perf.optimize("a.out", data=["data/"])
df = perf.optimize("a.out", data=["data/"], opt=["peephole", "branch"])

# view/plot
df = perf.benchmark("a.out:func", event=["cycles", "instructions"])
print((df["instructions"] / df["cycles"])
perf.plot(perf.benchmark("a.out:func"))
perf.plot(perf.analyze("a.out:func"))
```

# How it works

## 1. A harness around the target

- `perf benchmark` JITs a loop around the measured snippet.
- `latency` times one call per iteration.
- `throughput` times the whole loop.
- Registers:
  - `r8` is the trip count.
  - `r10` is the output cursor.
  - `{t0}`/`{t1}` are the counter reads.
  - `rdi` is zeroed before `{setup}`.
  - Per-iteration data registers are reloaded from the per-iteration buffer
    after `{t0}`.
- The prologue keeps `rsp` 16-byte aligned so the `call` into the target is
  ABI-correct (`src/perf/arch/x86_64.py: _BENCH`):

```asm
; latency: per-iteration sample
mov r8, [rdi]                 ; iterations
.perfloop:
    ; {data}  steer: values + cache/TLB tier for this iteration
    ; {data2} prime: regs for this iteration (after t0)
    ; {t0}    counter prologue
    ; {code}  guard + call rax (+ lfence) / raw asm snippet
    ; {t1}    counter epilogue
    dec r8
    jnz .perfloop

; throughput: one timed run of the whole loop
    ; {data}  steer once
    ; {data2} explicit register reload
    ; {t0}
.perfloop:
    ; {data_iter} regs per iteration
    ; {code}   count copies per trip (backend.loop.count, default 16)
    dec r8
    jnz .perfloop
    ; {t1}
```

- Only the target's own instructions are reported.
- Harness timing, steering, register priming, value writes, and the call
  sequence are subtracted by the differential rather than attributed to the
  target.
- Throughput repeats the target `backend.loop.count` times per loop trip so
  loop control does not dominate sub-cycle operations.
- One row's `operations` is the trip count times that repeat count.
- For `unroll`, labels are renamed per copy (`<label>__unroll<N>`), including
  inline labels written after `;`, so labeled snippets assemble.

## 2. Counters without syscalls

`duration_time` uses `rdtsc`/`rdtscp`; every other event uses `rdpmc` (needs
`perf system tune --profile=latency` once). Counter reads need no syscall:

```asm
; t0 (duration_time; baseline in r11, r10 = output cursor)
push rcx
lfence
rdtsc
shl rdx, 32
or rax, rdx
mov r11, rax
lfence
pop rcx
; t1
push rcx
rdtscp
shl rdx, 32
or rax, rdx
lfence
sub rax, r11
mov [r10], rax
add r10, 8
pop rcx
```

- Overhead is subtracted differentially:
  - `loop` measures an empty snippet, or for a binary target a call to a
    zero-cost `ret` stub.
  - It subtracts the median in latency or the minimum in throughput.
  - When a repeatable snippet's loop latency is at or below timer resolution,
    `loop` re-measures it with the unroll differential.
  - `unroll` measures N vs 2N snippet copies, or N calls to the `ret` stub vs N
    calls to the target, and divides by N (`backend.unroll.count`, default `5`).
  - Zero deltas are kept; negative timer noise is clamped to zero.
  - The raw-count fallback is only used when a counter could not be read.
- Timing events report their minimum and count events their mean.
- `unpredictable` branch runs draw a fresh random input sequence for every run,
  so the predictor cannot learn a sequence replayed across runs.
- The resolved backend and its options are written back into `backend`, keyed
  by backend name, so the output rows carry them.

`iterations` is the loop-trip count. A scalar pins it; otherwise
`iterations.min/max` is a calibration window.

| Setting                 | Default      | Effect                                                                 |
| ----------------------- | ------------ | ---------------------------------------------------------------------- |
| `iterations`            | `100..16384` | Scalar pins the trip count; `{"min": ..., "max": ...}` sets the window |
| `samples`               | `100`        | Throughput only; latency ignores it                                    |
| `backend.<name>.probes` | `3`          | Runs used by the sizing probe                                          |
| `backend.<name>.runs`   | `10`         | Measurement runs                                                       |
| `backend.<name>.target` | `0.01`       | Target relative standard error                                         |
| `backend.loop.count`    | `16`         | Copies per throughput trip                                             |

- Throughput rows:
  - The harness takes `samples * backend.<name>.runs` whole-loop runs.
  - It reports one row per sample: the minimum over that sample's `runs` runs.
  - One row covers `iterations * backend.loop.count` operations.
- Latency rows:
  - It ignores `samples`.
  - It reports one row per trip, measured over `backend.<name>.runs` runs.
- Probe sizing:
  - The probe runs at `min` trips.
  - Latency raises it to `64` trips per discovered state, capped at `max`.
  - Harness overhead is re-measured at the probe trip count.
  - The probe timing series is collected with that overhead subtracted.
- Throughput planning:
  - Grow the trip count until robust timer noise (MAD, falling back to
    standard deviation) is a `target` fraction of one whole-loop sample.
  - Adding trips lengthens the sample; it does not shrink proportional jitter.
- Latency planning:
  - It plans per data state, using the median's relative standard error from
    MAD: `(1.253 * 1.4826 * MAD / (target * median))^2`.
  - A state needs at least four finite samples.
  - The worst state wins; a usable plan keeps at least `512` trips per state.
  - The total is states times per-state trips, clipped to `[min, max]`.
  - States are the discovered models, or the least common multiple of
    list-valued `data` lengths, split per trip from the `data.*` slots.
  - If the probe has too few finite samples, the plan falls back to
    `iterations.min`.
- Final measurement:
  - Overhead is re-measured at the chosen trip count, so the subtracted harness
    cost always matches the measured loop length.
  - Pinning `iterations` measures workload and overhead at that same count.

## 3. Inputs are discovered, not guessed

- `explore` lifts the target to VEX IR and explores with `angr`.
  - Functions use `call_state` so the ABI prototype is honored.
  - Regions and snippets use `blank_state` plus a mapped stack.
  - Registers start symbolic (`claripy.BVS`).
  - Explicit `--data` scalar registers are constrained; list values stay
    symbolic.
  - Explicit pages are mapped.
  - Memory reads/writes are recorded with `mem_read`/`mem_write` breakpoints.
  - Exploration runs `simgr.explore(find=ret_addrs)` so one run covers every
    code path.
- Raw asm is assembled at `_SETUP_BASE`; unknown registers are pinned to scratch
  pages so pointer derefs do not fault, and `find` is the end of the snippet.

```asm
cmp edi, 0
jle .else
mov eax, 1
ret
.else:
mov eax, 2
ret
```

- Exploration finds both `ret`s, so one benchmark run covers both branches.
- Each found state is solved with the SMT solver:
  - Registers and recorded memory are `eval`'d to concrete models.
  - A symbolic return value (`If`-tree over `BVV` leaves) forks the state once
    per leaf.
  - For `branch.*.mem = predictable` addresses, the solver records
    `branch_deps`, so predictable runs can pin exactly those inputs.

Data synthesis (`_per_iter_data`) builds a per-iteration table:

- One row per register, plus one value row per address.
- Indices run backwards as `r8 = iterations - it`.
- Each iteration picks one model: contiguous blocks of each model when
  `predictable`, random when `unpredictable`.
- Explicit `--data` wins. With no `--data`, sampling cycles through all
  paths/values.
- Each explored state is replayed once before measuring; a state whose data
  does not come back is dropped rather than hanging the harness.

- `perf analyze` reports the same states:
  - `data.<reg>` is the solved value of each register a state pins.
  - `data.<addr>` is the value a state has at an address it read or wrote.
  - Every `data.*` cell is a list, so a value is never mistaken for a scalar.
  - `--filter` takes a pandas query; `in` tests a list:
    ``--filter '15 in `data.rdi`'``.

## 4. Cache, TLB, and branch state

- `evict()` assigns every address a tier per iteration: `L1d`, `L2`, `L3`,
  `DRAM`, plus `L1i` and `TLBd`/`TLBi`.
- `hot` keeps everything in `L1`; `cold` flushes to `DRAM`.
- Per-tier hit rates or per-address levels split addresses across tiers.
- Per-trip steering belongs to `latency`; `throughput` establishes it once
  before the loop, so its rows describe steady state.

```asm
mov rax, [0x...]             ; L1d: touch + fence (stays resident)
mfence
mov r12, 0x...               ; L2: flush, fence, prefetch into L2
clflushopt [r12]
mfence
prefetcht1 [r12]
mov r12, 0x...               ; L3: flush, fence, prefetch into L3
clflushopt [r12]
mfence
prefetcht2 [r12]
mov r12, 0x...               ; DRAM: flush only
clflushopt [r12]
mfence
```

- The `TLBd`/`TLBi` tiers are orthogonal to the cache tier of the same address:
  an address can be `L1d` hot and `TLBd` cold at the same time and gets both
  the cache op and a ring-3 `mprotect` protection toggle.
- Both ends of the pair must change the PTE or the kernel makes `mprotect` a
  no-op; the two protections differ in exactly one bit.
- Pages within 64 pages of each other (up to 512 pages per call) coalesce into
  one range, and a range never covers a page the harness does not own.
- `dtlb` applies to addresses the target loads/stores.
- `itlb` and `icache` apply to the pages its code lives at.
- Both take a global rate and per-address or per-register overrides; a numeric
  value is a `hit_rate` shorthand.
- `branch` selects predictability globally or per `regs`/`mem` entry and takes
  exactly two values:
  - `predictable` replays each model/value in contiguous blocks and pins
    branch dependencies.
  - `unpredictable` samples an index at random.
  - Dict leaves may be lists to sweep.

## 5. Live profiling without a harness

- `perf profile` patches each tracked address with a 5-byte direct jump to a
  trampoline.
- The trampoline claims a slot in a shared per-process ring buffer and records
  the counter deltas.
- Every trampoline reserves the 128-byte red zone first, so pushes never
  overwrite live leaf stack data.
- A label detour looks like this:

```asm
sub rsp, 128                    ; reserve the red zone
pushfq
push rax
push rcx
push rdx
push r11
mov  r11, <ring_base>
mov  rax, [r11 + 8]             ; head
mov  rcx, rax
and  rcx, <cap_mask>
shl  rcx, <slot-stride-log2>
lea  rdx, [rax + 1]             ; reserve slot
mov  [r11 + 8], rdx
lea  r11, [r11 + rcx + 64]      ; slot address
mov  dword ptr [r11], <point_id>
mov  qword ptr [r11 + 8], rax   ; sequence number
lfence
mov  ecx, <pmc-index>
rdpmc                           ; raw counter (or rdtsc for duration_time)
shl  rdx, 32
or   rax, rdx
mov  [r11 + 16], rax
pop  r11
pop  rdx
pop  rcx
pop  rax
popfq
add rsp, 128
; <relocated original instructions>
jmp  <resume address>
```

- The overwritten instructions are disassembled, relocated, and emitted between
  the recording block and the jump back:
  - RIP-relative operands are fixed up.
  - Short branches are expanded to rel32.
- Function entry patches push the real return address onto a per-thread shadow
  stack indexed by the TLS thread id.
- The saved slot is rewritten with the trampoline's exit stub; the original file
  on disk is untouched.
