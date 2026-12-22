# perf-labs/perf

> profile → benchmark → analyze → optimize ↻

## Overview

**Performance engineering** powerd by symbolic benchmarking, controlled CPU/OS execution, hardware-counter profiling, statistical verification, and provably equivalent binary optimization.

See [Requirements](src/README.md#requirements).

## Install [![PyPI](https://img.shields.io/pypi/v/perf-labs?label=PyPI)](https://pypi.org/project/perf-labs/) [![Linux](https://github.com/perf-labs/perf/actions/workflows/linux.yml/badge.svg)](https://github.com/perf-labs/perf/actions/workflows/linux.yml)

```sh
pip install perf-labs # git+https://github.com/perf-labs/perf.git
```

See [Development](tests/README.md).

## Quick start [![Try it online](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/notebook#fileId=https%3A//storage.googleapis.com/kaggle-colab-exported-notebooks/krisjusiak/perf-labs-perf.551fc587-4c82-47b6-806a-84e140edfbb0.ipynb%3FX-Goog-Algorithm%3DGOOG4-RSA-SHA256%26X-Goog-Credential%3Dgcp-kaggle-com%2540kaggle-161607.iam.gserviceaccount.com/20261223/auto/storage/goog4_request%26X-Goog-Date%3D20261223T003947Z%26X-Goog-Expires%3D259200%26X-Goog-SignedHeaders%3Dhost%26X-Goog-Signature%3D680e757eaa300e84d3fd1ed28c3903febab7303076dc2fd736ed18891fdc1587f2c569c7390d233b7f892104db9651c194c9ffd47ac9219a64d1e21856836e904af4c6849872a4f621cdda95d4729ff83479032321303a01e3e532cf14c023b93adeb038e47e9804b432c46607243708a456d6e654507adfba4ba5f31e0df7d29513331005790dfa90c73806118f47eb71cc396230e402b51cc1ee31c36fc56316a33c4a7bebcfab111da15a0b47916da192854b8c7396b98d1d39e0c1750f94668fe249e4e5dc1d1ab37b353fe9102324edaad111fefdd68d36de519c34fdab83e70f63f1935ca2117b542569179f3a7f5531953715c36eb098e5ab661df884)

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
- [Samples](samples/README.md) - Self-contained C, C++, Rust, Zig, and assembly examples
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
