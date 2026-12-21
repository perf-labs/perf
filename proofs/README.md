# Proofs

Lean 4 specifications for performance-related functionality, with formal verification support.

## Models

| File                                   | Covers                                                                                                                                                                                                                                                                                                                                                                                                   |
| -------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [`core`](x86_64/core.lean)             | CPU range expansion bounds, memory-size parsing bounds, event bit-field masking/encoding bounds, data-page alignment and padding invariants, growth fits/projection monotonicity                                                                                                                                                                                                                         |
| [`harness`](x86_64/harness.lean)       | Overhead subtraction, synthetic sink accounting, chain-copy scaling, branchless binary chain pairing, latency unroll/loop calibration, chain clamp, `repeat`, throughput operations, repeated-copy reset invariants, measurement run counts, throughput scaling, probe-run clamping, latency overhead trimming, mean/min aggregation, iteration clipping, group scaling, and throughput iteration bounds |
| [`memory`](x86_64/memory.lean)         | Write/read ordering, slot replay, packed-neighbour restore closure, repeated-copy restore invariants                                                                                                                                                                                                                                                                                                     |
| [`threading`](x86_64/threading.lean)   | Thread results, barrier release, per-frame operations, iteration maxima, thread count reporting, slot merging                                                                                                                                                                                                                                                                                            |
| [`pruning`](x86_64/pruning.lean)       | Configuration pruning soundness: unknown or undecodable features never drop an axis, explicit memory data forces cache retention, quiet classifiers prune both branch and cache axes without false positives                                                                                                                                                                                             |
| [`hypothesis`](x86_64/hypothesis.lean) | Clamped multiple-comparison adjustments (Holm/BH), intersection-union p-value soundness/completeness, alpha fallback, confidence-interval envelope ordering, mean-difference antisymmetry                                                                                                                                                                                                                |

## Run

```sh
for proof in proofs/**/*.lean; do lean-runtime check "$proof"; done
```

## References

- [lean](https://lean-lang.org) - Formal theorem prover and programming language
