# Proofs

Lean 4 models, checked by `lean-runtime` installed from [`pyproject.toml`](../pyproject.toml).

## Run

```sh
for proof in proofs/**/*.lean; do lean-runtime check $proof; done
```

## Files

| File | Covers |
| ---- | ------ |
| [`memory`](x86_64/memory.lean) | Model write/read ordering, slot replay, packed-neighbour restore closure, repeated-copy state invariants |
| [`latency`](x86_64/latency.lean) | Per-copy latency calibration, unroll differentials, chain clamp, `repeat`, register guard avoidance |
| [`throughput`](x86_64/throughput.lean) | Overhead subtraction, operations scaling, per-operation reporting, minimum aggregation, repeated-copy reset invariants |
| [`thread`](x86_64/thread.lean) | Worker isolation, barrier release, per-thread operations, iteration maxima, thread count reporting, slot merging |
| [`layout`](x86_64/layout.lean) | Alignment rounding and hot-first function partitioning |
| [`arch`](x86_64/arch.lean) | x86-64 assumptions: 64-bit word mask, little-endian bytes, 32-bit zero extension, 8-byte slot overlap |
