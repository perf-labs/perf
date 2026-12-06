# perf-labs/perf

> profile → benchmark → analyze → optimize ↻

## Requirements

- [Python 3.12+](https://www.python.org) ([dependencies](pyproject.toml))
- [Linux 6.x+](https://kernel.org) [[linux-perf](https://perfwiki.github.io/main), [x86-64/rdpmc](https://intel.github.io/SDM/instruction/RDPMC.html)]

## Install

```sh
pip install perf-labs # git+https://github.com/perf-labs/perf.git
```

See [Development](tests/README.md).

## Quick start

```sh
perf system info # --cpu
perf system tune # --dry-run
perf system test # measured vs documented
```

```sh
perf benchmark 'mov rax, [rdi]' | perf plot
perf benchmark /usr/lib/x86_64-linux-gnu/libc.so:strlen | perf view
perf benchmark /usr/bin/ls:main -e cycles,instructions | perf view -e instructions/cycles
perf benchmark obj.o:func -m latency | perf plot -t ecdf+hist
```

```sh
perf profile -f func --json func.json -- ./a.out
perf benchmark a.out:func_v1 --json v1.json
perf benchmark a.out:func_v2 --json v2.json
perf analyze a.out:func_v1 -e assembly | llvm-mca
perf analyze a.out:func_v2 | perf plot
perf compare --baseline func_v1 -- v1.json v2.json
perf optimize a.out -- func.json v2.json
```

See [CLI reference](bin/README.md), [Python API](src/README.md#api), [Code Markers](lib/README.md).

## Further Reading

- [Tutorial](TUTORIAL.md) - End-to-end walkthrough
- [Studies](studies/README.md) - Top-down microarchitecture analysis method
- [Skills](SKILL.md) - The Human–Agent performance engineering loop
- [How it works](src/README.md#how-it-works) - Symbolic exploration, JIT harness, CPU control, hardware counters
- [References](REFERENCES.md) - Vendor manuals, resources

## License

- [MIT](LICENSE)
