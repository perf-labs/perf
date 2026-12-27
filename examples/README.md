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

# Examples

Self-contained, runnable `perf` examples: each file in [`x86_64/`](x86_64)
pairs a tiny C, C++, Rust, or assembly kernel with the `perf` commands that
measure one microarchitectural effect (branches, caches, layout, dispatch,
top-down, … — see [Cases](#cases) below). They are linked from the
[`Tutorial`](../TUTORIAL.md) and can be run through the tutorial's workflow.

Each source file is its own test. The `// RUN:` lines at the top (`# RUN:` in
assembly) are executed by [lit](https://llvm.org/docs/CommandGuide/lit.html):
they build the kernel, then run `perf benchmark` / `compare` / `analyze` /
`profile` / `optimize` on it. The `// TIP:` line in each file summarises what
to vary next. Examples whose compiler or hardware PMU events (permissions,
`rdpmc`, or top-down support) are unavailable are skipped via their
`// REQUIRES:` line — see [`lit.cfg`](lit.cfg).

## Run

From the repository root:

```sh
lit -v -j2 --timeout 600 examples          # all examples
lit -v examples/x86_64/branch.cpp          # a single example
lit -v --filter memory examples            # examples whose path matches a regex
lit --show-tests examples                  # list discovered tests

```

To run one example's commands by hand, go to its directory first — the `RUN:`
lines use bare file names:

```sh
cd examples/x86_64
grep RUN: branch.cpp | cut -d: -f2- | sh
```

## Cases

| File                                         | Language | Demonstrates                                                                                                                                                    |
| -------------------------------------------- | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [`x86_64/algorithm.rs`](x86_64/algorithm.rs) | Rust     | `Accumulator` dependency chain vs ILP partials, scoped threads, `Histogram` HashMap vs BTreeMap, sorting, `--data` string hashing                               |
| [`x86_64/aliasing.c`](x86_64/aliasing.c)     | C        | 4 KiB aliasing: store to `a[i]` followed by load from `b[i+1]` when offset is 4092 vs 4160 bytes                                                                |
| [`x86_64/alignment.c`](x86_64/alignment.c)   | C        | `[[gnu::aligned(64)]]` function/data and `[[clang::code_align(64)]]` loop attributes, profile → `perf optimize` layout/align reorder, equivalence proof         |
| [`x86_64/branch.cpp`](x86_64/branch.cpp)     | C++      | Predictable vs unpredictable branches vs branchless free functions, `compare`, `analyze`                                                                        |
| [`x86_64/dispatch.cpp`](x86_64/dispatch.cpp) | C++      | Virtual, template/static, CRTP, static `constexpr` function table, and `std::function` dispatch                                                                 |
| [`x86_64/hot_path.cpp`](x86_64/hot_path.cpp) | C++      | single `PERF_LABEL(hot_begin..hot_end)` pair in `run()` spanning `encode`/`transform`/`reduce`, profile vs region benchmark                                     |
| [`x86_64/inline.c`](x86_64/inline.c)         | C        | A `noinline` helper vs an inlined one in a hot loop, benchmarked and compared                                                                                   |
| [`x86_64/layout.rs`](x86_64/layout.rs)       | Rust     | Function alignment/order (`--func.align`, `--func.order`), `--icache` residency, code layout                                                                    |
| [`x86_64/linalg.c`](x86_64/linalg.c)         | C        | Pure C dot scalar/SIMD (`[[gnu::vector_size(32)]]`), matmul loop order (ijk vs ikj), OpenMP scaling (`--thread.affinity=none`)                                  |
| [`x86_64/memory.c`](x86_64/memory.c)         | C        | Cache tiers (`--dcache` sweep to `view`/`plot`), AoS vs SoA, cache-set conflicts (4096 vs 4160 byte stride), DWARF field analysis                               |
| [`x86_64/prefetch.c`](x86_64/prefetch.c)     | C        | Software prefetching the next node 32 steps ahead in a dependent pointer chase, `-m throughput` comparison                                                      |
| [`x86_64/spec.s`](x86_64/spec.s)             | asm      | Simple CPU-ops snippets (nop, int/FP/div/SIMD, load/store, branch, rdtsc): direct benchmark, `analyze` latency/throughput models, `@core`, `--code.align` sweep |
| [`x86_64/spinlock.rs`](x86_64/spinlock.rs)   | Rust     | Rust std atomics/scoped threads: atomic vs spinlock contention, `#[repr(align(64))]` padded vs packed false sharing                                             |
| [`x86_64/topdown.rs`](x86_64/topdown.rs)     | Rust     | All four L1 top-down slots (`topdown-retiring`, `topdown-bad-spec`, `topdown-fe-bound`, `topdown-be-bound`)                                                     |

## References

- [lit](https://llvm.org/docs/CommandGuide/lit.html) - LLVM integrated test runner
- [Intel SDM](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html) - Intel Software Developer's Manual
- [C](https://en.cppreference.com/w/c) - C language reference
- [C++](https://en.cppreference.com/w/cpp) - C++ language reference
- [Rust](https://doc.rust-lang.org/reference/) - Rust language reference
