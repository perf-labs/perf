# perf-labs/perf

> profile → benchmark → analyze → optimize ↻

## Features

- Tune the host with custom profiles and validate against documented values.
- Profile binaries without recompilation, interrupts, or syscalls.
- Benchmark assembly, functions, and code regions using hardware performance counters.
- Discover symbolic inputs, configure CPU/OS state, and control benchmark conditions.
- Compare results using the Central Limit Theorem and null-hypothesis testing.
- Analyze, disassemble, and decompile machine code alongside measured data.
- Optimize binaries through measurement-guided passes.
- Visualize results in the terminal, interactive mode, or Jupyter notebooks.

## Documentation

| Name                                       | Description                                                                                                                                                                                                                                |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [CLI reference](bin/README.md)             | Command line options, configuration                                                                                                                                                                                                        |
| [Python API](src/README.md#api)            | Architecture, synopsis                                                                                                                                                                                                                     |
| [Code Markers](lib/README.md)              | Zero-instruction code (C, C++, Rust, Zig) markers                                                                                                                                                                                          |
| [Examples](.github/workflows/perf.sh)      | End-to-end CLI examples and smoke checks                                                                                                                                                                                                   |
| [Studies](studies/README.md)               | Top-down Microarchitecture Analysis Method studies: [retiring](studies/x86_64/retiring), [bad-speculation](studies/x86_64/bad_speculation), [frontend-bound](studies/x86_64/frontend_bound), [backend-bound](studies/x86_64/backend_bound) |
| [Skills](SKILL.md)                         | The Human–Agent performance engineering loop                                                                                                                                                                                               |
| [How it works](src/README.md#how-it-works) | Symbolic exploration, data synthesis, stack/heap preparation, JIT harness, CPU control (cache/branch/...), code patching, hardware counters                                                                                                |

## Requirements

- [x86-64](https://github.com/perf-labs/perf/blob/main/REFERENCES.md#specifications) (requires user-space [rdpmc](https://intel.github.io/SDM/instruction/RDPMC.html) access)
- [Linux 6.x+](https://kernel.org) (requires [linux-perf](https://perfwiki.github.io))
- [Python 3.11+](https://www.python.org) (see [pyproject.toml](pyproject.toml))

## Install

```sh
pip install git+https://github.com/perf-labs/perf.git
```

See [Development](tests/README.md).

## Quick start

```sh
# info
perf system info

# tune
perf system tune  # --status --reset

# validate
perf system test  # measured vs documented

# profile
perf profile -f hot_begin..hot_end -e cycles -- ./a.out

# benchmark
perf benchmark rdstc
perf benchmark 'imul eax, 0' -e cycles
perf benchmark snippet.s:label -m latency
perf benchmark a.out:func -m throughput -e cycles,instructions
perf benchmark a.out:func -e L1-dcache-load-misses,LLC-load-misses,dTLB-load-misses
perf benchmark a.out:func -e 'topdown-*'
perf benchmark a.out:0x401000..0x401020
perf benchmark a.out:hot_begin..hot_end # see code markers
perf benchmark 'mov rax, [rdi]' --data.rdi=0x42000000000 --data[0x42000000000]=123
perf benchmark /usr/bin/tree:main -m latency -- /path/to/folder
perf benchmark /usr/lib/llvm-20/lib/libc++.so:"std::__1::to_string(int)"
perf benchmark $(echo 'int fn(int n){ return n; }' | g++ -xc++ -c -o cc.o - && echo cc.o):fn

# compare
perf benchmark clang.out:func_v1 --json func_v1.json
perf benchmark gcc.out:func_v2 --json func_v2.json
perf compare --baseline func_v1 -- func_v1.json func_v2.json

# analyze
perf analyze a.out:func --filter 'latency > 4'
perf analyze a.out:func -e source
perf analyze a.out:func -e source --config.source.backend=debug
perf analyze a.out:func -e source --config.source.backend=decompile
perf analyze a.out:func -e source --config.source.backend=decompile.go
perf analyze a.out:func -e assembly,source
perf analyze a.out:func -e assembly -e source
perf analyze a.out:func -e 'index,assembly,data*'
perf analyze a.out:func -e assembly | llvm-mca
perf analyze a.out:func --filter '15 in `data.rdi`'
perf analyze a.out:func -- perf.data profile.json

# optimize
perf optimize a.out -- data/
perf optimize a.out -o b.out -- data/
perf optimize a.out -o b.out --opt peephole,branch -- data/
perf optimize a.out -o b.out --opt layout --config.layout.align=64 -- data/

# view/plot
perf benchmark a.out:func | perf view
perf benchmark a.out:func -e cycles,instructions | perf view -e instructions/cycles
perf benchmark a.out:func | perf plot
perf analyze a.out:func | perf plot
perf plot -e instructions/cycles -- perf.data
```

See [CLI reference](bin/README.md).

```py
import pandas as pd

import perf
import perf.data

# info
print(perf.system.info())

# tune
perf.system.tune()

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
df = perf.analyze("a.out:func", filter="latency > 4")
df = perf.analyze("a.out:func", event=["source"])
df = perf.analyze("a.out:func", event=["index", "assembly", "data*"])
df = perf.analyze("a.out:func", event=["assembly"])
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

See [Python API](src/README.md#api).

## Citation

```bibtex
@software{perflabs2026perf,
  author  = {{perf-labs}},
  title   = {{perf}: Profile, Benchmark, Analyze, Optimize},
  year    = {2026},
  url     = {https://github.com/perf-labs/perf}
}
```

## References

See [REFERENCES.md](REFERENCES.md).
