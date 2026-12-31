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

import ctypes
import errno
import functools
import glob
import importlib.machinery
import importlib.util
import math
import mmap
import os
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pandas as pd

from perf.arch import arch as get_arch
from perf.cfg import (
    perfconfig_entries,
    system_profile,
    system_profile_overrides,
)
from perf.data import loads_json

from .pmc import _parse_cpu_bitmap, _parse_cpu_list, _read_text, serialized

__all__ = [
    "Tuner",
    "asm_labels",
    "cpuinfo",
    "format_hz",
    "hostname",
    "is_asm_source",
    "resolve_profile",
    "status",
    "test",
    "tsc_freq",
    "tune",
]

_PROC_CPUINFO = "/proc/cpuinfo"
_PROC_CPUINFO_KEYS = {
    "vendor_id": ("vendor_id", str),
    "model name": ("brand_raw", str),
    "cpu family": ("family", int),
    "model": ("model", int),
    "stepping": ("stepping", int),
    "cpu cores": ("count", int),
}
_CPUINFO_FIELDS = (
    "cpu",
    "core",
    "numa",
    "arch",
    "platform",
    "vendor",
    "model",
    "family",
    "stepping",
    "freq",
    "L1i",
    "L1d",
    "L2",
    "L3",
)
_SIZE_RE = re.compile(r"([\d.]+)\s*([KMGT]?i?(?:[Bb])?)", re.IGNORECASE)
_OS_STABLE_FREQ_FILES = (
    "scaling_max_freq",
    "cpuinfo_max_freq",
    "base_frequency",
)
_OS_CUR_FREQ_FILES = (
    "scaling_cur_freq",
    "cpuinfo_cur_freq",
)
_CACHE_SIZE_INFO_KEYS = (
    ("L1d", ("l1d_cache_size", "l1_data_cache_size", "l1d_cache")),
    ("L1i", ("l1i_cache_size", "l1_instruction_cache_size", "l1i_cache")),
    ("L2", ("l2_cache_size", "l2_cache")),
    ("L3", ("l3_cache_size", "l3_cache")),
)
_COLUMNS = ("setting", "path", "before", "after", "status")
_STATUS_COLUMNS = ("setting", "path", "status")
_STATUS_REASONS = ("unavailable", "unsupported", "denied", "failed")
_TUNE_PROFILE = "performance"
_TUNE_LOCK = threading.RLock()
_FREQ_MIN = "/sys/devices/system/cpu/cpu*/cpufreq/scaling_min_freq"
_TURBO_PATH = "/sys/devices/system/cpu/intel_pstate/no_turbo"
_MSR_ENABLE = 0x1A0
_MSR_TURBO_BIT = 38
_COMMAND_TIMEOUT = 10
_ACTION_TIMEOUT = 30
_READONLY_KINDS = ("power", "kernel_arg")
_TUNABLE = (
    "aslr",
    "governor",
    "energy_performance_preference",
    "cpu_frequency",
    "turbo",
    "turbo_msr",
    "boost",
    "rdpmc",
    "smt",
    "nmi_watchdog",
    "watchdog",
    "numa_balancing",
    "thp",
    "thp_defrag",
    "khugepaged_defrag",
    "ksm",
    "swappiness",
    "stat_interval",
    "timer_migration",
    "perf_event_max_sample_rate",
    "perf_event_mlock_kb",
    "perf_event_paranoid",
    "kptr_restrict",
    "sched_autogroup_enabled",
    "sched_rt_runtime_us",
    "irqbalance",
    "irq_affinity",
    "power_supply",
    "isolcpus",
    "rcu_nocbs",
    "nohz_full",
)
_SETTINGS = {
    "aslr": {
        "path": "/proc/sys/kernel/randomize_va_space",
        "kind": "aslr",
    },
    "governor": {
        "path": "/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor",
        "kind": "text",
        "available": "scaling_available_governors",
    },
    "energy_performance_preference": {
        "path": "/sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference",
        "kind": "text",
        "available": "energy_performance_available_preferences",
    },
    "cpu_frequency": {
        "path": "/sys/devices/system/cpu/cpu*/cpufreq/scaling_{min,max}_freq",
        "kind": "freq",
    },
    "turbo": {
        "path": "/sys/devices/system/cpu/intel_pstate/no_turbo",
        "kind": "inverted_bool",
    },
    "boost": {
        "path": "/sys/devices/system/cpu/cpufreq/boost",
        "kind": "bool",
    },
    "rdpmc": {
        "path": get_arch()._RDPMC_SYSFS_PATH,
        "kind": "rdpmc",
    },
    "smt": {
        "path": "/sys/devices/system/cpu/smt/control",
        "kind": "smt",
    },
    "nmi_watchdog": {
        "path": "/proc/sys/kernel/nmi_watchdog",
        "kind": "bool",
    },
    "watchdog": {
        "path": "/proc/sys/kernel/watchdog",
        "kind": "bool",
    },
    "numa_balancing": {
        "path": "/proc/sys/kernel/numa_balancing",
        "kind": "bool",
    },
    "thp": {
        "path": "/sys/kernel/mm/transparent_hugepage/enabled",
        "kind": "choice",
        "choices": ("always", "madvise", "never"),
    },
    "thp_defrag": {
        "path": "/sys/kernel/mm/transparent_hugepage/defrag",
        "kind": "choice",
        "choices": ("always", "madvise", "defer", "defer+madvise", "never"),
    },
    "khugepaged_defrag": {
        "path": "/sys/kernel/mm/transparent_hugepage/khugepaged/defrag",
        "kind": "bool",
    },
    "ksm": {
        "path": "/sys/kernel/mm/ksm/run",
        "kind": "bool",
    },
    "swappiness": {
        "path": "/proc/sys/vm/swappiness",
        "kind": "int",
        "min": 0,
        "max": 200,
    },
    "stat_interval": {
        "path": "/proc/sys/vm/stat_interval",
        "kind": "int",
        "min": 1,
        "max": 3600,
    },
    "timer_migration": {
        "path": "/proc/sys/kernel/timer_migration",
        "kind": "bool",
    },
    "perf_event_max_sample_rate": {
        "path": "/proc/sys/kernel/perf_event_max_sample_rate",
        "kind": "int",
        "min": 1,
        "max": 1000000000,
    },
    "perf_event_mlock_kb": {
        "path": "/proc/sys/kernel/perf_event_mlock_kb",
        "kind": "int",
        "min": 0,
        "max": 16777216,
    },
    "perf_event_paranoid": {
        "path": "/proc/sys/kernel/perf_event_paranoid",
        "kind": "int",
        "min": -1,
        "max": 4,
    },
    "kptr_restrict": {
        "path": "/proc/sys/kernel/kptr_restrict",
        "kind": "int",
        "min": 0,
        "max": 2,
    },
    "sched_autogroup_enabled": {
        "path": "/proc/sys/kernel/sched_autogroup_enabled",
        "kind": "bool",
    },
    "sched_rt_runtime_us": {
        "path": "/proc/sys/kernel/sched_rt_runtime_us",
        "kind": "int",
        "min": -1,
        "max": 1000000,
    },
    "turbo_msr": {
        "path": "/dev/cpu/*/msr",
        "kind": "msr_turbo",
    },
    "irqbalance": {
        "path": "systemd:irqbalance",
        "kind": "service",
        "service": "irqbalance",
    },
    "irq_affinity": {
        "path": "/proc/irq/default_smp_affinity",
        "kind": "irq_affinity",
    },
    "power_supply": {
        "path": "/sys/class/power_supply",
        "kind": "power",
        "choices": ("ac", "battery", "any"),
    },
    "isolcpus": {
        "path": "/proc/cmdline",
        "kind": "kernel_arg",
        "arg": "isolcpus",
    },
    "rcu_nocbs": {
        "path": "/proc/cmdline",
        "kind": "kernel_arg",
        "arg": "rcu_nocbs",
    },
    "nohz_full": {
        "path": "/sys/devices/system/cpu/nohz_full",
        "kind": "kernel_arg",
        "arg": "nohz_full",
    },
}
_STOCK_SETTINGS = {
    "aslr": True,
    "governor": "powersave",
    "energy_performance_preference": "balance_performance",
    "cpu_frequency": "range",
    "turbo": True,
    "turbo_msr": True,
    "boost": True,
    "rdpmc": 1,
    "smt": True,
    "nmi_watchdog": True,
    "watchdog": True,
    "numa_balancing": True,
    "thp": "madvise",
    "thp_defrag": "madvise",
    "khugepaged_defrag": True,
    "ksm": False,
    "swappiness": 60,
    "stat_interval": 1,
    "timer_migration": True,
    "perf_event_max_sample_rate": 100000,
    "perf_event_mlock_kb": 516,
    "perf_event_paranoid": 2,
    "kptr_restrict": 1,
    "sched_autogroup_enabled": True,
    "sched_rt_runtime_us": 950000,
    "irqbalance": True,
    "irq_affinity": False,
    "power_supply": "ac",
    "isolcpus": False,
    "rcu_nocbs": False,
    "nohz_full": False,
}

_PROFILES = {
    "performance": {
        "aslr": False,
        "governor": "performance",
        "energy_performance_preference": "performance",
        "cpu_frequency": "max",
        "rdpmc": True,
        "nmi_watchdog": False,
        "watchdog": False,
        "numa_balancing": False,
        "ksm": False,
        "perf_event_max_sample_rate": 1,
        "perf_event_mlock_kb": 65536,
        "perf_event_paranoid": -1,
        "kptr_restrict": 0,
        "irqbalance": False,
        "power_supply": "ac",
        "nohz_full": False,
    },
    "powersave": {
        "governor": "powersave",
        "energy_performance_preference": "power",
        "cpu_frequency": "min",
        "turbo": False,
        "turbo_msr": False,
        "boost": False,
        "nmi_watchdog": False,
        "watchdog": False,
        "power_supply": "any",
    },
    "latency": {
        "aslr": False,
        "governor": "performance",
        "energy_performance_preference": "performance",
        "cpu_frequency": "max",
        "turbo": False,
        "turbo_msr": False,
        "boost": False,
        "rdpmc": True,
        "smt": False,
        "nmi_watchdog": False,
        "watchdog": False,
        "numa_balancing": False,
        "thp": "never",
        "thp_defrag": "never",
        "khugepaged_defrag": False,
        "ksm": False,
        "swappiness": 0,
        "stat_interval": 120,
        "timer_migration": False,
        "perf_event_max_sample_rate": 1,
        "perf_event_mlock_kb": 65536,
        "perf_event_paranoid": -1,
        "kptr_restrict": 0,
        "sched_autogroup_enabled": False,
        "sched_rt_runtime_us": -1,
        "irqbalance": False,
        "irq_affinity": True,
        "power_supply": "ac",
        "isolcpus": True,
        "rcu_nocbs": True,
        "nohz_full": False,
    },
    "throughput": {
        "aslr": False,
        "governor": "performance",
        "energy_performance_preference": "performance",
        "cpu_frequency": "max",
        "turbo": True,
        "turbo_msr": True,
        "boost": True,
        "rdpmc": True,
        "smt": True,
        "nmi_watchdog": False,
        "watchdog": False,
        "numa_balancing": False,
        "thp": "always",
        "thp_defrag": "always",
        "khugepaged_defrag": True,
        "ksm": False,
        "swappiness": 10,
        "stat_interval": 10,
        "timer_migration": True,
        "perf_event_max_sample_rate": 1,
        "perf_event_mlock_kb": 65536,
        "perf_event_paranoid": -1,
        "kptr_restrict": 0,
        "sched_autogroup_enabled": True,
        "sched_rt_runtime_us": 950000,
        "irqbalance": False,
        "irq_affinity": False,
        "power_supply": "ac",
        "isolcpus": False,
        "rcu_nocbs": False,
        "nohz_full": False,
    },
}
_TRUE = ("1", "true", "yes", "on", "enabled", "enable")
_FALSE = ("0", "false", "no", "off", "disabled", "disable")
_THP_CURRENT = re.compile(r"\[([^\]]+)\]")
_RDPMC_LEVELS = {0: "off", 1: "restricted", 2: "on"}
_PERMISSION_ERRNOS = (errno.EACCES, errno.EPERM)
_FREQ_ALIASES = {
    "auto": "range",
    "default": "range",
    "range": "range",
    "min": "min",
    "low": "min",
    "max": "max",
    "high": "max",
    "base": "base",
    "nominal": "base",
}
_THP_KEYS = ("thp", "thp_defrag")
_serialized = serialized(_TUNE_LOCK)
_SYSTEM_TEST_SCRIPT = "perf-system-test"


def resolve_profile(profile=_TUNE_PROFILE, overrides=None):
    target = dict(_STOCK_SETTINGS)
    name = str(profile).strip() if profile is not None else _TUNE_PROFILE
    name = name or _TUNE_PROFILE
    if name in _PROFILES:
        target.update(_PROFILES[name])
    elif name.endswith(".json") or Path(name).is_file():
        target.update(_validate_keys(_load_json(name)))
    else:
        raise ValueError(_profile_error(name))
    configured = system_profile_overrides()
    if configured:
        if overrides is None or isinstance(overrides, dict):
            overrides = {**configured, **(overrides or {})}
        else:
            target = _apply_overrides(target, configured)
    target = _apply_overrides(target, overrides)
    return {key: _normalize(key, target[key]) for key in _TUNABLE}


class Tuner:
    def __init__(self, root="/"):
        self.root = Path(root)

    def paths(self, name):
        if name == "cpu_frequency":
            return [path for pair in self._freq_pairs() for path in pair]
        return self._glob(_SETTINGS[name]["path"])

    def _is_writable_path(self, name):
        kind = _SETTINGS.get(name, {}).get("kind")
        if kind in _READONLY_KINDS:
            return True
        if name == "irqbalance":
            return False
        try:
            targets = self.paths(name)
        except OSError:  # pragma: no cover
            return False
        if not targets:
            return False
        try:
            return all(os.access(str(path), os.W_OK) for path in targets)
        except OSError:  # pragma: no cover
            return False

    def _user_includes(self, name, value):
        kind = _SETTINGS.get(name, {}).get("kind")
        if kind in _READONLY_KINDS:
            return True
        if self._is_writable_path(name):
            return True
        try:
            current = self._current_value(name)
        except Exception:  # pragma: no cover
            return False
        if current is None:
            return False
        try:
            return _display(name, current) == _display(name, value)
        except Exception:
            return current == value

    def _user_names(self, resolved):
        return [name for name in _TUNABLE if self._user_includes(name, resolved[name])]

    @_serialized
    def apply(self, profile=_TUNE_PROFILE, overrides=None, dry_run=False, user=False):
        resolved = resolve_profile(profile, overrides)
        names = self._user_names(resolved) if user else list(_TUNABLE)
        rows = [self._row(name, resolved[name], dry_run) for name in names]
        if user:
            rows = [
                row
                for row in rows
                if row.get("status") not in ("unavailable", "unsupported")
            ]
        frame = pd.DataFrame(rows, columns=list(_COLUMNS))
        warnings = self._compat_warnings(resolved)
        if warnings:
            frame.attrs["warnings"] = list(warnings)
        if user:
            frame.attrs["user"] = True
        return frame

    @_serialized
    def status(self, profile=_TUNE_PROFILE, overrides=None, user=False):
        resolved = resolve_profile(profile, overrides)
        names = self._user_names(resolved) if user else list(_TUNABLE)
        rows = [self._status_row(name, resolved[name]) for name in names]
        if user:
            rows = [row for row in rows if row.get("status") not in _STATUS_REASONS]
        frame = pd.DataFrame(rows, columns=list(_STATUS_COLUMNS))
        warnings = self._compat_warnings(resolved)
        if warnings:
            frame.attrs["warnings"] = list(warnings)
        profile_values = self.current(user=user)
        frame.attrs["profile"] = profile_values
        if user:
            frame.attrs["user"] = True
        return frame

    @_serialized
    def current(self, user=False):
        profile = {}
        names = list(_TUNABLE)
        if user:
            try:
                resolved = resolve_profile()
            except Exception:
                resolved = {}
            if resolved:
                names = self._user_names(resolved)
            else:
                names = [
                    n
                    for n in _TUNABLE
                    if _SETTINGS.get(n, {}).get("kind") in _READONLY_KINDS
                ]
        for name in names:
            value = self._current_value(name)
            if value is not None:
                profile[name] = value
        return profile

    def _current_value(self, name):
        kind = _SETTINGS[name]["kind"]
        if name == "cpu_frequency":
            return self._current_frequency()
        if name == "turbo_msr":
            return self._current_turbo_msr()
        if name == "irqbalance":
            if self.root != Path("/"):
                return None
            return self._service_state(_SETTINGS[name]["service"])
        if name == "irq_affinity":
            current = self._irq_affinity_current()
            return None if current is None else current == "on"
        if name == "power_supply":
            current = self._power_current()
            return current if current in ("ac", "battery") else None
        if kind == "kernel_arg":
            current = self._kernel_arg_current(name)
            return None if current is None else current == "on"
        paths = self.paths(name)
        if not paths:
            return None
        values = []
        for path in paths:
            raw = self._read(path)
            if raw is None:
                return None
            value = self._current_profile_value(name, raw)
            if value is None:
                return None
            if value not in values:
                values.append(value)
        return values[0] if len(values) == 1 else None

    def _current_profile_value(self, name, raw):
        kind = _SETTINGS[name]["kind"]
        text = str(raw).strip()
        if kind in ("aslr", "rdpmc"):
            number = _as_int(text)
            if number is not None:
                try:
                    return _normalize(name, number)
                except ValueError:
                    return None
        try:
            return _normalize(name, _decode(name, text))
        except ValueError:
            return None

    def _current_frequency(self):
        pairs = self._freq_pairs()
        if not pairs:
            return None
        modes = []
        values = []
        for minimum, maximum in pairs:
            low = self._read_int(minimum)
            high = self._read_int(maximum)
            info_low = self._read_int(minimum.with_name("cpuinfo_min_freq"))
            info_high = self._read_int(maximum.with_name("cpuinfo_max_freq"))
            base = self._read_int(minimum.with_name("base_frequency"))
            if low is None or high is None:
                return None
            values.append(low if low == high else None)
            if low != high:
                if low == info_low and high == info_high:
                    modes.append("range")
                else:
                    return None
            elif info_high is not None and high == info_high:
                modes.append("max")
            elif info_low is not None and low == info_low:
                modes.append("min")
            elif base is not None and low == base:
                modes.append("base")
            else:
                modes.append("freq")
        if all(mode == "range" for mode in modes):
            return "range"
        if all(value is not None for value in values) and len(set(values)) == 1:
            return values[0]
        if len(set(modes)) == 1 and modes[0] in ("max", "min", "base"):
            return modes[0]
        return None

    def _current_turbo_msr(self):
        cpuinfo_text = self._read(self._path("/proc/cpuinfo")) or ""
        if "GenuineIntel" not in cpuinfo_text:
            return None
        intel_pstate = self._path("/sys/devices/system/cpu/intel_pstate/no_turbo")
        try:
            if intel_pstate.exists():
                return None
        except OSError:  # pragma: no cover
            return None
        paths = self.paths("turbo_msr")
        if not paths:
            return None
        values = []
        for path in paths:
            try:
                value = self._msr_value(path)
            except OSError:  # pragma: no cover
                return None
            if value is None:
                return None
            if value not in values:
                values.append(value)
        return values[0] if len(values) == 1 else None

    def _status_row(self, name, value):
        row = self._row(name, value, dry_run=True)
        row_status = row["status"]
        return {
            "setting": row["setting"],
            "path": row["path"],
            "status": row_status if row_status in _STATUS_REASONS else row["after"],
        }

    def _compat_warnings(self, resolved):
        warnings = []
        try:
            nohz_on = bool(resolved.get("nohz_full", False))
        except Exception:
            nohz_on = False
        if nohz_on:
            intel_pstate = self._path("/sys/devices/system/cpu/intel_pstate/no_turbo")
            try:
                has_pstate = intel_pstate.exists()
            except OSError:
                has_pstate = False
            if has_pstate:
                warnings.append(
                    "nohz_full is incompatible with the intel_pstate driver "
                    "(see https://bugzilla.redhat.com/show_bug.cgi?id=1378529); "
                    "fix the CPU frequency or disable nohz_full"
                )
        return warnings

    def _path(self, value):
        path = Path(str(value))
        if self.root != Path("/"):
            path = self.root / path.relative_to("/")
        return path

    def _glob(self, pattern):
        try:
            found = glob.glob(str(self._path(pattern)))
        except OSError:  # pragma: no cover
            found = []
        return [Path(p) for p in sorted(found)]

    def _freq_pairs(self):
        pairs = []
        for minimum in self._glob(_FREQ_MIN):
            maximum = minimum.with_name("scaling_max_freq")
            if maximum.exists():
                pairs.append((minimum, maximum))
        return pairs

    def _read(self, path):
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:  # pragma: no cover
            return None

    def _read_int(self, path):
        value = self._read(path)
        if value is None:
            return None
        try:
            return int(value)
        except ValueError:  # pragma: no cover
            return None

    def _write(self, path, text):
        path.write_text(text, encoding="utf-8")

    def _current(self, name, path):
        raw = self._read(path)
        return _decode(name, raw) if raw is not None else None

    def _supported(self, name, value, paths):
        available = _SETTINGS[name].get("available")
        target = _display(name, value)
        if available:
            for path in paths:
                text = self._read(path.with_name(available))
                if text is not None and target not in text.split():
                    return False
        if name == "smt":
            for path in paths:
                raw = self._read(path)
                if raw is not None and raw.strip() == "notsupported":
                    return False
                if (
                    raw is not None
                    and raw.strip() == "forceoff"
                    and bool(value) is True
                ):
                    return False
        return True

    def _failure_status(self, failures):
        denied = all(
            isinstance(ex, PermissionError)
            or getattr(ex, "errno", None) in _PERMISSION_ERRNOS
            for ex in failures
        )
        return "denied" if denied else "failed"

    def _freq_targets(self, value, minimum):
        if isinstance(value, int):
            return value, value
        directory = minimum.parent
        low = self._read_int(directory / "cpuinfo_min_freq")
        high = self._read_int(directory / "cpuinfo_max_freq")
        if value == "range":
            return low, high
        if value == "min":
            return low, low
        if value == "max":
            if self._turbo_disabled():
                base = self._read_int(directory / "base_frequency")
                if base is not None:
                    return base, base
            return high, high
        base = self._read_int(directory / "base_frequency")
        if base is None:
            base = high
        return base, base

    def _turbo_disabled(self):
        try:
            raw = self._read(self._path(_TURBO_PATH))
            if raw is not None and raw.strip() == "1":
                return True
        except OSError:  # pragma: no cover
            pass
        try:
            raw = self._read(self._path(_SETTINGS["boost"]["path"]))
            if raw is not None and raw.strip() == "0":
                return True
        except OSError:  # pragma: no cover
            pass
        return False

    def _freq_write(self, minimum, maximum, low, high):
        current_low = self._read_int(minimum)
        if current_low is not None and high < current_low:
            self._write(minimum, str(low))
            self._write(maximum, str(high))
        else:
            self._write(maximum, str(high))
            self._write(minimum, str(low))

    def _freq_current(self, minimum, maximum):
        low = self._read_int(minimum)
        high = self._read_int(maximum)
        return f"{_freq_text(low)}..{_freq_text(high)}"

    def _frequency_row(self, value, dry_run):
        name = "cpu_frequency"
        target = _display(name, value)
        pairs = self._freq_pairs()
        if not pairs:
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": "",
                "after": target,
                "status": "unavailable",
            }
        current = []
        resolved = []
        for minimum, maximum in pairs:
            text = self._freq_current(minimum, maximum)
            if text not in current:
                current.append(text)
            low, high = self._freq_targets(value, minimum)
            resolved.append((minimum, maximum, low, high))
        row = {
            "setting": name,
            "path": str(_SETTINGS[name]["path"]),
            "before": ";".join(current),
            "after": target,
            "status": "planned",
        }
        if any(low is None or high is None for _, _, low, high in resolved):
            row["status"] = "failed"
            return row
        already = all(
            self._read_int(minimum) == low and self._read_int(maximum) == high
            for minimum, maximum, low, high in resolved
        )
        if already:
            row["status"] = "unchanged"
            row["after"] = row["before"]
            return row
        if dry_run:
            return row
        failures = []
        for minimum, maximum, low, high in resolved:
            try:
                self._freq_write(minimum, maximum, low, high)
            except OSError as ex:
                failures.append(ex)
        reread = []
        for minimum, maximum in pairs:
            text = self._freq_current(minimum, maximum)
            if text not in reread:
                reread.append(text)
        row["after"] = ";".join(reread)
        if failures:
            row["status"] = self._failure_status(failures)
        else:
            row["status"] = (
                "tuned"
                if all(
                    self._read_int(minimum) == low and self._read_int(maximum) == high
                    for minimum, maximum, low, high in resolved
                )
                else "failed"
            )
        return row

    def _service_state(self, service):
        systemctl = shutil.which("systemctl")
        if systemctl is not None:
            try:
                load = subprocess.run(
                    [systemctl, "show", "--property=LoadState", "--value", service],
                    capture_output=True,
                    text=True,
                    timeout=_COMMAND_TIMEOUT,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):  # pragma: no cover
                pass
            else:
                if load.returncode != 0:
                    pass
                elif load.stdout.strip() != "loaded":
                    pass
                else:
                    try:
                        active = subprocess.run(
                            [
                                systemctl,
                                "show",
                                "--property=ActiveState",
                                "--value",
                                service,
                            ],
                            capture_output=True,
                            text=True,
                            timeout=_COMMAND_TIMEOUT,
                            check=False,
                        )
                    except (OSError, subprocess.SubprocessError):
                        pass
                    else:
                        if active.returncode == 0:
                            value = active.stdout.strip()
                            if value in ("active", "activating", "reloading"):
                                return True
                            if value in (
                                "inactive",
                                "deactivating",
                                "failed",
                                "dead",
                            ):
                                return False
                            return None
        service_cmd = shutil.which("service")
        if service_cmd is not None:
            try:
                proc = subprocess.run(
                    [service_cmd, service, "status"],
                    capture_output=True,
                    text=True,
                    timeout=_COMMAND_TIMEOUT,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):  # pragma: no cover
                return None
            combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".lower()
            if "unrecognized" in combined or "not found" in combined:
                return None
            if proc.returncode == 0:
                return True
            return False
        return None

    def _service_set(self, service, enabled):
        action = "start" if enabled else "stop"
        errors = []

        def _failure(detail, returncode=None):
            low = str(detail).lower()
            if "permission" in low or "access denied" in low or "not authorized" in low:
                return PermissionError(errno.EACCES, detail)
            if returncode is not None and returncode != 1:
                return OSError(returncode, detail)
            return OSError(detail)

        systemctl = shutil.which("systemctl")
        if systemctl is not None:
            try:
                proc = subprocess.run(
                    [systemctl, action, service],
                    capture_output=True,
                    text=True,
                    timeout=_ACTION_TIMEOUT,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as ex:
                errors.append(ex if isinstance(ex, OSError) else OSError(str(ex)))
            else:
                if proc.returncode == 0:
                    return
                detail = proc.stderr.strip() or proc.stdout.strip() or action
                errors.append(_failure(detail, proc.returncode))
        service_cmd = shutil.which("service")
        if service_cmd is not None:
            try:
                proc = subprocess.run(
                    [service_cmd, service, action],
                    capture_output=True,
                    text=True,
                    timeout=_ACTION_TIMEOUT,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as ex:
                errors.append(ex if isinstance(ex, OSError) else OSError(str(ex)))
            else:
                if proc.returncode == 0:
                    return
                detail = proc.stderr.strip() or proc.stdout.strip() or action
                errors.append(_failure(detail, proc.returncode))
        if errors:
            raise errors[0]
        raise OSError(errno.ENOENT, "neither systemctl nor service found")

    def _readonly_row(self, name, value, current, available=True):
        target = _display(name, value)
        if not available:
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": "",
                "after": target,
                "status": "unavailable",
            }
        row_status = "unchanged" if current == target else "unsupported"
        return {
            "setting": name,
            "path": str(_SETTINGS[name]["path"]),
            "before": current,
            "after": current if row_status == "unchanged" else target,
            "status": row_status,
        }

    def _service_row(self, name, value, dry_run):
        service = _SETTINGS[name]["service"]
        if self.root != Path("/"):
            return self._readonly_row(name, value, "", False)
        current = self._service_state(service)
        row = self._readonly_row(
            name, value, _display(name, current), current is not None
        )
        if current is None:
            return row
        if current == bool(value):
            row["status"] = "unchanged"
            row["after"] = row["before"]
            return row
        if dry_run:
            row["status"] = "planned"
            return row
        try:
            self._service_set(service, bool(value))
        except OSError as ex:
            row["status"] = self._failure_status([ex])
            row["after"] = _display(name, self._service_state(service))
            return row
        fresh = self._service_state(service)
        row["after"] = _display(name, fresh)
        row["status"] = "tuned" if fresh == bool(value) else "failed"
        return row

    def _power_current(self):
        path = self._path(_SETTINGS["power_supply"]["path"])
        try:
            entries = list(path.iterdir())
        except OSError:  # pragma: no cover
            return None
        for entry in entries:
            if self._read(entry / "type") != "Mains":
                continue
            online = self._read(entry / "online")
            if online == "1":
                return "ac"
            if online == "0":
                return "battery"
        return None

    def _power_row(self, name, value):
        current = self._power_current()
        if current is None:
            return self._readonly_row(name, value, current, False)
        if str(value) == "any":
            row = self._readonly_row(name, value, current, True)
            row["after"] = row["before"]
            row["status"] = "unchanged"
            return row
        return self._readonly_row(name, value, current, True)

    def _kernel_arg_current(self, name):
        spec = _SETTINGS[name]
        path = self._path(spec["path"])
        text = self._read(path)
        if text is None:
            return None
        if name == "nohz_full":
            stripped = text.strip()
            if stripped in ("", "0", "(null)"):
                return "off"
            return "on"
        match = re.search(rf"\b{re.escape(spec['arg'])}=([^\s]+)", text)
        return "on" if match and match.group(1) not in ("", "0") else "off"

    def _kernel_arg_row(self, name, value):
        current = self._kernel_arg_current(name)
        return self._readonly_row(name, value, current, current is not None)

    def _isolated_cpus(self):
        found = set()
        for text in (
            self._read(self._path("/sys/devices/system/cpu/isolated")) or "",
            self._read(self._path("/proc/cmdline")) or "",
        ):
            for match in re.finditer(
                r"\b(?:isolcpus|nohz_full)\s*=\s*([0-9,\-\s]+)", text
            ):
                for part in match.group(1).split(","):
                    part = part.strip()
                    if not part or part == "0":
                        continue
                    low, _, high = part.partition("-")
                    try:
                        start = int(low.strip())
                        end = int(high.strip()) if high.strip() else start
                    except ValueError:
                        continue
                    found.update(range(start, end + 1))
            bare = text.strip()
            if re.fullmatch(r"[0-9,\-\s]+", bare or "") and "isolcpus" not in text:
                for part in bare.split(","):
                    part = part.strip()
                    if not part:
                        continue
                    low, _, high = part.partition("-")
                    try:
                        start = int(low.strip())
                        end = int(high.strip()) if high.strip() else start
                    except ValueError:
                        continue
                    found.update(range(start, end + 1))
        return found

    def _parse_affinity_mask(self, text):
        groups = [g.strip() for g in str(text).strip().split(",") if g.strip()]
        if not groups:
            return None
        mask = 0
        for group in groups:
            try:
                chunk = int(group, 16)
            except ValueError:
                return None
            mask = (mask << 32) | (chunk & 0xFFFFFFFF)
        return mask

    @staticmethod
    def _format_affinity_mask(mask):
        digits = f"{max(int(mask), 0):x}"
        groups = []
        while digits:
            groups.append(digits[-8:])
            digits = digits[:-8]
        return ",".join(reversed(groups)) or "0"

    def _irq_affinity_current(self):
        paths = self._irq_affinity_files()
        isolated = self._isolated_cpus()
        masks = []
        for path in paths:
            text = self._read(path)
            if text is None:
                continue
            mask = self._parse_affinity_mask(text)
            if mask is not None:
                masks.append(mask)
        if not masks:
            return None
        if not isolated:
            return "on"
        if any(mask & (1 << cpu) for mask in masks for cpu in isolated):
            return "off"
        return "on"

    def _irq_affinity_files(self):
        seen = {}
        default = self._path(_SETTINGS["irq_affinity"]["path"])
        if default.exists():
            seen[str(default)] = default
        for path in self._glob("/proc/irq/[0-9]*/smp_affinity"):
            seen[str(path)] = path
        return sorted(seen.values(), key=str)

    def _irq_affinity_row(self, name, value, dry_run=False):
        path = self._path(_SETTINGS[name]["path"])
        if not path.exists():
            return self._readonly_row(name, value, "", False)
        current = self._irq_affinity_current()
        if current is None:
            return self._readonly_row(name, value, current, False)
        if not value:
            row = self._readonly_row(name, value, current, True)
            row["after"] = row["before"]
            row["status"] = "unchanged"
            return row
        isolated = self._isolated_cpus()
        if not isolated:
            return self._readonly_row(name, value, current, True)
        if current == "on":
            return self._readonly_row(name, value, current, True)
        if dry_run:
            row = self._readonly_row(name, value, current, True)
            row["status"] = "planned"
            return row
        failures = []
        for target in self._irq_affinity_files():
            text = self._read(target)
            if text is None:
                continue
            mask = self._parse_affinity_mask(text)
            if mask is None:
                continue
            if all(not (mask & (1 << cpu)) for cpu in isolated):
                continue
            desired = mask
            for cpu in isolated:
                desired &= ~(1 << cpu)
            if desired == 0:
                continue
            try:
                self._write(target, self._format_affinity_mask(desired))
            except OSError as ex:
                failures.append(ex)
        after = self._irq_affinity_current()
        if after is None:
            return self._readonly_row(name, value, current, False)
        row = {
            "setting": name,
            "path": str(_SETTINGS[name]["path"]),
            "before": _display(name, current),
            "after": _display(name, after),
            "status": "unchanged",
        }
        if failures:
            row["after"] = row["before"]
            row["status"] = self._failure_status(failures)
            return row
        if after == "on":
            row["status"] = "tuned"
        else:
            row["after"] = row["before"]
            row["status"] = "failed"
        return row

    def _msr_value(self, path):
        fd = os.open(path, os.O_RDONLY)
        try:
            try:
                data = os.pread(fd, 8, _MSR_ENABLE)
            except (AttributeError, OSError):
                os.lseek(fd, _MSR_ENABLE, os.SEEK_SET)
                data = os.read(fd, 8)
        finally:
            try:
                os.close(fd)
            except OSError:  # pragma: no cover
                pass
        if len(data) != 8:
            return None
        value = int.from_bytes(data, "little")
        return not bool(value & (1 << _MSR_TURBO_BIT))

    def _msr_write(self, path, enabled):
        fd = os.open(path, os.O_RDWR)
        try:
            try:
                data = os.pread(fd, 8, _MSR_ENABLE)
            except (AttributeError, OSError):
                os.lseek(fd, _MSR_ENABLE, os.SEEK_SET)
                data = os.read(fd, 8)
            if len(data) != 8:
                raise OSError(errno.EIO, "short MSR read")
            value = int.from_bytes(data, "little")
            mask = 1 << _MSR_TURBO_BIT
            value = value & ~mask if enabled else value | mask
            payload = value.to_bytes(8, "little")
            try:
                os.pwrite(fd, payload, _MSR_ENABLE)
            except (AttributeError, OSError):
                os.lseek(fd, _MSR_ENABLE, os.SEEK_SET)
                os.write(fd, payload)
        finally:
            os.close(fd)

    def _msr_turbo_row(self, name, value, dry_run):
        cpuinfo_text = self._read(self._path("/proc/cpuinfo")) or ""
        if "GenuineIntel" not in cpuinfo_text:
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": "",
                "after": _display(name, value),
                "status": "unavailable",
            }
        intel_pstate = self._path("/sys/devices/system/cpu/intel_pstate/no_turbo")
        if intel_pstate.exists():
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": "",
                "after": _display(name, value),
                "status": "unavailable",
            }
        paths = self.paths(name)
        target = _display(name, value)
        if not paths:
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": "",
                "after": target,
                "status": "unavailable",
            }
        current = []
        failures = []
        unreadable = 0
        for path in paths:
            try:
                state = self._msr_value(path)
            except OSError as ex:
                failures.append(ex)
                continue
            if state is None:
                unreadable += 1
                continue
            label = _display(name, state)
            if label not in current:
                current.append(label)
        if failures or unreadable:
            if unreadable and not failures:
                failures.append(OSError(errno.EIO, "short MSR read"))
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": ",".join(current),
                "after": target,
                "status": self._failure_status(failures),
            }
        row = {
            "setting": name,
            "path": str(_SETTINGS[name]["path"]),
            "before": ",".join(current),
            "after": target,
            "status": "planned",
        }
        if len(current) == 1 and current[0] == target:
            row["status"] = "unchanged"
            row["after"] = row["before"]
            return row
        if dry_run:
            return row
        for path in paths:
            try:
                if self._msr_value(path) != bool(value):
                    self._msr_write(path, bool(value))
            except OSError as ex:
                failures.append(ex)
        reread = []
        for path in paths:
            try:
                state = self._msr_value(path)
            except OSError:  # pragma: no cover
                continue
            if state is None:
                continue
            label = _display(name, state)
            if label not in reread:
                reread.append(label)
        row["after"] = ",".join(reread)
        if failures:
            row["status"] = self._failure_status(failures)
        else:
            row["status"] = (
                "tuned"
                if all(self._msr_value(path) == bool(value) for path in paths)
                else "failed"
            )
        return row

    def _row(self, name, value, dry_run):
        if name == "cpu_frequency":
            return self._frequency_row(value, dry_run)
        if name == "turbo_msr":
            return self._msr_turbo_row(name, value, dry_run)
        if name == "irqbalance":
            return self._service_row(name, value, dry_run)
        if name == "irq_affinity":
            return self._irq_affinity_row(name, value, dry_run)
        if name == "power_supply":
            return self._power_row(name, value)
        if _SETTINGS[name]["kind"] == "kernel_arg":
            return self._kernel_arg_row(name, value)
        paths = self.paths(name)
        target = _display(name, value)
        if not paths:
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": "",
                "after": target,
                "status": "unavailable",
            }
        current = []
        for path in paths:
            text = self._current(name, path) or ""
            if text not in current:
                current.append(text)
        if not self._supported(name, value, paths):
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": ",".join(current),
                "after": target,
                "status": "unsupported",
            }
        encoded = _encode(name, value)
        if all(self._current(name, path) == target for path in paths):
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": ",".join(current),
                "after": ",".join(current),
                "status": "unchanged",
            }
        if dry_run:
            return {
                "setting": name,
                "path": str(_SETTINGS[name]["path"]),
                "before": ",".join(current),
                "after": target,
                "status": "planned",
            }
        failures = []
        for path in paths:
            try:
                self._write(path, encoded)
            except OSError as ex:
                failures.append(ex)
        reread = []
        for path in paths:
            text = self._current(name, path) or ""
            if text not in reread:
                reread.append(text)
        if failures:
            status_text = self._failure_status(failures)
        else:
            status_text = (
                "tuned"
                if all(self._current(name, path) == target for path in paths)
                else "failed"
            )
        return {
            "setting": name,
            "path": str(_SETTINGS[name]["path"]),
            "before": ",".join(current),
            "after": ",".join(reread),
            "status": status_text,
        }


def tune(profile=None, *, overrides=None, dry_run=False, user=False):
    if profile is None:
        profile = system_profile() or _TUNE_PROFILE
    frame = _tune(profile=profile, overrides=overrides, dry_run=dry_run, user=user)
    if "status" in frame.columns:
        try:
            frame = frame.drop(columns=["status"])
        except Exception:  # pragma: no cover
            pass
    return frame


def status(profile=None, *, overrides=None, user=False):
    if profile is None:
        profile = system_profile() or _TUNE_PROFILE
    return _status(profile=profile, overrides=overrides, user=user)


def test(cpu=None):
    path = _system_test_script()
    loader = importlib.machinery.SourceFileLoader("perf_system_test", str(path))
    spec = importlib.util.spec_from_loader("perf_system_test", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module.st_test(cpu=cpu)


@_serialized
def _tune(profile=_TUNE_PROFILE, overrides=None, root="/", dry_run=False, user=False):
    return Tuner(root).apply(
        profile=profile, overrides=overrides, dry_run=dry_run, user=user
    )


@_serialized
def _status(profile=_TUNE_PROFILE, overrides=None, root="/", user=False):
    return Tuner(root).status(profile=profile, overrides=overrides, user=user)


def _system_test_arch():
    try:
        name = getattr(get_arch(), "__name__", "")
        if name:
            return name.rsplit(".", 1)[-1]
    except Exception:  # pragma: no cover
        pass
    return platform.machine().lower()


def _system_test_pattern(values=None):
    arch = _system_test_arch()
    entries = perfconfig_entries("system")
    for key in ("test",):
        value = (values or {}).get(key) or entries.get(key)
        if isinstance(value, list):
            value = value[-1] if value else None
        if value:
            return str(value).replace("{arch}", arch)
    raise ValueError("missing test in perfconfig [system]")


def _system_test_base():
    system = shutil.which("perf-system")
    if system:
        return Path(system).resolve().parent
    return Path(__file__).resolve().parent.parent.parent.parent / "bin"


def _system_test_path(pattern, base):
    path = Path(pattern)
    candidates = []
    if path.is_absolute():
        candidates.append(path)
    else:
        candidates.extend(
            (Path(base) / path, Path.cwd() / path, Path(base) / _SYSTEM_TEST_SCRIPT)
        )
        found = shutil.which(str(path))
        if found:
            candidates.append(Path(found))
    found = shutil.which(_SYSTEM_TEST_SCRIPT)
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:  # pragma: no cover
            continue
    raise ValueError(
        f"cannot find {pattern!r}; expected an architecture-specific "
        "perf-system-test (configure `test` in [system])"
    )


def _system_test_script(values=None, *, base=None):
    return _system_test_path(_system_test_pattern(values), base or _system_test_base())


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value in (0, 1):
            return bool(value)
        return None
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    return None


def _as_int(value):
    if isinstance(value, bool):
        return None
    try:
        return int(str(value).strip(), 0)
    except (TypeError, ValueError):
        return None


def _normalize(name, value):
    spec = _SETTINGS[name]
    kind = spec["kind"]
    if kind == "rdpmc":
        if isinstance(value, bool):
            return 2 if value else 0
        number = _as_int(value)
        if number in (0, 1, 2):
            return number
        on = _as_bool(value)
        if on is not None:
            return 2 if on else 0
        raise ValueError(
            f"profile {name} needs a boolean (true/false) or an integer in "
            f"[0, 2], got {value!r}"
        )
    if kind in (
        "bool",
        "inverted_bool",
        "smt",
        "service",
        "msr_turbo",
        "kernel_arg",
        "irq_affinity",
    ):
        on = _as_bool(value)
        if on is None:
            raise ValueError(
                f"profile {name} needs a boolean (true/false), got {value!r}"
            )
        return on
    if kind == "aslr":
        if isinstance(value, bool):
            return value
        number = _as_int(value)
        if number in (0, 1, 2):
            return number
        on = _as_bool(value)
        if on is not None:
            return on
        raise ValueError(
            f"profile aslr needs a boolean (true/false) or 0/1/2, got {value!r}"
        )
    if kind == "freq":
        text = str(value).strip().lower()
        if text in _FREQ_ALIASES:
            return _FREQ_ALIASES[text]
        parsed = _parse_freq_khz(value)
        if parsed is not None and parsed > 0:
            return parsed
        number = _as_int(value)
        if number is not None and number > 0:
            return number
        raise ValueError(
            f"profile {name} needs min, max, base, range, or a positive "
            f"frequency in kHz (e.g. 2400000, '2.4GHz', '800MHz'), "
            f"got {value!r}"
        )
    if kind == "power":
        text = str(value).strip().lower()
        choices = spec.get("choices", ("ac", "battery", "any"))
        if text not in choices:
            raise ValueError(
                f"profile {name} must be one of "
                f"{', '.join(repr(c) for c in choices)}, got {value!r}"
            )
        return text
    if kind == "choice":
        text = str(value).strip().lower()
        choices = spec.get("choices", ())
        if text not in choices:
            raise ValueError(
                f"profile {name} must be one of "
                f"{', '.join(repr(c) for c in choices)}, got {value!r}"
            )
        return text
    if kind == "int":
        number = _as_int(value)
        low, high = spec.get("min"), spec.get("max")
        if (
            number is None
            or (low is not None and number < low)
            or (high is not None and number > high)
        ):
            raise ValueError(
                f"profile {name} must be an integer in [{low}, {high}], got {value!r}"
            )
        return number
    text = str(value).strip()
    if not text:
        raise ValueError(f"profile {name} must not be empty")
    return text


def _encode(name, value):
    kind = _SETTINGS[name]["kind"]
    if kind == "rdpmc":
        if isinstance(value, bool):
            return "2" if value else "0"
        return str(int(value))
    if kind == "aslr":
        if isinstance(value, bool):
            return "2" if value else "0"
        return str(value)
    if kind == "bool":
        return "1" if value else "0"
    if kind == "inverted_bool":
        return "0" if value else "1"
    if kind == "smt":
        return "on" if value else "off"
    if kind == "msr_turbo":
        return "0" if value else "1"
    if kind == "service":
        return "active" if value else "inactive"
    if kind == "kernel_arg":
        return "1" if value else "0"
    if kind == "irq_affinity":
        return "1" if value else "0"
    return str(value)


def _decode(name, raw):
    text = str(raw).strip()
    kind = _SETTINGS[name]["kind"]
    if kind == "rdpmc":
        try:
            return _RDPMC_LEVELS.get(int(text), text)
        except (TypeError, ValueError):
            return text
    if kind == "aslr":
        return {"0": "off", "1": "partial", "2": "on"}.get(text, text)
    if kind == "bool":
        low = text.strip().lower()
        if low in ("1", "y", "yes", "true", "on", "enabled", "enable"):
            return "on"
        if low in ("0", "n", "no", "false", "off", "disabled", "disable"):
            return "off"
        return text
    if kind in ("inverted_bool", "msr_turbo"):
        low = text.strip().lower()
        if low in ("0", "n", "no", "false", "off", "disabled", "disable"):
            return "on"
        if low in ("1", "y", "yes", "true", "on", "enabled", "enable"):
            return "off"
        return text
    if kind == "smt":
        if text.strip() == "forceoff":
            return "off"
        found = _THP_CURRENT.search(text)
        return found.group(1) if found else text
    if kind in ("service", "kernel_arg", "irq_affinity"):
        low = text.strip().lower()
        if low in ("1", "active", "activating", "reloading", "enabled", "enable"):
            return "on"
        if low in (
            "0",
            "inactive",
            "deactivating",
            "failed",
            "dead",
            "disabled",
            "disable",
            "off",
            "false",
            "no",
        ):
            return "off"
        return text
    if name in _THP_KEYS:
        found = _THP_CURRENT.search(text)
        return found.group(1) if found else text
    return text


def _parse_freq_khz(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = int(value)
        except (TypeError, ValueError):  # pragma: no cover
            return None
        return number if number > 0 else None
    text = str(value).strip().lower().replace(" ", "")
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(ghz|mhz|khz|hz)", text)
    if not match:
        return None
    number, unit = float(match.group(1)), match.group(2)
    factor = {"ghz": 1000000.0, "mhz": 1000.0, "khz": 1.0, "hz": 0.001}[unit]
    return int(number * factor)


def _freq_text(value):
    if value is None:
        return ""
    if value >= 1_000_000:
        return f"{value / 1_000_000:g}GHz"
    if value >= 1_000:
        return f"{value / 1_000:g}MHz"
    return f"{value}kHz"


def _display(name, value):
    if isinstance(value, bool):
        return "on" if value else "off"
    if name == "aslr" and isinstance(value, int):
        return {0: "off", 1: "partial", 2: "on"}.get(value, str(value))
    if name == "rdpmc" and isinstance(value, int):
        return _RDPMC_LEVELS.get(value, str(value))
    if name == "cpu_frequency" and isinstance(value, int):
        return _freq_text(value)
    return str(value)


def _profile_error(profile):
    return (
        f"unknown profile {profile!r}; expected one of "
        f"{', '.join(_PROFILES)}, or a JSON file (e.g. latency.json)"
    )


def _load_json(profile):
    path = Path(str(profile))
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as ex:
        raise ValueError(f"cannot read profile {profile!r}: {ex}") from ex
    try:
        loaded = loads_json(text)
    except ValueError as ex:
        raise ValueError(f"invalid JSON in profile {profile!r}: {ex}") from ex
    if not isinstance(loaded, dict):
        raise ValueError("profile file must contain a JSON object")
    return loaded


def _override_items(overrides):
    if overrides is None:
        return []
    if isinstance(overrides, dict):
        return list(overrides.items())
    if isinstance(overrides, str):
        overrides = [overrides]
    try:
        items = list(overrides)
    except TypeError as ex:
        raise ValueError(f"profile overrides must be a dict, got {overrides!r}") from ex
    out = []
    for item in items:
        if isinstance(item, str):
            key, sep, value = item.partition("=")
            if not sep:
                raise ValueError(
                    f"invalid profile override {item!r}; expected key=value"
                )
            out.append((key, value))
        else:
            try:
                out.extend(item.items())
            except AttributeError as ex:
                raise ValueError(
                    f"invalid profile override {item!r}; expected key=value"
                ) from ex
    return out


def _apply_overrides(target, overrides):
    for key, value in _override_items(overrides):
        name = str(key).strip()
        if name.startswith("profile."):
            name = name[len("profile.") :]
        if name not in _SETTINGS:
            raise ValueError(
                f"unknown profile key {name!r}; expected one of {', '.join(_TUNABLE)}"
            )
        target[name] = _normalize(name, value)
    return target


def _validate_keys(values):
    for key in values:
        if key not in _SETTINGS:
            raise ValueError(
                f"unknown profile key {key!r}; expected one of {', '.join(_TUNABLE)}"
            )
    return values


def is_asm_source(path):
    return get_arch().is_asm_source(path)


def asm_labels(file):
    return get_arch().asm_labels(_asm_read(file))


def _arch_spec_fields():
    try:
        from perf.arch import spec_fields

        fields = spec_fields(None)
    except Exception:
        return {}
    out = {}
    for key, value in (fields or {}).items():
        if isinstance(value, (dict, list)):
            continue
        out[str(key)] = value
    return out


def cpuinfo(event=None):
    cols = list(_CPUINFO_FIELDS)
    frame = _CpuInfoFrame(_cpuinfo_rows()).reindex(columns=cols)
    if event is None:
        return frame
    from perf.data import expand_names
    from perf.util import split_spec

    extra = _arch_spec_fields()
    pool = list(frame.columns) + [k for k in extra if k not in frame.columns]
    requested = expand_names(frame, split_spec(event), pool=pool)
    missing = [name for name in requested if name not in frame.columns]
    for name in missing:
        if name in extra:
            frame[name] = extra[name]
    unknown = [name for name in requested if name not in frame.columns]
    if unknown:
        raise ValueError(
            f"unknown columns: {', '.join(unknown)}; "
            f"available: {', '.join(str(c) for c in pool)}"
        )
    return frame[requested] if requested else frame


@functools.cache
def hostname():
    try:
        return socket.gethostname()
    except Exception:  # pragma: no cover
        return None


@functools.cache
def format_hz(hz):
    try:
        hz = int(hz)
    except (TypeError, ValueError):
        return None
    if hz <= 0:
        return None
    if hz >= 1_000_000_000:
        return f"{hz / 1_000_000_000:.1f}Ghz"
    if hz >= 1_000_000:
        return f"{hz / 1_000_000:.0f}Mhz"
    if hz >= 1_000:
        return f"{hz / 1_000:.0f}Khz"
    return f"{hz}Hz"


def tsc_freq():
    return _tsc_hz()


class _CpuInfoFrame(pd.DataFrame):
    @property
    def _constructor(self):
        return _CpuInfoFrame

    @property
    def _constructor_sliced(self):
        return pd.Series

    def _display(self):
        out = pd.DataFrame(self.copy())
        if "freq" in out.columns and pd.api.types.is_numeric_dtype(out["freq"]):
            out["freq"] = [format_hz(v) or "" for v in out["freq"]]
        return out

    def __repr__(self):
        return repr(self._display())

    def __str__(self):
        return str(self._display())

    def _repr_html_(self):
        return getattr(self._display(), "_repr_html_")()


def _asm_read(path):
    src = str(path)
    if not os.path.isfile(src):
        raise ValueError(f"file {src!r} does not exist")
    try:
        with open(src, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError as ex:
        raise ValueError(f"file {src!r} cannot be read: {ex}") from ex


def _cpuinfo_cache_key():
    try:
        return (tuple(_online_cpus()),)
    except Exception:  # pragma: no cover
        return None


def _cpuinfo_rows():
    key = _cpuinfo_cache_key()
    if key is not None:
        return _cpuinfo_rows_cached(key)
    return _compute_cpuinfo_rows()


@functools.cache
def _cpuinfo_rows_cached(_key):
    return _compute_cpuinfo_rows()


def _chip_info():
    info = _cpuinfo()
    return {
        "arch": info.get("arch_string_raw"),
        "platform": platform.platform(),
        "vendor": info.get("brand_raw"),
        "model": info.get("model"),
        "family": info.get("family"),
        "stepping": info.get("stepping"),
    }


def _compute_cpuinfo_rows():
    chip = _chip_info()
    cpus = _online_cpus()
    if not cpus:
        raise RuntimeError("no online CPUs found under /sys/devices/system/cpu")
    rows = []
    fallback_sizes = None
    for cpu in cpus:
        sizes = _sysfs_cache_sizes(cpu)
        if not sizes:
            if fallback_sizes is None:
                try:
                    fallback_sizes = _fallback_cache_sizes()
                except Exception:
                    fallback_sizes = {}
            sizes = fallback_sizes or {}
        rows.append(
            {
                "cpu": int(cpu),
                "core": _cpu_core_id(cpu),
                "numa": _cpu_numa_node(cpu),
                **chip,
                "freq": _cpu_freq(cpu),
                "L1i": sizes.get("L1i"),
                "L1d": sizes.get("L1d"),
                "L2": sizes.get("L2"),
                "L3": sizes.get("L3"),
            }
        )
    if not rows:
        raise RuntimeError("no CPU info rows collected")
    return rows


def _tsc_calibrate(delay=0.05):
    try:
        code = get_arch().tsc_reader_bytes()
        page = mmap.mmap(
            -1,
            len(code),
            prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
            flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
        )
        page.write(code)
        fn = ctypes.CFUNCTYPE(ctypes.c_uint64)(
            ctypes.addressof(ctypes.c_char.from_buffer(page))
        )
        try:
            t0 = fn()
            p0 = time.perf_counter()
            time.sleep(delay)
            p1 = time.perf_counter()
            t1 = fn()
        finally:
            page.close()
        dt = p1 - p0
        if dt <= 0:
            return None
        hz = int((t1 - t0) / dt)
        return hz if hz > 0 else None
    except Exception:  # pragma: no cover
        return None


def _resolve_cpu(cpu):
    try:
        if cpu is not None:
            return int(cpu)
        return int((_online_cpus() or [0])[0])
    except Exception:  # pragma: no cover
        return 0


def _read_khz(cpu, name):
    txt = _read_text(f"/sys/devices/system/cpu/cpu{int(cpu)}/cpufreq/{name}")
    if not txt:
        return None
    try:
        khz = int(txt.split()[0], 0)
    except (TypeError, ValueError):
        return None
    return khz if khz > 0 else None


def _os_cpu_max_hz(cpu):
    try:
        cpu = int(cpu)
    except Exception:  # pragma: no cover
        return None
    for name in _OS_STABLE_FREQ_FILES:
        try:
            khz = _read_khz(cpu, name)
        except Exception:  # pragma: no cover
            continue
        if khz:
            return khz * 1000
    return None


def _proc_cpu_mhz(cpu):
    try:
        wanted = int(cpu)
    except Exception:  # pragma: no cover
        wanted = None
    try:
        with open(_PROC_CPUINFO, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:  # pragma: no cover
        return None
    blocks = []
    current_proc = None
    current_mhz = None
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue  # pragma: no cover
        k = key.strip().lower()
        if k == "processor":
            if current_proc is not None or current_mhz is not None:
                blocks.append((current_proc, current_mhz))  # pragma: no cover
            try:
                current_proc = int(value.strip(), 0)
            except (TypeError, ValueError):  # pragma: no cover
                current_proc = None
            current_mhz = None
        elif k == "cpu mhz":
            try:
                mhz = float(value.strip())
            except ValueError:
                continue
            if mhz > 0:
                current_mhz = mhz
    if current_proc is not None or current_mhz is not None:
        blocks.append((current_proc, current_mhz))
    if not blocks:
        return None
    if wanted is None:
        return None  # pragma: no cover
    for proc, mhz in blocks:
        if proc == wanted and mhz:
            return int(mhz * 1_000_000)
    return None


def _os_cpu_cur_hz(cpu):
    try:
        cpu = int(cpu)
    except Exception:  # pragma: no cover
        return None
    for name in _OS_CUR_FREQ_FILES:
        try:
            khz = _read_khz(cpu, name)
        except Exception:  # pragma: no cover
            continue
        if khz:
            return khz * 1000  # pragma: no cover
    try:
        hz = _proc_cpu_mhz(cpu)
    except Exception:  # pragma: no cover
        hz = None  # pragma: no cover
    return hz if hz and hz > 0 else None


@functools.cache
def _tsc_hz():
    for probe in (
        lambda: get_arch().cpuid_tsc_hz(),
        _tsc_calibrate,
    ):
        try:
            hz = probe()
        except Exception:  # pragma: no cover
            hz = None
        if hz and hz > 0:  # pragma: no cover
            return int(hz)
    return None  # pragma: no cover


@functools.cache
def _cpu_freq(cpu=None):
    resolved = _resolve_cpu(cpu)
    for probe in (
        lambda: _os_cpu_max_hz(resolved),
        _tsc_hz,
        lambda: _os_cpu_cur_hz(resolved),
    ):
        try:
            hz = probe()
        except Exception:  # pragma: no cover
            hz = None
        if hz and hz > 0:
            return int(hz)
    return None


@functools.cache
def _format_bytes(n):
    try:
        f = float(n)
    except (TypeError, ValueError, OverflowError):  # pragma: no cover
        return None
    if not math.isfinite(f) or f <= 0:
        return None
    if f >= 1024**4:
        return f"{f / 1024**4:g}Tb"
    if f >= 1024**3:
        return f"{f / 1024**3:g}Gb"
    if f >= 1024**2:
        return f"{f / 1024**2:g}Mb"
    if f >= 1024:
        return f"{f / 1024:g}Kb"
    if float(int(f)) == f:
        return f"{int(f)}b"
    return f"{f:g}b"  # pragma: no cover


@functools.cache
def _format_size(v):
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        m = _SIZE_RE.fullmatch(s)
        if m:
            num, unit = m.group(1), (m.group(2) or "").lower()
            if not unit:
                try:
                    f = float(num)
                    num_s = f"{f:g}"
                except (TypeError, ValueError):  # pragma: no cover
                    num_s = num
                return num_s or None
            first = unit[0]
            if first == "b":
                try:
                    f = float(num)
                    num_s = f"{f:g}"
                except (TypeError, ValueError):  # pragma: no cover
                    num_s = num
                return f"{num_s}b" or None
            if first in ("k", "m", "g", "t"):
                try:
                    f = float(num)
                except (TypeError, ValueError):
                    mapping = {"k": "Kb", "m": "Mb", "g": "Gb", "t": "Tb"}
                    return f"{num}{mapping.get(first, unit)}"
                mult = {
                    "k": 1024,
                    "m": 1024**2,
                    "g": 1024**3,
                    "t": 1024**4,
                }[first]
                return _format_bytes(f * mult)
            try:
                f = float(num)
                num_s = f"{f:g}"
            except (TypeError, ValueError):
                num_s = num
            mapping = {"k": "Kb", "m": "Mb", "g": "Gb", "t": "Tb", "b": "b"}
            return f"{num_s}{mapping.get(first, unit)}"
        try:
            v = int(s, 0)
        except (TypeError, ValueError):
            try:
                v = int(float(s))
            except (TypeError, ValueError, OverflowError):
                return s or None
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        try:
            f = float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        return _format_bytes(f)
    return _format_bytes(n)


@functools.cache
def _cpuinfo():
    out = dict(_proc_cpuinfo())
    if out.get("brand_raw"):
        out["arch_string_raw"] = platform.machine()
    return out


@functools.cache
def _proc_cpuinfo():
    out = {}
    processor_count = 0
    try:
        with open(_PROC_CPUINFO, encoding="utf-8") as fh:
            for line in fh:
                key, sep, value = line.partition(":")
                if not sep:
                    continue
                k = key.strip().lower()
                if k == "processor":
                    processor_count += 1
                    continue
                entry = _PROC_CPUINFO_KEYS.get(k)
                if entry is None or entry[0] in out:
                    continue
                name, cast = entry
                try:
                    out[name] = cast(value.strip())
                except ValueError:
                    continue
    except OSError:  # pragma: no cover
        return {}
    if processor_count > 0:
        out["count"] = processor_count
    return out


@functools.cache
def _online_cpus():
    txt = _read_text("/sys/devices/system/cpu/online")
    cpus = _parse_cpu_list(txt) if txt else []
    if cpus:
        return cpus
    try:
        found = []
        for path in glob.glob("/sys/devices/system/cpu/cpu[0-9]*"):
            try:
                found.append(int(os.path.basename(path)[3:]))
            except ValueError:
                continue
        if found:
            return sorted(found)
    except Exception:  # pragma: no cover
        pass
    proc = None
    try:
        proc = _proc_cpuinfo()
        n = int(proc.get("count") or 0)
        if n > 0:
            return list(range(n))
    except Exception:  # pragma: no cover
        pass
    if not proc and not os.path.exists(_PROC_CPUINFO):
        try:
            n = int(os.cpu_count() or 0)
            if n > 0:
                return list(range(n))
        except Exception:  # pragma: no cover
            pass
        try:
            cpus = sorted(os.sched_getaffinity(0))
            if cpus:
                return cpus
        except Exception:  # pragma: no cover
            pass
    return [0]


@functools.cache
def _cpu_core_id(cpu):
    txt = _read_text(f"/sys/devices/system/cpu/cpu{cpu}/topology/core_id")
    if txt:
        try:
            return int(txt.split()[0], 0)
        except (TypeError, ValueError):
            pass
    txt = _read_text(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list")
    if txt:
        try:
            siblings = _parse_cpu_list(txt)
            if siblings:
                return int(siblings[0])
        except (TypeError, ValueError):
            pass
    return int(cpu)


@functools.cache
def _cpu_numa_node(cpu):
    try:
        for node in sorted(glob.glob("/sys/devices/system/node/node[0-9]*")):
            try:
                nid = int(os.path.basename(node)[4:])
            except ValueError:
                continue
            txt = _read_text(os.path.join(node, "cpulist"))
            if txt and cpu in _parse_cpu_list(txt):
                return nid
            txt = _read_text(os.path.join(node, "cpumap"))
            if txt and cpu in _parse_cpu_bitmap(txt):
                return nid
            if os.path.exists(os.path.join(node, f"cpu{cpu}")):
                return nid
    except Exception:  # pragma: no cover
        pass
    return 0


@functools.cache
def _sysfs_cache_sizes(cpu):
    out = {}
    try:
        indices = sorted(
            glob.glob(f"/sys/devices/system/cpu/cpu{cpu}/cache/index[0-9]*")
        )
    except Exception:
        indices = []
    for idx in indices:
        level = _read_text(os.path.join(idx, "level"))
        typ = _read_text(os.path.join(idx, "type"))
        size = _read_text(os.path.join(idx, "size"))
        if not level or not size:
            continue
        try:
            lv = int(str(level).strip().split()[0], 0)
        except (TypeError, ValueError):
            continue
        t = str(typ or "Unified").strip().lower()
        if lv == 1 and t.startswith("data"):
            out["L1d"] = _format_size(size)
        elif lv == 1 and t.startswith("instruction"):
            out["L1i"] = _format_size(size)
        elif lv == 2:
            out["L2"] = _format_size(size)
        elif lv == 3:
            out["L3"] = _format_size(size)
    return out


def _fallback_cache_sizes():
    out = {}
    sources = []
    try:
        sources.append(_cpuinfo() or {})
    except Exception:  # pragma: no cover
        pass
    for info in sources:
        if not isinstance(info, dict):
            continue
        for name, keys in _CACHE_SIZE_INFO_KEYS:
            if name in out:
                continue  # pragma: no cover
            for key in keys:
                if key not in info:
                    continue
                size = _format_size(info.get(key))
                if size is not None:
                    out[name] = size
                    break
    return out
