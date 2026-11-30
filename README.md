# perf-labs/perf

> profile → benchmark → analyze → optimize ↻

## Features

- **Tune** the host with custom profiles and validate against documented values.
- **Profile** binaries without recompilation, interrupts, or syscalls.
- **Benchmark** assembly instructions, functions, and code regions using hardware performance counters, symbolic exploration, and controlled CPU/OS state.
- **Analyze, disassemble, decompile** machine code alongside measured performance data.
- **Compare** benchmarks with statistical tests and confidence intervals.
- **Optimize** binaries using measurement-guided optimization passes.
- **Visualize** results in the terminal, interactive mode, or Jupyter notebooks.

## Requirements

- [x86-64](REFERENCES.md#specifications) with user-space [RDPMC](https://intel.github.io/SDM/instruction/RDPMC.html) access.
- [Linux 6.x+](https://kernel.org) with [perf events](https://perfwiki.github.io) support.
- [Python 3.12+](https://www.python.org).

## Quick start

```sh
pip install perf-labs
perf benchmark a.out:func | perf plot
```

See [CLI reference](bin/README.md).

```python
import perf
df = perf.benchmark("mov eax, [rdi]")
```

See [Python API](src/README.md#api).

## Documentation

- [Tutorial](TUTORIAL.md) - End-to-end performance engineering workflow.
- [CLI reference](bin/README.md) - Commands, options, and configuration.
- [Python API](src/README.md#api) - Programmatic interface and architecture.
- [Code markers](lib/README.md) - Zero-instruction code markers for C, C++, Rust, and Zig.
- [Studies](studies/README.md) - Top-down microarchitecture analysis studies.
- [Skills](SKILL.md) - Human–agent performance engineering workflow.
- [How it works](src/README.md#how-it-works) - Internals, instrumentation, and measurement methodology.
- [Development](tests/README.md) - Development and testing.
- [References](REFERENCES.md) - Specifications, papers, and supporting material.

## License

- [MIT](LICENSE)
