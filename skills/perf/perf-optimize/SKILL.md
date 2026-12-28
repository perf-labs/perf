---
name: perf-optimize
description: "Rewrite an x86-64 ELF executable from measured hotness with perf optimize (peephole, branch folding, function layout, alignment), prove equivalence of changed functions, and verify speedups with perf benchmark and perf compare."
---

# Hotness-guided binary optimization

Use `perf optimize` when measured hotness justifies a binary-level rewrite
without a rebuild — peephole/branch fixups, function layout/alignment — or to
inspect function hotness from collected data. It does not redesign algorithms
or data structures; if the dominant bound is memory/ILP/algorithmic, change the
source instead.

## Commands

```sh
# DATA is required after `--` (non-empty)
perf optimize ./app --list -- bench.json
perf optimize ./app --list --json > hot.json -- bench.json
perf optimize ./app --dry-run -- bench.json

# rewrite; default output is EXEC.opt<EXT> (a.out -> a.opt.out)
perf optimize ./app -- bench.json
perf optimize ./app -o ./app.opt --opt peephole,branch --json > report.json -- bench.json
perf optimize ./app -o ./app.opt --opt layout --config.layout.align=64 -- data/
perf optimize ./app -o ./app.opt -- bench.json profile.json perf.data
```

| Option / config              | Meaning                                                                                         |
| ---------------------------- | ----------------------------------------------------------------------------------------------- |
| `EXEC`                       | 64-bit x86-64 ELF binary to rewrite                                                             |
| `DATA ...`                   | benchmark/profile/analyze JSON, a directory of result files, or `perf.data` (via `perf script`) |
| `-o`, `--output-binary PATH` | output binary path; default `EXEC.opt<EXT>` (e.g. `a.opt.out`)                                  |
| `--json`                     | write optimization report JSON to stdout instead of the table                                   |
| `--output FILE`              | write report output to FILE instead of stdout (`-` means stdout)                                |
| `--opt LIST` / `config.opt`  | passes: `peephole`, `branch`, `layout`, `align` (default from `[optimize] opt`)                 |
| `--config.layout.align=N`    | function alignment power of two for `layout`/`align`                                            |
| `--config.layout.order=...`  | `hot-first` or `as-is` function order                                                           |
| `--dry-run`                  | plan/report without writing output                                                              |
| `--list`                     | list functions with hotness instead of optimizing; still requires data                          |
| `--debug`                    | print config, exploration states, and proof results to stderr                                   |
| `-q`, `--quiet`              | hide terminal progress bar on stderr                                                            |

Data is collected from measured artifacts; hotness is normalized per source and
combined by symbol. Use data for the **same binary** you are rewriting. A
missing/empty/unsupported DATA path is an error; if no usable profiling data is
found, `perf optimize` reports it rather than fabricating hotness. `perf.data`
accepts sample weights from linux-perf (`perf record`), parsed through system
`perf script`; benchmark/profile/analyze JSON envelopes and directories of
results are also accepted.

## Passes and guarantees

| Pass       | What it does                                                                          | Limits / guarantees                                                                                                                  |
| ---------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `peephole` | Local instruction-level rewrites guided by hotness                                    | Preserves function size; each changed function is proven equivalent before it is kept; unproven rewrites fall back to original bytes |
| `branch`   | Branch folding/rewrites guided by hotness                                             | Preserves function size; same per-function equivalence proof and fallback                                                            |
| `layout`   | Reorder whole functions, fix references, align functions according to hotness/options | Skipped for non-PIE binaries or unsafe images (original layout kept; report gives reason)                                            |
| `align`    | Function alignment from hotness/config                                                | Power-of-two alignment; same layout safety constraints                                                                               |

- Pass selection combines `--opt` (comma list or repeated) with `[optimize]`
  config; `config.layout.align` / `layout.order` tune layout/align. `--config`
  takes JSON or perfconfig INI, inline JSON, or `-` stdin; dotted overrides win
  over `--config FILE`; `--KEY=VALUE` is shorthand for `--config.KEY=VALUE` when
  not a native option.
- Equivalence checks are symbolic (`perf.mca.prove`); exploration limits come
  from `backend.explore.*` (0 = unlimited steps/states/branches/time budget;
  time budget is in seconds when nonzero). If exploration cannot prove a rewrite, the original bytes are kept;
  inspect `--debug`/report for fallbacks. Increasing exploration limits costs
  time but may prove more rewrites.
- Output defaults to `EXEC.opt<EXT>`; `--dry-run` prints the plan without
  writing. Layout/align may be skipped by safety policy; always check the
  report/JSON for `layout` skipped status before claiming layout was applied.

## Verify and decide

1. **Semantic equivalence:** compare `perf analyze` listings/proofs of original
   and optimized code for changed functions where applicable, and run the
   target's normal correctness tests.
   ```sh
   perf analyze ./app:hot -e assembly-intel --json > old.json
   perf analyze ./app.opt:hot -e assembly-intel --json > new.json
   perf compare --json > proof.json -- old.json new.json
   ```
2. **Measured speed:** benchmark original and optimized with identical
   arguments on both sides (default sweep; explicit pinning only in a narrowed
   investigation), then decide with `perf compare`; check that the
   expected slot/counter moved (see [`benchmark`](../perf-benchmark/SKILL.md)
   and [`compare`](../perf-compare/SKILL.md)).
   ```sh
   perf benchmark ./app:hot -n old -m throughput -e cycles,instructions --json > old-bench.json
   perf benchmark ./app.opt:hot -n new -m throughput -e cycles,instructions --json > new-bench.json
   perf compare -b old -e cycles/operations,instructions/operations -- old-bench.json new-bench.json
   ```
3. Keep the original binary until the change is accepted; remove scratch
   binaries afterwards. Restore any host tuning you applied.

## Pitfalls

- **Wrong hotness data.** Hotness keyed by function name from a different
  binary/build can reorder the wrong functions; collect data for this ELF.
- **No hotness source.** `perf optimize` requires non-empty data; a profile
  without usable symbols/hotness errors or yields no candidates.
- **Non-PIE/unsafe images.** `layout`/`align` keep original layout on non-PIE
  or unsafe images; do not claim layout speedups if the report says skipped.
- **Unproven rewrites.** `peephole`/`branch` silently keep originals when the
  proof fails; check the report/debug output instead of assuming every site
  changed.
- **Expecting `--json` to choose the binary path.** `--json` writes the report
  to stdout (use `--output FILE` or redirect with `>` to save it);
  `-o/--output-binary` selects the optimized binary path (both can be used
  together).
- **Proof is not speed.** Equivalence guarantees semantics, not a faster
  program. Always measure old vs optimized and require a mechanism.
- **Binary-only fixes are local.** Layout/alignment/peephole cannot fix an
  algorithmic, memory-hierarchy, or threading design problem; go back to
  attribution if the dominant bound is elsewhere.

See [`bin/README.md`](../../../bin/README.md#perf-optimize) and
[`src/README.md`](../../../src/README.md#optimize).

## Python API

`perf.optimize(...)`. See [`src/README.md`](../../../src/README.md#api).
