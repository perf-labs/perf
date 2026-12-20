# perf-labs/perf

> profile → benchmark → analyze → optimize ↻

## Overview

Symbolic performance engineering, powered by solver-synthesized JIT harnesses, controlled hardware-counter measurements, statistical verification, and proven-equivalent binary rewrites.

## Requirements

- [Python 3.12+](https://www.python.org) ([dependencies](pyproject.toml))
- [Linux 6.x+](https://kernel.org) [[linux-perf](https://perfwiki.github.io/main), [uPMC](https://intel.github.io/SDM/instruction/RDPMC.html)]

## Install [![PyPI](https://img.shields.io/pypi/v/perf-labs?label=PyPI)](https://pypi.org/project/perf-labs/)

```sh
pip install perf-labs # git+https://github.com/perf-labs/perf.git
```

See [Development](tests/README.md).

## Quick start [![Try it online](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/notebook#fileId=https%3A//storage.googleapis.com/kaggle-colab-exported-notebooks/krisjusiak/perf-labs-perf.eb1355b1-dde2-4894-b86f-35388cca7c07.ipynb%3FX-Goog-Algorithm%3DGOOG4-RSA-SHA256%26X-Goog-Credential%3Dgcp-kaggle-com%2540kaggle-161607.iam.gserviceaccount.com/20261220/auto/storage/goog4_request%26X-Goog-Date%3D20261220T234440Z%26X-Goog-Expires%3D259200%26X-Goog-SignedHeaders%3Dhost%26X-Goog-Signature%3D79a6034e94df11fdd958c66dbba37fd27d1bc1740b2c047a928bb70abb950154e27cae86c7d3e55d0f2e3f153801ca4af074c0b1995464fd1700f90909f6dd2f6f2dca88799d63b449e0b1c127ecaf9c6344d2dcd02fcf2801b740af6fbe9fac9b0cd82be33d1853896c6314285c3a1474e255806c5d7c3567fccebe7e353742a656fa3eb28b766d85792cdf6c55017ebf90efdb282d784391286974f4f27573a0a31fe8baef8ce7c798fcfee730c0710a88201d5ba1ac23fd8a641e69a24e3da31488e4d9b2c9c057ef6734483db05ca827925b1927d73726bb602b8c13de4b65cd8da0503ef061ea768c787db37156242a73c45111495ae527fe4ed31be640)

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

## Further Readings

- [Tutorial](TUTORIAL.md) - End-to-end walkthrough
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
