import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BINARY = sys.argv[1]
INLINE = sys.argv[2]

STATE_RE = re.compile(
    r"explore states (\d+)/(\d+) found (\d+) error (\d+) errors (\d+) "
    r"errored (\d+) pruned (\d+) active (\d+) deadended (\d+) unsat (\d+) "
    r"unconstrained (\d+) branches (\d+)/(\d+) steps (\d+)/(\d+) "
    r"time_budget (\S+) exhausted (\S+)"
)


def expected(found, branches, steps):
    return {
        "found": found,
        "solutions": found,
        "branches": branches,
        "steps": steps,
        "deadended": 0,
        "active": 0,
        "errored": 0,
        "pruned": 0,
        "unsat": 0,
        "unconstrained": 0,
        "exhausted": "none",
    }


def parse_exploration(stderr):
    lines = stderr.splitlines()
    state_lines = [line for line in lines if "explore states " in line]
    assert state_lines, f"no exploration state line in:\n{stderr}"
    match = STATE_RE.search(state_lines[-1])
    assert match, state_lines[-1]
    stats = {
        "found": int(match.group(3)),
        "errored": int(match.group(6)),
        "pruned": int(match.group(7)),
        "active": int(match.group(8)),
        "deadended": int(match.group(9)),
        "unsat": int(match.group(10)),
        "unconstrained": int(match.group(11)),
        "branches": int(match.group(12)),
        "steps": int(match.group(14)),
        "exhausted": match.group(17),
    }
    found_lines = [
        line
        for line in lines
        if line.startswith("[perf debug] found ") and "solution(s)" in line
    ]
    assert found_lines, f"no solution summary in:\n{stderr}"
    found_match = re.search(r"found (\d+) solution\(s\)", found_lines[-1])
    assert found_match, found_lines[-1]
    stats["solutions"] = int(found_match.group(1))
    return stats


def check_stats(mode, stats, want):
    for key, value in want.items():
        assert stats.get(key) == value, (mode, key, stats, want)


def parse_synth(stderr):
    marker = "[perf debug] synthesised data:\n"
    assert marker in stderr, stderr
    start = stderr.index(marker) + len(marker)
    end = stderr.find("\n[perf debug] ", start)
    text = stderr[start:] if end < 0 else stderr[start:end]
    return json.loads(text)


def as_set(value):
    if isinstance(value, list):
        return set(value)
    return {value}


def synth_regs(stderr, name):
    data = parse_synth(stderr)
    return as_set((data.get("regs") or {}).get(name))


def row_values(rows, asm, key="rdi"):
    values = set()
    for row in rows:
        if row.get("assembly-intel") != asm:
            continue
        data = row.get("data") or {}
        if key in data:
            values.update(as_set(data[key]))
    return values


def row_data_values(rows, key=None):
    values = set()
    for row in rows:
        data = row.get("data") or {}
        for name, value in data.items():
            if key is not None and name != key:
                continue
            values.update(as_set(value))
    return values


def symbols(path):
    out = subprocess.check_output(["nm", "-S", "--defined-only", path], text=True)
    found = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            address = int(parts[0], 16)
            size = int(parts[1], 16)
        except ValueError:
            continue
        found[parts[3]] = (address, size)
    return found


def run_analyze(spec, extra=()):
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as handle:
        output = handle.name
    try:
        proc = subprocess.run(
            [
                "perf",
                "analyze",
                spec,
                "-e",
                "address,assembly-intel,data.*",
                "--json",
                output,
                "--debug",
                *extra,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert proc.returncode == 0, (spec, extra, proc.stderr)
        with open(output, encoding="utf-8") as handle:
            rows = json.load(handle)["output"]
        return parse_exploration(proc.stderr), rows, proc.stderr
    finally:
        Path(output).unlink(missing_ok=True)


def run_benchmark(spec, extra=()):
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as handle:
        output = handle.name
    try:
        proc = subprocess.run(
            [
                "perf",
                "benchmark",
                spec,
                "-m",
                "latency",
                "-e",
                "duration_time",
                "--config.backend.samples=1",
                "--config.backend.iterations=2",
                "--config.branch=predictable",
                "--config.dcache=hot",
                "--config.dtlb=hot",
                "--config.icache=hot",
                "--config.itlb=hot",
                "--config.code.align=16",
                "--json",
                output,
                "--debug",
                *extra,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert proc.returncode == 0, (spec, extra, proc.stderr)
        return parse_exploration(proc.stderr), proc.stderr
    finally:
        Path(output).unlink(missing_ok=True)


def run_pair(binary, target, extra=(), want=None, code=None):
    spec = code if code is not None else f"{binary}:{target}"
    analyze_stats, rows, analyze_err = run_analyze(spec, extra)
    bench_stats, bench_err = run_benchmark(spec, extra)
    if want is not None:
        check_stats(("analyze", target), analyze_stats, want)
        check_stats(("benchmark", target), bench_stats, want)
    return (analyze_stats, rows, analyze_err), bench_stats, bench_err


def ranges_for(binary, base_rows, base_symbol):
    syms = symbols(binary)
    base = base_rows[0]["address"] - syms[base_symbol][0]
    return {
        name: (base + address, base + address + size)
        for name, (address, size) in syms.items()
    }, syms


def assert_rows_within(rows, ranges, names):
    allowed = [ranges[name] for name in names]
    for row in rows:
        address = int(row["address"])
        assert any(lo <= address < hi for lo, hi in allowed), (
            hex(address),
            names,
        )


# plain: no calls or branches -> one straight-line solution.
(plain_stats, plain_rows, _), _, _ = run_pair(BINARY, "plain", want=expected(1, 0, 1))
plain_ranges, plain_syms = ranges_for(BINARY, plain_rows, "plain")
assert_rows_within(plain_rows, plain_ranges, ("plain",))

# branchy: symbolic branch -> both outcomes, concrete override -> one outcome.
(branch_stats, branch_rows, _), _, branch_err = run_pair(
    BINARY, "branchy", want=expected(2, 1, 3)
)
assert row_values(branch_rows, "mov eax, 1") == {1}
assert row_values(branch_rows, "mov eax, 2") == {0}
assert synth_regs(branch_err, "rdi") == {0, 1}
assert_rows_within(branch_rows, plain_ranges, ("branchy",))

(_, override_rows, _), _, override_err = run_pair(
    BINARY,
    "branchy",
    extra=["--data.rdi=1"],
    want=expected(1, 0, 3),
)
assert row_values(override_rows, "mov eax, 1") == {1}
assert row_values(override_rows, "mov eax, 2") == set()
assert synth_regs(override_err, "rdi") == {1}

# leaf: two sequential branches -> three constrained paths.
(_, leaf_rows, _), _, leaf_err = run_pair(BINARY, "leaf", want=expected(3, 2, 4))
assert row_values(leaf_rows, "mov eax, 0xa") == {0}
assert row_values(leaf_rows, "mov eax, 0x14") == {1}
assert row_values(leaf_rows, "mov eax, 0x1e") == {2}
assert synth_regs(leaf_err, "rdi") == {0, 1, 2}
assert_rows_within(leaf_rows, plain_ranges, ("leaf",))

# outer -> middle -> leaf and outer -> branchy: nested calls must share the
# same symbolic argument and yield four feasible combined paths, not 6.
(_, outer_rows, _), _, outer_err = run_pair(BINARY, "outer", want=expected(4, 3, 12))
assert row_values(outer_rows, "mov eax, 0xa") == {0}
assert row_values(outer_rows, "mov eax, 0x14") == {1}
assert row_values(outer_rows, "mov eax, 0x1e") == {2, 0x80000000}
assert row_values(outer_rows, "mov eax, 1") == {1, 2}
assert row_values(outer_rows, "mov eax, 2") == {0, 0x80000000}
assert synth_regs(outer_err, "rdi") == {0, 1, 2, 0x80000000}
assert_rows_within(
    outer_rows,
    plain_ranges,
    ("outer", "middle", "leaf", "branchy"),
)

# memory loop with explicit bounded count -> one concrete path with data.
(_, loop_rows, _), _, loop_err = run_pair(
    BINARY,
    "mem_loop",
    extra=["--data.rdi=2"],
    want=expected(1, 0, 8),
)
assert row_data_values(loop_rows, "rdi") == {2}
loop_mem = parse_synth(loop_err).get("mem") or {}
assert 1 in loop_mem.values()
assert 2**64 - 2 in loop_mem.values()
assert_rows_within(loop_rows, plain_ranges, ("mem_loop",))

# memory load branch: both signs select different return paths.
(_, choose_rows, _), _, choose_err = run_pair(
    BINARY,
    "mem_choose",
    extra=["--data.rdi=0x41000000000", "--data[0x41000000000]=7"],
    want=expected(1, 0, 3),
)
assert row_values(choose_rows, "mov eax, 1") == {0x41000000000}
assert row_values(choose_rows, "mov eax, 2") == set()
assert parse_synth(choose_err)["mem"]["0x41000000000"] == 7
assert row_data_values(choose_rows, "0x41000000000") == {7}

(_, choose_neg_rows, _), _, choose_neg_err = run_pair(
    BINARY,
    "mem_choose",
    extra=["--data.rdi=0x41000000000", "--data[0x41000000000]=-1"],
    want=expected(1, 0, 2),
)
assert row_values(choose_neg_rows, "mov eax, 1") == set()
assert row_values(choose_neg_rows, "mov eax, 2") == {0x41000000000}
assert parse_synth(choose_neg_err)["mem"]["0x41000000000"] == 0xFFFFFFFFFFFFFFFF

# memory store then reload: the stored value drives the branch and data map.
(_, store_rows, _), _, store_err = run_pair(
    BINARY,
    "mem_store",
    extra=[
        "--data.rdi=0x41000000000",
        "--data[0x41000000000]=0",
        "--data.rsi=7",
    ],
    want=expected(1, 0, 3),
)
assert row_values(store_rows, "mov eax, 1") == {0x41000000000}
assert row_values(store_rows, "mov eax, 2") == set()
assert row_data_values(store_rows, "0x41000000000") == {7}
store_synth = parse_synth(store_err)
assert as_set(store_synth["mem"]["0x41000000000"]) == {7}
assert as_set(store_synth["regs"]["rsi"]) == {7}

# libc call: known strlen branch remains concrete and follows the true path.
(_, libc_branch_rows, _), _, _ = run_pair(BINARY, "libc_branch", want=expected(1, 0, 5))
assert any(
    str(row.get("assembly-intel", "")).startswith("call ") for row in libc_branch_rows
)
assert_rows_within(libc_branch_rows, plain_ranges, ("libc_branch",))

# libc call with explicit string memory: strchr result picks the expected path.
(_, libc_true_rows, _), _, libc_true_err = run_pair(
    BINARY,
    "libc_ptr",
    extra=["--data.rdi=0x41000000000", "--data[0x41000000000]=0x6c6c6568"],
    want=expected(1, 0, 5),
)
assert row_values(libc_true_rows, "mov eax, 1") == {0x41000000000}
assert row_values(libc_true_rows, "mov eax, 2") == set()
assert synth_regs(libc_true_err, "rdi") == {0x41000000000}

(_, libc_false_rows, _), _, _ = run_pair(
    BINARY,
    "libc_ptr",
    extra=["--data.rdi=0x41000000000", "--data[0x41000000000]=0x78786568"],
    want=expected(1, 0, 4),
)
assert row_values(libc_false_rows, "mov eax, 1") == set()
assert row_values(libc_false_rows, "mov eax, 2") == {0x41000000000}

# entry main: both analyze and benchmark synthesize argv/env data; explicit
# data overrides the synthetic argc and selects the other path.
(_, main_rows, _), _, main_err = run_pair(BINARY, "main", want=expected(1, 0, 4))
main_synth = parse_synth(main_err)
assert as_set(main_synth["regs"]["rdi"]) == {1}
assert as_set(main_synth["regs"]["rsi"]) == {0x4200000000}
assert as_set(main_synth["regs"]["rdx"]) == {0x4200000010}
assert main_synth["mem"]["0x4200000000"] == 0x4200000100
assert row_data_values(main_rows, "rdi") == {1}
assert row_data_values(main_rows, "0x4200000000") == {0x4200000100}

(_, main_override_rows, _), _, main_override_err = run_pair(
    BINARY,
    "main",
    extra=["--data.rdi=2"],
    want=expected(1, 0, 7),
)
assert synth_regs(main_override_err, "rdi") == {2}
assert row_values(main_override_rows, "mov eax, 1") == {2}
assert row_values(main_override_rows, "mov eax, 2") == set()

# inline: an always_inline helper has no symbol of its own; its branch and
# both paths must still be explored and attributed to the caller.
(_, inline_rows, _), _, inline_err = run_pair(
    INLINE, "inline_caller", want=expected(2, 1, 2)
)
assert row_values(inline_rows, "mov eax, 4") == {1}
assert row_values(inline_rows, "mov eax, 5") == {0}
assert synth_regs(inline_err, "rdi") == {0, 1}
inline_ranges, inline_syms = ranges_for(INLINE, inline_rows, "inline_caller")
assert "inline_step" not in inline_syms
assert_rows_within(inline_rows, inline_ranges, ("inline_caller",))

# snippet memory: analyze and benchmark share synthetic heap/data preparation.
(_, snippet_rows, _), _, snippet_err = run_pair(
    None,
    None,
    code="mov eax, [rdi]; ret",
    extra=["--data.rdi=0x41000000000", "--data[0x41000000000]=42"],
    want=expected(1, 0, 1),
)
assert row_data_values(snippet_rows, "rdi") == {0x41000000000}
assert row_data_values(snippet_rows, "0x41000000000") == {42}
snippet_synth = parse_synth(snippet_err)
assert as_set(snippet_synth["regs"]["rdi"]) == {0x41000000000}
assert as_set(snippet_synth["mem"]["0x41000000000"]) == {42}

print("EXPLORE_PATHS_OK")
