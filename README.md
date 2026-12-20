# perf-labs/perf

> profile → benchmark → analyze → optimize ↻

## Requirements

- [Python 3.12+](https://www.python.org) ([dependencies](pyproject.toml))
- [Linux 6.x+](https://kernel.org) [[linux-perf](https://perfwiki.github.io/main), [x86-64/rdpmc](https://intel.github.io/SDM/instruction/RDPMC.html)]

## Install [![PyPI](https://img.shields.io/pypi/v/perf-labs?label=PyPI)](https://pypi.org/project/perf-labs/)

```sh
pip install perf-labs # git+https://github.com/perf-labs/perf.git
```

See [Development](tests/README.md).

## Quick start [![Try it online](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/notebook#fileId=https%3A//storage.googleapis.com/kaggle-colab-exported-notebooks/krisjusiak/notebook4130a74567.2fa611df-f3ab-4651-9cbb-f6b31790d4b0.ipynb%3FX-Goog-Algorithm%3DGOOG4-RSA-SHA256%26X-Goog-Credential%3Dgcp-kaggle-com%2540kaggle-161607.iam.gserviceaccount.com/20261220/auto/storage/goog4_request%26X-Goog-Date%3D20261220T121002Z%26X-Goog-Expires%3D259200%26X-Goog-SignedHeaders%3Dhost%26X-Goog-Signature%3D04909959c74f7e32ab95d5bb64fe36a110daf66a04bf28e5a4f2a16d202431af1409a45c04407e4e5f11233389fa55da76431dee62cd8bd8f0b77670b44c71b98d7558c48615bd6d0a476c047f520a37a5823f19fa438aeed207d695ece4cd47ff4448d5aca21106b1dc507045a460ee1e028b55fe8f385d20ed90ca850a692ce34f419d1bf9d3473aa72ba3b52bfbfd7ac01325adbf164f3f48eaa116b845d2774c6da5215eb1466e1795b1de0d72cfe9183bea304c00bf004954adb18284f2cbd491d6a4fea8a35c01bb20d96ec69300715af35cbda5a25bd473f43e3da569283867390a23086ae1403f1ecd9a6fbf6270c3791831e799adec02523561bfa3)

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
- [Proofs](proofs/README.md) - Lean harness proofs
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
