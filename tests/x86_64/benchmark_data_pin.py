import sys

import perf
from perf import bench

binary = sys.argv[1]
config = bench._merge_config(
    {
        "backend": {
            "samples": 1,
            "iterations": 4,
            "seed": 7,
            "external": {"stderr": True},
        },
        "branch": "predictable",
        "dcache": "hot",
        "icache": "hot",
        "dtlb": "hot",
        "itlb": "hot",
        "code": {"align": 16},
        "stack": {"size": 2097152, "align": 16},
        "func": {"align": 16, "order": "original"},
        "heap": {"size": "auto"},
    }
)

perf.benchmark(
    f"{binary}:heap_check",
    mode=["latency"],
    event=["duration_time"],
    config=config,
    data={
        "regs": {"rsi": 1, "rdx": 8},
        "mem": {"0x5200000000": 0x1122334455667788},
    },
    teardown=["heap_report"],
)

_, obj, _, _ = bench._bench_project(
    binary,
    config,
    bench._container(config, "stack"),
    bench._container(config, "func"),
    target="stack_check",
)
addr = obj.stack_top - 0x100
for mode in ("latency", "throughput"):
    perf.benchmark(
        f"{binary}:stack_check",
        mode=[mode],
        event=["duration_time"],
        config=config,
        data={
            "regs": {"rdi": addr},
            "mem": {f"0x{addr:x}": 0x123456789ABCDEF0},
        },
        teardown=["stack_report"],
    )
