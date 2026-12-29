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

import atexit
import contextlib
import ctypes
import ctypes.util
import functools
import io
import mmap
import os
import platform
import random
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import threading

import pandas as pd
from elftools.elf.elffile import ELFFile
from elftools.elf.relocation import RelocationSection

from perf import cfg as _cfg
from perf.arch import arch as get_arch

from .pmc import (
    _MAP_FIXED_NOREPLACE,
    _OUTPUT_LOCK,
    _CacheEntryArg,
    _to_int_or,
    demangle,
    one_line,
    serialized,
)

__all__ = [
    "Elf",
    "ElfProject",
    "align_down",
    "align_up",
    "call_native",
    "elf_project",
    "exit_hooks",
    "functions",
    "hex_addresses",
    "host_symbol",
    "host_symbol_offset",
    "image_end",
    "initializers",
    "is_archive",
    "is_pie",
    "is_relocatable",
    "is_shared_library",
    "link_object",
    "load_shared_libraries",
    "metadata",
    "needs_link",
    "perf_labels",
    "perf_map_path",
    "region",
    "resolve_exec",
    "retire_exit_hooks",
    "shared_libraries",
    "targets",
    "write_perf_map",
]

_UNSET = object()
_ARCH = get_arch()
_AT_NULL = 0
_AT_PHDR = 3
_AT_PHENT = 4
_AT_PHNUM = 5
_AT_PAGESZ = 6
_AT_ENTRY = 9
_ARGV_GAP = 0x10000
_MIN_STACK_SIZE = 0x100
_MAP_FIXED = 0x10
_PERF_MAP = "/tmp/perf-{pid}.map"
_OBJ_LINK_DEPS = []
_SHARED_LIBS = {}
_EXIT_HOOKS = {}
_REGISTERED_EXITS = []
_EXEC_LOCK = threading.RLock()
_METADATA_COLUMNS = ("kind", "begin", "end", "size", "name")
_FUNCTIONS_LOCK = threading.RLock()
_METADATA_ADDRESS_COLUMNS = ("begin", "end")
_SYNTHETIC_PREFIX = "Unresolvable"
_FUNCTION_TYPES = ("STT_FUNC", "STT_GNU_IFUNC", "STT_LOOS")
_ANGR_MAIN_BASE = 0x400000
_CLONE_SUFFIXES = frozenset(
    ("constprop", "isra", "part", "clone", "cold", "hot", "unlikely", "startup")
)

_exec_locked = serialized(_EXEC_LOCK)


class Elf:
    libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    mmap = libc.mmap
    mmap.restype = ctypes.c_void_p
    mmap.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_long,
    ]
    munmap = libc.munmap
    munmap.restype = ctypes.c_int
    munmap.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]

    def __init__(self, loader):
        self.loader = loader
        obj = getattr(loader, "main_object", None)
        self.arch = get_arch(getattr(getattr(obj, "arch", None), "name", None))
        self.runtime_base = 0
        self.mapped_regions = []
        self.applied_relocs = []
        self.moved_functions = {}
        self.layout_names = {}
        self.relocated_units = {}
        self.ifuncs = {}
        self.initializers_done = False
        self.ran_initializers = []
        self.stack_base = 0
        self.stack_top = 0
        self.is_pie = False
        self.start = 0
        self._ifunc_names = None

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        try:
            self.close()
        except Exception:
            pass
        return False

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def close(self):
        regions = list(getattr(self, "mapped_regions", None) or [])
        try:
            self.mapped_regions = []
        except Exception:
            pass
        for addr, size in regions:
            try:
                if isinstance(addr, ctypes.c_void_p):
                    a = addr.value
                else:
                    try:
                        a = int(addr)
                    except (TypeError, ValueError):
                        a = getattr(addr, "value", 0)
                if isinstance(size, ctypes.c_size_t):
                    s = size.value
                else:
                    try:
                        s = int(size)
                    except (TypeError, ValueError):
                        s = getattr(size, "value", 0)
                if a and s:
                    try:
                        Elf.munmap(ctypes.c_void_p(a), ctypes.c_size_t(s))
                    except Exception:
                        pass
            except Exception:
                pass
        try:
            self.runtime_base = 0
        except Exception:
            pass
        try:
            self.stack_base = 0
        except Exception:
            pass
        try:
            self.stack_top = 0
        except Exception:
            pass
        try:
            self.moved_functions = {}
        except Exception:
            pass
        try:
            self.layout_names = {}
        except Exception:
            pass
        try:
            self.relocated_units = {}
        except Exception:
            pass

    def map_elf(self):
        self._disable_aslr()
        obj = self.loader.main_object

        with open(obj.binary, "rb") as f:
            data = f.read()

        stream = io.BytesIO(data)
        elf_hdr = ELFFile(stream).header
        pie = elf_hdr["e_type"] == "ET_DYN"

        min_addr = float("inf")
        max_addr = 0
        for seg in obj.segments:
            is_loadable = True
            try:
                if hasattr(seg, "type"):
                    is_loadable = seg.type == "PT_LOAD"
                elif hasattr(seg, "header"):
                    is_loadable = seg.header.p_type == "PT_LOAD"
            except Exception:
                pass

            if not is_loadable:
                continue

            vaddr = seg.vaddr
            memsz = seg.memsize
            min_addr = min(min_addr, vaddr)
            max_addr = max(max_addr, vaddr + memsz)

        if min_addr == float("inf"):
            raise ValueError("No PT_LOAD segments found")

        start = align_down(min_addr)
        end = align_up(max_addr)
        total_size = end - start
        if total_size <= 0:
            raise ValueError("No PT_LOAD segments found")

        map_size = total_size
        if pie:
            base = obj.mapped_base
            if not base:
                raise ValueError("mapped_base must be non-zero for a PIE binary")
            map_start = base + start
        else:
            map_start = start
            taken = _live_overlap(map_start, map_size)
            if taken is not None:
                lo, hi = taken
                asked = getattr(self, "requested", None)
                where = (
                    f"{obj.binary!r} (resolved from {str(asked)!r})"
                    if asked and str(asked) != str(obj.binary)
                    else f"{obj.binary!r}"
                )
                raise ValueError(
                    f"cannot map {where} at 0x{map_start:x}-"
                    f"0x{map_start + map_size:x}: this process is already "
                    f"using 0x{lo:x}-0x{hi:x}. A non-PIE executable can only be "
                    "mapped at the address it is linked at, so benchmark a "
                    "position-independent build of it (gcc -fPIE -pie, or "
                    "clang -fPIE -pie), or a function of a program that is "
                    "built that way. Distro compilers are shipped non-PIE, so "
                    "this is expected for /usr/bin/gcc and other system tools; "
                    "`perf benchmark FILE --list` still lists their targets, "
                    "and a compiler built "
                    "with -fPIE -pie can be benchmarked"
                )

        def _mmap_at(hint, at_hint):
            flags = mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS
            if at_hint:
                flags |= _MAP_FIXED_NOREPLACE
            return self.mmap(
                hint,
                map_size,
                mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
                flags,
                -1,
                0,
            )

        addr = None
        if pie:
            addr = _mmap_at(map_start, at_hint=True)
            if addr == ctypes.c_void_p(-1).value:
                addr = _mmap_at(0, at_hint=False)
        else:
            addr = self.mmap(
                map_start,
                map_size,
                mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
                mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS | _MAP_FIXED,
                -1,
                0,
            )
        if addr == ctypes.c_void_p(-1).value or addr is None:
            raise OSError(ctypes.get_errno(), "mmap failed")
        self.mapped_regions.append((addr, map_size))

        for seg in obj.segments:
            is_loadable = True
            try:
                if hasattr(seg, "type"):
                    is_loadable = seg.type == "PT_LOAD"
                elif hasattr(seg, "header"):
                    is_loadable = seg.header.p_type == "PT_LOAD"
            except Exception:
                pass

            if not is_loadable:
                continue

            dest = addr + seg.vaddr - start

            if seg.filesize > 0:
                file_offset = getattr(seg, "offset", getattr(seg, "header", None))
                if isinstance(file_offset, int) and not isinstance(file_offset, bool):
                    file_off = file_offset
                elif file_offset is None or not hasattr(file_offset, "p_offset"):
                    file_off = seg.vaddr - min_addr
                else:
                    file_off = (
                        file_offset.p_offset if hasattr(file_offset, "p_offset") else 0
                    )

                copy_size = min(int(seg.filesize), int(seg.memsize))
                if copy_size > 0 and file_off >= 0:
                    chunk = data[file_off : file_off + copy_size]
                    ctypes.memmove(dest, chunk, len(chunk))

            if seg.memsize > seg.filesize:
                bss_start = dest + seg.filesize
                bss_size = seg.memsize - seg.filesize
                ctypes.memset(bss_start, 0, bss_size)

        self.runtime_base = addr
        self.is_pie = pie
        self.start = start

        self.load_dependencies(obj.binary)
        self.apply_relocations(obj.binary)
        self.resolve_ifuncs()

        return self

    def load_dependencies(self, binary_path):
        return load_shared_libraries(shared_libraries(binary_path))

    def initializers(self):
        try:
            return initializers(self.loader.main_object.binary)
        except (OSError, ValueError):
            return []

    def run_initializers(self, output=None):
        if self.initializers_done:
            return self.ran_initializers
        self.initializers_done = True
        try:
            binary = self.loader.main_object.binary
        except Exception:
            binary = None
        if binary and is_shared_library(binary):
            return []
        entries = self.initializers()
        if not entries:
            return []
        addresses = []
        for faddr in entries:
            try:
                addresses.append(self.runtime_addr(faddr))
            except ValueError:
                continue
        if not addresses:
            return []
        ok = True
        for addr in addresses:
            try:
                with _output_sink(output):
                    call_native(addr)
            except Exception as e:
                print(
                    f"Warning: initializer {addr:#x} failed: {e}",
                    file=sys.stderr,
                )
                ok = False
        if ok:
            self.ran_initializers = addresses
        return addresses if ok else []

    def apply_relocations(self, binary_path):
        with open(binary_path, "rb") as f:
            data = f.read()

        stream = io.BytesIO(data)
        elffile = ELFFile(stream)
        base = self.runtime_base
        pie = self.is_pie

        def resolve_symbol(sym):
            if sym is None:
                return 0
            val = sym.entry["st_value"]
            return base + val if pie else val

        self.applied_relocs = []
        for section in elffile.iter_sections():
            if not isinstance(section, RelocationSection):
                continue
            try:
                symtab = elffile.get_section(section["sh_link"])
            except Exception:
                continue
            if symtab is None:
                continue
            for reloc in section.iter_relocations():
                try:
                    sym = symtab.get_symbol(reloc["r_info_sym"])
                except Exception:
                    sym = None
                sym_value = resolve_symbol(sym) if sym else 0
                rel_addend = reloc["r_addend"] if reloc.is_RELA() else 0
                rel_place = base + reloc["r_offset"] if pie else reloc["r_offset"]
                rel_type = reloc["r_info_type"]

                try:
                    shndx = sym.entry["st_shndx"] if sym is not None else "SHN_UNDEF"
                except Exception:
                    shndx = "SHN_UNDEF"
                try:
                    sval = int(sym.entry["st_value"]) if sym is not None else None
                except Exception:
                    sval = None
                rec = {
                    "offset": int(reloc["r_offset"]),
                    "type": int(rel_type),
                    "sym": sym.name if sym is not None else None,
                    "value": sval,
                    "undef": shndx in ("SHN_UNDEF", 0),
                    "addend": int(rel_addend),
                }

                kind = _ARCH.relocation_kind(rel_type)
                if kind == "relative":
                    value = base + rel_addend if pie else rel_addend
                elif kind == "absolute":
                    if rec.get("undef"):
                        _ext = _resolve_external(sym.name if sym is not None else None)
                        if _ext:
                            value = _ext + rel_addend
                        else:
                            value = rel_addend
                    else:
                        value = sym_value + rel_addend
                elif kind == "copy":
                    self.applied_relocs.append(rec)
                    self._apply_copy(rel_place, sym)
                    continue
                elif kind == "irelative":
                    resolver = base + rel_addend if pie else rel_addend
                    value = self._resolve_ifunc_at(rel_addend, resolver)
                else:
                    self.applied_relocs.append(rec)
                    continue

                _ARCH.write_pointer_at(rel_place, value)
                self.applied_relocs.append(rec)

        for section in elffile.iter_sections():
            try:
                sh_type = section.header["sh_type"]
            except Exception:
                try:
                    sh_type = section["sh_type"]
                except Exception:
                    continue
            if sh_type != 19 and str(sh_type) != "SHT_RELR":
                continue
            try:
                relr_targets = _relr_relocations(section.data())
            except Exception:
                continue
            for target in relr_targets:
                try:
                    rel_place = base + int(target) if pie else int(target)
                    addend = _ARCH.read_pointer_at(rel_place)
                except Exception:
                    continue
                value = base + addend if pie else addend
                try:
                    _ARCH.write_pointer_at(rel_place, value)
                except Exception:
                    continue
                self.applied_relocs.append(
                    {
                        "offset": int(target),
                        "type": _ARCH.relative_relocation_type(),
                        "sym": None,
                        "value": int(target),
                        "undef": False,
                        "addend": int(addend),
                    }
                )

    def ifunc_names(self):
        cached = getattr(self, "_ifunc_names", None)
        if cached is None:
            cached = {}
            for name, value, _size in _ifunc_symbols(self.loader.main_object.binary):
                cached.setdefault(int(value), name)
            self._ifunc_names = cached
        return cached

    def get_symbol(self, name, value=None):
        resolved = (getattr(self, "ifuncs", {}) or {}).get(name)
        if resolved:
            return resolved
        if value is not None:
            st_value = int(value)
        else:
            values, _ = _symtab_values(self.loader.main_object.binary)
            raw = self.raw_symbol(name)
            st_value = values.get(raw) if raw else None
            if st_value is None:
                raise ValueError(f"Symbol {name} not found")

        for fs, (fe, nb) in (getattr(self, "moved_functions", {}) or {}).items():
            if fs <= st_value < fe:
                return nb + (st_value - fs)

        if self.is_pie:
            return self.runtime_base + st_value
        return st_value

    def raw_symbol(self, name):
        values, demangled = _symtab_values(self.loader.main_object.binary)
        if name in values:
            return name
        if name in demangled:
            for raw in values:
                if demangle(raw) == name:
                    return raw
            return None
        short = _short_symbol(name)
        if short:
            cands = [raw for raw in values if _short_symbol(demangle(raw)) == short]
            uniq = {values[raw] for raw in cands}
            if len(uniq) == 1 and cands:
                return cands[0]
        if short and "::" not in short:
            cands = [
                raw
                for raw in values
                if _short_symbol(demangle(raw)).endswith(f"::{short}")
            ]
            uniq = {values[raw] for raw in cands}
            if len(uniq) == 1 and cands:
                return cands[0]
        return None

    def setup_stack(self, size=_UNSET, align=_UNSET, seed=None):
        if size is _UNSET:
            size = _cfg.default_stack_size()
        if align is _UNSET:
            align = self.arch.native_align("stack")
        try:
            size = int(size, 0) if isinstance(size, str) else int(size)
        except (TypeError, ValueError) as e:
            raise ValueError(f"stack size must be an integer, got {size!r}") from e
        if size < _MIN_STACK_SIZE:
            raise ValueError(
                f"stack size must be >= {_MIN_STACK_SIZE} bytes, got {size!r}"
            )
        try:
            align = int(align, 0) if isinstance(align, str) else int(align)
        except (TypeError, ValueError) as e:
            raise ValueError(f"stack align must be an integer, got {align!r}") from e
        if align < 1 or (align & (align - 1)):
            raise ValueError(f"stack align must be a power of two >= 1, got {align!r}")
        stack = self.mmap(
            0,
            size,
            mmap.PROT_READ | mmap.PROT_WRITE,
            mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
            -1,
            0,
        )
        if stack == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_errno(), "Stack alloc failed")
        self.mapped_regions.append((stack, size))
        if seed is None:
            payload = os.urandom(size)
        else:
            payload = random.Random(int(seed)).randbytes(size)
        self.write_memory(stack, payload)
        self.stack_base = int(stack)
        self.stack_top = self.arch.process_stack_top(stack, size, align)
        return self.stack_top

    def auxv(self):
        try:
            with open(self.loader.main_object.binary, "rb") as f:
                header = ELFFile(f).header
            phnum = int(header["e_phnum"])
            phent = int(header["e_phentsize"])
        except Exception:
            return []
        out = []
        if phnum and phent:
            try:
                phdr = self.runtime_addr(self._offset_to_vaddr(int(header["e_phoff"])))
            except ValueError:
                return []
            out += [(_AT_PHDR, phdr), (_AT_PHENT, phent), (_AT_PHNUM, phnum)]
        out.append((_AT_PAGESZ, mmap.PAGESIZE))
        try:
            entry = self.runtime_addr(int(header["e_entry"]))
        except ValueError:
            entry = 0
        if entry:
            out.append((_AT_ENTRY, entry))
        out.append((_AT_NULL, 0))
        return out

    def setup_argv(self, argv=(), env=(), gap=_ARGV_GAP):
        if not getattr(self, "stack_top", 0):
            raise ValueError("setup_stack() must run before setup_argv()")
        words = [str(w) for w in argv]
        environ = [str(w) for w in env]
        if not words:
            raise ValueError("argv needs at least argv[0] (the program name)")
        strings = [w.encode() + b"\0" for w in words + environ]
        auxv = self.auxv()
        arch = self.arch
        total = sum(len(s) for s in strings)
        vec = arch._POINTER_SIZE * (3 + len(words) + len(environ) + 2 * len(auxv))
        need = vec + total + arch._POINTER_SIZE
        try:
            gap_int = int(gap, 0) if isinstance(gap, str) else int(gap)
        except (TypeError, ValueError):
            gap_int = _ARGV_GAP
        sp = arch.entry_sp(self.stack_top, max(gap_int, need))
        str_base = sp + vec
        save = str_base + total
        base = int(getattr(self, "stack_base", 0))
        if base and sp < base:
            raise ValueError(
                f"argv leaves {base - sp} bytes of stack below the stack pointer "
                f"but the stack is {int(self.stack_top) - base} bytes in total; "
                "raise --config.stack.size"
            )
        addrs, at = [], str_base
        for text in strings:
            addrs.append(at)
            at += len(text)
        argv_at = addrs[: len(words)]
        env_at = addrs[len(words) :]
        blob = bytearray(arch.pack_pointer(len(words)))
        for slot in argv_at:
            blob += arch.pack_pointer(slot)
        blob += arch.pack_pointer(0)
        for slot in env_at:
            blob += arch.pack_pointer(slot)
        blob += arch.pack_pointer(0)
        for key, value in auxv:
            blob += arch.pack_pointer(key) + arch.pack_pointer(value)
        self.write_memory(sp, bytes(blob))
        self.write_memory(str_base, b"".join(strings))
        self.write_memory(save, arch.pack_pointer(self.stack_top))
        return {
            "argc": len(words),
            "argv": sp + arch._POINTER_SIZE,
            "envp": sp + arch._POINTER_SIZE * (len(words) + 2),
            "auxv": sp + arch._POINTER_SIZE * (len(words) + len(environ) + 3),
            "sp": sp,
            "save": save,
            "strings": str_base,
            "words": words,
            "environ": environ,
        }

    def write_memory(self, addr, data):
        if isinstance(data, str):
            data = data.encode()
        ctypes.memmove(addr, data, len(data))

    def read_memory(self, addr, size):
        buf = ctypes.create_string_buffer(size)
        ctypes.memmove(buf, addr, size)
        return buf.raw

    def segment_runtime_ranges(self):
        if not getattr(self, "runtime_base", 0):
            raise RuntimeError("map_elf() must run before querying runtime ranges")
        start = getattr(self, "start", 0)
        base = self.runtime_base
        out = []
        for seg in self.loader.main_object.segments:
            is_loadable = True
            try:
                if hasattr(seg, "type"):
                    is_loadable = seg.type == "PT_LOAD"
            except Exception:
                pass
            if not is_loadable:
                continue
            cle_vaddr = int(seg.vaddr)
            vaddr = self._file_vaddr(cle_vaddr)
            memsz = int(seg.memsize)
            flags = ""
            try:
                raw_flags = getattr(seg, "flags", None)
                if raw_flags is None and hasattr(seg, "header"):
                    raw_flags = seg.header.p_flags
                if isinstance(raw_flags, int):
                    flags = "".join(
                        (
                            "R" if raw_flags & 0x4 else "",
                            "W" if raw_flags & 0x2 else "",
                            "X" if raw_flags & 0x1 else "",
                        )
                    )
                elif raw_flags is not None:
                    flags = str(raw_flags)
            except Exception:
                flags = ""
            out.append((vaddr, memsz, base + cle_vaddr - start, flags))
        return out

    def runtime_addr(self, file_vaddr):
        for v, msz, rt, _fl in self.segment_runtime_ranges():
            if v <= int(file_vaddr) < v + msz:
                return rt + (int(file_vaddr) - v)
        raise ValueError(f"address {int(file_vaddr):#x} outside mapped segments")

    def randomize_layout(self, funcs, seed=None, align=16, **kwargs):
        if "alignment" in kwargs:
            raise ValueError(
                "unknown layout key 'alignment'; use short 'align' "
                "(e.g. randomize_layout(funcs, align=16))"
            )
        if kwargs:
            raise TypeError(
                f"randomize_layout() got unexpected keyword(s) {sorted(kwargs)}"
            )
        try:
            align = int(align, 0) if isinstance(align, str) else int(align)
        except (TypeError, ValueError) as e:
            raise ValueError(f"func align must be an integer, got {align!r}") from e
        if align < 1 or (align & (align - 1)):
            raise ValueError(f"func align must be a power of two >= 1, got {align!r}")
        if not getattr(self, "runtime_base", 0):
            raise RuntimeError("map_elf() must run before randomize_layout()")
        try:
            cle_base = int(self.loader.main_object.mapped_base or 0)
        except Exception:
            cle_base = 0
        pie = bool(getattr(self, "is_pie", False))

        def to_file(a):
            a = int(a)
            return a - cle_base if (pie and cle_base) else a

        names_of = {}
        for name, bounds in (funcs or {}).items():
            try:
                fs, fe = to_file(bounds[0]), to_file(bounds[1])
            except (TypeError, ValueError, IndexError):
                continue
            if fe <= fs:
                continue
            names_of.setdefault((fs, fe), []).append(str(name))
        items = [(fs, fe, names_of[(fs, fe)]) for fs, fe in names_of]
        text = self._text_range()
        if text is not None:
            t0, t1 = text
            items = [it for it in items if t0 <= it[0] and it[1] <= t1]
        else:
            xr = [
                (v, v + msz)
                for v, msz, _rt, fl in self.segment_runtime_ranges()
                if "X" in str(fl)
            ]
            items = [
                it for it in items if any(a <= it[0] and it[1] <= b for a, b in xr)
            ]
        items = [it for it in items if not any("plt" in n.lower() for n in it[2])]
        if not items:
            self.moved_functions = {}
            self.layout_names = {}
            return {}

        image_ranges = [
            (v, v + msz)
            for v, msz, _rt, fl in self.segment_runtime_ranges()
            if "X" in str(fl)
        ]

        def in_image(v):
            return any(a <= v < b for a, b in image_ranges)

        arch = self.arch
        md = arch.disassembler()
        md.detail = True
        safe = []
        for fs, fe, names in items:
            try:
                orig_rt = self.runtime_addr(fs)
                code = bytes(self.read_memory(orig_rt, fe - fs))
            except (ValueError, OSError):
                continue
            if arch.layout_hazard(code, in_image, md=md):
                continue
            jump_check = getattr(arch, "has_jump_table", None)
            if jump_check is not None:
                try:
                    if jump_check(code, int(fs)):
                        continue
                except Exception:
                    continue
            safe.append((fs, fe, names, code))
        if not safe:
            self.moved_functions = {}
            self.layout_names = {}
            return {}

        rng = random.Random(seed)
        rng.shuffle(safe)
        reloc_map = {}
        cursor = 0
        plan = []
        for fs, fe, names, code in safe:
            cursor += rng.randrange(0, 16) * 16
            cursor = (cursor + align - 1) & ~(align - 1)
            plan.append((fs, fe, names, code, cursor))
            cursor += len(code)
        img_end = max(
            [self.runtime_base]
            + [rt + msz for _v, msz, rt, _fl in self.segment_runtime_ranges()]
        )
        size = max(cursor, 1)
        region = ctypes.c_void_p(-1).value  # pylint: disable=redefined-outer-name
        hint = (img_end + 0x1000000) & ~(mmap.PAGESIZE - 1)
        for _ in range(64):
            cand = self.mmap(
                hint,
                size,
                mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
                mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS | _MAP_FIXED_NOREPLACE,
                -1,
                0,
            )
            if (
                cand != ctypes.c_void_p(-1).value
                and cand == hint
                and abs(cand - self.runtime_base) < arch._BRANCH_REACH
            ):
                region = cand
                break
            hint += 0x4000000
        if region == ctypes.c_void_p(-1).value:
            region = self.mmap(
                0,
                size,
                mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
                mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
                -1,
                0,
            )
        if region == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_errno(), "layout mapping failed")
        self.mapped_regions.append((region, max(cursor, 1)))
        ctypes.memset(region, arch._FILL_BYTE, max(cursor, 1))
        for fs, fe, _names, _code, off in plan:
            reloc_map[fs] = (fe, region + off)
        pending = list(plan)
        fixed_blobs = {}
        while pending:
            failed = set()
            fixed_blobs = {}
            for fs, fe, names, code, off in pending:
                new_base = region + off
                try:
                    fixed_blobs[fs] = (
                        self._relocate_blob(
                            code, fs, new_base, reloc_map, md, self.runtime_addr(fs)
                        ),
                        fe,
                        new_base,
                        names,
                    )
                except _Unrelocatable:
                    failed.add(fs)
                    reloc_map.pop(fs, None)
            if not failed:
                break
            pending = [item for item in pending if item[0] not in failed]
        moved, names_out = {}, {}
        for fs, (fixed, fe, new_base, names) in fixed_blobs.items():
            self.write_memory(new_base, fixed)
            moved[fs] = (fe, new_base)
            for n in names:
                names_out[n] = new_base
        self.moved_functions = moved
        self.layout_names = names_out
        return dict(names_out)

    def resolve_ifuncs(self, limit=8192):
        found = {}
        handle = _dlopen_quiet(self.loader.main_object.binary)
        for name, _value, _size in _ifunc_symbols(self.loader.main_object.binary):
            if len(found) >= limit:
                break
            addr = _resolve_external(name) or _dlsym(handle, name)
            if addr:
                found[name] = addr
        self.ifuncs = found
        return found

    def relocated_addresses(self):
        out = set()
        for rec in getattr(self, "applied_relocs", []) or []:
            try:
                out.add(self.runtime_addr(int(rec["offset"])))
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def perf_map_entries(self, include_symbols=True, prefix=""):
        entries = []
        try:
            binary = os.path.basename(str(self.loader.main_object.binary))
        except Exception:
            binary = "exec"
        for i, (_vaddr, memsz, runtime, _flags) in enumerate(
            self.segment_runtime_ranges()
        ):
            if memsz > 0:
                entries.append((runtime, memsz, f"{prefix}perf_exec:{binary}:seg{i}"))
        if include_symbols:
            try:
                with open(self.loader.main_object.binary, "rb") as f:
                    elffile = ELFFile(f)
                    for sec_name in (".symtab", ".dynsym"):
                        sec = elffile.get_section_by_name(sec_name)
                        if sec is None:
                            continue
                        for sym in sec.iter_symbols():
                            try:
                                st_type = sym.entry["st_info"]["type"]
                                shndx = sym.entry["st_shndx"]
                                size = int(sym.entry["st_size"] or 0)
                            except Exception:
                                continue
                            if st_type not in ("STT_FUNC", "STT_OBJECT", "STT_NOTYPE"):
                                continue
                            if shndx in ("SHN_UNDEF", "SHN_ABS", "SHN_COMMON"):
                                continue
                            if not sym.name or size <= 0:
                                continue
                            try:
                                addr = self.get_symbol(
                                    sym.name, value=int(sym.entry["st_value"])
                                )
                            except (ValueError, OSError, TypeError, KeyError):
                                continue
                            entries.append((addr, size, f"{prefix}{sym.name}"))
            except (OSError, ValueError):
                pass
        for fs, (fe, nb) in (getattr(self, "moved_functions", {}) or {}).items():
            for name, addr in (getattr(self, "layout_names", {}) or {}).items():
                if addr == nb:
                    entries.append((nb, fe - fs, f"{prefix}{name}"))
        return list(dict.fromkeys(entries))

    def write_perf_map(self, pid=None, path=None, append=True, include_symbols=True):
        return write_perf_map(
            self.perf_map_entries(include_symbols=include_symbols),
            pid=pid,
            path=path,
            append=append,
        )

    @staticmethod
    def _disable_aslr():
        try:
            Elf.libc.personality(0x40000)
        except Exception:
            pass

    def _resolve_ifunc_at(self, offset, resolver):
        addr = _resolve_external(self.ifunc_names().get(int(offset)))
        return addr or resolver

    def _apply_copy(self, place, sym):
        src = _resolve_external(sym.name if sym is not None else None)
        size = self.arch._POINTER_SIZE
        try:
            size = int(sym.entry["st_size"]) if sym is not None else size
        except Exception:
            pass
        if src is None or size <= 0:
            print(
                "Warning: no definition for the copied object "
                f"{sym.name if sym is not None else '?'}",
                file=sys.stderr,
            )
            _ARCH.write_pointer_at(place, 0)
            return
        try:
            ctypes.memmove(place, src, size)
        except (OSError, ValueError, ctypes.ArgumentError):
            print(
                f"Warning: cannot copy {sym.name if sym is not None else '?'} "
                f"from 0x{src:x}",
                file=sys.stderr,
            )
            _ARCH.write_pointer_at(place, 0)

    def _offset_to_vaddr(self, offset):
        for seg in self.loader.main_object.segments:
            try:
                p_offset = int(seg.offset)
                p_vaddr = int(seg.vaddr)
                size = int(seg.filesize)
            except Exception:
                continue
            if p_offset <= int(offset) < p_offset + size:
                return self._file_vaddr(p_vaddr + (int(offset) - p_offset))
        return self._file_vaddr(int(offset))

    def _file_vaddr(self, cle_vaddr):
        try:
            base = int(self.loader.main_object.mapped_base or 0)
        except Exception:
            base = 0
        try:
            pie = bool(getattr(self, "is_pie", False))
        except Exception:
            pie = False
        if pie and base:
            return int(cle_vaddr) - base
        return int(cle_vaddr)

    def _text_range(self):
        try:
            with open(self.loader.main_object.binary, "rb") as f:
                sec = ELFFile(f).get_section_by_name(".text")
                if sec is None:
                    return None
                start = int(sec.header["sh_addr"])
                return (start, start + int(sec.header["sh_size"]))
        except Exception:
            return None

    def _map_code_region(self, size, align):
        img_end = max(
            [int(self.runtime_base)]
            + [int(rt) + int(msz) for _v, msz, rt, _fl in self.segment_runtime_ranges()]
        )
        page = mmap.PAGESIZE
        reserve = max(int(size), 1) + max(int(align), 1)
        map_size = (reserve + page - 1) & ~(page - 1)
        flags = mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS
        hint = (img_end + 0x1000000 + page - 1) & ~(page - 1)
        raw = None
        for _ in range(64):
            cand = self.mmap(
                hint,
                map_size,
                mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
                flags | _MAP_FIXED_NOREPLACE,
                -1,
                0,
            )
            if cand != ctypes.c_void_p(-1).value and cand == hint:
                raw = int(cand)
                break
            if cand != ctypes.c_void_p(-1).value:
                try:
                    self.munmap(ctypes.c_void_p(cand), ctypes.c_size_t(map_size))
                except Exception:
                    pass
            hint += 0x4000000
        if raw is None:
            cand = self.mmap(
                0,
                map_size,
                mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
                flags,
                -1,
                0,
            )
            if cand == ctypes.c_void_p(-1).value:
                raise OSError(ctypes.get_errno(), "code alignment mapping failed")
            raw = int(cand)
        self.mapped_regions.append((raw, map_size))
        aligned = (raw + int(align) - 1) & ~(int(align) - 1)
        if aligned + max(int(size), 1) > raw + map_size:
            raise OSError(ctypes.get_errno(), "code alignment mapping too small")
        return aligned

    def _reachable_region_end(self, source, orig_rt, md=None):
        arch = self.arch
        md = md or arch.disassembler()
        try:
            md.detail = True
        except Exception:
            pass
        base = int(orig_rt)
        limit = base + len(source)
        pending = [base]
        seen = set()
        max_end = base
        is_call = getattr(arch, "is_call", lambda _insn: False)
        is_jump = getattr(arch, "is_jump", lambda _insn: False)
        is_uncond = getattr(arch, "is_unconditional_jump", lambda _m: False)
        is_ret = getattr(arch, "is_return_mnemonic", lambda _m: False)
        while pending:
            addr = int(pending.pop())
            if addr < base or addr >= limit or addr in seen:
                continue
            seen.add(addr)
            try:
                insn = next(md.disasm(source[addr - base :], addr), None)
            except Exception as ex:
                raise _Unrelocatable(
                    f"cannot disassemble reachable code at {addr:#x}"
                ) from ex
            if insn is None or insn.size <= 0:
                raise _Unrelocatable(f"reachable code at {addr:#x} does not decode")
            end = addr + int(insn.size)
            if end > limit:
                raise _Unrelocatable(
                    f"reachable instruction at {addr:#x} crosses the region end"
                )
            max_end = max(max_end, end)
            mnemonic = str(insn.mnemonic or "").lower()
            if is_ret(mnemonic) or _ARCH.is_stopping_mnemonic(mnemonic):
                continue
            if is_call(insn) or is_jump(insn):
                try:
                    operands = list(insn.operands or ())
                    direct = bool(operands) and _ARCH.is_immediate_operand(operands[0])
                except Exception:
                    operands = []
                    direct = False
                if direct:
                    target = int(operands[0].imm)
                    if is_call(insn):
                        if end < limit:
                            pending.append(end)
                        if base <= target < limit:
                            pending.append(target)
                    elif is_uncond(mnemonic):
                        if base <= target < limit:
                            pending.append(target)
                    else:
                        if base <= target < limit:
                            pending.append(target)
                        if end < limit:
                            pending.append(end)
                elif is_call(insn):
                    if end < limit:
                        pending.append(end)
            else:
                if end < limit:
                    pending.append(end)
        if max_end <= base:
            raise _Unrelocatable("region has no reachable instructions")
        return max_end - base

    def place_code(self, file_start, file_end, align, terminate=False, md=None):
        fs, fe = int(file_start), int(file_end)
        align = int(align)
        if fe <= fs:
            raise ValueError(f"empty code region {fs:#x}..{fe:#x}")
        if align < 1 or (align & (align - 1)):
            raise ValueError(
                f"code align must be 'native' or a power of two >= 1, got {align!r}"
            )
        if align == 1:
            return int(self.runtime_addr(fs))
        key = (fs, fe, align, bool(terminate))
        cached = (getattr(self, "relocated_units", {}) or {}).get(key)
        if cached is not None:
            return int(cached)
        if not getattr(self, "runtime_base", 0):
            raise RuntimeError("map_elf() must run before place_code()")
        arch = self.arch
        if md is None:
            md = arch.disassembler()
            try:
                md.detail = True
            except Exception:
                pass
        orig_rt = int(self.runtime_addr(fs))
        try:
            source = bytes(self.read_memory(orig_rt, fe - fs))
        except Exception as ex:
            raise _Unrelocatable(f"cannot read {fs:#x}..{fe:#x}") from ex
        if not source:
            raise _Unrelocatable(f"empty code span {fs:#x}..{fe:#x}")
        try:
            insns = list(md.disasm(source, orig_rt))
            covered = sum(int(getattr(insn, "size", 0) or 0) for insn in insns)
        except Exception as ex:
            raise _Unrelocatable(f"cannot disassemble {fs:#x}..{fe:#x}") from ex
        if not insns or covered != len(source):
            raise _Unrelocatable(
                f"code span {fs:#x}..{fe:#x} does not end on an instruction boundary"
            )
        if terminate:
            reachable = self._reachable_region_end(source, orig_rt, md)
            if reachable < len(source):
                source = source[:reachable]
                fe = fs + len(source)
                insns = list(md.disasm(source, orig_rt))
        jump_check = getattr(arch, "has_jump_table", None)
        if callable(jump_check):
            try:
                if jump_check(source, orig_rt):
                    raise _Unrelocatable(
                        f"code span {fs:#x}..{fe:#x} contains an indirect jump table"
                    )
            except _Unrelocatable:
                raise
            except Exception:
                pass
        reserve = len(source) + 4 * max(len(insns), 1) + (1 if terminate else 0)
        new_base = self._map_code_region(reserve, align)
        reloc_map = {fs: (fe, int(new_base))}
        for moved_start, (moved_end, moved_base) in (
            getattr(self, "moved_functions", {}) or {}
        ).items():
            if int(moved_start) == fs:
                continue
            reloc_map[int(moved_start)] = (int(moved_end), int(moved_base))
        try:
            fixed = self._relocate_span_blob(
                source, fs, int(new_base), reloc_map, md, orig_rt
            )
        except _Unrelocatable as ex:
            raise _Unrelocatable(
                f"cannot relocate code span {fs:#x}..{fe:#x} to {align}-byte alignment"
            ) from ex
        except Exception as ex:
            raise _Unrelocatable(
                f"cannot relocate code span {fs:#x}..{fe:#x} to "
                f"{align}-byte alignment: {ex}"
            ) from ex
        if terminate:
            fixed += _ARCH.return_stub_bytes()
        self.write_memory(new_base, fixed)
        self.relocated_units = getattr(self, "relocated_units", {}) or {}
        self.relocated_units[key] = int(new_base)
        return int(new_base)

    def _relocate_blob(self, code, fs, new_base, reloc_map, md, orig_base):
        fe = fs + len(code)
        arch = self.arch
        size = arch._POINTER_SIZE

        def target_runtime(file_v):
            for s, (e, nb) in reloc_map.items():
                if s <= file_v < e:
                    return nb + (file_v - s)
            return self.runtime_addr(file_v)

        try:
            out = bytearray(
                arch.relocate_code(
                    code,
                    new_base,
                    orig_base,
                    target_runtime,
                    span=(fs, fe),
                    md=md,
                )
            )
        except arch.Unrelocatable as e:
            raise _Unrelocatable() from e

        for rec in getattr(self, "applied_relocs", []) or []:
            p = int(rec["offset"])
            if not (fs <= p < fe) or p + size > fe:
                continue
            rtype = int(rec["type"])
            try:
                kind = _ARCH.relocation_kind(rtype)
                if kind == "relative":
                    new_val = target_runtime(int(rec["addend"]))
                elif kind == "absolute":
                    if rec.get("undef") or rec.get("value") is None:
                        continue
                    new_val = target_runtime(int(rec["value"])) + int(rec["addend"])
                else:
                    continue
            except ValueError as e:
                raise _Unrelocatable() from e
            out[p - fs : p - fs + size] = arch.pack_pointer(new_val)
        return bytes(out)

    def _relocate_span_blob(self, code, fs, new_base, reloc_map, md, orig_base):
        fe = fs + len(code)
        arch = self.arch
        size = arch._POINTER_SIZE

        def target_runtime(file_v):
            for s, (e, nb) in reloc_map.items():
                if s <= file_v < e:
                    return nb + (file_v - s)
            return self.runtime_addr(file_v)

        try:
            relocated, offsets = arch.relocate_code_stretch(
                code,
                new_base,
                orig_base,
                target_runtime,
                span=(fs, fe),
                md=md,
            )
        except arch.Unrelocatable as e:
            raise _Unrelocatable() from e
        except _Unrelocatable:
            raise
        except Exception as e:
            raise _Unrelocatable(str(e)) from e
        out = bytearray(relocated)
        for rec in getattr(self, "applied_relocs", []) or []:
            p = int(rec["offset"])
            if p < fs or p >= fe:
                continue
            old_off = p - fs
            if old_off >= len(offsets):
                continue
            new_off = int(offsets[old_off])
            if new_off + size > len(out):
                continue
            rtype = int(rec["type"])
            try:
                kind = _ARCH.relocation_kind(rtype)
                if kind == "relative":
                    new_val = target_runtime(int(rec["addend"]))
                elif kind == "absolute":
                    if rec.get("undef") or rec.get("value") is None:
                        continue
                    new_val = target_runtime(int(rec["value"])) + int(rec["addend"])
                else:
                    continue
            except ValueError as e:
                raise _Unrelocatable() from e
            out[new_off : new_off + size] = arch.pack_pointer(new_val)
        return bytes(out)


class ElfProject:  # pylint: disable=too-few-public-methods
    def __init__(self, path):
        self.loader = _Loader(_MainObject(path))


def perf_map_path(pid=None):
    if pid is None:
        pid = os.getpid()
    return _PERF_MAP.format(pid=int(pid))


def write_perf_map(entries, pid=None, path=None, append=True):
    if path is None:
        path = perf_map_path(pid)
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    if append:
        flags |= os.O_APPEND
    else:
        flags |= os.O_TRUNC
    with _EXEC_LOCK:
        fd = os.open(path, flags, 0o644)
        fh = None
        try:
            fh = os.fdopen(fd, "a" if append else "w")
            with fh:
                for addr, size, name in entries or ():
                    try:
                        a = int(addr, 0) if isinstance(addr, str) else int(addr)
                        s = int(size, 0) if isinstance(size, str) else int(size)
                    except (TypeError, ValueError):
                        continue
                    sym = str(name).strip().replace("\n", "_") or "jit"
                    fh.write(f"{a:x} {s:x} {sym}\n")
        except Exception:
            if fh is None:
                try:
                    os.close(fd)
                except Exception:
                    pass
            raise
    return path


def is_relocatable(path):
    return _elf_type(path) == "ET_REL"


def is_archive(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(8) == b"!<arch>\n"
    except OSError:
        return False


def needs_link(path):
    try:
        return is_relocatable(path) or is_archive(path)
    except Exception:
        return False


def link_object(path):
    path = str(path)
    if not needs_link(path):
        return path
    compilers = _candidate_compilers()
    if not compilers:
        raise RuntimeError(
            f"{path!r} is a relocatable .o but no compiler is available to link it "
            "(tried $CXX, $CC, g++, gcc)"
        )
    d = tempfile.mkdtemp(prefix="perf-obj-")
    with _EXEC_LOCK:
        _OBJ_LINK_DEPS.append(d)
    driver = os.path.join(d, "perf_driver.c")
    with open(driver, "w", encoding="utf-8") as fh:
        fh.write("int main(void) { return 0; }\n")
    exe = os.path.join(d, _link_name(path))
    pie_flags = ["-pie", "-fPIE"]
    nopie_flags = ["-fno-pie", "-no-pie"]
    common = ["-O2", "-Wl,--allow-multiple-definition", "-Wl,--undefined=main"]
    last_err = ""
    for compiler in compilers:
        for flags, pie in ((pie_flags, "pie"), (nopie_flags, "no-pie")):
            cmd = compiler + flags + common + [driver]
            if is_archive(path):
                cmd += ["-Wl,--whole-archive", path, "-Wl,--no-whole-archive"]
            else:
                cmd += [path]
            cmd += ["-o", exe]
            r = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if r.returncode == 0 and os.path.exists(exe):
                return exe
            last_err = (
                f"{' '.join(compiler)} [{pie}]: {r.stderr.strip() or 'link failed'}"
            )
    tried = ", ".join(" ".join(c) for c in compilers)
    raise RuntimeError(f"failed to link object {path!r} with {tried}: {last_err}")


@functools.cache
def _resolve_exec_cached(path, _stamp):
    if path.lower().endswith((".s", ".asm")):
        return path
    try:
        linkable = needs_link(path)
    except Exception:
        linkable = False
    if linkable:
        return link_object(path)
    script_target = _linker_script_target(path)
    if script_target is not None:
        return script_target
    _ensure_elf(path)
    return path


def resolve_exec(path):
    path = str(path)
    return _resolve_exec_cached(path, _exec_stamp(path))


resolve_exec.cache_clear = _resolve_exec_cached.cache_clear
resolve_exec.cache_info = _resolve_exec_cached.cache_info


def align_down(addr, align=mmap.PAGESIZE):
    return addr & ~(align - 1)


def align_up(addr, align=mmap.PAGESIZE):
    return (addr + align - 1) & ~(align - 1)


def shared_libraries(binary_path):
    names = []
    try:
        with open(binary_path, "rb") as f:
            elf = ELFFile(f)
            dynamic = elf.get_section_by_name(".dynamic")
            if dynamic is None:
                return names
            for tag in dynamic.iter_tags():
                if tag.entry.d_tag != "DT_NEEDED":
                    continue
                name = getattr(tag, "needed", None) or tag.needed
                if name and name not in names:
                    names.append(name)
    except (OSError, ValueError):
        pass
    return names


@_exec_locked
def load_shared_libraries(names):
    loaded = {}
    for name in names or ():
        handle = _SHARED_LIBS.get(name)
        if handle is None:
            handle = _dlopen(name)
            _SHARED_LIBS[name] = handle
        loaded[name] = handle
    _resolve_external.cache_clear()
    return loaded


@_exec_locked
def exit_hooks():
    if not _EXIT_HOOKS:

        def _record(func, arg=0):
            entry = (int(func or 0), int(arg or 0))
            with _EXEC_LOCK:
                if entry not in _REGISTERED_EXITS:
                    _REGISTERED_EXITS.append(entry)
            return 0

        def _record_cxa(func, arg=0, _dso_handle=0):
            return _record(func, arg)

        _EXIT_HOOKS["atexit"] = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(_record)
        _EXIT_HOOKS["__cxa_atexit"] = ctypes.CFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
        )(_record_cxa)
    return _EXIT_HOOKS


@_exec_locked
def retire_exit_hooks():
    n = len(_REGISTERED_EXITS)
    del _REGISTERED_EXITS[:]
    return n


def initializers(binary_path):
    out = []
    with open(binary_path, "rb") as f:
        data = f.read()
        elf = ELFFile(io.BytesIO(data))
        dynamic = elf.get_section_by_name(".dynamic")
        init = 0
        init_array = None
        init_array_size = 0
        preinit_array = None
        preinit_array_size = 0
        if dynamic is not None:
            for tag in dynamic.iter_tags():
                if tag.entry.d_tag == "DT_INIT":
                    init = int(tag.entry.d_val)
                elif tag.entry.d_tag == "DT_INIT_ARRAY":
                    init_array = int(tag.entry.d_val)
                elif tag.entry.d_tag == "DT_INIT_ARRAYSZ":
                    init_array_size = int(tag.entry.d_val)
                elif tag.entry.d_tag == "DT_PREINIT_ARRAY":
                    preinit_array = int(tag.entry.d_val)
                elif tag.entry.d_tag == "DT_PREINIT_ARRAYSZ":
                    preinit_array_size = int(tag.entry.d_val)
        arch = get_arch()

        def _array_values(address, total, section_name):
            if address is None or total <= 0:
                return []
            section = elf.get_section_by_name(section_name)
            size = arch._POINTER_SIZE
            if section is not None and int(section["sh_addr"]) == address:
                size = int(section["sh_entsize"] or size) or size
            count = total // size
            offset = _vaddr_to_offset(elf, address)
            values = []
            if offset is None:
                return values
            for i in range(count):
                start = offset + i * size
                if start + size > len(data):
                    break
                values.append(arch.unpack_pointer(data, start))
            return values

        out.extend(_array_values(preinit_array, preinit_array_size, ".preinit_array"))
        if init:
            out.append(init)
        out.extend(_array_values(init_array, init_array_size, ".init_array"))
        return [a for a in out if a]


def call_native(addr):
    _, buffer = _call_stub(int(addr))
    try:
        return get_arch().call_buffered(
            ctypes.addressof(ctypes.c_char.from_buffer(buffer))
        )
    finally:
        buffer.close()


def is_pie(path):
    try:
        with open(path, "rb") as fh:
            return ELFFile(fh).header["e_type"] == "ET_DYN"
    except Exception:
        return False


def image_end(path):
    with open(path, "rb") as fh:
        end = 0
        for seg in ELFFile(fh).iter_segments():
            if seg["p_type"] != "PT_LOAD":
                continue
            end = max(end, int(seg["p_vaddr"]) + int(seg["p_memsz"]))
    return end


def is_shared_library(path):
    try:
        with open(path, "rb") as fh:
            elf = ELFFile(fh)
            if elf.header["e_type"] != "ET_DYN":
                return False
            dynamic = elf.get_section_by_name(".dynamic")
            if dynamic is None:
                return False
            soname = False
            pie = False
            for tag in dynamic.iter_tags():
                if tag.entry.d_tag == "DT_SONAME":
                    soname = True
                elif tag.entry.d_tag == "DT_FLAGS_1":
                    try:
                        flags = int(tag.entry.d_val)
                    except Exception:
                        flags = 0
                    if flags & 0x08000000:
                        pie = True
            if pie:
                return False
            if soname:
                return True
            if elf.get_section_by_name(".interp") is None:
                return True
    except Exception:
        return False
    return False


def host_symbol(path, name):
    if not path or not name:
        return None
    try:
        path = _host_module_path(path)
        if not is_shared_library(str(path)):
            return None
        addr = _resolve_external(str(name))
        if not addr:
            return None
        for lo, hi in _module_ranges(path):
            if lo <= int(addr) < hi:
                return int(addr)
    except Exception:
        return None
    return None


@functools.cache
def host_symbol_offset(path, name):
    if not path:
        return None
    path = _host_module_path(path)
    addr = host_symbol(path, name)
    if addr is None:
        return None
    base = _module_base(path, addr)
    if base is None:
        return None
    return int(addr) - int(base)


def _relr_relocations(data):
    data = bytes(data or b"")
    if len(data) % 8:
        raise ValueError("truncated RELR relocation section")
    relr_targets = []
    current = None
    for at in range(0, len(data), 8):
        try:
            (entry,) = struct.unpack_from("<Q", data, at)
        except struct.error as ex:  # pragma: no cover
            raise ValueError("truncated RELR relocation entry") from ex
        entry = int(entry)
        if not entry & 1:
            current = entry + 8
            relr_targets.append(entry)
            continue
        if current is None:
            raise ValueError("RELR bitmap appears before a base address")
        bits = entry
        index = 0
        while True:
            bits >>= 1
            if not bits:
                break
            if bits & 1:
                relr_targets.append(current + index * 8)
            index += 1
        current += 63 * 8
    return relr_targets


def _host_module_path(path):
    try:
        resolved = _linker_script_target(str(path))
    except Exception:
        resolved = None
    return resolved or str(path)


def _module_mappings(path):
    real = os.path.realpath(str(path))
    out = []
    try:
        with open("/proc/self/maps", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split(None, 5)
                if len(parts) < 6 or not parts[5].startswith("/"):
                    continue
                mapped = parts[5].strip()
                if mapped.endswith(" (deleted)"):
                    mapped = mapped[: -len(" (deleted)")]
                try:
                    if os.path.realpath(mapped) != real:
                        continue
                    lo, _, hi = parts[0].partition("-")
                    out.append((int(lo, 16), int(hi, 16), int(parts[2], 16)))
                except (OSError, ValueError):
                    continue
    except OSError:
        return ()
    return tuple(out)


def _module_base(path, addr):
    try:
        with open(path, "rb") as fh:
            elf = ELFFile(fh)
            segments = [
                (
                    int(seg["p_offset"]) & ~0xFFF,
                    int(seg["p_vaddr"]) & ~0xFFF,
                    int(seg["p_vaddr"]),
                    int(seg["p_memsz"]),
                )
                for seg in elf.iter_segments()
                if seg["p_type"] == "PT_LOAD"
            ]
    except Exception:
        return None
    for lo, hi, offset in _module_mappings(path):
        if not lo <= int(addr) < hi:
            continue
        for file_offset, page_vaddr, vaddr, memsize in segments:
            if file_offset != offset:
                continue
            base = lo - page_vaddr
            if base + vaddr > int(addr) or int(addr) >= base + vaddr + memsize:
                continue
            return base
        base = lo - offset
        if base <= int(addr):
            return base
    return None


def _exec_stamp(path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size)


def _linker_script_target(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    if len(head) >= 4 and head[:4] == b"\x7fELF":
        return None
    try:
        text = head.decode("utf-8", "replace")
    except Exception:
        return None
    if "GROUP" not in text and "OUTPUT_FORMAT" not in text:
        return None
    cands = []
    for tok in text.replace("(", " ").replace(")", " ").replace(",", " ").split():
        tok = tok.strip().strip("\"'")
        if tok.startswith("/") and ".so" in tok and tok not in cands:
            cands.append(tok)
    for cand in cands:
        if os.path.exists(cand):
            return cand
    return None


def _ensure_elf(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(4)
    except OSError:
        return
    if head in (b"\x7fELF", b""):
        return
    try:
        with open(path, "rb") as fh:
            sample = fh.read(512).decode("utf-8", "replace")
    except Exception:
        sample = ""
    if "GROUP" in sample or "OUTPUT_FORMAT" in sample:
        raise ValueError(
            f"file {path!r} is a linker script, not an ELF binary; "
            "benchmark the real object instead (e.g. 'libc.so.6:malloc')"
        )
    raise ValueError(f"file {path!r} is not an ELF binary")


@contextlib.contextmanager
def _output_sink(fds=None):
    with _OUTPUT_LOCK:
        restores = []
        for fd in dict.fromkeys(int(f) for f in (fds or ()) if int(f) in (1, 2)):
            saved = sink = None
            try:
                saved = os.dup(fd)
                sink = os.open("/dev/null", os.O_WRONLY | getattr(os, "O_CLOEXEC", 0))
                os.dup2(sink, fd)
            except OSError:
                for handle in (saved, sink):
                    if handle is not None:
                        try:
                            os.close(handle)
                        except OSError:
                            pass
                continue
            os.close(sink)
            restores.append((fd, saved))
        try:
            yield
        finally:
            if restores:
                _discard_output()
            for fd, saved in reversed(restores):
                try:
                    os.dup2(saved, fd)
                except OSError:
                    pass
                try:
                    os.close(saved)
                except OSError:
                    pass


def _discard_output():
    try:
        Elf.libc.fflush(ctypes.c_void_p(None))
    except Exception:
        pass


@functools.cache
def _ifunc_symbols_cached(binary, _stamp):
    out = []
    seen = set()
    try:
        with open(binary, "rb") as f:
            elf = ELFFile(f)
            for sec_name in (".symtab", ".dynsym"):
                sec = elf.get_section_by_name(sec_name)
                if sec is None:
                    continue
                for sym in sec.iter_symbols():
                    try:
                        typ = str(sym.entry["st_info"]["type"])
                        shndx = sym.entry["st_shndx"]
                        size = int(sym.entry["st_size"] or 0)
                    except Exception:
                        continue
                    if typ not in ("STT_GNU_IFUNC", "STT_LOOS"):
                        continue
                    if shndx in ("SHN_UNDEF", "SHN_ABS", "SHN_COMMON"):
                        continue
                    if not sym.name or size <= 0:
                        continue
                    key2 = (sym.name, int(sym.entry["st_value"]))
                    if key2 in seen:
                        continue
                    seen.add(key2)
                    out.append((sym.name, int(sym.entry["st_value"]), size))
    except Exception:
        return ()
    return tuple(out)


def _ifunc_symbols(binary):
    return list(_ifunc_symbols_cached(str(binary), _exec_stamp(binary)))


_ifunc_symbols.cache_clear = _ifunc_symbols_cached.cache_clear
_ifunc_symbols.cache_info = _ifunc_symbols_cached.cache_info


@functools.cache
def _short_symbol(name):
    text = str(name or "").strip()
    head = text.split("(", maxsplit=1)[0].strip()
    return head or None


@functools.cache
def _symtab_values_cached(binary, _stamp):
    values = {}
    demangled = {}
    try:
        with open(binary, "rb") as f:
            elf = ELFFile(f)
            for sec_name in (".symtab", ".dynsym"):
                symtab = elf.get_section_by_name(sec_name)
                if symtab is None:
                    continue
                for sym in symtab.iter_symbols():
                    if not sym.name:
                        continue
                    try:
                        shndx = sym.entry.get("st_shndx")
                    except Exception:
                        shndx = None
                    if shndx in ("SHN_UNDEF", "SHN_ABS", "SHN_COMMON", 0):
                        continue
                    values.setdefault(sym.name, sym.entry["st_value"])
                    demangled.setdefault(demangle(sym.name), sym.entry["st_value"])
    except (OSError, ValueError):
        pass
    return values, demangled


def _symtab_values(binary):
    return _symtab_values_cached(str(binary), _exec_stamp(binary))


_symtab_values.cache_clear = _symtab_values_cached.cache_clear
_symtab_values.cache_info = _symtab_values_cached.cache_info


def _elf_function_bounds(exec_path):
    bounds = []
    try:
        real = resolve_exec(exec_path)
        with open(real, "rb") as fh:
            elffile = ELFFile(fh)
            for sec_name in (".symtab", ".dynsym"):
                sec = elffile.get_section_by_name(sec_name)
                if sec is None:
                    continue
                for sym in sec.iter_symbols():
                    try:
                        if sym["st_info"]["type"] != "STT_FUNC":
                            continue
                        if sym["st_shndx"] in (0, "SHN_UNDEF"):
                            continue
                        start, size = int(sym["st_value"]), int(sym["st_size"])
                    except Exception:
                        continue
                    if size > 0:
                        bounds.append((start, start + size))
    except Exception:
        return []
    return sorted(set(bounds))


@functools.cache
def _resolve_external(name):
    if not name:
        return None
    hook = exit_hooks().get(name)
    if hook is not None:
        return ctypes.cast(hook, ctypes.c_void_p).value
    for _handle in (*_shared_libs().values(), _main_lib(), _libc_lib()):
        if _handle is None:
            continue
        addr = _dlsym(_handle, name)
        if addr:
            return addr
    return None


@functools.cache
def _module_ranges(path):
    real = os.path.realpath(str(path))
    ranges = []
    try:
        with open("/proc/self/maps", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split(None, 5)
                if len(parts) < 6 or not parts[5].startswith("/"):
                    continue
                mapped = parts[5].strip()
                if mapped.endswith(" (deleted)"):
                    mapped = mapped[: -len(" (deleted)")]
                try:
                    if os.path.realpath(mapped) != real:
                        continue
                    lo, _, hi = parts[0].partition("-")
                    ranges.append((int(lo, 16), int(hi, 16)))
                except (OSError, ValueError):
                    continue
    except OSError:
        return ()
    return tuple(ranges)


@functools.cache
def _dlsym_entry():
    try:
        dlsym = Elf.libc.dlsym
        dlsym.restype = ctypes.c_void_p
        dlsym.argtypes = (ctypes.c_void_p, ctypes.c_char_p)
        return dlsym
    except (AttributeError, TypeError):
        return None


def _dlsym(handle, name):
    dlsym = _dlsym_entry()
    if dlsym is None or handle is None:
        return None
    try:
        return dlsym(ctypes.c_void_p(getattr(handle, "_handle")), str(name).encode())
    except Exception:
        return None


def _live_ranges():
    out = []
    try:
        with open("/proc/self/maps", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split(" ", 1)[0].split("-", 1)
                if len(parts) != 2:
                    continue
                try:
                    out.append((int(parts[0], 16), int(parts[1], 16)))
                except ValueError:
                    continue
    except OSError:
        return []
    return sorted(out)


def _live_overlap(lo, size):
    hi = int(lo) + int(size)
    for start, stop in _live_ranges():
        if start < hi and int(lo) < stop:
            return start, stop
    return None


@_exec_locked
def _dlopen_quiet(name):
    if name in _SHARED_LIBS:
        return _SHARED_LIBS[name]
    try:
        handle = ctypes.CDLL(name, mode=os.RTLD_NOW | os.RTLD_GLOBAL)
    except OSError:
        try:
            handle = ctypes.CDLL(name, mode=getattr(os, "RTLD_LAZY", 1))
        except OSError:
            return None
    _SHARED_LIBS[name] = handle
    _resolve_external.cache_clear()
    return handle


def _dlopen(name):
    flags = getattr(os, "RTLD_NOW", 2) | getattr(os, "RTLD_GLOBAL", 0)
    try:
        return ctypes.CDLL(name, mode=flags)
    except OSError:
        pass
    try:
        return ctypes.CDLL(name, mode=getattr(os, "RTLD_LAZY", 1))
    except OSError as e:
        print(f"Warning: cannot load {name}: {e}", file=sys.stderr)
        return None


def _shared_libs():
    with _EXEC_LOCK:
        return dict(_SHARED_LIBS)


def _vaddr_to_offset(elf, vaddr):
    for seg in elf.iter_segments():
        if seg.header.p_type != "PT_LOAD":
            continue
        if seg.header.p_vaddr <= vaddr < seg.header.p_vaddr + seg.header.p_filesz:
            return int(seg.header.p_offset + (vaddr - seg.header.p_vaddr))
    return None


def _call_stub(addr):
    code = bytes(get_arch().assemble(get_arch().call_native_asm(int(addr))))
    buffer = mmap.mmap(
        -1,
        len(code),
        prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
        flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
    )
    buffer.write(code)
    return code, buffer


@functools.cache
def _main_lib():
    try:
        return ctypes.CDLL(None)
    except Exception:
        return None


@functools.cache
def _libc_lib():
    try:
        return ctypes.CDLL(ctypes.util.find_library("c"))
    except Exception:
        return None


def _link_name(path):
    base = os.path.basename(str(path)).strip()
    return base if base not in ("", ".", "..") else "perf-linked"


def _candidate_compilers():
    out = []
    for c in (os.environ.get("CXX"), os.environ.get("CC"), "g++", "gcc"):
        if not c:
            continue
        try:
            args = shlex.split(c)
        except ValueError:
            args = [c]
        if args and shutil.which(args[0]) and args not in out:
            out.append(args)
    return out


class _Unrelocatable(Exception):
    pass


def _elf_type(path):
    try:
        with open(path, "rb") as fh:
            return ELFFile(fh).header["e_type"]
    except Exception:
        return None


def _cleanup_obj_links():
    with _EXEC_LOCK:
        while _OBJ_LINK_DEPS:
            shutil.rmtree(_OBJ_LINK_DEPS.pop(), True)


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
        region = sections_map[label]  # pylint: disable=redefined-outer-name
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


def _demangled_names(raw):
    return {raw, demangle(raw)} if "_Z" in str(raw) else {raw}


@functools.cache
def _functions_cache_entry(arg):
    key = arg.key
    symtab = arg.take()
    import angr

    project = angr.Project(key[0], auto_load_libs=False, load_debug_info=False)
    cfg = project.analyses.CFGFast()
    return _analyze_functions(tuple(symtab), cfg)


def _functions_cached(key, symtab):
    found, prototypes = _functions_cache_entry(_CacheEntryArg(key, tuple(symtab)))
    return dict(found), dict(prototypes)


_functions_cached.cache_clear = _functions_cache_entry.cache_clear
_functions_cached.cache_info = _functions_cache_entry.cache_info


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


@functools.cache
def _parse_region_addr(expr):
    return _to_int_or(str(expr).strip() if expr is not None else expr, None)


def region(target, end=None):
    if end is not None:
        begin = "" if target is None else str(target).strip()
        end = str(end).strip()
        if not begin or not end:
            raise ValueError(f"invalid region {target!r}..{end!r}")
        return (begin, end)
    if isinstance(target, (list, tuple)):
        if len(target) != 2:
            raise ValueError(f"invalid region {target!r}; expected BEGIN..END")
        begin, end = (str(part).strip() for part in target)
        if not begin or not end:
            raise ValueError(f"invalid region {target!r}; expected BEGIN..END")
        return (begin, end)
    text = str(target or "").strip()
    if not text:
        return None
    if ".." not in text:
        return text
    begin, _, end = text.partition("..")
    begin, end = begin.strip(), end.strip()
    if not begin or not end:
        raise ValueError(
            f"invalid symbol or region {target!r}; expected NAME or BEGIN..END"
        )
    return (begin, end)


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
        return hex_addresses(df).to_string(index=False)
    except Exception:  # pragma: no cover
        return ""


atexit.register(_cleanup_obj_links)
