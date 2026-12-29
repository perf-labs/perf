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

import contextlib
import copy
import ctypes
import datetime
import functools
import hashlib
import inspect
import itertools
import math
import mmap
import numbers
import os
import pickle
import platform
import random
import re
import select
import shlex
import sys
import threading
import time
import warnings
from pathlib import Path
from types import FunctionType, MethodType

import numpy as np
import pandas as pd

from . import cfg as _cfg, mca as _mca
from .arch import arch as get_arch
from .cfg import _deep_merge, normalize_config, resolve_config
from .core import pmc as core
from .core.elf import (
    _MIN_STACK_SIZE,
    Elf,
    _exec_stamp,
    _unresolved,
    functions,
    host_symbol,
    resolve_exec,
    retire_exit_hooks,
    targets as resolve_targets,
    write_perf_map,
)
from .core.pmc import (
    _DURATION_TIME,
    _ENTRY_DATA_BASE,
    _FALLBACK_DATA_BASE,
    _FALLBACK_DATA_STRIDE,
    _FALLBACK_GROWN_PAGES,
    _FALLBACK_MAX_DOUBLINGS,
    _FALLBACK_START_PAGES,
    _FALLBACK_STEER_MAX,
    _FORK_LOCK,
    _MEMORY_CHECK_EVERY,
    _MODEL_PROBE_TIMEOUT,
    _MPOL_BIND,
    _MPOL_DEFAULT,
    _OUTPUT_LOCK,
    _PLACEMENT_LOCK,
    _POKE_LOCK,
    _RUN_MEMORY_FRACTION,
    _SIMULATED_RANGES,
    _STATE_LOCK,
    _THREAD_HINT,
    _UNMAPPABLE_DATA_PAGES,
    _Args,
    _available_memory,
    _CacheEntryArg,
    _check_growth,
    _check_target_runnable,
    _check_thread,
    _content_hash8,
    _current_priority_value,
    _debug_log,
    _drop_unmappable_models,
    _fake_output,
    _fake_stderr,
    _fake_stdout,
    _fallback_budget_bytes,
    _func_prototype,
    _get_mempolicy,
    _ignore_runtime_warnings,
    _jit_page,
    _jit_release,
    _json_canonical,
    _kill,
    _locked,
    _map_data_pages,
    _map_scratch_reg_pages,
    _measure_threads_count,
    _measure_threads_enter,
    _measure_threads_exit,
    _measure_threads_forget,
    _memory_record,
    _memory_reset,
    _min_mmap_addr,
    _numa_nodes,
    _output_fakes,
    _parse_addr_key,
    _parse_range_list,
    _poke_addr_safe,
    _read_raw_counters,
    _reset_fatal_handlers,
    _resolve_lib,
    _run_memory,
    _set_mempolicy,
    _set_simulated_ranges,
    _split_groups,
    _split_list,
    _stable,
    _text,
    _thread_entries,
    _thread_store,
    _to_int_or,
    _to_u64,
    _waitpid,
    dumps_json,
)
from .core.sys import (
    _CPUINFO_FIELDS,
    _asm_read,
    asm_labels,
    cpuinfo,
    hostname,
    is_asm_source as _is_asm_source,
)
from .data import (
    _IDENTITY_COLUMNS,
    _as_records,
    _format_char,
    _order_bench_columns,
    expand_aliases,
)
from .util import (
    _is_file,
    begin_stage,
    end_stage,
    region as _region,
    set_label,
    set_total,
    target_text,
    with_progress,
)

__all__ = [
    "add_param_columns",
    "asm_source_code",
    "asm_source_target",
    "bench_code",
    "bench_snippet",
    "benchmark",
    "check_data",
    "config_param_columns",
    "data_param_columns",
    "data_param_value",
    "format_char_columns",
    "mark_model_chars",
    "normalize_container",
    "parse_code",
    "to_json",
    "validate_spec",
]

_PRIORITY_LEVELS = {
    "lowest": 19,
    "low": 10,
    "normal": 0,
    "high": -10,
    "highest": -20,
}
_BACKENDS = ("loop", "unroll")
_BENCH_CONFIG_KEYS = frozenset(_cfg.benchmark_config().keys())
_VALID_TOP_KEYS = _BENCH_CONFIG_KEYS | frozenset({"arch", "mode"})
_VALID_EXTERNAL_KEYS = frozenset(_cfg.perfconfig_keys("benchmark", "backend.external"))
_VALID_OUTPUT_KEYS = tuple(key for key in _VALID_EXTERNAL_KEYS if key != "lib")
_BACKEND_SETTINGS = tuple(
    key for key in _cfg.perfconfig_keys("benchmark", "backend") if key not in _BACKENDS
)
_BACKEND_SETTING_KEYS = frozenset(_BACKEND_SETTINGS)

_PROBE_GROUP_MIN = 64
_LATENCY_CHAIN = 64
_BINARY_CHAIN = 512
_BINARY_LOW_SIGNAL_THRESHOLD = 10.0
_MIN_GROUP_ITERATIONS = 512
_FUNC_ORDERS = ("original", "random")
_MODES = ("latency", "throughput")
_ADDRESS_OVERRIDE_RE = re.compile(r"^(0x[0-9a-fA-F]+|\d+)$")
_ENTRY_LABELS = frozenset({"main", "_main", "__main", "wmain", "WinMain"})
_VALID_FUNC_KEYS = frozenset(_cfg.perfconfig_keys("benchmark", "func"))
_VALID_CODE_KEYS = frozenset(_cfg.perfconfig_keys("benchmark", "code"))
_VALID_STACK_KEYS = frozenset(_cfg.perfconfig_keys("benchmark", "stack"))
_VALID_HEAP_KEYS = frozenset(_cfg.perfconfig_keys("benchmark", "heap"))
_VALID_ITERATIONS_KEYS = frozenset(
    _cfg.perfconfig_keys("benchmark", "backend.iterations")
)
_BACKEND_OPTION_KEYS = frozenset(
    set(_cfg.perfconfig_keys("benchmark", "backend.loop"))
    | set(_cfg.perfconfig_keys("benchmark", "backend.unroll"))
)
_LIST_TOPS = frozenset({"code", "stack", "heap", "func"})
_THREAD_TOP = "thread"
_LIST_TOP_KEYS = {
    "code": _VALID_CODE_KEYS,
    "stack": _VALID_STACK_KEYS,
    "heap": _VALID_HEAP_KEYS,
    "func": _VALID_FUNC_KEYS,
}
_CACHE_KEYS = ("dcache", "icache", "dtlb", "itlb")
_BRANCH_CHOICES = (
    "predictable",
    "unpredictable",
)
_BENCH_KEEP_META = frozenset({"operations", "threads"})
_COMBINE_META = ("operations", "threads")
_CONTAINER_RR = {}
_STACK_REFRESH_WINDOW = 1024
_STACK_REFRESH_BYTES_MAX = 4 << 20
_REG_LEVEL_WINDOW = 0x1000
_HEAP_RANDOM_LIMIT = 0x1000
_HEAP_SEED_SALT = 0x9E3779B97F4A7C15
_MEASURE_BARRIER_TIMEOUT = 30
_MEASURE_JOIN_TIMEOUT = 3600
_MODEL_COUNT_LIMIT = 16
_ARCH_DEFAULTS = get_arch()
_SAFE_MUTEX_KIND = 16
_SAFE_MUTEX_RECURSIVE = 1
_TARGET_KEYS = frozenset({"file", "symbol", "region", "asm"})
_ISOLATED_PROCESS = False
_BENCH_TRACKER_NAMES = (
    "iterations_tracker",
    "models_tracker",
    "fallback_tracker",
    "slots_out",
)


def parse_code(code):
    if code is None:
        return None, None, None
    if isinstance(code, (list, tuple)):
        parts = list(code)
        if not parts:
            return None, None, None
        if len(parts) > 2:
            raise ValueError(f"invalid target {code!r}; expected FILE or FILE:TARGET")
        file = str(parts[0]).strip()
        if len(parts) == 1:
            return (file or None), None, None
        return (file or None), _region(parts[1]), None
    text = str(code).strip()
    if not text:
        return None, None, None
    file, sep, rest = text.partition(":")
    if not sep:
        return (text, None, None) if _is_file(text) else (None, None, text)
    prefix = file.strip()
    if not prefix:
        return None, _region(rest), None
    if rest[:1].isspace() and not prefix.startswith("~") and not os.path.exists(prefix):
        if get_arch().asm_name_regex().fullmatch(
            prefix
        ) and not prefix.lower().endswith(
            (".out", ".so", ".o", ".a", ".exe", ".elf", ".bin", ".dylib", ".dll")
        ):
            return None, None, text
        if prefix.startswith(".") and os.sep not in prefix:
            return None, None, text
        if "." not in prefix and os.sep not in prefix:
            return None, None, text
    if _is_file(prefix):
        return prefix, _region(rest), None
    if "\n" in text or "," in prefix or "[" in text:
        return None, None, text
    if any(ch.isspace() for ch in prefix):
        return None, None, text
    return prefix, _region(rest), None


def bench_code(raw):
    try:
        return parse_code(raw)
    except ValueError as ex:
        raise SystemExit(str(ex)) from ex


def bench_snippet(raw, file=None, what="setup", noun="benchmark"):
    if raw is None:
        return None
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    names = []
    for value in values:
        other, target, asm = bench_code(value)
        if other is not None:
            if file is None:
                raise SystemExit(
                    f"{what} {value!r} names a file, but the {noun} is a snippet"
                )
            if other != file:
                raise SystemExit(f"{what} {value!r} must be a symbol of {file!r}")
        name = target if target is not None else asm
        if name is not None:
            names.append(name)
    return names or None


def normalize_container(key, value):
    if value is None:
        return None
    if key == _THREAD_TOP:
        if isinstance(value, dict):
            return [[dict(value)]]
        if isinstance(value, (list, tuple)):
            items = list(value)
            if items and all(isinstance(v, dict) for v in items):
                return [[dict(v)] for v in items]
            return [
                [dict(t) if isinstance(t, dict) else t for t in group]
                if isinstance(group, (list, tuple))
                else group
                for group in items
            ]
        return value
    if isinstance(value, (list, tuple)):
        return [dict(v) if isinstance(v, dict) else _list_entry(key, v) for v in value]
    return [_list_entry(key, value)]


def _data_param_columns_impl(data, pinned, include_mem):
    cols = {}

    canon_regs = {}
    for reg, val in ((data or {}).get("regs") or {}).items():
        v = _param_columns_value(val)
        if v is None:
            continue
        if _is_scratch_value(val):
            continue
        canon = _canonical_data_reg_key(reg)
        canon_regs[canon] = v
    for reg, v in canon_regs.items():
        cols[f"data.{reg}"] = v
    if include_mem:
        mem = (data or {}).get("mem") or {}
        for addr, val in mem.items():
            v = _param_columns_value(val)
            if v is None:
                continue
            if _hidden_heap_addr(data, addr, pinned):
                continue

            if f"data.{addr}" not in cols:
                cols[f"data.{addr}"] = v
    return cols


@functools.cache
def _data_param_columns_entry(arg):
    data, pinned, include_mem = arg.take()
    return _data_param_columns_impl(data, pinned, include_mem)


def data_param_columns(data, include_mem=True):
    pinned = _pinned_mem(data)
    try:
        key = (_stable(data), tuple(sorted(pinned)), bool(include_mem))
        hash(key)
    except Exception:
        key = None
    if key is None:
        return _data_param_columns_impl(data, pinned, bool(include_mem))
    entry = _data_param_columns_entry(
        _CacheEntryArg(key, (data, pinned, bool(include_mem)))
    )
    return _copy_columns(entry)


data_param_columns.cache_clear = _data_param_columns_entry.cache_clear
data_param_columns.cache_info = _data_param_columns_entry.cache_info


def data_param_value(data, key):
    if not isinstance(key, str) or not key.startswith("data."):
        return None
    rest = key[len("data.") :]
    if (
        rest.startswith("regs.")
        or rest.startswith("mem.")
        or rest.startswith("memory.")
    ):
        return None
    regs = (data or {}).get("regs") or {}
    index = {}
    for k, v in regs.items():
        if v is None:
            continue
        canon = _canonical_data_reg_key(k)
        index[canon] = v
    try:
        canon = _canonical_data_reg_key(rest)
    except Exception:
        canon = rest
    for cand in (canon, rest):
        if cand in index:
            v = _first_scalar(index[cand])
            return v
    mem = (data or {}).get("mem") or {}
    if rest in mem:
        return _first_scalar(mem[rest])
    return None


def _config_param_columns_impl(config):
    resolved = resolve_config(config, _config_output_resolvers())
    flat = normalize_config(resolved)
    return {
        f"config.{k}": v
        for k, v in flat.items()
        if k != "backend" and not str(k).startswith("backend.")
    }


@functools.cache
def _config_param_columns_entry(arg):
    config = arg.take()
    return _config_param_columns_impl(config)


def config_param_columns(config):
    try:
        key = _stable(config)
        hash(key)
    except Exception:
        key = None
    if key is None:
        return _config_param_columns_impl(config)
    return _copy_columns(_config_param_columns_entry(_CacheEntryArg(key, config)))


config_param_columns.cache_clear = _config_param_columns_entry.cache_clear
config_param_columns.cache_info = _config_param_columns_entry.cache_info


def validate_spec(config, allow_mode=True):
    if not isinstance(config, dict):
        raise ValueError(f"config must be a dict, got {config!r}")
    valid = _VALID_TOP_KEYS if allow_mode else _BENCH_CONFIG_KEYS
    for key in config:
        if key == "data":
            raise ValueError(
                "config must not contain 'data'; pass data separately via data={...}"
            )

        if key not in valid:
            raise ValueError(
                f"unknown config key {key!r}; expected one of "
                f"{', '.join(sorted(valid))}"
            )
    _mca._validate_explore(config)
    arch_value = config.get("arch")
    if arch_value is not None:
        for item in _nonempty_values("arch", arch_value):
            if not isinstance(item, str) or not item.strip():
                raise ValueError(
                    f"arch must be 'native' or an explicit target, got {item!r}"
                )
            if item.strip().lower() in ("auto", "host"):
                raise ValueError(
                    f"arch must be 'native' or an explicit target, got {item!r}; "
                    "use 'native' for the host architecture"
                )
    if config.get("thread") is not None:
        _validate_thread_top(config["thread"])
    for key in _LIST_TOPS:
        value = config.get(key, None)
        if value is None:
            continue
        if isinstance(value, list):
            _validate_list_top(key, value)
        else:
            _validate_list_one(key, value)
    for cache_key in _CACHE_KEYS:
        _validate_cache_key(config, cache_key)
    _validate_lib(config)
    _validate_backend(config)
    branch = config.get("branch", None)
    if branch is not None and not isinstance(branch, (list, str, bool, dict)):
        raise ValueError(
            f"branch config must be a list of alternatives, a single value, "
            f"or a per-address dict, got {branch!r}"
        )

    def _require_alternatives(path, value):
        if isinstance(value, list) and not value:
            raise ValueError(
                f"config {path} must be a non-empty list of alternatives, got {value!r}"
            )

    for key, value in config.items():
        if key in _LIST_TOPS and isinstance(value, list):
            for i, entry in enumerate(value):
                if isinstance(entry, dict):
                    for sub, sv in entry.items():
                        if isinstance(sv, (list, tuple)):
                            raise ValueError(
                                f"config {key}[{i}].{sub} must be a single value, "
                                f"got {sv!r}; sweep via multiple {key} "
                                "alternatives instead"
                            )
        else:
            _require_alternatives(key, value)

    if config.get("branch") is not None:
        alts = (
            config["branch"]
            if isinstance(config["branch"], list)
            else [config["branch"]]
        )
        for v in alts:
            if isinstance(v, str):
                if _branch_value(v) is None:
                    choices = ", ".join(_BRANCH_CHOICES)
                    raise ValueError(
                        f"branch prediction must be one of {choices}, got {v!r}"
                    )
            elif isinstance(v, bool):
                continue
            elif isinstance(v, dict):
                for combo in _expand_config_spec({"branch": v}):
                    _branch_config(combo)
            else:
                raise ValueError(
                    f"branch config elements must be a string, bool, or dict, got {v!r}"
                )
    return config


def asm_source_target(target):
    if target is None:
        return ""
    if isinstance(target, (list, tuple)):
        parts = [str(part).strip() for part in target]
        if len(parts) == 1:
            return parts[0]
        if len(parts) == 2 and all(parts):
            return f"{parts[0]}..{parts[1]}"
        return ""
    return str(target).strip()


def asm_source_code(file, target):
    if not file or not _is_asm_source(file):
        return None
    try:
        code = _asm_region(file, target)
    except Exception:
        return None
    arch = get_arch()
    try:
        if not arch.assemble(arch.normalize_asm(f"{code};"), arch._SETUP_BASE):
            return None
    except Exception:
        return None
    return code


def check_data(data, arch=None):
    if arch is None:
        arch = get_arch()
    reserved = getattr(arch, "_HARNESS_RESERVED_REGS", ()) or ()
    harness = getattr(arch, "_HARNESS_REGS", ()) or ()
    for reg, value in ((data or {}).get("regs") or {}).items():
        try:
            canon = arch.canonical_data_reg(reg)
        except Exception:
            canon = str(reg).strip().lower()
        try:
            canon = arch.canonical_register(canon)
        except Exception:
            pass
        if canon in reserved:
            raise ValueError(
                f"data register {reg!r} is reserved by the measurement harness "
                f"({', '.join(reserved)}): the loop counter, "
                "its cursors, the stack and the instruction pointer drive the "
                "harness, so writing them would corrupt the measurement"
            )
        if canon in (harness or set()) and isinstance(value, (list, tuple)):
            raise ValueError(
                f"data register {reg!r} is used by the measurement harness "
                "to hold timing baselines, so a per-iteration list would be "
                "silently truncated to its first value; pass a scalar or pick "
                "a different register"
            )
    return data


@with_progress(None, "benchmark")
def benchmark(
    target=None,
    name=None,
    *,
    mode=None,
    config=None,
    data=None,
    event=None,
    setup=None,
    teardown=None,
    argv=None,
    env=None,
    backend=None,
    debug=False,
    quiet=False,  # pylint: disable=unused-argument
):
    if config is None:
        config = {}
    elif isinstance(config, dict):
        backend_cfg = config.get("backend")
        if isinstance(backend_cfg, dict) and "seed" in backend_cfg:
            seed = backend_cfg.get("seed")
            if seed is None:
                config = {**config, "backend": {**backend_cfg, "seed": 0}}
            elif _is_random_seed(seed):
                config = {
                    **config,
                    "backend": {**backend_cfg, "seed": _generate_seed()},
                }
    if isinstance(config, dict) and "mode" in config:
        raise ValueError(
            "config key 'mode' is analyze-only; use mode=... for benchmark"
        )
    file, resolved_target, code, name, _raw = _resolve_target(target, name)
    call_file = file
    if file:
        try:
            call_file = resolve_exec(file)
        except Exception:
            call_file = file

    if mode is None:
        mode = _cfg.perfconfig_list("benchmark", "mode")
    modes = _modes(mode)
    if event is None:
        event = _cfg.event_defaults("benchmark")

    if backend is None and isinstance(config, dict):
        backend = _backend_mode_map(config.get("backend"))

    events = _normalize_groups(event)

    spec, combos = _concrete_configs(config)
    _pin_default_affinity(spec, events)
    simulated_ranges = _set_simulated_ranges(None)
    _memory_reset()
    if debug:
        _debug_json("config spec", spec)
        _debug_json("config combos", combos)
    data = _merge_data(None, data)
    check_data(data)
    argv = _argv_words(file, argv)
    env = _env_words(env)
    _check_argv_regs(data, argv)
    if (
        file
        and resolved_target
        and _is_entry_label(str(resolved_target))
        and not argv
        and not _has_argv_data(data)
    ):
        raise ValueError(
            f"entry point {resolved_target!r} needs concretized arguments: "
            "pass them after '--' (CLI) or argv=[...] (Python), "
            "or explicit --data.rdi/rsi/rdx"
        )
    combos = _mca._prune_for_target(
        file, resolved_target, code, combos, data, setup, debug
    )
    if debug:
        _debug_json("effective config combos", combos)
    frames = []
    frame_combos = []
    per_mode = _mode_backends(backend)
    _total = len(combos) * len(modes)
    _name = str(
        name
        or (resolved_target if isinstance(resolved_target, str) else None)
        or target_text(resolved_target)
        or code
        or ""
    )
    set_label(_name or ("" if file else "benchmark"), file=file)
    set_total(_total)
    for m in modes:
        begin_stage(m)
        for combo in combos:
            combo, combo_backend = _resolve_combo_backend(combo, m, backend, per_mode)

            def _measure(
                input_data,
                mode_name=m,
                combo_config=combo,
                backend_name=combo_backend,
            ):
                return _bench_one(
                    file=file,
                    target=resolved_target,
                    code=code,
                    name=name,
                    mode=mode_name,
                    config=copy.deepcopy(combo_config),
                    data=input_data,
                    event=events,
                    setup=setup,
                    teardown=teardown,
                    argv=argv,
                    env=env,
                    backend=backend_name,
                    debug=debug,
                    simulated_ranges=simulated_ranges,
                )

            try:
                df = _measure(data)
            except ValueError as ex:
                if (data.get("regs") or data.get("mem")) or not _is_harness_fault(ex):
                    raise
                call_addr = host_symbol(call_file, resolved_target)
                safe = _safe_inputs(call_addr, None, combo) if call_addr else None
                if safe is None:
                    raise
                df = _measure(_merge_data(None, safe))
            frames.append(df)
            frame_combos.append(combo)
            end_stage()
    if not frames:
        raise ValueError("config expands to no combinations")

    tagged = []
    for combo, df in zip(frame_combos, frames):
        resolved = (getattr(df, "attrs", {}) or {}).get("config")
        df = _tag_config_columns(df, resolved if isinstance(resolved, dict) else combo)
        try:
            filtered = _filter_bench_columns(df)
            try:
                filtered.attrs.update(getattr(df, "attrs", {}) or {})
            except Exception:
                pass
            tagged.append(filtered)
        except Exception:
            tagged.append(df)
    frames = tagged
    if len(frames) == 1:
        try:
            df = _order_bench_columns(frames[0])
        except Exception:
            df = frames[0]
        return _benchmark_frame(df)

    df = pd.concat(frames, axis=0)
    first = frames[0]
    _attrs = (
        "info",
        "file",
        "data",
        "data_chars",
        "code",
        "state",
        "distribution",
        "argv",
        "env",
    )
    for attr in _attrs:
        if attr in first.attrs:
            df.attrs[attr] = first.attrs[attr]
    frame_data = first.attrs.get("data", data)
    spec = resolve_config(spec, _config_output_resolvers(frame_data))
    df.attrs["config"] = spec
    try:
        binary = first.attrs.get("info", {}).get("binary")
    except Exception:
        binary = None
    try:
        df.attrs["id"] = _id_hash(frame_data, spec, binary)
    except Exception:
        pass
    try:
        df = _order_bench_columns(df)
    except Exception:
        pass
    return _benchmark_frame(df)


def to_json(df, indent=4):
    env = _record_envelope(df)
    return dumps_json(env, indent=indent)


def add_param_columns(df, data):
    if df is None or getattr(df, "empty", False):
        return df
    try:
        cols = data_param_columns(data)
    except Exception:
        return df
    new_cols = {c: v for c, v in cols.items() if c not in df.columns}
    if not new_cols:
        try:
            return _order_bench_columns(df)
        except Exception:
            return df
    try:
        const = pd.DataFrame(
            {
                c: pd.Series(
                    [v] * len(df)
                    if isinstance(v, (str, int, float, bool, type(None)))
                    else [copy.deepcopy(v) for _ in range(len(df))],
                    index=df.index,
                )
                for c, v in new_cols.items()
            }
        )
        if len(const.columns):
            _ended = pd.concat([df, const], axis=1)
            if len(_ended) == len(df):
                df = _ended
            else:
                for c in list(const.columns):
                    try:
                        df[c] = const[c]
                    except Exception:
                        continue
    except Exception:  # pragma: no cover
        for col, val in new_cols.items():
            try:
                df[col] = val
            except Exception:
                continue
    try:
        df = _order_bench_columns(df)
    except Exception:
        pass
    return df


def mark_model_chars(data, models, label):
    if not data or not _is_char_target(label):
        return data
    try:
        stack_base = int(getattr(get_arch(), "_STACK_ADDR", _ARCH_DEFAULTS._STACK_ADDR))
    except (TypeError, ValueError):
        stack_base = _ARCH_DEFAULTS._STACK_ADDR
    try:
        min_addr = _min_mmap_addr()
    except Exception:
        min_addr = 0
    widths = {}
    for group in models or ():
        for model in group or ():
            for addr, length, _value in list((model or {}).get("reads") or ()) + list(
                (model or {}).get("writes") or ()
            ):
                try:
                    address = int(addr)
                    length = int(length)
                except (TypeError, ValueError):
                    continue
                if address < min_addr or address >= stack_base:
                    continue
                if length <= 0:
                    continue
                key = f"0x{address:x}"
                widths[key] = max(widths.get(key, 0), min(length, 0x1000))
    if not widths:
        return data
    chars = set(data.get("chars") or ())
    for key, width in widths.items():
        try:
            address = int(key, 0)
        except (TypeError, ValueError):
            continue
        chars.update(range(address, address + width))
    data["chars"] = sorted(chars)
    data["char_widths"] = widths
    return data


def format_char_columns(df, data):
    if df is None or getattr(df, "empty", True):
        return df
    chars = set()
    for value in (data or {}).get("chars") or ():
        try:
            chars.add(int(value))
        except (TypeError, ValueError):
            continue
    if not chars:
        return df
    for column in list(df.columns):
        text = str(column)
        if not text.startswith("data."):
            continue
        try:
            address = int(text[len("data.") :], 0)
        except (TypeError, ValueError):
            continue
        if address not in chars:
            continue
        try:
            df[column] = df[column].map(_format_char)
        except Exception:  # pragma: no cover
            df[column] = [_format_char(value) for value in df[column]]
    return df


def _project_cache_id(file, config):
    container = config or {}
    try:
        stamp = _exec_stamp(str(file))
    except (OSError, TypeError, ValueError):
        stamp = None
    outputs = (_fake_stdout(config), _fake_stderr(config))
    return (
        str(file),
        stamp,
        _resolve_lib(config),
        _entry_signature("stack", container.get("stack")),
        _entry_signature("func", container.get("func")),
        _config_seed_int(config),
        outputs,
    )


def _project_pattern(target):
    if target is None:
        return None
    if isinstance(target, (list, tuple)):
        return _normalize_target(target)
    name = str(target).strip()
    return name or None


@functools.cache
def _bench_project_entry(arg):
    file, config, stack, func, target = arg.take()
    import angr

    resolved = resolve_exec(file)
    project = None
    funcs = prototypes = None
    use_libs = _resolve_lib(config)
    pattern = _project_pattern(target)
    if use_libs and pattern:
        probe = angr.Project(
            resolved,
            auto_load_libs=False,
            load_debug_info=False,
        )
        try:
            probe_funcs, probe_prototypes = functions(probe)
            matched = list(resolve_targets(probe, pattern, probe_funcs))
            if len(matched) == 1:
                _label, start, end = matched[0]
                features = get_arch(probe).range_features(probe, start, end)
                if not features.get("calls"):
                    project = probe
                funcs, prototypes = probe_funcs, probe_prototypes
        except Exception:
            project = None
    if project is None:
        project = angr.Project(
            resolved,
            auto_load_libs=use_libs,
            load_debug_info=False,
        )
        if funcs is None:
            funcs, prototypes = functions(project)
    obj = Elf(project.loader)
    obj.requested = file
    obj.map_elf()
    obj.setup_stack(
        size=stack["size"],
        align=stack["align"],
        seed=_config_seed_int(config),
    )

    if func["order"] == _FUNC_ORDERS[1]:
        obj.randomize_layout(
            dict(funcs),
            seed=_config_seed_int(config),
            align=func["align"],
        )

    try:
        obj.run_initializers(output=_output_fakes(config))
    except Exception as ex:
        _debug_log(f"ELF initializers failed for {file!r}: {ex!r}")

    return project, obj, funcs, prototypes


@_locked
def _bench_project(file, config, stack, func, target=None):
    pattern = _project_pattern(target)
    key = (
        *_project_cache_id(file, config),
        _stable(stack),
        _stable(func),
        pattern,
    )
    return _bench_project_entry(
        _CacheEntryArg(key, (file, config, stack, func, target))
    )


_bench_project.cache_clear = _bench_project_entry.cache_clear
_bench_project.cache_info = _bench_project_entry.cache_info


def _setup_names(setup):
    names = setup if isinstance(setup, (list, tuple)) else [setup]
    return [str(name).strip() for name in (names or ()) if name and str(name).strip()]


def _angr_symbol_addr(project, obj, name):
    candidates = [str(name).strip()]
    try:
        raw = obj.raw_symbol(name)
    except Exception:
        raw = None
    if raw and raw not in candidates:
        candidates.append(raw)
    for candidate in candidates:
        try:
            sym = project.loader.find_symbol(candidate)
        except Exception:
            sym = None
        if sym is not None:
            try:
                return int(sym.rebased_addr)
            except Exception:
                continue
    return None


def _call_seq_asm(obj, arch, names):
    return "\n".join(arch.call_seq_asm(obj.get_symbol(name)) for name in names)


def _left_align_asm(text):
    out = []
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            out.append("")
        else:
            out.append(line.lstrip())
    if not out:
        return ""
    return "\n".join(out) + "\n"


def _stack_entry(spec):
    stack = (spec or {}).get("stack") or {}
    if isinstance(stack, (list, tuple)):
        stack = next((entry for entry in stack if isinstance(entry, dict)), {})
    return stack if isinstance(stack, dict) else {}


def _stack_size(spec):
    value = _stack_entry(spec).get("size")
    if value is None:
        return _cfg.default_stack_size()
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().lower() == "auto":
        return None
    try:
        size = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return None
    return size if size > 0 else None


def _stack_align(spec):
    value = _stack_entry(spec).get("align")
    try:
        return _resolve_stack_align(value)
    except (TypeError, ValueError):
        return _native_align("stack")


def _is_mem_addr_key(key):
    try:
        int(_parse_addr_key(key)[0], 0)
        return True
    except (TypeError, ValueError):
        return False


def _thread_cfg(config):
    thread = (config or {}).get("thread", None)
    if thread is None:
        return {}
    entries = _thread_entries(thread)
    if not entries:
        return {}
    return entries[0]


def _thread_group(config):
    thread = (config or {}).get("thread", None)
    if thread is None:
        return [{}]
    entries = _thread_entries(thread)
    return entries or [{}]


def _affinity_spec(config):
    return _thread_cfg(config).get("affinity", None)


def _priority_spec(config):
    return _thread_cfg(config).get("priority", None)


def _numa_spec(config):
    return _thread_cfg(config).get("numa", None)


def _parse_affinity(spec):
    if spec is None:
        return None
    if isinstance(spec, bool):
        raise ValueError(
            f"unknown affinity {spec!r}; expected a cpu id or a list like [0, 1]"
        )
    if isinstance(spec, str):
        s = spec.strip()
        if s.lower() in ("", "none", "off", "false", "default"):
            return None
        cpus = _parse_range_list(
            s,
            err=(
                f"unknown affinity {spec!r}; expected a cpu id, "
                "a list like [0, 1], or a taskset string like '0,1'"
            ),
        )
        return sorted(cpus) if cpus else None
    if isinstance(spec, numbers.Integral):
        return [int(spec)]
    if isinstance(spec, (list, tuple, set)):
        try:
            cpus = sorted({int(c, 0) if isinstance(c, str) else int(c) for c in spec})
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"unknown affinity {spec!r}; expected a cpu id or a list like [0, 1]"
            ) from exc
        if not cpus:
            return None
        return cpus
    raise ValueError(
        f"unknown affinity {spec!r}; expected a cpu id or a list like [0, 1]"
    )


@contextlib.contextmanager
def _affinity_guard(config):
    cpus = _parse_affinity(_affinity_spec(config))
    if cpus is None:
        yield
        return
    with _PLACEMENT_LOCK:
        try:
            old = sorted(os.sched_getaffinity(0))
        except OSError:
            old = None
        if old is not None:
            try:
                os.sched_setaffinity(0, set(cpus))
            except OSError as ex:
                warnings.warn(f"failed to set affinity to {cpus}: {ex}")
                old = None
    if old is None:
        yield
        return
    try:
        yield
    finally:
        with _PLACEMENT_LOCK:
            try:
                os.sched_setaffinity(0, set(old))
            except OSError:
                pass


def _parse_priority(spec):
    if spec is None:
        return None
    if isinstance(spec, bool):
        raise ValueError(f"priority must be an integer nice value, got {spec!r}")
    if isinstance(spec, numbers.Integral):
        return int(spec)
    if isinstance(spec, float):
        try:
            return int(spec)
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"priority must be an integer nice value, got {spec!r}"
            ) from e
    if isinstance(spec, str):
        s = spec.strip()
        if s.lower() in ("", "none", "default"):
            return None
        level = _PRIORITY_LEVELS.get(s.lower())
        if level is not None:
            return level
        try:
            return int(s, 0)
        except ValueError as exc:
            raise ValueError(
                f"unknown priority {spec!r}; expected an integer nice value like "
                "1 or -5, or a level like 'lowest', 'low', 'normal', 'high', 'highest'"
            ) from exc
    raise ValueError(
        f"unknown priority {spec!r}; expected an integer nice value like "
        "1 or -5, or a level like 'lowest', 'low', 'normal', 'high', 'highest'"
    )


@contextlib.contextmanager
def _priority_guard(config):
    nice = _parse_priority(_priority_spec(config))
    if nice is None:
        yield
        return
    with _PLACEMENT_LOCK:
        old_nice = None
        try:
            old_nice = os.getpriority(os.PRIO_PROCESS, 0)
        except OSError:
            old_nice = None
        try:
            os.setpriority(os.PRIO_PROCESS, 0, int(nice))
        except OSError as ex:
            try:
                warnings.warn(f"failed to set nice to {nice}: {ex}")
            except Exception:
                pass
    try:
        yield
    finally:
        with _PLACEMENT_LOCK:
            if old_nice is not None:
                try:
                    os.setpriority(os.PRIO_PROCESS, 0, int(old_nice))
                except OSError:
                    pass


def _parse_numa(spec):
    if spec is None:
        return None
    if isinstance(spec, str):
        s = spec.strip()
        if s.lower() in ("", "none", "off", "false", "default"):
            return None
        try:
            spec = int(s, 0)
        except ValueError as e:
            raise ValueError(
                f"unknown numa {spec!r}; expected a node id like 0 or 1"
            ) from e
    if isinstance(spec, numbers.Integral) and not isinstance(spec, bool):
        node = int(spec)
        if node < 0:
            raise ValueError(f"numa node must be >= 0, got {spec!r}")
        return node
    raise ValueError(f"unknown numa {spec!r}; expected a node id like 0 or 1")


@contextlib.contextmanager
def _numa_guard(config):
    node = _parse_numa(_numa_spec(config))
    if node is None:
        yield
        return
    nodes = _numa_nodes()
    if nodes and node not in nodes:
        warnings.warn(
            f"numa node {node} is not online (have {', '.join(str(n) for n in nodes)})"
        )
        yield
        return
    if len(nodes) == 1:
        yield
        return
    with _PLACEMENT_LOCK:
        try:
            old_mode = _get_mempolicy()
        except OSError:
            old_mode = _MPOL_DEFAULT
        try:
            if _set_mempolicy(_MPOL_BIND, node) != 0:
                raise OSError(ctypes.get_errno(), "set_mempolicy failed")
        except OSError as ex:
            warnings.warn(f"failed to bind memory to numa node {node}: {ex}")
            old_mode = None
    if old_mode is None:
        yield
        return
    try:
        yield
    finally:
        with _PLACEMENT_LOCK:
            if _set_mempolicy(old_mode) != 0:
                warnings.warn(
                    f"failed to restore the numa memory policy to mode {old_mode}; "
                    "the process stays bound to node "
                    f"{node} for the rest of this run"
                )


def _validate_lib(config):
    external = _backend_setting(config, "external", None)
    if external is None:
        return
    if not isinstance(external, dict):
        raise ValueError(
            f"unknown backend.external config {external!r}; expected a dict like "
            "{'lib': False, 'stdout': False, 'stderr': False}"
        )
    for key in external:
        if key not in _VALID_EXTERNAL_KEYS:
            raise ValueError(
                f"unknown backend.external key {key!r}; expected one of "
                f"{', '.join(sorted(_VALID_EXTERNAL_KEYS))}"
            )
    for key in ("lib",) + _VALID_OUTPUT_KEYS:
        spec = external.get(key)
        if spec is None:
            continue
        for value in _nonempty_values(f"backend.external.{key}", spec):
            if isinstance(value, (bool, int, str)):
                continue
            if key == "lib":
                raise ValueError(
                    f"unknown backend.external.lib config {value!r}; expected a "
                    "boolean (True loads shared libraries, False fakes them)"
                )
            raise ValueError(
                f"unknown backend.external.{key} config {value!r}; expected a "
                f"boolean (False fakes {key}, True lets the target write to it)"
            )


def _nonempty_values(path, value):
    values = list(value) if isinstance(value, (list, tuple)) else [value]
    if not values:
        raise ValueError(
            f"config {path} must be a non-empty list of alternatives, got {value!r}"
        )
    return values


def _canonical_data_reg_key(key):
    return get_arch().canonical_data_reg(key)


def _canonical_arg_reg(key, arch=None):
    if arch is None:
        arch = get_arch()
    try:
        canon = arch.canonical_data_reg(key)
    except Exception:
        canon = str(key).strip().lower()
    try:
        canon = arch.canonical_register(canon)
    except Exception:
        pass
    return canon


def _has_full_arg_reg(data, arch=None):
    if arch is None:
        arch = get_arch()
    try:
        arg_regs = set(getattr(arch, "_ARG_REGS", ()) or ())
    except Exception:
        return False
    for key in (data or {}).get("regs") or {}:
        raw = str(key).strip().lower()
        if raw in arg_regs:
            return True
        try:
            if arch.canonical_data_reg(key) in arg_regs:
                return True
        except Exception:
            continue
    return False


def _normalize_data_regs(regs):
    out = {}
    for key, val in (regs or {}).items():
        canon = _canonical_data_reg_key(key)
        if isinstance(val, (list, tuple)):
            out[canon] = [_to_u64(x) for x in val]
        else:
            try:
                ival = int(val, 0) if isinstance(val, str) else int(val)
            except (TypeError, ValueError):
                continue
            out[canon] = ival & 0xFFFFFFFFFFFFFFFF
    return out


def _first_scalar(val):
    if isinstance(val, (list, tuple)):
        val = val[0] if val else None
    return _to_int_or(val, None)


def _copy_columns(cols):
    return copy.deepcopy(cols)


def _validate_cache_key(config, key):
    value = config.get(key, None)
    if value is None:
        return
    if isinstance(value, bool) or (
        isinstance(value, list) and any(isinstance(v, bool) for v in value)
    ):
        raise ValueError(
            f"unknown {key} config {value!r}; expected a shortcut like 'hot'/'cold' "
            f"or a dict like {{'{key}': {{'hit_rate': 100}}}} or a list of "
            "alternatives"
        )
    if value is not None and not isinstance(value, (str, dict, list, int, float)):
        raise ValueError(
            f"unknown {key} config {value!r}; expected a shortcut like 'hot'/'cold' "
            f"or a dict like {{'{key}': {{'hit_rate': 100}}}} or a list of "
            "alternatives"
        )
    arch = get_arch()
    validate = getattr(arch, "validate_cache_key", None)
    if validate is None:
        return
    for entry in value if isinstance(value, list) else [value]:
        validate(key, entry)
    resolvers = {
        "dcache": getattr(arch, "data_cache_levels", None),
        "icache": getattr(arch, "instruction_cache_levels", None),
        "dtlb": getattr(arch, "data_tlb_levels", None),
        "itlb": getattr(arch, "instruction_tlb_levels", None),
    }
    resolve = resolvers.get(key)
    if resolve is None:
        return
    for entry in value if isinstance(value, list) else [value]:
        if isinstance(entry, str):
            resolve({key: entry})


def _validate_int_value(path, value, minimum=1):
    for item in _nonempty_values(path, value):
        try:
            number = int(item)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{path} must be an integer, got {item!r}") from e
        if number < minimum:
            raise ValueError(f"{path} must be >= {minimum}, got {item!r}")


def _validate_positive_number(path, value):
    for item in _nonempty_values(path, value):
        try:
            number = float(item)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{path} must be a number, got {item!r}") from e
        if math.isnan(number) or number <= 0:
            raise ValueError(f"{path} must be > 0, got {item!r}")


def _validate_iterations_value(value, path="iterations"):
    if isinstance(value, (list, tuple)):
        raise ValueError(
            f"config {path} is a single value, got {value!r} (do not wrap it in a list)"
        )
    if value is None:
        return
    if isinstance(value, dict):
        for key in value:
            if key not in _VALID_ITERATIONS_KEYS:
                raise ValueError(
                    f"unknown {path} key {key!r}; expected one of "
                    f"{', '.join(sorted(_VALID_ITERATIONS_KEYS))}"
                )
        for sub in ("min", "max"):
            sub_value = value.get(sub)
            if sub_value is None:
                continue
            values = sub_value if isinstance(sub_value, (list, tuple)) else [sub_value]
            if isinstance(sub_value, (list, tuple)) and not values:
                raise ValueError(
                    f"{path}.{sub} must be a non-empty list of alternatives, "
                    f"got {sub_value!r}"
                )
            for item in values:
                try:
                    iv = int(item)
                except (TypeError, ValueError) as e:
                    raise ValueError(
                        f"{path}.{sub} must be an integer, got {sub_value!r}"
                    ) from e
                if iv < 1:
                    raise ValueError(f"{path}.{sub} must be >= 1, got {sub_value!r}")
        lo, hi = value.get("min"), value.get("max")
        if (
            lo is not None
            and hi is not None
            and not isinstance(lo, (list, tuple))
            and not isinstance(hi, (list, tuple))
            and int(lo) > int(hi)
        ):
            raise ValueError(f"{path}.min ({lo!r}) must be <= {path}.max ({hi!r})")
        return
    try:
        iv = int(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{path} must be an integer, got {value!r}") from e
    if iv < 1:
        raise ValueError(f"{path} must be >= 1, got {value!r}")


def _validate_backend_setting(name, value):
    path = f"backend.{name}"
    if name == "explore":
        if not isinstance(value, dict):
            raise ValueError(f"config backend.explore must be a dict, got {value!r}")
        _mca._validate_explore({"backend": {"explore": value}})
        return
    if name == "iterations":
        _validate_iterations_value(value, path)
        return
    if name == "external":
        _validate_lib({"backend": {"external": value}})
        return
    _validate_scalar_key(name, value, path)


def _validate_backend(config):
    backend = (config or {}).get("backend")
    if backend is None:
        return
    if isinstance(backend, (list, tuple)):
        for entry in _nonempty_values("backend", backend):
            _validate_backend({"backend": entry})
        return
    if isinstance(backend, str):
        if backend not in _BACKENDS:
            raise ValueError(
                f"unknown backend {backend!r}; expected one of {', '.join(_BACKENDS)}"
            )
        return
    if not isinstance(backend, dict):
        raise ValueError(
            f"unknown backend config {backend!r}; expected 'loop' or 'unroll', or a "
            "dict like {'unroll': {'count': 5}}"
        )
    if any(key in _MODES for key in backend):
        if set(backend) - set(_MODES) - _BACKEND_SETTING_KEYS:
            raise ValueError(
                "config backend map must contain only mode names "
                f"({', '.join(_MODES)}) or settings "
                f"({', '.join(sorted(_BACKEND_SETTING_KEYS))}), "
                f"got {sorted(backend)}"
            )
        for mode, name in backend.items():
            if mode in _BACKEND_SETTING_KEYS:
                _validate_backend_setting(mode, name)
                continue
            if name not in _BACKENDS:
                raise ValueError(
                    f"unknown backend {name!r} for mode {mode!r}; "
                    f"expected one of {', '.join(_BACKENDS)}"
                )
        return
    for name, opts in backend.items():
        if name in _BACKEND_SETTING_KEYS:
            _validate_backend_setting(name, opts)
            continue
        if name not in _BACKENDS:
            raise ValueError(
                f"unknown backend {name!r}; expected one of {', '.join(_BACKENDS)} "
                f"or {', '.join(sorted(_BACKEND_SETTING_KEYS))}"
            )
        if opts is None:
            continue
        if not isinstance(opts, dict):
            raise ValueError(
                f"unknown backend.{name} config {opts!r}; expected a dict like "
                "{'probes': 3, 'target': 0.01}"
            )
        for key in opts:
            if key not in _BACKEND_OPTION_KEYS:
                raise ValueError(
                    f"unknown backend.{name} key {key!r}; expected one of "
                    f"{', '.join(sorted(_BACKEND_OPTION_KEYS))}"
                )
        for opt in ("probes", "runs", "count"):
            if opts.get(opt) is not None:
                _validate_int_value(f"backend.{name}.{opt}", opts[opt])
        if opts.get("target") is not None:
            _validate_positive_number(f"backend.{name}.target", opts["target"])


def _list_entry(key, value):
    if isinstance(value, dict):
        return dict(value)
    if key == "func" and isinstance(value, str):
        return {"order": value}
    if key == "code" and isinstance(value, (int, str)) and not isinstance(value, bool):
        return {"align": value}
    return value


def _check_list_entry(key, entry):
    if not isinstance(entry, dict):
        raise ValueError(
            f"config {key} alternatives must be dicts, got {entry!r}; expected "
            f"a list like {_cfg.list_hint(key)}"
        )
    valid = _LIST_TOP_KEYS[key]
    for name in entry:
        if name not in valid:
            raise ValueError(
                f"unknown {key} key {name!r}; expected one of "
                f"{', '.join(sorted(valid))}"
            )
    return entry


def _validate_list_entry_values(key, entry):
    for name, value in entry.items():
        if isinstance(value, (list, tuple)):
            raise ValueError(
                f"config {key}.{name} must be a single value, got {value!r}; "
                f"sweep via multiple {key} alternatives instead"
            )
        if name == "size":
            if key == "heap":
                _resolve_heap_size(value)
            else:
                _resolve_stack_size(value)
        elif name == "align":
            if key == "stack":
                _resolve_stack_align(value)
            else:
                _resolve_align_value(value, key)
        elif name == "order":
            _resolve_func_order(value)


def _validate_list_one(key, value):
    entry = _list_entry(key, value)
    if not isinstance(entry, dict):
        raise ValueError(
            f"unknown {key} config {value!r}; expected a list of alternatives "
            f"like {_cfg.list_hint(key)}"
        )
    _check_list_entry(key, entry)
    _validate_list_entry_values(key, entry)


def _validate_list_top(key, value):
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(
            f"unknown {key} config {value!r}; expected a non-empty list of "
            f"alternatives like {_cfg.list_hint(key)}"
        )
    for entry in value:
        _check_list_entry(key, entry)
        _validate_list_entry_values(key, entry)


def _validate_thread_top(value):
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"unknown thread config {value!r}; {_THREAD_HINT}")
    for alt in value:
        if isinstance(alt, dict):
            _check_thread(alt)
            _validate_thread_values(alt)
            continue
        if not isinstance(alt, (list, tuple)) or not alt:
            raise ValueError(f"unknown thread config {value!r}; {_THREAD_HINT}")
        for entry in alt:
            _check_thread(entry)
            _validate_thread_values(entry)


def _validate_thread_values(entry):
    for field in ("affinity", "priority", "numa"):
        if field in entry and entry[field] is None:
            raise ValueError(
                f"thread {field} must be 'none' or an explicit value, got None"
            )
    _parse_affinity(entry.get("affinity"))
    _parse_priority(entry.get("priority"))
    _parse_numa(entry.get("numa"))


def _param_columns_value(val):
    if isinstance(val, (list, tuple)):
        return list(val) or None
    return _to_int_or(val, None)


def _is_scratch_value(value):
    for item in value if isinstance(value, (list, tuple)) else [value]:
        try:
            addr = int(item, 0) if isinstance(item, str) else int(item)
        except (TypeError, ValueError):
            continue
        if (
            _ARCH_DEFAULTS._ASM_SCRATCH_BASE
            <= addr
            < _ARCH_DEFAULTS._ASM_SCRATCH_BASE + 0x100000
        ):
            return True
    return False


def _is_random_seed(value):
    return isinstance(value, str) and value.strip().casefold() == "random"


def _generate_seed():
    try:
        return random.SystemRandom().randint(0, 2**31 - 1)
    except Exception:
        return random.randint(0, 2**31 - 1)


def _backend_setting(config, key, default=None):
    backend = (config or {}).get("backend") if isinstance(config, dict) else None
    if isinstance(backend, dict) and key in backend:
        return backend[key]
    return default


def _set_backend_setting(config, key, value):
    if not isinstance(config, dict):
        return False
    backend = config.get("backend")
    if not isinstance(backend, dict):
        backend = {}
        config["backend"] = backend
    backend[key] = value
    return True


def _config_seed_int(config):
    seed = _backend_setting(config, "seed", None)
    if seed is None:
        return None
    if _is_random_seed(seed):
        return _generate_seed()
    try:
        return int(seed) & 0xFFFFFFFFFFFFFFFF
    except (TypeError, ValueError):
        digest = hashlib.sha256(str(seed).encode()).digest()
        return int.from_bytes(digest[:8], "little")


@_locked
def _apply_seed(config):
    seed_int = _config_seed_int(config)
    if seed_int is None:
        return None
    return seed_int


def _make_rng(config):
    seed_int = _config_seed_int(config)
    if seed_int is None:
        return random.Random()
    return random.Random(seed_int)


def _config_default_leaf(key, leaf):
    try:
        return _cfg.benchmark_entry(key).get(leaf)
    except Exception:
        return None


def _native_align(kind):
    arch = get_arch()
    name = getattr(arch, "__name__", str(arch))
    resolver = getattr(arch, "native_align", None)
    if not callable(resolver):
        raise ValueError(f"architecture {name} has no native {kind} alignment")
    try:
        align = int(resolver(kind))
    except (TypeError, ValueError) as e:
        raise ValueError(f"architecture {name} has no native {kind} alignment") from e
    if align < 1 or (align & (align - 1)):
        raise ValueError(
            f"architecture {name} native {kind} alignment must be a "
            f"power of two >= 1, got {align!r}"
        )
    return align


def _resolve_align_value(value, where):
    if value is None:
        value = _config_default_leaf("code" if where == "code" else "func", "align")
    if where == "code":
        if isinstance(value, str):
            token = value.strip().lower()
            if token == "native":
                return _native_align("code")
            try:
                align = int(value, 0)
            except ValueError as e:
                raise ValueError(
                    f"code align must be 'native' or a power of two >= 1, got {value!r}"
                ) from e
        elif isinstance(value, bool):
            raise ValueError(
                f"code align must be 'native' or a power of two >= 1, got {value!r}"
            )
        else:
            try:
                align = int(value)
            except (TypeError, ValueError) as e:
                raise ValueError(
                    f"code align must be 'native' or a power of two >= 1, got {value!r}"
                ) from e
        if align < 1 or (align & (align - 1)):
            raise ValueError(
                f"code align must be 'native' or a power of two >= 1, got {value!r}"
            )
        return align
    if isinstance(value, bool):
        raise ValueError(f"func align must be a power of two >= 1, got {value!r}")
    if isinstance(value, str):
        token = value.strip().lower()
        if token == "native":
            raise ValueError(f"func align must be a power of two >= 1, got {value!r}")
        try:
            align = int(value, 0)
        except ValueError as e:
            raise ValueError(
                f"func align must be a power of two >= 1, got {value!r}"
            ) from e
    else:
        try:
            align = int(value)
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"func align must be a power of two >= 1, got {value!r}"
            ) from e
    if align < 1 or (align & (align - 1)):
        raise ValueError(f"func align must be a power of two >= 1, got {value!r}")
    return align


def _resolve_stack_size(value):
    if value is None:
        return _cfg.default_stack_size()
    if isinstance(value, bool):
        raise ValueError(f"stack size must be an integer, got {value!r}")
    if isinstance(value, str) and value.strip().lower() == "auto":
        raise ValueError(
            f"stack size must be an integer, got {value!r}; 'auto' is not supported"
        )
    try:
        size = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"stack size must be an integer, got {value!r}") from e
    if size < _MIN_STACK_SIZE:
        raise ValueError(
            f"stack size must be >= {_MIN_STACK_SIZE} bytes, got {value!r}"
        )
    return size


def _resolve_stack_align(value):
    if value is None:
        value = _config_default_leaf("stack", "align")
    if isinstance(value, str):
        token = value.strip().lower()
        if token == "native":
            return _native_align("stack")
        try:
            align = int(value, 0)
        except ValueError as e:
            raise ValueError(
                f"stack align must be 'native' or a power of two >= 1, got {value!r}"
            ) from e
    elif isinstance(value, bool):
        raise ValueError(
            f"stack align must be 'native' or a power of two >= 1, got {value!r}"
        )
    else:
        try:
            align = int(value)
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"stack align must be 'native' or a power of two >= 1, got {value!r}"
            ) from e
    if align < 1 or (align & (align - 1)):
        raise ValueError(
            f"stack align must be 'native' or a power of two >= 1, got {value!r}"
        )
    return align


def _resolve_heap_size(value):
    if value is None:
        value = _config_default_leaf("heap", "size")
    if isinstance(value, str) and value.strip().lower() == "auto":
        return "auto"
    if isinstance(value, bool):
        raise ValueError(f"heap size must be 'auto' or an integer >= 8, got {value!r}")
    try:
        size = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as e:
        raise ValueError(
            f"heap size must be 'auto' or an integer >= 8, got {value!r}"
        ) from e
    if size < 8:
        raise ValueError(f"heap size must be 'auto' or an integer >= 8, got {value!r}")
    return size & ~7


def _entry_alternatives(key, value):
    if value is None:
        return [None]
    if isinstance(value, (list, tuple)):
        if not value:
            raise ValueError(
                f"config {key} must be a non-empty list of alternatives, got {value!r}"
            )
        return list(value)
    return [value]


def _entry(key, value):
    entry = _list_entry(key, value)
    if entry is None:
        return dict(_cfg.benchmark_entry(key))
    if not isinstance(entry, dict):
        raise ValueError(
            f"unknown {key} config {value!r}; expected a dict like "
            f"{_cfg.list_hint(key)}"
        )
    merged = {**_cfg.benchmark_entry(key), **entry}
    _check_list_entry(key, merged)
    return merged


@_locked
def _alternate(values, key, leaf):
    items = list(values)
    if not items:
        raise ValueError(
            f"config {key}.{leaf} must be a non-empty list, got {values!r}"
        )
    slot = _CONTAINER_RR.get((key, leaf), 0)
    _CONTAINER_RR[(key, leaf)] = slot + 1
    return items[slot % len(items)]


def _container(config, key):
    alternatives = _entry_alternatives(key, (config or {}).get(key))
    if len(alternatives) != 1:
        raise ValueError(
            f"config {key} has {len(alternatives)} alternatives here; expand the "
            f"combinations first (e.g. via _expand_config_spec)"
        )
    entry = _entry(key, alternatives[0])
    for leaf in ("align", "size", "order"):
        if leaf in entry and isinstance(entry[leaf], (list, tuple)):
            entry[leaf] = _alternate(entry[leaf], key, leaf)
    if key == "stack":
        entry["size"] = _resolve_stack_size(entry.get("size"))
        entry["align"] = _resolve_stack_align(entry.get("align"))
    elif key == "heap":
        entry["size"] = _resolve_heap_size(entry.get("size"))
    else:
        entry["align"] = _resolve_align_value(entry.get("align"), key)
        if "order" in entry:
            entry["order"] = _resolve_func_order(entry["order"])
    return entry


def _entry_signature(key, value):
    return tuple(_stable(_entry(key, alt)) for alt in _entry_alternatives(key, value))


def _resolve_func_order(value):
    if value is None:
        value = _config_default_leaf("func", "order")
    order = str(value).strip().lower()
    if order not in _FUNC_ORDERS:
        raise ValueError(
            f"unknown func order {order!r}; expected {', '.join(_FUNC_ORDERS)}"
        )
    return order


def _auto_value(value):
    return value is None or (isinstance(value, str) and value.strip().lower() == "auto")


def _heap_output_size(data=None):
    sizes = []
    for value in ((data or {}).get("heap") or {}).values():
        try:
            sizes.append(int(value))
        except (TypeError, ValueError):
            continue
    return max(sizes) if sizes else _HEAP_RANDOM_LIMIT


def _heap_record(heap, key, size):
    try:
        size = int(size)
    except (TypeError, ValueError):
        return
    try:
        current = int(heap.get(key, 0))
    except (TypeError, ValueError):
        current = 0
    if size > current:
        heap[key] = size


def _resolve_output_arch(value):
    text = "" if value is None else str(value).strip()
    target = getattr(get_arch(), "_target_arch", None)
    if not text or text.lower() == "native":
        try:
            resolved = target(None) if callable(target) else None
        except Exception:
            resolved = None
        if resolved:
            return resolved
        try:
            return platform.machine() or "unknown"
        except Exception:
            return "unknown"
    if callable(target):
        try:
            resolved = target(text)
        except Exception:
            resolved = None
        if resolved:
            return resolved
    return text


def _config_output_resolvers(data=None):
    def _heap_size(value):
        if _auto_value(value):
            return _heap_output_size(data)
        return _resolve_heap_size(value)

    return {
        "arch": _resolve_output_arch,
        "code.align": lambda value: _resolve_align_value(value, "code"),
        "func.align": lambda value: _resolve_align_value(value, "func"),
        "func.order": lambda value: _resolve_func_order(
            value if value is not None else _FUNC_ORDERS[0]
        ),
        "heap.size": _heap_size,
        "stack.align": _resolve_stack_align,
        "stack.size": _resolve_stack_size,
    }


def _mem_entries(addr_str, val):
    base_str, is_range = _parse_addr_key(addr_str)
    try:
        base = int(base_str, 0)
    except (TypeError, ValueError):
        return
    if is_range:
        if isinstance(val, (bytes, bytearray)):
            for i, byte in enumerate(bytes(val)):
                yield f"0x{base + i:x}", int(byte) & 0xFF
            return
        if isinstance(val, str):
            for i, byte in enumerate(val.encode()):
                yield f"0x{base + i:x}", int(byte) & 0xFF
            return
        if isinstance(val, (list, tuple)):
            for i, item in enumerate(val):
                value = _to_u64(item)
                if not 0 <= value <= 0xFF:
                    raise ValueError(
                        f"byte range value {item!r} at 0x{base + i:x} "
                        "must be 0..255; use --data[0xADDR]=VALUE for "
                        "wider stores"
                    )
                yield f"0x{base + i:x}", value
        else:
            value = _to_u64(val)
            if not 0 <= value <= 0xFF:
                raise ValueError(
                    f"byte range value {val!r} at 0x{base:x} "
                    "must be 0..255; use --data[0xADDR]=VALUE for "
                    "wider stores"
                )
            yield f"0x{base:x}", value
        return
    if isinstance(val, (list, tuple)):
        yield f"0x{base:x}", [_to_u64(item) for item in val]
    elif isinstance(val, _HeapValue):
        yield f"0x{base:x}", val
    else:
        yield f"0x{base:x}", _to_u64(val)


def _char_range_addrs(addr_str, value):
    base_str, is_range = _parse_addr_key(addr_str)
    if not is_range or not isinstance(value, str):
        return ()
    try:
        base = int(base_str, 0)
    except (TypeError, ValueError):
        return ()
    data = value.encode()
    return tuple(base + index for index in range(len(data)))


def _safe_arg_regs(arch=None):
    if arch is None:
        arch = get_arch()
    try:
        names = list(getattr(arch, "_ARG_REGS", ()) or ())
    except Exception:
        names = list(_ARCH_DEFAULTS._ARG_REGS)
    try:
        harness = set(getattr(arch, "_HARNESS_REGS", ()) or ())
    except Exception:
        harness = set()
    canonical = getattr(arch, "canonical_data_reg", None)
    if canonical is None:
        try:
            canonical = get_arch().canonical_data_reg
        except Exception:
            canonical = None
    out = []
    for name in names:
        try:
            if canonical is not None:
                canon = canonical(name)
            else:
                canon = _canonical_data_reg_key(name)
        except Exception:
            canon = str(name).strip().lower()
        if canon in harness:
            continue
        out.append(canon)
    return out


def _safe_page(index):
    try:
        page_size = int(mmap.PAGESIZE)
    except (TypeError, ValueError):  # pragma: no cover
        page_size = 4096
    base = (_FALLBACK_DATA_BASE + index * _FALLBACK_DATA_STRIDE) & ~(page_size - 1)
    try:
        _map_data_pages({"mem": {f"0x{base:x}": 0}}, strict=True)
        ctypes.memset(base, 0, page_size)
    except Exception:
        return None
    return base


def _safe_candidates(arch=None):
    regs = _safe_arg_regs(arch)
    bases = []
    for index, reg in enumerate(regs):
        base = _safe_page(index)
        bases.append((reg, base))
    out = []
    live = [(reg, base) for reg, base in bases if base is not None]
    for mask in range(1 << len(live)):
        values = {}
        mem = {}
        for reg, _base in bases:
            values[reg] = 0
        for index, (reg, base) in enumerate(live):
            if mask & (1 << index):
                values[reg] = base
                mem[f"0x{base:x}"] = 0
                mem[f"0x{base + _SAFE_MUTEX_KIND:x}"] = _SAFE_MUTEX_RECURSIVE
        out.append({"regs": values, "mem": mem})
    return out


def _trial_safe_inputs(target, data, arch=None, config=None):
    if target is None:
        return False
    if arch is None:
        arch = get_arch()
    try:
        body = arch.call_seq_asm(int(target))
        encoding = _model_probe_asm(
            arch, {"regs": dict((data or {}).get("regs") or {})}, body
        )
        if not encoding:
            return False
        page = _jit_page(encoding, in_use=True)
        try:
            fn = ctypes.CFUNCTYPE(None)(
                ctypes.addressof(ctypes.c_char.from_buffer(page))
            )
            writes = []
            for key, value in ((data or {}).get("mem") or {}).items():
                try:
                    address = int(str(key), 0)
                except (TypeError, ValueError):
                    continue
                if isinstance(value, (list, tuple)):
                    value = value[0] if value else 0
                try:
                    value = int(value, 0) if isinstance(value, str) else int(value)
                except (TypeError, ValueError):
                    continue
                writes.append((address, 8, value & 0xFFFFFFFFFFFFFFFF))
            return _run_once(fn, writes, config)
        finally:
            _jit_release(page)
    except Exception:
        return False


def _synthesize_explore_data(
    label, file, data, config, argv=None, env=None, debug=False
):
    if not isinstance(data, dict):
        data = _merge_data(None, data)
    prepared = _entry_data(label, file, data, argv, env)
    return _apply_heap_data(prepared, config, debug)


def _has_explicit_data(data):
    return bool(isinstance(data, dict) and (data.get("regs") or data.get("mem")))


def _apply_safe_explore_data(
    data,
    *,
    explicit,
    features,
    call_target,
    label,
    file,
    config,
    argv=None,
    env=None,
    arch=None,
    debug=False,
):
    if explicit or call_target is None or not (features or {}).get("calls"):
        return data, False
    try:
        safe = _safe_inputs(call_target, arch, config)
        if safe is None:
            return data, False
        prepared = _synthesize_explore_data(
            label,
            file,
            _merge_data(None, safe),
            config,
            argv=argv,
            env=env,
            debug=debug,
        )
        if debug:
            _debug_log(f"using safe inputs for {label}")
        return prepared, True
    except Exception:
        return data, False


def _prepare_explore_data(
    project,
    path,
    label,
    start,
    end,
    arch,
    config,
    data=None,
    *,
    argv=None,
    env=None,
    features=None,
    call_target=None,
    debug=False,
):
    base = _merge_data(None, data)
    explicit = _has_explicit_data(base)
    prepared = _synthesize_explore_data(
        label, path, base, config, argv=argv, env=env, debug=debug
    )
    if features is None:
        try:
            features = arch.range_features(project, start, end)
        except Exception:
            features = {}
    prepared, safe_used = _apply_safe_explore_data(
        prepared,
        explicit=explicit,
        features=features,
        call_target=call_target,
        label=label,
        file=path,
        config=config,
        argv=argv,
        env=env,
        arch=arch,
        debug=debug,
    )
    return prepared, explicit, safe_used


def _target_call_target(
    config, file, target_label, start, end, funcs=None, target_name=None
):
    host_names = []
    for label, bounds in (funcs or {}).items():
        try:
            first, last = int(bounds[0]), int(bounds[1])
        except (TypeError, ValueError, IndexError):
            continue
        if first == int(start) and last == int(end):
            host_names.append(label)
    return _call_target(config, file, target_label, target_name, *host_names)


def _safe_measurement_data(target, label, src_file, data, argv, env, config, arch=None):
    if target is None:
        return data, False
    try:
        safe_data = _safe_inputs(target, arch, config)
        if safe_data is None:
            return data, False
        data = _synthesize_explore_data(
            label,
            src_file,
            _merge_data(None, safe_data),
            config,
            argv=argv,
            env=env,
            debug=False,
        )
        return data, True
    except Exception:
        return data, False


class _SafeInputsUnavailable(Exception):
    pass


@functools.cache
def _safe_inputs_entry(arg):
    target, arch, config = arg.take()
    for candidate in _safe_candidates(arch):
        if not _trial_safe_inputs(target, candidate, arch, config):
            continue
        return candidate
    raise _SafeInputsUnavailable


def _safe_inputs_uncached(target, arch, config):
    for candidate in _safe_candidates(arch):
        if not _trial_safe_inputs(target, candidate, arch, config):
            continue
        return copy.deepcopy(candidate)
    return None


def _safe_inputs(target, arch=None, config=None):
    if arch is None:
        arch = get_arch()
    try:
        key = (
            int(target),
            str(getattr(arch, "_ANGR_ARCH_NAME", "") or type(arch).__name__),
        )
    except Exception:
        key = None
    if key is None:
        return _safe_inputs_uncached(target, arch, config)
    try:
        candidate = _safe_inputs_entry(_CacheEntryArg(key, (target, arch, config)))
    except _SafeInputsUnavailable:
        return None
    return copy.deepcopy(candidate)


_safe_inputs.cache_clear = _safe_inputs_entry.cache_clear
_safe_inputs.cache_info = _safe_inputs_entry.cache_info


@functools.cache
def _cached_host_symbol_entry(arg):
    func, path, name = arg.take()
    return func(path, name)


def _cached_host_symbol(path, name):
    func = host_symbol
    key = (
        func,
        str(path) if path is not None else None,
        str(name) if name is not None else None,
    )
    try:
        hash(key)
    except TypeError:
        return func(path, name)
    return _cached_host_symbol_entry(_CacheEntryArg(key, (func, path, name)))


_cached_host_symbol.cache_clear = _cached_host_symbol_entry.cache_clear
_cached_host_symbol.cache_info = _cached_host_symbol_entry.cache_info


def _call_target(config, file, target_label, *target_names):
    try:
        func_cfg = (config or {}).get("func")
        if func_cfg is None:
            func_cfg = {}
        if isinstance(func_cfg, (list, tuple)):
            if len(func_cfg) != 1:
                return None
            func_cfg = func_cfg[0]
        if not isinstance(func_cfg, dict):
            return None
        default_align = _resolve_align_value(None, "func")
        if (
            _resolve_func_order(func_cfg.get("order")) != _FUNC_ORDERS[0]
            or _resolve_align_value(func_cfg.get("align", default_align), "func")
            != default_align
        ):
            return None
        for name in dict.fromkeys((*target_names, target_label)):
            if not name:
                continue
            address = _cached_host_symbol(file, name)
            if address is not None:
                return address
        return None
    except Exception:
        return None


def _config_data(config):
    data = (config or {}).get("data", None) if isinstance(config, dict) else None
    if data is None:
        return {"regs": {}, "mem": {}}
    if not isinstance(data, dict):
        raise ValueError(f"unknown data config {data!r}; expected a dict")
    regs = {}
    mem = {}
    chars = set()
    for key, val in data.items():
        s = str(key).strip()
        if _is_mem_addr_key(s):
            for k, v in _mem_entries(s, val):
                mem[k] = v
            chars.update(_char_range_addrs(s, val))
        elif isinstance(val, (list, tuple)):
            regs[_canonical_data_reg_key(key)] = [_to_u64(x) for x in val]
        else:
            try:
                ival = int(val, 0) if isinstance(val, str) else int(val)
            except (TypeError, ValueError):
                continue
            regs[_canonical_data_reg_key(key)] = ival & 0xFFFFFFFFFFFFFFFF
    out = {"regs": regs, "mem": mem}
    if chars:
        out["chars"] = sorted(chars)
    return out


def _is_entry_label(label):
    name = str(label or "").split("..", maxsplit=1)[0]
    return name.split("@", maxsplit=1)[0].strip() in _ENTRY_LABELS


def _entry_data(label, file, data, argv=None, env=None):
    regs = data.get("regs") or {}
    if not _is_entry_label(label):
        return data
    base = _ENTRY_DATA_BASE
    words = [str(w) for w in argv] if argv else [os.path.basename(str(file))]
    environ = [str(w) for w in (env or ())]
    texts = [w.encode() + b"\0" for w in words + environ]
    vector_size = 8 * (len(words) + len(environ) + 2)
    at = base + max(0x100, vector_size)
    slots = []
    for text in texts:
        slots.append(at)
        at += (len(text) + 7) & ~7
    argv_at = base
    envp_at = base + 8 * (len(words) + 1)
    mem = dict(data.get("mem") or {})
    for i, slot in enumerate(slots[: len(words)]):
        mem[f"0x{argv_at + 8 * i:x}"] = slot
    mem[f"0x{argv_at + 8 * len(words):x}"] = 0
    for i, slot in enumerate(slots[len(words) :]):
        mem[f"0x{envp_at + 8 * i:x}"] = slot
    mem[f"0x{envp_at + 8 * len(environ):x}"] = 0
    for slot, text in zip(slots, texts):
        packed = text + b"\0" * (-len(text) % 8)
        for i in range(0, len(packed), 8):
            mem[f"0x{slot + i:x}"] = int.from_bytes(packed[i : i + 8], "little")
    synthetic_regs = get_arch().argv_regs(len(words), argv_at, envp_at)
    merged = {
        "regs": {**synthetic_regs, **regs},
        "mem": mem,
    }
    chars = set(data.get("chars") or ())
    for slot, text in zip(slots, texts):
        chars.update(range(slot, slot + len(text)))
    heap = dict(data.get("heap") or {})
    out = _code_data(merged, data.get("code") or ())
    if heap:
        out["heap"] = heap
    if chars:
        out["chars"] = sorted(chars)
    return out


def _explicit_bound_values(data):
    bounds = []
    for val in ((data or {}).get("regs") or {}).values():
        items = list(val) if isinstance(val, (list, tuple)) else [val]
        for item in items:
            try:
                iv = int(item, 0) if isinstance(item, str) else int(item)
            except (TypeError, ValueError):
                continue
            iv &= 0xFFFFFFFFFFFFFFFF
            if 0 < iv < (1 << 32):
                bounds.append(iv)
    return bounds


def _is_harness_fault(ex):
    return "faulted with" in str(ex)


def _missing_arg_regs(data, arch=None):
    if arch is None:
        arch = get_arch()
    try:
        arg_regs = list(getattr(arch, "_ARG_REGS", ()) or ())
    except Exception:
        return []
    try:
        harness = set(getattr(arch, "_HARNESS_REGS", ()) or ())
    except Exception:
        harness = set()
    explicit = set()
    for key in (data or {}).get("regs") or {}:
        try:
            explicit.add(_canonical_arg_reg(key, arch))
        except Exception:  # pragma: no cover
            try:
                explicit.add(str(key).strip().lower())
            except Exception:
                continue
    missing = []
    for reg in arg_regs:
        try:
            canon = _canonical_arg_reg(reg, arch)
        except Exception:
            canon = str(reg).strip().lower()
        if canon in harness or canon in explicit:
            continue
        missing.append(canon)
    return missing


def _explicit_bound_arg_regs(data, arch=None):
    if arch is None:
        arch = get_arch()
    try:
        arg_regs = {
            _canonical_arg_reg(reg, arch)
            for reg in (getattr(arch, "_ARG_REGS", ()) or ())
        }
    except Exception:
        arg_regs = set()
    bounds = set()
    for key, val in ((data or {}).get("regs") or {}).items():
        try:
            canon = _canonical_arg_reg(key, arch)
        except Exception:
            canon = str(key).strip().lower()
        if canon not in arg_regs:
            continue
        items = list(val) if isinstance(val, (list, tuple)) else [val]
        for item in items:
            try:
                iv = int(item, 0) if isinstance(item, str) else int(item)
            except (TypeError, ValueError):
                continue
            iv &= 0xFFFFFFFFFFFFFFFF
            if 0 < iv < (1 << 32):
                bounds.add(canon)
                break
    return bounds


def _sequence_probe_regs(data):
    probes = {}
    for key, val in ((data or {}).get("regs") or {}).items():
        if not isinstance(val, (list, tuple)):
            continue
        bounds = []
        for item in val:
            try:
                iv = int(item, 0) if isinstance(item, str) else int(item)
            except (TypeError, ValueError):
                continue
            iv &= 0xFFFFFFFFFFFFFFFF
            if 0 < iv < (1 << 32):
                bounds.append(iv)
        if bounds:
            probes[key] = max(bounds)
    return probes


def _heap_settings(config):
    raw = (config or {}).get("heap")
    if raw is None:
        entry = dict(_cfg.benchmark_entry("heap"))
    elif isinstance(raw, dict):
        entry = _entry("heap", raw)
    elif isinstance(raw, (list, tuple)) and len(raw) == 1:
        entry = _entry("heap", raw[0])
    else:
        raise ValueError(
            f"heap config must be a single entry like {_cfg.list_hint('heap')}, "
            f"got {raw!r}"
        )
    return _resolve_heap_size(entry.get("size"))


def _heap_base(value):
    try:
        text, _ = _parse_addr_key(value)
        return int(text, 0)
    except (TypeError, ValueError):
        return None


class _HeapValue(int):
    pass


def _pinned_mem(data):
    out = set()
    for key, value in ((data or {}).get("mem") or {}).items():
        if isinstance(value, _HeapValue):
            continue
        text = str(key).strip()
        if text.endswith(":"):
            text = text[:-1].strip()
        try:
            out.add(int(text, 0))
        except (TypeError, ValueError):
            continue
    return out


def _hidden_heap_addr(data, addr, pinned=None):
    if not _heap_covers(data, addr):
        return False
    text = str(addr).strip()
    if text.endswith(":"):
        text = text[:-1].strip()
    try:
        value = int(text, 0)
    except (TypeError, ValueError):
        return True
    if pinned is None:
        pinned = _pinned_mem(data)
    return value not in pinned


def _heap_covers(data, addr):
    heap = (data or {}).get("heap") or {}
    if not heap:
        return False
    try:
        if isinstance(addr, str):
            text = addr.strip()
            if text.endswith(":"):
                text = text[:-1].strip()
            addr = int(text, 0)
        else:
            addr = int(addr)
    except (TypeError, ValueError):
        return False
    for key, size in heap.items():
        base = _heap_base(key)
        try:
            size = int(size)
        except (TypeError, ValueError):
            continue
        if base is not None and base <= addr < base + size:
            return True
    return False


def _heap_size_hint(data, arch=None):
    if arch is None:
        arch = get_arch()
    try:
        arg_regs = [
            _canonical_arg_reg(reg, arch)
            for reg in (getattr(arch, "_ARG_REGS", ()) or ())
        ]
    except Exception:  # pragma: no cover
        return None
    count_reg = arg_regs[1] if len(arg_regs) > 1 else None
    stride_reg = arg_regs[2] if len(arg_regs) > 2 else None
    count = None
    stride = None
    for key, val in ((data or {}).get("regs") or {}).items():
        try:
            canon = _canonical_arg_reg(key, arch)
        except Exception:  # pragma: no cover
            continue
        if canon not in arg_regs or canon not in (count_reg, stride_reg):
            continue
        items = list(val) if isinstance(val, (list, tuple)) else [val]
        values = []
        for item in items:
            try:
                iv = int(item, 0) if isinstance(item, str) else int(item)
            except (TypeError, ValueError):
                continue
            iv &= 0xFFFFFFFFFFFFFFFF
            if 0 < iv < (1 << 32):
                values.append(iv)
        if not values:
            continue
        maximum = max(values)
        if canon == stride_reg:
            stride = maximum
        elif count is None or maximum > count:
            count = maximum
    if count is None:
        return None
    return int(count) * int(stride or 8)


def _heap_arg_regs(data, arch=None):
    if arch is None:
        arch = get_arch()
    missing = _missing_arg_regs(data, arch)
    if not missing:
        return []
    bounds = _explicit_bound_arg_regs(data, arch)
    if not bounds:
        return []
    try:
        order = {
            _canonical_arg_reg(reg, arch): i
            for i, reg in enumerate(getattr(arch, "_ARG_REGS", ()) or ())
        }
    except Exception:  # pragma: no cover
        order = {}
    out = []
    for reg in missing:
        try:
            idx = order.get(reg, len(order))
        except Exception:  # pragma: no cover
            idx = len(order)
        if any(idx < order.get(bound, -1) for bound in bounds):
            out.append(reg)
    return out


def _heap_rng(config, index=0):
    seed = _config_seed_int(config)
    if seed is None:
        return random.Random()
    mixed = (
        int(seed) ^ _HEAP_SEED_SALT ^ (int(index) * 0x9E3779B1)
    ) & 0xFFFFFFFFFFFFFFFF
    return random.Random(mixed)


def _exploration_data(data):
    if not isinstance(data, dict):
        return data
    out = dict(data)
    for bucket in ("regs", "mem"):
        values = data.get(bucket)
        if isinstance(values, dict):
            out[bucket] = {
                key: value[0] if isinstance(value, (list, tuple)) and value else value
                for key, value in values.items()
            }
    return out


def _apply_heap_data(data, config, debug=False):
    size = _heap_settings(config)
    arch = get_arch()
    needed = _heap_size_hint(data, arch)
    limit = _HEAP_RANDOM_LIMIT if size == "auto" else int(size)
    if needed is not None:
        needed = (int(needed) + 7) & ~7
        if size == "auto":
            limit = needed
        elif needed > limit:
            raise ValueError(
                f"heap input needs 0x{needed:x} bytes, above the configured "
                f"0x{limit:x}; raise --config.heap.size or use 'auto'"
            )
    targets = _heap_arg_regs(data, arch)
    if not targets:
        return data
    try:
        page_size = int(mmap.PAGESIZE)
    except (TypeError, ValueError):  # pragma: no cover
        page_size = 4096
    try:
        order = {
            _canonical_arg_reg(reg, arch): i
            for i, reg in enumerate(getattr(arch, "_ARG_REGS", ()) or ())
        }
    except Exception:  # pragma: no cover
        order = {}
    regs = dict((data or {}).get("regs") or {})
    mem = dict((data or {}).get("mem") or {})
    code = list((data or {}).get("code") or ())
    heap = dict((data or {}).get("heap") or {})
    for reg in targets:
        try:
            idx = order.get(reg, len(order))
        except Exception:  # pragma: no cover
            idx = len(order)
        base = _FALLBACK_DATA_BASE + idx * _FALLBACK_DATA_STRIDE
        base &= ~(page_size - 1)
        rng = _heap_rng(config, idx)
        for offset in range(0, limit, 8):
            key = f"0x{base + offset:x}"
            if key not in mem:
                mem[key] = _HeapValue(rng.getrandbits(64))
        regs[reg] = base
        _heap_record(heap, f"0x{base:x}", limit)
        if debug:
            _debug_log(f"heap buffer for {reg}: base=0x{base:x} size=0x{limit:x}")
    out = _code_data({"regs": regs, "mem": mem}, code)
    if data and data.get("chars"):
        out["chars"] = list(data["chars"])
    if heap:
        out["heap"] = heap
    return out


def _needs_pointer_fallback(data, arch=None):
    if arch is None:
        arch = get_arch()
    missing = _missing_arg_regs(data, arch)
    if not missing:
        return False
    bounds = _explicit_bound_arg_regs(data, arch)
    if not bounds:
        return False
    try:
        order = {
            _canonical_arg_reg(reg, arch): i
            for i, reg in enumerate(getattr(arch, "_ARG_REGS", ()) or ())
        }
    except Exception:
        order = {}
    return any(
        order.get(reg, len(order)) < order.get(bound, -1)
        for reg in missing
        for bound in bounds
    )


def _augment_data_with_fallback(
    data, arch=None, pages=_FALLBACK_START_PAGES, debug=False
):
    if arch is None:
        arch = get_arch()
    missing = _missing_arg_regs(data, arch)
    if not missing:
        return data
    if not _explicit_bound_values(data):
        return data
    try:
        pages = int(pages)
    except (TypeError, ValueError):
        pages = _FALLBACK_START_PAGES
    if pages < 1:
        pages = _FALLBACK_START_PAGES
    try:
        page_size = int(mmap.PAGESIZE)
    except Exception:
        page_size = 4096
    size = int(pages) * page_size
    try:
        arg_regs = list(getattr(arch, "_ARG_REGS", ()) or ())
        order = {_canonical_arg_reg(r, arch): i for i, r in enumerate(arg_regs)}
    except Exception:
        order = {}
    missing = sorted(
        set(missing), key=lambda r: order.get(_canonical_arg_reg(r, arch), 999)
    )
    regs = dict((data or {}).get("regs") or {})
    mem = dict((data or {}).get("mem") or {})
    heap = dict((data or {}).get("heap") or {})
    code = list((data or {}).get("code") or ())
    for reg in missing:
        try:
            idx = order.get(_canonical_arg_reg(reg, arch), len(order))
        except Exception:
            idx = len(order)
        base = _FALLBACK_DATA_BASE + idx * _FALLBACK_DATA_STRIDE
        base &= ~(page_size - 1)
        pages_list = list(range(base, base + size, page_size))
        try:
            _map_data_pages({"mem": {f"0x{p:x}": 0 for p in pages_list}}, strict=False)
        except Exception as ex:  # pragma: no cover
            if debug:
                _debug_log(f"fallback mapping for {reg} failed: {ex!r}")
            continue
        regs[reg] = base
        _heap_record(heap, f"0x{base:x}", size)
        if size <= _FALLBACK_STEER_MAX:
            for p in pages_list:
                mem.setdefault(f"0x{p:x}", _HeapValue(0))
        else:
            mem.setdefault(f"0x{base:x}", _HeapValue(0))
        if debug:
            _debug_log(
                f"fallback buffer for {reg}: base=0x{base:x} size=0x{size:x} "
                f"pages={len(pages_list)}"
            )
    out = _code_data({"regs": regs, "mem": mem}, code)
    if heap:
        out["heap"] = heap
    if data and data.get("chars"):
        out["chars"] = list(data["chars"])
    return out


def _grow_fallback_data(data, arch, probe, debug=False):
    missing = _missing_arg_regs(data, arch)
    if not missing or not _explicit_bound_values(data):
        return data
    try:
        page_size = int(mmap.PAGESIZE)
    except Exception:
        page_size = 4096
    try:
        _cache_key = (
            _stable(data),
            tuple(sorted(missing)),
            str(getattr(arch, "_ANGR_ARCH_NAME", "") or type(arch).__name__),
        )
    except Exception:
        _cache_key = None
    pages = _FALLBACK_START_PAGES
    if _cache_key is not None:
        try:
            with _STATE_LOCK:
                cached = int(_FALLBACK_GROWN_PAGES.get(_cache_key, 0) or 0)
        except (TypeError, ValueError):
            cached = 0
        if cached > pages:
            pages = cached
            if debug:
                _debug_log(f"fallback starting from cached {pages} page(s) per buffer")
    last = None
    for _ in range(_FALLBACK_MAX_DOUBLINGS + 1):
        try:
            augmented = _augment_data_with_fallback(data, arch, pages, debug)
        except Exception as ex:  # pragma: no cover
            if debug:
                _debug_log(f"fallback mapping for {pages} pages failed: {ex!r}")
            raise
        if augmented is data:
            return data
        try:
            probe(augmented)
            if _cache_key is not None:
                try:
                    with _STATE_LOCK:
                        prev = int(_FALLBACK_GROWN_PAGES.get(_cache_key, 0) or 0)
                        if int(pages) > prev:
                            _FALLBACK_GROWN_PAGES[_cache_key] = int(pages)
                except (TypeError, ValueError):
                    pass
            return augmented
        except ValueError as ex:  # pragma: no cover
            if not _is_harness_fault(ex):
                raise
            last = ex
            if debug:
                _debug_log(
                    f"fallback probe with {pages} page(s) per buffer faulted, "
                    "growing as needed"
                )
            try:
                allowed = _fallback_budget_bytes()
            except Exception:
                allowed = None
            if allowed is not None:
                try:
                    need = int(len(missing)) * int(pages * 2) * int(page_size)
                except (TypeError, ValueError):
                    need = 0
                if need > allowed:
                    if debug:
                        _debug_log(
                            "fallback growth would exceed memory budget, "
                            f"need=0x{need:x} allowed=0x{allowed:x}"
                        )
                    break
            pages *= 2
            continue
    if last is not None:
        raise last
    return data


def _branch_value(spec):
    if isinstance(spec, bool):
        return "predictable" if spec else "unpredictable"
    s = str(spec).strip().lower()
    return s if s in _BRANCH_CHOICES else None


def _branch_entry(key, spec, mem, regs, where):
    value = _branch_value(spec)
    if value is None:
        raise ValueError(
            f"branch{where} value for {key!r} must be "
            f"one of {', '.join(_BRANCH_CHOICES)}, got {spec!r}"
        )
    try:
        mem[int(str(key).strip(), 0)] = value
    except (TypeError, ValueError):
        regs[_canonical_data_reg_key(key)] = value


def _branch_config(config):
    branch = (config or {}).get("branch")
    if branch is None:
        return None
    if isinstance(branch, str):
        value = _branch_value(branch)
        if value is None:
            raise ValueError(
                f"branch prediction must be one of {', '.join(_BRANCH_CHOICES)}, "
                f"got {branch!r}"
            )
        return {"prediction": value, "mem": {}, "regs": {}}
    if isinstance(branch, bool):
        return {
            "prediction": "predictable" if branch else "unpredictable",
            "mem": {},
            "regs": {},
        }
    if not isinstance(branch, dict):
        raise ValueError(f"branch config must be a string or dict, got {branch!r}")
    mem, regs = {}, {}
    for key, spec in branch.items():
        if key in ("prediction", "mem", "regs"):
            continue
        _branch_entry(key, spec, mem, regs, "")
    for addr_key, spec in (branch.get("mem") or {}).items():
        _branch_entry(addr_key, spec, mem, regs, ".mem")
    for reg_key, spec in (branch.get("regs") or {}).items():
        value = _branch_value(spec)
        if value is None:
            raise ValueError(
                f"branch.regs value for {reg_key!r} must be "
                f"one of {', '.join(_BRANCH_CHOICES)}, got {spec!r}"
            )
        regs[_canonical_data_reg_key(reg_key)] = value
    prediction = branch.get("prediction", "unpredictable")
    if isinstance(prediction, bool):
        prediction = "predictable" if prediction else "unpredictable"
    else:
        prediction = _branch_value(prediction)
        if prediction is None:
            raise ValueError(
                f"branch prediction must be one of {', '.join(_BRANCH_CHOICES)}, "
                f"got {branch.get('prediction')!r}"
            )
    return {"prediction": prediction, "mem": mem, "regs": regs}


def _branch_global_distribution(branch_cfg, predictable):
    try:
        if isinstance(predictable, str):
            value = _branch_value(predictable)
            if value is not None:
                return value
    except Exception:
        pass
    try:
        pred = (branch_cfg or {}).get("prediction")
        if isinstance(pred, str):
            value = _branch_value(pred)
            if value is not None:
                return value
    except Exception:
        pass
    try:
        if bool(predictable):
            return "predictable"
    except Exception:
        pass
    return "unpredictable"


def _branch_reg_distribution(canon, branch_cfg, predictable):
    try:
        regs = (branch_cfg or {}).get("regs") or {}
        if canon in regs:
            value = _branch_value(regs[canon])
            if value is not None:
                return value
    except Exception:
        pass
    return _branch_global_distribution(branch_cfg, predictable)


def _branch_mem_distribution(addr, branch_cfg, predictable):
    try:
        mem = (branch_cfg or {}).get("mem") or {}
        a = int(addr)
        if a in mem:
            value = _branch_value(mem[a])
            if value is not None:
                return value
    except Exception:
        pass
    return _branch_global_distribution(branch_cfg, predictable)


def _branch_sample_index(n, rng, distribution, it):
    n = int(n)
    if n <= 1:
        return 0
    if distribution == "predictable":
        return int(it) % n
    return rng.randrange(n)


def _model_picks(models, predictable, rng, branch_cfg, iterations):
    if not models:
        return []
    dist = _branch_global_distribution(branch_cfg, predictable)
    n = len(models)
    try:
        total = int(iterations)
    except (TypeError, ValueError):
        total = 0
    if total <= 0:
        return []
    if dist == "predictable":
        try:
            base, extra = divmod(total, int(n))
            return [
                model
                for model in range(int(n))
                for _ in range(base + (1 if model < extra else 0))
            ]
        except (TypeError, ValueError, ZeroDivisionError):
            pass
        return [it % n for it in range(total)]
    try:
        picks = np.frombuffer(rng.randbytes(8 * int(total)), dtype=np.uint64)
        return (picks % np.uint64(n)).astype(np.int64).tolist()
    except (AttributeError, TypeError, ValueError, OverflowError):
        randrange = rng.randrange
        return [randrange(n) for _ in range(total)]


def _collect_mem_addrs(models):
    addrs = set()
    for m in models:
        for a, _, _ in m["reads"] + m["writes"]:
            addrs.add(a)
    return addrs


def _static_extra_addrs(extra_addrs=None):
    out = set()
    for a in extra_addrs or ():
        try:
            out.add(int(a, 0) if isinstance(a, str) else int(a))
        except (TypeError, ValueError):
            continue
    return out


def _apply_code_tier_defaults(
    arch, config, mem_levels, extra_addrs=None, code_addrs=None
):
    data_refs = _static_extra_addrs(extra_addrs)
    code = _static_extra_addrs(code_addrs)
    if not data_refs and not code:
        return mem_levels

    def _defaults(resolver):
        fn = getattr(arch, resolver, None)
        if fn is None:
            return {}
        try:
            levels = fn(config)
        except Exception:
            levels = None
        if not levels:
            return {}
        return {t: v for t, v in levels.items() if v is not None}

    out = dict(mem_levels or {})
    code_resolvers = (
        ("instruction_cache_levels", ("L1i",)),
        ("instruction_tlb_levels", ("TLBi",)),
    )
    data_resolvers = (
        ("data_cache_levels", ("L1d", "L2", "L3")),
        ("data_tlb_levels", ("TLBd",)),
    )
    for addrs, resolvers in ((code, code_resolvers), (data_refs, data_resolvers)):
        defaults = {}
        for resolver, tiers in resolvers:
            for tier, rate in _defaults(resolver).items():
                if tier in tiers:
                    defaults.setdefault(tier, rate)
        if not defaults:
            continue
        for addr in addrs:
            spec = out.get(addr)
            spec = dict(spec) if isinstance(spec, dict) else {}
            for tier, rate in defaults.items():
                spec.setdefault(tier, rate)
            out[addr] = spec
    return out


def _mem_level_int_addrs(mem_levels):
    out = set()
    for k in mem_levels or {}:
        if isinstance(k, bool):
            continue
        if isinstance(k, int):
            out.add(k)
            continue
        try:
            s = str(k).strip()

            if not s:
                continue
            out.add(int(s, 0))
        except (TypeError, ValueError):
            continue
    return out


def _reg_level_specs(mem_levels):
    out = {}
    for key, spec in (mem_levels or {}).items():
        if isinstance(key, (bool, int)) or not isinstance(spec, dict):
            continue
        text = str(key).strip()
        if not text or _is_mem_addr_key(text):
            continue
        try:
            canon = _canonical_data_reg_key(text)
        except Exception:
            canon = text.lower()
        out.setdefault(canon, []).append(spec)
    return out


def _reg_level_values(regs):
    out = {}
    for canon, value in _normalize_data_regs(regs).items():
        items = value if isinstance(value, list) else [value]
        addrs = {int(item) & 0xFFFFFFFFFFFFFFFF for item in items}
        addrs.discard(0)
        if addrs:
            out[canon] = addrs
    return out


def _resolve_reg_levels(mem_levels, models, regs=None, mem=None):
    specs = _reg_level_specs(mem_levels)
    if not specs:
        return mem_levels
    pointers = _reg_level_values(regs)
    for model in models or ():
        for canon, addrs in _reg_level_values(model.get("regs") or {}).items():
            pointers.setdefault(canon, set()).update(addrs)
    if not pointers:
        return mem_levels
    accessed = set(_collect_mem_addrs(models or ()))
    for key in mem or {}:
        try:
            base, _ = _parse_addr_key(key)
            accessed.add(int(base, 0))
        except (TypeError, ValueError):
            continue
    out = {}
    for addr, spec in (mem_levels or {}).items():
        if isinstance(addr, bool) or not isinstance(spec, dict):
            continue
        try:
            target = addr if isinstance(addr, int) else int(str(addr).strip(), 0)
        except (TypeError, ValueError):
            continue
        out[target] = dict(spec)
    for canon, tier_specs in specs.items():
        for pointer in pointers.get(canon, ()):
            addrs = {
                addr
                for addr in accessed
                if pointer <= addr < pointer + _REG_LEVEL_WINDOW
            }
            for addr in addrs or (pointer,):
                target = out.setdefault(addr, {})
                for spec in tier_specs:
                    for tier, rate in spec.items():
                        target.setdefault(tier, rate)
    return out


def _code_level_addrs(mem_levels):
    out = set()
    for addr, spec in (mem_levels or {}).items():
        if not isinstance(spec, dict):
            continue
        if spec.get("L1i") is None and spec.get("TLBi") is None:
            continue
        if isinstance(addr, bool):
            continue
        try:
            value = int(addr, 0) if isinstance(addr, str) else int(addr)
        except (TypeError, ValueError):
            continue
        out.add(value)
    return out


def _sample_values(values, distribution, it, rng):
    vals = list(values or [])
    if not vals:
        return 0
    if len(vals) == 1:
        return vals[0]
    if distribution == "predictable":
        return vals[int(it) % len(vals)]
    return vals[_branch_sample_index(len(vals), rng, distribution, it)]


def _addr_in_ranges(addr, ranges):
    for lo, hi in ranges or ():
        try:
            if int(lo) <= int(addr) < int(hi):
                return True
        except (TypeError, ValueError):
            continue
    return False


def _random_u64(rng, n):
    n = int(n)
    try:
        return np.frombuffer(rng.randbytes(n * 8), dtype=np.uint64).copy()
    except Exception:
        return np.asarray([rng.getrandbits(64) for _ in range(n)], dtype=np.uint64)


def _fill_dynamic(
    buf,
    iterations,
    models,
    picks,
    reg_names,
    reg_col,
    val_col,
    mem_addrs,
    explicit_regs,
    explicit_mem,
    pin_regs,
    pin_mem,
    model0_mem,
    branch_cfg,
    predictable,
    rng,
    heap_ranges=None,
    pinned_mem=None,
):
    mask = 0xFFFFFFFFFFFFFFFF
    n = int(iterations)
    if n <= 0:
        return
    models = list(models) or [{"regs": {}, "reads": [], "writes": []}]
    try:
        picks = list(picks)[:n]
    except (TypeError, ValueError):
        picks = []
    if len(picks) < n:
        picks += [picks[-1] if picks else 0] * (n - len(picks))
    try:
        picks_arr = np.asarray(picks, dtype=np.int64)
        if picks_arr.shape != (n,):
            picks_arr = None
    except (TypeError, ValueError):
        picks_arr = None

    reg_src = {
        name: [(m["regs"].get(name) or 0) & mask for m in models] for name in reg_names
    }
    model0_regs = (models[0] or {}).get("regs") or {}

    for name in reg_names:
        if name in explicit_regs:
            continue
        src = reg_src[name]
        if name in pin_regs:
            pinned = model0_regs.get(name)
            if pinned is not None:
                try:
                    vals = np.full((n,), int(pinned) & mask, dtype=np.uint64)
                except (TypeError, ValueError):
                    vals = [pinned & mask] * n
                buf[reg_col[name], 1 : n + 1] = vals[::-1]
                continue
        if picks_arr is not None:
            try:
                src_arr = np.asarray(src, dtype=np.uint64)
                vals = src_arr[picks_arr]
                buf[reg_col[name], 1 : n + 1] = vals[::-1]
                continue
            except (TypeError, ValueError, IndexError):
                pass
        vals = [src[p] for p in picks]
        buf[reg_col[name], 1 : n + 1] = vals[::-1]

    mem_src = {}
    for a in mem_addrs:
        if a in explicit_mem or a not in val_col:
            continue
        mem_src[a] = [0] * len(models)
    for index, m in enumerate(models):
        for a, _, value in m["writes"] + m["reads"]:
            target = mem_src.get(a)
            if target is not None:
                target[index] = value & mask
    for a, src in mem_src.items():
        if a in pin_mem and a in model0_mem:
            try:
                vals = np.full((n,), int(model0_mem[a]) & mask, dtype=np.uint64)
            except (TypeError, ValueError):
                vals = [int(model0_mem[a]) & mask] * n
            buf[val_col[a], 1 : n + 1] = vals[::-1]
            continue
        if picks_arr is not None:
            try:
                src_arr = np.asarray(src, dtype=np.uint64)
                vals = src_arr[picks_arr]
                buf[val_col[a], 1 : n + 1] = vals[::-1]
                continue
            except (TypeError, ValueError, IndexError):
                pass
        vals = [src[p] for p in picks]
        buf[val_col[a], 1 : n + 1] = vals[::-1]

    for name, value in explicit_regs.items():
        if name not in reg_col:
            continue
        if isinstance(value, (list, tuple)):
            dist = _branch_reg_distribution(name, branch_cfg, predictable)
            if dist == "predictable":
                try:
                    arr = np.asarray(
                        [int(v) & mask for v in list(value)], dtype=np.uint64
                    )
                    if len(arr) == 0:
                        raise ValueError
                    vals = arr[np.arange(n, dtype=np.int64) % len(arr)]
                    buf[reg_col[name], 1 : n + 1] = vals[::-1]
                    continue
                except (TypeError, ValueError, IndexError):
                    pass
            vals = [_sample_values(value, dist, it, rng) & mask for it in range(n)]
        else:
            vals = [int(value) & mask] * n
        buf[reg_col[name], 1 : n + 1] = vals[::-1]

    pinned_mem = set(pinned_mem or ())
    for a, value in explicit_mem.items():
        if a not in val_col:
            continue
        if _addr_in_ranges(a, heap_ranges) and a not in pinned_mem:
            vals = _random_u64(rng, n)
            buf[val_col[a], 1 : n + 1] = vals[::-1]
            continue
        if isinstance(value, (list, tuple)):
            dist = _branch_mem_distribution(a, branch_cfg, predictable)
            if dist == "predictable":
                try:
                    arr = np.asarray(
                        [int(v) & mask for v in list(value)], dtype=np.uint64
                    )
                    if len(arr) == 0:
                        raise ValueError
                    vals = arr[np.arange(n, dtype=np.int64) % len(arr)]
                    buf[val_col[a], 1 : n + 1] = vals[::-1]
                    continue
                except (TypeError, ValueError, IndexError):
                    pass
            vals = [_sample_values(value, dist, it, rng) & mask for it in range(n)]
        else:
            vals = [int(value) & mask] * n
        buf[val_col[a], 1 : n + 1] = vals[::-1]


def _per_iter_data(
    models,
    iterations,
    levels,
    predictable,
    rng,
    arch=None,
    explicit=None,
    branch_cfg=None,
    mem_levels=None,
    extra_addrs=None,
    tlb_levels=None,
):
    if arch is None:
        arch = get_arch()
    harness_regs = arch._HARNESS_REGS

    mem_levels = mem_levels or {}

    explicit = explicit or {}

    def _norm_explicit_list(val):
        return [_to_u64(x) for x in val] or [_to_u64(0)]

    explicit_regs = {}
    for key, val in (explicit.get("regs") or {}).items():
        canon = _canonical_data_reg_key(key)
        if canon in (harness_regs or set()):
            if isinstance(val, (list, tuple)):
                raise ValueError(
                    f"data register {key!r} is used by the measurement harness "
                    "to hold timing baselines, so a per-iteration list would be "
                    "silently truncated to its first value; pass a scalar or pick "
                    "a different register"
                )
            continue
        explicit_regs[canon] = (
            _norm_explicit_list(val)
            if isinstance(val, (list, tuple))
            else _to_u64(_to_int_or(val, 0))
        )
    explicit_mem = {}
    for addr_str, val in (explicit.get("mem") or {}).items():
        s = str(addr_str).strip()
        if s.endswith(":"):
            s = s[:-1].strip()
        try:
            base = int(s, 0)
        except (TypeError, ValueError):
            continue
        explicit_mem[base] = (
            _norm_explicit_list(val)
            if isinstance(val, (list, tuple))
            else _to_u64(_to_int_or(val, 0))
        )
    heap_ranges = []
    for base_str, size in (explicit.get("heap") or {}).items():
        base = _heap_base(base_str)
        try:
            size = int(size)
        except (TypeError, ValueError):
            continue
        if base is not None and size > 0:
            heap_ranges.append((base, base + size))
    pinned_mem = _pinned_mem(explicit)

    mem_levels = _resolve_reg_levels(mem_levels, models, explicit_regs, explicit_mem)

    pin_regs = set()
    pin_mem = set()
    mem_cfg = (branch_cfg or {}).get("mem") or {}
    regs_cfg = (branch_cfg or {}).get("regs") or {}
    if mem_cfg or regs_cfg:
        for addr, value in mem_cfg.items():
            if value != "predictable":
                continue

            for m in models:
                deps = (m.get("branch_deps") or {}).get(addr)
                if not deps:
                    continue
                pin_regs |= set(deps.get("regs") or ())
                pin_mem |= set(deps.get("mem") or ())

        for r, value in regs_cfg.items():
            if value == "predictable":
                pin_regs.add(r)

        for addr, value in mem_cfg.items():
            if value == "predictable":
                try:
                    pin_mem.add(int(addr))
                except (TypeError, ValueError):
                    pass

    model0 = models[0] if models else {}
    model0_mem = {}
    for a, _, value in model0.get("writes", []) + model0.get("reads", []):
        model0_mem[a] = value
    for a in list(pin_mem):
        if a not in model0_mem and a not in explicit_mem:
            pin_mem.discard(a)

    reg_names = []
    seen = set()
    for m in models:
        for name in m["regs"]:
            if name in harness_regs or name in seen:
                continue
            seen.add(name)
            reg_names.append(name)
    for name in explicit_regs:
        if name in harness_regs or name in seen:
            continue
        seen.add(name)
        reg_names.append(name)

    l1i_addrs = sorted(_code_level_addrs(mem_levels))
    l1i_set = set(l1i_addrs)
    model_mem = _collect_mem_addrs(models)
    mem_addrs = sorted(
        (
            model_mem
            | set(explicit_mem)
            | _mem_level_int_addrs(mem_levels)
            | _static_extra_addrs(extra_addrs)
        )
        - l1i_set
    )
    write_addrs = [a for a in mem_addrs if (a in model_mem or a in explicit_mem)]

    reg_col = {name: i for i, name in enumerate(reg_names)}
    val_col = {}
    col = len(reg_names)
    for a in mem_addrs:
        val_col[a] = col
        col += 1

    ncols = col
    naddr = len(mem_addrs)
    nwrite = len(write_addrs)
    k = iterations + 1
    cols = max(k, 2 * naddr, 2 * nwrite) if (naddr or nwrite) else k

    total_cols = ncols + 2 * naddr + 2 * nwrite
    buf = np.zeros((total_cols, cols), dtype=np.uint64)

    heap_dynamic = bool(
        heap_ranges
        and any(
            _addr_in_ranges(addr, heap_ranges) and addr not in pinned_mem
            for addr in write_addrs
        )
    )
    static = (
        len(models) == 1
        and predictable
        and not heap_dynamic
        and not mem_cfg
        and not regs_cfg
        and not any(isinstance(v, (list, tuple)) for v in list(explicit_regs.values()))
        and not any(isinstance(v, (list, tuple)) for v in explicit_mem.values())
    )
    if static:
        m = models[0]
        regs = m["regs"]
        for name in reg_names:
            value = explicit_regs.get(name, regs.get(name, 0))
            try:
                buf[reg_col[name], 1 : iterations + 1] = int(value) & 0xFFFFFFFFFFFFFFFF
            except (TypeError, ValueError):
                buf[reg_col[name], 1 : iterations + 1] = 0
        for a in write_addrs:
            value = explicit_mem.get(a, model0_mem.get(a, 0))
            try:
                buf[val_col[a], 1 : iterations + 1] = int(value) & 0xFFFFFFFFFFFFFFFF
            except (TypeError, ValueError):
                buf[val_col[a], 1 : iterations + 1] = 0
    else:
        _fill_dynamic(
            buf,
            iterations,
            models,
            picks=_model_picks(models, predictable, rng, branch_cfg, iterations),
            reg_names=reg_names,
            reg_col=reg_col,
            val_col=val_col,
            mem_addrs=write_addrs,
            explicit_regs=explicit_regs,
            explicit_mem=explicit_mem,
            pin_regs=pin_regs,
            pin_mem=pin_mem,
            model0_mem=model0_mem,
            branch_cfg=branch_cfg,
            predictable=predictable,
            rng=rng,
            heap_ranges=heap_ranges,
            pinned_mem=pinned_mem,
        )

    code_pages = set()
    for page in explicit.get("code") or ():
        try:
            code_pages.add(int(page) & ~(mmap.PAGESIZE - 1))
        except (TypeError, ValueError):
            continue
    target_writes = any(m.get("writes") for m in models)
    values_static = bool(
        predictable
        and not heap_dynamic
        and not mem_cfg
        and not regs_cfg
        and len(models) == 1
        and not target_writes
        and not any(isinstance(v, (list, tuple)) for v in list(explicit_regs.values()))
        and not any(isinstance(v, (list, tuple)) for v in explicit_mem.values())
    )
    with _STATE_LOCK:
        tlb_avoid = sorted(set(_UNMAPPABLE_DATA_PAGES) | code_pages)
    meta = {
        "ncols": ncols,
        "k": k,
        "K": cols,
        "reg_col": reg_col,
        "val_col": val_col,
        "mem_addrs": mem_addrs,
        "write_addrs": write_addrs,
        "values_static": values_static,
        "target_writes": target_writes,
        "l1i_addrs": l1i_addrs,
        "reg_names": reg_names,
        "levels": levels,
        "mem_levels": mem_levels or {},
        "tlb_levels": tlb_levels or {},
        "tlb_avoid": tlb_avoid,
        "evict_table_col": ncols if naddr else None,
        "write_table_col": (ncols + 2 * naddr) if nwrite else None,
        "explicit_regs": explicit_regs,
        "explicit_mem": explicit_mem,
        "pin_regs": pin_regs,
        "pin_mem": pin_mem,
        "model0_mem": model0_mem,
        "heap_ranges": heap_ranges,
        "pinned_mem": sorted(pinned_mem),
    }
    return buf, meta


def _fill_evict_tables(buf, meta, data_ptr):
    addrs = meta["mem_addrs"]
    if not addrs:
        return
    n = len(addrs)
    cols = meta["K"]
    et = meta["evict_table_col"]
    for i, a in enumerate(addrs):
        buf[et, i] = a
        buf[et, n + i] = (data_ptr + meta["val_col"][a] * cols * 8) & 0xFFFFFFFFFFFFFFFF
    write_addrs = meta.get("write_addrs")
    wt = meta.get("write_table_col")
    if wt is None or write_addrs is None:
        return
    nw = len(write_addrs)
    for i, a in enumerate(write_addrs):
        buf[wt, i] = a
        buf[wt, nw + i] = (
            data_ptr + meta["val_col"][a] * cols * 8
        ) & 0xFFFFFFFFFFFFFFFF


def _refresh_per_iter_data(
    buf,
    meta,
    iterations,
    models,
    levels,
    predictable,
    rng,
    arch,
    data=None,
    branch_cfg=None,
    mem_levels=None,
    extra_addrs=None,
    tlb_levels=None,
):
    if buf is None or meta is None or predictable:
        return
    if not meta.get("reg_names") and not meta.get("write_addrs"):
        return
    try:
        _fill_dynamic(
            buf,
            iterations,
            models,
            picks=_model_picks(models, predictable, rng, branch_cfg, iterations),
            reg_names=meta.get("reg_names") or [],
            reg_col=meta.get("reg_col") or {},
            val_col=meta.get("val_col") or {},
            mem_addrs=meta.get("write_addrs") or [],
            explicit_regs=meta.get("explicit_regs") or {},
            explicit_mem=meta.get("explicit_mem") or {},
            pin_regs=meta.get("pin_regs") or set(),
            pin_mem=meta.get("pin_mem") or set(),
            model0_mem=meta.get("model0_mem") or {},
            branch_cfg=branch_cfg,
            predictable=predictable,
            rng=rng,
            heap_ranges=meta.get("heap_ranges") or [],
            pinned_mem=meta.get("pinned_mem") or [],
        )
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        return
    except Exception:
        pass
    try:
        fresh, _ = _per_iter_data(
            models,
            iterations,
            levels,
            predictable,
            rng,
            arch,
            explicit=data,
            branch_cfg=branch_cfg,
            mem_levels=mem_levels,
            extra_addrs=_static_extra_addrs(extra_addrs),
            tlb_levels=tlb_levels,
        )
    except Exception:
        return
    if fresh.shape != buf.shape:
        return
    buf[...] = fresh
    _fill_evict_tables(buf, meta, buf.ctypes.data)


def _names(events):
    return _split_list(events) or [_DURATION_TIME]


def _config_has_address_overrides(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, int) or _ADDRESS_OVERRIDE_RE.match(str(key).strip()):
                return True
            if _config_has_address_overrides(item):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_config_has_address_overrides(item) for item in value)
    return False


def _normalize_target(target):
    if target is None:
        return None
    if isinstance(target, (list, tuple)):
        parts = [str(p).strip() for p in target]
        if len(parts) != 2 or not all(parts):
            raise ValueError(
                f"invalid target {target!r}; expected 'name' or ('begin', 'end')"
            )
        return f"{parts[0]}..{parts[1]}"
    name = str(target).strip()
    if not name:
        return None
    if ".." in name:
        raise ValueError(
            f"invalid target {target!r}; pass a region as a ('begin', 'end') pair, "
            "e.g. ('hot_begin', 'hot_end')"
        )
    return name


def _backend_mode_map(value):
    if not isinstance(value, dict) or not value:
        return None
    if not set(value) <= set(_MODES) | _BACKEND_SETTING_KEYS:
        return None
    modes = {key: name for key, name in value.items() if key in _MODES}
    if not modes:
        return None
    if not all(name in _BACKENDS for name in modes.values()):
        return None
    return modes


def _modes(mode):
    if isinstance(mode, str) or not isinstance(mode, (list, tuple)):
        raise TypeError(
            "mode must be a list, e.g. ['latency'] or ['latency', 'throughput']"
        )
    modes = []
    for m in mode:
        if m not in _MODES:
            raise ValueError(f"unknown mode {m!r}; expected 'latency' or 'throughput'")
        if m not in modes:
            modes.append(m)
    if not modes:
        raise ValueError("mode must name at least one of 'latency', 'throughput'")
    return modes


def _check_mode(mode):
    if mode not in _MODES:
        raise ValueError(f"unknown mode {mode!r}; expected 'latency' or 'throughput'")
    return mode


def _normalize_spec(spec):
    def _norm(value):
        if isinstance(value, dict):
            return {k: _norm(v) for k, v in value.items()}
        if isinstance(value, list):
            if len(value) == 1 and not isinstance(value[0], (list, dict)):
                return copy.deepcopy(value[0])
            return [_norm(v) for v in value]
        return value

    out = {}
    for key, value in spec.items():
        if key == _THREAD_TOP or key in _LIST_TOPS:
            value = normalize_container(key, value)
        out[key] = _norm(value)
    return out


def _merge_config(override):
    base = copy.deepcopy(_cfg.benchmark_config())
    if override is None:
        return validate_spec(_normalize_spec(base))
    if not isinstance(override, dict):
        raise ValueError(f"config must be a dict, got {override!r}")
    if not override:
        return validate_spec(_normalize_spec(base))
    merged = _deep_merge(base, dict(override))
    if _backend_mode_map(override.get("backend")):
        backend = merged["backend"]
        for name in _BACKENDS:
            backend.pop(name, None)
    return validate_spec(_normalize_spec(merged))


def _validate_scalar_key(key, value, path=None):
    label = path or key
    if isinstance(value, (list, tuple)):
        raise ValueError(
            f"config {label} is a single value, got {value!r} "
            "(do not wrap it in a list)"
        )
    if key == "samples":
        try:
            iv = int(value)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{label} must be an integer, got {value!r}") from e
        if iv < 1:
            raise ValueError(f"{label} must be >= 1, got {value!r}")
    elif key == "seed":
        if value is None:
            return
        if isinstance(value, str):
            return
        try:
            int(value)
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"{label} must be an integer or string, got {value!r}"
            ) from e
    elif key == "iterations":
        _validate_iterations_value(value, label)


def _leaf_alternatives(path, entry):
    if not isinstance(entry, dict):
        return [entry]
    for key in list(entry):
        value = entry[key]
        if isinstance(value, (list, tuple)):
            raise ValueError(
                f"config {path}.{key} must be a single value, got {value!r}; "
                "sweep via multiple container alternatives instead"
            )
    return [entry]


def _expand_config_spec(spec):
    def _alternatives(path, value):
        if isinstance(value, (list, tuple)):
            values = list(value)
            if not values:
                raise ValueError(
                    f"config {path} must be a non-empty list of alternatives, "
                    f"got {value!r}"
                )
            return values
        return [value]

    def _expand_value(path, value):
        if isinstance(value, dict):
            keys = list(value)
            choices = [_expand_value(f"{path}.{key}", value[key]) for key in keys]
            return [
                {key: copy.deepcopy(item) for key, item in zip(keys, combo)}
                for combo in itertools.product(*choices)
            ]
        if isinstance(value, (list, tuple)):
            return [
                item
                for alternative in _alternatives(path, value)
                for item in _expand_value(path, alternative)
            ]
        return [value]

    entries = []

    def _collect(prefix, node):
        for key, value in node.items():
            path = [*prefix, key]
            label = ".".join(str(part) for part in path)
            if not prefix and key == _THREAD_TOP:
                entries.append((path, _alternatives(label, value)))
            elif not prefix and key in _LIST_TOPS and isinstance(value, list):
                entries.append(
                    (
                        path,
                        [
                            entry
                            for i, alt in enumerate(value)
                            for entry in _leaf_alternatives(f"{key}[{i}]", alt)
                        ],
                    )
                )
            else:
                entries.append(([key], _expand_value(label, value)))

    _collect([], spec)
    paths = [p for p, _ in entries]
    choices = [c for _, c in entries]
    combos = []
    for combo in itertools.product(*choices):
        concrete = {}
        for path, value in zip(paths, combo):
            node = concrete
            for part in path[:-1]:
                nxt = node.get(part)
                if not isinstance(nxt, dict):
                    nxt = {}
                    node[part] = nxt
                node = nxt
            node[path[-1]] = copy.deepcopy(value)
        combos.append(concrete)
    return combos


def _concrete_configs(config):
    spec = _merge_config(config)
    combos = _expand_config_spec(spec)
    for combo in combos:
        validate_spec(combo)
    return spec, combos


def _tag_config_columns(df, config):
    if df is None or getattr(df, "empty", False):
        return df
    try:
        cols = config_param_columns(config)
    except Exception:
        return df
    try:
        n = len(df)
    except Exception:
        n = 0
    missing = {}
    for c, v in cols.items():
        if c in df.columns:
            continue
        if isinstance(v, (list, tuple)):
            if len(v) == 1:
                v = v[0]
            if isinstance(v, (list, tuple)):
                missing[c] = [copy.deepcopy(v) for _ in range(n)]
                continue
        missing[c] = v
    if not missing:
        return df
    try:
        extra = pd.DataFrame(missing, index=df.index)
        out = pd.concat([df, extra], axis=1)
        try:
            out.attrs.update(getattr(df, "attrs", {}) or {})
        except Exception:
            pass
        return out
    except Exception:  # pragma: no cover
        for c, v in missing.items():
            try:
                df[c] = v
            except Exception:
                continue
    return df


def _filter_bench_columns(df):
    if df is None or getattr(df, "empty", False):
        return df
    try:
        cols = list(df.columns)
    except Exception:
        return df
    keep = []
    for c in cols:
        s = str(c)
        if s in _BENCH_KEEP_META:
            keep.append(c)
            continue
        if s.startswith("data."):
            keep.append(c)
            continue
        if s.startswith("config."):
            if s == "config.backend" or s.startswith("config.backend."):
                continue
            keep.append(c)
            continue
        if s in ("time", "address", "size", "pid", "ip"):
            continue
        keep.append(c)
    try:
        ordered = [c for c in ("operations", "threads") if c in keep]
        ordered += [c for c in keep if c not in ordered]
        if ordered:
            if ordered == cols:
                return df
            return df[ordered]
    except Exception:
        pass
    return df


def _code_data(parsed, code):
    if code:
        parsed["code"] = sorted(code)
    return parsed


def _as_normalized_data(data):
    pages = set()
    if isinstance(data, dict):
        for page in data.get("code") or ():
            try:
                pages.add(int(page) & ~(mmap.PAGESIZE - 1))
            except (TypeError, ValueError):
                continue
    code = sorted(pages)
    if not data:
        return _code_data({"regs": {}, "mem": {}}, code)
    if isinstance(data, dict):
        regs = {}
        mem = {}
        heap = {}
        chars = set()
        for base, size in (data.get("heap") or {}).items():
            base = _heap_base(base)
            if base is None:
                continue
            try:
                heap[f"0x{base:x}"] = int(size)
            except (TypeError, ValueError):
                continue
        flat = {
            k: v
            for k, v in data.items()
            if k not in ("regs", "mem", "code", "heap", "chars")
        }
        if flat:
            parsed = _config_data({"data": flat})
            regs.update(parsed["regs"])
            mem.update(parsed["mem"])
            chars.update(parsed.get("chars") or ())
        for bucket in ("regs",):
            regs.update(_normalize_data_regs(data.get(bucket) or {}))
        for key, value in (data.get("mem") or {}).items():
            for addr, val in _mem_entries(str(key), value):
                mem[addr] = val
            chars.update(_char_range_addrs(str(key), value))
        for addr in data.get("chars") or ():
            try:
                chars.add(int(addr))
            except (TypeError, ValueError):
                continue
        out = _code_data({"regs": regs, "mem": mem}, code)
        if heap:
            out["heap"] = heap
        if chars:
            out["chars"] = sorted(chars)
        return out
    return _code_data(_config_data({"data": data}), code)


def _merge_data(base, override):
    b = _as_normalized_data(base)
    o = _as_normalized_data(override)
    b["regs"].update(o["regs"])
    for k, v in o["mem"].items():
        b["mem"][k] = v
    heap = dict(b.get("heap") or {})
    for key, value in (o.get("heap") or {}).items():
        _heap_record(heap, key, value)
    if heap:
        b["heap"] = heap
    chars = set(b.get("chars") or ()) | set(o.get("chars") or ())
    if chars:
        b["chars"] = sorted(chars)
    else:
        b.pop("chars", None)
    _code_data(b, set(b.get("code") or ()) | set(o.get("code") or ()))
    if not b.get("code"):
        b.pop("code", None)
    return b


def _merge_fallback_data(base, grown_list):
    merged = {
        "regs": dict((base or {}).get("regs") or {}),
        "mem": dict((base or {}).get("mem") or {}),
    }
    heap = dict((base or {}).get("heap") or {})
    code = set((base or {}).get("code") or ())
    chars = set((base or {}).get("chars") or ())
    for grown in grown_list or ():
        try:
            regs = (grown or {}).get("regs") or {}
            mem = (grown or {}).get("mem") or {}
            pages = (grown or {}).get("code") or ()
            grown_heap = (grown or {}).get("heap") or {}
            grown_chars = (grown or {}).get("chars") or ()
        except Exception:
            continue
        for k, v in regs.items():
            if k not in merged["regs"]:
                merged["regs"][k] = v
        for k, v in mem.items():
            merged["mem"].setdefault(k, v)
        for key, value in grown_heap.items():
            _heap_record(heap, key, value)
        code.update(pages)
        chars.update(grown_chars)
    if heap:
        merged["heap"] = heap
    if chars:
        merged["chars"] = sorted(chars)
    _code_data(merged, code)
    return merged


def _asm_region(file, target):
    text = _asm_read(file)
    target = asm_source_target(target)
    if not target:
        raise ValueError("a label or a `begin..end` region is required")
    begin, dotdot, end = target.partition("..")
    begin = begin.strip()
    end = end.strip() if dotdot else None
    if begin == end:
        raise ValueError(
            f"empty region {target!r}: {begin!r} and {end!r} are the same label"
        )
    bodies = {name: (position, size) for name, position, size in asm_labels(file)}
    known = ", ".join(n for n in bodies if not n.startswith(".")) or "none"
    if begin not in bodies:
        raise ValueError(f"cannot resolve {target!r}; labels: {known}")
    position, size = bodies[begin]
    if end is not None:
        if end not in bodies:
            raise ValueError(f"cannot resolve {end!r}; labels: {known}")
        if bodies[end][0] < position:
            raise ValueError(
                f"empty region {target!r}: {end!r} starts before {begin!r}"
            )
        size = bodies[end][0] - position
    out = _asm_body(text[position : position + size])
    if not out:
        raise ValueError(f"region {target!r} has no instructions")
    return "; ".join(out)


def _asm_body(text):
    out, returned = [], False
    arch = get_arch()
    comment = arch._ASM_COMMENT
    for raw in str(text or "").splitlines():
        for statement in raw.split(";"):
            line = " ".join(comment.sub(" ", statement).split())
            if not line:
                continue
            head, colon, rest = line.partition(":")
            if colon and get_arch().asm_name_regex().fullmatch(head.strip()):
                out.append(f"{head.strip()}:")
                line = rest.strip()
                returned = False
            if not line or line.startswith("."):
                continue
            if returned:
                continue
            mnemonic = line.split(" ", 1)[0].lower()
            try:
                returned = arch.is_return_mnemonic(mnemonic)
            except Exception:
                returned = False
            if not returned:
                out.append(line)
    while out and out[-1].endswith(":"):
        out.pop()
    return out


def _target_parts(target):
    if not isinstance(target, dict):
        return parse_code(target)

    unknown = sorted(str(key) for key in target if key not in _TARGET_KEYS)
    if unknown:
        raise ValueError(
            f"unknown target key(s) {', '.join(unknown)}; expected "
            "file, symbol, region, or asm"
        )
    file = target.get("file")
    symbol = target.get("symbol")
    reg = target.get("region")
    asm = target.get("asm")
    given = [
        label
        for label, value in (
            ("symbol", symbol),
            ("region", reg),
            ("asm", asm),
        )
        if value is not None
    ]
    if len(given) != 1:
        raise ValueError(
            "target must contain exactly one of 'asm', 'symbol', or 'region', "
            f"got {', '.join(given) or 'none'}"
        )
    if asm is not None:
        if file is not None:
            raise ValueError("target with 'asm' must not contain 'file'")
        return None, None, str(asm)
    if file is None or not str(file).strip():
        raise ValueError(f"target {target!r} needs a non-empty 'file'")
    file = str(file).strip()
    if symbol is not None:
        if isinstance(symbol, (list, tuple)):
            raise ValueError(
                f"target symbol {symbol!r} must be a single symbol; use "
                "'region' or BEGIN..END for a range"
            )
        resolved = _region(symbol)
        if isinstance(resolved, tuple):
            raise ValueError(
                f"target symbol {symbol!r} is a region; use 'region' instead"
            )
        return file, resolved, None
    reg = _region(reg)
    if not isinstance(reg, tuple):
        raise ValueError(
            f"target region {target.get('region')!r} must be BEGIN..END; e.g. "
            "{'file': 'a.out', 'region': ['hot_begin', 'hot_end']}"
        )
    return file, reg, None


def _resolve_target(target=None, name=None):
    if target is None:
        raise TypeError(
            "pass target= as a dict such as "
            f"{{'asm': {_ARCH_DEFAULTS._ASM_EXAMPLE!r}}}, "
            "{'file': 'a.out', 'symbol': 'main'}, or "
            "{'file': 'a.out', 'region': ['hot_begin', 'hot_end']}; "
            "short strings also work, e.g. "
            f"target={_ARCH_DEFAULTS._SHORT_ASM_EXAMPLE!r} or target='a.out:main'"
        )
    raw = target
    file, resolved, code = _target_parts(target)
    if code is not None and file is None:
        return None, None, code, name, raw
    if file is None:
        raise ValueError(
            f"invalid target {target!r}; pass an asm snippet, FILE:SYMBOL, or "
            "FILE:BEGIN..END"
        )
    snippet = asm_source_code(file, resolved)
    if snippet:
        code = snippet
        name = name or asm_source_target(resolved)
        return None, None, code, name, raw
    if _is_asm_source(file):
        raise ValueError(f"cannot resolve {resolved!r} in {file!r}")
    return file, resolved, code, name, raw


def _is_char_target(label):
    name = (
        str(label or "")
        .split("..", maxsplit=1)[0]
        .split("@", maxsplit=1)[0]
        .strip()
        .lower()
    )
    name = name.split("(", maxsplit=1)[0].strip()
    return name.startswith("str") or name in ("basename", "dirname")


def _bench_to_json(self, *args, **kwargs):
    if not args and set(kwargs) <= {"indent"}:
        return to_json(self, **kwargs)
    return pd.DataFrame.to_json(self, *args, **kwargs)


def _benchmark_frame(df):
    df.to_json = MethodType(_bench_to_json, df)
    return df


def _needs_slots(models, data):
    try:
        if models is not None and len(models) > 1:
            return True
    except Exception:
        pass
    try:
        regs = (data or {}).get("regs") or {}
        for value in regs.values():
            if isinstance(value, (list, tuple)):
                return True
        mem = (data or {}).get("mem") or {}
        for value in mem.values():
            if isinstance(value, (list, tuple)):
                return True
    except Exception:
        pass
    return False


def _explicit_sequence_keys(data):
    try:
        columns = data_param_columns(data)
    except Exception:
        return []
    return [key for key, value in columns.items() if isinstance(value, (list, tuple))]


def _slot_columns(buf, meta, models, data, indices=None):
    if buf is None or not isinstance(meta, dict):
        return None
    try:
        n = int(meta.get("k", 0) or 0) - 1
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    try:
        reg_col = dict(meta.get("reg_col") or {})
        val_col = dict(meta.get("val_col") or {})
    except Exception:
        return None
    if not reg_col and not val_col:
        return None
    l1i_set = set(meta.get("l1i_addrs") or ())
    pinned = _pinned_mem(data)
    wanted_mem = set()
    try:
        wanted_mem |= {
            addr
            for addr in _collect_mem_addrs(models or [])
            if not _hidden_heap_addr(data, addr, pinned)
        }
    except Exception:
        pass
    try:
        for key in (data or {}).get("mem") or {}:
            s = str(key).strip()
            if s.endswith(":"):
                s = s[:-1].strip()
            addr = int(s, 0)
            if not _hidden_heap_addr(data, addr, pinned):
                wanted_mem.add(addr)
    except (TypeError, ValueError):
        pass
    reg_names = [name for name in (meta.get("reg_names") or ()) if name in reg_col]
    mem_addrs = [
        a
        for a in (meta.get("mem_addrs") or ())
        if a in val_col and a in wanted_mem and a not in l1i_set
    ]
    if not reg_names and not mem_addrs:
        return None
    series = {}
    try:
        idx = None
        if indices is not None:
            try:
                idx = np.asarray(list(indices), dtype=np.int64)
                idx = idx[(idx >= 0) & (idx < n)]
                if idx.size == 0:
                    return None
            except Exception:
                idx = None
        mask = np.uint64(0xFFFFFFFFFFFFFFFF)
        for name in reg_names:
            col = int(reg_col[name])
            vals = np.asarray(buf[col, 1 : n + 1], dtype=np.uint64)[::-1]
            if idx is not None:
                try:
                    vals = vals[idx]
                except Exception:
                    pass
            try:
                canon = _canonical_data_reg_key(name)
            except Exception:
                canon = str(name).strip().lower()
            series[f"data.{canon}"] = (vals & mask).tolist()
        for addr in mem_addrs:
            col = int(val_col[addr])
            vals = np.asarray(buf[col, 1 : n + 1], dtype=np.uint64)[::-1]
            if idx is not None:
                try:
                    vals = vals[idx]
                except Exception:
                    pass
            series[f"data.0x{int(addr):x}"] = (vals & mask).tolist()
    except (TypeError, ValueError, IndexError):
        return None
    return series or None


def _argv_words(file, argv):
    if argv is None:
        return None
    if isinstance(argv, str):
        argv = shlex.split(argv)
    words = [str(a) for a in argv]
    if words and not words[0]:
        words[0] = str(file) if file else "a.out"
    return words or [str(file) if file else "a.out"]


def _env_words(env):
    if env is None:
        return None
    if isinstance(env, str):
        env = [env]
    words = [str(e) for e in env]
    if any("=" not in w for w in words):
        raise ValueError(f"env entries must be KEY=VALUE, got {env!r}")
    return words or None


def _check_argv_regs(data, argv):
    if not argv:
        return
    taken = dict(zip(get_arch()._ARGV_REGS, ("argc", "argv", "envp")))
    for reg in (data or {}).get("regs") or {}:
        try:
            canon = get_arch().canonical_register(_canonical_data_reg_key(reg))
        except Exception:
            canon = str(reg).strip().lower()
        if canon in taken:
            raise ValueError(
                f"argv already sets {canon} to {taken[canon]}; drop --data.{canon} "
                f"or drop the argv arguments"
            )


def _has_argv_data(data):
    if not isinstance(data, dict):
        return False
    regs = data.get("regs") or {}
    if not isinstance(regs, dict):
        return False
    try:
        wanted = {get_arch().canonical_register(r) for r in get_arch()._ARGV_REGS}
    except Exception:
        wanted = set(get_arch()._ARGV_REGS)
    for reg in regs:
        try:
            canon = get_arch().canonical_register(_canonical_data_reg_key(reg))
        except Exception:
            canon = str(reg).strip().lower()
        if canon in wanted:
            return True
    return False


def _debug_json(title, obj):
    try:
        text = dumps_json(obj, indent=2)
    except Exception:  # pragma: no cover
        try:
            text = str(obj)
        except Exception:
            text = "<unprintable>"
    _debug_log(f"{title}:\n{text}")


def _json_key(value):
    if isinstance(value, dict):
        return tuple(sorted((str(k), _json_key(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_json_key(v) for v in value)
    if isinstance(value, set):
        return tuple(sorted(_json_key(v) for v in value))
    try:
        hash(value)
    except TypeError:
        return repr(value)
    return value


def _column_uniques(results, columns):
    try:
        return results.nunique(dropna=False)
    except TypeError:
        counts = {}
        for column in columns:
            try:
                counts[column] = int(results[column].nunique(dropna=False))
            except TypeError:
                counts[column] = len({_json_key(v) for v in results[column].tolist()})
            except Exception:
                counts[column] = None
        return pd.Series(counts)
    except Exception:
        return None


def _system_status():
    try:
        from . import tune  # pylint: disable=no-name-in-module

        result = tune.status()
    except Exception:
        return None
    if result is None:
        return None
    try:
        if isinstance(result, dict):
            return _json_safe(result)
        attrs = getattr(result, "attrs", {}) or {}
        if isinstance(attrs, dict) and "profile" in attrs:
            return _json_safe(attrs.get("profile"))
        records = result.to_dict(orient="records")
        return _json_safe(records)
    except Exception:
        return None


def _record_envelope(df):
    rec = _as_records(df)
    attrs = getattr(df, "attrs", {}) or {}
    config = dict(attrs.get("config", {}) or {})
    info = dict(attrs.get("info", {}) or {})
    data = attrs.get("data", None)
    binary = info.get("binary") if isinstance(info, dict) else None
    run_id = _id_hash(data, config, binary)
    try:
        file_label = _text(rec["file"].iloc[0]) if len(rec) else ""
        name = _text(rec["name"].iloc[0]) if len(rec) else ""
    except Exception:
        file_label = name = ""
    file_label = file_label or _text(attrs.get("file")) or ""
    name = name or _text(attrs.get("name")) or ""
    if run_id and name:
        name = f"{name}-{run_id}"
    if isinstance(info, dict):
        host = info.get("hostname")
        if host is None:
            try:
                host = hostname()
            except Exception:
                host = None
        system = info.get("system")
        if system is None:
            system = _system_status()
        info = {"cpu": info.get("cpu"), "hostname": host, "system": system}
    drop = {"file", "name", "time"}
    try:
        if len(rec):
            for col in ("file", "name"):
                if col in rec.columns and rec[col].nunique() > 1:
                    drop.discard(col)
    except Exception:
        pass
    results = rec.drop(columns=[c for c in drop if c in rec.columns])
    try:
        columns = list(results.columns)
    except Exception:
        columns = []
    flat_all = []
    nested_all = {}
    has_config = "config" in columns
    has_data = "data" in columns
    for column in columns:
        head, _, rest = str(column).partition(".")
        if head == "config" and rest and not has_config:
            parts = tuple(p for p in rest.split(".") if p)
            if parts:
                nested_all.setdefault(head, []).append((column, parts))
                continue
        elif head == "data" and rest and not has_data:
            parts = tuple(p for p in rest.split(".") if p)
            if parts:
                nested_all.setdefault(head, []).append((column, parts))
                continue
        flat_all.append(column)
    try:
        nrows = len(results)
    except Exception:
        nrows = 0
    shared = {}
    flat_cols = list(flat_all)
    nested_heads = dict(nested_all)
    vary_columns = list(columns)
    if nrows > 32 and columns:
        uniq = _column_uniques(results, columns)
        if uniq is not None:
            try:
                const = set(uniq[uniq == 1].index.tolist())
            except Exception:
                const = set()
            if const:
                flat_cols = []
                nested_heads = {}
                vary_columns = []
                for column in flat_all:
                    if column in const:
                        try:
                            v = results[column].iloc[0]
                        except Exception:  # pragma: no cover
                            vary_columns.append(column)
                            flat_cols.append(column)
                            continue
                        try:
                            v = _json_scalar(v)
                        except Exception:
                            pass
                        if isinstance(v, (dict, list, tuple, set)):
                            flat_cols.append(column)
                            vary_columns.append(column)
                            continue
                        shared[column] = v
                    else:
                        flat_cols.append(column)
                        vary_columns.append(column)
                for head, spec in nested_all.items():
                    kept = []
                    for column, parts in spec:
                        if column in const:
                            try:
                                v = results[column].iloc[0]
                            except Exception:  # pragma: no cover
                                kept.append((column, parts))
                                vary_columns.append(column)
                                continue
                            try:
                                v = _json_scalar(v)
                            except Exception:
                                pass
                            if v is None:
                                continue
                            if isinstance(v, (dict, list, tuple, set)):
                                kept.append((column, parts))
                                vary_columns.append(column)
                                continue
                            node = shared.setdefault(head, {})
                            for part in parts[:-1]:
                                nxt = node.get(part)
                                if not isinstance(nxt, dict):
                                    nxt = {}
                                    node[part] = nxt
                                node = nxt
                            node[parts[-1]] = v
                        else:
                            kept.append((column, parts))
                            vary_columns.append(column)
                    if kept:
                        nested_heads[head] = kept
    if vary_columns:
        try:
            vary_results = results[vary_columns]
        except Exception:
            vary_results = results
    else:
        try:
            vary_results = results.iloc[0:0]
        except Exception:
            vary_results = results
    try:
        col_lists = vary_results.to_dict(orient="list")
    except Exception:  # pragma: no cover
        col_lists = {}
        for col in list(vary_results.columns):
            try:
                col_lists[col] = vary_results[col].tolist()
            except Exception:
                col_lists[col] = [None] * nrows
    for col in list(vary_results.columns):
        try:
            dtype = vary_results[col].dtype
        except Exception:
            dtype = None
        if dtype is not None:
            try:
                if pd.api.types.is_integer_dtype(dtype) or pd.api.types.is_bool_dtype(
                    dtype
                ):
                    continue
                if pd.api.types.is_float_dtype(dtype):
                    try:
                        arr = vary_results[col].to_numpy(dtype=float, copy=False)
                        if bool(np.isfinite(arr).all()):
                            continue
                        finite = np.isfinite(arr)
                        vals = arr.tolist()
                        for i, ok in enumerate(finite):
                            if not ok:
                                vals[i] = None
                        col_lists[col] = vals
                        continue
                    except Exception:
                        pass
                try:
                    if not bool(vary_results[col].isna().any()):
                        continue
                except Exception:
                    pass
            except Exception:
                pass
        try:
            vals = col_lists.get(col, [])
            col_lists[col] = [_json_scalar(v) for v in vals]
        except Exception:
            pass
    rows = []
    if nrows and (flat_cols or nested_heads):
        try:
            n = len(next(iter(col_lists.values()))) if col_lists else 0
        except Exception:
            n = nrows
        flat_lists = [(column, col_lists.get(column)) for column in flat_cols]
        nested_specs = [
            (
                head,
                [(col_lists.get(column), parts) for column, parts in spec],
            )
            for head, spec in nested_heads.items()
        ]
        for i in range(n):
            out = {}
            for column, values in flat_lists:
                try:
                    out[column] = values[i]
                except Exception:
                    continue
            for head, spec in nested_specs:
                built = {}
                for values, parts in spec:
                    try:
                        value = values[i]
                    except Exception:
                        continue
                    if value is None:
                        continue
                    if len(parts) == 1:
                        built[parts[0]] = value
                        continue
                    node = built
                    for part in parts[:-1]:
                        nxt = node.get(part)
                        if not isinstance(nxt, dict):
                            nxt = {}
                            node[part] = nxt
                        node = nxt
                    node[parts[-1]] = value
                if built:
                    out[head] = built
            rows.append(out)
    if not vary_columns and nrows:
        try:
            rows = [{} for _ in range(int(nrows))]
        except Exception:
            pass
    env = {
        "file": file_label,
        "name": name,
        "id": run_id,
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "info": info,
        "output": rows,
    }
    if shared:
        env["shared"] = shared
    if attrs.get("analyze") is True:
        analyze = {"columns": list(rec.columns)}
        for key in ("file", "name"):
            if key in attrs:
                analyze[key] = _json_safe(attrs.get(key))
        env["analyze"] = analyze
    return env


def _json_int(value):
    if -(1 << 63) <= value < (1 << 64):
        return value
    return hex(value)


def _json_safe(value):
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, int) and not isinstance(value, bool):
        return _json_int(value)
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def _json_scalar(value):
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return _json_int(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return value
    if isinstance(value, np.generic):
        return _json_scalar(value.item())
    if isinstance(value, (dict, list, tuple)):
        return _json_safe(value)
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    return value


def _runnable_key(
    mode,
    code,
    setup,
    teardown,
    data,
    models,
    branch_cfg,
    argv_frame,
    map_name,
    repeat,
):
    return (
        mode,
        _stable(code),
        _stable(setup),
        _stable(teardown),
        _stable(data),
        _stable(models),
        _stable(branch_cfg),
        _stable(argv_frame),
        str(map_name or ""),
        int(repeat),
    )


def _collect(
    config,
    iterations,
    runs,
    mode,
    code,
    setup,
    teardown,
    models,
    events,
    indices,
    overhead,
    levels,
    predictable,
    rng,
    arch,
    data=None,
    map_name=None,
    branch_cfg=None,
    mem_levels=None,
    extra_addrs=None,
    tlb_levels=None,
    argv_frame=None,
    debug=False,
    slots_out=None,
    overhead_iterations=None,
    raw_counters=None,
    raw_out=None,
    stack_info=None,
    sample_runs=None,
    force_guard=False,
    probe_out=None,
    repeat=1,
    check_runnable=True,
):
    events = _names(events)
    all_events = list(events)
    memory_positions = [
        index for index, event in enumerate(all_events) if core._is_memory_event(event)
    ]
    memory_events = [all_events[index] for index in memory_positions]
    timed_positions = [
        index
        for index, event in enumerate(all_events)
        if not core._is_memory_event(event)
    ]
    timed_events = [all_events[index] for index in timed_positions]
    if indices is None:
        raw_indices = [None] * len(all_events)
    elif isinstance(indices, (list, tuple)):
        raw_indices = list(indices)
    else:
        raw_indices = [indices] * len(all_events)
    timed_indices = [
        raw_indices[index] if index < len(raw_indices) else None
        for index in timed_positions
    ]
    asm_events = timed_events or [_DURATION_TIME]
    asm_indices = timed_indices if timed_events else [None]
    n_events = len(all_events)
    n_timed = len(timed_events)
    sequence_keys = _explicit_sequence_keys(data)
    track_sequence = bool(sequence_keys) and not predictable and mode != "throughput"
    stack_info = _prepare_stack_info(stack_info, iterations, mode, rng)
    try:
        full_asm, _meta, per_iter_buf = _build_loop_asm(
            iterations,
            mode,
            code,
            setup,
            teardown,
            models,
            asm_events,
            asm_indices,
            levels,
            predictable,
            rng,
            arch,
            data=data,
            branch_cfg=branch_cfg,
            mem_levels=mem_levels,
            extra_addrs=extra_addrs,
            tlb_levels=tlb_levels,
            argv_frame=argv_frame,
            stack_info=stack_info,
            force_guard=force_guard,
            repeat=repeat,
        )
    except Exception as ex:
        _asm_error(code, ex)
    try:
        code_bytes = arch.assemble(full_asm)
    except Exception as ex:
        _asm_error(code, ex)

    page = _jit_page(code_bytes, in_use=True)
    try:
        try:
            _write_jit_map(
                ctypes.addressof(ctypes.c_char.from_buffer(page)),
                len(code_bytes),
                map_name or ",".join(events),
            )
        except Exception:
            pass

        inputs = np.zeros((iterations + 1, 1), dtype=np.uint64)
        n_samples = 1 if mode == "throughput" else iterations
        outputs = np.zeros((n_samples, len(asm_events)), dtype=np.uint64)

        data_ptr = per_iter_buf.ctypes.data if per_iter_buf is not None else None
        args = _Args(iterations, inputs.ctypes.data, outputs.ctypes.data, data_ptr)
        fn = ctypes.CFUNCTYPE(None, ctypes.POINTER(_Args))(
            ctypes.addressof(ctypes.c_char.from_buffer(page))
        )

        oh = np.array(
            np.nan_to_num(
                np.broadcast_to(np.asarray(overhead, dtype=np.float64), (n_events,)),
                nan=0.0,
            ),
            dtype=np.float64,
            copy=True,
        )
        if memory_positions:
            oh[memory_positions] = 0.0
        try:
            if (
                mode == "throughput"
                and overhead_iterations
                and iterations
                and int(overhead_iterations) != int(iterations)
            ):
                oh = oh * (float(iterations) / float(overhead_iterations))
        except (TypeError, ValueError, ZeroDivisionError):
            pass
        if debug:
            _debug_log(
                f"harness asm (iterations={iterations} runs={runs} mode={mode} "
                f"events={all_events}):\n{_left_align_asm(full_asm)}"
            )
        if check_runnable:
            _check_target_runnable(
                fn,
                args,
                map_name,
                key=_runnable_key(
                    mode,
                    code,
                    setup,
                    teardown,
                    data,
                    models,
                    branch_cfg,
                    argv_frame,
                    map_name,
                    repeat,
                ),
                config=config,
            )
        budget = int(_available_memory() * _RUN_MEMORY_FRACTION)
        single_thread = _measure_threads_count() <= 1 and not debug
        output_scope = (
            _fake_output(config) if single_thread else contextlib.nullcontext()
        )
        if mode == "throughput":
            diffs = np.full((runs, n_events), np.nan)
            raw_all = np.full((runs, n_events), np.nan)
            with (
                _numa_guard(config),
                _affinity_guard(config),
                _priority_guard(config),
                output_scope,
            ):
                for i in range(runs):
                    _refresh_per_iter_data(
                        per_iter_buf,
                        _meta,
                        iterations,
                        models,
                        levels,
                        predictable,
                        rng,
                        arch,
                        data=data,
                        branch_cfg=branch_cfg,
                        mem_levels=mem_levels,
                        extra_addrs=extra_addrs,
                        tlb_levels=tlb_levels,
                    )
                    if memory_events:
                        core.reset_memory_peaks(memory_events)
                    _run_measured(
                        fn,
                        args,
                        map_name,
                        i,
                        config,
                        budget=budget,
                        raw_counters=raw_counters,
                        raw_out=raw_out,
                        managed_output=single_thread,
                    )
                    raw = np.zeros(n_events, dtype=np.float64)
                    if timed_positions:
                        timed_raw = np.asarray(outputs, dtype=np.float64)[0]
                        raw[timed_positions] = timed_raw[:n_timed]
                    if memory_events:
                        memory_values = core.read_memory_events(memory_events)
                        for pos, event in zip(memory_positions, memory_events):
                            raw[pos] = float(memory_values.get(event, 0) or 0)
                    raw_all[i] = raw
                    diffs[i] = np.maximum(raw - oh, 0.0)
                    if debug:
                        _debug_log(
                            f"run {i}: {dict(zip(all_events, diffs[i].tolist()))}"
                        )
            with np.errstate(invalid="ignore"), _ignore_runtime_warnings():
                result = (
                    np.nanmin(diffs, axis=0) if runs else np.full((n_events,), np.nan)
                )
            if sample_runs is not None:
                _throughput_fallback_by_sample(
                    diffs, raw_all, oh, events, sample_runs, debug
                )
            else:
                all_nan = [
                    e
                    for e in range(n_events)
                    if runs and bool(np.all(np.isnan(diffs[:, e])))
                ]
                _fallback_all_nan_to_raw(diffs, raw_all, result, oh, events, debug)
                for e in all_nan:
                    try:
                        if np.isfinite(result[e]):
                            diffs[:, e] = result[e]
                    except (TypeError, ValueError):
                        continue
            with np.errstate(invalid="ignore"):
                return diffs

        diffs = np.full((runs, iterations, n_events), np.nan)
        raw_min = np.full((n_events,), np.inf, dtype=np.float64)
        run_sequences = []
        with (
            _numa_guard(config),
            _affinity_guard(config),
            _priority_guard(config),
            output_scope,
        ):
            for i in range(runs):
                _refresh_per_iter_data(
                    per_iter_buf,
                    _meta,
                    iterations,
                    models,
                    levels,
                    predictable,
                    rng,
                    arch,
                    data=data,
                    branch_cfg=branch_cfg,
                    mem_levels=mem_levels,
                    extra_addrs=extra_addrs,
                    tlb_levels=tlb_levels,
                )
                if track_sequence:
                    try:
                        run_slots = _slot_columns(per_iter_buf, _meta, models, data)
                        cols = [run_slots.get(key) for key in sequence_keys]
                        if all(
                            col is not None and len(col) == iterations for col in cols
                        ):
                            run_sequences.append(list(zip(*cols)))
                        else:
                            run_sequences.append(None)
                    except Exception:
                        run_sequences.append(None)
                if memory_events:
                    core.reset_memory_peaks(memory_events)
                _run_measured(
                    fn,
                    args,
                    map_name,
                    i,
                    config,
                    budget=budget,
                    raw_counters=raw_counters,
                    raw_out=raw_out,
                    managed_output=single_thread,
                )
                raw = np.zeros((iterations, n_events), dtype=np.float64)
                if timed_positions:
                    timed_raw = np.asarray(outputs, dtype=np.float64)
                    raw[:, timed_positions] = timed_raw[:, :n_timed]
                if memory_events:
                    memory_values = core.read_memory_events(memory_events)
                    for pos, event in zip(memory_positions, memory_events):
                        raw[:, pos] = float(memory_values.get(event, 0) or 0)
                np.minimum(raw_min, raw.min(axis=0), out=raw_min)
                diffs[i] = np.maximum(raw - oh, 0.0)
                if debug:
                    try:
                        with _ignore_runtime_warnings():
                            per_min = np.nanmin(diffs[i], axis=0)
                            per_med = np.nanmedian(diffs[i], axis=0)
                    except Exception:
                        per_min = per_med = None
                    _debug_log(
                        f"run {i}: "
                        f"min={dict(zip(all_events, np.asarray(per_min).tolist()))} "
                        f"median={dict(zip(all_events, np.asarray(per_med).tolist()))}"
                    )
        randomized = (
            isinstance(branch_cfg, dict)
            and branch_cfg.get("prediction") == "unpredictable"
        )
        if probe_out is not None and mode != "throughput":
            try:
                _detail_slots = (
                    _slot_columns(per_iter_buf, _meta, models, data)
                    if _needs_slots(models, data)
                    else None
                )
            except Exception:
                _detail_slots = None
            try:
                _detail = _aggregate_over_runs(diffs, events, minimize=not randomized)
                probe_out.append((np.asarray(_detail, dtype=float), _detail_slots))
            except Exception:
                pass
        if (
            track_sequence
            and run_sequences
            and all(sequence is not None for sequence in run_sequences)
        ):
            groups = {}
            for run, sequence in enumerate(run_sequences):
                for index, key in enumerate(sequence):
                    groups.setdefault(tuple(key), []).append(diffs[run, index])
            keys = list(groups)
            with np.errstate(invalid="ignore"), _ignore_runtime_warnings():
                result = np.vstack(
                    [np.nanmean(np.asarray(groups[key]), axis=0) for key in keys]
                )
            if slots_out is not None:
                slots_out.append(
                    {
                        name: [key[index] for key in keys]
                        for index, name in enumerate(sequence_keys)
                    }
                )
            return result
        if slots_out is not None and mode != "throughput" and not track_sequence:
            try:
                if _needs_slots(models, data):
                    _slots = _slot_columns(per_iter_buf, _meta, models, data)
                else:
                    _slots = None
            except Exception:
                _slots = None
            if _slots:
                try:
                    slots_out.append(_slots)
                except Exception:
                    pass
        result = _aggregate_over_runs(diffs, events, minimize=not randomized)
        _fallback_all_nan_to_raw_min(diffs, raw_min, result, oh, events, debug)
        return result

    finally:
        _jit_release(page)


def _is_timing_event(event):
    if core._is_memory_event(event):
        return False
    name = str(core._event_base(event) or event).strip().lower()
    if "cycle" in name or name.endswith(("clock", "time")):
        return True
    try:
        typ, config, _ = core.resolve(event)
    except Exception:
        return False
    return (typ == core._PERF_TYPE_HARDWARE and config in (0, 6, 7, 8, 9)) or (
        typ == core._PERF_TYPE_SOFTWARE and config in (0, 1, 9)
    )


def _aggregate_over_runs(values, events, axis=0, minimize=True):
    arr = np.asarray(values, dtype=float)
    events = list(events or ())
    with _ignore_runtime_warnings(), np.errstate(invalid="ignore"):
        if not minimize:
            return np.nanmean(arr, axis=axis)
        result = np.nanmin(arr, axis=axis)
        counts = [i for i, event in enumerate(events) if not _is_timing_event(event)]
        if not counts:
            return result
        means = np.nanmean(np.take(arr, counts, axis=-1), axis=axis)
    result = np.array(result, dtype=float, copy=True)
    if arr.ndim == 2:
        result[counts] = means
    else:
        result[:, counts] = means
    return result


def _throughput_sample_rows(values, samples, runs, events, minimize=True):
    events = list(events or ())
    n_events = len(events)
    try:
        n_samples = max(1, int(samples))
    except (TypeError, ValueError):
        n_samples = 1
    try:
        sample_runs = max(1, int(runs))
    except (TypeError, ValueError):
        sample_runs = 1
    arr = np.asarray(values, dtype=float)
    if arr.size == 0:
        return np.full((n_samples, n_events), np.nan, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(-1, n_events)
    rows = int(arr.shape[0])
    if rows == n_samples * sample_runs:
        grouped = arr.reshape(n_samples, sample_runs, arr.shape[1])
        out = _aggregate_over_runs(grouped, events, axis=1, minimize=minimize)
        return np.asarray(out, dtype=float).reshape(n_samples, arr.shape[1])
    if rows == n_samples:
        return arr
    if sample_runs > 1 and rows % sample_runs == 0:
        groups = rows // sample_runs
        grouped = arr.reshape(groups, sample_runs, arr.shape[1])
        out = _aggregate_over_runs(grouped, events, axis=1, minimize=minimize)
        return np.asarray(out, dtype=float).reshape(groups, arr.shape[1])
    out = _aggregate_over_runs(arr, events, minimize=minimize)
    return np.asarray(out, dtype=float).reshape(1, arr.shape[1])


def _calibrated_overhead(result, mode=None):
    arr = np.asarray(result, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(-1, 1)
    if arr.size == 0:
        return np.asarray([], dtype=float)
    with np.errstate(invalid="ignore"), _ignore_runtime_warnings():
        if mode == "throughput":
            return np.asarray(np.nanmin(arr, axis=0), dtype=float)
        out = []
        for column in range(arr.shape[1]):
            values = arr[:, column]
            values = values[np.isfinite(values)]
            if not values.size:
                out.append(np.nan)
                continue
            if values.size >= 10:
                keep = max(1, values.size - max(1, values.size // 10))
                values = np.partition(values, keep - 1)[:keep]
            out.append(float(np.mean(values)))
    return np.asarray(out, dtype=float)


def _apply_memory_baseline(values, events, baseline):
    if not baseline:
        return values
    try:
        arr = np.array(values, dtype=np.float64, copy=True)
        names = list(_names(events))
        if arr.ndim == 1:
            if len(names) != 1:
                return values
            arr = arr.reshape(-1, 1)
        for index, event in enumerate(names):
            if index >= arr.shape[-1]:
                break
            if event not in baseline or not core._is_memory_event(event):
                continue
            arr[..., index] = np.maximum(arr[..., index] - float(baseline[event]), 0.0)
        return arr
    except Exception:
        return values


def _zero_memory_overhead(values, events):
    try:
        token_list = list(_names(events))
        mask = np.asarray(
            [core._is_memory_event(event) for event in token_list], dtype=bool
        )
        if not mask.any():
            return values
        arr = np.array(
            np.broadcast_to(np.asarray(values, dtype=np.float64), (len(token_list),)),
            dtype=np.float64,
            copy=True,
        )
        arr[mask] = 0.0
        return arr
    except Exception:
        return values


def _fallback_all_nan_to_raw(diffs, raw_all, result, overhead, events, debug=False):
    raw_arr = np.asarray(raw_all)
    try:
        with _ignore_runtime_warnings():
            if raw_arr.ndim == 2:
                raw_min = np.nanmin(raw_arr, axis=0)
            elif raw_arr.ndim == 3:
                raw_min = np.nanmin(raw_arr, axis=(0, 1))
            else:
                return None
    except Exception:
        return None
    return _fallback_all_nan_to_raw_min(diffs, raw_min, result, overhead, events, debug)


def _fallback_all_nan_to_raw_min(diffs, raw_min, result, overhead, events, debug=False):
    diffs_arr = np.asarray(diffs)
    try:
        raw_min_arr = np.asarray(raw_min, dtype=float).reshape(-1)
    except Exception:
        return
    result_arr = np.asarray(result)
    names = list(events or [])
    n_events = len(names)
    if n_events == 0:
        try:
            n_events = int(result_arr.shape[-1])
        except Exception:
            return
    try:
        oh = np.asarray(overhead, dtype=float).reshape(-1)
    except Exception:
        oh = np.full((n_events,), 0.0)
    for e in range(n_events):
        try:
            oh_e = float(oh[e]) if e < oh.size else 0.0
        except Exception:
            oh_e = 0.0
        if math.isnan(oh_e):
            oh_e = 0.0
        if e >= raw_min_arr.size:
            continue
        raw_min = raw_min_arr[e]
        if raw_min is None or not bool(np.isfinite(raw_min)):
            continue
        if diffs_arr.ndim == 2:
            if e >= diffs_arr.shape[1]:
                continue
            if e >= result_arr.shape[0]:
                continue
            if not bool(np.isnan(result_arr[e])):
                continue
            corrected = float(float(raw_min) - float(oh_e))
            if math.isnan(corrected):
                continue
            corrected = max(corrected, 0.0)
            result_arr[e] = float(corrected)
            col = diffs_arr[:, e]
            if bool(np.all(np.isnan(col))) and len(col):
                diffs_arr[0, e] = float(corrected)
        elif diffs_arr.ndim == 3:
            if e >= diffs_arr.shape[2]:
                continue
            if result_arr.ndim == 2:
                if e >= result_arr.shape[1]:
                    continue
                if not bool(np.all(np.isnan(result_arr[:, e]))):
                    continue
            elif result_arr.ndim == 1:
                if result_arr.size != n_events:
                    continue
                if not bool(np.isnan(result_arr[e])):
                    continue
            else:
                continue
            corrected = float(float(raw_min) - float(oh_e))
            if math.isnan(corrected):
                continue
            corrected = max(corrected, 0.0)
            if result_arr.ndim == 2:
                result_arr[:, e] = float(corrected)
            else:
                result_arr[e] = float(corrected)
            col = diffs_arr[:, :, e]
            if bool(np.all(np.isnan(col))):
                diffs_arr[0, 0, e] = float(corrected)
        else:
            continue
        name = names[e] if e < len(names) else e
        msg = (
            f"all {diffs_arr.shape[0]} run(s) for event {name!r} "
            f"were < overhead ({oh.tolist()}); "
            f"returning overhead-corrected minimum {float(corrected)} "
            f"(raw {float(raw_min)} minus overhead {float(oh_e)})"
        )
        warnings.warn(msg, RuntimeWarning, stacklevel=3)
        if debug:
            _debug_log(msg)


def _throughput_fallback_by_sample(
    diffs, raw_all, overhead, events, sample_runs, debug=False
):
    diffs_arr = np.asarray(diffs)
    raw_arr = np.asarray(raw_all)
    if diffs_arr.ndim != 2 or raw_arr.ndim != 2:
        return
    try:
        sample_runs = max(1, int(sample_runs))
    except (TypeError, ValueError):
        return
    rows = int(diffs_arr.shape[0])
    if rows == 0 or rows % sample_runs:
        return
    n_events = min(diffs_arr.shape[1], raw_arr.shape[1])
    names = list(events or ())
    try:
        oh = np.asarray(overhead, dtype=float).reshape(-1)
    except (TypeError, ValueError):
        oh = np.full((n_events,), 0.0)
    corrected = {}
    for start in range(0, rows, sample_runs):
        block = diffs_arr[start : start + sample_runs]
        raw_block = raw_arr[start : start + sample_runs]
        for e in range(n_events):
            if not bool(np.all(np.isnan(block[:, e]))):
                continue
            with _ignore_runtime_warnings():
                raw_min = float(np.nanmin(raw_block[:, e]))
            if not np.isfinite(raw_min):
                continue
            try:
                oh_e = float(oh[e]) if e < oh.size else 0.0
            except (TypeError, ValueError):
                oh_e = 0.0
            if math.isnan(oh_e):
                oh_e = 0.0
            value = float(raw_min) - float(oh_e)
            if math.isnan(value):
                continue
            value = max(value, 0.0)
            block[:, e] = value
            corrected.setdefault(e, []).append(value)
    for e, values in corrected.items():
        name = names[e] if e < len(names) else e
        msg = (
            f"{len(values)} throughput sample(s) for event {name!r} "
            f"were < overhead ({oh.tolist()}); returning overhead-corrected "
            f"minima (e.g. {float(values[-1])})"
        )
        warnings.warn(msg, RuntimeWarning, stacklevel=4)
        if debug:
            _debug_log(msg)


def _normalize_groups(event):
    event = expand_aliases(event)
    configured = _cfg.event_defaults("benchmark")
    default = [list(configured)] if configured else []
    if event is None:
        return default
    if isinstance(event, (str, list, tuple)):
        groups = [
            group for group in _split_groups(event, [], single_group=True) if group
        ]
        return groups or default
    s = str(event).strip()
    return [[s]] if s else default


def _default_thread_cpus(entries, groups, taken=None):
    pending = []
    reserved = set(taken or ())
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            parsed_affinity = _parse_affinity(entry.get("affinity"))
        except Exception:
            reserved.add(str(entry.get("affinity")))
            continue
        if parsed_affinity is None:
            pending.append(entry)
            continue
        reserved.update(parsed_affinity)
    if not pending:
        return
    groups = _normalize_groups(groups)
    try:
        groups = [core.with_leader(g) for g in (groups or [])]
    except Exception:
        pass
    groups = [g for g in (groups or []) if g]
    for entry in pending:
        try:
            numa = _parse_numa(entry.get("numa"))
        except Exception:
            numa = None
        try:
            allowed = core.allowed_cpus(groups, numa)
        except Exception:
            continue
        if not allowed:
            continue
        free = [cpu for cpu in allowed if cpu not in reserved]
        cpu = free[0] if free else allowed[0]
        entry["affinity"] = cpu
        reserved.add(cpu)


def _thread_alternatives(config):
    thread = (config or {}).get("thread", None)
    if thread is None:
        return []
    if isinstance(thread, dict):
        return [[thread]]
    if not isinstance(thread, (list, tuple)):
        return []
    out = []
    for item in thread:
        if isinstance(item, dict):
            out.append([item])
            continue
        if isinstance(item, (list, tuple)):
            out.append([entry for entry in item if isinstance(entry, dict)])
    return [group for group in out if group]


def _pin_default_affinity(config, event):
    if not isinstance(config, dict):
        return
    for group in _thread_alternatives(config):
        for entry in group:
            _parse_numa(entry.get("numa"))
    groups = _normalize_groups(event)
    try:
        groups = [core.with_leader(g) for g in groups]
    except Exception:
        pass
    groups = [g for g in groups if g]
    for group in _thread_alternatives(config):
        if all(isinstance(entry, dict) for entry in group):
            _default_thread_cpus(group, groups)


def _merge_slot_lists(slot_lists):
    combined_slots = {}
    combined_lists = []
    for slots in slot_lists or ():
        if not slots:
            continue
        for part in slots:
            if isinstance(part, dict):
                for column, values in part.items():
                    try:
                        if isinstance(values, (list, tuple)):
                            combined_slots.setdefault(column, []).extend(list(values))
                        else:
                            combined_slots.setdefault(column, []).append(values)
                    except Exception:
                        pass
            elif isinstance(part, list):
                combined_lists.extend(part)
    if combined_slots:
        return [combined_slots]
    if combined_lists:
        return [combined_lists]
    return []


def _slots_as_columns(slots):
    if isinstance(slots, dict):
        try:
            cols = {
                c: list(v)
                for c, v in slots.items()
                if isinstance(v, (list, tuple)) and v
            }
        except Exception:
            return None
        return cols or None
    if not slots:
        return None
    try:
        if not isinstance(slots[0], dict):
            return None
        keys = []
        for slot in slots:
            if not isinstance(slot, dict):
                continue
            for column in slot:
                if column not in keys:
                    keys.append(column)
        cols = {
            column: [
                slot.get(column) if isinstance(slot, dict) else None for slot in slots
            ]
            for column in keys
        }
    except Exception:
        return None
    return cols or None


def _records(
    file_name,
    name,
    mode,
    result,
    group,
    slots=None,
    divisor=1,
    operations=1,
    threads=None,
):
    base = {
        "file": file_name,
        "name": name,
        "mode": mode,
        "operations": operations,
    }
    try:
        if threads is not None and int(threads) > 1:
            base["threads"] = int(threads)
    except (TypeError, ValueError):
        pass
    row_operations = None
    if isinstance(result, pd.DataFrame):
        try:
            candidate = result.attrs.get("_perf_operations")
            if candidate is not None:
                row_operations = [int(value) for value in candidate]
        except (TypeError, ValueError, AttributeError):
            row_operations = None
    try:
        div = float(divisor) if divisor not in (1, 1.0) else 1.0
    except Exception:
        div = 1.0
    slot_columns = _slots_as_columns(slots)
    if isinstance(result, pd.DataFrame):
        names = [name for name in group if name in result.columns]
        try:
            vals = result[names].to_numpy(dtype=float, copy=False)
        except Exception:
            vals = result.iloc[:, :0].to_numpy(dtype=float, copy=False)
        group = names
        if div != 1.0:
            try:
                vals = vals / div
                if isinstance(group, (list, tuple)) and vals.ndim == 2:
                    if vals.shape[1] == len(group):
                        for i, column_name in enumerate(group):
                            if _is_topdown_event(column_name):
                                vals[:, i] *= div
            except Exception:
                pass
        n = int(vals.shape[0])
        if row_operations is not None and len(row_operations) != n:
            row_operations = None
        ng = len(group)
        if slot_columns is not None:
            try:
                nslots = len(next(iter(slot_columns.values())))
            except Exception:
                nslots = 0
            if nslots != n:
                slot_columns = None
        records = []
        append = records.append
        for i in range(n):
            rec = dict(base)
            if row_operations is not None:
                rec["operations"] = row_operations[i]
            row = vals[i]
            for j in range(ng):
                try:
                    rec[group[j]] = float(row[j])
                except Exception:  # pragma: no cover
                    try:
                        rec[group[j]] = row[j]
                    except Exception:
                        pass
            if slot_columns is not None:
                try:
                    for column, values in slot_columns.items():
                        if column not in rec:
                            rec[column] = values[i]
                except Exception:
                    pass
            append(rec)
        return records
    try:
        arr = (
            result.to_numpy(dtype=float, copy=False)
            if hasattr(result, "to_numpy")
            else None
        )
    except Exception:
        arr = None
    if arr is not None:
        try:
            if arr.ndim == 1:
                arr = arr.reshape(-1, 1)
            if div != 1.0:
                arr = arr / div
                if isinstance(group, (list, tuple)) and arr.ndim == 2:
                    if arr.shape[1] == len(group):
                        for i, column_name in enumerate(group):
                            if _is_topdown_event(column_name):
                                arr[:, i] *= div
            n = int(arr.shape[0])
            ng = len(group)
            if slot_columns is not None:
                try:
                    nslots = len(next(iter(slot_columns.values())))
                except Exception:
                    nslots = 0
                if nslots != n:
                    slot_columns = None
            records = []
            append = records.append
            for i in range(n):
                rec = dict(base)
                row = arr[i]
                for j in range(ng):
                    if j >= len(row):
                        continue
                    try:
                        rec[group[j]] = float(row[j])
                    except Exception:
                        pass
                if slot_columns is not None:
                    try:
                        for column, values in slot_columns.items():
                            if column not in rec:
                                rec[column] = values[i]
                    except Exception:
                        pass
                append(rec)
            return records
        except Exception:
            pass
    records = []
    append = records.append
    try:
        items = list(result)
    except Exception:
        return records
    if slot_columns is not None:
        try:
            n = len(items)
        except Exception:
            n = 0
        try:
            nslots = len(next(iter(slot_columns.values())))
        except Exception:
            nslots = 0
        if nslots != n:
            slot_columns = None
    for index, value in enumerate(items):
        rec = dict(base)
        try:
            is_row = isinstance(value, (list, tuple)) or (
                isinstance(value, np.ndarray) and value.ndim > 0
            )
        except Exception:
            is_row = isinstance(value, (list, tuple))
        if is_row:
            try:
                row = list(value)
            except Exception:
                row = None
            if row is not None:
                if len(row) == len(group):
                    for ev, item in zip(group, row):
                        try:
                            if div != 1.0 and not _is_topdown_event(ev):
                                rec[ev] = float(item) / div
                            else:
                                rec[ev] = float(item)
                        except Exception:
                            try:
                                rec[ev] = item
                            except Exception:
                                pass
                    if slot_columns is not None:
                        try:
                            for column, values in slot_columns.items():
                                if column not in rec:
                                    rec[column] = values[index]
                        except Exception:
                            pass
                    append(rec)
                    continue
                if 0 < len(row) < len(group):
                    for ev, item in zip(group[: len(row)], row):
                        try:
                            if div != 1.0 and not _is_topdown_event(ev):
                                rec[ev] = float(item) / div
                            else:
                                rec[ev] = float(item)
                        except Exception:
                            try:
                                rec[ev] = item
                            except Exception:
                                pass
                    if slot_columns is not None:
                        try:
                            for column, values in slot_columns.items():
                                if column not in rec:
                                    rec[column] = values[index]
                        except Exception:
                            pass
                    append(rec)
                    continue
            if len(group) == 1:
                try:
                    if div != 1.0 and not _is_topdown_event(group[0]):
                        v = float(value) / div
                    else:
                        v = float(value)
                except Exception:
                    try:
                        v = value
                    except Exception:
                        continue
                rec[group[0]] = v
                if slot_columns is not None:
                    try:
                        for column, values in slot_columns.items():
                            if column not in rec:
                                rec[column] = values[index]
                    except Exception:
                        pass
                append(rec)
                continue
            continue
        try:
            if div != 1.0 and not _is_topdown_event(group[0]):
                v = float(value) / div
            else:
                v = float(value)
        except Exception:
            try:
                v = value
            except Exception:
                continue
        rec[group[0]] = v
        if slot_columns is not None:
            try:
                for column, values in slot_columns.items():
                    if column not in rec:
                        rec[column] = values[index]
            except Exception:
                pass
        append(rec)
    return records


def _combine_results(records_lists):
    frames = [pd.DataFrame(r) for r in records_lists if r]
    if not frames:
        return pd.DataFrame()
    if len(frames) == 1:
        try:
            return frames[0].reset_index(drop=True).set_index(list(_IDENTITY_COLUMNS))
        except Exception:  # pragma: no cover
            pass

    def _merge_group(group):
        merged = group[0].reset_index(drop=True)
        seen = set(merged.columns)
        parts = [merged]
        for other in group[1:]:
            other = other.reset_index(drop=True)
            if len(other) != len(merged):
                try:
                    n = max(len(merged), len(other))
                    if len(merged) < n:
                        merged = merged.reindex(range(n))
                        parts[0] = merged
                    if len(other) < n:
                        other = other.reindex(range(n))
                except Exception:
                    pass
            drop = [c for c in _COMBINE_META if c in other.columns and c in seen]
            new = [c for c in other.columns if c not in seen and c not in drop]
            if new:
                parts.append(other[new])
                seen.update(new)
        return pd.concat(parts, axis=1) if len(parts) > 1 else merged

    groups = {}
    for fr in frames:
        try:
            key = tuple(str(fr[c].iat[0]) for c in _IDENTITY_COLUMNS)
        except Exception:
            key = (None,) * len(_IDENTITY_COLUMNS)
        groups.setdefault(key, []).append(fr)
    merged = [_merge_group(g) for g in groups.values()]
    if len(merged) == 1:
        df = merged[0]
    else:
        try:
            df = pd.concat(merged, ignore_index=True)
        except Exception:
            df = merged[0]
    return df.set_index(list(_IDENTITY_COLUMNS))


def _topdown_percentages(rows, events, topdown):
    positions = {}
    for index, event in enumerate(events):
        positions.setdefault(core._event_base(event) or str(event), index)
    top = [positions.get(core._event_base(event) or str(event)) for event in topdown]
    slots = next(
        (i for i, event in enumerate(events) if core._event_base(event) == "slots"),
        None,
    )
    all_top = [i for i, event in enumerate(events) if _is_topdown_event(event)]
    out = []
    for row in () if rows is None else rows:
        try:
            if row is None or len(row) == 0:
                continue
        except TypeError:
            continue
        if slots is not None:
            total = row[slots] if slots < len(row) else None
        else:
            total = sum(
                (row[i] or 0) for i in all_top if i < len(row) and row[i] is not None
            )
        try:
            total = float(total)
        except (TypeError, ValueError):
            continue
        if total <= 0:
            continue
        values = []
        for i in top:
            try:
                value = float(row[i]) if i is not None and i < len(row) else 0.0
            except (TypeError, ValueError):
                value = 0.0
            values.append(100.0 * value / total)
        out.append(values)
    return out or None


def _bench_impl(
    config,
    mode,
    code,
    setup,
    teardown,
    solutions,
    overhead=0,
    overhead_iterations=None,
    events=None,
    data=None,
    addr_range=None,
    arch=None,
    map_name=None,
    iterations_tracker=None,
    models_tracker=None,
    fallback_tracker=None,
    extra_addrs=None,
    code_addrs=None,
    argv_frame=None,
    probe_asm=None,
    debug=False,
    slots_out=None,
    overhead_code=None,
    simulated_ranges=None,
    stack_info=None,
    force_guard=False,
    repeat=1,
    models=None,
    models_prepared=False,
    overhead_measurement=False,
):
    if arch is None:
        arch = get_arch()
    samples = _backend_setting(
        config, "samples", _cfg.benchmark_config()["backend"]["samples"]
    )
    _backend_name = config.get("backend")
    if isinstance(_backend_name, dict):
        names = [name for name in _BACKENDS if name in _backend_name]
        if len(names) == 1:
            _backend_name = names[0]
        else:
            _mode_map = _backend_mode_map(_backend_name)
            if _mode_map:
                _backend_name = _mode_map.get(mode, "loop")
            else:
                _backend_name = "loop"
    _backend_name = _backend_name if isinstance(_backend_name, str) else "loop"
    runs = _resolve_runs(config, _backend_name)

    events = core.with_leader(_names(events))
    requested_events = list(events)
    topdown = _topdown_group(events)
    counter_events = list(events)
    measure_events = list(events)
    if topdown:
        counter_events = [
            event
            for event in counter_events
            if not core._is_duration_event(event) and not core._is_memory_event(event)
        ]
        if not any(core._event_base(event) == "slots" for event in counter_events):
            counter_events.extend(
                event for event in core._TOPDOWN_EVENTS if event not in counter_events
            )
        measure_events = ["duration_time"]
        for event in requested_events:
            if core._is_memory_event(event) and event not in measure_events:
                measure_events.append(event)
    group = core.is_group(counter_events)
    try:
        _req = _parse_affinity(_affinity_spec(config))
    except Exception:
        _req = None
    try:
        force_typ = core.choose_type(counter_events, _req)
    except Exception:
        force_typ = None
    if topdown and force_typ is not None:
        leader = None
        for event in counter_events:
            if isinstance(event, str):
                leader = core._leader_for(core._event_base(event))
                if leader:
                    break
        dev = core._pmu_for_type(force_typ)
        if (
            leader
            and dev
            and core._pmu_has(dev, leader)
            and not any(
                isinstance(event, str) and core._event_base(event) == leader
                for event in counter_events
            )
        ):
            counter_events.insert(0, leader)
            group = core.is_group(counter_events)
    _restore = core.pin_pmu(config, force_typ, _req)
    _restored = [False]

    def _restore_aff():
        if _restored[0]:
            return
        _restored[0] = True
        _restore()

    counters = []
    indices = []
    try:
        counters, indices = core.open_counters(
            counter_events,
            force_typ,
            group,
            require_indices=not topdown,
        )
        if topdown:
            events = measure_events
            indices = [None] * len(events)
            overhead = 0
            overhead_iterations = None
    except Exception:  # pragma: no cover
        _restore_aff()
        raise
    if not counters and arch.uses_rdpmc(code):
        _rdpmc = core.enable_rdpmc()
        if _rdpmc is not None:
            counters.append(_rdpmc)

    _closed = [False]

    def close():
        if _closed[0]:
            return
        _closed[0] = True
        for counter in counters:
            try:
                counter.disable()
            except Exception:
                pass
            try:
                counter.close()
            except Exception:
                pass

    try:
        return _bench_measure(
            config,
            mode,
            code,
            setup,
            teardown,
            solutions,
            overhead,
            events,
            data,
            arch,
            map_name,
            iterations_tracker,
            extra_addrs,
            code_addrs,
            debug,
            close,
            _restore_aff,
            _backend_name,
            counters,
            samples,
            runs,
            indices,
            addr_range,
            models_tracker,
            argv_frame,
            probe_asm,
            fallback_tracker,
            slots_out,
            overhead_iterations=overhead_iterations,
            overhead_code=overhead_code,
            simulated_ranges=simulated_ranges,
            topdown=topdown,
            counter_events=counter_events,
            requested_events=requested_events,
            stack_info=stack_info,
            force_guard=force_guard,
            repeat=repeat,
            models=models,
            models_prepared=models_prepared,
            overhead_measurement=overhead_measurement,
        )
    finally:
        close()
        _restore_aff()


def _pipe_write_all(fd, payload):
    view = memoryview(payload)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            break
        view = view[written:]


def _pipe_read_all(fd):
    chunks = []
    while True:
        chunk = os.read(fd, 1 << 16)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _coverage_instance():
    module = sys.modules.get("coverage")
    factory = getattr(module, "Coverage", None)
    if factory is None:
        return None
    try:
        return factory.current()
    except Exception:
        return None


def _coverage_snapshot():
    cov = _coverage_instance()
    if cov is None:
        return None
    collector = getattr(cov, "_collector", None)
    if collector is None:
        return None
    try:
        raw = collector.data.copy()
        branch = bool(getattr(collector, "branch", False))
        packed = bool(getattr(getattr(collector, "core", None), "packed_arcs", False))
        lines = {}
        arcs = {}
        for name, values in raw.items():
            walked = set(values)
            if not branch:
                lines[name] = walked
                continue
            if packed:
                tuples = set()
                for value in walked:
                    first = value & 0xFFFFFFF
                    second = (value & (0xFFFFFFF << 28)) >> 28
                    if value & (1 << 56):
                        first *= -1
                    if value & (1 << 57):
                        second *= -1
                    tuples.add((first, second))
            else:
                tuples = walked
            arcs[name] = tuples
            lines[name] = {num for pair in tuples for num in pair if num > 0}
        return lines, arcs
    except Exception:
        return None


def _coverage_delta_now(before):
    after = _coverage_snapshot()
    if after is None:
        return None
    if before is None:
        return after
    lines = {}
    for name, walked in after[0].items():
        new = walked - before[0].get(name, set())
        if new:
            lines[name] = new
    arcs = {}
    for name, walked in after[1].items():
        new = walked - before[1].get(name, set())
        if new:
            arcs[name] = new
    if lines or arcs:
        return lines, arcs
    return None


def _cov_child_reset():
    cov = _coverage_instance()
    if cov is None:
        return
    collector = getattr(cov, "_collector", None)
    if collector is None:
        return
    try:
        collector.flush_data = lambda: True
    except Exception:
        pass


def _merge_coverage(delta):
    if not delta:
        return
    cov = _coverage_instance()
    if cov is None:
        return
    try:
        data = cov.get_data()
        if delta[1]:
            data.add_arcs(delta[1])
        elif delta[0]:
            data.add_lines(delta[0])
    except Exception:
        pass


def _fork_call(call, trackers, label):
    if not hasattr(os, "fork"):
        raise RuntimeError(f"{label} isolation requires os.fork")
    if any(
        thread is not threading.main_thread()
        and thread.is_alive()
        and not thread.daemon
        for thread in threading.enumerate()
    ):
        raise RuntimeError(
            f"{label} isolation requires a single-threaded process; "
            "other Python threads are active"
        )
    sys.stdout.flush()
    sys.stderr.flush()
    read_fd, write_fd = os.pipe()
    cov_before = _coverage_snapshot()
    try:
        runnable_before = core._runnable_snapshot()
    except Exception:  # pragma: no cover
        runnable_before = 0
    with _FORK_LOCK:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                pid = os.fork()
        except BaseException:
            os.close(read_fd)
            os.close(write_fd)
            raise
    if pid == 0:
        # pylint: disable-next=global-statement
        global _ISOLATED_PROCESS
        _ISOLATED_PROCESS = True
        _cov_child_reset()
        os.close(read_fd)
        try:
            result = call()
            added = {
                name: list(value[start:])
                for name, value, start in trackers
                if len(value) > start
            }
            try:
                runnable_added = core._runnable_added_since(runnable_before)
            except Exception:  # pragma: no cover
                runnable_added = ()
            payload = pickle.dumps(
                (
                    True,
                    result,
                    added,
                    None,
                    _coverage_delta_now(cov_before),
                    runnable_added,
                ),
                protocol=pickle.HIGHEST_PROTOCOL,
            )
        except BaseException as exc:  # pylint: disable=broad-except
            cause = exc.__cause__ or exc.__context__
            try:
                payload = pickle.dumps(
                    (False, exc, {}, cause, _coverage_delta_now(cov_before)),
                    protocol=pickle.HIGHEST_PROTOCOL,
                )
            except Exception:
                try:
                    payload = pickle.dumps(
                        (False, exc, {}, None, _coverage_delta_now(cov_before)),
                        protocol=pickle.HIGHEST_PROTOCOL,
                    )
                except Exception:
                    payload = pickle.dumps(
                        (
                            False,
                            RuntimeError(f"{type(exc).__name__}: {exc}"),
                            {},
                            None,
                            _coverage_delta_now(cov_before),
                        ),
                        protocol=pickle.HIGHEST_PROTOCOL,
                    )
        try:
            _pipe_write_all(write_fd, payload)
        except OSError:
            pass
        os.close(write_fd)
        os._exit(0)
    os.close(write_fd)
    data = _pipe_read_all(read_fd)
    os.close(read_fd)
    try:
        _pid, status = _waitpid(pid)
    except OSError:
        status = 0
    if not data:
        if os.WIFSIGNALED(status):
            raise RuntimeError(f"{label} terminated by signal {os.WTERMSIG(status)}")
        raise RuntimeError(f"{label} exited without returning a result")
    unpacked = pickle.loads(data)
    ok, result, added, cause = unpacked[:4]
    _merge_coverage(unpacked[4] if len(unpacked) > 4 else None)
    if len(unpacked) > 5:
        for key in unpacked[5] or ():
            try:
                core._remember_runnable(key)
            except Exception:
                pass
    if not ok:
        if cause is not None:
            raise result from cause
        raise result
    for name, value, _start in trackers:
        items = added.get(name)
        if items:
            value.extend(items)
    return result


def _bench(*args, **kwargs):
    if _ISOLATED_PROCESS:
        return _bench_impl(*args, **kwargs)
    bound = inspect.signature(_bench_impl).bind_partial(*args, **kwargs)
    trackers = []
    for name in _BENCH_TRACKER_NAMES:
        value = bound.arguments.get(name)
        if isinstance(value, list):
            trackers.append((name, value, len(value)))
    return _fork_call(
        lambda: _bench_impl(*args, **kwargs), trackers, "benchmark worker"
    )


def _is_original(fn):
    return (
        isinstance(fn, FunctionType)
        and fn.__module__ == __name__
        and fn.__qualname__ == fn.__name__
    )


def _bench_pair(
    overhead_kwargs,
    main_kwargs,
    mode,
    tracker,
    models_tracker,
    fallback_tracker,
    slots_out,
):
    trackers = []
    for name, value in (
        ("iterations_tracker", tracker),
        ("models_tracker", models_tracker),
        ("fallback_tracker", fallback_tracker),
        ("slots_out", slots_out),
    ):
        if isinstance(value, list):
            trackers.append((name, value, len(value)))

    def _call():
        overhead_result, overhead_iterations = _unpack_bench(
            _bench_impl(**overhead_kwargs)
        )
        overhead = _calibrated_overhead(overhead_result, mode=mode)
        call_kwargs = dict(main_kwargs)
        call_kwargs["overhead"] = overhead
        call_kwargs["overhead_iterations"] = overhead_iterations
        return _unpack_bench(_bench_impl(**call_kwargs))

    return _fork_call(_call, trackers, "benchmark worker")


def _resolve_simulated_ranges(simulated_ranges):
    if simulated_ranges is None:
        with _STATE_LOCK:
            return tuple(_SIMULATED_RANGES)
    return tuple(simulated_ranges)


def _filter_models(models, arch, simulated_ranges, addr_range):
    if not models:
        return models
    try:
        stack_base = int(getattr(arch, "_STACK_ADDR", _ARCH_DEFAULTS._STACK_ADDR))
    except (TypeError, ValueError):
        stack_base = _ARCH_DEFAULTS._STACK_ADDR
    min_addr = _min_mmap_addr()

    def _keep_addr(a):
        try:
            a = int(a)
        except (TypeError, ValueError):
            return False
        if a < min_addr:
            return False
        if a >= stack_base:
            return False
        for lo, hi in simulated_ranges:
            if lo <= a < hi:
                return False
        if addr_range is not None:
            try:
                if addr_range[0] <= a < addr_range[1]:
                    return False
            except (TypeError, ValueError):
                pass
        return True

    for m in models:
        m["reads"] = [(a, ln, v) for a, ln, v in m["reads"] if _keep_addr(a)]
        m["writes"] = [(a, ln, v) for a, ln, v in m["writes"] if _keep_addr(a)]
    return models


def _map_measurement_data(data, stack_info):
    if not data:
        return
    if not stack_info:
        _map_data_pages(data)
        return
    try:
        stack_base = int(stack_info.get("base"))
        stack_end = stack_base + int(stack_info.get("size"))
    except (TypeError, ValueError):
        _map_data_pages(data)
        return
    mem = {}
    for key, value in (data.get("mem") or {}).items():
        text = str(key).strip()
        is_range = text.endswith(":")
        base_text = text[:-1].strip() if is_range else text
        try:
            addr = int(base_text, 0)
        except (TypeError, ValueError):
            addr = None
        if addr is not None and stack_base <= addr < stack_end:
            continue
        mem[key] = value
    if mem:
        _map_data_pages({"mem": mem})


def _bench_measure(
    config,
    mode,
    code,
    setup,
    teardown,
    solutions,
    overhead,
    events,
    data,
    arch,
    map_name,
    iterations_tracker,
    extra_addrs,
    code_addrs,
    debug,
    close,
    _restore_aff,
    _backend_name,
    counters,
    samples,
    runs,
    indices,
    addr_range,
    models_tracker=None,
    argv_frame=None,
    probe_asm=None,
    fallback_tracker=None,
    slots_out=None,
    overhead_iterations=None,
    overhead_code=None,
    simulated_ranges=None,
    topdown=None,
    counter_events=None,
    requested_events=None,
    stack_info=None,
    force_guard=False,
    repeat=1,
    models=None,
    models_prepared=False,
    overhead_measurement=False,
):
    simulated_ranges = _resolve_simulated_ranges(simulated_ranges)
    check_runnable = not overhead_measurement
    rng = _make_rng(config)
    overhead = _zero_memory_overhead(overhead, events)
    memory_baseline = {}
    try:
        _event_list = _names(events)
        if any(core._is_memory_event(event) for event in _event_list):
            memory_baseline = core.read_memory_baseline(_event_list)
    except Exception:
        memory_baseline = {}
    branch_cfg = _branch_config(config)
    predictable = (
        config.get("branch", "unpredictable") == "predictable"
        if branch_cfg is None
        else branch_cfg["prediction"] == "predictable"
    )
    levels = arch.data_cache_levels(config)
    mem_levels = arch.resolve_mem_cache(config)
    mem_levels = _apply_code_tier_defaults(
        arch, config, mem_levels, extra_addrs, code_addrs
    )
    tlb_levels = {}
    for resolver in ("data_tlb_levels", "instruction_tlb_levels"):
        fn = getattr(arch, resolver, None)
        if fn is None:
            continue
        try:
            resolved = fn(config)
        except Exception:
            resolved = None
        if resolved:
            tlb_levels.update({k: v for k, v in resolved.items() if v is not None})

    if solutions:
        if models is None:
            models = _mca._models_cached(
                solutions, branch_cfg, arch, limit=_MODEL_COUNT_LIMIT
            )
        else:
            models = list(models)
    else:
        models = []
    if data:
        _map_measurement_data(data, stack_info)
    if debug:
        _debug_json("measurement config", config)
        _debug_log(
            f"measuring {map_name or code[:40]!r} mode={mode} events={list(events)}"
        )
    if solutions:
        if debug:
            try:
                _debug_json(
                    "synthesised data (models)",
                    _mca._models_cached(solutions, branch_cfg, arch),
                )
            except Exception:
                pass
        if models:
            if not models_prepared:
                models = _filter_models(models, arch, simulated_ranges, addr_range)
                models = _runtable_models(
                    models, arch, probe_asm, setup, teardown, config
                )
            if debug:
                _debug_log(
                    f"runtable models: {len(models)} "
                    f"regs={[sorted((m.get('regs') or {}).keys()) for m in models[:4]]}"
                )
            if models_tracker is not None and models:
                try:
                    models_tracker.append(models)
                except Exception:
                    pass
        addrs = {}
        if models:
            pages = _access_pages(
                [entry for m in models for entry in m["reads"] + m["writes"]]
            )
            addrs = {f"0x{page:x}": 0 for page in pages}
        steered = _static_extra_addrs(extra_addrs)
        resolved_levels = _resolve_reg_levels(
            mem_levels,
            models,
            (data or {}).get("regs") or {},
            (data or {}).get("mem") or {},
        )
        for level in (mem_levels, resolved_levels):
            steered |= _mem_level_int_addrs(level) - _code_level_addrs(level)
        for a in steered:
            addrs.setdefault(str(a), 0)
        if addrs:
            _map_data_pages({"mem": addrs}, strict=False)
        if models:
            _drop_unmappable_models(models)
        _map_scratch_reg_pages(models)

    if (
        check_runnable
        and data
        and _missing_arg_regs(data, arch)
        and _explicit_bound_values(data)
        and _code_may_touch_memory(arch, code)
    ):
        orig_setup = setup
        probe_regs = _sequence_probe_regs(data)

        def _probe(augmented, probe_models=None):
            if probe_models is None:
                probe_models = models
            probe_data = (
                _merge_data(augmented, {"regs": probe_regs})
                if probe_regs
                else augmented
            )
            probe_setup = arch.data_setup_asm(probe_data)
            if probe_setup:
                probe_setup = probe_setup + ("\n" + orig_setup if orig_setup else "\n")
            else:
                probe_setup = orig_setup
            full_asm, _meta, per_iter_buf = _build_loop_asm(
                1,
                mode,
                code,
                probe_setup,
                teardown,
                probe_models,
                ["duration_time"],
                [None],
                levels,
                predictable,
                random.Random(0),
                arch,
                data=probe_data,
                branch_cfg=branch_cfg,
                mem_levels=mem_levels,
                extra_addrs=extra_addrs,
                tlb_levels=tlb_levels,
                argv_frame=argv_frame,
                repeat=repeat,
            )
            code_bytes = arch.assemble(full_asm)
            page = _jit_page(code_bytes, in_use=True)
            try:
                inputs = np.zeros((2, 1), dtype=np.uint64)
                outputs = np.zeros((1, 1), dtype=np.uint64)
                data_ptr = (
                    per_iter_buf.ctypes.data if per_iter_buf is not None else None
                )
                args = _Args(1, inputs.ctypes.data, outputs.ctypes.data, data_ptr)
                fn = ctypes.CFUNCTYPE(None, ctypes.POINTER(_Args))(
                    ctypes.addressof(ctypes.c_char.from_buffer(page))
                )
                _check_target_runnable(
                    fn,
                    args,
                    map_name,
                    key=_runnable_key(
                        mode,
                        code,
                        probe_setup,
                        teardown,
                        probe_data,
                        probe_models,
                        branch_cfg,
                        argv_frame,
                        map_name,
                        repeat,
                    ),
                    config=config,
                )
            finally:
                _jit_release(page)

        _needs_growth = False
        if _needs_pointer_fallback(data, arch):
            _needs_growth = True
            if debug:
                _debug_log("explicit data bounds: supplying fallback arguments")
        else:
            try:
                _probe(data, models)
            except ValueError as ex:  # pragma: no cover
                if not _is_harness_fault(ex):
                    raise
                _needs_growth = True
                if debug:
                    _debug_log(f"fallback probe with current data faulted: {ex}")

        if _needs_growth:
            try:
                grown = _grow_fallback_data(data, arch, _probe, debug)
            except Exception as ex:  # pragma: no cover
                if debug:
                    _debug_log(f"fallback growth failed: {ex!r}")
                raise
            if grown is not data:
                data = grown
                if fallback_tracker is not None:
                    try:
                        fallback_tracker.append(grown)
                    except Exception:
                        pass
                if debug:
                    try:
                        _debug_json("fallback data grown as needed", data)
                    except Exception:
                        pass

    if data:
        _map_measurement_data(data, stack_info)
        data_setup = arch.data_setup_asm(data)
        setup = data_setup + ("\n" + setup if setup else "\n")

    try:
        _pinned_iterations, _lo, _hi = _iterations_config(config)
        target_rel_se = None
        if _pinned_iterations is not None:
            iterations = int(_pinned_iterations)
        else:
            target_rel_se, min_iterations, max_iterations = _probe_plan(
                config, _backend_name
            )
            n_groups = _iteration_groups(models, data)
            probe_iterations = int(min_iterations)
            if mode == "latency" and n_groups > 1:
                probe_iterations = max(
                    probe_iterations,
                    min(int(max_iterations), _PROBE_GROUP_MIN * n_groups),
                )
                probe_iterations = min(probe_iterations, int(max_iterations))
            probe_runs = _resolve_probe_runs(config, _backend_name, runs)
            if mode == "throughput":
                probe_runs = max(probe_runs, min(4, runs))
            probe_overhead = overhead
            probe_overhead_iterations = overhead_iterations
            if (
                overhead_code
                and int(probe_iterations) > 0
                and (
                    overhead_iterations is None
                    or int(overhead_iterations) != int(probe_iterations)
                )
            ):
                indices = core.refresh_indices(counters, events, indices)
                probe_oh = _collect(
                    config,
                    probe_iterations,
                    probe_runs,
                    mode,
                    overhead_code,
                    setup,
                    teardown,
                    models,
                    events,
                    indices,
                    0,
                    levels,
                    predictable,
                    rng,
                    arch,
                    data=data,
                    map_name=map_name,
                    branch_cfg=branch_cfg,
                    mem_levels=mem_levels,
                    extra_addrs=extra_addrs,
                    tlb_levels=tlb_levels,
                    argv_frame=argv_frame,
                    debug=debug,
                    sample_runs=probe_runs if mode == "throughput" else None,
                    stack_info=stack_info,
                    force_guard=force_guard,
                    repeat=repeat,
                    check_runnable=check_runnable,
                )
                probe_overhead = _zero_memory_overhead(
                    _calibrated_overhead(probe_oh, mode=mode), events
                )
                probe_overhead_iterations = probe_iterations
            indices = core.refresh_indices(counters, events, indices)
            probe_detail = []
            probe = _collect(
                config,
                probe_iterations,
                probe_runs,
                mode,
                code,
                setup,
                teardown,
                models,
                events,
                indices,
                probe_overhead,
                levels,
                predictable,
                rng,
                arch,
                data=data,
                map_name=map_name,
                branch_cfg=branch_cfg,
                mem_levels=mem_levels,
                extra_addrs=extra_addrs,
                tlb_levels=tlb_levels,
                argv_frame=argv_frame,
                debug=debug,
                overhead_iterations=probe_overhead_iterations,
                stack_info=stack_info,
                force_guard=force_guard,
                probe_out=probe_detail if mode != "throughput" else None,
                repeat=repeat,
                check_runnable=check_runnable,
            )
            if probe.ndim > 1:
                timing_index = next(
                    (
                        index
                        for index, event in enumerate(events)
                        if _is_timing_event(event)
                    ),
                    0,
                )
                probe_series = probe[:, timing_index]
            else:
                timing_index = 0
                probe_series = probe
            if mode == "throughput":
                iterations = _plan_throughput_iterations(
                    probe_series,
                    target_rel_se,
                    min_iterations,
                    max_iterations,
                    probe_iterations,
                )
            else:
                group_values = None
                if probe_detail:
                    try:
                        detail, detail_slots = probe_detail[-1]
                        detail_series = (
                            detail[:, timing_index] if detail.ndim > 1 else detail
                        )
                        group_values = _group_iteration_values(
                            detail_series, detail_slots
                        )
                    except Exception:
                        group_values = None
                if _low_signal_probe(probe_series):
                    groups = max(1, int(n_groups))
                    if group_values:
                        groups = max(groups, len(group_values))
                    iterations = int(
                        np.clip(
                            max(
                                int(min_iterations),
                                _MIN_GROUP_ITERATIONS * groups,
                            ),
                            max(1, int(min_iterations)),
                            max(int(min_iterations), int(max_iterations)),
                        )
                    )
                else:
                    iterations = _plan_iterations(
                        probe_series,
                        target_rel_se,
                        min_iterations,
                        max_iterations,
                        groups=n_groups,
                        group_values=group_values,
                    )
        if iterations_tracker is not None:
            try:
                iterations_tracker.append(int(iterations))
            except Exception:
                pass

        measure_runs = _measure_runs(mode, samples, runs)
        if (
            overhead_code
            and int(iterations) > 0
            and (
                overhead_iterations is None
                or int(overhead_iterations) != int(iterations)
            )
        ):
            indices = core.refresh_indices(counters, events, indices)
            overhead_series = _collect(
                config,
                iterations,
                measure_runs,
                mode,
                overhead_code,
                setup,
                teardown,
                models,
                events,
                indices,
                0,
                levels,
                predictable,
                rng,
                arch,
                data=data,
                map_name=map_name,
                branch_cfg=branch_cfg,
                mem_levels=mem_levels,
                extra_addrs=extra_addrs,
                tlb_levels=tlb_levels,
                argv_frame=argv_frame,
                debug=debug,
                sample_runs=runs if mode == "throughput" else None,
                stack_info=stack_info,
                force_guard=force_guard,
                repeat=repeat,
                check_runnable=check_runnable,
            )
            overhead = _calibrated_overhead(overhead_series, mode=mode)
            overhead = np.asarray(overhead, dtype=float).reshape(len(events))
            overhead = _zero_memory_overhead(overhead, events)
            overhead_iterations = iterations
            if debug:
                _debug_log(
                    f"calibrated overhead at iterations={iterations}: "
                    f"{dict(zip(events, overhead.tolist()))}"
                )
        indices = core.refresh_indices(counters, events, indices)
        topdown_raw = []
        data_series = _collect(
            config,
            iterations,
            measure_runs,
            mode,
            code,
            setup,
            teardown,
            models,
            events,
            indices,
            overhead,
            levels,
            predictable,
            rng,
            arch,
            data=data,
            map_name=map_name,
            branch_cfg=branch_cfg,
            mem_levels=mem_levels,
            extra_addrs=extra_addrs,
            tlb_levels=tlb_levels,
            argv_frame=argv_frame,
            debug=debug,
            slots_out=slots_out,
            overhead_iterations=overhead_iterations,
            raw_counters=counters if topdown else None,
            raw_out=topdown_raw if topdown else None,
            stack_info=stack_info,
            sample_runs=runs if mode == "throughput" else None,
            force_guard=force_guard,
            repeat=repeat,
            check_runnable=check_runnable,
        )
    finally:
        close()
        _restore_aff()

    if memory_baseline:
        data_series = _apply_memory_baseline(data_series, events, memory_baseline)

    randomized = (
        isinstance(branch_cfg, dict) and branch_cfg.get("prediction") == "unpredictable"
    )
    if topdown:
        percentages = _topdown_percentages(
            topdown_raw, counter_events or events, topdown
        )
        if percentages is not None:
            if mode == "throughput":
                percentages = _throughput_sample_rows(
                    percentages,
                    samples,
                    runs,
                    topdown,
                    minimize=not randomized,
                )
            frame = pd.DataFrame(percentages, columns=topdown)
            event_list = list(events or ())
            data_rows = None
            if data_series is not None:
                try:
                    series = data_series
                    if mode == "throughput":
                        series = _throughput_sample_rows(
                            series,
                            samples,
                            runs,
                            event_list,
                            minimize=not randomized,
                        )
                    data_rows = np.asarray(series, dtype=np.float64)
                    if data_rows.ndim == 1:
                        data_rows = data_rows.reshape(-1, 1)
                except Exception:
                    data_rows = None
            if any(core._is_duration_event(e) for e in requested_events or ()):
                values = []
                if data_rows is not None:
                    try:
                        index = next(
                            (
                                i
                                for i, event in enumerate(event_list)
                                if core._is_duration_event(event)
                            ),
                            None,
                        )
                        if index is not None and index < data_rows.shape[1]:
                            values = list(data_rows[:, index])
                    except Exception:
                        values = []
                if len(values) == len(frame):
                    frame["duration_time"] = values
            if data_rows is not None:
                for index, event in enumerate(event_list):
                    if not core._is_memory_event(event):
                        continue
                    if index >= data_rows.shape[1]:
                        continue
                    try:
                        column = data_rows[:, index]
                        if len(column) == len(frame):
                            frame[event] = column
                            continue
                        with _ignore_runtime_warnings():
                            value = float(np.nanmean(column))
                        frame[event] = value
                    except Exception:
                        continue
            return frame, iterations

    if mode != "throughput":
        df = pd.DataFrame(data_series, columns=events)
        if df.empty:
            df = pd.DataFrame(
                {ev: [float("nan")] * int(samples) for ev in events},
            )
        return df, iterations
    mins = _throughput_sample_rows(
        data_series, samples, runs, events, minimize=not randomized
    )
    df = pd.DataFrame(mins, columns=list(events))
    return df, iterations


def _stable_hash8(payload):
    blob = dumps_json(_json_canonical(payload), sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:8]


def _id_hash(data, config, binary=None):
    has_data = bool(data and (data.get("regs") or data.get("mem")))
    has_config = bool(config)
    has_binary = binary is not None and bool(binary)
    if not has_data and not has_config and not has_binary:
        return None
    payload = {
        "data": data if has_data else {"regs": {}, "mem": {}},
        "config": config or {},
    }
    if has_binary:
        payload["binary"] = binary
    return _stable_hash8(payload)


def _unpack_bench(result):
    if isinstance(result, tuple) and len(result) == 2:
        return result[0], result[1]
    return result, None


def _frame_operations(frame, mode, iterations):
    if mode != "throughput" or iterations is None:
        return []
    try:
        count = int(len(frame))
        value = int(iterations)
    except (TypeError, ValueError):
        return []
    return [value] * count


def _scale_row_operations(result, scale):
    if scale == 1 or not isinstance(result, pd.DataFrame):
        return result
    try:
        operations = result.attrs.get("_perf_operations")
    except AttributeError:
        return result
    if operations is None:
        return result
    try:
        result.attrs["_perf_operations"] = [
            int(value) * int(scale) for value in operations
        ]
    except (TypeError, ValueError):
        pass
    return result


def _pin_iterations(config, iterations):
    if config is None or iterations is None:
        return None
    try:
        count = int(iterations)
    except (TypeError, ValueError):
        return None
    if count < 1:
        return None
    _set_backend_setting(config, "iterations", count)
    return count


def _predictable_config(config):
    branch_cfg = _branch_config(config)
    if branch_cfg is None:
        return (config or {}).get("branch", "unpredictable") == "predictable"
    return branch_cfg["prediction"] == "predictable"


def _stable_branch_config(config):
    branch_cfg = _branch_config(config)
    if branch_cfg is None:
        return _predictable_config(config)
    if branch_cfg.get("prediction") != "predictable":
        return False
    if branch_cfg.get("regs") or branch_cfg.get("mem"):
        return False
    return True


def _sequence_data_varies(data):
    try:
        columns = data_param_columns(data)
    except Exception:
        return True
    for value in columns.values():
        if not isinstance(value, (list, tuple)) or len(value) <= 1:
            continue
        try:
            unique = {_stable(item) for item in value}
        except Exception:
            return True
        if len(unique) > 1:
            return True
    return False


def _binary_repeat_info(arch, project, start, end):
    fn = getattr(arch, "repeat_safe_info_range", None)
    if fn is not None:
        try:
            info = fn(project, start, end)
            if isinstance(info, dict):
                return {
                    "safe": bool(info.get("safe")),
                    "inputs": list(info.get("inputs") or ()),
                }
        except Exception:
            return {"safe": False, "inputs": []}
    fallback = getattr(arch, "repeat_safe_range", None)
    if fallback is None:
        return {"safe": False, "inputs": []}
    try:
        return {"safe": bool(fallback(project, start, end)), "inputs": []}
    except Exception:
        return {"safe": False, "inputs": []}


def _file_chain_inputs(
    arch,
    project,
    start,
    end,
    *,
    is_region,
    features,
    config,
    data,
):
    if is_region:
        return None
    info = _binary_repeat_info(arch, project, start, end)
    if not info.get("safe"):
        return None
    if (features or {}).get("branches"):
        if not _stable_branch_config(config):
            return None
        if _sequence_data_varies(data):
            return None
    return list(info.get("inputs") or ())


def _paired_chain_slots(slots):
    try:
        if not slots:
            return slots
        last = slots[-1]
        if isinstance(last, dict):
            filtered = {}
            for key, values in last.items():
                if isinstance(values, (list, tuple, np.ndarray)):
                    filtered[key] = list(values)[0::2]
                else:
                    filtered[key] = values
            return [*slots[:-1], filtered]
        if isinstance(last, (list, tuple, np.ndarray)):
            return [*slots[:-1], list(last)[0::2]]
    except Exception:
        return slots
    return slots


def _paired_chain_result(result, group):
    if not isinstance(result, pd.DataFrame):
        result = pd.DataFrame(result)
    names = [name for name in (group or ()) if name in result.columns]
    if not names:
        return result.iloc[0::2].reset_index(drop=True)
    values = result[names].to_numpy(dtype=float, copy=False)
    rows = int(values.shape[0]) // 2
    values = values[: rows * 2]
    if rows <= 0:
        return pd.DataFrame({name: [] for name in names})
    paired = np.maximum(values[0::2] - values[1::2], 0.0)
    return pd.DataFrame(paired, columns=names)


def _result_low_signal(result, group, threshold=2.0):
    if not isinstance(result, pd.DataFrame):
        return False
    names = [
        name
        for name in (group or ())
        if name in result.columns and _is_timing_event(name)
    ]
    if not names:
        return False
    if any(_is_topdown_event(name) for name in names):
        return False
    try:
        values = result[names].to_numpy(dtype=float, copy=False)
    except Exception:
        return False
    with np.errstate(invalid="ignore"), _ignore_runtime_warnings():
        finite = values[np.isfinite(values)]
        if not finite.size:
            return False
        return float(np.nanmedian(finite)) <= float(threshold)


def _repeat_safe(arch, code):
    fn = getattr(arch, "differential_safe", None)
    if fn is None:
        return False
    try:
        return bool(fn(code))
    except Exception:
        return False


def _latency_sink(arch, code):
    fn = getattr(arch, "latency_sink_asm", None)
    if fn is None:
        return ""
    try:
        return str(fn(code) or "")
    except Exception:
        return ""


def _measure_group_impl(
    config,
    mode,
    setup,
    teardown,
    solutions,
    group,
    arch,
    map_name,
    tracker,
    data,
    overhead_code,
    main_code,
    extra=None,
    debug=False,
    models_tracker=None,
    fallback_tracker=None,
    slots_out=None,
    simulated_ranges=None,
):
    try:
        _entries = _thread_group(config)
    except Exception:
        _entries = [{}]
    if len(_entries) <= 1:
        return _measure_group_single(
            config,
            mode,
            setup,
            teardown,
            solutions,
            group,
            arch,
            map_name,
            tracker,
            data,
            overhead_code,
            main_code,
            extra=extra,
            debug=debug,
            models_tracker=models_tracker,
            fallback_tracker=fallback_tracker,
            slots_out=slots_out,
            simulated_ranges=simulated_ranges,
        )

    n = len(_entries)
    _priorities = set()
    for entry in _entries:
        raw_priority = (entry or {}).get("priority")
        if raw_priority is None:
            raw_priority = "normal"
        try:
            parsed_priority = _parse_priority(raw_priority)
        except Exception:
            parsed_priority = str(raw_priority).strip().lower()
        if parsed_priority is None:
            parsed_priority = 0
        _priorities.add(parsed_priority)
    if len(_priorities) > 1:
        out_frames = []
        out_operations = []
        entry_slot_lists = []
        out_it = None
        for entry in _entries:
            cfg = copy.deepcopy(config)
            cfg["thread"] = [dict(entry)]
            entry_slots = []
            res, it = _measure_group_single(
                cfg,
                mode,
                setup,
                teardown,
                solutions,
                group,
                arch,
                map_name,
                tracker,
                copy.deepcopy(data),
                overhead_code,
                main_code,
                extra=copy.deepcopy(extra),
                debug=debug,
                models_tracker=models_tracker,
                fallback_tracker=fallback_tracker,
                slots_out=entry_slots,
                simulated_ranges=simulated_ranges,
            )
            entry_slot_lists.append(entry_slots)
            frame = res if isinstance(res, pd.DataFrame) else pd.DataFrame(res)
            out_frames.append(frame)
            out_operations.extend(_frame_operations(frame, mode, it))
            try:
                out_it = it if out_it is None else max(int(out_it), int(it))
            except Exception:
                out_it = it if out_it is None else out_it
        combined = (
            pd.concat(out_frames, ignore_index=True) if out_frames else pd.DataFrame()
        )
        if out_operations and len(out_operations) == len(combined):
            combined.attrs["_perf_operations"] = out_operations
        if slots_out is not None:
            slots_out.extend(_merge_slot_lists(entry_slot_lists))
        try:
            if tracker is not None and out_it is not None:
                tracker.append(int(out_it))
        except (TypeError, ValueError):
            pass
        return combined, out_it
    try:
        _barrier = threading.Barrier(n)
    except Exception:
        _barrier = None
    _results: list = [None] * n
    _iters: list = [None] * n
    _errors: list = [None] * n
    _local_trackers: list = [[] for _ in range(n)]
    _local_models: list = [[] for _ in range(n)]
    _local_fallback: list = [[] for _ in range(n)]
    _local_slots: list = [[] for _ in range(n)]

    def _run(idx, entry):
        try:
            cfg = copy.deepcopy(config)
            cfg["thread"] = [dict(entry)]
            if _barrier is not None:
                try:
                    _barrier.wait(timeout=_MEASURE_BARRIER_TIMEOUT)
                except threading.BrokenBarrierError:
                    _errors[idx] = RuntimeError(
                        "measurement barrier was broken before all workers arrived"
                    )
                    return
                except Exception as ex:
                    _errors[idx] = ex
                    return
            res, it = _measure_group_single(
                cfg,
                mode,
                setup,
                teardown,
                solutions,
                group,
                arch,
                map_name,
                _local_trackers[idx],
                copy.deepcopy(data),
                overhead_code,
                main_code,
                extra=copy.deepcopy(extra),
                debug=debug,
                models_tracker=_local_models[idx],
                fallback_tracker=_local_fallback[idx],
                slots_out=_local_slots[idx],
                simulated_ranges=simulated_ranges,
            )
            _results[idx] = res
            _iters[idx] = it
        except BaseException as ex:
            _errors[idx] = ex
            if _barrier is not None:
                try:
                    _barrier.abort()
                except Exception:
                    pass

    _threads = [
        threading.Thread(target=_run, args=(i, e), daemon=True)
        for i, e in enumerate(_entries)
    ]
    try:
        for t in _threads:
            t.start()
    except BaseException as exc:  # pragma: no cover
        if _barrier is not None:
            try:
                _barrier.abort()
            except Exception:
                pass
        for t in _threads:
            if t.is_alive():
                t.join(timeout=1)
        _measure_threads_forget(_threads)
        for ex in _errors:
            if ex is not None:
                raise ex from exc
        raise
    deadline = time.monotonic() + _MEASURE_JOIN_TIMEOUT
    for t in _threads:
        t.join(timeout=max(0.0, deadline - time.monotonic()))
    if any(t.is_alive() for t in _threads):
        if _barrier is not None:
            try:
                _barrier.abort()
            except Exception:
                pass
        _measure_threads_forget(_threads)
        error = next((ex for ex in _errors if ex is not None), None)
        timeout = TimeoutError(
            f"measurement threads did not finish within "
            f"{_MEASURE_JOIN_TIMEOUT:g}s; a thread may be blocked on a "
            "process-wide resource"
        )
        if error is not None:
            raise timeout from error
        raise timeout
    _measure_threads_forget(_threads)
    for ex in _errors:
        if ex is not None:
            raise ex
    frames = []
    row_operations = []
    for idx, r in enumerate(_results):
        if r is None:
            continue
        frame = r if isinstance(r, pd.DataFrame) else pd.DataFrame(r)
        frames.append(frame)
        row_operations.extend(_frame_operations(frame, mode, _iters[idx]))
    combined = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if row_operations and len(row_operations) == len(combined):
        combined.attrs["_perf_operations"] = row_operations
    try:
        it = int(max(int(x) for x in _iters if x is not None))
    except Exception:
        it = next((x for x in _iters if x is not None), None)
    try:
        if tracker is not None and it is not None:
            tracker.append(int(it))
    except Exception:
        pass
    try:
        if models_tracker is not None:
            for lst in _local_models:
                models_tracker.extend(lst)
    except Exception:
        pass
    try:
        if fallback_tracker is not None:
            for lst in _local_fallback:
                fallback_tracker.extend(lst)
    except Exception:
        pass
    try:
        if slots_out is not None:
            slots_out.extend(_merge_slot_lists(_local_slots))
    except Exception:
        pass
    return combined, it


def _measure_group(
    config,
    mode,
    setup,
    teardown,
    solutions,
    group,
    arch,
    map_name,
    tracker,
    data,
    overhead_code,
    main_code,
    extra=None,
    debug=False,
    models_tracker=None,
    fallback_tracker=None,
    slots_out=None,
    simulated_ranges=None,
):
    try:
        entries = _thread_group(config)
    except Exception:
        entries = [{}]
    if len(entries) <= 1 or _ISOLATED_PROCESS:
        return _measure_group_impl(
            config,
            mode,
            setup,
            teardown,
            solutions,
            group,
            arch,
            map_name,
            tracker,
            data,
            overhead_code,
            main_code,
            extra=extra,
            debug=debug,
            models_tracker=models_tracker,
            fallback_tracker=fallback_tracker,
            slots_out=slots_out,
            simulated_ranges=simulated_ranges,
        )
    trackers = []
    for name, value in (
        ("tracker", tracker),
        ("models_tracker", models_tracker),
        ("fallback_tracker", fallback_tracker),
        ("slots_out", slots_out),
    ):
        if isinstance(value, list):
            trackers.append((name, value, len(value)))
    return _fork_call(
        lambda: _measure_group_impl(
            config,
            mode,
            setup,
            teardown,
            solutions,
            group,
            arch,
            map_name,
            tracker,
            data,
            overhead_code,
            main_code,
            extra=extra,
            debug=debug,
            models_tracker=models_tracker,
            fallback_tracker=fallback_tracker,
            slots_out=slots_out,
            simulated_ranges=simulated_ranges,
        ),
        trackers,
        "measurement worker",
    )


def _measure_group_single(
    config,
    mode,
    setup,
    teardown,
    solutions,
    group,
    arch,
    map_name,
    tracker,
    data,
    overhead_code,
    main_code,
    extra=None,
    debug=False,
    models_tracker=None,
    fallback_tracker=None,
    slots_out=None,
    simulated_ranges=None,
):
    extra = extra or {}
    overhead_extra = dict(extra)
    warmed_models = None
    if solutions and not _ISOLATED_PROCESS:
        try:
            warmed_models = _mca._models_cached(
                solutions,
                _branch_config(config),
                arch,
                limit=_MODEL_COUNT_LIMIT,
            )
            warmed_models = _filter_models(
                warmed_models,
                arch,
                _resolve_simulated_ranges(simulated_ranges),
                extra.get("addr_range"),
            )
            if extra.get("probe_asm"):
                warmed_models = _runtable_models(
                    warmed_models,
                    arch,
                    extra.get("probe_asm"),
                    setup,
                    teardown,
                    config,
                )
        except Exception:
            warmed_models = None
    models_prepared = warmed_models is not None
    _measure_threads_enter()
    try:
        overhead = 0.0
        overhead_iterations = None
        common = {
            "config": config,
            "mode": mode,
            "setup": setup,
            "teardown": teardown,
            "solutions": solutions,
            "events": group,
            "data": data,
            "arch": arch,
            "map_name": map_name,
            "models_tracker": models_tracker,
            "fallback_tracker": fallback_tracker,
            "debug": debug,
            "simulated_ranges": simulated_ranges,
            "models": warmed_models,
            "models_prepared": models_prepared,
        }
        overhead_kwargs = None
        if overhead_code is not None:
            overhead_kwargs = {
                **common,
                "code": overhead_code,
                "iterations_tracker": [],
                "overhead_measurement": True,
                **overhead_extra,
            }
        main_kwargs = {
            **common,
            "code": main_code,
            "iterations_tracker": tracker,
            "slots_out": slots_out,
            "overhead_code": overhead_code,
            **extra,
        }
        if (
            overhead_kwargs is not None
            and not _ISOLATED_PROCESS
            and _is_original(_bench)
            and _is_original(_bench_impl)
        ):
            result, iterations = _bench_pair(
                overhead_kwargs,
                main_kwargs,
                mode,
                tracker,
                models_tracker,
                fallback_tracker,
                slots_out,
            )
        else:
            if overhead_kwargs is not None:
                overhead_res, overhead_iterations = _unpack_bench(
                    _bench(**overhead_kwargs)
                )
                overhead = _calibrated_overhead(overhead_res, mode=mode)
            main_kwargs.update(
                overhead=overhead,
                overhead_iterations=overhead_iterations,
            )
            result, iterations = _unpack_bench(_bench(**main_kwargs))
    finally:
        _measure_threads_exit()
    return result, iterations


def _resolve_combo_backend(combo, mode, backend, per_mode):
    combo = copy.deepcopy(combo)
    raw = combo.get("backend")
    combo_backend = per_mode.get(mode, None) if per_mode else backend
    if combo_backend is None and isinstance(raw, str):
        combo_backend = raw
    defaults = _cfg.benchmark_config()["backend"]
    if isinstance(raw, str) or raw is None:
        combo["backend"] = copy.deepcopy(defaults)
    else:
        mode_map = _backend_mode_map(raw)
        if mode_map:
            if combo_backend is None:
                combo_backend = mode_map.get(mode)
            merged_backend = copy.deepcopy(defaults)
            for key in _BACKEND_SETTINGS:
                if key in raw:
                    merged_backend[key] = copy.deepcopy(raw[key])
            combo["backend"] = merged_backend
        for key in _BACKEND_SETTINGS:
            if key not in combo["backend"] and key in defaults:
                combo["backend"][key] = copy.deepcopy(defaults[key])
    return combo, combo_backend


def _prepare_backend_config(config, mode, backend_arg):
    if not isinstance(config, dict):
        return backend_arg
    raw = config.get("backend")
    mode_map = _backend_mode_map(raw)
    if isinstance(raw, dict):
        if mode_map and backend_arg is None:
            backend_arg = mode_map.get(mode)
        for key in _BACKEND_SETTINGS:
            if key not in raw and key in _cfg.benchmark_config()["backend"]:
                raw[key] = copy.deepcopy(_cfg.benchmark_config()["backend"][key])
    elif isinstance(raw, str):
        if backend_arg is None:
            backend_arg = raw
        config["backend"] = copy.deepcopy(_cfg.benchmark_config()["backend"])
    elif raw is None:
        config["backend"] = copy.deepcopy(_cfg.benchmark_config()["backend"])
    backend_cfg = config.get("backend")
    if isinstance(backend_cfg, dict):
        if backend_cfg.get("seed") is None:
            backend_cfg["seed"] = 0
        elif _is_random_seed(backend_cfg.get("seed")):
            backend_cfg["seed"] = _generate_seed()
    return backend_arg


def _bench_one(**kwargs):
    debug = bool(kwargs.get("debug", False))
    mode = _check_mode(kwargs.get("mode"))
    file = kwargs.get("file")
    src_file = file
    if file:
        file = resolve_exec(file)
        if not Path(file).exists():
            raise ValueError(f"file {file!r} does not exist")
    code = kwargs.get("code")
    target = _normalize_target(kwargs.get("target"))
    target_name = target
    name = kwargs.get("name") or target or code
    setup = _setup_names(kwargs.get("setup"))
    teardown = _setup_names(kwargs.get("teardown"))
    argv = _argv_words(file, kwargs.get("argv"))
    env = _env_words(kwargs.get("env"))
    event = kwargs.get("event")
    if event is None:
        event = _cfg.event_defaults("benchmark")
    backend_arg = kwargs.get("backend")
    simulated_ranges = kwargs.get("simulated_ranges")

    config = kwargs.get("config")
    if config is None:
        config = {}
    if isinstance(config, dict):
        config = copy.deepcopy(config)
        if "data" in config:
            raise ValueError(
                "config must not contain 'data'; pass data separately via data={...}"
            )
        validate_spec(config)
        backend_arg = _prepare_backend_config(config, mode, backend_arg)
    data = _merge_data(None, kwargs.get("data"))

    entries = _thread_group(config)
    holder, _created = _thread_store(config)
    if _created:
        entries = [holder]
    _thread_count = max(1, len(entries))
    for ent in entries:
        if ent.get("priority") is None:
            ent["priority"] = _current_priority_value()
    _iterations_tracker = []
    _models_tracker = []
    _fallback_tracker = []
    _iterations_pinned = _iterations_config(config)[0]
    for ent in entries:
        _parse_affinity(ent.get("affinity"))
        _parse_priority(ent.get("priority"))
        try:
            _parse_numa(ent.get("numa"))
        except Exception:
            pass
    for key in _LIST_TOPS:
        config[key] = _container(config, key)
    stack_size, stack_align = (
        config["stack"]["size"],
        config["stack"]["align"],
    )
    _resolved_align = config["func"]["align"]
    _code_align = config["code"]["align"]
    _all_solutions = []
    _apply_seed(config)
    if debug:
        _debug_json("effective config", config)
        _debug_json("input data", data)
        _debug_log(f"stack: size=0x{stack_size:x} align=0x{stack_align:x}")

    groups = _normalize_groups(event)
    requested_groups = [list(g) for g in groups]
    try:
        groups = [core.with_leader(g) for g in groups]
    except Exception:
        pass
    measure_groups = [g for g in groups if g]
    _default_thread_cpus(entries, measure_groups)
    _group_iterations = None

    def _pin_group_iterations(iterations):
        nonlocal _group_iterations
        if _group_iterations is None:
            _group_iterations = _pin_iterations(config, iterations)
        elif _group_iterations is not None:
            _pin_iterations(config, _group_iterations)
        return _group_iterations

    results = []
    cpu_info = _cpu_info_dict()

    def _emit_records(file_label, rec_name, result, group, slots_cap, **kw):
        try:
            slots = slots_cap[-1] if slots_cap else None
        except Exception:
            slots = None
        return _records(file_label, rec_name, mode, result, group, slots, **kw)

    if code:
        if argv:
            raise ValueError(
                "argv needs a binary symbol: `perf benchmark a.out:main -- x y`, "
                "not an asm snippet"
            )
        if not name:
            name = code
        arch = get_arch()
        raw_code = arch.normalize_asm(f"{code};")
        try:
            features = arch.asm_features(arch.assemble(raw_code, 0), 0)
        except Exception:
            features = {
                "calls": True,
                "branches": True,
                "memory": True,
                "fault": True,
            }
        code = _loop_asm(raw_code)
        setup = arch.normalize_asm("\n".join(setup) + "\n") if setup else ""
        teardown = arch.normalize_asm("\n".join(teardown) + "\n") if teardown else ""
        _asm_extra = {
            "force_guard": _needs_guard(arch, code, setup, teardown)
            or _contains_call("\n".join((code, setup, teardown)))
        }
        backend = _resolve_backend(backend_arg, config, "loop")
        unroll_n = _resolve_unroll_n(None, config, "unroll")
        if backend == "unroll" and mode == "throughput":
            raise ValueError("backend 'unroll' can only be used with mode 'latency'")
        _select_backend(config, backend)
        data = _mca._prepare_asm_explore_data(arch, code, data, config, debug=debug)
        prune = (
            not setup
            and not teardown
            and not (data.get("regs") or data.get("mem"))
            and not _config_has_address_overrides(config)
            and not any(
                features.get(key) for key in ("calls", "branches", "memory", "fault")
            )
        )
        if prune and debug:
            _mca._debug_explore_skipped(config, "static features", True)
        asm_solutions = (
            []
            if prune
            else _mca._explore_asm_cached(
                code,
                setup or None,
                data,
                arch,
                stack_size,
                stack_align,
                "random",
                _config_seed_int(config),
                config=config,
                debug=debug,
                teardown_asm=teardown or None,
                errors=False,
            )
        )
        _all_solutions = asm_solutions or []
        data = _mca._merge_code_pages(data, asm_solutions)
        _mca._debug_exploration_solutions(None, asm_solutions, debug, suffix="(asm)")
        binary_id = {"asm": code, "name": name}
        for group in measure_groups:
            _pin_group_iterations(None)
            if backend == "unroll":
                _slots: list = []
                result, _iterations = _measure_group(
                    config,
                    mode,
                    setup,
                    teardown,
                    asm_solutions,
                    group,
                    arch,
                    name,
                    _iterations_tracker,
                    data,
                    _with_align(_unroll_code(code, unroll_n), _code_align),
                    _with_align(_unroll_code(code, 2 * unroll_n), _code_align),
                    extra=_asm_extra,
                    debug=debug,
                    models_tracker=_models_tracker,
                    fallback_tracker=_fallback_tracker,
                    slots_out=_slots,
                    simulated_ranges=simulated_ranges,
                )
                _pin_group_iterations(_iterations)
                operations = 1 if mode == "latency" else _iterations
                recs = _emit_records(
                    None,
                    name,
                    result,
                    group,
                    _slots,
                    divisor=unroll_n,
                    operations=operations,
                    threads=_thread_count,
                )
            else:
                _slots = []
                _record_divisor = 1
                _throughput_scale = _resolve_throughput_scale(config, mode)
                _main_code = _unroll_code(code, _throughput_scale)
                _sink = _latency_sink(arch, code) if mode == "latency" else ""
                _overhead_code = _align_only(_code_align)
                if _sink:
                    if debug:
                        _debug_log(
                            f"{name!r}: adding a dependency sink for loop latency"
                        )
                    _main_code = _join_asm(_main_code, _sink)
                    _overhead_code = _with_align(_sink, _code_align)
                result, _iterations = _measure_group(
                    config,
                    mode,
                    setup,
                    teardown,
                    asm_solutions,
                    group,
                    arch,
                    name,
                    _iterations_tracker,
                    data,
                    _overhead_code,
                    _with_align(_main_code, _code_align),
                    extra=_asm_extra,
                    debug=debug,
                    models_tracker=_models_tracker,
                    fallback_tracker=_fallback_tracker,
                    slots_out=_slots,
                    simulated_ranges=simulated_ranges,
                )
                _scale_row_operations(result, _throughput_scale)
                if (
                    mode == "latency"
                    and _result_low_signal(result, group)
                    and _repeat_safe(arch, code)
                ):
                    if debug:
                        _debug_log(
                            f"{name!r}: loop latency is below timer resolution; "
                            f"measuring a {_LATENCY_CHAIN}-copy chain"
                        )
                    result, _iterations = _measure_group(
                        config,
                        mode,
                        setup,
                        teardown,
                        asm_solutions,
                        group,
                        arch,
                        name,
                        _iterations_tracker,
                        data,
                        (
                            _with_align(
                                _unroll_code(_sink, _LATENCY_CHAIN), _code_align
                            )
                            if _sink
                            else _align_only(_code_align)
                        ),
                        _with_align(
                            _unroll_code(_main_code, _LATENCY_CHAIN), _code_align
                        ),
                        extra=_asm_extra,
                        debug=debug,
                        models_tracker=_models_tracker,
                        fallback_tracker=_fallback_tracker,
                        slots_out=_slots,
                        simulated_ranges=simulated_ranges,
                    )
                    _record_divisor = _LATENCY_CHAIN
                _pin_group_iterations(_iterations)
                operations = (
                    1
                    if mode != "throughput"
                    else (
                        None
                        if _iterations is None
                        else int(_iterations) * _throughput_scale
                    )
                )
                recs = _emit_records(
                    None,
                    name,
                    result,
                    group,
                    _slots,
                    divisor=_record_divisor,
                    operations=operations,
                    threads=_thread_count,
                )
            results.append(recs)
    else:
        if not target:
            raise ValueError(
                "a symbol or region is required to analyze a binary (--file)"
            )

        project, obj, funcs, prototypes = _bench_project(
            file, config, config["stack"], config["func"], target=target
        )
        arch = get_arch(project)

        if getattr(obj, "_perf_map_written", False) is not True:
            try:
                obj.write_perf_map()
            except Exception:
                pass
            else:
                try:
                    obj._perf_map_written = True
                except Exception:
                    pass

        argv_frame = None
        if argv:
            try:
                argv_frame = obj.setup_argv(argv, env or [])
            except (ValueError, OSError) as ex:
                raise ValueError(str(ex)) from ex
            if debug:
                _debug_log(
                    f"argc={argv_frame['argc']} argv={argv} env={env or []} "
                    f"sp={argv_frame['sp']:#x}"
                )

        setup_names = _setup_names(setup)
        setup = _call_seq_asm(obj, arch, setup_names)
        teardown = _call_seq_asm(obj, arch, _setup_names(teardown))

        ang_setup = ""
        if setup_names:
            addrs = [_angr_symbol_addr(project, obj, name) for name in setup_names]
            if all(addr is not None for addr in addrs):
                ang_setup = "\n".join(arch.call_seq_asm(addr) for addr in addrs)
            else:
                ang_setup = setup

        base = os.path.basename(str(src_file))
        sha = _content_hash8(src_file)
        binary_id = {"path": base, "sha": sha}
        file_label = f"{base}@{sha}" if sha else base
        try:
            _host = hostname()
        except Exception:
            _host = None
        info_dict = {"cpu": cpu_info, "binary": binary_id, "hostname": _host}
        simulated_ranges = _set_simulated_ranges(
            project.loader, project.loader.main_object
        )
        targets = list(resolve_targets(project, target, funcs))
        if not targets:
            raise _unresolved(project, src_file, target)
        if len(targets) > 1:
            raise _unresolved(project, src_file, target, ambiguous=True)
        for target_label, start, end in targets:
            rec_name = name
            if int(end) <= int(start):
                raise ValueError(f"empty region {target_label!r}: end <= start")
            call_target = _target_call_target(
                config,
                file,
                target_label,
                start,
                end,
                funcs,
                target_name,
            )
            explicit_data = _has_explicit_data(data)
            data = _synthesize_explore_data(
                target_label, src_file, data, config, argv=argv, env=env, debug=debug
            )
            proto = _func_prototype(prototypes.get(target_label), data)
            cache_id = _project_cache_id(file, config)
            explore_label = target_label
            explore_start, explore_end = start, end
            explore_funcs = funcs
            solutions = []
            try:
                if target_label in (getattr(obj, "ifuncs", None) or {}):
                    resolved = _mca._ifunc_impl_cached(
                        project,
                        cache_id,
                        target_label,
                        start,
                        end,
                        funcs,
                        {"regs": {}, "mem": {}},
                        proto,
                        stack_size,
                        stack_align,
                        "random",
                        _config_seed_int(config),
                        config=config,
                        debug=debug,
                    )
                    if resolved is not None:
                        explore_start, explore_end = resolved
                        explore_funcs = dict(funcs)
                        explore_funcs[target_label] = (
                            explore_start,
                            explore_end,
                        )
                        if debug:
                            _debug_log(
                                f"resolved indirect function {target_label} "
                                f"to 0x{explore_start:x}"
                            )
            except Exception as ex:  # pragma: no cover
                if debug:
                    _debug_log(
                        f"cannot resolve indirect function {target_label!r}: {ex!r}"
                    )
            features = arch.range_features(project, explore_start, explore_end)
            data, safe_used = _apply_safe_explore_data(
                data,
                explicit=explicit_data,
                features=features,
                call_target=call_target,
                label=target_label,
                file=src_file,
                config=config,
                argv=argv,
                env=env,
                arch=arch,
                debug=debug,
            )
            if safe_used:
                proto = _func_prototype(prototypes.get(target_label), data)
            prune = (
                not setup
                and not teardown
                and not argv_frame
                and not explicit_data
                and not _config_has_address_overrides(config)
                and not any(
                    features.get(key)
                    for key in ("calls", "branches", "memory", "fault")
                )
            )
            if prune:
                if debug:
                    _mca._debug_explore_skipped(config, "static features", True)
                solutions = []
            else:
                try:
                    solutions = _mca._explore_target_cached(
                        project,
                        cache_id,
                        explore_label,
                        explore_start,
                        explore_end,
                        ang_setup,
                        explore_funcs,
                        _exploration_data(data),
                        proto,
                        stack_size,
                        stack_align,
                        "random",
                        _config_seed_int(config),
                        config=config,
                        debug=debug,
                        teardown_asm=teardown or None,
                        errors=False,
                    )
                except Exception as ex:  # pragma: no cover
                    _mca._warn_exploration(target_label, ex)
                    solutions = []

            if (
                call_target is not None
                and not explicit_data
                and (
                    not solutions
                    or any(solution.get("writes") for solution in solutions)
                )
            ):
                try:
                    safe_data = _safe_inputs(call_target, arch, config)
                    if safe_data is not None:
                        data = _synthesize_explore_data(
                            target_label,
                            src_file,
                            safe_data,
                            config,
                            argv=argv,
                            env=env,
                            debug=debug,
                        )
                        solutions = []
                        safe_used = True
                        if debug:
                            _debug_log(f"using safe inputs for {target_label}")
                except Exception:  # pragma: no cover
                    pass

            _all_solutions = solutions or []
            data = _mca._merge_code_pages(data, solutions)
            _mca._debug_exploration_solutions(target_label, solutions, debug)
            angr_base = project.loader.main_object.mapped_base
            addr_offset = obj.runtime_base - angr_base
            bin_segs = [
                (s.vaddr, s.vaddr + s.memsize)
                for s in project.loader.main_object.segments
            ]
            addr_range = (
                (min(s[0] for s in bin_segs), max(s[1] for s in bin_segs))
                if bin_segs
                else None
            )

            symbol = None
            try:
                symbol = obj.get_symbol(target_label)
            except ValueError:
                pass
            target = symbol if symbol is not None else start + addr_offset
            if call_target is not None:
                target = call_target
                if debug:
                    _debug_log(
                        f"running the host-loaded copy of {target_label} "
                        f"at 0x{target:x}"
                    )
            is_region = ".." in str(target_label)
            if _code_align > 1:
                if int(target) % int(_code_align) == 0:
                    if debug:
                        _debug_log(
                            f"code: {target_label!r} addr=0x{int(target):x} "
                            f"align=0x{int(_code_align):x} (in place)"
                        )
                else:
                    try:
                        fs = obj._file_vaddr(start)
                        fe = obj._file_vaddr(end)
                        placed = obj.place_code(
                            fs, fe, int(_code_align), terminate=is_region
                        )
                    except Exception as ex:
                        raise ValueError(
                            f"cannot align measured code {target_label!r} to "
                            f"{_code_align} bytes: {ex}; use "
                            "--config.code.align=1 or target a relocatable region"
                        ) from ex
                    if debug:
                        _debug_log(
                            f"code: {target_label!r} relocated 0x{int(target):x} "
                            f"-> 0x{int(placed):x} align=0x{int(_code_align):x}"
                        )
                    target = placed
            elif debug:
                _debug_log(
                    f"code: {target_label!r} addr=0x{int(target):x} "
                    f"align=0x{int(_code_align):x} (in place)"
                )
            probe_asm = arch.call_seq_asm(target)
            code_asm = arch.call_seq_asm(target, fence=mode == "latency")
            code_asm = _with_align(code_asm, _resolved_align)

            backend = _resolve_backend(backend_arg, config, "loop")
            unroll_n = _resolve_unroll_n(None, config, backend)
            if backend == "unroll" and mode == "throughput":
                raise ValueError(
                    "backend 'unroll' can only be used with mode 'latency'"
                )
            _select_backend(config, backend)
            try:
                _static_addrs = _mca._static_table_addrs(
                    project, start, end, obj, solutions=solutions
                )
                _reserved = _mca._reserved_addresses(obj)
                _static_addrs = [a for a in _static_addrs if a not in _reserved]
            except Exception:
                _static_addrs = []
            try:
                _code_size = max(int(end) - int(start), 1)
                _code_addrs = list(
                    range(
                        int(target) & ~0x3F,
                        int(target) + _code_size,
                        0x40,
                    )
                )
            except (TypeError, ValueError):
                _code_addrs = []
            stack_info = None
            try:
                stack_info = {
                    "base": int(obj.stack_base),
                    "top": (
                        int(argv_frame["sp"]) if argv_frame else int(obj.stack_top) - 8
                    ),
                    "size": int(obj.stack_top) - int(obj.stack_base),
                    "frame": (
                        None
                        if argv_frame
                        else {
                            "save": int(obj.stack_base),
                            "sp": int(obj.stack_top) - 8,
                        }
                    ),
                }
            except (AttributeError, TypeError, ValueError):
                stack_info = None
            extra = {
                "addr_range": addr_range,
                "extra_addrs": list(_static_addrs or []),
                "code_addrs": _code_addrs,
                "argv_frame": argv_frame,
                "probe_asm": probe_asm,
                "stack_info": stack_info,
                "force_guard": True,
            }
            _patch_addr = None
            _saved_byte = None
            _poke_locked = False
            if is_region:
                try:
                    _candidate = int(end) + int(addr_offset)
                    if _poke_addr_safe(obj, _candidate):
                        # pylint: disable-next=consider-using-with
                        _POKE_LOCK.acquire()
                        _poke_locked = True
                        _patch_addr = _candidate
                        _saved_byte = ctypes.c_ubyte.from_address(_patch_addr).value
                        ctypes.c_ubyte.from_address(
                            _patch_addr
                        ).value = get_arch().ret_byte()
                except Exception:  # pragma: no cover
                    if _poke_locked:
                        try:
                            _POKE_LOCK.release()
                        except Exception:
                            pass
                        _poke_locked = False
                    _patch_addr = None
                    _saved_byte = None
            try:
                with _call_stub_code(arch, fence=mode == "latency") as _stub_call:
                    _stub_call = _with_align(_stub_call, _resolved_align)
                    for group in measure_groups:
                        _pin_group_iterations(None)
                        if backend == "unroll":
                            _slots = []
                            _unroll_extra = {**extra, "repeat": unroll_n}
                            result, _iterations = _measure_group(
                                config,
                                mode,
                                setup,
                                teardown,
                                solutions,
                                group,
                                arch,
                                target_label,
                                _iterations_tracker,
                                data,
                                _stub_call,
                                code_asm,
                                extra=_unroll_extra,
                                debug=debug,
                                models_tracker=_models_tracker,
                                fallback_tracker=_fallback_tracker,
                                slots_out=_slots,
                                simulated_ranges=simulated_ranges,
                            )
                            _pin_group_iterations(_iterations)
                            operations = 1 if mode == "latency" else _iterations
                            recs = _emit_records(
                                file_label,
                                rec_name,
                                result,
                                group,
                                _slots,
                                divisor=unroll_n,
                                operations=operations,
                                threads=_thread_count,
                            )
                            results.append(recs)
                            continue
                        _slots = []
                        _throughput_scale = _resolve_throughput_scale(config, mode)
                        _loop_extra = {**extra, "repeat": _throughput_scale}
                        if mode == "throughput" and _throughput_scale > 1 and debug:
                            _debug_log(
                                f"{target_label!r}: repeating call "
                                f"{_throughput_scale}x per trip with per-copy "
                                "state restore"
                            )
                        result, _iterations = _measure_group(
                            config,
                            mode,
                            setup,
                            teardown,
                            solutions,
                            group,
                            arch,
                            target_label,
                            _iterations_tracker,
                            data,
                            _stub_call,
                            code_asm,
                            extra=_loop_extra,
                            debug=debug,
                            models_tracker=_models_tracker,
                            fallback_tracker=_fallback_tracker,
                            slots_out=_slots,
                            simulated_ranges=simulated_ranges,
                        )
                        _scale_row_operations(result, _throughput_scale)
                        _record_divisor = 1
                        _chain_inputs = None
                        if mode == "latency" and _result_low_signal(
                            result,
                            group,
                            threshold=_BINARY_LOW_SIGNAL_THRESHOLD,
                        ):
                            _chain_inputs = _file_chain_inputs(
                                arch,
                                project,
                                start,
                                end,
                                is_region=is_region,
                                features=features,
                                config=config,
                                data=data,
                            )
                        if _chain_inputs is not None:
                            if debug:
                                _debug_log(
                                    f"{target_label!r}: loop latency is below timer "
                                    "resolution; measuring paired serialized "
                                    f"{_BINARY_CHAIN}-copy chains"
                                )
                            _chain_config = copy.deepcopy(config)
                            _base_iterations = max(1, int(_iterations or 1))
                            _pin_iterations(_chain_config, 2 * _base_iterations)
                            _chain_slots = []
                            with _call_stub_target(arch) as _stub_target:
                                _chain_code = arch.call_chain_asm(
                                    target,
                                    _stub_target,
                                    count=_BINARY_CHAIN,
                                    fence=True,
                                    preserve=_chain_inputs,
                                )
                                _chain_code = _with_align(_chain_code, _resolved_align)
                                _chain_result, _chain_iterations = _measure_group(
                                    _chain_config,
                                    mode,
                                    setup,
                                    teardown,
                                    solutions,
                                    group,
                                    arch,
                                    target_label,
                                    [],
                                    data,
                                    None,
                                    _chain_code,
                                    extra=extra,
                                    debug=debug,
                                    models_tracker=_models_tracker,
                                    fallback_tracker=_fallback_tracker,
                                    slots_out=_chain_slots,
                                    simulated_ranges=simulated_ranges,
                                )
                            result = _paired_chain_result(_chain_result, group)
                            if _chain_slots:
                                _slots = _paired_chain_slots(_chain_slots)
                            _record_divisor = _BINARY_CHAIN
                        _pin_group_iterations(_iterations)
                        operations = (
                            1
                            if mode != "throughput"
                            else (
                                None
                                if _iterations is None
                                else int(_iterations) * _throughput_scale
                            )
                        )
                        recs = _emit_records(
                            file_label,
                            rec_name,
                            result,
                            group,
                            _slots,
                            divisor=_record_divisor,
                            operations=operations,
                            threads=_thread_count,
                        )
                        results.append(recs)
            finally:
                if _patch_addr is not None:
                    try:
                        ctypes.c_ubyte.from_address(_patch_addr).value = _saved_byte
                    except Exception:
                        pass
                    _patch_addr = None
                if _poke_locked:
                    try:
                        _POKE_LOCK.release()
                    except Exception:
                        pass

    df = _combine_results(results)
    if df.empty:
        target_label = name or code or kwargs.get("target")
        raise ValueError(f"no measurements collected for {target_label!r}")

    if df.columns.size:
        try:
            from .core.sys import tsc_freq as _tsc_freq_fn

            _tsc = _tsc_freq_fn()
        except Exception:
            _tsc = None
        try:
            _op = float(cpu_info.get("freq"))
        except (TypeError, ValueError):
            _op = 0.0
        if _tsc and _tsc > 0:
            _freq = float(_tsc)
        else:
            _freq = _op
        if _freq and _freq > 0:
            for _column in list(df.columns):
                try:
                    _is_duration = core._is_duration_event(str(_column))
                except Exception:
                    _is_duration = False
                if _is_duration:
                    df[_column] = df[_column] * 1e9 / _freq

    flat_events = []
    for group in requested_groups:
        for event in group or ():
            if event not in flat_events:
                flat_events.append(event)
    for ev in flat_events:
        if ev not in df.columns:
            df[ev] = np.nan

    _resolved_iterations = _iterations_pinned
    if _resolved_iterations is None and _iterations_tracker:
        try:
            _resolved_iterations = max(_iterations_tracker)
        except Exception:
            pass
    if _resolved_iterations is None:
        _pinned_now, lo, _hi = _iterations_config(config)
        _resolved_iterations = _pinned_now if _pinned_now is not None else lo
    if _resolved_iterations is None:
        _resolved_iterations = _cfg.iterations_min()
    try:
        _set_backend_setting(config, "iterations", int(_resolved_iterations))
    except (TypeError, ValueError):
        pass
    if not _backend_resolved(config, backend):
        _select_backend(config, backend)

    if _fallback_tracker:
        try:
            data = _merge_fallback_data(data, _fallback_tracker)
        except Exception:
            pass
    try:
        if not data:
            data = {"regs": {}, "mem": {}}
        data = mark_model_chars(
            data, _models_tracker, locals().get("target_label") or name
        )
    except Exception:  # pragma: no cover
        pass

    try:
        col_data = {
            "regs": dict((data or {}).get("regs") or {}),
            "mem": dict((data or {}).get("mem") or {}),
            "heap": dict((data or {}).get("heap") or {}),
        }
        try:
            explored = _mca.explored_data_dict(
                _all_solutions, _models_tracker[-1] if _models_tracker else None
            )
            try:
                explicit_canon = set()
                for _k in col_data["regs"]:
                    try:
                        explicit_canon.add(_canonical_data_reg_key(_k))
                    except Exception:
                        explicit_canon.add(str(_k).strip().lower())
            except Exception:
                explicit_canon = set(col_data["regs"])
            for _reg, _val in (explored.get("regs") or {}).items():
                try:
                    _canon = _canonical_data_reg_key(_reg)
                except Exception:
                    _canon = str(_reg).strip().lower()
                if _canon in explicit_canon or _reg in col_data["regs"]:
                    continue
                col_data["regs"][_canon] = _val
                explicit_canon.add(_canon)
            for _addr, _val in (explored.get("mem") or {}).items():
                col_data["mem"].setdefault(_addr, _val)
        except Exception:
            pass
        df = add_param_columns(df, col_data)
    except Exception:  # pragma: no cover
        try:
            df = add_param_columns(df, data)
        except Exception:
            pass
    try:
        df = format_char_columns(df, data)
    except Exception:  # pragma: no cover
        pass

    try:
        df = _filter_bench_columns(df)
    except Exception:
        pass
    config = resolve_config(config, _config_output_resolvers(data))
    if code:
        df.attrs["config"] = config
        try:
            _host = hostname()
        except Exception:
            _host = None
        df.attrs["info"] = {"cpu": cpu_info, "binary": binary_id, "hostname": _host}
        df.attrs["file"] = None
    else:
        df.attrs["config"] = config
        df.attrs["info"] = info_dict
        df.attrs["file"] = file_label
    df.attrs["id"] = _id_hash(data, config, binary_id)
    df.attrs["data"] = data
    if data and data.get("chars"):
        df.attrs["data_chars"] = list(data["chars"])
    if argv:
        df.attrs["argv"] = list(argv)
    if env:
        df.attrs["env"] = list(env)
    if debug:
        try:
            _debug_log(f"results ({len(df)} rows):\n{df.to_string()}")
        except Exception:
            pass
    return df


@functools.cache
def _cpu_info_dict():
    return dict(cpuinfo(list(_CPUINFO_FIELDS)).iloc[0].to_dict())


def _needs_guard(arch, *chunks):
    reserved = {
        arch.canonical_register(reg)
        for reg in getattr(
            arch, "_HARNESS_LOOP_REGS", tuple(_ARCH_DEFAULTS._HARNESS_LOOP_REGS)
        )
    }
    used = set()
    for chunk in chunks:
        if not chunk:
            continue
        try:
            used |= set(arch.used_regs(chunk))
        except Exception:
            continue
    return bool(used & reserved)


def _align_directive(align):
    try:
        return get_arch().align_directive(align)
    except Exception:
        return ""


def _with_align(code, align):
    directive = _align_directive(align)
    if not directive or not code:
        return code
    return f"{directive}\n{code}"


def _align_only(align):
    directive = _align_directive(align)
    return f"{directive}\n" if directive else ""


def _unroll_copies(text, count):
    labels = set(get_arch().asm_label_def_regex().findall(text))
    if not labels:
        return [text] * count
    copies = []
    for index in range(count):
        text_copy = text
        for label in sorted(labels, key=len, reverse=True):
            replacement = f"{label}__unroll{index}"
            text_copy = re.sub(
                rf"(?<![A-Za-z0-9_.$]){re.escape(label)}(?![A-Za-z0-9_.$])",
                replacement,
                text_copy,
            )
        copies.append(text_copy)
    return copies


def _unroll_code(code, count):
    text = str(code or "")
    count = max(int(count), 1)
    if count == 1:
        return text
    labels = set(get_arch().asm_label_def_regex().findall(text))
    if not labels:
        if text.endswith((";", "\n")):
            return text * count
        return "\n".join([text] * count)
    return "\n".join(_unroll_copies(text, count))


def _repeat_code_asm(code, count, between=""):
    text = str(code or "")
    count = max(int(count), 1)
    if count == 1:
        return text
    lines = text.splitlines()
    prefix = []
    while lines and lines[0].strip().lower().startswith(".align"):
        prefix.append(lines.pop(0))
    body = "\n".join(lines)
    between = str(between or "").strip("\n")
    if not body.strip():
        inner = "\n".join([between] * (count - 1)) if between else ""
    else:
        copies = _unroll_copies(body, count)
        parts = []
        for index, block in enumerate(copies):
            if index and between:
                parts.append(between)
            parts.append(block)
        inner = "\n".join(parts)
    return "\n".join([*prefix, inner]) if prefix else inner


@functools.cache
def _takes_data_ptr(fn):
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):  # pragma: no cover
        return None
    return (
        len(params) >= 2
        and params[1].name in ("data_ptr", "_data_ptr")
        and params[1].kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )


def _arch_asm(name, meta, data_ptr=None, arch=None, **kw):
    if arch is None:
        arch = get_arch()
    fn = getattr(arch, name)
    takes_data_ptr = _takes_data_ptr(fn)
    if takes_data_ptr is None:
        return fn(meta, data_ptr, **kw) if kw else fn(meta, data_ptr)
    if takes_data_ptr:
        return fn(meta, data_ptr, **kw) if kw else fn(meta, data_ptr)
    return fn(meta, **kw)


def _iterations_config(config):
    spec = _backend_setting(config, "iterations", None)
    pinned = None
    lo = hi = None
    if isinstance(spec, dict):
        lo = spec.get("min")
        hi = spec.get("max")
    elif spec is not None:
        pinned = spec
    return pinned, lo, hi


def _backend_options(config, name):
    spec = (config or {}).get("backend")
    if not isinstance(spec, dict):
        return {}
    opts = spec.get(name)
    return opts if isinstance(opts, dict) else {}


def _backend_option(config, name, key, default=None):
    opts = _backend_options(config, name)
    value = opts.get(key)
    if value is not None:
        return value
    return default


def _probe_plan(config, backend="loop"):
    target = _backend_option(
        config, backend, "target", _cfg.backend_value(backend, "target")
    )
    _pinned, lo, hi = _iterations_config(config)
    lo = _cfg.iterations_min() if lo is None else lo
    hi = _cfg.iterations_max() if hi is None else hi
    return float(target), int(lo), int(hi)


def _iterations_needed(values, target_rel_se):
    try:
        arr = np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        return None
    arr = arr[np.isfinite(arr)]
    if arr.size < 4:
        return None
    median = float(np.median(arr))
    if median <= 0 or not np.isfinite(median):
        return None
    mad = float(np.median(np.abs(arr - median)))
    scale = 1.4826 * mad
    if not np.isfinite(scale):
        return None
    if scale <= 0:
        return 1
    try:
        target = float(target_rel_se)
    except (TypeError, ValueError):
        return None
    if target <= 0 or not np.isfinite(target):
        return None
    try:
        n = (1.253 * scale / (target * median)) ** 2
    except (OverflowError, ZeroDivisionError):
        return 1 << 63
    if not np.isfinite(n):
        return 1 << 63
    return max(1, int(np.ceil(n)))


def _low_signal_probe(values, threshold=10.0):
    try:
        arr = np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        return False
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return False
    median = float(np.median(arr))
    return bool(np.isfinite(median) and median <= float(threshold))


def _plan_iterations(
    measured,
    target_rel_se,
    min_iterations,
    max_iterations,
    *,
    groups=1,
    group_values=None,
):
    try:
        groups = max(1, int(groups))
    except (TypeError, ValueError):
        groups = 1
    min_total = max(1, int(min_iterations))
    max_total = max(min_total, int(max_iterations))
    required = None
    if group_values:
        groups = max(groups, len(group_values))
        per_group = []
        for values in group_values:
            need = _iterations_needed(values, target_rel_se)
            if need is not None:
                per_group.append(need)
        if per_group:
            required = max(per_group)
    if required is None:
        required = _iterations_needed(measured, target_rel_se)
        if required is None:
            return int(min_total)
    per_group = max(int(required), _MIN_GROUP_ITERATIONS)
    total = per_group * groups
    return int(np.clip(total, min_total, max_total))


def _plan_throughput_iterations(
    measured,
    target_rel_se,
    min_iterations,
    max_iterations,
    probe_iterations,
):
    min_total = max(1, int(min_iterations))
    max_total = max(min_total, int(max_iterations))
    try:
        arr = np.asarray(measured, dtype=float)
    except (TypeError, ValueError):
        return int(min_total)
    arr = arr[np.isfinite(arr)]
    if arr.size < 2:
        return int(min_total)
    try:
        probe_iterations = max(1, int(probe_iterations))
        target = float(target_rel_se)
    except (TypeError, ValueError):
        return int(min_total)
    if target <= 0 or not np.isfinite(target):
        return int(min_total)
    mean = float(np.mean(arr))
    if mean <= 0 or not np.isfinite(mean):
        return int(min_total)
    median = float(np.median(arr))
    mad = float(np.median(np.abs(arr - median)))
    noise = 1.4826 * mad
    if not np.isfinite(noise) or noise <= 0:
        std = float(np.std(arr, ddof=1)) if arr.size > 1 else 0.0
        noise = std if np.isfinite(std) else 0.0
    if noise <= 0:
        return int(min_total)
    per_trip = mean / probe_iterations
    if per_trip <= 0 or not np.isfinite(per_trip):
        return int(min_total)
    try:
        need = noise / (target * per_trip)
    except (OverflowError, ZeroDivisionError):
        need = float("inf")
    if not np.isfinite(need):
        return int(max_total) if need > 0 else int(min_total)
    if need <= min_total:
        return int(min_total)
    if need >= max_total:
        return int(max_total)
    return int(np.ceil(need))


def _iteration_groups(models, data):
    groups = 1
    try:
        groups = max(1, len(models or ()))
    except Exception:
        groups = 1
    try:
        lengths = [
            len(value)
            for value in data_param_columns(data).values()
            if isinstance(value, (list, tuple)) and len(value) > 1
        ]
    except Exception:
        lengths = []
    if lengths:
        try:
            total = max(1, groups)
            for length in lengths:
                total = math.lcm(total, int(length))
                if total > 4096:
                    total = 4096
                    break
            groups = max(1, total)
        except (TypeError, ValueError):
            pass
    return groups


def _group_iteration_values(measured, slots):
    if not slots:
        return None
    try:
        names = sorted(slots)
        columns = [list(slots[name]) for name in names]
        if not columns:
            return None
        count = len(measured)
        for column in columns:
            count = min(count, len(column))
        if count <= 0:
            return None
        arr = np.asarray(measured, dtype=float)
        buckets = {}
        for index in range(count):
            key = tuple(column[index] for column in columns)
            buckets.setdefault(key, []).append(arr[index])
    except Exception:
        return None
    return [np.asarray(values, dtype=float) for values in buckets.values() if values]


def _timed_regs_avoid(code, setup, teardown, data, arch):
    avoid = set()
    used = arch.used_regs
    for chunk in (code, setup, teardown):
        if chunk:
            try:
                avoid |= set(used(chunk))
            except Exception:
                pass
    if data:
        for r in data.get("regs") or {}:
            try:
                avoid |= set(used(str(arch.canonical_data_reg(r))))
            except Exception:
                pass
            try:
                avoid.add(str(r).strip().lower())
                avoid.add(str(arch.canonical_data_reg(r)).strip().lower())
            except Exception:
                pass
        try:
            avoid = {arch.canonical_register(r) for r in avoid}
        except Exception:
            pass
    return avoid


def _write_jit_map(addr, size, name):
    try:
        label = (
            str(name or "loop").strip().replace("\n", "_").replace(" ", "_") or "loop"
        )
        write_perf_map([(int(addr), int(size), f"perf_bench_loop:{label}")])
    except Exception:
        pass


def _join_asm(*parts):
    return "\n".join(str(p).strip("\n") for p in parts if str(p or "").strip())


def _restore_state_addrs(models, meta):
    val_col = meta.get("val_col") or {}
    write_addrs = set(meta.get("write_addrs") or ())
    table_addrs = [a for a in write_addrs if a in val_col]
    if not table_addrs:
        return []
    if not models:
        return sorted(table_addrs)
    reads = {}
    writes = []
    for model in models or ():
        if not isinstance(model, dict):
            continue
        for entry in model.get("reads") or ():
            try:
                addr = int(entry[0])
                length = max(int(entry[1]), 1) if len(entry) > 1 else 8
            except (TypeError, ValueError, IndexError):
                continue
            if addr in val_col:
                reads[addr] = max(reads.get(addr, 0), length)
        for entry in model.get("writes") or ():
            try:
                addr = int(entry[0])
                length = max(int(entry[1]), 1) if len(entry) > 1 else 8
            except (TypeError, ValueError, IndexError):
                continue
            if addr in val_col:
                writes.append((addr, length))
    seed = set()
    if reads and writes:
        for addr, length in reads.items():
            if addr not in write_addrs:
                continue
            lo, hi = addr, addr + max(length, 1)
            if any(not (hi <= waddr or lo >= waddr + wlen) for waddr, wlen in writes):
                seed.add(addr)
    known = set(reads)
    for key in meta.get("explicit_mem") or {}:
        try:
            addr = int(key, 0) if isinstance(key, str) else int(key)
        except (TypeError, ValueError):
            continue
        if addr in write_addrs and addr in val_col:
            seed.add(addr)
            known.add(addr)
    if not seed:
        return []
    candidates = [a for a in table_addrs if a in known]
    restore = set(seed)
    changed = True
    while changed:
        changed = False
        for addr in candidates:
            if addr in restore:
                continue
            if any(addr < other + 8 and other < addr + 8 for other in restore):
                restore.add(addr)
                changed = True
    return sorted(restore)


def _build_loop_asm(
    iterations,
    mode,
    code,
    setup,
    teardown,
    models,
    events,
    indices,
    levels,
    predictable,
    rng,
    arch,
    data=None,
    branch_cfg=None,
    mem_levels=None,
    extra_addrs=None,
    tlb_levels=None,
    argv_frame=None,
    stack_info=None,
    force_guard=False,
    repeat=1,
):
    events = _names(events)
    if isinstance(repeat, (bool, float)):
        raise ValueError(f"repeat must be an integer, got {repeat!r}")
    try:
        repeat = int(repeat)
    except (TypeError, ValueError) as ex:
        raise ValueError(f"repeat must be an integer, got {repeat!r}") from ex
    if repeat < 1:
        raise ValueError(f"repeat must be >= 1, got {repeat!r}")
    data_script = ""
    data2_script = ""
    data_iter = ""
    inter_reload = ""
    per_iter_buf = None
    meta = None
    has_explicit_mem = bool(data and data.get("mem"))
    has_explicit_dist = bool(
        data
        and any(
            isinstance(v, (list, tuple))
            for v in list((data.get("regs") or {}).values())
            + list((data.get("mem") or {}).values())
        )
    )
    _extra_set = _static_extra_addrs(extra_addrs)
    if models or has_explicit_mem or has_explicit_dist or _extra_set or mem_levels:
        buf, meta = _per_iter_data(
            models,
            iterations,
            levels,
            predictable,
            rng,
            arch,
            explicit=data,
            branch_cfg=branch_cfg,
            mem_levels=mem_levels,
            extra_addrs=_extra_set,
            tlb_levels=tlb_levels,
        )
        per_iter_buf = buf
        if meta["reg_col"] or meta["mem_addrs"] or meta.get("l1i_addrs"):
            _fill_evict_tables(buf, meta, buf.ctypes.data)
            prime = _arch_asm("prime_asm", meta, buf.ctypes.data, arch)
            reload_regs = {}
            for reg, val in ((data or {}).get("regs") or {}).items():
                try:
                    canon = _canonical_data_reg_key(reg)
                except Exception:
                    canon = str(reg).strip().lower()
                if canon not in (meta.get("reg_col") or {}):
                    reload_regs[reg] = val
            reload_data = {"regs": reload_regs} if reload_regs else None
            explicit_reload = arch.data_reload_asm(reload_data) if reload_data else ""
            restore_addrs = _restore_state_addrs(models, meta)
            restore_mem = ""
            restore_fn = getattr(arch, "restore_values_asm", None)
            if restore_addrs and restore_fn is not None:
                try:
                    restore_mem = str(
                        restore_fn(meta, buf.ctypes.data, restore_addrs) or ""
                    )
                except Exception:
                    restore_mem = ""
            inter_reload = _join_asm(restore_mem, prime, explicit_reload)
            if mode == "throughput":
                _hoist_values = bool(
                    meta.get("values_static") and not meta.get("target_writes")
                )
                data_script = _arch_asm(
                    "steer_asm",
                    meta,
                    buf.ctypes.data,
                    arch,
                    mem_levels=meta.get("mem_levels"),
                    write_values=_hoist_values,
                    tlb_toggle=False,
                )
                if _hoist_values:
                    data_iter = _join_asm(prime, explicit_reload)
                else:
                    data_iter = _join_asm(
                        _arch_asm("per_iter_asm", meta, buf.ctypes.data, arch),
                        explicit_reload,
                    )
                data2_script = explicit_reload
            else:
                steer = _arch_asm(
                    "steer_asm",
                    meta,
                    buf.ctypes.data,
                    arch,
                    mem_levels=meta.get("mem_levels"),
                )
                data_script = arch.preserve_steer_asm(steer) if steer else ""
                data2_script = _join_asm(prime, explicit_reload)
        else:
            if data:
                data2_script = arch.data_reload_asm(data)
                inter_reload = data2_script
                if mode == "throughput":
                    data_iter = _join_asm(data_iter, data2_script)
    elif data:
        data2_script = arch.data_reload_asm(data)
        inter_reload = data2_script
        if mode == "throughput":
            data_iter = _join_asm(data_iter, data2_script)

    argv_enter, argv_leave, argv_load = arch.argv_asm(argv_frame)
    if argv_load:
        data2_script = _join_asm(data2_script, argv_load)
        data_iter = _join_asm(data_iter, argv_load)
        inter_reload = _join_asm(inter_reload, argv_load)
    if argv_frame:
        setup = _join_asm(setup, argv_enter)
        teardown = _join_asm(argv_leave, teardown)
    stack_refresh = ""
    if stack_info:
        restores = []
        try:
            window_base = int(stack_info.get("base"))
            window_end = window_base + int(stack_info.get("size"))
            val_col = (meta or {}).get("val_col") or {}
            cols = int((meta or {}).get("K") or 0)
            if per_iter_buf is not None and cols:
                data_ptr = int(per_iter_buf.ctypes.data)
                for addr in sorted(_pinned_mem(data or {})):
                    if addr not in val_col:
                        continue
                    if int(addr) < window_base or int(addr) >= window_end:
                        continue
                    row = int(val_col[addr])
                    restores.append((int(addr), data_ptr + row * cols * 8))
        except (TypeError, ValueError):
            restores = []
        stack_refresh = arch.stack_refresh_asm(
            stack_info.get("base"),
            stack_info.get("size"),
            src=stack_info.get("src"),
            iterations=iterations,
            rows=stack_info.get("rows"),
            restores=restores,
        )
        _frame = stack_info.get("frame")
        if _frame and not argv_frame:
            _enter, _leave, _ = arch.argv_asm(_frame)
            setup = _join_asm(setup, _enter)
            teardown = _join_asm(_leave, teardown)
    tlb_restore = _arch_asm("tlb_restore_asm", meta, arch=arch)
    if repeat > 1:
        code = _repeat_code_asm(code, repeat, inter_reload)
    avoid = _timed_regs_avoid(code, None, None, data, arch)
    avoid.add(arch._PRIME_SCRATCH_REG)
    if meta is not None:
        for _rn in meta.get("reg_col", ()):
            avoid.add(str(_rn).strip().lower())
            try:
                avoid.add(arch.canonical_register(_rn))
            except Exception:
                pass
    body = " ".join(c for c in (code, setup, teardown, data2_script, data_iter) if c)
    may_call = _contains_call(body)
    harness_regs = {
        arch.canonical_register(reg)
        for reg in getattr(
            arch, "_HARNESS_LOOP_REGS", tuple(_ARCH_DEFAULTS._HARNESS_LOOP_REGS)
        )
    }
    needs_guard = bool(force_guard or may_call or (avoid & harness_regs))
    timing_avoid = avoid
    try:
        t0, t1 = arch.timing(events, indices, callee_saved=needs_guard, avoid=avoid)
    except ValueError as ex:
        if "cannot pick" not in str(ex):
            raise
        needs_guard = True
        code_avoid = _timed_regs_avoid(code, None, None, None, arch)
        non_code_avoid = _timed_regs_avoid(None, None, None, data, arch)
        try:
            non_code_avoid.add(arch.canonical_register(arch._PRIME_SCRATCH_REG))
        except Exception:
            non_code_avoid.add(str(arch._PRIME_SCRATCH_REG).strip().lower())
        if meta is not None:
            for _rn in meta.get("reg_col", ()):
                non_code_avoid.add(str(_rn).strip().lower())
                try:
                    non_code_avoid.add(arch.canonical_register(_rn))
                except Exception:
                    pass
        pool = {
            arch.canonical_register(reg)
            for reg in getattr(arch, "_CALLEE_SAVED_BASELINES", ())
        }
        allowed = {
            arch.canonical_register(reg)
            for reg in code_avoid
            if arch.canonical_register(reg) in pool
            and arch.canonical_register(reg) not in non_code_avoid
        }
        allowed.discard(arch.canonical_register(arch._PRIME_SCRATCH_REG))
        timing_avoid = avoid - allowed
        t0, t1 = arch.timing(events, indices, callee_saved=True, avoid=timing_avoid)
    if needs_guard:
        guard_pre, guard_post = arch.timed_guard(
            events, callee_saved=True, avoid=timing_avoid
        )
    else:
        guard_pre = guard_post = ""
    if guard_pre or guard_post:
        code = "\n".join(p for p in (guard_pre, code, guard_post) if p)
    full_asm = arch._BENCH[mode].format(
        code=code,
        setup=setup,
        teardown=teardown,
        data=data_script,
        data2=data2_script,
        data_iter=data_iter,
        stack_refresh=stack_refresh,
        t0=t0,
        t1=t1,
        tlb=tlb_restore,
    )
    return full_asm, (meta if per_iter_buf is not None else None), per_iter_buf


def _asm_error(code, ex):
    msg = str(ex)
    try:
        hint = get_arch().asm_error_hint(code, msg)
    except Exception:
        hint = None
    if hint is not None:
        raise ValueError(hint) from ex
    raise ex


def _run_measured(
    fn,
    args,
    map_name=None,
    index=None,
    config=None,
    budget=None,
    raw_counters=None,
    raw_out=None,
    managed_output=False,
):
    check_memory = index is None or int(index) % _MEMORY_CHECK_EVERY == 0
    before = _run_memory() if check_memory else 0
    if raw_counters:
        for counter in raw_counters:
            counter.enable()
    if managed_output:
        fn(ctypes.byref(args))
    else:
        with _fake_output(config):
            fn(ctypes.byref(args))
    if raw_out is not None:
        raw_out.append(_read_raw_counters(raw_counters))
    retire_exit_hooks()
    if not check_memory:
        return
    calls = max(1, int(args.iterations))
    after = _run_memory()
    _memory_record(calls, (after - before) / calls if after > before else 0.0)
    _check_growth(calls, map_name, index, used=after, budget=budget)


@contextlib.contextmanager
def _call_stub_target(arch):
    page = _jit_page(arch.return_stub_bytes(), in_use=True)
    try:
        yield ctypes.addressof(ctypes.c_char.from_buffer(page))
    finally:
        _jit_release(page)


@contextlib.contextmanager
def _call_stub_code(arch, fence=False, copies=1, serialize=False, preserve=()):
    try:
        copies = max(1, int(copies))
    except (TypeError, ValueError):
        copies = 1
    with _call_stub_target(arch) as target:
        if serialize:
            call = arch.call_seq_asm(
                target, fence=fence, serialize=True, preserve=preserve
            )
        else:
            call = arch.call_seq_asm(target, fence=fence)
        yield "\n".join([call] * copies)


def _store_model_bytes(addr, length, value):
    try:
        length = int(length)
    except (TypeError, ValueError):
        return
    if length <= 0 or length > 8:
        return
    try:
        payload = (int(value) & ((1 << (8 * length)) - 1)).to_bytes(length, "little")
    except (TypeError, ValueError, OverflowError):
        return
    try:
        ctypes.memmove(ctypes.c_void_p(int(addr)), payload, length)
    except (OSError, TypeError, ValueError):
        return


def _access_pages(accesses):
    pages = set()
    try:
        page_size = int(mmap.PAGESIZE)
    except (TypeError, ValueError):  # pragma: no cover
        page_size = 4096
    for addr, length, _value in accesses or ():
        try:
            addr = int(addr)
            length = max(int(length), 1)
        except (TypeError, ValueError):
            continue
        lo = addr & ~(page_size - 1)
        hi = (addr + length + page_size - 1) & ~(page_size - 1)
        pages.update(range(lo, max(lo + page_size, hi), page_size))
    return pages


def _model_world(model):
    world = {
        "regs": dict(model.get("regs") or {}),
        "reads": list(model.get("reads") or []),
        "writes": list(model.get("writes") or []),
    }
    for key in ("blocks", "branch_deps"):
        if key in model:
            world[key] = model[key]
    pages = _access_pages(world["reads"] + world["writes"])
    if pages:
        _map_data_pages({"mem": {f"0x{page:x}": 0 for page in pages}}, strict=False)
    _map_scratch_reg_pages([world])
    _drop_unmappable_models([world])
    return world


def _model_probe_asm(arch, model, body):
    regs = model.get("regs")
    try:
        return arch.model_probe_asm(regs, body)
    except Exception:
        return None


def _model_returns(arch, probe_asm, setup_asm, teardown_asm, model, config=None):
    body = "\n".join(part for part in (setup_asm, probe_asm, teardown_asm) if part)
    regs = dict((model or {}).get("regs") or {})
    harness = set(getattr(arch, "_HARNESS_REGS", ()) or ())
    for name in getattr(arch, "_ARG_REGS", ()) or ():
        try:
            canon = _canonical_data_reg_key(name)
        except Exception:
            canon = str(name).strip().lower()
        if canon not in harness:
            regs.setdefault(canon, 0)
    encoding = _model_probe_asm(arch, {"regs": regs}, body)
    if not encoding:
        return True
    page = _jit_page(encoding, in_use=True)
    try:
        fn = ctypes.CFUNCTYPE(None)(ctypes.addressof(ctypes.c_char.from_buffer(page)))
        writes = list(model.get("writes") or []) + list(model.get("reads") or [])
        return _run_once(fn, writes, config)
    finally:
        _jit_release(page)


def _run_once(fn, writes, config=None):
    with _OUTPUT_LOCK, _FORK_LOCK:
        return _run_once_locked(fn, writes, config)


def _run_once_locked(fn, writes, config=None):
    sys.stdout.flush()
    sys.stderr.flush()
    with _fake_output(config):
        read_fd, write_fd = os.pipe2(os.O_CLOEXEC)
        try:
            pid = os.fork()
        except Exception:  # pragma: no cover
            os.close(read_fd)
            os.close(write_fd)
            raise
        if pid == 0:
            _reset_fatal_handlers()
            try:
                os.close(read_fd)
            except OSError:
                os._exit(1)
            for addr, length, value in writes:
                _store_model_bytes(addr, length, value)
            try:
                fn()
                os.write(write_fd, b"1")
            except BaseException:
                pass
            os._exit(0)
        os.close(write_fd)
        try:
            ready, _w, _x = select.select([read_fd], [], [], _MODEL_PROBE_TIMEOUT)
            returned = bool(ready) and os.read(read_fd, 1) == b"1"
        except OSError:
            returned = False
        finally:
            os.close(read_fd)
            if not returned:
                _kill(pid)
        try:
            _waitpid(pid)
        except OSError:
            pass
    return returned


def _model_probe_key(models, probe_asm, setup_asm, teardown_asm):
    worlds = tuple(
        (
            tuple(sorted((str(k), repr(v)) for k, v in (m.get("regs") or {}).items())),
            tuple(tuple(t) for t in (m.get("reads") or ())),
            tuple(tuple(t) for t in (m.get("writes") or ())),
        )
        for m in models
    )
    return (worlds, str(probe_asm), str(setup_asm or ""), str(teardown_asm or ""))


def _runtable_models_impl(models, arch, probe_asm, setup_asm, teardown_asm, config):
    candidates = list(models)[:_MODEL_COUNT_LIMIT]
    keep = [
        world
        for world in (_model_world(m) for m in candidates)
        if _model_returns(arch, probe_asm, setup_asm, teardown_asm, world, config)
    ]
    if not keep:
        for m in candidates:
            world = _model_world({"regs": m.get("regs") or {}})
            if _model_returns(arch, probe_asm, setup_asm, teardown_asm, world, config):
                keep = [world]
                break
    if not keep:
        keep = [_model_world(m) for m in candidates]
    return keep[:_MODEL_COUNT_LIMIT]


@functools.cache
def _runtable_models_entry(arg):
    return _runtable_models_impl(*arg.take())


@_locked
def _runtable_models(
    models, arch, probe_asm, setup_asm="", teardown_asm="", config=None
):
    if not probe_asm or not models:
        return models
    key = _model_probe_key(models, probe_asm, setup_asm, teardown_asm)
    try:
        hash(key)
    except TypeError:
        return _runtable_models_impl(
            models, arch, probe_asm, setup_asm, teardown_asm, config
        )
    kept = _runtable_models_entry(
        _CacheEntryArg(
            key,
            (models, arch, probe_asm, setup_asm, teardown_asm, config),
        )
    )
    return copy.deepcopy(kept)


_runtable_models.cache_clear = _runtable_models_entry.cache_clear
_runtable_models.cache_info = _runtable_models_entry.cache_info


def _prepare_stack_info(info, iterations, mode, rng):
    if not info or mode != "latency":
        return None
    out = dict(info)
    frame = out.get("frame")
    top = out.get("sp")
    if top is None and isinstance(frame, dict):
        top = frame.get("sp")
    if top is None:
        top = out.get("top")
    base = out.get("base")
    size = out.get("size")
    try:
        sp = int(top) - 8
        stack_base = int(base)
        stack_size = int(size)
        window = min(stack_size, _STACK_REFRESH_WINDOW)
        window_base = max(stack_base + 16, sp - window)
        window = sp - window_base
    except (TypeError, ValueError):
        return None
    if window <= 0:
        return None
    window &= ~7
    if window <= 0:
        return None
    out["base"] = window_base
    out["size"] = window
    out["iterations"] = int(iterations)
    max_rows = max(1, _STACK_REFRESH_BYTES_MAX // max(window, 1))
    if iterations <= max_rows:
        rows = max(1, int(iterations))
    else:
        rows = 1 << (max_rows.bit_length() - 1)
    out["rows"] = rows
    try:
        payload = rng.randbytes(int(rows) * int(out["size"]))
        buffer = (
            np.frombuffer(payload, dtype=np.uint8)
            .reshape(int(rows), int(out["size"]))
            .copy()
        )
    except Exception:
        buffer = np.asarray(
            [
                [rng.getrandbits(8) for _ in range(int(out["size"]))]
                for _ in range(int(rows))
            ],
            dtype=np.uint8,
        )
    out["_buffer"] = buffer
    out["src"] = int(buffer.ctypes.data)
    return out


def _mode_backends(backend):
    if not isinstance(backend, dict):
        return {}
    out = {}
    for mode, name in backend.items():
        if name is None:
            continue
        mode = str(mode).strip()
        if mode not in _MODES:
            raise ValueError(
                f"unknown mode {mode!r} in backend map; "
                f"expected one of {', '.join(_MODES)}"
            )
        if name not in _BACKENDS:
            raise ValueError(
                f"unknown backend {name!r} for mode {mode!r}; "
                f"expected one of {', '.join(_BACKENDS)}"
            )
        out[mode] = name
    return out


def _contains_call(code):
    try:
        return get_arch().contains_call(code)
    except Exception:
        return True


def _code_may_touch_memory(arch, code):
    text = str(code or "")
    if not text.strip():
        return True
    try:
        if arch.contains_call(text):
            return True
    except Exception:
        return True
    try:
        normalized = arch.normalize_asm(text)
        blob = arch.assemble(normalized, 0)
        return bool(arch.asm_features(blob, 0).get("memory"))
    except Exception:
        return True


def _loop_asm(code):
    try:
        return get_arch().loop_asm(code)
    except Exception:
        return str(code or "")


def _resolve_backend(backend, config, default):
    if backend is None:
        backend = (config or {}).get("backend", default)
        if isinstance(backend, dict):
            backend = default
    if backend is None:
        backend = default
    name = str(backend).strip()
    if name not in _BACKENDS:
        raise ValueError(
            f"unknown backend {backend!r}; expected one of {', '.join(_BACKENDS)}"
        )
    return name


def _resolve_unroll_n(unroll_n, config, backend="unroll"):
    default_n = _cfg.backend_value("unroll", "count")
    return _resolve_backend_count(unroll_n, config, backend, default_n)


def _resolve_backend_count(value, config, backend, default):
    if value is None:
        value = _backend_option(config, backend, "count", default)
    if value is None:
        value = default
    try:
        value = int(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{backend} count must be an integer, got {value!r}") from e
    if value < 1:
        raise ValueError(f"{backend} count must be >= 1, got {value!r}")
    return value


def _resolve_loop_count(config):
    default = _cfg.backend_value("loop", "count")
    return _resolve_backend_count(None, config, "loop", default)


def _resolve_throughput_scale(config, mode):
    if mode != "throughput":
        return 1
    return _resolve_loop_count(config)


def _resolve_runs(config, backend):
    runs = _backend_option(config, backend, "runs", _cfg.backend_value(backend, "runs"))
    try:
        runs = int(runs)
    except (TypeError, ValueError) as e:
        raise ValueError(f"backend runs must be an integer, got {runs!r}") from e
    if runs < 1:
        raise ValueError(f"backend runs must be >= 1, got {runs!r}")
    return runs


def _resolve_probe_runs(config, backend, runs):
    probes = _backend_option(
        config, backend, "probes", _cfg.backend_value(backend, "probes")
    )
    try:
        probes = int(probes)
    except (TypeError, ValueError) as e:
        raise ValueError(f"backend probes must be an integer, got {probes!r}") from e
    return max(1, min(runs, probes))


def _measure_runs(mode, samples, runs):
    try:
        samples = max(1, int(samples))
    except (TypeError, ValueError):
        samples = 1
    try:
        runs = max(1, int(runs))
    except (TypeError, ValueError):
        runs = 1
    if mode == "throughput":
        return samples * runs
    return runs


def _used_backend_options(config, backend):
    runs = _resolve_runs(config, backend)
    target, _lo, _hi = _probe_plan(config, backend)
    used = {
        "probes": _resolve_probe_runs(config, backend, runs),
        "runs": runs,
        "target": target,
    }
    if backend == "unroll":
        used["count"] = _resolve_unroll_n(None, config, backend)
    elif backend == "loop":
        used["count"] = _resolve_loop_count(config)
    return {k: used[k] for k in sorted(used)}


def _backend_resolved(config, backend):
    spec = (config or {}).get("backend")
    if not isinstance(spec, dict) or backend not in spec:
        return False
    return set(spec) - _BACKEND_SETTING_KEYS == {backend}


def _select_backend(config, backend):
    used = _used_backend_options(config, backend)
    spec = (config or {}).get("backend")
    settings = {}
    if isinstance(spec, dict):
        for key in _BACKEND_SETTINGS:
            if key in spec:
                settings[key] = copy.deepcopy(spec[key])
    out = {backend: used}
    out.update(settings)
    config["backend"] = out
    return used


def _is_topdown_event(event):
    return isinstance(event, str) and core._event_base(event).startswith("topdown-")


def _topdown_group(events):
    names = [
        e
        for e in events or ()
        if isinstance(e, str)
        and not core._is_duration_event(e)
        and not core._is_memory_event(e)
    ]
    topdown = [e for e in names if _is_topdown_event(e)]
    if not topdown:
        return []
    others = [e for e in names if e not in topdown]
    if any(core._event_base(e) != "slots" for e in others):
        return []
    return topdown


for _name in (
    "_stack_size",
    "_stack_align",
    "_project_cache_id",
    "_bench_project",
):
    setattr(_mca, _name, globals()[_name])
