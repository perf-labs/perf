# Proofs

Lean 4 specifications for performance-related functionality, with formal verification support.

## Models

| File                             | Covers                                                                                                                                                                                                              |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [`harness`](x86_64/harness.lean) | Overhead subtraction, synthetic sink accounting, chain-copy scaling, branchless binary chain pairing, latency unroll/loop calibration, chain clamp, `repeat`, throughput operations, repeated-copy reset invariants |
| [`memory`](x86_64/memory.lean)   | Write/read ordering, slot replay, packed-neighbour restore closure, repeated-copy restore invariants                                                                                                                |
| [`thread`](x86_64/thread.lean)   | Thread results, barrier release, per-frame operations, iteration maxima, thread count reporting, slot merging                                                                                                       |

## Run

```sh
for proof in proofs/**/*.lean; do lean-runtime check "$proof"; done
```

## References

- [`lean`](https://lean-lang.org)
