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
import functools
import glob
import math
import mmap
import os
import platform
import re
import socket
import struct
import sys
import threading
import time

import cpuinfo as _cpuinfo_pkg
import pandas as pd
from elftools.elf.elffile import ELFFile
from elftools.elf.relocation import RelocationSection

from .arch import arch as get_arch
from .core import (
    _parse_cpu_bitmap,
    _parse_cpu_list,
    _read_text,
    _to_int_or,
    demangle,
    one_line,
)
from .exec import is_shared_library, resolve_exec

__all__ = [
    "ElfProject",
    "asm_labels",
    "cpuinfo",
    "elf_project",
    "format_hz",
    "functions",
    "hex_addresses",
    "hostname",
    "is_asm_source",
    "metadata",
    "perf_labels",
    "targets",
    "tsc_freq",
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
_METADATA_COLUMNS = ("kind", "begin", "end", "size", "name")
_FUNCTIONS_MEMO = {}
_FUNCTIONS_MEMO_MAX = 8
_FUNCTIONS_LOCK = threading.RLock()
_METADATA_ADDRESS_COLUMNS = ("begin", "end")
_ASM_SUFFIXES = (".s", ".asm")
_SYNTHETIC_PREFIX = "Unresolvable"
_FUNCTION_TYPES = ("STT_FUNC", "STT_GNU_IFUNC", "STT_LOOS")
_ASM_LABEL = re.compile(r"^([.\w$@]+):", re.M)
_SIZE_RE = re.compile(r"([\d.]+)\s*([KMGT]?i?(?:[Bb])?)", re.IGNORECASE)
_ANGR_MAIN_BASE = 0x400000
_CLONE_SUFFIXES = frozenset(
    ("constprop", "isra", "part", "clone", "cold", "hot", "unlikely", "startup")
)
_OS_STABLE_FREQ_FILES = (
    "scaling_max_freq",
    "cpuinfo_max_freq",
    "base_frequency",
)
_OS_CUR_FREQ_FILES = (
    "scaling_cur_freq",
    "cpuinfo_cur_freq",
)


class ElfProject:  # pylint: disable=too-few-public-methods
    def __init__(self, path):
        self.loader = _Loader(_MainObject(path))


def elf_project(exec_path):
    try:
        get_arch(platform.machine())
    except ValueError as ex:
        raise ValueError(f"no elf fallback for {platform.machine()!r}") from ex
    return ElfProject(resolve_exec(exec_path))


def perf_labels(project, label=".perf.label"):
    sections_map = project.loader.main_object.sections_map
    entries = []
    if label in sections_map:
        region = sections_map[label]
        obj = project.loader.main_object
        pic = bool(getattr(obj, "pic", False))
        base = int(obj.mapped_base or 0) if pic else 0
        with open(obj.binary, "rb") as fh:
            fh.seek(region.offset)
            blob = fh.read(region.filesize)
        addends = {}
        vaddr_base = None
        try:
            found = _label_section_range(obj.binary, label)
        except Exception:
            found = None
        if found is not None:
            try:
                vaddr_base, _, vsize = found
                addends = _rela_addends(obj.binary, vaddr_base, vaddr_base + vsize)
            except Exception:
                addends = {}
        i, size = 0, len(blob)
        while i < size:
            if i + 8 > size:
                raise ValueError("truncated label address in .perf.label section")
            addr = struct.unpack_from("<Q", blob, i)[0]
            if vaddr_base is not None:
                try:
                    rel = addends.get(vaddr_base + i)
                except Exception:
                    rel = None
                if rel is not None:
                    addr = rel
            i += struct.calcsize("<Q")
            try:
                end = blob.index(b"\0", i)
            except ValueError as e:
                raise ValueError(
                    "missing null terminator in .perf.label section"
                ) from e
            name = blob[i:end].decode("ascii", "replace")
            i = end + 1
            entries.append((name, base + addr))
    entries.sort(key=lambda entry: entry[1])
    return entries


def functions(project, fast=None):
    symtab = list(_symtab_functions(project))
    try:
        binary = project.loader.main_object.binary
    except Exception:
        binary = None
    try:
        fsize = os.path.getsize(binary)
    except Exception:
        fsize = 0
    try:
        shared = bool(binary) and is_shared_library(binary)
    except Exception:
        shared = False
    use_fast = bool(fast) or (
        fast is None and (shared or fsize > 1024 * 1024 or len(symtab) > 2000)
    )
    if use_fast and symtab:
        return _symtab_only_functions(project, symtab)
    key = None
    if fast is None:
        try:
            binary = project.loader.main_object.binary
            st = os.stat(binary)
            key = (binary, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        except Exception:
            key = None
    if key is not None:
        found, prototypes = _functions_cached(key, symtab)
        return dict(found), dict(prototypes)
    cfg = project.analyses.CFGFast()
    return _analyze_functions(symtab, cfg)


def targets(project, name, funcs=None):
    if ".." in name:
        begin, _, end = name.partition("..")
        begin, end = begin.strip(), end.strip()
        start = _parse_region_addr(begin)
        stop = _parse_region_addr(end)
        label_addrs = {}
        if start is None or stop is None:
            label_addrs = {}
            for _label_name, _label_addr in _safe_labels(project):
                label_addrs.setdefault(_label_name, []).append(_label_addr)
            start = _region_endpoint(begin, label_addrs, {}, True)
            stop = _region_endpoint(end, label_addrs, {}, False)
        if start is None or stop is None:
            if funcs is None:
                try:
                    funcs = functions(project)[0]
                except Exception:
                    funcs = {}
            start = _region_endpoint(begin, label_addrs, funcs, True)
            stop = _region_endpoint(end, label_addrs, funcs, False)
        if start is not None and stop is not None:
            yield _span(project, name, start, stop)
            return
    if funcs is None:
        try:
            funcs, _ = functions(project)
        except Exception:
            funcs = {}
    entries = funcs or {}
    if name in entries:
        start, end = entries[name]
        yield (demangle(name), start, end)
        return
    short = str(name).split("(", maxsplit=1)[0].strip()
    if short:
        if short in entries and short != name:
            start, end = entries[short]
            yield (demangle(short), start, end)
            return
        cands = [
            (label, se)
            for label, se in entries.items()
            if str(label).split("(", maxsplit=1)[0].strip() == short
        ]
        uniq = {tuple(se) for _, se in cands}
        if len(uniq) == 1:
            start, end = tuple(uniq)[0]
            yield (demangle(cands[0][0]), start, end)
            return
        if len(uniq) > 1:
            uncloned = _prefer_uncloned(cands)
            if len(uncloned) < len(cands):
                uniq = {tuple(se) for _, se in uncloned}
                if len(uniq) == 1:
                    start, end = tuple(uniq)[0]
                    yield (demangle(uncloned[0][0]), start, end)
                    return
        if not cands and "::" not in short:
            cands = [
                (label, se)
                for label, se in entries.items()
                if str(label).split("(", maxsplit=1)[0].strip().endswith(f"::{short}")
            ]
            uniq = {tuple(se) for _, se in cands}
            if len(uniq) == 1:
                start, end = tuple(uniq)[0]
                yield (demangle(cands[0][0]), start, end)
                return
            if len(uniq) > 1:
                uncloned = _prefer_uncloned(cands)
                if len(uncloned) < len(cands):
                    uniq = {tuple(se) for _, se in uncloned}
                    if len(uniq) == 1:
                        start, end = tuple(uniq)[0]
                        yield (demangle(uncloned[0][0]), start, end)
                        return
        try:
            addr = int(short, 0)
        except (TypeError, ValueError):
            addr = None
        if addr is not None:
            for label, (start, end) in entries.items():
                try:
                    if int(start) <= addr < int(end):
                        yield (demangle(label), start, end)
                        return
                except (TypeError, ValueError):
                    continue
            yield (short, addr, addr + 1)
    return


def metadata(file):
    project = _project(file)
    lbls = perf_labels(project)
    funcs, _ = functions(project)

    for base, start, stop in _inverted_pairs(lbls):
        print(
            f"warning: '{base}_end' (0x{stop:x}) precedes '{base}_begin' "
            f"(0x{start:x}); the compiler moved the labels, so "
            f"'{base}_begin..{base}_end' measures the span between them",
            file=sys.stderr,
        )

    for name, addrs in _cloned_labels(lbls):
        places = ", ".join(f"0x{a:x}" for a in addrs)
        print(
            f"warning: '{name}' is marked {len(addrs)} times ({places}); the "
            f"compiler cloned the block, so a region ending at '{name}' spans "
            f"to its last copy",
            file=sys.stderr,
        )

    records = [
        {
            "kind": "label",
            "begin": addr,
            "end": addr,
            "size": pd.NA,
            "name": one_line(name),
        }
        for name, addr in lbls
    ]
    seen_funcs = set()
    for name, (start, end) in funcs.items():
        if (start, end) in seen_funcs:
            continue
        seen_funcs.add((start, end))
        records.append(
            {
                "kind": "func",
                "begin": start,
                "end": end,
                "size": end - start,
                "name": one_line(demangle(name)),
            }
        )
    df = pd.DataFrame(records, columns=list(_METADATA_COLUMNS))
    df["size"] = df["size"].astype("Int64")
    return df


def hex_addresses(df, columns=_METADATA_ADDRESS_COLUMNS):
    out = df.copy()
    for col in columns:
        if col not in out.columns:
            continue
        try:
            vals = pd.to_numeric(out[col], errors="coerce")
            out[col] = [
                f"0x{int(v):x}" if not pd.isna(v) else "" for v in vals.tolist()
            ]
        except Exception:
            try:
                out[col] = out[col].map(
                    lambda v: f"0x{int(v):x}",
                )
            except Exception:
                pass
    return out


def is_asm_source(path):
    return str(path).lower().endswith(_ASM_SUFFIXES)


def asm_labels(file):
    text = _asm_read(file)
    found = [(m.group(1), m.start(), m.end()) for m in _ASM_LABEL.finditer(text)]
    out = []
    for index, (name, _start, position) in enumerate(found):
        stop = found[index + 1][1] if index + 1 < len(found) else len(text)
        out.append((name, position, stop - position))
    return out


def cpuinfo(event=None):
    cols = list(_CPUINFO_FIELDS)
    frame = _CpuInfoFrame(_cpuinfo_rows()).reindex(columns=cols)
    if event is None:
        return frame
    from .data import expand_names
    from .util import split_spec

    spec = expand_names(frame, split_spec(event))
    unknown = [c for c in spec if c not in frame.columns]
    if unknown:
        raise ValueError(
            f"unknown columns: {', '.join(unknown)}; "
            f"available: {', '.join(str(c) for c in frame.columns)}"
        )
    return frame[spec] if spec else frame


@functools.lru_cache(maxsize=1)
def hostname():
    try:
        return socket.gethostname()
    except Exception:
        return None


@functools.lru_cache(maxsize=4096)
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


def _is_clone(label):
    text = str(label)
    if text.endswith("]"):
        _, sep, _ = text.rpartition("[clone ")
        if sep:
            return True
    head, dot, tail = text.rpartition(".")
    if not dot:
        return False
    if tail.isdigit():
        _, dot, tail = head.rpartition(".")
    return bool(dot) and tail in _CLONE_SUFFIXES


def _prefer_uncloned(cands):
    base = [(label, se) for label, se in cands if not _is_clone(label)]
    return base if base else cands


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


def _rela_addends(binary, lo, hi):
    out = {}
    try:
        fh = open(binary, "rb")
    except Exception:
        return out
    with fh:
        try:
            elf = ELFFile(fh)
            sections = list(elf.iter_sections())
        except Exception:
            return out
        for section in sections:
            try:
                name = section.name
            except Exception:
                continue
            if name not in (".rela.dyn", ".rela.plt"):
                continue
            if not isinstance(section, RelocationSection) or not section.is_RELA():
                continue
            try:
                relocs = list(section.iter_relocations())
            except Exception:
                continue
            for rel in relocs:
                try:
                    rtype = int(rel["r_info_type"])
                except (TypeError, ValueError):
                    continue
                if rtype == 8:
                    pass
                elif rtype == 1:
                    try:
                        if int(rel["r_info_sym"]) != 0:
                            continue
                    except (TypeError, ValueError):
                        continue
                else:
                    continue
                try:
                    off = int(rel["r_offset"])
                except (TypeError, ValueError):
                    continue
                if not lo <= off < hi:
                    continue
                try:
                    out[off] = int(rel["r_addend"])
                except (TypeError, ValueError):
                    continue
    return out


def _label_section_range(binary, label):
    try:
        with open(binary, "rb") as fh:
            elf = ELFFile(fh)
            section = elf.get_section_by_name(label)
            if section is None:
                return None
            return (
                int(section.header["sh_addr"]),
                int(section.header["sh_offset"]),
                int(section.header["sh_size"]),
            )
    except Exception:
        return None


class _Section:  # pylint: disable=too-few-public-methods
    __slots__ = ("offset", "filesize")

    def __init__(self, offset, filesize):
        self.offset = offset
        self.filesize = filesize


class _MainObject:  # pylint: disable=too-few-public-methods
    def __init__(self, path):
        with open(path, "rb") as fh:
            elf = ELFFile(fh)
            self.binary = path
            self.pic = elf.header["e_type"] == "ET_DYN"
            self.mapped_base = _ANGR_MAIN_BASE if self.pic else 0
            self.sections_map = {
                sec.name: _Section(int(sec["sh_offset"]), int(sec["sh_size"]))
                for sec in elf.iter_sections()
            }


class _Loader:  # pylint: disable=too-few-public-methods
    def __init__(self, main_object):
        self.main_object = main_object


def _asm_read(path):
    src = str(path)
    if not os.path.isfile(src):
        raise ValueError(f"file {src!r} does not exist")
    try:
        with open(src, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError as ex:
        raise ValueError(f"file {src!r} cannot be read: {ex}") from ex


def _demangled_names(raw):
    return {raw, demangle(raw)} if "_Z" in str(raw) else {raw}


def _functions_cached(key, symtab):
    import angr

    with _FUNCTIONS_LOCK:
        hit = _FUNCTIONS_MEMO.get(key)
        if hit is not None:
            found, prototypes = hit
            return dict(found), dict(prototypes)
    project = angr.Project(key[0], auto_load_libs=False, load_debug_info=False)
    cfg = project.analyses.CFGFast()
    found = _analyze_functions(tuple(symtab), cfg)
    with _FUNCTIONS_LOCK:
        hit = _FUNCTIONS_MEMO.get(key)
        if hit is not None:
            found_hit, prototypes_hit = hit
            return dict(found_hit), dict(prototypes_hit)
        if len(_FUNCTIONS_MEMO) >= _FUNCTIONS_MEMO_MAX:
            _FUNCTIONS_MEMO.clear()
        _FUNCTIONS_MEMO[key] = found
        found_mem, prototypes_mem = found
        return dict(found_mem), dict(prototypes_mem)


def _analyze_functions(symtab, cfg):
    by_range = {}
    for addr, size, sym_name in symtab:
        by_range.setdefault((addr, addr + size), []).append(sym_name)
    name_to_func = {}
    for func in cfg.kb.functions.values():
        name = func.name
        if not name or name.startswith(_SYNTHETIC_PREFIX):
            continue
        try:
            end = max(b.addr + b.size for b in func.blocks)
        except Exception:
            continue
        by_range.setdefault((func.addr, end), []).append(name)
        name_to_func.setdefault(name, func)
    found = {}
    prototypes = {}
    for (start, end), raws in by_range.items():
        for raw in raws:
            names = _demangled_names(raw)
            for n in names:
                found[n] = (start, end)
            f = name_to_func.get(raw)
            if f is not None and getattr(f, "prototype", None):
                for n in names:
                    prototypes[n] = f.prototype
    return found, prototypes


def _safe_labels(project):
    try:
        return list(perf_labels(project))
    except Exception:
        return []


def _span(project, name, start, stop):
    try:
        base = int(project.loader.main_object.mapped_base or 0)
    except Exception:
        base = 0

    def _rebase(addr):
        return addr + base if base and addr < base else addr

    begin, end = sorted((_rebase(start), _rebase(stop)))
    return (name, begin, end)


def _inverted_pairs(entries):
    addrs = dict(entries)
    out = []
    for name, addr in entries:
        if not name.endswith("_begin"):
            continue
        base = name[: -len("_begin")]
        other = f"{base}_end"
        if other in addrs and addrs[other] < addr:
            out.append((base, addr, addrs[other]))
    return out


def _cloned_labels(entries):
    seen = {}
    for name, addr in entries:
        seen.setdefault(name, []).append(addr)
    return [(name, addrs) for name, addrs in seen.items() if len(addrs) > 1]


def _project(exec_path):
    import angr

    return angr.Project(
        resolve_exec(exec_path), auto_load_libs=False, load_debug_info=False
    )


def _cpuinfo_cache_key():
    try:
        return (tuple(_online_cpus()),)
    except Exception:
        return None


def _cpuinfo_rows():
    key = _cpuinfo_cache_key()
    if key is not None:
        return _cpuinfo_rows_cached(key)
    return _compute_cpuinfo_rows()


@functools.lru_cache(maxsize=8)
def _cpuinfo_rows_cached(_key):
    return _compute_cpuinfo_rows()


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
    except Exception:
        return None


def _resolve_cpu(cpu):
    try:
        if cpu is not None:
            return int(cpu)
        return int((_online_cpus() or [0])[0])
    except Exception:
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
    except Exception:
        return None
    for name in _OS_STABLE_FREQ_FILES:
        try:
            khz = _read_khz(cpu, name)
        except Exception:
            continue
        if khz:
            return khz * 1000
    return None


def _proc_cpu_mhz(cpu):
    try:
        wanted = int(cpu)
    except Exception:
        wanted = None
    try:
        with open(_PROC_CPUINFO, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return None
    blocks = []
    current_proc = None
    current_mhz = None
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        k = key.strip().lower()
        if k == "processor":
            if current_proc is not None or current_mhz is not None:
                blocks.append((current_proc, current_mhz))
            try:
                current_proc = int(value.strip(), 0)
            except (TypeError, ValueError):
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
        return None
    for proc, mhz in blocks:
        if proc == wanted and mhz:
            return int(mhz * 1_000_000)
    return None


def _os_cpu_cur_hz(cpu):
    try:
        cpu = int(cpu)
    except Exception:
        return None
    for name in _OS_CUR_FREQ_FILES:
        try:
            khz = _read_khz(cpu, name)
        except Exception:
            continue
        if khz:
            return khz * 1000
    try:
        hz = _proc_cpu_mhz(cpu)
    except Exception:
        hz = None
    return hz if hz and hz > 0 else None


@functools.lru_cache(maxsize=1)
def _tsc_hz():
    for probe in (
        lambda: get_arch().cpuid_tsc_hz(),
        _tsc_calibrate,
    ):
        try:
            hz = probe()
        except Exception:
            hz = None
        if hz and hz > 0:
            return int(hz)
    return None


def tsc_freq():
    return _tsc_hz()


@functools.lru_cache(maxsize=512)
def _cpu_freq(cpu=None):
    resolved = _resolve_cpu(cpu)
    for probe in (
        lambda: _os_cpu_max_hz(resolved),
        _tsc_hz,
        lambda: _os_cpu_cur_hz(resolved),
    ):
        try:
            hz = probe()
        except Exception:
            hz = None
        if hz and hz > 0:
            return int(hz)
    return None


@functools.lru_cache(maxsize=4096)
def _format_bytes(n):
    try:
        f = float(n)
    except (TypeError, ValueError, OverflowError):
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
    return f"{f:g}b"


@functools.lru_cache(maxsize=4096)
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
                except (TypeError, ValueError):
                    num_s = num
                return num_s or None
            first = unit[0]
            if first == "b":
                try:
                    f = float(num)
                    num_s = f"{f:g}"
                except (TypeError, ValueError):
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


@functools.lru_cache(maxsize=1)
def _cpuinfo():
    out = dict(_proc_cpuinfo())
    if out.get("brand_raw"):
        out["arch_string_raw"] = platform.machine()
        return out
    try:
        return dict(_cpuinfo_pkg.get_cpu_info() or {})
    except Exception:
        return {}


@functools.lru_cache(maxsize=1)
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
    except OSError:
        return {}
    if processor_count > 0:
        out["count"] = processor_count
    return out


@functools.lru_cache(maxsize=1)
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
    except Exception:
        pass
    proc = None
    try:
        proc = _proc_cpuinfo()
        n = int(proc.get("count") or 0)
        if n > 0:
            return list(range(n))
    except Exception:
        pass
    if not proc and not os.path.exists(_PROC_CPUINFO):
        try:
            n = int(os.cpu_count() or 0)
            if n > 0:
                return list(range(n))
        except Exception:
            pass
        try:
            cpus = sorted(os.sched_getaffinity(0))
            if cpus:
                return cpus
        except Exception:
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
    except Exception:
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


_CACHE_SIZE_INFO_KEYS = (
    ("L1d", ("l1d_cache_size", "l1_data_cache_size", "l1d_cache")),
    ("L1i", ("l1i_cache_size", "l1_instruction_cache_size", "l1i_cache")),
    ("L2", ("l2_cache_size", "l2_cache")),
    ("L3", ("l3_cache_size", "l3_cache")),
)


def _fallback_cache_sizes():
    out = {}
    sources = []
    try:
        sources.append(_cpuinfo() or {})
    except Exception:
        pass
    try:
        sources.append(dict(_cpuinfo_pkg.get_cpu_info() or {}))
    except Exception:
        pass
    for info in sources:
        if not isinstance(info, dict):
            continue
        for name, keys in _CACHE_SIZE_INFO_KEYS:
            if name in out:
                continue
            for key in keys:
                if key not in info:
                    continue
                size = _format_size(info.get(key))
                if size is not None:
                    out[name] = size
                    break
    return out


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


def _symtab_entries(path):
    with open(path, "rb") as fh:
        elf = ELFFile(fh)
        for sec_name in (".symtab", ".dynsym"):
            sec = elf.get_section_by_name(sec_name)
            if sec is None:
                continue
            for sym in sec.iter_symbols():
                try:
                    typ = sym.entry["st_info"]["type"]
                    shndx = sym.entry["st_shndx"]
                    size = int(sym.entry["st_size"] or 0)
                    value = int(sym.entry["st_value"])
                except Exception:
                    continue
                if not _is_function_type(typ):
                    continue
                if shndx in ("SHN_UNDEF", 0, "SHN_ABS", "SHN_COMMON"):
                    continue
                if not sym.name:
                    continue
                yield value, size, sym.name


def _symtab_functions(project):
    try:
        main_obj = project.loader.main_object
        base = int(main_obj.mapped_base or 0) if getattr(main_obj, "pic", False) else 0
        seen = set()
        for value, size, name in _symtab_entries(main_obj.binary):
            if size <= 0:
                continue
            item = (base + value, size, name)
            if item in seen:
                continue
            seen.add(item)
            yield item
    except Exception:
        pass


def _is_function_type(typ):
    return str(typ) in _FUNCTION_TYPES


def _symtab_only_functions(project, symtab=None):
    by_range = {}
    entries = _symtab_functions(project) if symtab is None else symtab
    for addr, size, sym_name in entries:
        by_range.setdefault((addr, addr + size), []).append(sym_name)
    found = {}
    for (start, end), raws in by_range.items():
        for raw in raws:
            for n in _demangled_names(raw):
                found[n] = (start, end)
    return found, {}


@functools.lru_cache(maxsize=4096)
def _parse_region_addr(expr):
    return _to_int_or(str(expr).strip() if expr is not None else expr, None)


def _region_offset(expr):
    text = str(expr).strip()
    name, sign, value = text.rpartition("+")
    if not sign:
        name, sign, value = text.rpartition("-")
    if not sign:
        return None
    try:
        offset = int(value.strip(), 0)
    except ValueError:
        return None
    return name.strip(), offset if sign == "+" else -offset


def _label_addr(value, is_begin):
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        return value[0] if is_begin else value[-1]
    return value


def _region_endpoint(expr, label_addrs, entries, is_begin, _offset=False):
    base = str(expr).strip()
    if not base:
        return None
    addr = _parse_region_addr(base)
    if addr is not None:
        return addr
    if base in label_addrs:
        return _label_addr(label_addrs[base], is_begin)
    if base in entries:
        return entries[base][0 if is_begin or _offset else 1]
    short = base.split("(", maxsplit=1)[0].strip()
    if short and short != base:
        if short in label_addrs:
            return _label_addr(label_addrs[short], is_begin)
        if short in entries:
            return entries[short][0 if is_begin or _offset else 1]
        cands = {
            tuple(se)
            for label, se in entries.items()
            if str(label).split("(", maxsplit=1)[0].strip() == short
        }
        if len(cands) == 1:
            return next(iter(cands))[0 if is_begin or _offset else 1]
    offset = _region_offset(base)
    if offset is not None:
        name, delta = offset
        start = _region_endpoint(name, label_addrs, entries, is_begin, _offset=True)
        if start is not None:
            return start + delta
    return None


def _pic_base(exec_path):
    try:
        obj = elf_project(exec_path).loader.main_object
    except Exception:
        return False, 0
    pic = bool(getattr(obj, "pic", False))
    return pic, int(obj.mapped_base or 0) if pic else 0


def _unresolved(project, file, target, ambiguous=False):
    reason = "ambiguous symbol or region" if ambiguous else "cannot resolve"
    print(f"{reason} {target!r} in {file!r}; available symbols:", file=sys.stderr)
    table = _available_table(project)
    if table:
        print(table, file=sys.stderr)
    return ValueError(f"{reason} {target!r} in {file!r}")


def _available_table(project):
    try:
        df = metadata(project.loader.main_object.binary)
    except Exception:
        return ""
    if df.empty:
        return "(no symbols found)"
    try:
        from .data import format_frame

        return format_frame(hex_addresses(df))
    except Exception:  # pragma: no cover
        return hex_addresses(df).to_string(index=False)
