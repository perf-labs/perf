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
