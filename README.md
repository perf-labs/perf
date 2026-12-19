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

## Quick start [![Try it online](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/notebook#fileId=https%3A//storage.googleapis.com/kaggle-colab-exported-notebooks/krisjusiak/notebook4130a74567.aabd31ae-1977-48b1-b364-b2701294409d.ipynb%3FX-Goog-Algorithm%3DGOOG4-RSA-SHA256%26X-Goog-Credential%3Dgcp-kaggle-com%2540kaggle-161607.iam.gserviceaccount.com/20261219/auto/storage/goog4_request%26X-Goog-Date%3D20261219T235459Z%26X-Goog-Expires%3D259200%26X-Goog-SignedHeaders%3Dhost%26X-Goog-Signature%3D81acdf60888f04751ca1374405db333bdbc2d20ef77f66e1b54513276ede5e79c3f764d658f6123fbf9986239ccf2e54b83bbf5cc55460f5ec25cadfe75741706ba2e18f0d9df9570e334a64cd53f03b09fc0b1a93425cf567195c4fab8f01ba995ab54b47ff9fafbdc72bf4fe2ff5a327eabd94e09111ebe2880665956c3ba591ca7a8cb314068b866a0a5d0121dc14e68691fd2cf36fc8fe38beb58f10a3cec43ad2670a30c786268dfb4cfe40d4872caabf8e93d8be779f193c3cbf50faf99dfb4dd46e18b7fe6f84567e01f016be22a88452a0dd3b5f53c9f70581696bb937d3ccb8f5039315c058b6db69bbdf92809d582c99d9f4c6397287c9733a6210)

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
---
- [ABI, DWARF, ELF](https://refspecs.linuxbase.org) - Referenced Specifications
- [Kernel](https://docs.kernel.org) - The Linux Kernel documentation

## License

- [MIT](LICENSE) - Permissive License
