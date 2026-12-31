# The MIT License (MIT)
#
# Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

import bisect
import contextlib
import copy
import functools
import importlib
import inspect
import itertools
import logging
import math
import mmap
import os
import sys
import tempfile
import threading
import time
from collections import Counter, deque

import pandas as pd

from . import cfg as _cfg
from .arch import arch as get_arch, costs as _arch_costs
from .cfg import _deep_merge
from .data import (
    _CONFIG_PREFIX,
    _DATA_PREFIX,
    _IDENTITY_COLUMNS,
    _WILDCARDS,
    _is_metric_series,
    _match,
    expand_aliases,
    format_frame as _format_frame,
    format_table as _format_table_values,
    quote_columns,
)
from .dwarf import (
    FIELD_COLUMNS,
    debug_entries as _debug_entries,
    debug_rows as _debug_rows,
    debug_sources_available as _debug_sources_available,
    field_rows as _field_rows,
    has_embedded_debug_info as _has_embedded_debug_info,
)
from .elf import (
    _exec_stamp,
    _ifunc_symbols,
    _unresolved,
    functions,
    hex_addresses as _hex_addresses,
    host_symbol_offset,
    is_shared_library,
    resolve_exec,
    targets as resolve_targets,
)
from .libc import _hook_external_calls, _init_libc_state
from .pmc import (
    _MIN_VALUE_CAP,
    _CacheEntryArg,
    _content_hash8,
    _debug_log,
    _func_prototype,
    _iter_mem_addrs,
    _LazyModule,
    _locked,
    _split_groups,
    _stable,
    _to_int_or,
    _to_u64,
    concrete_int,
    dumps_json,
    eval_int,
    eval_ints,
    min_ints,
)
from .util import (
    begin_stage,
    end_stage,
    set_label,
    target_text,
    with_progress,
)

__all__ = [
    "ProofResult",
    "analyze",
    "explore",
    "explore_asm",
    "explored_data_dict",
    "format_analyze_table",
    "is_analyze_frame",
    "normalize_analyze_columns",
    "prepare_analyze_frame",
    "prove",
    "solve",
]

_bench = _LazyModule("perf.bench")
_DEFAULT_ARCH = get_arch()
_IDENTITY = tuple(c for c in _IDENTITY_COLUMNS if c != "mode")
_RECORD_COLUMNS = ("event", "period")
_ADDRESS_COLUMNS = ("ip", "address", "addr")
_INSN_COLUMNS = ("address", "encoding", "size")
_DEPTH_COLUMN = "depth"
_TEXT_COLUMNS = (_DEFAULT_ARCH._ASM_INTEL_COLUMN, _DEFAULT_ARCH._ASM_ATT_COLUMN)
_SKIP_COLUMNS = (_DATA_PREFIX, _CONFIG_PREFIX)
_PAGE_MASK = 0xFFF
_DECOMPILES_KEY = "__perf_decompiles__"
_FIELDS_KEY = "__perf_fields__"
_DECOMPILE_LOCK = threading.RLock()
_DETERMINISTIC_MEMORY_LOCK = threading.RLock()
_SAT_LOCK = threading.RLock()
_SAT_DEPTH = 0
_SAT_ORIGINAL = None
_SAT_MARKER = "_perf_fast_satisfiable"
_DECOMPILER_PRESET = "basic"
_SOURCE = "source"
_SOURCE_DEBUG = "source-debug"
_SOURCE_DECOMPILE_C = "source-decompile-c"
_SOURCE_DECOMPILE_GO = "source-decompile-go"
_SOURCE_DECOMPILE_RUST = "source-decompile-rust"
_SOURCE_EVENTS = {
    _SOURCE: ("auto", None),
    _SOURCE_DEBUG: ("debug", "c"),
    _SOURCE_DECOMPILE_C: ("decompile", "c"),
    _SOURCE_DECOMPILE_GO: ("decompile", "go"),
    _SOURCE_DECOMPILE_RUST: ("decompile", "rust"),
}
_SOURCE_EVENT_NAMES = frozenset(_SOURCE_EVENTS)
_SOURCE_FLAVORS = {"c": "pseudocode", "go": "go", "rust": "rust"}
_VALID_EXPLORE_KEYS = frozenset(_cfg.explore_defaults().keys())
_EXPLORE_BUDGET_KEYS = ("steps", "states", "branches", "time_budget")

_BRANCH_JUMPKINDS = frozenset({"ijk_boring", "ijk_indirect"})
_NONDET_SIZE = 0x10000
_UNKNOWN_MAX = 0xFF
_ADDRESS_WINDOW = (
    _DEFAULT_ARCH._ASM_SCRATCH_BASE,
    _DEFAULT_ARCH._ASM_SCRATCH_BASE + _NONDET_SIZE,
)
_ANALYZE_MODES = ("auto", "disassemble", "trace", "explore")
_HEXDIGITS = set("0123456789abcdefABCDEF")
_ALWAYS_DISPLAY_COLUMNS = frozenset(
    {
        "address",
        "encoding",
        "size",
        "latency",
        "throughput",
        "uops",
        "ports",
        "depth",
        _DEFAULT_ARCH._ASM_INTEL_COLUMN,
        _DEFAULT_ARCH._ASM_ATT_COLUMN,
    }
)

_ANALYZE_MARKER_COLUMNS = frozenset(
    {
        _DEFAULT_ARCH._ASM_INTEL_COLUMN,
        _DEFAULT_ARCH._ASM_ATT_COLUMN,
        *_DEFAULT_ARCH._ASM_HEADER_COLUMNS,
        "encoding",
        "uops",
        "ports",
        "depth",
        "field-name",
        "field-offset",
        "field-size",
        "source",
        "source-debug",
        "source-decompile-c",
        "source-decompile-go",
        "source-decompile-rust",
    }
)

_PRUNE_KEYS = ("branch", "dcache", "dtlb")

_angr = _LazyModule("angr")
_claripy = _LazyModule("angr", ("claripy",))
_concretization_strategies = _LazyModule("angr.concretization_strategies")

_LAZY_ANGR_ATTRS = {
    "_angr_decompiler_pkg": ("angr.analyses.decompiler", None),
    "_angr_decompiler": ("angr.analyses.decompiler.decompiler", None),
    "_AngrRegionIdentifier": (
        "angr.analyses.decompiler.region_identifier",
        "RegionIdentifier",
    ),
}

os.environ.setdefault(
    "RTDB_BASE", os.path.join(tempfile.gettempdir(), "perf-labs-rtdb")
)
for _quiet_logger, _quiet_level in (
    ("angr.analyses.fcp", logging.CRITICAL),
    ("angr.state_plugins.unicorn_engine", logging.CRITICAL),
    ("angr.knowledge_plugins.rtdb", logging.CRITICAL),
    ("angr.analyses.cfg.cfg_fast", logging.ERROR),
):
    try:
        logging.getLogger(_quiet_logger).setLevel(_quiet_level)
    except Exception:  # pragma: no cover
        pass


@with_progress(None, "analyze")
def analyze(
    target=None,
    name=None,
    *,
    event=None,
    inputs=None,
    config=None,
    data=None,
    setup=None,
    teardown=None,
    argv=None,
    env=None,
    debug=False,
    quiet=False,  # pylint: disable=unused-argument
):
    config = _merge_analyze_config(config)
    _validate_explore(config)
    if event is None:
        event = _cfg.event_defaults("analyze")
    event = expand_aliases(event)
    if debug:
        _debug_json("effective config", config)
    file, resolved_target, snippet, name, raw = _bench._resolve_target(target, name)
    data = _bench._merge_data(None, data)
    _bench.check_data(data)
    argv = _bench._argv_words(file, argv)
    env = _bench._env_words(env)
    _bench._check_argv_regs(data, argv)
    if (
        file
        and resolved_target
        and _bench._is_entry_label(str(resolved_target))
        and not argv
        and not _bench._has_argv_data(data)
    ):
        raise ValueError(
            f"entry point {resolved_target!r} needs concretized arguments: "
            "pass them with --argv (CLI) or argv=[...] (Python), "
            "or explicit --data.rdi/rsi/rdx"
        )
    if file and resolved_target and _bench._is_entry_label(str(resolved_target)):
        data = _bench._entry_data(str(resolved_target), file, data, argv, env)
    columns = _split_columns(event)
    fields_requested = _fields_requested(columns)
    specified = bool(columns)
    source_events = _source_event_names(columns)
    if not specified:
        columns = list(_cfg.event_defaults("analyze"))
    mode = _analyze_mode(config)
    if debug:
        _debug_log(f"analyze target={target!r} mode={mode}")
    target = _uops_target(config)
    strict = bool(columns)
    records = {}
    debug_map = {}
    _name = str(
        name
        or (resolved_target if isinstance(resolved_target, str) else None)
        or target_text(resolved_target)
        or snippet
        or ""
    )
    set_label(_name or ("" if file else "analyze"), file=file)
    if snippet is not None:
        code, insns = _asm_instructions(
            snippet,
            setup,
            records,
            data,
            teardown,
            config=config,
            mode=mode,
            debug=debug,
        )
        file_label, label = None, name or code
        debug_map = {}
    else:
        label, file_label, insns, debug_map = _binary_instructions(
            file,
            resolved_target,
            config,
            setup,
            records,
            data,
            teardown,
            sources=source_events,
            mode=mode,
            fields=fields_requested,
            debug=debug,
        )
        label = name or label
        code = raw
    if not insns:
        raise ValueError(f"no instructions found for {label!r}")

    keep = {int(insn.address) for insn in insns}
    records = {
        int(address): row
        for address, row in (records or {}).items()
        if int(address) in keep
    }
    decompiles = {}
    field_values = None
    if isinstance(debug_map, dict):
        decompiles = debug_map.pop(_DECOMPILES_KEY, None) or {}
        field_values = debug_map.pop(_FIELDS_KEY, None)
    df = _instruction_frame(insns, records, target=target)
    if fields_requested:
        _add_field_columns(df, insns, field_values)
    df = _merge_args(df, inputs, file_label, label)
    df = _add_depth(df, insns)
    addresses = df["address"].tolist()
    debug_rows = _debug_rows(addresses, debug_map) if debug_map else None
    single_source = len(source_events) == 1
    decompile_info = None
    decompile_rows = None
    for source_event in source_events:
        info = decompiles.get(source_event)
        rows = _decompile_rows(addresses, info) if info is not None else debug_rows
        df[source_event] = _source_values(rows, len(df))
        if single_source and info is not None:
            decompile_info, decompile_rows = info, rows
    df = _select(df, columns, strict=strict)
    df.attrs["analyze"] = True
    df.attrs["file"] = file_label
    df.attrs["name"] = label
    df.attrs["code"] = code
    df.attrs["config"] = _bench.resolve_config(
        config, _bench._config_output_resolvers(data)
    )
    if data and any(data.get(k) for k in ("reg", "mem", "chars", "heap", "code")):
        df.attrs["data"] = data
        if data.get("chars"):
            df.attrs["data_chars"] = list(data["chars"])
        try:
            df = _bench.format_char_columns(df, data)
        except Exception:  # pragma: no cover
            pass
    if debug_rows is not None:
        df.attrs["debug"] = debug_rows
    elif single_source and decompile_rows is not None:
        df.attrs["debug"] = decompile_rows
    if single_source and decompile_info is not None:
        text = decompile_info.get("text") or ""
        df.attrs["decompile"] = text
        df.attrs["decompiled"] = text
        df.attrs["decompile_language"] = decompile_info.get("language")
        df.attrs["decompile_source"] = decompile_info.get("source")
        if decompile_rows is not None:
            df.attrs["decompile_debug"] = decompile_rows
    return df


def explore(
    proj,
    start,
    end,
    setup_asm=None,
    funcs=None,
    data=None,
    prototype=None,
    stack_size=None,
    stack_align=16,
    stack_mode="random",
    stack_seed=None,
    teardown_asm=None,
    errors=False,
    config=None,
    steps=None,
    states=None,
    branches=None,
    timeout=None,
    debug=False,
    _deadline=None,
):
    config = _validated_explore_config(config)
    explore_timeout = _resolve_timeout(config, timeout)
    deadline = _explore_deadline(explore_timeout, _deadline)
    if funcs is None:
        funcs, _ = functions(proj)
    is_func = start in {s for s, e in funcs.values()}

    if is_func:
        state = proj.factory.call_state(addr=start, prototype=prototype)
    else:
        state = proj.factory.blank_state(addr=start)
        get_arch(proj).map_stack(
            state,
            size=stack_size,
            align=stack_align,
            mode=stack_mode,
            seed=stack_seed,
        )

    if setup_asm:
        setup_asm = setup_asm.rstrip("\n")
        arch = get_arch(proj)
        setup_addr = arch._SETUP_BASE
        full_asm = arch.setup_jump_asm(setup_asm, start)
        encoding = arch.assemble(full_asm, setup_addr)
        state.memory.map_region(setup_addr, len(encoding) + 256, 7, init_zero=True)
        state.memory.store(setup_addr, encoding)
        arch.set_ip(state, setup_addr)

    _symbolic_options(state)
    sym_regs = _symbolic_regs(proj, state)

    if data is None:
        data = {"reg": {}, "mem": {}}

    explicit_regs = _bench._normalize_data_regs((data or {}).get("reg") or {})
    try:
        arch = get_arch(proj)
    except Exception:
        arch = get_arch()
    explicit_by_reg = {}
    for name, value in explicit_regs.items():
        try:
            canon = arch.canonical_register(name)
        except Exception:
            canon = str(name).strip().lower()
        explicit_by_reg[canon] = value
    _concretize_explicit_regs(state, arch, sym_regs, explicit_by_reg)

    _map_state_mem_pages(state, (data or {}).get("mem"))
    _init_libc_state(state)
    _hook_external_calls(proj)

    _nondet_options(state)

    ret_addrs = _ret_addrs(proj, start, end, funcs)
    world = _target_ranges(proj, _setup_ranges(setup_asm))

    def _run(state):
        return _explore_states(
            proj,
            state,
            ret_addrs,
            world,
            timeout=explore_timeout,
            config=config,
            steps=steps,
            states=states,
            branches=branches,
            deadline=deadline,
            debug=debug,
        )

    def _keep(found, name, sym):
        try:
            if not found.solver.symbolic(sym):
                return False
        except Exception:
            return False
        try:
            return any(name in str(c.variables) for c in found.solver.constraints)
        except Exception:
            return False

    pins = set()
    simgr = _run(state)
    states = _reached(simgr, errors)
    if _needs_reg_pinning(states, simgr, sym_regs, _keep):
        try:
            arch = get_arch(proj)
        except Exception:
            arch = get_arch()
        explicit_canon = set()
        for name in explicit_regs:
            try:
                explicit_canon.add(arch.canonical_register(name))
            except Exception:
                explicit_canon.add(str(name).strip().lower())
        pins = _pin_unknown_regs(state, sym_regs, explicit_canon, arch, concrete=True)
        simgr = _run(state)
        states = _reached(simgr, errors)
    records = _solution_records(states, sym_regs, _keep, pins)
    if teardown_asm:
        return _explore_teardown(proj, states, sym_regs, teardown_asm, _keep, pins)
    return records


def explore_asm(
    code,
    setup_asm=None,
    data=None,
    arch=None,
    stack_size=None,
    stack_align=16,
    stack_mode="random",
    stack_seed=None,
    teardown_asm=None,
    errors=False,
    pin=True,
    keep_all=False,
    symbolic_flags=False,
    symbolic_vectors=False,
    symbolic_memory=False,
    explicit_names=False,
    meta=None,
    base=None,
    timeout=None,
    config=None,
    steps=None,
    states=None,
    branches=None,
    debug=False,
    _deadline=None,
):
    config = _validated_explore_config(config)
    explore_timeout = _resolve_timeout(config, timeout)
    deadline = _explore_deadline(explore_timeout, _deadline)
    if arch is None:
        arch = get_arch()
    if data is None:
        data = {"reg": {}, "mem": {}}

    raw = bytes(code) if isinstance(code, (bytes, bytearray, memoryview)) else None
    start = int(base) if base is not None else int(arch._SETUP_BASE)
    raw_mem_bases = set()
    setup_region = None
    if raw is not None:
        encoding = raw
        if not encoding:
            return []
        full = ""
        if setup_asm:
            setup_addr = int(arch._SETUP_BASE)
            if setup_addr == int(start):
                setup_addr = int(start) - 0x10000
            setup_full = arch.setup_jump_asm(setup_asm.rstrip("\n"), start)
            setup_encoding = arch.assemble(setup_full, setup_addr)
            if not setup_encoding:
                return []
            setup_region = (setup_addr, setup_encoding)
    else:
        full = ""
        if setup_asm:
            full += setup_asm.rstrip("\n") + "\n"
        full += (code or "").rstrip("\n") + "\n"
        try:
            encoding = arch.assemble(full, start)
        except Exception:
            return []
        if not encoding:
            return []
    if raw is not None:
        try:
            md = arch.disassembler()
            md.detail = True
            for insn in md.disasm(bytes(encoding), start):
                for operand in arch.instruction_operands(insn):
                    if not operand or operand[0] != "mem":
                        continue
                    for reg in (operand[1], operand[2]):
                        if reg:
                            raw_mem_bases.add(str(reg))
        except Exception:
            raw_mem_bases = set()

    mode = stack_mode
    skip_stack_init = False
    if not teardown_asm and not _data_touches_stack(data, arch, stack_size):
        try:
            skip_stack_init = not arch.uses_stack(encoding, start)
        except Exception:  # pragma: no cover
            skip_stack_init = False
    if skip_stack_init and str(stack_mode).strip().lower() in ("random", "fixed"):
        mode = "zero"

    proj = _angr.load_shellcode(
        bytes(encoding), arch=arch._ANGR_ARCH_NAME, load_address=start
    )
    state = proj.factory.blank_state(addr=start)
    arch.map_stack(
        state,
        size=stack_size,
        align=stack_align,
        mode=mode,
        seed=stack_seed,
        init_zero=not skip_stack_init,
    )
    try:
        state.memory.store(
            arch.stack_pointer(state),
            _claripy.BVV(start - 0x1000, 64),
            size=8,
            endness=state.arch.memory_endness,
        )
    except Exception:
        pass

    if setup_region is not None:
        try:
            setup_addr, setup_encoding = setup_region
            state.memory.map_region(
                setup_addr, len(setup_encoding) + 256, 7, init_zero=True
            )
            state.memory.store(setup_addr, setup_encoding)
            arch.set_ip(state, setup_addr)
            state.memory.store(
                arch.stack_pointer(state),
                _claripy.BVV(start - 0x1000, 64),
                size=8,
                endness=state.arch.memory_endness,
            )
        except Exception:
            return []

    _symbolic_options(state)
    sym_regs = _symbolic_regs(proj, state, prefix="asm_", explicit_names=explicit_names)
    if symbolic_flags:
        _symbolic_flags(state, prefix="asm_", explicit_names=explicit_names)
    vector_regs = (
        _symbolic_vectors(proj, state, prefix="asm_", explicit_names=explicit_names)
        if symbolic_vectors
        else {}
    )

    explicit_regs = (data or {}).get("reg") or {}
    explicit_canon = {}
    for k, v in explicit_regs.items():
        try:
            ck = arch.canonical_register(arch.canonical_data_reg(k))
        except Exception:
            continue
        try:
            explicit_canon[ck] = (
                list(v)
                if isinstance(v, (list, tuple))
                else int(v, 0)
                if isinstance(v, str)
                else int(v)
            )
        except (TypeError, ValueError):
            continue
    _concretize_explicit_regs(state, arch, {**sym_regs, **vector_regs}, explicit_canon)

    pins = _pin_unknown_regs(state, sym_regs, explicit_canon, arch) if pin else set()
    _map_state_mem_pages(state, (data or {}).get("mem"))

    end = start + len(encoding)
    td_base, td_size = _teardown_end(teardown_asm) if teardown_asm else (None, 0)
    jump_to = start - 0x1000
    if td_size:
        try:
            td = arch.assemble(arch.normalize_asm(f"{teardown_asm};"), td_base)
            try:
                last = list(arch.disassembler().disasm(td, td_base))[-1]
                has_ret = arch.is_return_mnemonic(last.mnemonic)
            except Exception:
                has_ret = False
            if not has_ret:
                td += arch.return_stub_bytes()
            td_size = len(td)
            state.memory.map_region(td_base, td_size + 256, 7, init_zero=True)
            state.memory.store(td_base, td)
            jump_to = int(td_base)
            end = jump_to + int(td_size)
            try:
                state.memory.store(
                    arch.stack_pointer(state),
                    _claripy.BVV(end, 64),
                    size=8,
                    endness=state.arch.memory_endness,
                )
            except Exception:
                pass
        except Exception:  # pragma: no cover
            jump_to = start - 0x1000
            td_size = 0
    try:
        store_addr = end if not td_size else start + len(encoding)
        state.memory.store(
            store_addr,
            arch.assemble(arch.jump_asm(jump_to), store_addr),
        )
    except Exception:
        pass
    world = [(start, start + len(encoding) + 0x1000)]
    if setup_region is not None:
        setup_addr, setup_encoding = setup_region
        world.append((int(setup_addr), int(setup_addr) + len(setup_encoding) + 0x1000))
    if td_size:
        world.append((int(td_base), int(td_base) + int(td_size)))
    _nondet_options(state)
    if symbolic_memory:
        with _deterministic_memory(prefix="asm_mem"):
            simgr = _explore_states(
                proj,
                state,
                {end},
                world,
                timeout=explore_timeout,
                config=config,
                steps=steps,
                states=states,
                branches=branches,
                deadline=deadline,
                debug=debug,
            )
    else:
        simgr = _explore_states(
            proj,
            state,
            {end},
            world,
            timeout=explore_timeout,
            config=config,
            steps=steps,
            states=states,
            branches=branches,
            deadline=deadline,
            debug=debug,
        )

    try:
        mem_bases = set(arch.mem_regs(full)) | raw_mem_bases
    except Exception:
        mem_bases = set(raw_mem_bases)

    def _keep(found, name, sym):
        try:
            if not found.solver.symbolic(sym):
                return False
        except Exception:
            return False
        if keep_all:
            return True
        cname = arch.canonical_register(name)
        return cname in explicit_canon or cname in mem_bases or name in mem_bases

    budget = _simgr_budget(simgr) or _explore_effective_budget(
        config=config, timeout=timeout, steps=steps, states=states, branches=branches
    )
    states = _reached(simgr, errors)
    records = _solution_records(states, sym_regs, _keep, pins)
    if meta is not None:
        try:
            exhausted = [
                key
                for key in budget.get("exhausted") or ()
                if key in _EXPLORE_BUDGET_KEYS
            ]
            complete = not (
                simgr.active
                or getattr(simgr, "pruned", None)
                or getattr(simgr, "errored", None)
            )
            meta.update(
                {
                    "simgr": simgr,
                    "states": states,
                    "records": records,
                    "base": int(start),
                    "end": int(end),
                    "encoding": bytes(encoding),
                    "sym_regs": dict(sym_regs),
                    "vector_regs": dict(vector_regs),
                    "pins": set(pins),
                    "complete": complete,
                    "budget": budget,
                    "exhausted": exhausted,
                    "hint": "" if complete else _explore_budget_hint(exhausted, budget),
                }
            )
        except Exception:
            pass
    return records


class ProofResult(dict):
    def __bool__(self):
        return bool(self.get("equivalent"))

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None

    def __eq__(self, other):
        if isinstance(other, bool):
            return bool(self) == other
        return super().__eq__(other)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __repr__(self):
        status = self.get("status", "unknown")
        left = str(self.get("left", ""))[:40]
        right = str(self.get("right", ""))[:40]
        return f"ProofResult(status={status!r}, left={left!r}, right={right!r})"


def prove(
    left,
    right,
    *,
    setup=None,
    teardown=None,
    data=None,
    arch=None,
    base=None,
    stack_size=None,
    stack_align=16,
    stack_mode="zero",
    stack_seed=0,
    pin=False,
    flags=True,
    vectors=True,
    memory=True,
    errors=True,
    timeout=None,
    config=None,
    steps=None,
    states=None,
    branches=None,
    debug=False,
    _deadline=None,
):
    config = _validated_explore_config(config)
    if arch is None:
        arch = get_arch()
    timeout = _resolve_timeout(config, timeout)
    deadline = _explore_deadline(timeout, _deadline)
    try:
        left_code = _prove_code(left)
        right_code = _prove_code(right)
    except (TypeError, ValueError) as ex:
        raise ValueError(str(ex)) from ex

    run_data = copy.deepcopy(data) if data is not None else {"reg": {}, "mem": {}}
    if not isinstance(run_data, dict):
        raise ValueError(f"data must be a dict, got {run_data!r}")
    run_data.setdefault("reg", {})
    run_data.setdefault("mem", {})

    explore_kwargs = {
        "setup_asm": setup,
        "teardown_asm": teardown,
        "data": run_data,
        "arch": arch,
        "stack_size": stack_size,
        "stack_align": stack_align,
        "stack_mode": stack_mode,
        "stack_seed": stack_seed,
        "pin": bool(pin),
        "keep_all": True,
        "symbolic_flags": bool(flags),
        "symbolic_vectors": bool(vectors),
        "symbolic_memory": True,
        "explicit_names": True,
        "errors": bool(errors),
        "base": base,
        "timeout": timeout,
        "config": config,
        "steps": steps,
        "states": states,
        "branches": branches,
        "debug": debug,
        "_deadline": deadline,
    }
    left_meta, right_meta = {}, {}
    try:
        left_records = explore_asm(left_code, meta=left_meta, **explore_kwargs)
    except Exception as ex:  # pragma: no cover - defensive
        left_records = []
        left_meta["error"] = repr(ex)
    try:
        right_records = explore_asm(right_code, meta=right_meta, **explore_kwargs)
    except Exception as ex:  # pragma: no cover - defensive
        right_records = []
        right_meta["error"] = repr(ex)

    effective_budget = _explore_effective_budget(
        config=config, timeout=timeout, steps=steps, states=states, branches=branches
    )
    payload = {
        "equivalent": False,
        "proven": False,
        "status": "inconclusive",
        "reason": "",
        "hint": "",
        "exhausted": [],
        "budget": dict(effective_budget),
        "left": left_code,
        "right": right_code,
        "counterexample": None,
        "detail": None,
        "paths": {"left": 0, "right": 0},
    }

    def _result():
        return ProofResult(payload)

    def _inconclusive(reason, with_hint=False):
        budget, exhausted = _budgets_from_metas(
            (left_meta, right_meta), effective_budget
        )
        incomplete = any(
            isinstance(m, dict) and m.get("complete") is False
            for m in (left_meta, right_meta)
        )
        hint = ""
        if with_hint or exhausted or incomplete:
            meta_hint = next(
                (
                    m.get("hint")
                    for m in (left_meta, right_meta)
                    if isinstance(m, dict) and m.get("hint")
                ),
                "",
            )
            hint = meta_hint or _explore_budget_hint(exhausted, budget)
        payload["budget"] = budget
        payload["exhausted"] = exhausted
        payload["hint"] = hint
        payload["reason"] = f"{reason}; {hint}" if hint else reason
        return _result()

    left_states = [
        record.get("state")
        for record in left_records or ()
        if isinstance(record, dict) and record.get("state") is not None
    ]
    right_states = [
        record.get("state")
        for record in right_records or ()
        if isinstance(record, dict) and record.get("state") is not None
    ]
    payload["paths"] = {"left": len(left_states), "right": len(right_states)}

    if not left_states or not right_states:
        return _inconclusive("no terminal states were explored")
    if not left_meta.get("complete") or not right_meta.get("complete"):
        return _inconclusive("exploration was incomplete")
    constrained = bool(pin) or bool(run_data.get("mem"))
    if not constrained:
        for value in (run_data.get("reg") or {}).values():
            if not isinstance(value, (list, tuple)):
                constrained = True
                break
    if not constrained and (
        (_prove_branchy(left_states) and not _prove_covers(left_states))
        or (_prove_branchy(right_states) and not _prove_covers(right_states))
    ):
        return _inconclusive("exploration did not cover every input", with_hint=True)

    sym_regs = {
        **dict(left_meta.get("sym_regs") or {}),
        **dict(right_meta.get("sym_regs") or {}),
    }
    reg_names = sorted(sym_regs)
    vector_names = []
    if vectors:
        vector_names = sorted(
            {
                *dict(left_meta.get("vector_regs") or {}),
                *dict(right_meta.get("vector_regs") or {}),
            }
        )

    for left_state in left_states:
        for right_state in right_states:
            status, detail = _prove_pair(
                left_state,
                right_state,
                reg_names,
                flags=flags,
                vectors=vector_names,
                memory=memory,
            )
            if status == "incomplete":
                payload["reason"] = "state comparison was incomplete"
                return _result()
            if status != "mismatch":
                continue
            payload["status"] = "counterexample"
            payload["reason"] = f"{detail.get('name') or 'state'} differs"
            payload["detail"] = detail.get("name")
            payload["counterexample"] = _prove_counterexample(
                detail.get("solver"), detail.get("diff"), sym_regs
            )
            return _result()

    payload.update(
        {
            "equivalent": True,
            "proven": True,
            "status": "proven",
            "reason": "all explored paths are equivalent",
        }
    )
    return _result()


def solve(solutions, branch_cfg=None, arch=None, limit=None):
    if not solutions:
        return []
    limit = None if limit is None else max(1, int(limit))

    pinned_addrs = _pinned_branch_addrs(branch_cfg)
    evaluator = _ModelEvaluator(prune_bounds=True)

    models = []
    for solution in solutions:
        state = solution["state"]
        needed = set()
        for accesses in (solution["reads"], solution["writes"]):
            for entry in accesses or ():
                for expr in entry:
                    if expr is None:
                        continue
                    for var_key, _node in evaluator.leaves(expr):
                        needed.add(var_key)

        ret_sym = _return_sym(state)
        ret_values = _return_values(ret_sym) if ret_sym is not None else []
        states = [state]
        if len(ret_values) > 1:
            states = []
            for v in ret_values:
                st = state.copy()
                st.solver.add(ret_sym == v)
                states.append(st)

        for st in states:
            inputs = solution["reg"]
            regs = {}
            for name, value in zip(
                list(inputs), _fast_min_ints(st, list(inputs.values()))
            ):
                if value is not None:
                    regs[name] = value
            assignment = evaluator.assignments(st, needed)

            reads, writes = [], []
            read_index, write_index = {}, {}
            for accesses, out, index, last in (
                (solution["reads"], reads, read_index, False),
                (solution["writes"], writes, write_index, True),
            ):
                if not accesses:
                    continue
                flat = [expr for entry in accesses for expr in entry]
                if assignment is not None:
                    resolved = [evaluator.value(st, expr, assignment) for expr in flat]
                else:
                    resolved = eval_ints(st, flat)
                for i in range(len(accesses)):
                    entry = resolved[3 * i : 3 * i + 3]
                    if len(entry) != 3:
                        continue
                    addr, length, value = entry
                    if addr is None or length is None:
                        continue
                    if not 0 <= addr < (1 << 64):
                        continue
                    _collapse_access(
                        out,
                        index,
                        addr,
                        length,
                        0 if value is None else value,
                        last=last,
                    )

            model = {"reg": regs, "reads": reads, "writes": writes}
            if pinned_addrs:
                model["blocks"] = _executed_bbl_addrs([solution])
                model["branch_deps"] = _branch_deps(st, model, pinned_addrs, arch)
            models.append(model)
            if limit is not None and len(models) >= limit:
                return models

    return models


def explored_data_dict(solutions=None, models=None):
    if models is None:
        try:
            models = _models_cached(solutions or [], None, None)
        except Exception:
            models = []
    models = models or []
    try:
        harness = set(get_arch()._HARNESS_REGS or ())
    except Exception:
        harness = set()
    regs_vals = {}
    mem_vals = {}
    for m in models or []:
        for name, v in (m.get("reg") or {}).items():
            canon = _bench._canonical_data_reg_key(name)
            if canon in harness:
                continue
            try:
                iv = int(v) & 0xFFFFFFFFFFFFFFFF
            except (TypeError, ValueError):
                continue
            lst = regs_vals.setdefault(canon, [])
            if iv not in lst:
                lst.append(iv)
        for a, _, v in (m.get("reads") or []) + (m.get("writes") or []):
            try:
                key = f"0x{int(a):x}"
            except (TypeError, ValueError):
                continue
            try:
                iv = int(v) & 0xFFFFFFFFFFFFFFFF
            except (TypeError, ValueError):
                iv = 0
            lst = mem_vals.setdefault(key, [])
            if iv not in lst:
                lst.append(iv)
    regs = {k: (v[0] if len(v) == 1 else list(v)) for k, v in regs_vals.items()}
    mem = {k: (v[0] if len(v) == 1 else list(v)) for k, v in mem_vals.items()}
    return {"reg": regs, "mem": mem}


def is_analyze_frame(df):
    attrs = getattr(df, "attrs", {}) or {}
    if attrs.get("analyze") is True:
        return True
    try:
        columns = {str(column) for column in df.columns}
    except Exception:
        return False
    if columns & _ANALYZE_MARKER_COLUMNS:
        return True
    return bool(columns & {"latency", "throughput"})


def normalize_analyze_columns(df):
    try:
        columns = list(df.columns)
    except Exception:
        return df
    rename = {
        column: _DEFAULT_ARCH._ASM_HEADER_COLUMNS[column]
        for column in columns
        if column in _DEFAULT_ARCH._ASM_HEADER_COLUMNS
        and _DEFAULT_ARCH._ASM_HEADER_COLUMNS[column] not in columns
    }
    if not rename:
        return df
    out = df.rename(columns=rename)
    try:
        out.attrs.update(getattr(df, "attrs", {}) or {})
    except Exception:
        pass
    return out


def prepare_analyze_frame(df, explicit=False):
    df = normalize_analyze_columns(df)
    attrs = dict(getattr(df, "attrs", {}) or {})
    meta_columns = attrs.get("analyze_columns")
    if isinstance(meta_columns, list) and not meta_columns:
        meta_columns = None
    label_updates = {}
    if attrs.get("analyze_name") is not None:
        label_updates["name"] = attrs.get("analyze_name")
    if attrs.get("analyze_file") is not None:
        label_updates["file"] = attrs.get("analyze_file")
    if label_updates and any(column in df.columns for column in label_updates):
        df = df.copy()
        for column, value in label_updates.items():
            if column in df.columns:
                df[column] = value
    if not explicit and isinstance(meta_columns, list):
        keep = [column for column in meta_columns if column in df.columns]
        if keep and list(df.columns) != keep:
            df = df[keep].copy()
    try:
        df.attrs.update(attrs)
    except Exception:
        pass
    return df


def format_analyze_table(df):
    if df is None or not hasattr(df, "columns") or not hasattr(df, "copy"):
        return ""
    out = df.copy()
    if len(out.columns) == 0:
        return ""
    try:
        if len(out) == 0:
            return str(out)
    except Exception:
        pass
    out = _drop_empty_columns(out)
    if len(out.columns) == 0:
        return ""
    table = _hex_addresses(_format_table_values(out), columns=("address",))
    table = table.astype(str)
    header = (
        _DEFAULT_ARCH._ASM_SYNTAX_HEADERS.get(str(out.columns[0]))
        if len(out.columns) == 1
        else None
    )
    if header:
        lines = [header, *table.iloc[:, 0].tolist()]
        return "\n".join(lines)
    return _format_frame(table)


def _stack_size(spec):
    return _bench._stack_size(spec)


def _stack_align(spec):
    return _bench._stack_align(spec)


def _project_cache_id(file, config):
    return _bench._project_cache_id(file, config)


@functools.cache
def _fast_can_head_loop(graph, scc_key, head):
    import networkx as nx

    scc = set(scc_key)
    rest = scc - {head}
    for inner in nx.strongly_connected_components(graph.subgraph(rest)):
        if len(inner) < 2:
            continue
        inner_entries = {
            n
            for n in inner
            if any(pred in scc and pred not in inner for pred in graph.predecessors(n))
        }
        if len(inner_entries) != 1 or not _fast_can_head_loop(
            graph, frozenset(inner), next(iter(inner_entries))
        ):
            return False
    return True


@functools.cache
def _fast_region_identifier():
    from angr.analyses.decompiler.region_identifier import RegionIdentifier

    class _FastRegionIdentifier(RegionIdentifier):
        @staticmethod
        def _nested_loop_count(graph, scc, head):
            return 0

        def _find_loop_headers(self, graph):
            _fast_can_head_loop.cache_clear()
            return super()._find_loop_headers(graph)

        @classmethod
        def _can_head_loop(cls, graph, scc, head):
            return _fast_can_head_loop(graph, frozenset(scc), head)

    return _FastRegionIdentifier


def __getattr__(name):
    if name in (
        "_stack_size",
        "_stack_align",
        "_project_cache_id",
        "_bench_project",
    ):
        return getattr(_bench, name)
    if name == "_FastRegionIdentifier":
        value = _fast_region_identifier()
        globals()[name] = value
        return value
    if name in _LAZY_ANGR_ATTRS:
        module_name, attribute = _LAZY_ANGR_ATTRS[name]
        module = importlib.import_module(module_name)
        value = getattr(module, attribute) if attribute else module
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@contextlib.contextmanager
def _fast_region_identification():
    package = importlib.import_module("angr.analyses.decompiler")
    module = importlib.import_module("angr.analyses.decompiler.decompiler")
    identifier = _fast_region_identifier()
    with _DECOMPILE_LOCK:
        previous = package.RegionIdentifier
        package.RegionIdentifier = identifier
        module.RegionIdentifier = identifier
        try:
            yield
        finally:
            package.RegionIdentifier = previous
            module.RegionIdentifier = previous


def _parse_explore_int(path, value, minimum=0):
    if isinstance(value, (list, tuple)):
        raise ValueError(f"{path} must be a single integer >= {minimum}, got {value!r}")
    try:
        if isinstance(value, bool):
            raise TypeError
        number = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as ex:
        raise ValueError(
            f"{path} must be an integer >= {minimum}, got {value!r}"
        ) from ex
    if number < minimum:
        raise ValueError(f"{path} must be >= {minimum}, got {value!r}")
    return number


def _parse_explore_time_budget(value):
    if isinstance(value, (list, tuple)):
        raise ValueError(
            f"backend.explore.time_budget must be a single value >= 0, got {value!r}"
        )
    try:
        if isinstance(value, bool):
            raise TypeError
        number = float(value)
    except (TypeError, ValueError) as ex:
        raise ValueError(
            f"backend.explore.time_budget must be >= 0, got {value!r}"
        ) from ex
    if math.isnan(number) or number < 0:
        raise ValueError(f"backend.explore.time_budget must be >= 0, got {value!r}")
    return number


def _validate_explore(config):
    backend = (config or {}).get("backend") if isinstance(config, dict) else None
    explore_cfg = backend.get("explore") if isinstance(backend, dict) else None
    if explore_cfg is None:
        return
    if not isinstance(explore_cfg, dict):
        raise ValueError(
            f"unknown backend.explore config {explore_cfg!r}; expected a dict like "
            f"{_cfg.explore_defaults()!r}"
        )
    for key in explore_cfg:
        if key not in _VALID_EXPLORE_KEYS:
            raise ValueError(
                f"unknown backend.explore key {key!r}; expected one of "
                f"{', '.join(sorted(_VALID_EXPLORE_KEYS))}"
            )
    for key in ("steps", "states", "branches"):
        value = explore_cfg.get(key)
        if value is not None:
            explore_cfg[key] = _parse_explore_int(
                f"backend.explore.{key}",
                value,
                minimum=0 if key in ("steps", "states", "branches") else 1,
            )
    timeout = explore_cfg.get("time_budget")
    if timeout is not None:
        explore_cfg["time_budget"] = _parse_explore_time_budget(timeout)


def _validated_explore_config(config):
    config = copy.deepcopy(config) if config is not None else None
    _validate_explore(config)
    return config


def _fmt_explore_value(key, value):
    if key == "time_budget":
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        return str(int(number)) if number.is_integer() else str(number)
    return str(value)


def _explore_effective_budget(
    config=None, timeout=None, steps=None, states=None, branches=None
):

    def _int_or(fallback, value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return int(fallback)

    def _from_config(getter, fallback):
        try:
            return int(getter(config))
        except Exception:
            return int(fallback)

    defaults = {
        "steps": _cfg.explore_default("steps"),
        "states": _cfg.explore_default("states"),
        "branches": _cfg.explore_default("branches"),
        "time_budget": _cfg.explore_default("time_budget"),
    }
    try:
        eff_timeout = (
            float(timeout)
            if timeout is not None
            else float(_cfg.explore_time_budget_value(config))
        )
    except Exception:
        eff_timeout = float(defaults["time_budget"])
    return {
        "steps": (
            _int_or(defaults["steps"], steps)
            if steps is not None
            else _from_config(_cfg.explore_steps, defaults["steps"])
        ),
        "states": (
            _int_or(defaults["states"], states)
            if states is not None
            else _from_config(_cfg.explore_states_limit, defaults["states"])
        ),
        "branches": (
            _int_or(defaults["branches"], branches)
            if branches is not None
            else _from_config(_cfg.explore_branches_limit, defaults["branches"])
        ),
        "time_budget": eff_timeout,
    }


def _explore_budget_hint(exhausted=(), budget=None):
    budget = budget if isinstance(budget, dict) else {}
    parts = []
    seen = []
    for key in exhausted or ():
        if key not in _EXPLORE_BUDGET_KEYS or key in seen:
            continue
        seen.append(key)
        current = budget.get(key)
        if current is None:
            parts.append(f"increase backend.explore.{key}")
            continue
        parts.append(
            f"increase backend.explore.{key} from {_fmt_explore_value(key, current)} "
            f"(e.g. --config.backend.explore.{key}=...)"
        )
    if not seen:
        parts.append("increase backend.explore.steps/states/branches/timeout")
    arg_reg = get_arch().argument_register(0)
    parts.append(
        f"or concretize inputs (e.g. data={{'reg': {{'{arg_reg}': 1}}}} / "
        f"--data.{arg_reg}=1, plus explicit memory values) to limit the "
        "explored solution space"
    )
    return "; ".join(parts)


def _simgr_budget(simgr):
    info = getattr(simgr, "_perf_explore_budget", None)
    return dict(info) if isinstance(info, dict) else {}


def _budgets_from_metas(metas, fallback):
    budget = dict(fallback or {})
    exhausted = []
    for meta in metas or ():
        if not isinstance(meta, dict):
            continue
        info = meta.get("budget")
        if isinstance(info, dict):
            for key in _EXPLORE_BUDGET_KEYS:
                if key in info:
                    budget[key] = info[key]
            candidates = info.get("exhausted") or ()
        else:
            candidates = ()
        for key in (*candidates, *(meta.get("exhausted") or ())):
            if key in _EXPLORE_BUDGET_KEYS and key not in exhausted:
                exhausted.append(key)
    return budget, exhausted


def _explore_key(config=None):
    return (
        _cfg.explore_steps(config),
        _cfg.explore_states_limit(config),
        _cfg.explore_branches_limit(config),
        _cfg.explore_time_budget_value(config),
    )


def _debug_json(title, obj):
    try:
        text = dumps_json(obj, indent=2)
    except Exception:  # pragma: no cover
        try:
            text = repr(obj)
        except Exception:
            text = "<unprintable>"
    _debug_log(f"{title}:\n{text}")


def _merge_analyze_config(config):
    base = _cfg.analyze_config()
    if config is None:
        override = {}
    elif isinstance(config, dict):
        override = config
    else:
        raise ValueError(f"config must be a dict, got {config!r}")
    merged = _deep_merge(base, copy.deepcopy(override))
    return _bench._merge_config(merged)


def _add_depth(df, insns):
    if not isinstance(df, pd.DataFrame):
        return df
    levels_by_addr = {}
    try:
        levels = _assembly_indents(insns)
        levels_by_addr = {
            int(insn.address): int(level) for insn, level in zip(insns, levels)
        }
    except Exception:  # pragma: no cover - defensive
        pass
    depths = []
    try:
        addresses = df["address"].tolist() if "address" in df.columns else []
        for address in addresses:
            try:
                depths.append(levels_by_addr.get(int(address), 0))
            except (TypeError, ValueError):
                depths.append(0)
    except Exception:  # pragma: no cover - defensive
        depths = []
    if len(depths) != len(df):
        depths = [0] * len(df)
    depth = pd.Series(depths, index=df.index, dtype="int64")
    if _DEPTH_COLUMN in df.columns:
        df[_DEPTH_COLUMN] = depth
    else:
        position = (
            list(df.columns).index(_DEFAULT_ARCH._ASM_INTEL_COLUMN)
            if _DEFAULT_ARCH._ASM_INTEL_COLUMN in df.columns
            else len(df.columns)
        )
        df.insert(position, _DEPTH_COLUMN, depth)
    return df


def _prove_code(value):
    if isinstance(value, dict):
        for key in ("asm", "code", "bytes", "blob"):
            if key in value:
                return _prove_code(value[key])
        raise ValueError("asm input must contain 'asm' or 'bytes'")
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    raise TypeError(f"asm input must be a string or bytes, got {type(value).__name__}")


def _prove_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        pass
    try:
        return int(value.args[0])
    except Exception:
        return None


def _prove_branchy(states):
    for state in states or ():
        try:
            if _state_branch_count(state) > 0:
                return True
        except (AttributeError, TypeError, ValueError):
            return True
    return False


def _prove_covers(states):
    if not states:
        return False
    terms = []
    for state in states:
        try:
            constraints = list(state.solver.constraints)
        except Exception:
            return False
        if not constraints:
            return True
        try:
            terms.append(_claripy.And(*constraints))
        except Exception:
            return False
    solver = _claripy.Solver()
    try:
        solver.add(_claripy.Not(_claripy.Or(*terms)))
        return not solver.satisfiable()
    except Exception:
        return False


def _prove_window_equality(expr):
    if getattr(expr, "op", None) != "__eq__":
        return False
    try:
        first, second = expr.args
    except (TypeError, ValueError):
        return False
    for value, other in ((first, second), (second, first)):
        if getattr(value, "op", None) != "BVV":
            continue
        try:
            number = int(value.args[0])
        except (IndexError, TypeError, ValueError):
            continue
        if not _ADDRESS_WINDOW[0] <= number < _ADDRESS_WINDOW[1]:
            continue
        try:
            names = getattr(other, "variables", ()) or ()
        except Exception:
            names = ()
        if any(str(name).startswith("asm_") for name in names):
            return True
    return False


def _prove_pair(left, right, reg_names, *, flags=False, vectors=(), memory=True):
    try:
        constraints = list(left.solver.constraints) + list(right.solver.constraints)
        sanitized = [
            constraint
            for constraint in constraints
            if not _prove_window_equality(constraint)
        ]
    except Exception:
        return "incomplete", {}
    solver = _claripy.Solver()
    read_solver = _claripy.Solver()
    try:
        solver.add(list(constraints))
        read_solver.add(list(sanitized))
        if not solver.satisfiable():
            return None, {}
        if not read_solver.satisfiable():
            return None, {}
    except Exception:
        return "incomplete", {}

    names = list(reg_names)
    if flags:
        names.append(get_arch().flag_register())
    names.extend(vectors)
    seen = set()
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        try:
            left_value = left.registers.load(name)
            right_value = right.registers.load(name)
        except Exception:
            return "incomplete", {}
        try:
            diff = left_value != right_value
        except Exception:
            return "incomplete", {}
        sat = _prove_sat(solver, diff)
        if sat is None:
            return "incomplete", {}
        if sat:
            return "mismatch", {"name": name, "diff": diff, "solver": solver}

    if memory:
        status, detail = _prove_memory(left, right, solver, read_solver=read_solver)
        if status is not None:
            return status, detail
    return None, {}


def _prove_reads(left, right, solver):
    try:
        left_reads = list(left.globals.get("reads") or ())
        right_reads = list(right.globals.get("reads") or ())
    except Exception:
        return "incomplete", {}
    if len(left_reads) != len(right_reads):
        return "mismatch", {
            "name": "memory",
            "diff": _claripy.BoolV(True),
            "solver": solver,
        }
    for left_entry, right_entry in zip(left_reads, right_reads):
        try:
            left_addr, left_len, _left_value = left_entry
            right_addr, right_len, _right_value = right_entry
        except (TypeError, ValueError):
            return "incomplete", {}
        if _prove_int(left_len) != _prove_int(right_len):
            return "mismatch", {
                "name": "memory",
                "diff": _claripy.BoolV(True),
                "solver": solver,
            }
        try:
            diff = left_addr != right_addr
        except Exception:
            return "incomplete", {}
        sat = _prove_sat(solver, diff)
        if sat is None:
            return "incomplete", {}
        if sat:
            return "mismatch", {
                "name": "memory",
                "diff": diff,
                "solver": solver,
            }
    return None, {}


def _prove_memory(left, right, solver, read_solver=None):
    status, detail = _prove_reads(
        left, right, solver if read_solver is None else read_solver
    )
    if status is not None:
        return status, detail
    for state in (left, right):
        try:
            writes = state.globals.get("writes") or ()
        except Exception:
            return "incomplete", {}
        for entry in writes:
            try:
                address, length, _value = entry
            except (TypeError, ValueError):
                return "incomplete", {}
            size = _prove_int(length)
            if size is None or size <= 0 or size > 64:
                return "incomplete", {}
            try:
                left_value = left.memory.load(address, size)
                right_value = right.memory.load(address, size)
                diff = left_value != right_value
            except Exception:
                return "incomplete", {}
            sat = _prove_sat(solver, diff)
            if sat is None:
                return "incomplete", {}
            if sat:
                return "mismatch", {
                    "name": "memory",
                    "diff": diff,
                    "solver": solver,
                }
    return None, {}


def _prove_sat(solver, diff):
    try:
        return bool(solver.satisfiable(extra_constraints=(diff,)))
    except Exception:
        return None


def _prove_counterexample(solver, diff, sym_regs):
    if solver is None or diff is None:
        return None
    regs = {}
    for name, sym in sym_regs.items():
        try:
            values = solver.eval(sym, 1, extra_constraints=(diff,))
        except Exception:
            continue
        if not values:
            continue
        try:
            regs[str(name)] = int(values[0]) & 0xFFFFFFFFFFFFFFFF
        except Exception:  # pragma: no cover
            continue
    return {"reg": regs}


class _ModelEvaluator:
    def __init__(self, prune_bounds=False):
        self._leaf_cache = {}
        self._component_cache = {}
        self._pruned_cache = {}
        self._prune_bounds = bool(prune_bounds)

    def _pruned_constraint(self, constraint, bounds):
        if not self._prune_bounds or id(constraint) not in bounds:
            return constraint
        key = id(constraint)
        cached = self._pruned_cache.get(key)
        if cached is not None:
            return cached
        args = list(getattr(constraint, "args", ()) or ())
        if len(args) > 8:
            try:
                constraint = _claripy.And(*args[:8])
            except Exception:
                pass
        self._pruned_cache[key] = constraint
        return constraint

    @staticmethod
    def _var_key(node):
        try:
            name = node.args[0]
            if not isinstance(name, str):
                name = str(node)
        except Exception:
            name = str(node)
        try:
            size = int(node.size())
        except Exception:
            size = 0
        return (name, size)

    def leaves(self, ast):
        key = id(ast)
        cached = self._leaf_cache.get(key)
        if cached is not None:
            return cached
        found = []
        seen = set()
        stack = [ast]
        while stack:
            node = stack.pop()
            if getattr(node, "op", None) == "BVS":
                var_key = self._var_key(node)
                if var_key not in seen:
                    seen.add(var_key)
                    found.append((var_key, node))
                continue
            try:
                args = node.args
            except Exception:
                continue
            for arg in args:
                if hasattr(arg, "op"):
                    stack.append(arg)
        result = tuple(found)
        self._leaf_cache[key] = result
        return result

    def assignments(self, state, needed=None):
        try:
            constraints = list(state.solver.constraints)
        except Exception:
            return None
        if not constraints:
            return None
        try:
            bounds = set(state.globals.get("_printable_bounds") or ())
        except Exception:
            bounds = set()
        constraint_leaves = []
        var_to_constraints = {}
        for index, constraint in enumerate(constraints):
            leaves = self.leaves(constraint)
            constraint_leaves.append(leaves)
            for var_key, _node in leaves:
                var_to_constraints.setdefault(var_key, []).append(index)
        seen = set()
        assignment = {}
        for index in range(len(constraints)):
            if index in seen:
                continue
            stack = [index]
            seen.add(index)
            component = []
            component_vars = {}
            while stack:
                current = stack.pop()
                component.append(current)
                for var_key, node in constraint_leaves[current]:
                    component_vars.setdefault(var_key, node)
                    for other in var_to_constraints.get(var_key, ()):
                        if other not in seen:
                            seen.add(other)
                            stack.append(other)
            if not component_vars:
                continue
            if needed is not None and not any(
                var_key in needed for var_key in component_vars
            ):
                continue
            cache_key = frozenset(id(constraints[i]) for i in component)
            cached = self._component_cache.get(cache_key)
            if cached is not None:
                assignment.update(cached)
                continue
            solver = _claripy.Solver()
            solver.add(
                [self._pruned_constraint(constraints[i], bounds) for i in component]
            )
            keys = list(component_vars)
            nodes = [component_vars[key] for key in keys]
            values = {}
            try:
                rows = solver.batch_eval(nodes, 1)
                row = rows[0] if rows else ()
                for key, value in zip(keys, row):
                    values[key] = int(value) if value is not None else None
            except Exception:
                for key, node in component_vars.items():
                    try:
                        values[key] = int(solver.eval(node, 1)[0])
                    except Exception:
                        values[key] = None
            self._component_cache[cache_key] = values
            assignment.update(values)
        return assignment

    def value(self, state, expr, assignment):
        if expr is None:
            return None
        value = concrete_int(expr)
        if value is not None:
            return value
        if isinstance(expr, int):
            return expr
        leaves = self.leaves(expr)
        if not leaves:
            return eval_int(state, expr)
        if len(leaves) == 1 and getattr(expr, "op", None) == "BVS":
            var_value = assignment.get(leaves[0][0])
            if var_value is not None:
                return var_value
            return eval_int(state, expr)
        replacements = []
        for var_key, node in leaves:
            var_value = assignment.get(var_key)
            if var_value is None:
                return eval_int(state, expr)
            replacements.append((node, var_value))
        try:
            resolved = expr
            for node, var_value in replacements:
                resolved = _claripy.replace(
                    resolved,
                    node,
                    _claripy.BVV(var_value, node.size()),
                )
            resolved = _claripy.simplify(resolved)
        except Exception:
            return eval_int(state, expr)
        value = concrete_int(resolved)
        if value is not None:
            return value
        return eval_int(state, expr)


def _event_groups(event):
    if event is None:
        return []
    if not isinstance(event, (list, tuple)) and not str(event).strip():
        return []
    groups = []
    for group in _split_groups(event, [], expand=False):
        names = []
        for name in group:
            text = str(name).strip()
            if text and text not in names:
                names.append(text)
        if names:
            groups.append(names)
    return groups


def _split_columns(event):
    columns = []
    for group in _event_groups(event):
        for name in group:
            if (
                name.startswith(f"{_SOURCE}-")
                and name not in _SOURCE_EVENT_NAMES
                and not any(wildcard in name for wildcard in _WILDCARDS)
            ):
                raise ValueError(
                    f"unknown source event {name!r}; expected one of "
                    f"{', '.join(_SOURCE_EVENTS)}"
                )
            if name and name not in columns:
                columns.append(name)
    return columns


def _source_event_names(columns):
    if columns is None:
        return []
    return [str(name) for name in columns if str(name) in _SOURCE_EVENT_NAMES]


def _fields_requested(columns):
    for name in columns or ():
        text = str(name)
        if text in FIELD_COLUMNS:
            return True
        if text in _WILDCARDS or not any(w in text for w in _WILDCARDS):
            continue
        if any(_match(text, field) for field in FIELD_COLUMNS):
            return True
    return False


def _add_field_columns(df, insns, rows):
    by_address = {}
    for insn, row in zip(insns or (), rows or ()):
        try:
            by_address[int(insn.address)] = row or (None, None, None)
        except (AttributeError, TypeError, ValueError):
            continue
    names = []
    offsets = []
    sizes = []
    try:
        addresses = [int(address) for address in df["address"].tolist()]
    except (KeyError, TypeError, ValueError):
        addresses = []
    for address in addresses:
        name, offset, size = by_address.get(address, (None, None, None))
        names.append(name)
        offsets.append(offset)
        sizes.append(size)
    df["field-name"] = pd.Series(names, index=df.index, dtype="object")
    df["field-offset"] = pd.Series(offsets, index=df.index, dtype="object")
    df["field-size"] = pd.Series(sizes, index=df.index, dtype="object")
    return df


def _source_event_backend(source_event):
    return _SOURCE_EVENTS[source_event]


def _analyze_mode(config):
    spec = _bench._merge_config(config) if config is not None else _cfg.analyze_config()
    raw = (spec or {}).get("mode") if isinstance(spec, dict) else None
    if raw is None:
        raw = _cfg.perfconfig_value("analyze", "mode")
    text = str(raw if raw is not None else "").strip().lower()
    if text not in _ANALYZE_MODES:
        raise ValueError(
            f"unknown analyze mode {raw!r}; expected {', '.join(_ANALYZE_MODES)}"
        )
    return text


def _uops_target(config):
    if config is None:
        config = _cfg.analyze_config()
    if not isinstance(config, dict):
        return None
    value = config.get("arch")
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    return str(value).strip() or None


def _record_regs(records, solution, addrs, harness):
    state = solution.get("state")
    inputs = {
        name: sym
        for name, sym in (solution.get("inputs") or {}).items()
        if name not in harness
    }
    if not inputs:
        return
    values = min_ints(state, list(inputs.values()))
    for (name, _sym), value in zip(inputs.items(), values):
        if value is None:
            continue
        column = f"{_DATA_PREFIX}{name}"
        for insn in addrs:
            records.setdefault(insn, {}).setdefault(column, set()).add(value)


def _record_memory(records, solution, addrs, image, _evaluator=None):
    state = solution.get("state")
    data_addrs = set(solution.get("data_addrs") or ())
    accesses = [
        entry for entry in (solution.get("accesses") or ()) if entry[1] in addrs
    ]
    if not accesses:
        return
    exprs = [expr for entry in accesses for expr in (entry[0], entry[3])]
    resolved = None
    if _evaluator is not None:
        needed = set()
        for expr in exprs:
            if expr is None:
                continue
            for var_key, _node in _evaluator.leaves(expr):
                needed.add(var_key)
        assignment = _evaluator.assignments(state, needed)
        if assignment is not None:
            resolved = [_evaluator.value(state, expr, assignment) for expr in exprs]
    if resolved is None:
        resolved = eval_ints(state, exprs)
    for i, (_addr_sym, insn, kind, _value_sym) in enumerate(accesses):
        addr, value = resolved[2 * i], resolved[2 * i + 1]
        if addr is None or addr not in data_addrs:
            continue
        if kind == "mem-stores":
            if value is None:
                continue
            image[addr] = value
        elif value is None:
            value = image.get(addr)
        if value is None:
            continue
        row = records.setdefault(insn, {})
        column = f"{_DATA_PREFIX}0x{addr:x}"
        row.setdefault(column, set()).add(value)


def _data_records(arch, solutions, executed, data=None):
    try:
        harness = set(arch._HARNESS_REGS or ())
    except Exception:
        harness = set()
    seed = _memory_image(data)
    records = {}
    evaluator = _ModelEvaluator()
    for solution, addrs in zip(solutions or (), executed or ()):
        if not addrs:
            continue
        _record_regs(records, solution, addrs, harness)
        _record_memory(records, solution, addrs, dict(seed), _evaluator=evaluator)
    return records


def _memory_image(data):
    out = {}
    for key, value in ((data or {}).get("mem") or {}).items():
        addr = _to_int_or(_bench._parse_addr_key(key)[0], None)
        value = _to_u64(_bench._first_scalar(value))
        if addr is not None and value is not None:
            out[addr] = value
    return out


def _data_columns(records, addresses):
    records = records or {}
    return {
        column: [
            _data_value(records.get(address, {}).get(column)) for address in addresses
        ]
        for column in sorted({c for row in records.values() for c in row})
    }


def _data_value(values):
    if not isinstance(values, (set, frozenset)):
        return values
    if not values:
        return None
    return sorted(values)


def _file_label(file):
    base = os.path.basename(str(file))
    sha = _content_hash8(file)
    return f"{base}@{sha}" if sha else base


def _branch_labels(arch, insns):
    labels = {}
    for insn in insns:
        for target in arch.branch_imm_targets(insn):
            labels.setdefault(int(target), arch.branch_label(target))
    return labels


def _instructions(arch, blob, base):
    decoder = arch.disassembler()
    try:
        decoder.detail = True
    except Exception:
        pass
    limit = base + len(blob)
    found = {}
    queue = deque([base])
    while queue:
        start = queue.popleft()
        for insn in decoder.disasm(blob[start - base :], start):
            if insn.address in found:
                break
            found[insn.address] = insn
            for target in arch.branch_imm_targets(insn):
                if base <= target < limit and target not in found:
                    queue.append(target)
    return [found[address] for address in sorted(found)]


def _block_addrs(arch, blob, base, start):
    offset = int(start) - base
    if offset < 0 or offset >= len(blob):
        return []
    try:
        full = list(arch.disassembler().disasm(bytes(blob), int(base)))
    except Exception:
        full = []
    if full:
        try:
            idx = next(
                i for i, insn in enumerate(full) if int(insn.address) == int(start)
            )
        except StopIteration:
            idx = None
        if idx is not None:
            targets = set()
            for insn in full:
                try:
                    targets.update(
                        int(target) for target in arch.branch_imm_targets(insn)
                    )
                except Exception:
                    continue
            lo = idx
            while lo > 0:
                try:
                    current = int(full[lo].address)
                except Exception:
                    break
                if current in targets:
                    break
                prev = full[lo - 1]
                try:
                    pm = str(prev.mnemonic or "").strip().lower()
                except Exception:
                    break
                if arch.is_branch_mnemonic(pm) or arch.is_return_mnemonic(pm):
                    break
                lo -= 1
            out = []
            for insn in full[lo:]:
                out.append(int(insn.address))
                try:
                    m = str(insn.mnemonic or "").strip().lower()
                except Exception:
                    break
                if arch.is_branch_mnemonic(m) or arch.is_return_mnemonic(m):
                    break
            return out
    out = []
    for insn in arch.disassembler().disasm(bytes(blob[offset:]), int(start)):
        out.append(int(insn.address))
        if arch.is_branch_mnemonic(insn.mnemonic) or arch.is_return_mnemonic(
            insn.mnemonic
        ):
            break
    return out


def _state_rip(state):
    try:
        return int(state.solver.eval(get_arch().get_ip(state)))
    except Exception:
        return None


def _executed_by_solution(project, solutions, start, end, ranges=None):
    out = []
    for solution in solutions or ():
        addrs = list(_executed_bbl_addrs([solution]))
        try:
            rip = _state_rip(solution["state"])
        except Exception:
            rip = None
        probe = set()
        if rip is not None:
            addrs.append(rip)
            probe.add(rip)
        if ranges:
            out.append(
                _block_insn_addrs(project, addrs, None, None, ranges, probe=probe)
            )
        else:
            out.append(_block_insn_addrs(project, addrs, start, end, probe=probe))
    return out


def _block_insn_addrs(project, addrs, start, end, ranges=None, probe=None):
    bounds = tuple(
        (int(item[1]), int(item[2])) if len(item) == 3 else (int(item[0]), int(item[1]))
        for item in (ranges or ())
    )
    probe = {int(item) for item in (probe or ())}
    out = set()

    def _keep(at):
        try:
            at = int(at)
        except (TypeError, ValueError):
            return None
        if bounds:
            if not any(lo <= at < hi for lo, hi in bounds):
                return None
        else:
            if start is not None and at < start:
                return None
            if end is not None and at >= end:
                return None
        return at

    def _blob_block(addr):
        lower = upper = None
        if bounds:
            for lo, hi in bounds:
                if lo <= addr < hi and (lower is None or lo > lower):
                    lower, upper = lo, hi
        elif start is not None:
            lower = int(start)
            upper = int(end) if end is not None else None
        if (
            lower is None
            or upper is None
            or upper <= lower
            or not (lower <= addr < upper)
        ):
            return None
        try:
            blob = project.loader.memory.load(int(lower), int(upper - lower))
            return _block_addrs(get_arch(project), blob, int(lower), addr)
        except Exception:
            return None

    for addr in addrs:
        addr = int(addr)
        if addr in probe or (start is not None and end is not None):
            block_addrs = _blob_block(addr)
            if block_addrs:
                for at in block_addrs:
                    kept = _keep(at)
                    if kept is not None:
                        out.add(kept)
                continue
        try:
            insns = get_arch().block_insns(project.factory.block(addr))
        except Exception:
            continue
        for insn in insns:
            kept = _keep(insn.address)
            if kept is not None:
                out.add(kept)
    return out


def _debug_exploration_solutions(target, solutions, debug, suffix=None):
    if not debug:
        return
    solutions = list(solutions or [])
    message = f"found {len(solutions)} solution(s)"
    if suffix:
        message += f" {suffix}"
    elif target is not None:
        message += f" for target {target}"
    _debug_log(message)
    _debug_json("solutions", _solution_summary(solutions))
    try:
        _debug_json("synthesised data", explored_data_dict(solutions))
    except Exception:
        pass


def _debug_explore_skipped(config, reason, debug):
    if not debug:
        return
    resolved = _cfg.explore_config(config)
    steps = resolved.get("steps", 0)
    states = resolved.get("states", 0)
    branches = resolved.get("branches", 0)
    time_budget = _fmt_explore_value("time_budget", resolved.get("time_budget"))
    _debug_log(
        f"explore skipped ({reason}) states 0/{states} "
        f"found 0 error 0 errored 0 pruned 0 active 0 deadended 0 "
        f"branches 0/{branches} steps 0/{steps} "
        f"time_budget {time_budget} exhausted none"
    )


def _prepare_asm_explore_data(arch, code, data=None, config=None, debug=False):
    base = _bench._merge_data(None, data)
    if _bench._code_may_touch_memory(arch, code) or _bench._has_full_arg_reg(
        base, arch
    ):
        base = _bench._apply_heap_data(base, config, debug)
    return base


def _asm_instructions(
    asm,
    setup=None,
    records=None,
    data=None,
    teardown=None,
    config=None,
    mode="explore",
    debug=False,
):
    begin_stage("trace" if mode in ("trace", "explore") else "disassemble")
    arch = get_arch()
    code = arch.normalize_asm(f"{asm};")
    base = arch._SETUP_BASE
    setup_text = (
        "\n".join(str(x) for x in setup) if isinstance(setup, (list, tuple)) else setup
    )
    teardown_text = (
        "\n".join(str(x) for x in teardown)
        if isinstance(teardown, (list, tuple))
        else teardown
    )
    setup_asm = arch.normalize_asm(f"{setup_text};") if setup_text else None
    full = f"{setup_asm}\n{code}" if setup_asm else code
    try:
        blob = arch.assemble(full, base)
        setup_len = len(arch.assemble(setup_asm, base)) if setup_asm else 0
    except Exception as ex:
        raise ValueError(f"cannot assemble {asm!r}: {ex}") from ex
    if not blob:
        raise ValueError(f"cannot assemble {asm!r}: no instructions")
    code_base = base + setup_len
    insns = _instructions(arch, blob[setup_len:], code_base)
    features = arch.asm_features(blob[setup_len:], code_base)
    skip = mode in ("disassemble", "trace")
    if mode == "auto":
        skip = (
            not setup_asm
            and not teardown_text
            and not any(
                features.get(key) for key in ("calls", "branches", "memory", "fault")
            )
        )
    end_stage()
    if mode in ("auto", "explore"):
        data = _prepare_asm_explore_data(arch, code, data, config=config, debug=debug)
    if skip:
        _debug_explore_skipped(config, f"mode={mode}", debug)
        if mode == "auto" and records is not None:
            records.update(_explicit_data_records(arch, insns, data))
        return code, insns
    begin_stage("explore")
    _, data_records = _explored_asm_addrs(
        arch,
        code,
        blob,
        base,
        setup_asm,
        data,
        teardown_text,
        config=config,
        debug=debug,
    )
    end_stage()
    if records is not None:
        records.update(data_records)
    return code, insns


def _warn_records(target, ex):
    print(
        f"cannot explore {str(target)[:120]!r}: {ex}; showing instructions "
        "without explored state",
        file=sys.stderr,
    )


def _explored_asm_addrs(
    arch,
    code,
    blob,
    base,
    setup,
    data=None,
    teardown=None,
    config=None,
    debug=False,
):
    meta = {}
    try:
        stack_size, stack_align = (
            _bench._stack_size(config),
            _bench._stack_align(config),
        )
        solutions = _explore_asm(
            code,
            setup_asm=setup,
            data=data,
            arch=arch,
            stack_size=stack_size,
            stack_align=stack_align,
            stack_mode="random",
            stack_seed=_bench._config_seed_int(config),
            teardown_asm=teardown,
            errors=True,
            config=config,
            debug=debug,
            meta=meta,
        )
    except Exception as ex:
        _warn_records(code, ex)
        return set(), {}
    if meta.get("complete") is False:
        hint = meta.get("hint") or _explore_budget_hint(
            meta.get("exhausted") or (),
            meta.get("budget") if isinstance(meta.get("budget"), dict) else {},
        )
        print(
            f"cannot fully explore {str(code)[:120]!r}: exploration was "
            f"incomplete; {hint}; showing partial explored state",
            file=sys.stderr,
        )
    _debug_exploration_solutions(None, solutions, debug, suffix="(asm)")
    executed = []
    keep = set()
    for solution in solutions or ():
        addrs = list(_executed_bbl_addrs([solution]))
        rip = _state_rip(solution["state"])
        if rip is not None:
            addrs.append(rip)
        found = set()
        for addr in addrs:
            found.update(_block_addrs(arch, blob, base, addr))
        executed.append(found)
        keep |= found
    return keep, _data_records(arch, solutions, executed, data)


def _field_values(project, path, insns):
    try:
        obj = project.loader.main_object
        bias = int(getattr(obj, "mapped_base", 0) or 0) - int(
            getattr(obj, "linked_base", 0) or 0
        )
    except Exception:
        bias = 0
    try:
        return _field_rows(path, insns, bias)
    except Exception:
        return None


def _binary_instructions(
    file,
    target,
    config,
    setup,
    records=None,
    data=None,
    teardown=None,
    mode="explore",
    fields=False,
    sources=(),
    debug=False,
):
    begin_stage("trace" if mode in ("trace", "explore") else "disassemble")
    source_events = [str(event) for event in sources or ()]
    spec = _bench._merge_config(config)
    if debug:
        _debug_json("analysis config", spec)
    path = resolve_exec(file)
    if not os.path.exists(path):
        raise ValueError(f"file {path!r} does not exist")
    backends = {_source_event_backend(event)[0] for event in source_events}
    want_debug = "debug" in backends or (
        "auto" in backends and _has_embedded_debug_info(path)
    )
    project = _angr.Project(
        path,
        auto_load_libs=_bench._resolve_lib(spec),
        load_debug_info=bool(want_debug),
    )
    pattern = _bench._normalize_target(target)
    if not pattern:
        raise ValueError(
            "a symbol or region is required, e.g. `perf analyze a.out:fizz_buzz`"
        )
    funcs, prototypes = functions(project)
    matched = list(resolve_targets(project, pattern, funcs))
    if not matched:
        raise _unresolved(project, file, pattern)
    if len(matched) > 1:
        raise _unresolved(project, file, pattern, ambiguous=True)
    label, start, end = matched[0]
    start, end = int(start), int(end)
    if end <= start:
        raise ValueError(f"empty region {label!r}: end <= start")
    call_target = _bench._target_call_target(
        spec, path, label, start, end, funcs, pattern
    )
    try:
        if any(str(name) == str(label) for name, _value, _size in _ifunc_symbols(path)):
            resolved = _ifunc_impl_cached(
                project,
                _bench._project_cache_id(path, spec),
                label,
                start,
                end,
                funcs,
                {"reg": {}, "mem": {}},
                _func_prototype(prototypes.get(label)),
                _bench._stack_size(spec) or _cfg.default_stack_size(),
                _bench._stack_align(spec),
                "zero",
                _bench._config_seed_int(spec),
                config=spec,
            )
            if resolved is not None:
                start, end = resolved
    except Exception:  # pragma: no cover
        pass
    try:
        project.loader.memory.load(start, end - start)
    except Exception as ex:
        raise ValueError(f"cannot read {label!r} at 0x{start:x}: {ex}") from ex
    arch = get_arch(project)
    features = arch.range_features(project, start, end)
    if mode == "disassemble":
        ranges = [(label, start, end)]
        insns = _range_instructions(project, arch, ranges)
    else:
        ranges = _traced_ranges(project, label, start, end, funcs)
        insns = _traced_instructions(project, arch, ranges)
    skip = mode in ("disassemble", "trace")
    if mode == "auto":
        skip = (
            not setup
            and not teardown
            and not any(
                features.get(key) for key in ("calls", "branches", "memory", "fault")
            )
        )
    end_stage()
    if mode in ("auto", "explore"):
        data, _, _ = _bench._prepare_explore_data(
            project,
            path,
            label,
            start,
            end,
            arch,
            spec,
            data,
            features=features,
            call_target=call_target,
            debug=debug,
        )
    if skip:
        _debug_explore_skipped(config, f"mode={mode}", debug)
        if mode == "auto" and records is not None:
            records.update(_explicit_data_records(arch, insns, data))
    else:
        begin_stage("explore")
        _, data_records = _explored_binary_addrs(
            project,
            path,
            arch,
            spec,
            label,
            start,
            end,
            funcs,
            prototypes,
            setup,
            data,
            teardown,
            ranges=ranges,
            debug=debug,
        )
        end_stage()
        if records is not None:
            records.update(data_records)
    debug_map = {}
    if want_debug:
        begin_stage("debug")
        debug_map = _debug_entries(project)
        end_stage()
    if fields:
        begin_stage("fields")
        debug_map[_FIELDS_KEY] = _field_values(project, path, insns)
        end_stage()
    addresses = {int(insn.address) for insn in insns}
    debug_available = (
        _debug_sources_available(debug_map, addresses) if "auto" in backends else False
    )
    pending = [
        event
        for event in source_events
        if _source_event_backend(event)[0] == "decompile"
        or (_source_event_backend(event)[0] == "auto" and not debug_available)
    ]
    if pending:
        begin_stage("decompile")
        decompiles = {}
        for event in pending:
            backend, language = _source_event_backend(event)
            try:
                decompiles[event] = _decompile_info(
                    project,
                    label,
                    start,
                    insns,
                    language=language or _auto_source_language(project),
                )
            except Exception as ex:
                if backend != "auto":
                    raise ValueError(f"cannot decompile {label!r}: {ex}") from ex
        if decompiles:
            debug_map[_DECOMPILES_KEY] = decompiles
        end_stage()
    return (
        label,
        _file_label(file),
        insns,
        debug_map,
    )


def _explored_binary_addrs(
    project,
    path,
    arch,
    spec,
    label,
    start,
    end,
    funcs,
    prototypes,
    setup,
    data=None,
    teardown=None,
    ranges=None,
    debug=False,
):
    keep_ranges = ranges or _followed_ranges(project, label, start, end, funcs)
    prototype = _func_prototype(prototypes.get(label), data)
    setup_asm = _setup_asm_for(project, project.loader.main_object, arch, setup)
    teardown_asm = _setup_asm_for(project, project.loader.main_object, arch, teardown)
    cache_id = _bench._project_cache_id(path, spec)
    stack_size = _bench._stack_size(spec)
    stack_align = _bench._stack_align(spec)
    stack_seed = _bench._config_seed_int(spec)

    def _run(setup_asm_value):
        return _explore_target_cached(
            project,
            cache_id,
            label,
            start,
            end,
            setup_asm_value,
            funcs,
            data,
            prototype,
            stack_size,
            stack_align,
            "random",
            stack_seed,
            config=spec,
            debug=debug,
            teardown_asm=teardown_asm,
            errors=True,
        )

    try:
        solutions = _run(setup_asm)
    except Exception:
        if isinstance(setup, (list, tuple)):
            fallback_setup = "\n".join(str(item) for item in setup if str(item).strip())
            fallback_setup = fallback_setup or None
        else:
            fallback_setup = setup
        try:
            solutions = _run(fallback_setup)
        except Exception as ex:
            _warn_records(label, ex)
            return set(), {}
    _debug_exploration_solutions(label, solutions, debug)
    executed = _executed_by_solution(project, solutions, start, end, ranges=keep_ranges)
    keep = set()
    for addrs in executed:
        keep |= addrs
    return keep, _data_records(arch, solutions, executed, data)


def _explicit_data_records(arch, insns, data):
    regs = (data or {}).get("reg") or {}
    try:
        harness = set(arch._HARNESS_REGS or ())
    except Exception:
        harness = set()
    columns = {}
    for name, value in regs.items():
        try:
            canon = arch.canonical_data_reg(name)
        except Exception:
            canon = str(name).strip().lower()
        if canon in harness:
            continue
        try:
            values = {
                int(item) & 0xFFFFFFFFFFFFFFFF
                for item in (value if isinstance(value, (list, tuple)) else [value])
            }
        except (TypeError, ValueError):
            continue
        columns[f"{_DATA_PREFIX}{canon}"] = values
    if not columns:
        return {}
    return {
        int(insn.address): {name: set(values) for name, values in columns.items()}
        for insn in insns
    }


def _traced_ranges(project, label, start, end, funcs):
    ranges = _followed_ranges(project, label, start, end, funcs)
    seen = {(int(first), int(last)) for _name, first, last in ranges}
    starts = {}
    for name, bounds in (funcs or {}).items():
        try:
            first, last = int(bounds[0]), int(bounds[1])
        except (TypeError, ValueError, IndexError):
            continue
        starts.setdefault(first, (name, first, last))
    arch = get_arch(project)
    pending = list(ranges)
    while pending:
        _name, first, last = pending.pop()
        targets = list(arch.range_call_targets(project, first, last))
        targets.extend(arch.range_jump_targets(project, first, last))
        targets.extend(_tail_jump_targets(project, first, last))
        for target in targets:
            item = starts.get(int(target))
            if item is None:
                continue
            bounds = (item[1], item[2])
            if bounds in seen:
                continue
            seen.add(bounds)
            ranges.append(item)
            pending.append(item)
    return ranges


def _traced_instructions(project, arch, ranges):
    table = {}
    for _name, first, last in ranges:
        try:
            blob = project.loader.memory.load(
                int(first), max(1, int(last) - int(first))
            )
        except Exception:
            continue
        for insn in arch.disassembler().disasm(bytes(blob), int(first)):
            table[int(insn.address)] = insn
    if not table:
        return []
    queue = deque([int(ranges[0][1])]) if ranges else deque()
    seen = set()
    out = []
    while queue:
        address = queue.popleft()
        while address in table and address not in seen:
            insn = table[address]
            seen.add(address)
            out.append(insn)
            mnemonic = str(insn.mnemonic).lower()
            targets = [
                int(target)
                for target in arch.branch_imm_targets(insn)
                if int(target) in table and int(target) not in seen
            ]
            if arch.is_call(insn):
                queue.extend(targets)
                address += int(insn.size)
                continue
            if arch.is_jump(insn):
                queue.extend(targets)
                if arch.is_unconditional_jump(mnemonic):
                    break
                address += int(insn.size)
                continue
            if arch.is_return_mnemonic(mnemonic):
                break
            address += int(insn.size)
    return out


def _followed_ranges(project, label, start, end, funcs):
    ranges = [(label, start, end)]
    seen = {(int(start), int(end))}
    starts = {}
    for name, (first, last) in (funcs or {}).items():
        first, last = int(first), int(last)
        starts.setdefault(first, (name, first, last))
    pending = list(ranges)
    while pending:
        _name, first, last = pending.pop()
        for target in _tail_jump_targets(project, first, last):
            item = starts.get(int(target))
            if item is None:
                continue
            bounds = (item[1], item[2])
            if bounds in seen:
                continue
            seen.add(bounds)
            ranges.append(item)
            pending.append(item)
    return ranges


def _range_instructions(project, arch, ranges):
    insns = []
    seen = set()
    for _name, first, last in ranges:
        try:
            blob = project.loader.memory.load(int(first), int(last) - int(first))
        except Exception:
            continue
        for insn in _instructions(arch, blob, int(first)):
            address = int(insn.address)
            if address in seen:
                continue
            seen.add(address)
            insns.append(insn)
    return insns


def _instruction_frame(insns, records=None, target=None):
    labels = _branch_labels(get_arch(), insns)
    costs = _arch_costs(insns, target=target)
    intel_texts = [_render_insn(insn, labels) for insn in insns]
    att_texts = _render_att_lines(insns, labels)
    df = pd.DataFrame(
        [
            {
                "address": int(insn.address),
                "encoding": " ".join(f"{byte:02x}" for byte in bytes(insn.bytes)),
                "size": int(insn.size),
                "latency": latency,
                "throughput": throughput,
                "uops": uops,
                "ports": ports,
                _DEFAULT_ARCH._ASM_INTEL_COLUMN: intel,
                _DEFAULT_ARCH._ASM_ATT_COLUMN: att,
            }
            for insn, (
                latency,
                throughput,
                uops,
                ports,
            ), intel, att in zip(insns, costs, intel_texts, att_texts)
        ],
        columns=[*_INSN_COLUMNS, *_DEFAULT_ARCH.COLUMNS, *_TEXT_COLUMNS],
    )
    data = _data_columns(records, df["address"].tolist())
    if data:
        df = pd.concat([df, pd.DataFrame(data, index=df.index)], axis=1)
    return df


def _decompile_function(cfg, label, start):
    funcs = getattr(getattr(cfg, "kb", None), "functions", None)
    if funcs is None:
        return None
    try:
        func = funcs.get_by_addr(int(start))
    except Exception:
        func = None
    if func is not None:
        return func
    for name in (label, str(label or "").split("(", maxsplit=1)[0].strip()):
        if not name:
            continue
        try:
            func = funcs.get(name)
        except Exception:
            func = None
        if func is not None:
            return func
    try:
        return funcs.floor_func(int(start))
    except Exception:
        return None


def _auto_source_language(project):
    try:
        if getattr(project, "is_go_binary", False):
            return "go"
        if getattr(project, "is_rust_binary", False):
            return "rust"
    except Exception:
        pass
    return "c"


def _decompile_info(project, label, start, insns, language="c"):
    stop = int(start) + 0x1000
    ends = []
    for insn in insns or ():
        try:
            ends.append(int(getattr(insn, "address")) + int(getattr(insn, "size") or 1))
        except (AttributeError, TypeError, ValueError):
            continue
    if ends:
        stop = max(ends)
    stop = max(int(start) + 1, stop)
    cfg = project.analyses.CFGFast(
        regions=[(int(start), stop)],
        start_at_entry=False,
        symbols=False,
        data_references=False,
        resolve_indirect_jumps=False,
        normalize=True,
    )
    func = _decompile_function(cfg, label, start)
    if func is None:
        raise ValueError(f"no function found at 0x{int(start):x}")
    flavor = _SOURCE_FLAVORS.get(language, "pseudocode")
    name = getattr(func, "name", None)
    try:
        if str(name).startswith("_Z"):
            rust = getattr(func, "is_rust_function", lambda: False)()
            short = getattr(func, "short_name", None)
            if not rust and short and not str(short).startswith("<"):
                func.name = short
        with _fast_region_identification():
            dec = project.analyses.Decompiler(
                func,
                cfg=cfg,
                flavor=flavor,
                preset=_DECOMPILER_PRESET,
            )
    finally:
        if name is not None:
            func.name = name
    codegen = getattr(dec, "codegen", None)
    text = str(getattr(codegen, "text", "") or "").rstrip()
    if not text.strip():
        raise ValueError("decompiler produced no code")
    lines = text.splitlines()
    line_starts = [0]
    for index, char in enumerate(text):
        if char == "\n":
            line_starts.append(index + 1)

    def _line_at(pos):
        try:
            pos = int(pos)
        except (TypeError, ValueError):
            return None
        if pos < 0:
            return None
        pos = min(pos, max(0, len(text) - 1))
        return bisect.bisect_right(line_starts, pos)

    table = getattr(codegen, "map_addr_to_pos", None)
    mapping = {}
    try:
        items = list(table.items())
    except Exception:
        items = []
    for item in items:
        try:
            addr, element = item
            pos = getattr(element, "posmap_pos", element)
        except Exception:
            continue
        line = _line_at(pos)
        if line is None:
            continue
        try:
            mapping[int(addr)] = line
        except (TypeError, ValueError):
            continue
    source = f"<decompiled {label}>"
    by_addr = {}
    for insn in insns or ():
        try:
            addr = int(insn.address)
        except (TypeError, ValueError):
            continue
        line = mapping.get(addr)
        if line is None and table is not None:
            try:
                line = _line_at(table.get_nearest_pos(addr))
            except Exception:
                line = None
        if line is None or not 0 < line <= len(lines):
            continue
        by_addr[addr] = (source, line, lines[line - 1].rstrip())
    return {
        "text": text,
        "source": source,
        "language": language,
        "flavor": flavor,
        "by_addr": by_addr,
    }


def _decompile_rows(addresses, info):
    by_addr = (info or {}).get("by_addr") or {}
    out = []
    for addr in addresses or ():
        try:
            out.append(by_addr.get(int(addr)))
        except (TypeError, ValueError):
            out.append(None)
    return out


def _source_values(rows, count):
    out = []
    seen = set()
    for entry in rows or ():
        if not entry:
            out.append(None)
            continue
        try:
            source, number, code = entry
        except (TypeError, ValueError):
            out.append(None)
            continue
        try:
            key = (source, int(number))
        except (TypeError, ValueError):
            key = (source, number)
        if key in seen:
            out.append(None)
            continue
        seen.add(key)
        text = "" if code is None else str(code).rstrip()
        if not text:
            try:
                text = f"{source}:{int(number)}"
            except (TypeError, ValueError):
                text = str(source)
        out.append(text)
    out.extend([None] * max(0, int(count) - len(out)))
    return out[: int(count)]


def _target_lowmap(addresses):
    out = {}
    for value in addresses or ():
        try:
            at = int(value)
        except (TypeError, ValueError):
            continue
        out.setdefault(at & _PAGE_MASK, []).append(at)
    return out


def _infer_biases(ips, addresses):
    lowmap = _target_lowmap(addresses)
    if not lowmap or not ips:
        return []
    counts = Counter()
    for value in ips:
        try:
            ip = int(value, 0) if isinstance(value, str) else int(value)
        except (TypeError, ValueError):
            continue
        for at in lowmap.get(ip & _PAGE_MASK, ()):
            counts[ip - at] += 1
    if not counts:
        return []
    top = max(counts.values())
    threshold = max(1, int(top * 0.05))
    biases = [(bias, n) for bias, n in counts.items() if n >= threshold]
    biases.sort(key=lambda item: item[1], reverse=True)
    return biases[:32]


def _translate_frame_ips(frame, addresses):
    column = next((c for c in _ADDRESS_COLUMNS if c in frame.columns), None)
    if column is None or column != "ip":
        return frame
    try:
        targets = [int(a) for a in (addresses or ())]
    except (TypeError, ValueError):
        return frame
    if not targets:
        return frame
    raw = [_to_int_or(v, None) for v in frame[column].tolist()]
    lowmap = _target_lowmap(targets)
    keep_dsos = None
    if "dso" in frame.columns:
        dsos = [d if isinstance(d, str) and d else "" for d in frame["dso"].tolist()]
        dso_hits = Counter()
        for value, dso in zip(raw, dsos):
            if value is None:
                continue
            if lowmap.get(int(value) & _PAGE_MASK, ()):
                dso_hits[dso] += 1
        if dso_hits:
            top = max(dso_hits.values())
            keep_dsos = {d for d, n in dso_hits.items() if n >= top}
    else:
        dsos = ["" for _ in raw]
    ips = [
        v
        for v, d in zip(raw, dsos)
        if v is not None and (keep_dsos is None or d in keep_dsos)
    ]
    biases = _infer_biases(ips, targets)
    if not biases:
        return frame
    by_count = dict(biases)
    translated = []
    skipped = 0
    for value, dso in zip(raw, dsos):
        if value is None:
            translated.append(None)
            continue
        if keep_dsos is not None and dso not in keep_dsos:
            translated.append(None)
            skipped += 1
            continue
        candidates = lowmap.get(int(value) & _PAGE_MASK, ())
        best, best_n = None, -1
        for at in candidates:
            n = by_count.get(int(value) - at)
            if n is not None and n > best_n:
                best, best_n = at, n
        if best is not None:
            translated.append(best)
        else:
            translated.append(None)
            skipped += 1
    if skipped:
        print(
            f"cannot map {skipped} sample(s) onto the target; "
            "they are left out of the joined counters",
            file=sys.stderr,
        )
    out = frame.copy()
    out[column] = translated
    return out


def _per_ip_frame(frame):
    try:
        columns = set(frame.columns)
    except Exception:
        return False
    if "mode" in columns:
        try:
            if any(str(value) == "record" for value in frame["mode"].tolist()):
                return False
        except Exception:
            pass
    if {"new_address", "moved"} & columns:
        return False
    if "ip" in columns:
        return True
    if not set(_ADDRESS_COLUMNS) & columns:
        return False
    if {"event", "period"} <= columns:
        return True
    if {"iteration", "name"} <= columns:
        return False
    return True


def _per_ip_table(frame, addresses=None):
    if frame is None or getattr(frame, "empty", False):
        return None
    if not _per_ip_frame(frame):
        return None
    if addresses is not None:
        try:
            frame = _translate_frame_ips(frame, addresses)
        except Exception:
            pass
    column = next((c for c in _ADDRESS_COLUMNS if c in frame.columns), None)
    if column is None:
        return None
    df = frame.copy()
    df[column] = [_to_int_or(v, None) for v in df[column].tolist()]
    df = df[df[column].notna()]
    if df.empty:
        return None
    if all(c in df.columns for c in _RECORD_COLUMNS):
        table = df.pivot_table(
            index=column,
            columns="event",
            values="period",
            aggfunc=lambda values: values.sum(min_count=1),
        )
        table.columns.name = None
        return table
    keep = [
        c
        for c in df.columns
        if c != column
        and not str(c).startswith(_SKIP_COLUMNS)
        and _is_metric_series(df[c])
    ]
    return df.groupby(column)[keep].sum(min_count=1) if keep else None


def _identities(frame, file_label, name):
    fallback = {"file": file_label, "name": name}
    if _per_ip_frame(frame) and any(c in frame.columns for c in _ADDRESS_COLUMNS):
        return [fallback]
    keys = [c for c in _IDENTITY if c in frame.columns]
    if not keys:
        return [fallback]
    out = []
    for values in frame[keys].drop_duplicates().to_dict(orient="records"):
        identity = dict(fallback)
        for key, value in values.items():
            if not pd.isna(value):
                identity[key] = value
        out.append(identity)
    return out


def _args_frames(args):
    frames = args if isinstance(args, (list, tuple)) else [args]
    out = []
    for f in frames:
        if f is None:
            continue
        if not isinstance(f, pd.DataFrame):
            raise ValueError(
                f"args must be a DataFrame, got {type(f).__name__!r}; "
                "pass perf.profile/benchmark output"
            )
        if getattr(f, "empty", False):
            continue
        out.append(f)
    return out


def _identity_matches(identity, name):
    want = str(name or "")
    got = str(identity.get("name", "") or "")
    if not want or not got:
        return False
    if got == want:
        return True
    head, sep, tail = got.rpartition("-")
    if sep and len(tail) == 8:
        try:
            int(tail, 16)
        except ValueError:
            return False
        return head == want
    return False


def _args_identity(args, file_label, name):
    fallback = {"file": file_label, "name": name}
    for frame in _args_frames(args):
        if _per_ip_frame(frame):
            continue
        if not any(c in frame.columns for c in _IDENTITY):
            continue
        identities = _identities(frame, file_label, name)
        if not identities:
            continue
        for identity in identities:
            if _identity_matches(identity, name):
                return identity
        return identities[0]
    return fallback


def _args_table(args, addresses=None):
    tables = [
        t
        for t in (_per_ip_table(f, addresses) for f in _args_frames(args))
        if t is not None
    ]
    if not tables:
        return None
    if len(tables) == 1:
        return tables[0]
    return pd.concat(tables).groupby(level=0).sum(min_count=1)


def _merge_args(df, args, file_label, name):
    identity = _args_identity(args, file_label, name)
    for key in _IDENTITY:
        df[key] = identity.get(key)
    try:
        addresses = df["address"].tolist()
    except (KeyError, TypeError, ValueError):
        addresses = []
    table = _args_table(args, addresses)
    if table is not None:
        index = pd.Index(df["address"].tolist())
        skipped = [c for c in table.columns if c in df.columns]
        if skipped:
            print(
                f"measured column(s) {', '.join(skipped)} already present; "
                "keeping the analyzed values",
                file=sys.stderr,
            )
        added = {}
        for column in table.columns:
            if column in df.columns:
                continue
            added[column] = table[column].reindex(index).to_numpy()
        if added:
            df = pd.concat([df, pd.DataFrame(added, index=df.index)], axis=1)
    return df


def _select(df, columns, strict=True):
    wanted = _expand(df, columns)
    matched = [c for c in wanted if c in df.columns]
    missing = [c for c in wanted if c not in df.columns]
    wild_missing = [c for c in missing if any(w in c for w in _WILDCARDS)]
    concrete = [c for c in missing if c not in wild_missing]
    if concrete:
        _derive(df, concrete, strict=strict)
        matched = [c for c in wanted if c in df.columns]
        missing = [c for c in wanted if c not in df.columns]
        wild_missing = [c for c in missing if any(w in c for w in _WILDCARDS)]
    if wild_missing and strict and not matched:
        available = ", ".join(str(c) for c in df.columns)
        raise ValueError(
            f"unknown columns: {', '.join(wild_missing)}; available: {available}"
        )
    missing = [c for c in missing if c not in wild_missing]
    if missing:
        _derive(df, missing, strict=strict)
        missing = [c for c in wanted if c not in df.columns]
    if missing and strict:
        available = ", ".join(str(c) for c in df.columns)
        raise ValueError(
            f"unknown columns: {', '.join(missing)}; available: {available}"
        )
    wanted = [c for c in wanted if c in df.columns]
    return df[wanted]


def _expand(df, columns):
    out = []
    seen = set()
    for column in columns:
        text = _bracket_to_dot(column)
        if any(wildcard in text for wildcard in _WILDCARDS):
            matched = False
            for found in df.columns:
                if found not in seen and _match(text, str(found)):
                    seen.add(found)
                    out.append(found)
                    matched = True
            if not matched and text not in seen:
                try:
                    seen.add(text)
                except TypeError:
                    pass
                out.append(text)
            continue
        if text not in seen:
            try:
                seen.add(text)
            except TypeError:
                pass
            out.append(text)
    return out


def _bracket_to_dot(column):
    text = str(column)
    if text.startswith("data[") and text.endswith("]"):
        return f"{_DATA_PREFIX}{text[len('data[') : -1]}"
    return text


def _derive(df, names, strict=False):
    for name in names:
        try:
            df[name] = df.eval(quote_columns(df, name), engine="python")
        except Exception as ex:
            if strict and any(op in str(name) for op in ("+", "-", "*", "/", "%", "(")):
                raise ValueError(f"invalid expression {name!r}: {ex}") from ex
            continue
    return df


def _teardown_end(teardown_asm, offset=0x10000):
    arch = get_arch()
    base = arch._SETUP_BASE + offset
    encoding = arch.assemble(arch.normalize_asm(f"{teardown_asm};"), base)
    if not encoding:
        return None, 0
    return base, len(encoding)


def _explore_teardown(proj, states, sym_regs, teardown_asm, keep, pins=()):
    arch = get_arch()
    base, size = _teardown_end(teardown_asm)
    if not size:
        return []
    out = []
    for state in states or ():
        try:
            found = state.copy()
        except Exception:
            continue
        try:
            td = arch.assemble(arch.normalize_asm(f"{teardown_asm};"), base)
            try:
                last = list(arch.disassembler().disasm(td, base))[-1]
                has_ret = arch.is_return_mnemonic(last.mnemonic)
            except Exception:
                has_ret = False
            if not has_ret:
                td += arch.return_stub_bytes()
            size = len(td)
            found.memory.map_region(base, size + 256, 7, init_zero=True)
            found.memory.store(base, td)
            try:
                found.memory.store(
                    arch.stack_pointer(found),
                    _claripy.BVV(base + size, 64),
                    size=8,
                    endness=found.arch.memory_endness,
                )
            except Exception:
                pass
            arch.set_ip(found, base)
            simgr = proj.factory.simgr(found)
            with _fast_satisfiability():
                simgr.explore(find=[base + size])
        except Exception:
            continue
        out.extend(
            _solution_records(
                simgr.found + simgr.active + simgr.deadended, sym_regs, keep, pins
            )
        )
    return out


def _reached(simgr, errors=False):
    states = simgr.found + simgr.active + simgr.deadended
    if not errors:
        return states
    return states + [
        getattr(error, "state", error)
        for error in simgr.errored
        if error is not None and not _unmapped_fault(error)
    ]


def _unmapped_fault(error):
    text = str(getattr(error, "error", error) or "").lower()
    return "unmapped" in text or "non-readable" in text or "non-writable" in text


def _resolve_timeout(config=None, timeout=None):
    if timeout is not None:
        try:
            if isinstance(timeout, bool):
                raise TypeError
            value = float(timeout)
            if not math.isnan(value) and value >= 0:
                return value
        except (TypeError, ValueError):
            pass
    return float(_cfg.explore_time_budget_value(config))


def _explore_deadline(timeout=None, deadline=None):
    if deadline is not None:
        return float(deadline)
    if timeout is not None and timeout > 0:
        return time.monotonic() + float(timeout)
    return None


def _state_branch_depth(states):
    depth = 0
    for state in states or ():
        try:
            value = _state_branch_count(state)
        except (AttributeError, TypeError, ValueError):
            continue
        depth = max(depth, value)
    return depth


def _explore_status(simgr):
    stashes = getattr(simgr, "stashes", None)
    counts = {}
    if isinstance(stashes, dict):
        for name, items in stashes.items():
            try:
                counts[str(name)] = len(items or ())
            except Exception:
                counts[str(name)] = 0
    for name in ("active", "found", "deadended", "pruned", "unsat", "unconstrained"):
        if name not in counts:
            try:
                counts[name] = len(getattr(simgr, name, None) or ())
            except Exception:
                counts[name] = 0
    try:
        errored = len(getattr(simgr, "errored", None) or ())
    except Exception:
        errored = 0
    counts["errored"] = errored
    return counts


def _debug_explore(
    simgr,
    *,
    steps_used,
    total_steps,
    max_states,
    max_branches,
    timeout,
    exhausted=(),
):
    counts = _explore_status(simgr)
    states = counts.get("found", 0) + counts.get("active", 0)
    live_states = []
    for name in ("found", "active", "deadended", "pruned", "unsat", "unconstrained"):
        try:
            live_states.extend(list(getattr(simgr, name, None) or ()))
        except Exception:
            continue
    branches = _state_branch_depth(live_states)
    _debug_log(
        f"explore states {states}/{max_states} "
        f"found {counts.get('found', 0)} "
        f"error {counts.get('errored', 0)} "
        f"errors {counts.get('errored', 0)} "
        f"errored {counts.get('errored', 0)} "
        f"pruned {counts.get('pruned', 0)} "
        f"active {counts.get('active', 0)} "
        f"deadended {counts.get('deadended', 0)} "
        f"unsat {counts.get('unsat', 0)} "
        f"unconstrained {counts.get('unconstrained', 0)} "
        f"branches {branches}/{max_branches} "
        f"steps {steps_used}/{total_steps} "
        f"time_budget {_fmt_explore_value('time_budget', timeout)} "
        f"exhausted {','.join(sorted(exhausted)) or 'none'}"
    )
    extras = {
        name: count
        for name, count in sorted(counts.items())
        if name
        not in {
            "active",
            "deadended",
            "errored",
            "found",
            "pruned",
            "unsat",
            "unconstrained",
        }
    }
    if extras:
        _debug_log(
            "explore stashes "
            + " ".join(f"{name} {count}" for name, count in extras.items())
        )


def _explore_states(
    proj,
    state,
    find,
    world=(),
    timeout=None,
    config=None,
    steps=None,
    states=None,
    branches=None,
    deadline=None,
    debug=False,
):
    with _fast_satisfiability():
        return _explore_states_impl(
            proj,
            state,
            find,
            world=world,
            timeout=timeout,
            config=config,
            steps=steps,
            states=states,
            branches=branches,
            deadline=deadline,
            debug=debug,
        )


def _explore_states_impl(
    proj,
    state,
    find,
    world=(),
    timeout=None,
    config=None,
    steps=None,
    states=None,
    branches=None,
    deadline=None,
    debug=False,
):
    simgr = proj.factory.simgr(state)
    wanted = {int(addr) for addr in find or ()}
    ranges = tuple(world or ())
    simgr.stashes.setdefault("found", [])
    simgr.stashes.setdefault("pruned", [])
    try:
        budget = (
            float(timeout)
            if timeout is not None
            else _cfg.explore_time_budget_value(config)
        )
    except (TypeError, ValueError):
        budget = _cfg.explore_time_budget_value(config)
    try:
        total_steps = int(steps) if steps is not None else _cfg.explore_steps(config)
    except (TypeError, ValueError):
        total_steps = _cfg.explore_steps(config)
    try:
        max_states = (
            int(states) if states is not None else _cfg.explore_states_limit(config)
        )
    except (TypeError, ValueError):
        max_states = _cfg.explore_states_limit(config)
    try:
        max_branches = (
            int(branches)
            if branches is not None
            else _cfg.explore_branches_limit(config)
        )
    except (TypeError, ValueError):
        max_branches = _cfg.explore_branches_limit(config)
    if deadline is None:
        deadline = time.monotonic() + budget if budget > 0 else None
    else:
        deadline = float(deadline)
    if debug:
        resolved = _cfg.explore_config(config)
        resolved.update(
            {
                "steps": total_steps,
                "states": max_states,
                "branches": max_branches,
                "time_budget": budget,
            }
        )
        _debug_log(f"explore config: {resolved!r}")
    exhausted = set()
    timed_out = False
    states_hit = False
    ran_out_of_steps = False
    initial_pruned = len(getattr(simgr, "pruned", None) or ())
    steps_used = 0
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            timed_out = True
            ran_out_of_steps = False
            break
        if 0 < total_steps <= steps_used:
            ran_out_of_steps = True
            break
        simgr.move(
            from_stash="active",
            to_stash="pruned",
            filter_func=lambda s, _limit=int(max_branches): _is_over_budget(s, _limit),
        )
        if len(getattr(simgr, "pruned", None) or ()) > initial_pruned:
            exhausted.add("branches")
        simgr.move(
            from_stash="active",
            to_stash="found",
            filter_func=lambda s: _terminal(s, wanted, ranges),
        )
        if not simgr.active:
            ran_out_of_steps = False
            break
        if max_states > 0 and len(simgr.found) + len(simgr.active) > int(max_states):
            states_hit = True
            ran_out_of_steps = False
            break
        try:
            simgr.step()
            steps_used += 1
        except Exception as ex:  # pragma: no cover
            _debug_log(f"exploration step failed: {ex!r}")
            ran_out_of_steps = False
            break
        if debug:
            _debug_explore(
                simgr,
                steps_used=steps_used,
                total_steps=total_steps,
                max_states=max_states,
                max_branches=max_branches,
                timeout=budget,
                exhausted=exhausted,
            )
    try:
        simgr.move(
            from_stash="active",
            to_stash="found",
            filter_func=lambda s: _terminal(s, wanted, ranges),
        )
    except Exception:
        pass
    if simgr.active or getattr(simgr, "pruned", None):
        if timed_out and simgr.active:
            exhausted.add("time_budget")
        if states_hit:
            exhausted.add("states")
        if total_steps > 0 and ran_out_of_steps and simgr.active:
            exhausted.add("steps")
    try:
        simgr._perf_explore_budget = {
            "steps": int(total_steps),
            "states": int(max_states),
            "branches": int(max_branches),
            "time_budget": float(budget),
            "exhausted": [key for key in _EXPLORE_BUDGET_KEYS if key in exhausted],
        }
    except Exception:
        pass
    if debug:
        _debug_explore(
            simgr,
            steps_used=steps_used,
            total_steps=total_steps,
            max_states=max_states,
            max_branches=max_branches,
            timeout=budget,
            exhausted=exhausted,
        )
    return simgr


def _terminal(state, wanted, ranges):
    addr = _state_addr(state)
    if addr is None:
        return True
    if addr in wanted:
        return True
    return not any(lo <= addr < hi for lo, hi in ranges)


def _nondet_options(state):
    _install_address_window(state)
    _map_address_window(state)
    _install_memory_tracking(state)
    _track_branches(state)
    try:
        state.globals[_SAT_MARKER] = True
    except Exception:
        pass


def _install_address_window(state):
    memory = getattr(state, "memory", None)
    if memory is None or not hasattr(memory, "read_strategies"):
        return

    strategy = _address_window_class()()
    single = _concretization_strategies.SimConcretizationStrategyAny()
    reads = list(getattr(memory, "read_strategies", None) or ())
    writes = list(getattr(memory, "write_strategies", None) or ())
    memory.read_strategies = [strategy, single, *reads]
    memory.write_strategies = [strategy, *writes]


def _map_address_window(state):
    lo, hi = _ADDRESS_WINDOW
    try:
        state.memory.map_region(lo, hi - lo, 7)
    except Exception:
        pass


def _setup_ranges(setup_asm):
    if not setup_asm:
        return ()
    try:
        arch = get_arch()
        encoding = arch.assemble(arch.setup_jump_asm(setup_asm.rstrip("\n"), 0), 0)
    except Exception:
        return ()
    return ((arch._SETUP_BASE, len(encoding) + 256),)


def _target_ranges(proj, extra=()):
    ranges = []
    obj = getattr(getattr(proj, "loader", None), "main_object", None)
    for lo, hi in ((getattr(obj, "min_addr", None), getattr(obj, "max_addr", None)),):
        if lo is None or hi is None:
            continue
        try:
            if int(hi) > int(lo):
                ranges.append((int(lo), int(hi)))
        except (TypeError, ValueError):
            continue
    for lo, size in extra or ():
        try:
            if int(size) > 0:
                ranges.append((int(lo), int(lo) + int(size)))
        except (TypeError, ValueError):
            continue
    return ranges


def _is_over_budget(state, limit=None):
    if limit is None:
        limit = _cfg.explore_default("branches")
    try:
        threshold = int(limit)
    except (TypeError, ValueError):
        threshold = 0
    if threshold <= 0:
        return False
    try:
        return _state_branch_count(state) > threshold
    except (AttributeError, TypeError, ValueError):
        return False


def _state_addr(state):
    try:
        return int(state.addr)
    except Exception:
        return None


def _collapse_access(accesses, index, addr, length, value, last=False):
    try:
        length = int(length)
    except (TypeError, ValueError):
        return
    if length <= 0:
        return
    value = int(value)
    for off in range(0, length, 8):
        chunk_len = min(8, length - off)
        shift = 8 * (length - off - chunk_len)
        chunk = (value >> shift) & ((1 << (8 * chunk_len)) - 1)
        chunk_addr = addr + off
        slot = index.get(chunk_addr)
        if slot is None:
            index[chunk_addr] = len(accesses)
            accesses.append((chunk_addr, chunk_len, chunk))
        elif last or chunk_len > accesses[slot][1]:
            accesses[slot] = (chunk_addr, chunk_len, chunk)


def _pinned_branch_addrs(branch_cfg):
    pinned = set()
    for addr, value in ((branch_cfg or {}).get("mem") or {}).items():
        if value == "predictable":
            try:
                pinned.add(int(addr))
            except (TypeError, ValueError):
                continue
    return pinned


def _solution_key(solution):
    try:
        state = solution.get("state") if isinstance(solution, dict) else None
    except Exception:
        state = None
    if state is not None:
        try:
            addr = int(getattr(state, "addr", 0))
        except Exception:
            addr = 0
        try:
            rest = {k: v for k, v in dict(solution).items() if k != "state"}
            return ("state", addr, _stable(rest))
        except Exception:
            try:
                return ("state", addr)
            except Exception:
                return ("state", 0)
    try:
        return ("data", _stable(solution))
    except Exception:
        return ("repr", repr(solution))


@functools.cache
def _solution_key_entry(arg):
    return tuple(_solution_key(solution) for solution in arg.value)


@functools.cache
def _model_cache_entry(arg):
    solutions, branch_cfg, arch, limit = arg.take()
    try:
        solutions = list(solutions)
    except TypeError:
        solutions = []
    return solve(solutions, branch_cfg=branch_cfg, arch=arch, limit=limit)


@_locked
def _models_cached(solutions, branch_cfg, arch, limit=None):
    solutions = solutions if solutions is not None else []
    try:
        length = len(solutions)
        solutions_key = _solution_key_entry(
            _CacheEntryArg((id(solutions), length), solutions)
        )
    except TypeError:
        solutions_key = repr(solutions)
    try:
        arch_key = str(getattr(arch, "_ANGR_ARCH_NAME", "") or type(arch).__name__)
    except Exception:
        arch_key = repr(arch)
    key = (
        solutions_key,
        frozenset(_pinned_branch_addrs(branch_cfg)),
        arch_key,
        limit,
    )
    models = _model_cache_entry(
        _CacheEntryArg(key, (solutions, branch_cfg, arch, limit))
    )
    return copy.deepcopy(models)


@functools.cache
def _explore_cache_entry(arg):
    factory = arg.take()
    return factory()


@_locked
def _explore_cached(key, factory):
    try:
        hash(key)
    except TypeError:
        return factory()
    return _explore_cache_entry(_CacheEntryArg(key, factory))


_explore_cached.cache_clear = _explore_cache_entry.cache_clear
_explore_cached.cache_info = _explore_cache_entry.cache_info
_models_cached.cache_clear = _model_cache_entry.cache_clear
_models_cached.cache_info = _model_cache_entry.cache_info


def _warn_exploration(target, ex):
    print(
        f"cannot explore {str(target)[:120]!r}: {ex}; measuring it with "
        "unconstrained inputs",
        file=sys.stderr,
    )


def _data_touches_stack(data, arch, stack_size=None):
    try:
        lo = int(getattr(arch, "_STACK_ADDR", _DEFAULT_ARCH._STACK_ADDR))
        size = int(
            stack_size or getattr(arch, "_STACK_SIZE", _DEFAULT_ARCH._STACK_SIZE)
        )
    except (TypeError, ValueError):  # pragma: no cover
        return True
    hi = lo + max(size, 0)

    def _inside(value):
        try:
            value = int(value, 0) if isinstance(value, str) else int(value)
        except (TypeError, ValueError):
            return False
        return lo <= value < hi

    for value in ((data or {}).get("reg") or {}).values():
        items = value if isinstance(value, (list, tuple)) else [value]
        if any(_inside(item) for item in items):
            return True
    for key in (data or {}).get("mem") or {}:
        text = str(key).strip()
        if text.endswith(":"):
            text = text[:-1].strip()
        if _inside(text):
            return True
    return False


def _explore_asm_seed_key(
    code, setup_asm, arch, stack_seed, data=None, stack_size=None
):
    if stack_seed is None:
        return None
    if _data_touches_stack(data, arch, stack_size):
        return int(stack_seed)
    try:
        full = ""
        if setup_asm:
            full += setup_asm.rstrip("\n") + "\n"
        full += str(code or "").rstrip("\n") + "\n"
        encoding = arch.assemble(full, arch._SETUP_BASE)
        if encoding and not arch.uses_stack(encoding, arch._SETUP_BASE):
            return None
    except Exception:  # pragma: no cover
        pass
    return int(stack_seed)


def _explore_asm(
    code,
    setup_asm=None,
    data=None,
    arch=None,
    stack_size=None,
    stack_align=16,
    stack_mode="random",
    stack_seed=None,
    teardown_asm=None,
    errors=False,
    config=None,
    debug=False,
    meta=None,
    deadline=None,
):
    return explore_asm(
        code,
        setup_asm=setup_asm,
        data=data,
        arch=arch,
        stack_size=stack_size,
        stack_align=stack_align,
        stack_mode=stack_mode,
        stack_seed=stack_seed,
        teardown_asm=teardown_asm,
        errors=errors,
        config=config,
        debug=debug,
        meta=meta,
        _deadline=deadline,
    )


def _explore_asm_cached(
    code,
    setup_asm,
    data,
    arch,
    stack_size,
    stack_align,
    stack_mode="random",
    stack_seed=None,
    config=None,
    debug=False,
    teardown_asm=None,
    errors=False,
):
    key = (
        "asm",
        str(code),
        str(setup_asm or ""),
        str(teardown_asm or ""),
        bool(errors),
        _stable(data),
        int(stack_size or 0),
        int(stack_align or 0),
        str(stack_mode or "random"),
        _explore_asm_seed_key(
            code, setup_asm, arch, stack_seed, data=data, stack_size=stack_size
        ),
        _explore_key(config),
        bool(debug),
    )

    def _run():
        try:
            return _explore_asm(
                code,
                setup_asm=setup_asm,
                teardown_asm=teardown_asm,
                errors=errors,
                data=data,
                arch=arch,
                stack_size=stack_size,
                stack_align=stack_align,
                stack_mode=stack_mode,
                stack_seed=stack_seed,
                config=config,
                debug=debug,
            )
        except Exception as ex:  # pragma: no cover
            _warn_exploration(code, ex)
            return []

    return _explore_cached(key, _run)


def _explore_target_seed_key(start, funcs, stack_seed):
    if stack_seed is None:
        return None
    try:
        if int(start) in {int(s) for s, _e in (funcs or {}).values()}:
            return None
    except (TypeError, ValueError):
        pass
    return int(stack_seed)


def _explore_target(
    project,
    start,
    end,
    *,
    setup_asm=None,
    teardown_asm=None,
    funcs=None,
    data=None,
    prototype=None,
    stack_size=None,
    stack_align=16,
    stack_mode="random",
    stack_seed=None,
    config=None,
    debug=False,
    errors=False,
):
    return explore(
        project,
        start,
        end,
        setup_asm=setup_asm,
        teardown_asm=teardown_asm,
        funcs=funcs,
        data=_bench._exploration_data(data),
        prototype=prototype,
        stack_size=stack_size,
        stack_align=stack_align,
        stack_mode=stack_mode,
        stack_seed=stack_seed,
        errors=errors,
        config=config,
        debug=debug,
    )


def _explore_target_cached(
    project,
    cache_id,
    target_label,
    start,
    end,
    ang_setup,
    funcs,
    data,
    prototype,
    stack_size,
    stack_align,
    stack_mode="random",
    stack_seed=None,
    config=None,
    debug=False,
    teardown_asm=None,
    errors=False,
):
    normalized_data = _bench._exploration_data(data)
    key = (
        "file",
        cache_id,
        str(target_label),
        int(start),
        int(end),
        str(ang_setup or ""),
        str(teardown_asm or ""),
        bool(errors),
        _stable(normalized_data),
        int(stack_size or 0),
        int(stack_align or 0),
        str(stack_mode or "random"),
        _explore_target_seed_key(start, funcs, stack_seed),
        _explore_key(config),
        bool(debug),
    )
    return _explore_cached(
        key,
        lambda: _explore_target(
            project,
            start,
            end,
            setup_asm=ang_setup,
            teardown_asm=teardown_asm,
            funcs=funcs,
            data=normalized_data,
            prototype=prototype,
            stack_size=stack_size,
            stack_align=stack_align,
            stack_mode=stack_mode,
            stack_seed=stack_seed,
            config=config,
            debug=debug,
            errors=errors,
        ),
    )


def _ifunc_end(project, start):
    try:
        start = int(start)
        obj = project.loader.main_object
        end = int(obj.max_addr)
        segment = obj.find_segment_containing(start)
        if segment is not None:
            end = min(end, int(segment.vaddr) + int(segment.memsize))
        arch = get_arch(project)
        blob = project.loader.memory.load(start, max(1, end - start))

        def _padding(insn):
            return arch.is_padding_insn(insn)

        insns = list(arch.disassembler().disasm(bytes(blob), start))
        targets = set()
        for insn in insns:
            for target in arch.branch_imm_targets(insn):
                try:
                    value = int(target)
                except (TypeError, ValueError):
                    continue
                if start <= value < end:
                    targets.add(value)

        last_ret = None
        pending = None
        for insn in insns:
            addr = int(insn.address)
            size = int(insn.size)
            if pending is not None:
                if _padding(insn):
                    pending[1] += size
                    continue
                ret_end, padding = pending
                pending = None
                if padding >= 8 and addr not in targets:
                    return ret_end
                last_ret = ret_end
            if arch.is_return_mnemonic(insn.mnemonic):
                pending = [addr + size, 0]
        if pending is not None:
            ret_end, padding = pending
            if padding >= 8:
                return ret_end
            last_ret = ret_end
        if last_ret is not None:
            return last_ret
        return max(start + 1, end)
    except Exception:  # pragma: no cover
        return int(start) + 1


def _ifunc_impl_uncached(
    project,
    label,
    start,
    end,
    funcs,
    data,
    prototype,
    stack_size,
    stack_align,
    stack_mode,
    stack_seed,
    config,
    debug,
):
    def _executable(address):
        try:
            segment = project.loader.main_object.find_segment_containing(address)
        except Exception:
            segment = None
        return segment is not None and bool(getattr(segment, "is_executable", False))

    try:
        binary = project.loader.main_object.binary
        offset = host_symbol_offset(binary, label)
    except Exception:
        offset = None
    if offset is not None:
        try:
            address = int(project.loader.main_object.mapped_base) + int(offset)
        except (TypeError, ValueError):
            address = None
        if address is not None and _executable(address):
            return (address, _ifunc_end(project, address))

    impl = None
    try:
        solutions = _explore_target(
            project,
            start,
            end,
            funcs=funcs,
            data=data,
            prototype=prototype,
            stack_size=stack_size,
            stack_align=stack_align,
            stack_mode=stack_mode,
            stack_seed=stack_seed,
            config=config,
            debug=debug,
        )
    except Exception as ex:  # pragma: no cover
        _debug_log(f"cannot resolve indirect function {label!r}: {ex!r}")
        solutions = []
    for solution in solutions or ():
        state = solution.get("state")
        try:
            target = get_arch().get_return(state)
            if state.solver.symbolic(target):
                continue
            address = int(state.solver.eval(target))
        except Exception:
            continue
        try:
            segment = project.loader.main_object.find_segment_containing(address)
        except Exception:
            segment = None
        if segment is None or not getattr(segment, "is_executable", False):
            continue
        impl = address
        break
    return None if impl is None else (impl, _ifunc_end(project, impl))


@functools.cache
def _ifunc_impl_entry(arg):
    return _ifunc_impl_uncached(*arg.take())


def _ifunc_impl_cached(
    project,
    cache_id,
    label,
    start,
    end,
    funcs,
    data,
    prototype,
    stack_size,
    stack_align,
    stack_mode="random",
    stack_seed=None,
    config=None,
    debug=False,
):
    key = (
        "ifunc",
        cache_id,
        str(label),
        int(start),
        int(end),
        _stable(data),
        str(prototype),
        int(stack_size or 0),
        int(stack_align or 0),
        str(stack_mode or "random"),
        _explore_key(config),
        bool(debug),
    )
    return _ifunc_impl_entry(
        _CacheEntryArg(
            key,
            (
                project,
                label,
                start,
                end,
                funcs,
                data,
                prototype,
                stack_size,
                stack_align,
                stack_mode,
                stack_seed,
                config,
                debug,
            ),
        )
    )


_ifunc_impl_cached.cache_clear = _ifunc_impl_entry.cache_clear
_ifunc_impl_cached.cache_info = _ifunc_impl_entry.cache_info


def _branches_seen(solutions):
    return len(solutions or ()) > 1 or any(
        sol.get("branches") for sol in solutions or ()
    )


def _concrete_addr_value(addr):
    try:
        if isinstance(addr, bool):
            return None
        if isinstance(addr, int):
            return int(addr)
        symbolic = getattr(addr, "symbolic", None)
        if symbolic is True:
            return None
        if symbolic is False:
            try:
                args = getattr(addr, "args", None)
                if args:
                    first = args[0]
                    if isinstance(first, int) and not isinstance(first, bool):
                        return int(first)
            except (TypeError, ValueError):
                pass
            if symbolic is False and getattr(addr, "args", None) is not None:
                return None
        if isinstance(addr, str):
            return int(addr.strip(), 0)
        return int(addr)
    except (TypeError, ValueError, AttributeError):
        return None


def _memory_seen(solutions):
    try:
        stack_base = int(getattr(get_arch(), "_STACK_ADDR", _DEFAULT_ARCH._STACK_ADDR))
    except (AttributeError, TypeError, ValueError):
        stack_base = _DEFAULT_ARCH._STACK_ADDR
    for sol in solutions or ():
        accesses = list(sol.get("reads") or []) + list(sol.get("writes") or [])
        for entry in accesses:
            try:
                addr = entry[0] if isinstance(entry, (list, tuple)) else entry
            except (TypeError, ValueError):
                return True
            value = _concrete_addr_value(addr)
            if value is None:
                return True
            try:
                if int(value) >= int(stack_base):
                    continue
            except (TypeError, ValueError):
                return True
            return True
    return False


def _static_snippet_features(code, setup=None):
    if not code:
        return None
    arch = get_arch()
    try:
        snippet = arch.normalize_asm(f"{code};")
        setup_text = (
            "\n".join(str(x) for x in setup)
            if isinstance(setup, (list, tuple))
            else setup
        )
        setup_asm = arch.normalize_asm(f"{setup_text};") if setup_text else None
        full = f"{setup_asm}\n{snippet}" if setup_asm else snippet
        blob = arch.assemble(full, getattr(arch, "_SETUP_BASE", 0))
    except Exception:
        return None
    if not blob:
        return None
    try:
        return arch.prune_features(blob, getattr(arch, "_SETUP_BASE", 0))
    except Exception:
        return None


def _bench_project(*args, **kwargs):
    return _bench._bench_project(*args, **kwargs)


def _target_features(file, target, code, config, data, setup=None, debug=False):
    _validate_explore(config)
    stack = _bench._container(config, "stack")
    size, align = stack["size"], stack["align"]
    seed = _bench._config_seed_int(config)
    if code:
        arch = get_arch()
        if isinstance(setup, str):
            setup_text = setup
        else:
            setup_text = "\n".join(setup) if setup else ""
        setup_asm = arch.normalize_asm(setup_text + "\n") if setup_text else None
        solutions = _explore_asm_cached(
            arch.normalize_asm(f"{code};"),
            setup_asm,
            data,
            arch,
            size,
            align,
            "random",
            seed,
            config=config,
            debug=debug,
        )
        if not solutions:
            return {"branches": True, "memory": True}
    else:
        binary = resolve_exec(file) if file else None
        func = _bench._container(config, "func")
        normalized = dict(config or {}) if isinstance(config, dict) else {}
        normalized["stack"] = stack
        normalized["func"] = func
        project, obj, funcs, prototypes = _bench_project(
            binary, normalized, stack, func, target=target
        )
        arch = get_arch(project)
        target = _bench._normalize_target(target)
        targets = list(resolve_targets(project, target, funcs))
        if len(targets) != 1:
            raise ValueError(f"cannot resolve {target!r}")
        target_label, start, end = targets[0]
        ang_setup = _setup_asm_for(project, obj, arch, setup)
        proto = _func_prototype(prototypes.get(target_label), data)
        explore_label, explore_start, explore_end = target_label, start, end
        explore_funcs = funcs
        try:
            if target_label in (getattr(obj, "ifuncs", None) or {}):
                resolved = _ifunc_impl_cached(
                    project,
                    _bench._project_cache_id(binary, config),
                    target_label,
                    start,
                    end,
                    funcs,
                    {"reg": {}, "mem": {}},
                    proto,
                    size,
                    align,
                    "random",
                    seed,
                    config=config,
                    debug=debug,
                )
                if resolved is not None:
                    explore_start, explore_end = resolved
                    explore_funcs = dict(funcs)
                    explore_funcs[target_label] = (explore_start, explore_end)
        except Exception:  # pragma: no cover
            pass
        static = None
        if not setup:
            static_fn = getattr(arch, "range_prune_features", None)
            if static_fn is not None:
                try:
                    static = static_fn(project, explore_start, explore_end)
                except Exception:
                    static = None
        if static is not None:
            return {
                "branches": static.get("branches") is not False,
                "memory": static.get("memory") is not False
                or bool((data or {}).get("mem")),
            }
        if binary and is_shared_library(binary):
            return {"branches": True, "memory": True}
        solutions = _explore_target_cached(
            project,
            _bench._project_cache_id(binary, config),
            explore_label,
            explore_start,
            explore_end,
            ang_setup,
            explore_funcs,
            data,
            proto,
            size,
            align,
            "random",
            seed,
            config=config,
            debug=debug,
        )
        if not solutions:
            return {"branches": True, "memory": True}
    return {
        "branches": _branches_seen(solutions),
        "memory": _memory_seen(solutions) or bool((data or {}).get("mem")),
    }


def _setup_asm_for(project, obj, arch, setup):
    if not setup:
        return None
    names = setup if isinstance(setup, (list, tuple)) else [setup]
    parts = []
    for name in names:
        if not name:
            continue
        addr = _bench._angr_symbol_addr(project, obj, name)
        if addr is not None:
            parts.append(arch.call_seq_asm(addr))
        else:
            parts.append(str(name))
    return "\n".join(parts) if parts else None


def _dedupe_combos(combos, ignore):
    if len(combos) < 2 or not ignore:
        return combos
    if not any(
        len({_stable(combo.get(key)) for combo in combos}) > 1 for key in ignore
    ):
        return combos
    out, seen = [], set()
    for combo in combos:
        signature = _stable({k: v for k, v in combo.items() if k not in ignore})
        if signature in seen:
            continue
        seen.add(signature)
        out.append(combo)
    return out


def _prune_combos(combos, features):
    features = features or {}
    prunable = []
    branches = features.get("branches")
    if branches is not None and not branches:
        prunable.append("branch")
    memory = features.get("memory")
    if memory is not None and not memory:
        prunable.extend(("dcache", "dtlb"))
    if not any(
        len({_stable(combo.get(key)) for combo in combos}) > 1 for key in prunable
    ):
        return combos
    out, seen = [], set()
    for combo in combos:
        signature = _stable({k: v for k, v in combo.items() if k not in prunable})
        if signature in seen:
            continue
        seen.add(signature)
        out.append(combo)
    return out


def _prune_for_target(file, target, code, combos, data, setup=None, debug=False):
    _validate_explore(combos[0] if combos else None)
    if len(combos) < 2:
        return combos
    if code and not file:
        before = len(combos)
        combos = _dedupe_combos(combos, ("func",))
        if debug and len(combos) != before:
            _debug_log(
                f"pruned {before - len(combos)} of {before} config combinations "
                "(func layout is unused for asm snippets)"
            )
        if len(combos) < 2:
            return combos
    if not any(
        len({_stable(combo.get(key)) for combo in combos}) > 1 for key in _PRUNE_KEYS
    ):
        return combos
    try:
        features = _static_snippet_features(code, setup) if code and not file else None
        if features is None:
            features = _target_features(
                file, target, code, combos[0], data, setup, debug=debug
            )
    except Exception as ex:
        if debug:
            _debug_log(f"config pruning skipped: {ex}")
        return combos
    features = dict(features or {})
    if (data or {}).get("mem"):
        features["memory"] = True
    for axis, feature in (
        ("branch", "branches"),
        ("dcache", "memory"),
        ("dtlb", "memory"),
    ):
        if any(
            _bench._config_has_address_overrides({axis: combo.get(axis)})
            for combo in combos
        ):
            features[feature] = True
    pruned = _prune_combos(combos, features)
    if debug and len(pruned) != len(combos):
        _debug_log(
            f"pruned {len(combos) - len(pruned)} of {len(combos)} config "
            f"combinations (branches={features.get('branches')}, "
            f"memory={features.get('memory')})"
        )
    return pruned


def _solution_summary(solutions):
    out = []
    for i, sol in enumerate(solutions or []):
        sol = sol or {}
        out.append(
            {
                "index": i,
                "reg": sorted((sol.get("reg") or {}).keys()),
                "branches": sol.get("branches", 0),
                "reads": len(sol.get("reads") or []),
                "writes": len(sol.get("writes") or []),
            }
        )
    return out


def _tail_jump_targets(proj, start, end):
    arch = get_arch(proj)
    try:
        size = max(int(end) - int(start), 1)
        blob = proj.loader.memory.load(int(start), size)
    except Exception:
        return ()
    targets = []
    for insn in arch.disassembler().disasm(bytes(blob), int(start)):
        if not arch.is_unconditional_jump(insn.mnemonic):
            continue
        for target in arch.branch_imm_targets(insn):
            target = int(target)
            if not int(start) <= target < int(end):
                targets.append(target)
    return tuple(targets)


def _ret_addrs(proj, start, end, funcs=None):
    arch = get_arch(proj)
    starts = {}
    for _name, bounds in (funcs or {}).items():
        try:
            first, last = int(bounds[0]), int(bounds[1])
        except (TypeError, ValueError, IndexError):
            continue
        starts.setdefault(first, (first, last))
    return _ret_addrs_at(proj, arch, int(start), int(end), starts, set())


def _ret_addrs_at(proj, arch, start, end, starts, seen):
    if (start, end) in seen:
        return set()
    seen.add((start, end))
    addrs = set()
    try:
        for f in proj.kb.functions.values():
            if f.addr == start:
                for b in f.blocks:
                    block_insns = (
                        getattr(arch, "block_insns", None) or _DEFAULT_ARCH.block_insns
                    )
                    for insn in block_insns(b):
                        if arch.is_return_mnemonic(insn.mnemonic):
                            addrs.add(insn.address)
                break
    except Exception:
        pass
    if not addrs:
        try:
            md = arch.disassembler()
            size = max(int(end) - int(start), 1)
            blob = proj.loader.memory.load(int(start), size)
            for insn in md.disasm(bytes(blob), int(start)):
                if arch.is_return_mnemonic(insn.mnemonic):
                    addrs.add(insn.address)
        except Exception:
            pass
    for target in _tail_jump_targets(proj, start, end):
        bounds = starts.get(int(target))
        if bounds is None or bounds == (start, end):
            continue
        addrs |= _ret_addrs_at(proj, arch, bounds[0], bounds[1], starts, seen)
    if not addrs:
        addrs = {end}
    return addrs


def _concretize_explicit_regs(state, arch, sym_regs, explicit_regs):
    for name, sym in sym_regs.items():
        try:
            cname = arch.canonical_register(name)
        except Exception:
            cname = name
        if cname not in explicit_regs:
            continue
        value = explicit_regs[cname]
        if isinstance(value, (list, tuple)):
            continue
        try:
            value = int(value) & 0xFFFFFFFFFFFFFFFF
        except (TypeError, ValueError):
            continue
        try:
            state.solver.add(sym == value)
        except Exception:
            continue
        try:
            try:
                bits = sym.size()
            except Exception:
                bits = 64
            state.registers.store(name, _claripy.BVV(value, bits))
        except Exception:
            pass


def _pin_unknown_regs(state, sym_regs, explicit_canon, arch, concrete=False):
    harness = set(arch._HARNESS_REGS or ())
    pinned = set()
    for name in sorted(sym_regs):
        cname = arch.canonical_register(name)
        if cname in explicit_canon or cname in harness:
            continue
        try:
            if state.solver.symbolic(sym_regs[name]):
                value = _DEFAULT_ARCH._ASM_SCRATCH_BASE + len(pinned) * 0x1000
                state.solver.add(sym_regs[name] == value)
                if concrete:
                    try:
                        try:
                            bits = sym_regs[name].size()
                        except Exception:
                            bits = 64
                        state.registers.store(name, _claripy.BVV(value, bits))
                    except Exception:
                        pass
                pinned.add(name)
        except Exception:
            pass
    try:
        scratch_page = _DEFAULT_ARCH._ASM_SCRATCH_BASE & ~0xFFF
        state.memory.map_region(
            scratch_page, (len(pinned) + 1) * 0x1000, 7, init_zero=True
        )
    except Exception:
        pass
    return pinned


def _faulted_on_unmapped(simgr):
    for st in getattr(simgr, "errored", None) or ():
        if _unmapped_fault(st):
            return True
    return False


def _states_touched_memory(states):
    for st in states or ():
        for key in ("reads", "writes"):
            for entry in (st.globals.get(key) or ()) if st.globals else ():
                addr = entry[0]
                try:
                    if not addr.symbolic:
                        return True
                except AttributeError:
                    return True
    return False


def _needs_reg_pinning(states, simgr, sym_regs, keep):
    if not states:
        return _faulted_on_unmapped(simgr)
    if _states_touched_memory(states):
        return False
    return not any(
        keep(st, name, sym) for st in states for name, sym in sym_regs.items()
    )


def _solution_code_pages(solutions, data):
    try:
        mem_pages = {int(addr) & ~(mmap.PAGESIZE - 1) for addr in _iter_mem_addrs(data)}
    except Exception:
        return []
    if not mem_pages:
        return []
    pages = set()
    for solution in solutions or ():
        state = solution.get("state") if isinstance(solution, dict) else None
        if state is None:
            continue
        try:
            pages.add(int(state.addr) & ~(mmap.PAGESIZE - 1))
        except Exception:
            pass
        try:
            for block in state.history.bbl_addrs:
                pages.add(int(block) & ~(mmap.PAGESIZE - 1))
        except Exception:
            pass
    return sorted(pages & mem_pages)


def _merge_code_pages(data, solutions):
    pages = _solution_code_pages(solutions, data)
    if not pages:
        return data
    merged = dict(data or {})
    merged["code"] = sorted(set(merged.get("code") or ()) | set(pages))
    return merged


def _cond_branch_analysis(insns, arch=None):
    if arch is None:
        arch = get_arch()
    return arch.cond_branch_analysis(insns)


def _branch_deps(state, model, pinned_addrs, arch=None):
    deps = {}
    try:
        project = state.project
        if arch is None:
            arch = get_arch(project)
    except Exception:
        return deps
    regs = model.get("reg") or {}
    for addr in pinned_addrs:
        try:
            block = project.factory.block(addr)
            insns = arch.block_insns(block)
        except Exception:
            continue
        if not insns or not _is_branch_mnemonic(insns[-1].mnemonic):
            continue
        cregs, mems = _cond_branch_analysis(insns, arch)
        read_addrs = set()
        for base_id, index_id, scale, disp in mems:
            canon = arch.canonical_register
            base = None
            index = None
            if base_id:
                try:
                    base = regs.get(canon(insns[0].reg_name(base_id)))
                except Exception:
                    base = None
            if index_id:
                try:
                    index = regs.get(canon(insns[0].reg_name(index_id)))
                except Exception:
                    index = None
            if base is None and base_id:
                continue
            if index is None and index_id:
                continue
            read_addrs.add(
                ((base or 0) + (index or 0) * (scale or 1) + (disp or 0))
                & 0xFFFFFFFFFFFFFFFF
            )
        deps[addr] = {"reg": cregs, "mem": read_addrs}
    return deps


def _recorded_data_addrs(solutions):
    data, control = set(), set()
    for sol in solutions or ():
        data |= set(sol.get("data_addrs") or ())
        control |= set(sol.get("control_addrs") or ())
    return data, control - data


@functools.cache
def _static_table_entry(arg):
    project, start, end, elf_obj, max_addrs, data = arg.take()
    return tuple(_scan_table_addrs(project, start, end, elf_obj, max_addrs, data))


@_locked
def _static_table_addrs(
    project, start, end, elf_obj=None, max_addrs=64, solutions=None
):
    data, _control = _recorded_data_addrs(solutions)
    key = _static_table_key(project, start, end, elf_obj, max_addrs, data)
    if key is None:
        return _scan_table_addrs(project, start, end, elf_obj, max_addrs, data)
    try:
        hash(key)
    except TypeError:
        return _scan_table_addrs(project, start, end, elf_obj, max_addrs, data)
    found = _static_table_entry(
        _CacheEntryArg(
            key,
            (project, start, end, elf_obj, max_addrs, data),
        )
    )
    return list(found)


_static_table_addrs.cache_clear = _static_table_entry.cache_clear
_static_table_addrs.cache_info = _static_table_entry.cache_info


def _static_table_key(project, start, end, elf_obj, max_addrs, data):
    try:
        binary = str(project.loader.main_object.binary)
        stamp = _exec_stamp(binary)
        base = int(getattr(elf_obj, "runtime_base", 0) or 0)
        addrs = frozenset(int(a) for a in data)
        return (
            binary,
            stamp,
            base,
            int(start),
            int(end),
            int(max_addrs),
            addrs,
        )
    except (AttributeError, TypeError, ValueError):
        return None


def _scan_table_addrs(project, start, end, elf_obj, max_addrs, data):
    found = []
    seen = set()

    def _push(a):
        try:
            a = int(a)
        except (TypeError, ValueError):
            return
        if a not in seen:
            seen.add(a)
            found.append(a)

    try:
        arch = get_arch()
        md = arch.disassembler()
        md.detail = True
        try:
            _blob = project.loader.memory.load(
                int(start), max(int(end) - int(start), 1)
            )
        except Exception:
            _blob = b""
        if _blob:
            for _insn in md.disasm(bytes(_blob), int(start)):
                for _tgt in arch.mem_refs(_insn):
                    try:
                        if elf_obj is not None and getattr(elf_obj, "runtime_base", 0):
                            try:
                                _tgt_rt = elf_obj.runtime_addr(_tgt)
                            except Exception:
                                try:
                                    _cle_base = int(
                                        project.loader.main_object.mapped_base or 0
                                    )
                                    _off = int(elf_obj.runtime_base) - int(_cle_base)
                                    _tgt_rt = int(_tgt) + int(_off)
                                except Exception:
                                    _tgt_rt = int(_tgt)
                        else:
                            _tgt_rt = int(_tgt)
                    except Exception:
                        _tgt_rt = int(_tgt)
                    if int(_tgt) in data:
                        _push(_tgt_rt)
                if len(found) >= max_addrs:
                    break
    except Exception:
        pass

    return found


def _reserved_addresses(elf_obj):
    cached = getattr(elf_obj, "_reserved_addresses_cache", None)
    if isinstance(cached, set):
        return cached
    try:
        result = set(elf_obj.relocated_addresses())
    except Exception:
        result = set()
    try:
        elf_obj._reserved_addresses_cache = result
    except Exception:
        pass
    return result


def _symbolic_options(state):

    state.options.discard(_angr.options.LAZY_SOLVES)
    state.options.discard(_angr.options.ZERO_FILL_UNCONSTRAINED_MEMORY)
    for opt in (
        _angr.options.TRACK_CONSTRAINTS,
        _angr.options.SIMPLIFY_CONSTRAINTS,
        _angr.options.STRICT_PAGE_ACCESS,
        _angr.options.ZERO_FILL_UNCONSTRAINED_REGISTERS,
        _angr.options.SYMBOL_FILL_UNCONSTRAINED_MEMORY,
        _angr.options.NO_SYMBOLIC_JUMP_RESOLUTION,
        _angr.options.SYMBOLIC_WRITE_ADDRESSES,
        _angr.options.NO_CROSS_INSN_OPT,
    ):
        state.options.add(opt)


@_locked
@functools.cache
def _address_window_class():
    class _AddressWindow(_concretization_strategies.SimConcretizationStrategy):
        def _concretize(self, memory, addr, extra_constraints=None, **_kwargs):
            try:
                bits = addr.size()
            except AttributeError:
                return None
            if bits < 33:
                return None
            lo, hi = _ADDRESS_WINDOW
            window = (_claripy.UGE(addr, lo), _claripy.ULT(addr, hi))
            if extra_constraints:
                window = (*tuple(extra_constraints), *window)
            try:
                value = memory.state.solver.eval(addr, extra_constraints=window)
            except Exception:
                return None
            return [int(value)]

    return _AddressWindow


def _symbolic_regs(proj, state, prefix="", explicit_names=False):

    sym_regs = {}
    ip_name = proj.arch.register_names.get(proj.arch.ip_offset)
    sp_name = proj.arch.register_names.get(proj.arch.sp_offset)
    for reg in proj.arch.register_list:
        if not reg.general_purpose or reg.name == ip_name or reg.name == sp_name:
            continue
        sym = _claripy.BVS(
            f"{prefix}{reg.name}",
            reg.size * 8,
            explicit_name=explicit_names,
        )
        state.registers.store(reg.name, sym)
        sym_regs[reg.name] = sym
    return sym_regs


def _symbolic_flags(state, prefix="", explicit_names=False):
    for name in get_arch().flag_part_registers():
        try:
            state.registers.store(
                name,
                _claripy.BVS(f"{prefix}{name}", 64, explicit_name=explicit_names),
            )
        except Exception:  # pragma: no cover
            continue


def _symbolic_vectors(proj, state, prefix="", explicit_names=False):
    syms = {}
    for reg in proj.arch.register_list:
        if not get_arch().is_vector_register(reg.name):
            continue
        try:
            sym = _claripy.BVS(
                f"{prefix}{reg.name}",
                reg.size * 8,
                explicit_name=explicit_names,
            )
            state.registers.store(reg.name, sym)
            syms[reg.name] = sym
        except Exception:  # pragma: no cover
            continue
    return syms


def _fast_min_int(state, expr, cap=_MIN_VALUE_CAP):
    if expr is None:
        return None
    value = concrete_int(expr)
    if value is not None:
        return value
    try:
        bits = int(expr.size())
    except Exception:
        return eval_int(state, expr)
    if bits <= 0 or bits > 64:
        return eval_int(state, expr)
    maximum = (1 << bits) - 1
    top = maximum if cap is None else min(int(cap), maximum)
    if top < 1:
        return eval_int(state, expr)
    try:
        result = state.solver.min(
            expr,
            extra_constraints=(
                _claripy.UGE(expr, _claripy.BVV(1, bits)),
                _claripy.ULE(expr, _claripy.BVV(top, bits)),
            ),
        )
        if result is not None:
            return int(result)
    except Exception:
        pass
    return eval_int(state, expr)


def _fast_min_ints(state, exprs, cap=_MIN_VALUE_CAP):
    out = [None] * len(exprs)
    pending = {}
    for index, expr in enumerate(exprs):
        if expr is None:
            continue
        value = concrete_int(expr)
        if value is not None:
            out[index] = value
            continue
        try:
            pending.setdefault(expr, []).append(index)
        except TypeError:
            out[index] = _fast_min_int(state, expr, cap)
    for expr, indexes in pending.items():
        value = _fast_min_int(state, expr, cap)
        for index in indexes:
            out[index] = value
    return out


@functools.cache
def _canonical_satisfiable(constraints):
    solver = _claripy.Solver()
    solver.add(list(constraints))
    return bool(solver.satisfiable())


@functools.cache
def _sat_component(constraints):
    var_map = {}
    counter = itertools.count()
    canonical = []
    for constraint in constraints:
        var_map, counter, renamed = constraint.canonicalize(var_map, counter)
        canonical.append(renamed)
    return _canonical_satisfiable(tuple(canonical))


def _fast_satisfiable(state, **kwargs):
    original = _SAT_ORIGINAL
    if original is None or kwargs:
        return original(state, **kwargs)
    try:
        if not state.globals.get(_SAT_MARKER):
            return original(state)
        constraints = list(state.solver.constraints)
    except Exception:
        return original(state)
    if not constraints:
        return original(state)
    try:
        parent = list(range(len(constraints)))

        def find(index):
            root = index
            while parent[root] != root:
                root = parent[root]
            while parent[index] != root:
                parent[index], index = root, parent[index]
            return root

        def union(left, right):
            left_root = find(left)
            right_root = find(right)
            if left_root != right_root:
                parent[right_root] = left_root

        by_variable = {}
        for index, constraint in enumerate(constraints):
            for variable in getattr(constraint, "variables", ()) or ():
                other = by_variable.get(variable)
                if other is None:
                    by_variable[variable] = index
                else:
                    union(index, other)
        components = {}
        for index, constraint in enumerate(constraints):
            components.setdefault(find(index), []).append(constraint)
        for component in components.values():
            if not _sat_component(tuple(component)):
                return False
        return True
    except Exception:
        return original(state)


@contextlib.contextmanager
def _fast_satisfiability():
    # pylint: disable-next=global-statement
    global _SAT_DEPTH, _SAT_ORIGINAL
    with _SAT_LOCK:
        if _SAT_DEPTH == 0:
            from angr.sim_state import SimState

            _SAT_ORIGINAL = SimState.satisfiable
            SimState.satisfiable = _fast_satisfiable
        _SAT_DEPTH += 1
    try:
        yield
    finally:
        with _SAT_LOCK:
            _SAT_DEPTH -= 1
            if _SAT_DEPTH == 0:
                from angr.sim_state import SimState

                SimState.satisfiable = _SAT_ORIGINAL
                _SAT_ORIGINAL = None


@contextlib.contextmanager
def _deterministic_memory(prefix="asm_mem"):
    from angr.storage.memory_mixins.default_filler_mixin import (
        DefaultFillerMixin,
    )

    with _DETERMINISTIC_MEMORY_LOCK:
        original = getattr(DefaultFillerMixin, "_default_value")

        def _default_value(memory, address, size, **kwargs):
            if getattr(memory, "category", None) == "mem" and not kwargs.get("name"):
                try:
                    key = (
                        f"{int(address):x}"
                        if isinstance(address, int)
                        else str(address)
                    )
                    return _claripy.BVS(
                        f"{prefix}_{key}_{size}",
                        size * memory.state.arch.byte_width,
                        explicit_name=True,
                    )
                except Exception:  # pragma: no cover
                    pass
            return original(memory, address, size, **kwargs)

        setattr(DefaultFillerMixin, "_default_value", _default_value)
        try:
            yield
        finally:
            setattr(DefaultFillerMixin, "_default_value", original)


def _record_memory_event(state, key, kind, addr, length, value, instruction=None):
    state.globals[key] = [*tuple(state.globals.get(key) or ()), (addr, length, value)]
    _record_access(state, addr, kind, value, instruction)
    _bound_unknown(state, addr, value)


def _track_mem_access(state):

    def _on_read(s):
        _record(s, "reads", "mem-loads", "mem_read")

    def _on_write(s):
        _record(s, "writes", "mem-stores", "mem_write")

    def _record(s, key, kind, event):
        addr = getattr(s.inspect.attrs, f"{event}_address")
        length = getattr(s.inspect.attrs, f"{event}_length")
        value = getattr(s.inspect.attrs, f"{event}_expr")
        _record_memory_event(
            s,
            key,
            kind,
            addr,
            length,
            value,
            getattr(s.inspect.attrs, "instruction", None),
        )

    state.inspect.b("mem_read", when=_angr.BP_AFTER, action=_on_read)
    state.inspect.b("mem_write", when=_angr.BP_AFTER, action=_on_write)


def _tracked_memory_instruction(state):
    ins_addr = getattr(state.scratch, "ins_addr", None)
    try:
        if int(getattr(state, "addr", ins_addr)) != int(ins_addr):
            return None
    except (TypeError, ValueError):
        return ins_addr
    return ins_addr


@functools.cache
def _track_memory_class(base):
    class _TrackedMemory(base):
        _perf_memory_tracking = True

        # pylint: disable-next=keyword-arg-before-vararg
        def load(self, addr, size=None, *args, **kwargs):
            result = super().load(addr, size, *args, **kwargs)
            if kwargs.get("inspect", True):
                try:
                    _record_memory_event(
                        self.state,
                        "reads",
                        "mem-loads",
                        addr,
                        size,
                        result,
                        _tracked_memory_instruction(self.state),
                    )
                except Exception:
                    pass
            return result

        # pylint: disable-next=keyword-arg-before-vararg
        def store(self, addr, data, size=None, *args, **kwargs):
            result = super().store(addr, data, size, *args, **kwargs)
            if kwargs.get("inspect", True):
                try:
                    _record_memory_event(
                        self.state,
                        "writes",
                        "mem-stores",
                        addr,
                        size,
                        data,
                        _tracked_memory_instruction(self.state),
                    )
                except Exception:
                    pass
            return result

    return _TrackedMemory


def _install_memory_tracking(state):
    try:
        memory = state.memory
        base = type(memory)
        if getattr(base, "_perf_memory_tracking", False):
            return
        memory.__class__ = _track_memory_class(base)
    except Exception:
        _track_mem_access(state)


def _record_access(state, addr, kind, value, instruction=None):
    accesses = tuple(state.globals.get("accesses") or ())
    state.globals["accesses"] = (
        *accesses,
        (addr, instruction, kind, value),
    )


def _bounded_cells(state):
    cells = state.globals.get("cells")
    if cells is None:
        cells = set()
        state.globals["cells"] = cells
    return cells


def _bound_unknown(state, addr, expr):

    lo, hi = _ADDRESS_WINDOW
    try:
        if not state.solver.symbolic(expr):
            return
    except Exception:
        return
    if getattr(expr, "size", None) is None or expr.size() < 2:
        return
    try:
        bits = expr.size()
        if bits > 64:
            parts = []
            for index in range(bits // 8):
                byte = _claripy.Extract(index * 8 + 7, index * 8, expr)
                parts.append(
                    _claripy.Or(
                        byte == _claripy.BVV(0, 8),
                        _claripy.And(
                            _claripy.UGE(byte, _claripy.BVV(0x20, 8)),
                            _claripy.ULE(byte, _claripy.BVV(0x7E, 8)),
                        ),
                    )
                )
            if parts:
                constraint = _claripy.And(*parts)
                state.solver.add(constraint)
                try:
                    bounds = state.globals.get("_printable_bounds")
                    if bounds is None:
                        bounds = set()
                        state.globals["_printable_bounds"] = bounds
                    bounds.add(id(constraint))
                except Exception:
                    pass
            return
    except Exception:
        pass
    try:
        values = {value for value in eval_ints(state, [addr]) if value is not None}
        if not any(lo <= value < hi for value in values):
            return
        cells = _bounded_cells(state)
        if not values - cells:
            return
        cells |= values
        bits = expr.size()
        terms = [_claripy.ULE(expr, _claripy.BVV(_UNKNOWN_MAX, bits))]
        if bits >= 33:
            terms.append(
                _claripy.And(
                    _claripy.UGE(expr, _claripy.BVV(lo, bits)),
                    _claripy.ULT(expr, _claripy.BVV(hi, bits)),
                )
            )
        state.solver.add(_claripy.Or(*terms))
    except Exception:
        return


def _track_branches(state):

    def _on_exit(s):
        exits = tuple(s.globals.get("exits") or ())
        s.globals["exits"] = (
            *exits,
            (s.inspect.attrs.exit_target, s.inspect.attrs.instruction),
        )
        guard = s.inspect.attrs.exit_guard
        if guard is None or getattr(guard, "concrete", False):
            return
        if str(s.inspect.attrs.exit_jumpkind).lower() not in _BRANCH_JUMPKINDS:
            return
        s.globals["branches"] = s.globals.get("branches", 0) + 1

    state.inspect.b("exit", when=_angr.BP_AFTER, action=_on_exit)


def _state_exit_records(state):
    nodes = []
    try:
        history = state.history
    except Exception:
        return nodes
    while history is not None:
        try:
            target = getattr(history, "jump_target", None)
            if target is not None:
                nodes.append(
                    (
                        target,
                        getattr(history, "jump_source", None),
                        getattr(history, "jump_guard", None),
                        getattr(history, "jumpkind", None),
                    )
                )
        except Exception:
            pass
        history = getattr(history, "parent", None)
    nodes.reverse()
    return nodes


def _state_exits(state):
    try:
        stored = state.globals.get("exits")
    except Exception:
        stored = None
    if stored is not None:
        return tuple(stored)
    return tuple(
        (target, source) for target, source, _guard, _kind in _state_exit_records(state)
    )


def _state_branch_count(state):
    try:
        value = state.globals.get("branches")
    except Exception:
        value = None
    if value is not None:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            pass
    count = 0
    for _target, _source, guard, kind in _state_exit_records(state):
        if guard is None or getattr(guard, "concrete", False):
            continue
        if str(kind or "").lower() not in _BRANCH_JUMPKINDS:
            continue
        count += 1
    return count


def _map_state_mem_pages(state, mem):
    seen = set()
    entries = []
    for addr_str, value in (mem or {}).items():
        try:
            s = str(addr_str).strip()
            if s.endswith(":"):
                s = s[:-1].strip()
            addr = int(s, 0)
        except (TypeError, ValueError):
            continue
        page = addr & ~0xFFF
        pages = {page}
        if (addr & 0xFFF) + 8 > 0x1000:
            pages.add(page + 0x1000)
        for candidate in pages:
            if candidate in seen:
                continue
            seen.add(candidate)
            try:
                state.memory.map_region(candidate, 0x1000, 7, init_zero=True)
            except Exception:
                pass
        if isinstance(value, (list, tuple)) or value is None:
            continue
        entries.append((addr, value))
    for addr, value in entries:
        try:
            state.memory.store(
                addr,
                _claripy.BVV(_to_u64(value), 64),
                endness=state.arch.memory_endness,
                size=8,
            )
        except Exception:
            pass


def _eval_addrs(state, values):
    out = []
    for addr in eval_ints(state, values):
        out.append(addr if addr is not None and 0 <= addr < (1 << 64) else None)
    return out


def _recorded_stats(state):
    control_insns = set()
    branches = set()
    exits = _state_exits(state)
    for insn in (insn for _target, insn in exits):
        try:
            insn = int(insn)
        except (TypeError, ValueError):
            continue
        control_insns.add(insn)
    for addr in _eval_addrs(state, [target for target, _insn in exits]):
        if addr is not None:
            branches.add(addr)
    accesses = state.globals.get("accesses") or ()
    resolved = _eval_addrs(state, [_addr for _addr, _i, _k, _v in accesses])
    data, control = set(), set()
    for (_addr, insn, _kind, _value), value in zip(accesses, resolved):
        if value is None:
            continue
        try:
            is_control = int(insn) in control_insns
        except (TypeError, ValueError):
            is_control = False
        (control if is_control else data).add(value)
    return data - branches, control - data, branches


def _solution_records(states, sym_regs, keep=None, pins=()):
    results = []
    pins = set(pins or ())
    for found in states:
        reg = {n: s for n, s in sym_regs.items() if keep is None or keep(found, n, s)}
        data_addrs, control_addrs, branch_addrs = _recorded_stats(found)
        results.append(
            {
                "state": found,
                "reg": reg,
                "inputs": {n: s for n, s in reg.items() if n not in pins},
                "branches": _state_branch_count(found),
                "reads": list(found.globals.get("reads", [])),
                "writes": list(found.globals.get("writes", [])),
                "accesses": list(found.globals.get("accesses", [])),
                "data_addrs": data_addrs,
                "control_addrs": control_addrs,
                "branch_addrs": branch_addrs,
            }
        )
    return results


def _return_sym(state):
    try:
        ret_reg = state.arch.register_names[state.arch.ret_offset]
        return state.registers.load(ret_reg)
    except Exception:
        return None


def _return_values(sym):
    leaves = []
    pending = [sym]
    while pending:
        node = pending.pop()
        if getattr(node, "op", None) == "If":
            pending.append(node.args[1])
            pending.append(node.args[2])
        elif getattr(node, "op", None) == "BVV":
            leaves.append(node.args[0])
        else:
            return []
    return sorted(set(leaves))


def _is_branch_mnemonic(mnemonic):
    return get_arch().is_branch_mnemonic(mnemonic)


def _assembly_indents(insns, arch=None):
    try:
        items = list(insns or ())
    except Exception:
        return []
    if not items:
        return []
    try:
        arch = arch if arch is not None else get_arch()
    except Exception:
        return [0] * len(items)
    positions = {}
    for position, insn in enumerate(items):
        try:
            positions.setdefault(int(insn.address), position)
        except Exception:
            continue
    intervals = []
    for position, insn in enumerate(items):
        try:
            mnemonic = insn.mnemonic
        except Exception:
            continue
        try:
            is_branch = (
                arch.is_branch(mnemonic)
                if hasattr(arch, "is_branch")
                else arch.is_branch_mnemonic(mnemonic)
            )
        except Exception:
            continue
        if not is_branch:
            continue
        try:
            targets = arch.branch_imm_targets(insn)
        except Exception:
            continue
        for target in targets or ():
            try:
                target_position = positions.get(int(target))
            except (TypeError, ValueError):
                continue
            if target_position is None or target_position == position:
                continue
            if target_position > position:
                lo, hi = position + 1, target_position
            else:
                lo, hi = target_position + 1, position + 1
            if hi > lo:
                intervals.append((lo, hi))
    if not intervals:
        return [0] * len(items)
    starts = sorted(lo for lo, _hi in intervals)
    ends = sorted(hi for _lo, hi in intervals)
    out = []
    for position in range(len(items)):
        level = bisect.bisect_right(starts, position) - bisect.bisect_right(
            ends, position
        )
        out.append(max(0, int(level)))
    return out


def _executed_bbl_addrs(solutions):
    addrs = []
    seen = set()
    for sol in solutions or []:
        try:
            hist = (
                sol.get("state").history.bbl_addrs
                if isinstance(sol, dict)
                else sol.history.bbl_addrs
            )
        except Exception:
            continue
        try:
            lst = list(hist)
        except Exception:
            continue
        for a in lst:
            try:
                ai = int(a)
            except (TypeError, ValueError):
                continue
            if ai not in seen:
                seen.add(ai)
                addrs.append(ai)
    return addrs


def _render_insn(insn, labels):
    op_str = insn.op_str or ""
    if _is_branch_mnemonic(insn.mnemonic) and op_str:
        op_str = _sub_intel_labels(op_str, labels)
    return f"{insn.mnemonic} {op_str}".strip()


def _render_att_lines(insns, labels):
    arch = get_arch()
    try:
        decoder = arch.att_disassembler()
    except Exception:
        return [_render_insn(insn, labels) for insn in insns]
    out = []
    for insn in insns:
        try:
            rendered = None
            for att in decoder.disasm(bytes(insn.bytes), int(insn.address)):
                op_str = att.op_str or ""
                if arch.is_branch_mnemonic(att.mnemonic) and op_str:
                    op_str = _sub_intel_labels(op_str, labels)
                rendered = f"{att.mnemonic} {op_str}".strip()
                break
        except Exception:
            rendered = None
        if rendered is None:
            rendered = _render_insn(insn, labels)
        out.append(rendered)
    return out


def _sub_intel_labels(op_str, labels):
    s = op_str or ""
    n = len(s)
    out = []
    i = 0
    while i < n:
        k = s.find("0x", i)
        if k < 0:
            out.append(s[i:])
            break
        j = k + 2
        while j < n and s[j] in _HEXDIGITS:
            j += 1
        out.append(s[i:k])
        tok = s[k:j]
        try:
            out.append(str(labels.get(int(tok, 16), tok)))
        except ValueError:
            out.append(tok)
        i = j
    return "".join(out)


def _has_display_value(value):
    if value is None:
        return False
    if isinstance(value, dict):
        return any(_has_display_value(item) for item in value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_has_display_value(item) for item in value)
    try:
        if bool(pd.isna(value)):
            return False
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bool(value)
    return True


def _drop_empty_columns(df):
    try:
        columns = [
            column
            for column in df.columns
            if column in _ALWAYS_DISPLAY_COLUMNS
            or any(_has_display_value(value) for value in df[column].tolist())
        ]
    except Exception:
        return df
    if len(columns) == len(df.columns):
        return df
    return df[columns]


def _hide_private_parameters(*callables):
    for callable_obj in callables:
        signature = inspect.signature(callable_obj)
        callable_obj.__signature__ = signature.replace(
            parameters=[
                parameter
                for parameter in signature.parameters.values()
                if not parameter.name.startswith("_")
            ]
        )


_hide_private_parameters(explore, explore_asm, prove)
