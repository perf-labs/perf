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

## Quick start [![Try it online](https://colab.research.google.com/assets/colab-badge.svg)](3D2a476e886bef3e8944355fc8ee660b92c4b7314a72ee2ba7970590013ea2a413afd36062cab5e5e665e9f8576692de6d4fb71bfdb11a06d5d2cb3deb1b305f117762bfaeffd7fc32dd59ad4aa2655f771a9911d1c68ba773736476c2796f2703eaccf645d687d4d2729cc978af266c9e1ac12d6e4503e70024ccdaae607f408d33a1d65f271e5785b29da605809f9860c72ad8d17954a6458fc413cbff0b5a625e1463cd6b76bbb468b610336271ec281cac9b0acddba2a0d0397c2e48cda0685d9d2708379c74c2aa5a754d1c53d59f59b5e927992f81816e8e8e9dd970386389d0f77e878f69eaab81e3ce6b1157bf5421ab428c3dc39943dbd856374ac156)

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
perf benchmark /usr/bin/ls:main -m latency --json -- /tmp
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

See [CLI reference](bin/README.md), [Config reference](etc/README.md), [Python API](src/README.md#api), [Code Markers](lib/README.md).

## Further Reading

- [Tutorial](TUTORIAL.md) - End-to-end walkthrough
- [Examples](examples/README.md) - Self-contained C, C++, Rust, and assembly examples
- [Studies](studies/README.md) - Top-down microarchitecture analysis method
- [Skills](skills/README.md) - Performance engineering skills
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
