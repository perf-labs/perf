# Studies

| Slot            | Top-down Microarchitecture Analysis                                                                                                       |
| --------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| Retiring        | [ipc](x86_64/retiring/ipc.ipynb)                                                                                                          |
| Bad speculation | [branch](x86_64/bad_speculation/branch.ipynb), [cmov](x86_64/bad_speculation/cmov.ipynb), [if_else](x86_64/bad_speculation/if_else.ipynb) |
| Frontend bound  | [icache](x86_64/frontend_bound/icache.ipynb)                                                                                              |
| Backend bound   | [dcache](x86_64/backend_bound/dcache.ipynb), [dsize](x86_64/backend_bound/dsize.ipynb)                                                    |

## Run

```sh
pip install notebook
jupyter lab studies/
```

```sh
pip install papermill
find studies/ -name "*.ipynb" -exec papermill {} {} \;
```

## References

- [Top-Down Method for Performance Analysis and Counters Architecture](https://rcs.uwaterloo.ca/~ali/cs854-f23/papers/topdown.pdf)
- [Top-down Microarchitecture Analysis Method](https://www.intel.com/content/www/us/en/docs/vtune-profiler/cookbook/2023-1/top-down-microarchitecture-analysis-method.html)
- [Measuring workloads with toplev](https://github.com/andikleen/pmu-tools/wiki/toplev-manual)
