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

# perf-labs/perf

> profile → benchmark → analyze → optimize ↻

## Overview

**Performance engineering** powered by symbolic exploration, controlled CPU/OS benchmarking, hardware-counter profiling, statistical verification, and provably equivalent binary optimization.

See [Requirements](src/README.md#requirements).

## Install [![PyPI](https://img.shields.io/pypi/v/perf-labs?label=PyPI)](https://pypi.org/project/perf-labs/) [![Linux](https://github.com/perf-labs/perf/actions/workflows/linux.yml/badge.svg)](https://github.com/perf-labs/perf/actions/workflows/linux.yml)

```sh
pip install perf-labs # git+https://github.com/perf-labs/perf.git
```

See [Development](tests/README.md).

## Quick start [![Try it online](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/notebook#fileId=https%3A//storage.googleapis.com/kaggle-colab-exported-notebooks/krisjusiak/perf-labs-perf.241d802f-8bd0-40cf-8851-fae6eea00e57.ipynb%3FX-Goog-Algorithm%3DGOOG4-RSA-SHA256%26X-Goog-Credential%3Dgcp-kaggle-com%2540kaggle-161607.iam.gserviceaccount.com/20261227/auto/storage/goog4_request%26X-Goog-Date%3D20261227T205157Z%26X-Goog-Expires%3D259200%26X-Goog-SignedHeaders%3Dhost%26X-Goog-Signature%3D59f21834243f9e7f5b0299271c60dd19717d0931facb7936441ca2569579cab9b3ff1d32f9721ac520c430316ee12fda7f635884a8a0ec6cc34669ab464b69c0d2fe39b904da2a36991e8e48be9395c0fd289eafcc8044aba6e6714fa84cb6d247d2f6c9b6b45685115a05f37fe636d2dd0adce76dcc7907795c27c47e5e1adef6e87550b825edc3daef50256686e00d629562caa50edeec143c9e965495e6fd86e8cd84408eb933b76321f7895aed35ef5b84e49d9026fdf02120cb4509c1386323870646df2019a65bc0a1837601f454add10a9d3b6d95ef9acdbc6b891ce558a9514a06ca07277abc361016f538194009e1af6a7cccdc453d6fc292b83090)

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
perf benchmark /usr/bin/true:main -m latency --json --
```

```sh
perf record -o perf.data -- ./a.out
perf profile -e cycles --json --output profile.json -- ./a.out
perf benchmark a.out:func_v1 --json > v1.json
perf benchmark a.out:func_v2 --json > v2.json
perf compare --baseline func_v1 -- v1.json v2.json
perf analyze a.out:func_v2 -e assembly-intel | llvm-mca
perf optimize a.out -o a.out.opt -- profile.json v2.json perf.data
perf stat -- ./a.out.opt
```

See [CLI reference](bin/README.md), [Config reference](etc/README.md), [Python API](src/README.md#api), [Code Markers](lib/README.md).

## Agentic

```text
@perf optimize examples/*/hot_path.cpp for p99 latency
```

See [Skills](skills/README.md).

## Further Reading

- [Tutorial](TUTORIAL.md) - End-to-end walkthrough
- [Examples](examples/README.md) - Self-contained C, C++, Rust, and assembly examples
- [Studies](studies/README.md) - Top-down microarchitecture analysis method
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
