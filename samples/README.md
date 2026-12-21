# Samples

C, C++20, Rust, Zig, and x86-64 assembly samples under `x86_64/`. Each source
file is a lit test: `RUN:` comments contain the build and run commands, and
`TIP:` comments suggest follow-up experiments. C and C++ build with `-O3`, Rust
with `-C opt-level=3`, and Zig with `-O ReleaseFast`. Assembly `.s` samples are
targeted directly as assembly sources, without a compile step.

Run all samples from the repository root:

```sh
lit -v -j2 --timeout 600 samples
```

Run one sample or filter by name:

```sh
lit -v samples/x86_64/branch.c
lit -v --filter memory samples
```

List the tests or inspect the commands without running them:

```sh
lit --show-tests samples
```

## Cases 

| Files         | Showcases                                                                                   |
| ------------- | ------------------------------------------------------------------------------------------- |
| `algorithm`   | String hashing, scanning, in-place reversal; byte ranges and memory buffers                 |
| `args`        | Program entry points, `-- ARGS`, `--env`, and the `argc`/`argv`/`envp` ABI layout           |
| `branch`      | Predictable vs unpredictable branches, branchless selection, `--branch`, A/B compare        |
| `counter`     | Pure functions, stateful structs, C++ member calls, memory-backed arguments                 |
| `hash_map`    | Open-addressing lookup, `PERF_LABEL` live profiling, executable `perf optimize`             |
| `kernel`      | Integer loops, dependency chains, floating-point dot product                                |
| `libc`        | External shared-library and glibc ifunc targets (`%libc:strlen`, `%libc:abs`)               |
| `markers`     | `PERF_LABEL`/`perf_label!` regions, live profiling, and region benchmarking                 |
| `memory`      | Heap-backed pointer/stride inputs, `--dcache` tiers, heap modes and seeds                   |
| `optimize`    | Peephole/branch folding, layout/alignment, equivalence verification, optimized rerun        |
| `records`     | DWARF struct fields, source columns, branch depth, CFG plots                                |
| `reduce`      | Serial vs paired accumulators, statistical `perf compare`, instruction analysis             |
| `shared`      | Shared libraries (`.so` / cdylib) and exported symbol targets                               |
| `sort`        | Heap-backed mutable buffers, pointer/length inputs, data-size scaling                       |
| `state`       | `--setup`/`--teardown` hooks and persistent global state                                    |
| `trace`       | Direct-call tracing, decompiled source, depth, CFG-aware instruction analysis               |

## References

- [lit](https://llvm.org/docs/CommandGuide/lit.html) - LLVM integrated test runner
- [asm](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html) - Intel Software Developer's Manual
- [c](https://en.cppreference.com/w/c) - C language reference
- [cpp](https://en.cppreference.com/w/cpp) - C++ language reference
- [rust](https://doc.rust-lang.org/reference/) - Rust language reference
- [zig](https://ziglang.org/documentation/master/) - Zig language documentation
