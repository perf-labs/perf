# perf-labs/perf

> profile → benchmark → analyze → optimize ↻

## Overview

Performance engineering through synthesized benchmarks, controlled CPU/OS execution, hardware-counter profiling, statistical verification, and provably equivalent binary optimization.

## Requirements

- [Python 3.12+](https://www.python.org) ([dependencies](pyproject.toml))
- [Linux 6.x+](https://kernel.org) [[linux-perf](https://perfwiki.github.io/main), [uPMC](https://intel.github.io/SDM/instruction/RDPMC.html)]

## Install [![PyPI](https://img.shields.io/pypi/v/perf-labs?label=PyPI)](https://pypi.org/project/perf-labs/)

```sh
pip install perf-labs # git+https://github.com/perf-labs/perf.git
```

See [Development](tests/README.md).

## Quick start [![Try it online](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/notebook#fileId=https%3A//storage.googleapis.com/kaggle-colab-exported-notebooks/krisjusiak/perf-labs-perf.dd74bda9-920b-4996-a274-ddac0aa241c5.ipynb%3FX-Goog-Algorithm%3DGOOG4-RSA-SHA256%26X-Goog-Credential%3Dgcp-kaggle-com%2540kaggle-161607.iam.gserviceaccount.com/20261221/auto/storage/goog4_request%26X-Goog-Date%3D20261221T210053Z%26X-Goog-Expires%3D259200%26X-Goog-SignedHeaders%3Dhost%26X-Goog-Signature%3D4bfea51c9d6a0dd4821aee7f3109278b618bafc46de6b2c8ed54470587df5f84b677bff22c0553bff952c0931310c709191c1c30cf05ad89486957f956272db46a9a0bcd58c6be7b6ba657a1b11d2437290a1059f3e93ed59361116ff61252d465fd63a0346d69fefc3b15222bd914e1a8a776b6a1eb3f13ed2fe2935a94553e7c78d4283f083faa537f5e0f28fc21fb0e09712a2dbdc7c945d2d5ea07b97ef3b780f381afdacd5669f30f5bb13fe7d40ecb5394c5cdb2281e4b2dfe2571d42252de2ae2a1dc2570f9d4d0755a15aa4cfd4143137a525d833aa8cd5bdcae0b1fd72465cb07dd2835ce60df25e633d7dd6516dbb692602ccfbe84627d734b30f5)

```sh
perf system info # -e cpu,core,L1d
perf system tune # --user --dry-run
perf system test # measured vs documented
```

```sh
perf benchmark 'mov rax, [rdi]' | less -S
perf benchmark lib.a:0x401140..0x401160 -e 'topdown-*' | perf view
perf benchmark obj.o:begin..end -e instructions,cycles | perf view -e @ipc
perf benchmark /usr/lib/x86_64-linux-gnu/libc.so:strlen | perf plot
perf benchmark /usr/bin/ls:main -m latency --json
```

```sh
perf record -o perf.data -- ./a.out
perf profile -e cycles --json profile.json -- ./a.out
perf benchmark a.out:func_v1 --json v1.json
perf benchmark a.out:func_v2 --json v2.json
perf compare --baseline func_v1 -- v1.json v2.json
perf analyze a.out:func_v2 -e assembly-intel | llvm-mca
perf optimize a.out -o a.out.opt -- profile.json v2.json perf.data
perf stat -- ./a.out.opt
```

See [CLI reference](bin/README.md), [Python API](src/README.md#api), [Code Markers](lib/README.md).

## Further Reading

- [Tutorial](TUTORIAL.md) - End-to-end walkthrough
- [Samples](samples/README.md) - Self-contained C, C++, Rust, Zig, and assembly benchmarks
- [Studies](studies/README.md) - Top-down microarchitecture analysis method
- [Skills](SKILL.md) - The Human–Agent performance engineering loop
- [How it works](src/README.md#how-it-works) - Symbolic exploration, JIT harness, CPU control, hardware counters
---
- [Intel](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html) - Software Developer's Manual
- [AMD](https://docs.amd.com) - Reference Manual
- [ARM](https://developer.arm.com/documentation/ddi0487/latest) - Architecture Reference Manual
- [Nvidia](https://docs.nvidia.com) - Reference Manual
- [RISC-V](https://docs.riscv.org) - Ratified Specifications
---
- [ABI, DWARF, ELF](https://refspecs.linuxbase.org) - Referenced Specifications
- [Kernel](https://docs.kernel.org) - The Linux Kernel documentation

## License

- [MIT](https://opensource.org/license/MIT) - Permissive License
