---
name: perf-compare
description: "Decide whether a measured performance change is real with perf compare: Welch/permutation/bootstrap statistics, multiplicity correction, power, confidence intervals, inconclusive rows, and symbolic equivalence proofs for analyze outputs."
---

# Statistical and equivalence verdicts

`perf compare` is the verdict tool. Side-by-side tables, medians, plots, or
linux-perf `perf diff` symbol deltas are observations, not statistical
verdicts. Fix `--alpha` and `--correction` before looking at the result; defaults
live in `src/perf/cfg.ini` (`[compare]`), see
[`src/README.md`](../../../src/README.md).

## Comparing benchmark/profile measurements

Benchmark both sides with identical arguments — same mode, events, data, and
config (the default sweep; explicit pinning only in a narrowed
investigation; see [`benchmark`](../perf-benchmark/SKILL.md)). Keep it identical
on both sides.

```sh
perf benchmark a.old:func -n old -m latency -e cycles,instructions --json > old.json
perf benchmark a.new:func -n new -m latency -e cycles,instructions --json > new.json
perf compare -b old --json > compare.json -- old.json new.json

# default: --sort-by=-diff (largest diff first); use +diff or name,diff for others
perf compare -e '@ipc,@branch-miss-rate' --sort-by=+diff -- old.json new.json
perf compare --sort-by=-name,+diff -- old.json new.json
perf compare --alpha 0.05 --correction holm -- old.json new.json
perf compare -g 'mode,@config,data.*' -- old.json new.json
```

Runs match on the `-g/--group-by` keys (default: `mode` plus standard
config/data parameters), **not** on name or binary. Give distinct `-n` names (or
distinct `file` labels) and a `-b/--baseline FILE:NAME` (required when the same
function name exists in multiple binaries; otherwise a unique variant label is
accepted); each group needs at least two usable samples per side and a shared
`mode`. A differing `config.*` or `data.*` creates a separate group rather than
a baseline-vs-challenger row. The compare output is pipeable into `perf view`
and `perf plot`, and `--json` emits record JSON.

## What the test computes

For each matched group and metric:

- two-sided **Welch t-tests** on the arithmetic mean and on the log scale
  (geometric mean), allowing unequal variances;
- **permutation tests** on the mean and geometric mean, distribution-free;
- every **finite** p-value must reject: `p_value` is the maximum of the finite
  tests;
- `p_adjusted` applies the requested multiple-comparison correction:
  `holm`, `bh` (Benjamini-Hochberg FDR), or `none` (the default comes from
  `[compare] correction`);
- `significant` is `p_adjusted < alpha`;
- `ci_low`/`ci_high` are BCa bootstrap confidence intervals in percentage
  units, for a visible effect-size range;
- `n_a`/`n_b` are usable sample counts, and `n_required` is the per-side count
  needed for 80% power against the observed effect.

Latency frames have one row per timed call/trip; throughput frames have one
row per sample (minimum of whole-loop runs). A latency A/B may need enough loop
trips to reach `n_required`; a throughput A/B may need more
`--config.backend.samples`. If a group has fewer than 2 usable samples, no
shared mode, or no finite p-value, it is reported as an `inconclusive` row with
`NaN` statistics, not as a rejection.

## Reading columns

| Column                   | Meaning                                                                          |
| ------------------------ | -------------------------------------------------------------------------------- |
| `baseline`, `challenger` | Variant names (`name`, or `file` when names are not distinct)                    |
| `event`                  | Measured or derived metric (`cycles/operations`, `@ipc`, ...)                    |
| `diff`                   | Signed percentage change, challenger vs baseline                                 |
| `ci_low`, `ci_high`      | Percentage CI bounds; use `significant` for the decision, not the interval alone |
| `p_value`                | Max of finite Welch/permutation p-values; `NaN`/null means untestable            |
| `p_adjusted`             | `p_value` after `holm`/`bh`/`none` correction                                    |
| `alpha`                  | Significance threshold used                                                      |
| `significant`            | Whether `p_adjusted < alpha` and a finite effect exists                          |
| `n_a`, `n_b`             | Usable sample counts per side                                                    |
| `n_required`             | Per-side sample count for 80% power against observed effect                      |

Direction depends on the metric:

- **Cost metrics** (`cycles/operations`, `duration_time/operations`,
  `instructions/operations`, `branch-misses/operations`): **negative `diff` is
  faster/better**.
- **Rate metrics** (`@ipc`, `instructions/cycles`, operations per time):
  **positive `diff` is faster/better**.
- Always state the unit and denominator with the metric; `diff` is a
  percentage change, not a raw count difference.

Decision table (the `perf compare` table records these fields; null/`NaN` means
untestable, not zero):

| Observation                                                        | Verdict                                                   |
| ------------------------------------------------------------------ | --------------------------------------------------------- |
| `significant: true`, desired direction, mechanism/slot also moved  | candidate `accept`                                        |
| `significant: false`, or `diff` absent/`NaN`                       | `inconclusive` (no measurable difference)                 |
| `significant: true`, opposite direction                            | `reject`                                                  |
| `p_value`/`p_adjusted` null/`NaN`, or `<2` usable samples per side | `inconclusive`; fix measurement/collect data              |
| `n_a`/`n_b` below `n_required` and non-significant                 | `inconclusive`; collect at least `n_required` per side    |
| binary, host, config, inputs, or mode changed unexpectedly         | invalid comparison; re-baseline and record `inconclusive` |

A statistically significant delta is not automatically an accepted
optimization: it must also have a mechanism (top-down slot, counter, sample, or
disassembly explanation) and a measured artifact path. Conversely, a
non-significant delta is not proof of equality — report the CI and sample
count.

## Comparing `perf analyze` outputs: symbolic proof

When both inputs are `perf analyze --json` envelopes, `perf compare` switches
to symbolic equivalence rather than statistics:

```sh
perf analyze a.old:func -e assembly-intel --json > old.asm.json
perf analyze a.new:func -e assembly-intel --json > new.asm.json
perf compare --json > proof.json -- old.asm.json new.asm.json
perf compare --config.backend.explore.time_budget=2 -- old.asm.json new.asm.json
```

`perf.mca.prove` explores both snippets from the same initial machine state and
checks that every path has the same registers, flags, vector registers, and
memory effects. The table reports `equivalent`/`proven`/`status`/`reason`; the
result is proven only when equivalence holds on every path. An inconclusive
result names exhausted exploration budgets; increase the relevant
`backend.explore.*` limits or constrain inputs (concretize scalar/memory data).
A proof says the binaries are equivalent, **not** that either is faster; use
`perf benchmark` + statistical `perf compare` for speed.

## Pitfalls

- **External t-tests/medians.** Do not replace `perf compare` with a hand
  t-test, bootstrap, or eyeballed medians.
- **Changing `alpha`/`correction` after seeing p-values.** Pre-register the
  threshold and correction; output records `p_adjusted` and `alpha`.
- **Comparing different groups.** A config/data change splits the group; make
  sure baseline and challenger share `mode`, config, data, and backend.
- **Too few samples.** Throughput row count is `backend.samples`; latency row
  count is loop trips; check `n_required`.
- **Ignoring the CI.** Report `diff`, `ci_low`, `ci_high`, `p_adjusted`, and
  `n_a`/`n_b` together.
- **Using `perf diff` as a significance test.** linux-perf `perf diff` shows
  symbol sample-weight changes between two `perf.data` files; it is exploratory
  and cannot establish statistical significance.
- **Treating proof as speed.** `perf compare` on analyze files proves
  equivalence/semantics; it does not measure runtime.
- **Forgetting `--output`.** `--output FILE` writes the table or `--json`
  verdict records to FILE instead of stdout (`-` means stdout).

## Python API

`perf.compare(...)`. See [`src/README.md`](../../../src/README.md#api).
