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

# Studies

| Top-down Microarchitecture Analysis                                                                                                 | Slot            |
| ----------------------------------------------------------------------------------------------------------------------------------- | --------------- |
| [ipc](x86_64/retiring/ipc.ipynb)                                                                                                    | Retiring        |
| [cond](x86_64/bad_speculation/cond.ipynb), [cmov](x86_64/bad_speculation/cmov.ipynb), [branch](x86_64/bad_speculation/branch.ipynb) | Bad speculation |
| [icache](x86_64/frontend_bound/icache.ipynb)                                                                                        | Frontend bound  |
| [dcache](x86_64/backend_bound/dcache.ipynb), [dsize](x86_64/backend_bound/dsize.ipynb)                                              | Backend bound   |

## Run

```sh
jupyter lab studies/ # jupyter notebook studies/x86_64/backend_bound/dcache.ipynb
```

```sh
find studies -name "*.ipynb" -not -path '*/.ipynb_checkpoints/*' -exec papermill {} {} \;
```

## Resources

- [jupyter](https://jupyter.org) - Interactive computing notebooks
- [papermill](https://papermill.readthedocs.io/en/latest) - Jupyter notebook parameterization

## References

- [Top-Down Method for Performance Analysis and Counters Architecture](https://rcs.uwaterloo.ca/~ali/cs854-f23/papers/topdown.pdf) - Paper on top-down performance analysis
- [Top-down Microarchitecture Analysis Method](https://www.intel.com/content/www/us/en/docs/vtune-profiler/cookbook/2023-1/top-down-microarchitecture-analysis-method.html) - Intel VTune top-down analysis guide
- [Measuring workloads with toplev](https://github.com/andikleen/pmu-tools/wiki/toplev-manual) - Manual for performance counter measurements
