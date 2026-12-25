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

# pylint: disable=reimported,protected-access,too-few-public-methods,unused-argument

import ctypes
import ctypes.util
import inspect
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from elftools.elf.elffile import ELFFile

from perf.exec import (
    _IFUNC_CACHE,
    _SYMTAB_CACHE,
    Elf,
    ElfConst,
    _ifunc_symbols,
    _symtab_values,
    _Unrelocatable,
    align_down,
    align_up,
    initializers,
    is_shared_library,
    perf_map_path,
    resolve_exec,
    shared_libraries,
    write_perf_map,
)


class TestElfConst(unittest.TestCase):
    def test_relocation_types(self):
        self.assertEqual(ElfConst.R_X86_64_64, 1)
        self.assertEqual(ElfConst.R_X86_64_COPY, 5)
        self.assertEqual(ElfConst.R_X86_64_GLOB_DAT, 6)
        self.assertEqual(ElfConst.R_X86_64_JUMP_SLOT, 7)
        self.assertEqual(ElfConst.R_X86_64_RELATIVE, 8)

    def test_aslr_disabled(self):
        self.assertEqual(ElfConst.ASLR_DISABLED, 0x40000)

    def test_page_size_is_power_of_two(self):
        page = ElfConst.PAGE_SIZE
        self.assertEqual(page & (page - 1), 0)


class TestAlign(unittest.TestCase):
    def test_align_down(self):
        self.assertEqual(align_down(0x123456), 0x123000)
        self.assertEqual(align_down(0x1000), 0x1000)

    def test_align_up(self):
        self.assertEqual(align_up(0x123456), 0x124000)
        self.assertEqual(align_up(0x1000), 0x1000)

    def test_custom_alignment(self):
        self.assertEqual(align_up(13, 16), 16)
        self.assertEqual(align_down(13, 16), 0)


class TestPerfMap(unittest.TestCase):
    def test_path_template(self):
        self.assertEqual(perf_map_path(pid=1234), "/tmp/perf-1234.map")
        self.assertTrue(perf_map_path().startswith("/tmp/perf-"))

    def test_write_and_append(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "perf.map")
        out = write_perf_map(
            [(0x1000, 0x20, "a"), (0x2000, 0x30, "b")], path=path, append=False
        )
        self.assertEqual(out, path)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "1000 20 a\n2000 30 b\n")
        write_perf_map([(0x3000, 0x10, "c")], path=path, append=True)
        with open(path, encoding="utf-8") as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[2].endswith(" c"))


class TestOutputSinkThreadSafety(unittest.TestCase):
    def test_output_sink_holds_the_shared_redirection_lock(self):
        import perf.exec as exec_mod

        entered = threading.Event()
        release = threading.Event()

        def worker():
            with exec_mod._output_sink([]):
                entered.set()
                release.wait(5)

        thread = threading.Thread(target=worker)
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            # pylint: disable-next=consider-using-with
            self.assertFalse(exec_mod._OUTPUT_LOCK.acquire(blocking=False))
        finally:
            release.set()
            thread.join(timeout=10)
        self.assertFalse(thread.is_alive())


class TestAsmSource(unittest.TestCase):
    def test_resolve_exec_leaves_assembly_alone(self):

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "g.s")
        with open(src, "w", encoding="utf-8") as f:
            f.write(".globl gfunc\n gfunc:\n  ret\n")
        self.assertEqual(resolve_exec(src), src)


class TestExecNoImportSideEffects(unittest.TestCase):
    def test_aslr_disabled_lazily(self):

        self.assertTrue(hasattr(Elf, "_disable_aslr"))
        src = inspect.getsource(Elf)
        self.assertIn("_disable_aslr", src)
        self.assertEqual(ElfConst.ASLR_DISABLED, 0x40000)


class TestSymtabValuesFallback(unittest.TestCase):
    def test_empty_symtab_falls_through_to_dynsym(self):
        import importlib

        exec_mod = importlib.import_module("perf.exec")

        class _Sym:
            def __init__(self, name, value):
                self.name = name
                self.entry = {"st_value": value}

        class _Section:
            def __init__(self, symbols):
                self._symbols = symbols

            def iter_symbols(self):
                return iter(self._symbols)

        class _Elf:
            def get_section_by_name(self, name):
                if name == ".symtab":
                    return _Section([])
                if name == ".dynsym":
                    return _Section([_Sym("exported", 0x1234)])
                return None

        fd, path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.remove, path)
        with patch.object(exec_mod, "ELFFile", return_value=_Elf()):
            values, demangled = exec_mod._symtab_values(path)
        self.assertEqual(values, {"exported": 0x1234})
        self.assertEqual(demangled, {"exported": 0x1234})


class TestRawSymbolNamespace(unittest.TestCase):
    def _elf(self, values, demangled):
        from unittest.mock import Mock

        obj = Elf.__new__(Elf)
        obj.loader = Mock()
        obj.loader.main_object.binary = "mocked"
        patcher = patch(
            "perf.exec._symtab_values", return_value=(dict(values), dict(demangled))
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return obj

    def test_bare_name_matches_namespaced_symbol(self):
        elf = self._elf({"_ZN2ns3fooEv": 0x1000}, {"ns::foo()": 0x1000})
        self.assertEqual(elf.raw_symbol("foo"), "_ZN2ns3fooEv")

    def test_qualified_name_does_not_suffix_match(self):
        elf = self._elf({"_ZN2ns3fooEv": 0x1000}, {"ns::foo()": 0x1000})
        self.assertIsNone(elf.raw_symbol("other::foo"))

    def test_ambiguous_suffix_returns_none(self):
        elf = self._elf(
            {"_ZN1a3fooEv": 0x1000, "_ZN1b3fooEv": 0x2000},
            {"a::foo()": 0x1000, "b::foo()": 0x2000},
        )
        self.assertIsNone(elf.raw_symbol("foo"))

    def test_same_address_suffix_returns_a_candidate(self):
        elf = self._elf(
            {"_ZN1a3fooEv": 0x1000, "_ZN1b3fooEv": 0x1000},
            {"a::foo()": 0x1000, "b::foo()": 0x1000},
        )
        self.assertIn(elf.raw_symbol("foo"), ("_ZN1a3fooEv", "_ZN1b3fooEv"))

    def test_demangled_signature_resolves_to_raw(self):
        elf = self._elf({"_ZN2ns3fooEi": 0x1140}, {"ns::foo(int)": 0x1140})
        self.assertEqual(elf.raw_symbol("ns::foo(int)"), "_ZN2ns3fooEi")

    def test_ambiguous_short_exact_returns_none(self):
        elf = self._elf(
            {"_ZN2ns3fooEi": 0x1000, "_ZN2ns3fooEd": 0x2000},
            {"ns::foo(int)": 0x1000, "ns::foo(double)": 0x2000},
        )
        self.assertIsNone(elf.raw_symbol("ns::foo"))

    def test_missing_symbol_returns_none(self):
        elf = self._elf({"_ZN2ns3fooEv": 0x1000}, {"ns::foo()": 0x1000})
        self.assertIsNone(elf.raw_symbol("bar"))


class TestResolveExecHardening(unittest.TestCase):
    def test_asm_uppercase_passes_through(self):

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "g.S")
        with open(src, "w", encoding="utf-8") as f:
            f.write(".globl gfunc\n gfunc:\n  ret\n")
        self.assertEqual(resolve_exec(src), src)

    def test_linker_script_resolves_to_target(self):

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        real = os.path.join(d, "libreal.so")
        with open(real, "wb") as f:
            f.write(b"\x7fELFfake")
        script = os.path.join(d, "libc.so")
        with open(script, "w", encoding="utf-8") as f:
            f.write("GROUP ( " + real + " )")
        self.assertEqual(resolve_exec(script), real)

    def test_linker_script_without_target_raises(self):

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        script = os.path.join(d, "libc.so")
        with open(script, "w", encoding="utf-8") as f:
            f.write("GROUP ( /nonexistent-perf-test-lib.so )")
        with self.assertRaises(ValueError) as ctx:
            resolve_exec(script)
        self.assertIn("linker script", str(ctx.exception))

    def test_non_elf_raises(self):

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "note.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("hello")
        with self.assertRaises(ValueError) as ctx:
            resolve_exec(path)
        self.assertIn("not an ELF", str(ctx.exception))

    def test_missing_file_passes_through(self):

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        missing = os.path.join(d, "nope")
        self.assertEqual(resolve_exec(missing), missing)


class TestNonPieImage(unittest.TestCase):
    def test_a_live_range_reports_its_own_overlap(self):
        from perf.exec import _live_overlap, _live_ranges

        ranges = _live_ranges()
        self.assertTrue(ranges)
        taken = ranges[0]
        self.assertEqual(_live_overlap(taken[0], taken[1] - taken[0]), taken)


class TestOutputFaking(unittest.TestCase):
    def test_default_config_fakes_both_streams(self):
        from perf.bench import _fake_stderr, _fake_stdout
        from perf.cfg import benchmark_config

        default_bench = benchmark_config()
        self.assertFalse(default_bench["backend"]["external"]["stdout"])
        self.assertFalse(default_bench["backend"]["external"]["stderr"])
        self.assertTrue(_fake_stdout(default_bench))
        self.assertTrue(_fake_stderr(default_bench))

    def test_a_missing_key_fakes(self):
        from perf.bench import _fake_stderr, _fake_stdout

        self.assertTrue(_fake_stdout({}))
        self.assertTrue(_fake_stderr({}))

    def test_true_lets_the_target_write(self):
        from perf.bench import _fake_stderr, _fake_stdout

        spec = {"backend": {"external": {"stdout": True, "stderr": True}}}
        self.assertFalse(_fake_stdout(spec))
        self.assertFalse(_fake_stderr(spec))

    def test_strings_follow_the_same_polarity(self):
        from perf.bench import _fake_stdout

        self.assertFalse(_fake_stdout({"backend": {"external": {"stdout": "real"}}}))
        self.assertFalse(_fake_stdout({"backend": {"external": {"stdout": "true"}}}))
        self.assertTrue(_fake_stdout({"backend": {"external": {"stdout": "fake"}}}))
        self.assertTrue(_fake_stdout({"backend": {"external": {"stdout": "false"}}}))

    def test_validation_rejects_an_unknown_key(self):
        from perf.bench import _validate_lib

        with self.assertRaises(ValueError) as ctx:
            _validate_lib({"backend": {"external": {"nope": True}}})
        self.assertIn("nope", str(ctx.exception))

    def test_validation_rejects_a_non_boolean(self):
        from perf.bench import _validate_lib

        with self.assertRaises(ValueError) as ctx:
            _validate_lib({"backend": {"external": {"stdout": 1.5}}})
        self.assertIn("stdout", str(ctx.exception))

    def test_validation_accepts_the_booleans(self):
        from perf.bench import _validate_lib

        _validate_lib(
            {"backend": {"external": {"lib": False, "stdout": False, "stderr": True}}}
        )

    def test_a_faked_stream_keeps_what_libc_buffered(self):

        from perf.bench import _fake_output

        before = os.dup(1)
        try:
            with _fake_output({"backend": {"external": {"stdout": False}}}):
                os.write(1, b"perf-should-not-see-this\n")
                with tempfile.TemporaryFile() as sink:
                    os.dup2(sink.fileno(), 1)
                    os.write(1, b"perf-discards-this\n")
        finally:
            os.dup2(before, 1)
            os.close(before)


class TestIfuncSymbols(unittest.TestCase):
    def test_ifuncs_are_functions(self):
        from perf.info import _FUNCTION_TYPES, _is_function_type

        self.assertIn("STT_FUNC", _FUNCTION_TYPES)
        self.assertIn("STT_GNU_IFUNC", _FUNCTION_TYPES)
        self.assertIn("STT_LOOS", _FUNCTION_TYPES)
        self.assertTrue(_is_function_type("STT_GNU_IFUNC"))
        self.assertTrue(_is_function_type("STT_LOOS"))
        self.assertFalse(_is_function_type("STT_OBJECT"))

    def test_libc_ifuncs_resolve_to_the_installed_ones(self):

        libc = None
        for path in ("/lib/x86_64-linux-gnu/libc.so.6", "/lib64/libc.so.6"):
            if os.path.exists(path):
                libc = path
                break
        if libc is None:
            self.skipTest("no libc.so.6")
        names = {name for name, _v, _s in _ifunc_symbols(libc)}
        self.assertIn("strlen", names)
        self.assertIn("memcpy", names)


HAVE_GCC = shutil.which("gcc") is not None


def _build(tmp, flags, name="a.out"):
    source = Path(tmp) / "a.c"
    target = Path(tmp) / name
    source.write_text(
        "__attribute__((noinline)) int hot(int n){int s=0;"
        "for(int i=0;i<n;i++)s+=i;return s;}\n"
        "__attribute__((noinline)) int cold(int n){return n+1;}\n"
        "int main(void){return hot(3)+cold(2);}\n"
    )
    result = subprocess.run(
        ["gcc", *flags, str(source), "-o", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    return str(target)


def _segments(path):
    with open(path, "rb") as fh:
        elf = ELFFile(fh)
        return [
            SimpleNamespace(
                type=seg.header.p_type,
                vaddr=seg.header.p_vaddr,
                memsize=seg.header.p_memsz,
                filesize=seg.header.p_filesz,
                offset=seg.header.p_offset,
            )
            for seg in elf.iter_segments()
        ]


class TestMapElfPaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAVE_GCC:
            raise unittest.SkipTest("gcc unavailable")
        cls.tmp = tempfile.mkdtemp()
        cls.pie = _build(cls.tmp, ["-O0", "-fPIE", "-pie"], "pie")
        cls.nopie = _build(cls.tmp, ["-O0", "-fno-pie", "-no-pie"], "nopie")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def _elf(self, path, base=0, segments=None):
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(
            main_object=SimpleNamespace(
                binary=path,
                mapped_base=base,
                segments=segments if segments is not None else _segments(path),
            )
        )
        obj.mapped_regions = []
        obj.requested = None
        self.addCleanup(lambda o=obj: o.mapped_regions.clear())
        return obj

    def _map(self, obj, results=None):
        buffers = []
        calls = []

        def fake_mmap(hint, size, prot, flags, fd, offset):
            calls.append((hint, size, flags))
            if results is not None and len(calls) <= len(results):
                value = results[len(calls) - 1]
                if value == -1:
                    return ctypes.c_void_p(-1).value
                return value
            buffer = ctypes.create_string_buffer(size)
            buffers.append(buffer)
            return ctypes.addressof(buffer)

        patches = [
            patch.object(Elf, "mmap", side_effect=fake_mmap),
            patch.object(Elf, "load_dependencies"),
            patch.object(Elf, "apply_relocations"),
            patch.object(Elf, "resolve_ifuncs"),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return obj.map_elf(), calls

    def test_pie_image_is_mapped_at_the_preferred_base(self):
        obj = self._elf(self.pie, base=0x10000000)
        with patch("perf.exec._live_overlap", return_value=None):
            mapped, calls = self._map(obj)
        self.assertIs(mapped, obj)
        self.assertTrue(obj.is_pie)
        self.assertGreater(obj.runtime_base, 0)
        self.assertEqual(len(obj.mapped_regions), 1)
        self.assertTrue(calls[0][2] & 0x100000)

    def test_pie_falls_back_when_the_fixed_mapping_fails(self):
        obj = self._elf(self.pie, base=0x10000000)
        with patch("perf.exec._live_overlap", return_value=None):
            self._map(obj, results=[-1])
        self.assertGreater(obj.runtime_base, 0)
        self.assertEqual(len(obj.mapped_regions), 1)

    def test_pie_reports_mapping_failures(self):
        obj = self._elf(self.pie, base=0x10000000)
        with patch("perf.exec._live_overlap", return_value=None):
            with self.assertRaises(OSError):
                self._map(obj, results=[-1, -1])

    def test_non_pie_image_uses_its_linked_address(self):
        obj = self._elf(self.nopie)
        with patch("perf.exec._live_overlap", return_value=None) as overlap:
            self._map(obj)
        self.assertFalse(obj.is_pie)
        self.assertGreater(obj.runtime_base, 0)
        self.assertGreaterEqual(overlap.call_count, 1)

    def test_non_pie_overlap_is_reported_with_resolved_name(self):
        obj = self._elf(self.nopie)
        obj.requested = "alias"
        with patch("perf.exec._live_overlap", return_value=(0x400000, 0x401000)):
            with self.assertRaises(ValueError) as ctx:
                self._map(obj)
        self.assertIn("cannot map", str(ctx.exception))
        self.assertIn("resolved from", str(ctx.exception))

    def test_missing_load_segments_are_rejected(self):
        obj = self._elf(self.pie, base=0x10000000, segments=[])
        with self.assertRaises(ValueError) as ctx:
            self._map(obj)
        self.assertIn("No PT_LOAD", str(ctx.exception))

    def test_segment_offset_variants_and_bss_are_handled(self):
        segments = [
            SimpleNamespace(
                type="PT_LOAD", vaddr=0x0, memsize=0x20, filesize=4, offset=0
            ),
            SimpleNamespace(
                header=SimpleNamespace(p_type="PT_LOAD", p_offset=0),
                vaddr=0x1000,
                memsize=0x30,
                filesize=4,
            ),
            SimpleNamespace(type="PT_LOAD", vaddr=0x2000, memsize=0x40, filesize=4),
            SimpleNamespace(
                type="PT_NOTE", vaddr=0x3000, memsize=0x10, filesize=4, offset=0
            ),
        ]
        obj = self._elf(self.pie, base=0x10000000, segments=segments)
        with patch("perf.exec._live_overlap", return_value=None):
            self._map(obj)
        self.assertGreater(obj.runtime_base, 0)
        self.assertEqual(obj.mapped_regions[0][1], 0x3000)

    def test_non_loadable_before_loadable_segments_are_skipped(self):
        segments = [
            SimpleNamespace(
                type="PT_NOTE", vaddr=0x0, memsize=0x10, filesize=4, offset=0
            ),
            SimpleNamespace(
                type="PT_LOAD", vaddr=0x1000, memsize=0x10, filesize=4, offset=0
            ),
        ]
        obj = self._elf(self.pie, base=0x10000000, segments=segments)
        with patch("perf.exec._live_overlap", return_value=None):
            self._map(obj)
        self.assertEqual(obj.start, 0x1000)


class TestElfRelocationKinds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAVE_GCC:
            raise unittest.SkipTest("gcc unavailable")

    def test_relr_relative_pointers_are_applied(self):
        import angr

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "relr.c"
            target = Path(tmp) / "relr"
            source.write_text(
                "int value = 123;\n"
                "int *ptr = &value;\n"
                "__attribute__((noinline)) int getp(void){\n"
                '  asm volatile("" ::: "memory"); return *ptr;\n'
                "}\n"
                "int main(void){ return getp(); }\n"
            )
            result = subprocess.run(
                [
                    "gcc",
                    "-O2",
                    "-fPIE",
                    "-pie",
                    "-Wl,-z,pack-relative-relocs",
                    str(source),
                    "-o",
                    str(target),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode != 0:
                self.skipTest("gcc does not support -z pack-relative-relocs")
            with open(target, "rb") as fh:
                has_relr = any(
                    section.header["sh_type"] in (19, "SHT_RELR")
                    for section in ELFFile(fh).iter_sections()
                )
            if not has_relr:
                self.skipTest("linker did not emit a RELR section")
            project = angr.Project(
                str(target), auto_load_libs=False, load_debug_info=False
            )
            elf = Elf(project.loader)
            try:
                elf.map_elf()
                pointer = elf.get_symbol("ptr")
                value = elf.get_symbol("value")
                self.assertEqual(ctypes.c_uint64.from_address(pointer).value, value)
            finally:
                elf.close()

    def test_static_pie_is_an_executable_not_a_shared_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "staticpie.c"
            target = Path(tmp) / "staticpie"
            source.write_text("int main(void){ return 0; }\n")
            result = subprocess.run(
                ["gcc", "-O2", "-static-pie", str(source), "-o", str(target)],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode != 0:
                self.skipTest("gcc cannot build static PIE")
            self.assertFalse(is_shared_library(str(target)))


class TestElfClosePaths(unittest.TestCase):
    def test_exit_and_del_swallow_close_errors(self):
        obj = Elf.__new__(Elf)
        obj.close = MagicMock(side_effect=RuntimeError("boom"))
        self.assertFalse(obj.__exit__(None, None, None))
        obj.__del__()  # pylint: disable=unnecessary-dunder-call
        self.assertEqual(obj.close.call_count, 2)

    def test_mapped_region_reset_failure_is_ignored(self):
        class BadElf(Elf):
            _fail = False

            def __setattr__(self, name, value):
                if name == "mapped_regions":
                    raise RuntimeError("frozen")
                object.__setattr__(self, name, value)

        obj = BadElf.__new__(BadElf)
        object.__setattr__(obj, "mapped_regions", [(0x1000, 0x10)])
        self.addCleanup(object.__setattr__, obj, "mapped_regions", [])
        with patch.object(Elf, "munmap"):
            obj.close()

    def test_munmap_and_broken_entries_are_ignored(self):
        obj = Elf.__new__(Elf)

        class Broken:
            def __int__(self):
                raise ValueError("bad")

            @property
            def value(self):
                raise RuntimeError("bad value")

        obj.mapped_regions = [(0x1000, 0x1000), (Broken(), Broken())]
        with patch.object(Elf, "munmap", side_effect=RuntimeError("cannot unmap")):
            obj.close()
        self.assertEqual(obj.mapped_regions, [])

    def test_state_reset_failures_are_ignored(self):
        class BadElf(Elf):
            _fail = False

            def __setattr__(self, name, value):
                if getattr(self, "_fail", False) and name != "mapped_regions":
                    raise RuntimeError(name)
                object.__setattr__(self, name, value)

        obj = BadElf.__new__(BadElf)
        obj.mapped_regions = []
        obj._fail = True
        obj.close()


class TestRandomizeLayoutPaths(unittest.TestCase):
    def _elf(self):
        obj = Elf.__new__(Elf)
        obj.runtime_base = 0x1000
        obj.is_pie = False
        obj.loader = SimpleNamespace(main_object=SimpleNamespace(mapped_base=0x400000))
        obj.moved_functions = {}
        obj.layout_names = {}
        obj.mapped_regions = []
        self.addCleanup(lambda o=obj: o.mapped_regions.clear())
        obj.arch = SimpleNamespace(
            disassembler=lambda: SimpleNamespace(detail=True),
            layout_hazard=lambda *args, **kwargs: False,
            _FILL_BYTE=0x90,
            _BRANCH_REACH=1 << 31,
        )
        obj._text_range = lambda: (0x1000, 0x2000)
        obj.segment_runtime_ranges = lambda: [(0x1000, 0x1000, 0x401000, "X")]
        obj.runtime_addr = lambda addr: int(addr) + 0x400000
        obj.read_memory = lambda addr, size: b"\x90" * size
        obj.write_memory = lambda addr, data: None
        obj.mmap = lambda *args, **kwargs: 0x900000
        obj._relocate_blob = lambda code, _fs, _new_base, _reloc_map, md, orig: code
        return obj

    def _run(self, obj, funcs, **kwargs):
        with (
            patch("perf.exec.ctypes.memset"),
            patch("perf.exec.random.Random.randrange", return_value=0),
        ):
            return obj.randomize_layout(funcs, **kwargs)

    def test_bad_mapped_base_is_tolerated(self):
        obj = self._elf()

        class Loader:
            @property
            def main_object(self):
                return SimpleNamespace(mapped_base=None)

        obj.loader = Loader()
        funcs = {"f": (0x1000, 0x1010)}
        self.assertIn("f", self._run(obj, funcs))

    def test_invalid_and_empty_bounds_are_dropped(self):
        obj = self._elf()
        self.assertEqual(
            self._run(
                obj,
                {"bad": ("x", 1), "empty": (0x1000, 0x1000), "short": (0x1100,)},
            ),
            {},
        )

    def test_text_range_filters_outside_functions(self):
        obj = self._elf()
        funcs = {"in": (0x1000, 0x1010), "out": (0x3000, 0x3010)}
        self.assertEqual(set(self._run(obj, funcs)), {"in"})

    def test_executable_segment_range_is_used_without_text(self):
        obj = self._elf()
        obj._text_range = lambda: None
        obj.segment_runtime_ranges = lambda: [(0x1000, 0x1000, 0x401000, "R")]
        self.assertEqual(self._run(obj, {"f": (0x1000, 0x1010)}), {})
        obj.segment_runtime_ranges = lambda: [(0x1000, 0x1000, 0x401000, "RX")]
        self.assertEqual(set(self._run(obj, {"f": (0x1000, 0x1010)})), {"f"})

    def test_read_errors_and_hazards_skip_functions(self):
        obj = self._elf()
        obj.read_memory = MagicMock(side_effect=OSError("unreadable"))
        self.assertEqual(self._run(obj, {"f": (0x1000, 0x1010)}), {})
        obj = self._elf()
        obj.arch.layout_hazard = lambda *args, **kwargs: True
        self.assertEqual(self._run(obj, {"f": (0x1000, 0x1010)}), {})

    def test_jump_table_functions_are_not_moved(self):
        from perf.arch import x86_64

        obj = self._elf()
        obj.arch.has_jump_table = x86_64.has_jump_table
        blobs = {
            0x401000: b"\x90" * 16,
            0x401010: b"\xff\x24\xc5\x00\x00\x00\x00" + b"\x90" * 9,
        }

        def read_memory(addr, size):
            for base, blob in blobs.items():
                if base <= addr < base + len(blob):
                    off = addr - base
                    return bytes(blob[off : off + size])
            raise OSError("unreadable")

        obj.read_memory = read_memory
        funcs = {"plain": (0x1000, 0x1010), "tabled": (0x1010, 0x1020)}
        out = self._run(obj, funcs)
        self.assertIn("plain", out)
        self.assertNotIn("tabled", out)

    def test_candidate_mapping_retries_until_the_hint_matches(self):
        obj = self._elf()
        calls = []

        def mmap(hint, *args, **kwargs):
            calls.append(hint)
            if len(calls) == 1:
                return hint + 0x1000
            return hint

        obj.mmap = mmap
        self.assertIn("f", self._run(obj, {"f": (0x1000, 0x1010)}))
        self.assertGreaterEqual(len(calls), 2)

    def test_fallback_mapping_is_used_when_candidates_fail(self):
        obj = self._elf()
        calls = []

        def mmap(hint, *args, **kwargs):
            calls.append(hint)
            if hint:
                return ctypes.c_void_p(-1).value
            return 0x900000

        obj.mmap = mmap
        self.assertIn("f", self._run(obj, {"f": (0x1000, 0x1010)}))
        self.assertEqual(calls[-1], 0)

    def test_total_mapping_failure_raises(self):
        obj = self._elf()
        obj.mmap = lambda *args, **kwargs: ctypes.c_void_p(-1).value
        with self.assertRaises(OSError):
            self._run(obj, {"f": (0x1000, 0x1010)})

    def test_unrelocatable_functions_are_retried_without_them(self):
        obj = self._elf()
        attempted = []

        def relocate(code, fs, *args, **kwargs):
            attempted.append(fs)
            if fs == 0x1000 and attempted.count(0x1000) == 1:
                raise _Unrelocatable()
            return code

        obj._relocate_blob = relocate
        funcs = {"a": (0x1000, 0x1010), "b": (0x1100, 0x1110)}
        names = self._run(obj, funcs)
        self.assertNotIn("a", names)
        self.assertIn("b", names)
        self.assertNotIn(0x1000, obj.moved_functions)

    def test_duplicate_ranges_keep_every_name(self):
        obj = self._elf()
        funcs = {"a": (0x1000, 0x1010), "b": (0x1000, 0x1010)}
        names = self._run(obj, funcs)
        self.assertEqual(set(names), {"a", "b"})


class TestRelocateBlobPaths(unittest.TestCase):
    class Arch:
        _POINTER_SIZE = 8

        class Unrelocatable(Exception):
            pass

        def relocate_code(self, code, *args, **kwargs):
            return code

        def pack_pointer(self, value):
            return struct.pack("<Q", int(value))

    def _elf(self, relocs):
        obj = Elf.__new__(Elf)
        obj.arch = self.Arch()
        obj.applied_relocs = relocs
        obj.runtime_addr = lambda addr: int(addr) + 0x2000
        return obj

    def test_relative_absolute_and_skipped_relocations(self):
        relocs = [
            {"offset": 0, "type": ElfConst.R_X86_64_RELATIVE, "addend": 0x1000},
            {
                "offset": 8,
                "type": ElfConst.R_X86_64_64,
                "value": 0x100,
                "addend": 2,
                "undef": False,
            },
            {
                "offset": 16,
                "type": ElfConst.R_X86_64_GLOB_DAT,
                "value": 0x100,
                "addend": 0,
                "undef": True,
            },
            {"offset": 24, "type": ElfConst.R_X86_64_COPY, "addend": 0},
        ]
        obj = self._elf(relocs)
        out = obj._relocate_blob(
            b"\x00" * 32, 0, 0x900000, {0x1000: (0x1010, 0x800000)}, MagicMock(), 0
        )
        self.assertEqual(struct.unpack_from("<Q", out, 0)[0], 0x800000)
        self.assertEqual(struct.unpack_from("<Q", out, 8)[0], 0x2102)
        self.assertEqual(out[16:24], b"\x00" * 8)
        self.assertEqual(out[24:32], b"\x00" * 8)

    def test_out_of_range_relocations_are_ignored(self):
        relocs = [{"offset": 40, "type": ElfConst.R_X86_64_RELATIVE, "addend": 0}]
        obj = self._elf(relocs)
        self.assertEqual(
            obj._relocate_blob(b"\x00" * 32, 0, 0x900000, {}, MagicMock(), 0),
            b"\x00" * 32,
        )

    def test_arch_unrelocatable_is_converted(self):
        obj = self._elf([])

        def relocate(*args, **kwargs):
            raise self.Arch.Unrelocatable()

        obj.arch.relocate_code = relocate
        with self.assertRaises(_Unrelocatable):
            obj._relocate_blob(b"\x00", 0, 0x900000, {}, MagicMock(), 0)

    def test_value_errors_become_unrelocatable(self):
        obj = self._elf(
            [{"offset": 0, "type": ElfConst.R_X86_64_RELATIVE, "addend": 0x1000}]
        )
        obj.runtime_addr = MagicMock(side_effect=ValueError("outside"))
        with self.assertRaises(_Unrelocatable):
            obj._relocate_blob(b"\x00" * 8, 0, 0x900000, {}, MagicMock(), 0)


class TestExecHelperPaths(unittest.TestCase):
    def test_disable_aslr_failure_is_ignored(self):
        with patch.object(Elf.libc, "personality", side_effect=RuntimeError("no")):
            Elf._disable_aslr()

    def test_resolve_ifunc_at_uses_external_then_resolver(self):
        obj = Elf.__new__(Elf)
        obj.ifunc_names = lambda: {1: "strlen"}
        with patch("perf.exec._resolve_external", return_value=0x1234):
            self.assertEqual(obj._resolve_ifunc_at(1, 0x2000), 0x1234)
        with patch("perf.exec._resolve_external", return_value=None):
            self.assertEqual(obj._resolve_ifunc_at(1, 0x2000), 0x2000)

    def test_apply_copy_uses_the_pointer_size_for_bad_sizes(self):
        obj = Elf.__new__(Elf)
        obj.arch = SimpleNamespace(_POINTER_SIZE=8)
        place = ctypes.create_string_buffer(b"\x00" * 8)
        source = ctypes.create_string_buffer(b"ABCDEFGH")
        sym = SimpleNamespace(name="obj", entry={"st_size": "bad"})
        with patch(
            "perf.exec._resolve_external", return_value=ctypes.addressof(source)
        ):
            obj._apply_copy(ctypes.addressof(place), sym)
        self.assertEqual(place.raw[:8], b"ABCDEFGH")

    def test_offset_to_vaddr_skips_bad_segments(self):
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(
            main_object=SimpleNamespace(
                segments=[
                    SimpleNamespace(offset="bad", vaddr=0, filesize=0),
                    SimpleNamespace(offset=0x100, vaddr=0x401000, filesize=0x100),
                ],
                mapped_base=0x400000,
            )
        )
        obj.is_pie = True
        self.assertEqual(obj._offset_to_vaddr(0x150), 0x1050)

    def test_text_range_without_a_text_section(self):
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(
            main_object=SimpleNamespace(binary="/proc/self/exe")
        )
        fake = MagicMock()
        fake.get_section_by_name.return_value = None
        with patch("perf.exec.ELFFile", return_value=fake):
            self.assertIsNone(obj._text_range())

    def test_write_perf_map_closes_the_descriptor_on_failure(self):
        with (
            patch("perf.exec.os.open", return_value=99),
            patch("perf.exec.os.fdopen", side_effect=OSError("no")),
            patch("perf.exec.os.close") as close,
        ):
            with self.assertRaises(OSError):
                write_perf_map([(1, 2, "x")], path="/tmp/perf-test.map")
        close.assert_called_once_with(99)

    def test_write_perf_map_does_not_close_a_written_descriptor_twice(self):
        class _BrokenFile:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def write(self, _data):
                raise OSError("disk full")

        with (
            patch("perf.exec.os.open", return_value=99),
            patch("perf.exec.os.fdopen", return_value=_BrokenFile()),
            patch("perf.exec.os.close") as close,
        ):
            with self.assertRaises(OSError):
                write_perf_map([(1, 2, "x")], path="/tmp/perf-test.map")
        close.assert_not_called()

    def test_needs_link_failures_are_false(self):
        from perf.exec import needs_link

        with (
            patch("perf.exec.is_relocatable", side_effect=RuntimeError("bad")),
            patch("perf.exec.is_archive") as archive,
        ):
            self.assertFalse(needs_link("/tmp/x"))
        archive.assert_not_called()

    def test_exec_links_are_bounded(self):
        import perf.exec as exec_mod

        saved = dict(exec_mod._EXEC_LINKS)
        self.addCleanup(exec_mod._EXEC_LINKS.update, saved)
        exec_mod._EXEC_LINKS.clear()
        for i in range(exec_mod._EXEC_LINKS_MAX):
            exec_mod._EXEC_LINKS[str(i)] = (i, str(i))
        exec_mod._exec_links_store("last", 1, "value")
        self.assertEqual(exec_mod._EXEC_LINKS, {"last": (1, "value")})

    def test_resolve_exec_caches_assembly_and_linked_objects(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        source = os.path.join(directory, "g.s")
        with open(source, "w", encoding="utf-8") as fh:
            fh.write("ret\n")
        self.assertEqual(resolve_exec(source), source)
        self.assertEqual(resolve_exec(source), source)
        with (
            patch("perf.exec.needs_link", return_value=True),
            patch("perf.exec.link_object", return_value="/tmp/linked"),
        ):
            self.assertEqual(resolve_exec("/tmp/input.o"), "/tmp/linked")

    def test_shared_libraries_are_listed_and_cached(self):
        libc = next(
            (
                path
                for path in ("/lib/x86_64-linux-gnu/libc.so.6", "/lib64/libc.so.6")
                if os.path.exists(path)
            ),
            None,
        )
        if libc is None:
            self.skipTest("no libc")
        self.assertTrue(shared_libraries(libc))
        self.assertEqual(shared_libraries("/nonexistent/perf-lib.so"), [])
        import perf.exec as exec_mod

        saved = dict(exec_mod._SHARED_LIBS)
        self.addCleanup(exec_mod._SHARED_LIBS.update, saved)
        exec_mod._SHARED_LIBS.clear()
        handle = object()
        with patch("perf.exec._dlopen", return_value=handle) as dlopen:
            self.assertEqual(exec_mod.load_shared_libraries([libc]), {libc: handle})
            self.assertEqual(exec_mod.load_shared_libraries([libc]), {libc: handle})
        self.assertEqual(dlopen.call_count, 1)

    def test_initializers_read_init_and_init_array(self):
        data = b"\x00" * 64 + struct.pack("<Q", 0x401234) + b"\x00" * 8
        dynamic = MagicMock()
        dynamic.iter_tags.return_value = [
            SimpleNamespace(entry=SimpleNamespace(d_tag="DT_INIT", d_val=0x401000)),
            SimpleNamespace(entry=SimpleNamespace(d_tag="DT_INIT_ARRAY", d_val=0x100)),
            SimpleNamespace(entry=SimpleNamespace(d_tag="DT_INIT_ARRAYSZ", d_val=8)),
        ]
        section = {"sh_addr": 0x100, "sh_entsize": 8}
        elf = MagicMock()
        elf.get_section_by_name.side_effect = {
            ".dynamic": dynamic,
            ".init_array": section,
        }.get
        arch = SimpleNamespace(_POINTER_SIZE=8, unpack_pointer=lambda _d, off: 0x401234)
        fd, path = tempfile.mkstemp()
        os.write(fd, data)
        os.close(fd)
        self.addCleanup(os.remove, path)
        with (
            patch("perf.exec.ELFFile", return_value=elf),
            patch("perf.exec.get_arch", return_value=arch),
            patch("perf.exec._vaddr_to_offset", return_value=64),
        ):
            self.assertEqual(initializers(path), [0x401000, 0x401234])

    def test_ifunc_symbols_filter_bad_entries_and_duplicates(self):
        def symbol(name, typ, shndx="1", value=0x1000, size=8, bad=False):
            if bad:
                return SimpleNamespace(entry={})
            return SimpleNamespace(
                name=name,
                entry={
                    "st_info": {"type": typ},
                    "st_shndx": shndx,
                    "st_value": value,
                    "st_size": size,
                },
            )

        symbols = [
            symbol("bad", "STT_GNU_IFUNC", bad=True),
            symbol("obj", "STT_OBJECT"),
            symbol("undef", "STT_GNU_IFUNC", shndx="SHN_UNDEF"),
            symbol("", "STT_GNU_IFUNC"),
            symbol("zero", "STT_GNU_IFUNC", size=0),
            symbol("ok", "STT_LOOS", value=0x2000),
            symbol("ok", "STT_LOOS", value=0x2000),
        ]
        section = SimpleNamespace(iter_symbols=lambda: iter(symbols))
        elf = MagicMock()
        elf.get_section_by_name.return_value = section
        fd, path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.remove, path)
        _IFUNC_CACHE.clear()
        self.addCleanup(_IFUNC_CACHE.clear)
        with patch("perf.exec.ELFFile", return_value=elf):
            self.assertEqual(_ifunc_symbols(path), [("ok", 0x2000, 8)])

    def test_symtab_values_swallow_read_errors(self):
        _SYMTAB_CACHE.clear()
        self.addCleanup(_SYMTAB_CACHE.clear)
        with patch("perf.exec.ELFFile", side_effect=OSError("bad")):
            self.assertEqual(_symtab_values("/tmp/blocks"), ({}, {}))

    def test_output_sink_handles_open_and_restore_failures(self):
        import perf.exec as exec_mod

        with (
            patch.object(exec_mod.os, "dup", return_value=99),
            patch.object(exec_mod.os, "open", side_effect=OSError("no")),
            patch.object(exec_mod.os, "close", side_effect=OSError("no")),
        ):
            with exec_mod._output_sink([1]):
                pass
        with (
            patch.object(exec_mod.os, "dup", return_value=99),
            patch.object(exec_mod.os, "open", return_value=98),
            patch.object(exec_mod.os, "dup2", side_effect=[None, OSError("no")]),
            patch.object(exec_mod.os, "close", side_effect=[None, OSError("no")]),
            patch.object(exec_mod, "_discard_output"),
        ):
            with exec_mod._output_sink([1]):
                pass


if __name__ == "__main__":
    unittest.main()


class TestLinkObjectUnit(unittest.TestCase):
    def setUp(self):
        from perf import exec as exec_mod

        self.exec_mod = exec_mod
        self._calls = []
        self._before = set(exec_mod._OBJ_LINK_DEPS)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for d in set(self.exec_mod._OBJ_LINK_DEPS) - self._before:
            shutil.rmtree(d, ignore_errors=True)
        self.exec_mod._OBJ_LINK_DEPS[:] = [
            d for d in self.exec_mod._OBJ_LINK_DEPS if d in self._before
        ]

    def _run(self, path, *, archive=False, compilers=(("cc",),), outcomes=None):
        if outcomes is None:
            outcomes = [(0, "")]

        def fake_run(cmd, **kwargs):
            outcome = outcomes[min(len(self._calls), len(outcomes) - 1)]
            self._calls.append(list(cmd))
            if outcome[0] == 0:
                out = cmd[cmd.index("-o") + 1]
                Path(out).write_text("", encoding="utf-8")
            return SimpleNamespace(returncode=outcome[0], stderr=outcome[1])

        self._calls.clear()
        with (
            patch.object(self.exec_mod, "needs_link", return_value=True),
            patch.object(self.exec_mod, "is_archive", return_value=archive),
            patch.object(
                self.exec_mod,
                "_candidate_compilers",
                return_value=[list(c) for c in compilers],
            ),
            patch.object(self.exec_mod.subprocess, "run", side_effect=fake_run),
        ):
            return self.exec_mod.link_object(path)

    def test_not_relocatable_is_returned_unchanged(self):
        with patch.object(self.exec_mod, "needs_link", return_value=False):
            self.assertEqual(self.exec_mod.link_object("/tmp/a.out"), "/tmp/a.out")

    def test_archive_uses_whole_archive(self):
        out = self._run("/tmp/lib.a", archive=True)
        self.assertTrue(os.path.exists(out))
        self.assertTrue(any("whole-archive" in arg for arg in self._calls[0]))
        self.assertIn("/tmp/lib.a", self._calls[0])

    def test_plain_object_is_linked_without_archive_flags(self):
        out = self._run("/tmp/lib.o")
        self.assertTrue(os.path.exists(out))
        self.assertNotIn("--whole-archive", self._calls[0])

    def test_tries_the_next_compiler_after_a_failure(self):
        out = self._run(
            "/tmp/lib.o",
            compilers=(("bad",), ("good",)),
            outcomes=[(1, "pie"), (1, "no-pie"), (0, "")],
        )
        self.assertTrue(os.path.exists(out))
        self.assertEqual(len(self._calls), 3)
        self.assertEqual(self._calls[0][0], "bad")
        self.assertEqual(self._calls[1][0], "bad")
        self.assertEqual(self._calls[2][0], "good")

    def test_pie_and_non_pie_are_both_tried(self):
        self._run("/tmp/lib.o", outcomes=[(1, "pie"), (0, "")])
        flags = [arg for cmd in self._calls for arg in cmd]
        self.assertIn("-pie", flags)
        self.assertIn("-fno-pie", flags)

    def test_all_failures_report_the_last_error(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._run("/tmp/lib.o", outcomes=[(1, "first"), (1, "last")])
        self.assertIn("last", str(ctx.exception))

    def test_no_compiler_is_an_error(self):
        with (
            patch.object(self.exec_mod, "needs_link", return_value=True),
            patch.object(self.exec_mod, "_candidate_compilers", return_value=[]),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                self.exec_mod.link_object("/tmp/lib.o")
        self.assertIn("no compiler", str(ctx.exception))

    def test_link_name_edges(self):
        self.assertEqual(self.exec_mod._link_name("/tmp/a.o"), "a.o")
        self.assertEqual(self.exec_mod._link_name(""), "perf-linked")
        self.assertEqual(self.exec_mod._link_name("."), "perf-linked")


class TestSharedLibraryDetectionUnit(unittest.TestCase):
    def _check(self, header, sections, expected):
        elf = MagicMock()
        elf.header = {"e_type": header}
        elf.get_section_by_name.side_effect = sections.get
        with (
            patch("builtins.open", MagicMock()),
            patch.object(self.exec_mod, "ELFFile", return_value=elf),
        ):
            self.assertEqual(self.exec_mod.is_shared_library("/tmp/x"), expected)

    def setUp(self):
        from perf import exec as exec_mod

        self.exec_mod = exec_mod

    def test_soname_marks_a_library(self):
        dynamic = MagicMock()
        dynamic.iter_tags.return_value = [
            SimpleNamespace(entry=SimpleNamespace(d_tag="DT_SONAME"))
        ]
        self._check("ET_DYN", {".dynamic": dynamic}, True)

    def test_dyn_without_interp_is_a_library(self):
        dynamic = MagicMock()
        dynamic.iter_tags.return_value = []
        self._check("ET_DYN", {".dynamic": dynamic}, True)

    def test_dyn_with_interp_is_an_executable(self):
        dynamic = MagicMock()
        dynamic.iter_tags.return_value = []
        self._check("ET_DYN", {".dynamic": dynamic, ".interp": MagicMock()}, False)

    def test_non_dyn_is_not_a_library(self):
        self._check("ET_EXEC", {}, False)

    def test_missing_dynamic_is_not_a_library(self):
        self._check("ET_DYN", {}, False)

    def test_unreadable_file_is_not_a_library(self):
        with patch("builtins.open", side_effect=OSError("no")):
            self.assertFalse(self.exec_mod.is_shared_library("/tmp/nope"))


class TestElfRelocationsUnit(unittest.TestCase):
    def setUp(self):
        from perf import exec as exec_mod

        self.exec_mod = exec_mod
        self.elf_cls = Elf

    def _elf(self):
        obj = self.elf_cls.__new__(self.elf_cls)
        obj.applied_relocs = []
        obj.initializers_done = False
        obj.ran_initializers = []
        obj.loader = SimpleNamespace(main_object=SimpleNamespace(binary="/tmp/lib.so"))
        return obj

    def test_relocated_addresses_uses_applied_relocations(self):
        obj = self._elf()
        obj.applied_relocs = [{"offset": 0x100}, {"offset": 0x200}]
        obj.runtime_addr = lambda addr: addr + 0x1000
        self.assertEqual(obj.relocated_addresses(), {0x1100, 0x1200})

    def test_relocated_addresses_skips_bad_records(self):
        obj = self._elf()
        obj.applied_relocs = [{}, {"offset": "bad"}, {"offset": 1}]
        obj.runtime_addr = lambda addr: addr + 1
        self.assertEqual(obj.relocated_addresses(), {2})
        obj.applied_relocs = None
        self.assertEqual(obj.relocated_addresses(), set())

    def test_initializers_are_not_run_for_a_library(self):
        obj = self._elf()
        obj.initializers = MagicMock()
        with patch.object(self.exec_mod, "is_shared_library", return_value=True):
            self.assertEqual(obj.run_initializers(), [])
        obj.initializers.assert_not_called()

    def test_initializers_run_once_and_cache(self):
        obj = self._elf()
        obj.initializers = MagicMock(return_value=[0x1000, 0x2000])
        obj.runtime_addr = lambda addr: addr + 1
        with (
            patch.object(self.exec_mod, "is_shared_library", return_value=False),
            patch.object(self.exec_mod, "call_native") as call,
        ):
            self.assertEqual(obj.run_initializers(), [0x1001, 0x2001])
            self.assertEqual(obj.run_initializers(), [0x1001, 0x2001])
        self.assertEqual(call.call_count, 2)

    def test_initializer_failure_is_reported_and_not_cached(self):
        import io
        from contextlib import redirect_stderr

        obj = self._elf()
        obj.initializers = MagicMock(return_value=[0x1000])
        obj.runtime_addr = lambda addr: addr
        err = io.StringIO()
        with (
            patch.object(self.exec_mod, "is_shared_library", return_value=False),
            patch.object(
                self.exec_mod, "call_native", side_effect=RuntimeError("boom")
            ),
            redirect_stderr(err),
        ):
            self.assertEqual(obj.run_initializers(), [])
        self.assertIn("boom", err.getvalue())
        self.assertEqual(obj.ran_initializers, [])

    def test_live_overlap_detects_intersections(self):
        with patch.object(
            self.exec_mod, "_live_ranges", return_value=[(0x1000, 0x3000)]
        ):
            self.assertEqual(
                self.exec_mod._live_overlap(0x2000, 0x100), (0x1000, 0x3000)
            )
            self.assertEqual(
                self.exec_mod._live_overlap(0x2F00, 0x200), (0x1000, 0x3000)
            )
            self.assertIsNone(self.exec_mod._live_overlap(0x3000, 0x100))
            self.assertIsNone(self.exec_mod._live_overlap(0x0, 0x1000))


class TestProcessStackLayout(unittest.TestCase):
    def _elf(self, stack_top=0x700000, stack_base=0x600000):
        from perf.arch import x86_64

        obj = Elf.__new__(Elf)
        obj.arch = x86_64
        obj.stack_top = stack_top
        obj.stack_base = stack_base
        obj.memory = {}
        obj.auxv = lambda: [(3, 0x5000), (0, 0)]

        def write(addr, data):
            if isinstance(data, str):
                data = data.encode()
            for i, byte in enumerate(data):
                obj.memory[int(addr) + i] = byte

        obj.write_memory = write
        return obj

    def _read(self, obj, addr, size):
        return bytes(obj.memory[addr + i] for i in range(size))

    def test_argc_and_vectors_are_written(self):
        obj = self._elf()
        frame = obj.setup_argv(["prog", "one"], ["A=1"])
        self.assertEqual(frame["argc"], 2)
        self.assertEqual(frame["sp"] % 16, 8)
        self.assertEqual(frame["argv"], frame["sp"] + 8)
        self.assertEqual(frame["envp"], frame["sp"] + 32)
        self.assertEqual(frame["auxv"], frame["sp"] + 48)
        self.assertEqual(self._read(obj, frame["sp"], 8), (2).to_bytes(8, "little"))
        self.assertEqual(
            self._read(obj, frame["argv"], 8), (frame["strings"]).to_bytes(8, "little")
        )
        self.assertEqual(
            self._read(obj, frame["envp"], 8),
            (frame["strings"] + 9).to_bytes(8, "little"),
        )
        self.assertEqual(self._read(obj, frame["strings"], 5), b"prog\0")
        self.assertEqual(self._read(obj, frame["strings"] + 5, 4), b"one\0")
        self.assertEqual(self._read(obj, frame["strings"] + 9, 4), b"A=1\0")

    def test_auxv_is_terminated_and_save_holds_stack_top(self):

        obj = self._elf()
        frame = obj.setup_argv(["prog"])
        self.assertEqual(
            struct.unpack("<QQ", self._read(obj, frame["auxv"] + 16, 16)), (0, 0)
        )
        self.assertEqual(
            struct.unpack("<Q", self._read(obj, frame["save"], 8))[0], obj.stack_top
        )

    def test_empty_argv_is_an_error(self):
        with self.assertRaises(ValueError) as ctx:
            self._elf().setup_argv([])
        self.assertIn("argv[0]", str(ctx.exception))

    def test_stack_too_small_is_an_error(self):
        obj = self._elf(stack_top=0x700000, stack_base=0x700000)
        with self.assertRaises(ValueError) as ctx:
            obj.setup_argv(["prog"])
        self.assertIn("raise --config.stack.size", str(ctx.exception))

    def test_a_later_call_replaces_the_image(self):
        obj = self._elf()
        first = obj.setup_argv(["a"])
        second = obj.setup_argv(["b", "c"])
        self.assertNotEqual(first["argc"], second["argc"])
        self.assertEqual(self._read(obj, second["strings"], 2), b"b\0")
        self.assertEqual(self._read(obj, second["strings"] + 2, 2), b"c\0")


class TestLayoutShuffleValidation(unittest.TestCase):
    def _elf(self):

        obj = Elf.__new__(Elf)
        obj.runtime_base = 0x1000
        obj.is_pie = False
        obj.loader = SimpleNamespace(main_object=SimpleNamespace(mapped_base=0))
        obj.moved_functions = {"old": (1, 2)}
        obj.layout_names = {"old": 1}
        obj._text_range = lambda: None
        obj.segment_runtime_ranges = lambda: []
        return obj

    def test_map_is_required(self):

        with self.assertRaises(RuntimeError):
            Elf.__new__(Elf).randomize_layout({})

    def test_bad_align_is_rejected(self):
        obj = self._elf()
        for bad in (0, 3, 24, "many"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                obj.randomize_layout({}, align=bad)

    def test_unknown_layout_keys_are_rejected(self):
        obj = self._elf()
        with self.assertRaises(ValueError):
            obj.randomize_layout({}, alignment=16)
        with self.assertRaises(TypeError):
            obj.randomize_layout({}, nope=1)

    def test_no_functions_clears_the_previous_layout(self):
        obj = self._elf()
        self.assertEqual(obj.randomize_layout({}), {})
        self.assertEqual(obj.moved_functions, {})
        self.assertEqual(obj.layout_names, {})

    def _shuffle(self, seed):
        obj = self._elf()
        obj.mapped_regions = []
        obj.arch = SimpleNamespace(
            disassembler=lambda: SimpleNamespace(detail=True),
            layout_hazard=lambda *args, **kwargs: False,
            _FILL_BYTE=0x90,
            _BRANCH_REACH=1 << 31,
        )
        obj.segment_runtime_ranges = lambda: [(0x1000, 0x2000, 0x1000, "X")]
        obj.runtime_addr = lambda addr: addr
        obj.read_memory = lambda addr, size: b"\x90" * size
        obj.write_memory = lambda addr, data: None
        obj.mmap = lambda *args, **kwargs: 0x900000
        obj._relocate_blob = lambda code, _fs, _new_base, _reloc_map, md, orig: code
        funcs = {f"f{i}": (0x1000 + i * 0x10, 0x1008 + i * 0x10) for i in range(6)}
        with patch("perf.exec.ctypes.memset"):
            obj.randomize_layout(funcs, seed=seed)
        return obj.layout_names

    def test_shuffle_is_deterministic_per_seed(self):
        first = self._shuffle(11)
        self.assertEqual(first, self._shuffle(11))
        self.assertNotEqual(first, self._shuffle(12))


class TestExecLinksThreadSafety(unittest.TestCase):
    def test_exec_links_bounded_and_thread_safe(self):
        import perf.exec as exec_mod

        self.assertTrue(hasattr(exec_mod, "_EXEC_LINKS_MAX"))
        errors = []

        def worker(n):
            try:
                exec_mod._exec_links_store(f"k{n}", n, f"v{n}")
            except Exception as ex:
                errors.append(ex)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        with exec_mod._EXEC_LOCK:
            exec_mod._EXEC_LINKS.clear()


class TestElfLifecycleUnit(unittest.TestCase):
    def _elf(self):

        obj = Elf.__new__(Elf)
        obj.mapped_regions = [
            (0x100000, 0x2000),
            (ctypes.c_void_p(0x300000), ctypes.c_size_t(0x1000)),
            ("not an address", "not a size"),
        ]
        obj.runtime_base = 0x100000
        obj.stack_base = 0x700000
        obj.stack_top = 0x700100
        obj.moved_functions = {"f": (0x1000, 0x2000)}
        obj.layout_names = {"f": 0x9000}
        return obj

    def test_close_unmaps_every_valid_region_and_resets_state(self):

        obj = self._elf()
        with patch.object(Elf, "munmap") as munmap:
            obj.close()
        self.assertEqual(munmap.call_count, 2)
        first = munmap.call_args_list[0].args
        self.assertEqual(first[0].value, 0x100000)
        self.assertEqual(first[1].value, 0x2000)
        self.assertEqual(obj.mapped_regions, [])
        self.assertEqual(obj.runtime_base, 0)
        self.assertEqual(obj.stack_base, 0)
        self.assertEqual(obj.stack_top, 0)
        self.assertEqual(obj.moved_functions, {})
        self.assertEqual(obj.layout_names, {})

    def test_close_ignores_broken_region_entries(self):

        obj = Elf.__new__(Elf)
        obj.mapped_regions = [(None, None), (0, 0)]
        with patch.object(Elf, "munmap") as munmap:
            obj.close()
        munmap.assert_not_called()
        self.assertEqual(obj.mapped_regions, [])


class TestElfContextManagerUnit(unittest.TestCase):
    def test_context_manager_and_destructor_close(self):

        obj = Elf.__new__(Elf)
        obj.close = MagicMock()
        self.assertFalse(obj.__exit__(None, None, None))
        obj.__del__()  # pylint: disable=unnecessary-dunder-call
        self.assertEqual(obj.close.call_count, 2)


class TestSetupStackUnit(unittest.TestCase):
    def _elf(self):
        from perf.arch import x86_64

        obj = Elf.__new__(Elf)
        obj.arch = x86_64
        obj.mapped_regions = []
        obj.mmap = Elf.mmap
        return obj

    def test_valid_sizes_and_alignments_are_mapped(self):
        obj = self._elf()
        self.addCleanup(obj.close)
        top = obj.setup_stack(size="0x4000", align="16")
        self.assertEqual(top % 16, 0)
        self.assertEqual(len(obj.mapped_regions), 1)
        self.assertGreater(obj.stack_top, obj.stack_base)

    def test_bad_sizes_are_rejected(self):
        obj = self._elf()
        for size in (0, -1, 64, "nope"):
            with self.subTest(size=size), self.assertRaises(ValueError):
                obj.setup_stack(size=size)

    def test_bad_alignments_are_rejected(self):
        obj = self._elf()
        for align in (0, 3, "nope"):
            with self.subTest(align=align), self.assertRaises(ValueError):
                obj.setup_stack(align=align)

    def test_random_init_is_seeded_and_written(self):
        obj = self._elf()
        self.addCleanup(obj.close)
        obj.setup_stack(size="0x4000", align="16", mode="random", seed=7)
        first = obj.read_memory(obj.stack_base, 32)
        obj2 = self._elf()
        self.addCleanup(obj2.close)
        obj2.setup_stack(size="0x4000", align="16", mode="random", seed=7)
        self.assertEqual(obj2.read_memory(obj2.stack_base, 32), first)

    def test_zero_init_and_bad_init(self):
        obj = self._elf()
        self.addCleanup(obj.close)
        obj.setup_stack(size="0x4000", align="16", mode="zero")
        self.assertEqual(obj.read_memory(obj.stack_base, 32), b"\0" * 32)
        for mode in ("off", "none", True, None):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                obj.setup_stack(size="0x4000", align="16", mode=mode)

    def test_random_init_without_seed_uses_os_urandom(self):

        obj = self._elf()
        self.addCleanup(obj.close)
        with patch("perf.exec.os.urandom", wraps=os.urandom) as urandom:
            obj.setup_stack(size="0x4000", align="16", mode="random")
            self.assertTrue(urandom.called)
        self.assertNotEqual(obj.read_memory(obj.stack_base, 32), b"\0" * 32)

    def test_stack_alloc_failure_raises(self):

        obj = self._elf()
        self.addCleanup(obj.close)
        with patch.object(
            obj,
            "mmap",
            return_value=ctypes.c_void_p(-1).value,
        ):
            with self.assertRaises(OSError):
                obj.setup_stack(size="0x4000", align="16")

    def test_setup_stack_defaults_come_from_perfconfig(self):
        obj = self._elf()
        self.addCleanup(obj.close)
        obj.setup_stack()
        self.assertEqual(obj.mapped_regions[0][1], 2097152)

    def test_default_stack_helpers_read_perfconfig(self):
        from perf import cfg as cfg_mod

        self.assertEqual(cfg_mod.default_stack_size(), 2097152)
        self.assertEqual(cfg_mod.default_align(), 16)
        self.assertEqual(cfg_mod.default_stack_mode(), "random")

        def fake(section, key, default=None, path=None):
            if key == "stack":
                return [{"size": 4096, "align": 32, "mode": "zero"}]
            return None

        with patch.object(cfg_mod, "perfconfig_value", side_effect=fake):
            self.assertEqual(cfg_mod.default_stack_size(), 4096)
            self.assertEqual(cfg_mod.default_align(), 32)
            self.assertEqual(cfg_mod.default_stack_mode(), "zero")

        def fake_auto(section, key, default=None, path=None):
            if key == "stack":
                return [{"size": "auto", "align": "auto"}]
            return None

        with patch.object(cfg_mod, "perfconfig_value", side_effect=fake_auto):
            with self.assertRaises(ValueError):
                cfg_mod.default_stack_size()
            with self.assertRaises(ValueError):
                cfg_mod.default_align()
            with self.assertRaises(ValueError):
                cfg_mod.default_stack_mode()
        with patch.object(cfg_mod, "perfconfig_value", return_value=None):
            with self.assertRaises(ValueError):
                cfg_mod.default_stack_size()
            with self.assertRaises(ValueError):
                cfg_mod.default_align()
            with self.assertRaises(ValueError):
                cfg_mod.default_stack_mode()


class TestElfAuxvUnit(unittest.TestCase):
    def _elf(self, binary="/proc/self/exe"):

        main = SimpleNamespace(binary=binary, segments=[], mapped_base=0)
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(main_object=main)
        obj.is_pie = False
        obj.runtime_addr = int
        return obj

    def test_auxv_contains_the_process_facts(self):
        import mmap

        from perf.exec import _AT_ENTRY, _AT_NULL, _AT_PAGESZ, _AT_PHDR

        entries = dict(self._elf().auxv())
        self.assertEqual(entries[_AT_PAGESZ], mmap.PAGESIZE)
        self.assertIn(_AT_PHDR, entries)
        self.assertIn(_AT_ENTRY, entries)
        self.assertEqual(entries[_AT_NULL], 0)

    def test_unreadable_binary_has_no_auxv(self):
        self.assertEqual(self._elf("/nonexistent/perf").auxv(), [])


class TestElfSegmentRangesUnit(unittest.TestCase):
    def _elf(self):

        obj = Elf.__new__(Elf)
        obj.runtime_base = 0x400000
        obj.start = 0x1000
        obj.is_pie = False
        obj.loader = SimpleNamespace(
            main_object=SimpleNamespace(
                mapped_base=0,
                segments=[
                    SimpleNamespace(
                        type="PT_LOAD",
                        vaddr=0x1000,
                        memsize=0x2000,
                        flags=7,
                    ),
                    SimpleNamespace(
                        type="PT_LOAD",
                        vaddr=0x3000,
                        memsize=0x10,
                        header=SimpleNamespace(p_flags=6),
                    ),
                    SimpleNamespace(
                        type="PT_NOTE",
                        vaddr=0x5000,
                        memsize=0x10,
                        flags=4,
                    ),
                    SimpleNamespace(
                        vaddr=0x4000,
                        memsize=0x100,
                        header=SimpleNamespace(p_flags=1),
                    ),
                ],
            )
        )
        return obj

    def test_loadable_segments_report_runtime_addresses_and_flags(self):
        ranges = self._elf().segment_runtime_ranges()
        self.assertEqual(ranges[0], (0x1000, 0x2000, 0x400000, "RWX"))
        self.assertEqual(ranges[1], (0x3000, 0x10, 0x402000, "RW"))
        self.assertEqual(ranges[2], (0x4000, 0x100, 0x403000, "X"))
        self.assertEqual(len(ranges), 3)

    def test_a_missing_runtime_base_is_an_error(self):

        obj = Elf.__new__(Elf)
        obj.runtime_base = 0
        with self.assertRaises(RuntimeError):
            obj.segment_runtime_ranges()


class TestElfTextRangeUnit(unittest.TestCase):
    def test_text_section_bounds_are_returned(self):

        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(
            main_object=SimpleNamespace(binary="/proc/self/exe")
        )
        start, size = obj._text_range()
        self.assertGreaterEqual(start, 0)
        self.assertGreater(size, 0)

    def test_unreadable_or_non_elf_files_have_no_text_range(self):

        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(
            main_object=SimpleNamespace(binary="/nonexistent/perf")
        )
        self.assertIsNone(obj._text_range())
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "note.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("hello")
        obj.loader.main_object.binary = path
        self.assertIsNone(obj._text_range())


class TestPerfMapEntriesUnit(unittest.TestCase):
    def _elf(self):

        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(
            main_object=SimpleNamespace(binary="/proc/self/exe")
        )
        obj.segment_runtime_ranges = lambda: [
            (0x1000, 0x10, 0x400000, "RX"),
            (0x2000, 0, 0x500000, "RW"),
        ]
        obj.ifuncs = {}
        obj.moved_functions = {}
        obj.layout_names = {}
        obj.is_pie = False
        obj.runtime_base = 0
        return obj

    def test_segments_and_prefixes_are_written(self):
        obj = self._elf()
        entries = obj.perf_map_entries(include_symbols=False, prefix="p:")
        self.assertEqual(
            entries,
            [(0x400000, 0x10, "p:perf_exec:exe:seg0")],
        )

    def test_symbols_are_skipped_when_unresolvable(self):
        obj = self._elf()
        with patch.object(obj, "get_symbol", side_effect=ValueError("missing")):
            entries = obj.perf_map_entries(include_symbols=True)
        self.assertEqual(len(entries), 1)

    def test_relocated_functions_are_appended(self):
        obj = self._elf()
        obj.moved_functions = {0x1000: (0x1100, 0x900000)}
        obj.layout_names = {"hot": 0x900000, "cold": 0x910000}
        entries = obj.perf_map_entries(include_symbols=False)
        self.assertIn((0x900000, 0x100, "hot"), entries)
        self.assertNotIn((0x910000, 0x100, "cold"), entries)

    def test_an_unnamed_binary_still_reports_segments(self):

        class Loader:
            @property
            def main_object(self):
                raise OSError("unreadable")

        obj = Elf.__new__(Elf)
        obj.loader = Loader()
        obj.segment_runtime_ranges = lambda: [(0x1000, 0x10, 0x400000, "RX")]
        entries = obj.perf_map_entries(include_symbols=False)
        self.assertEqual(entries, [(0x400000, 0x10, "perf_exec:exec:seg0")])


class TestPerfMapWriteEdges(unittest.TestCase):
    def _path(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        return os.path.join(d, "perf.map")

    def test_entries_are_normalized_and_invalid_ones_skipped(self):
        path = self._path()
        write_perf_map(
            [
                ("0x1000", "0x20", "a\nb"),
                (0x2000, 0x10, "   "),
                ("not an address", 1, "x"),
                (1, "not a size", "y"),
            ],
            path=path,
            append=False,
        )
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertEqual(lines, ["1000 20 a_b", "2000 10 jit"])

    def test_the_default_path_is_the_perf_map_path(self):
        import perf.exec as exec_mod

        path = self._path()
        with patch.object(exec_mod, "perf_map_path", return_value=path) as name:
            self.assertEqual(write_perf_map([(1, 2, "x")]), path)
        name.assert_called_once()


class TestOutputSinkEdges(unittest.TestCase):
    def test_redirection_hides_writes_and_restores_stdout(self):
        import perf.exec as exec_mod

        saved = os.dup(1)
        with tempfile.TemporaryFile() as capture:
            try:
                os.dup2(capture.fileno(), 1)
                with exec_mod._output_sink([1, 3]):
                    os.write(1, b"hidden\n")
                os.write(1, b"visible\n")
            finally:
                os.dup2(saved, 1)
                os.close(saved)
            capture.seek(0)
            data = capture.read()
        self.assertIn(b"visible", data)
        self.assertNotIn(b"hidden", data)

    def test_a_failed_save_leaves_the_stream_alone(self):
        import perf.exec as exec_mod

        with patch.object(exec_mod.os, "dup", side_effect=OSError("no fd")):
            with exec_mod._output_sink([1]):
                pass


class TestCompilerDetectionUnit(unittest.TestCase):
    def test_environment_compilers_are_split_and_deduplicated(self):
        import perf.exec as exec_mod

        def which(name):
            return f"/usr/bin/{name}" if name in ("cc", "gcc") else None

        with (
            patch.dict(os.environ, {"CXX": "cc -O2", "CC": "gcc"}),
            patch.object(exec_mod.shutil, "which", side_effect=which),
        ):
            found = exec_mod._candidate_compilers()
        self.assertIn(["cc", "-O2"], found)
        self.assertIn(["gcc"], found)
        self.assertEqual(found.count(["gcc"]), 1)

    def test_malformed_compiler_commands_fall_back_to_one_word(self):
        import perf.exec as exec_mod

        def which(name):
            return "/usr/bin/cc" if name in ("cc", '"unclosed') else None

        with (
            patch.dict(os.environ, {"CXX": '"unclosed', "CC": ""}),
            patch.object(exec_mod.shutil, "which", side_effect=which),
        ):
            found = exec_mod._candidate_compilers()
        self.assertEqual(found, [['"unclosed']])


class TestElfSymbolHelpersUnit(unittest.TestCase):
    def _binary_and_symbol(self):
        import sys

        values, _ = _symtab_values(sys.executable)
        name = next(
            (sym for sym, value in values.items() if value and not sym.startswith("_")),
            None,
        )
        if name is None:
            self.skipTest("no suitable symbol in the running interpreter")
        return sys.executable, name, values[name]

    def test_ifunc_override_short_circuits_the_symbol_table(self):

        binary, _name, _value = self._binary_and_symbol()
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(main_object=SimpleNamespace(binary=binary))
        obj.ifuncs = {"strlen": 0x1234}
        self.assertEqual(obj.get_symbol("strlen"), 0x1234)

    def test_symbol_values_follow_pie_and_moved_ranges(self):

        binary, name, value = self._binary_and_symbol()
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(main_object=SimpleNamespace(binary=binary))
        obj.ifuncs = {}
        obj.moved_functions = {}
        obj.is_pie = False
        obj.runtime_base = 0
        self.assertEqual(obj.get_symbol(name), value)
        obj.is_pie = True
        obj.runtime_base = 0x400000
        self.assertEqual(obj.get_symbol(name), value + 0x400000)
        obj.is_pie = False
        obj.moved_functions = {value: (value + 0x20, 0x900000)}
        self.assertEqual(obj.get_symbol(name), 0x900000)
        with self.assertRaises(ValueError):
            obj.get_symbol("__perf_missing_symbol__")

    def test_ifunc_names_are_indexed_by_address(self):

        libc = next(
            (
                path
                for path in (
                    "/lib/x86_64-linux-gnu/libc.so.6",
                    "/lib64/libc.so.6",
                )
                if os.path.exists(path)
            ),
            None,
        )
        if libc is None:
            self.skipTest("no libc.so.6")
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(main_object=SimpleNamespace(binary=libc))
        names = obj.ifunc_names()
        self.assertTrue(names)
        self.assertTrue(all(isinstance(addr, int) for addr in names))
        self.assertIs(obj.ifunc_names(), names)
        expected = {}
        for name, value, _size in _ifunc_symbols(libc):
            expected.setdefault(int(value), name)
        for addr, name in list(expected.items())[:3]:
            self.assertEqual(names[addr], name)

    def test_file_vaddr_and_offset_translation(self):

        main = SimpleNamespace(
            mapped_base=0x400000,
            segments=[SimpleNamespace(offset=0x100, vaddr=0x401000, filesize=0x100)],
        )
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(main_object=main)
        obj.is_pie = True
        self.assertEqual(obj._file_vaddr(0x401000), 0x1000)
        self.assertEqual(obj._offset_to_vaddr(0x150), 0x1050)
        self.assertEqual(obj._offset_to_vaddr(0x500), obj._file_vaddr(0x500))
        obj.is_pie = False
        self.assertEqual(obj._file_vaddr(0x401000), 0x401000)

    def test_ifunc_symbols_of_a_missing_file_are_empty(self):
        from perf.exec import _short_symbol

        self.assertEqual(_ifunc_symbols("/nonexistent/perf-lib.so"), [])
        self.assertEqual(_short_symbol("ns::foo(int)"), "ns::foo")
        self.assertIsNone(_short_symbol(""))


class TestApplyCopyUnit(unittest.TestCase):
    def _elf(self):

        obj = Elf.__new__(Elf)
        obj.arch = SimpleNamespace(_POINTER_SIZE=8)
        return obj

    def test_a_resolved_object_is_copied(self):

        import perf.exec as exec_mod

        source = ctypes.create_string_buffer(b"ABCDEFGH")
        place = ctypes.create_string_buffer(b"\x00" * 8)
        sym = SimpleNamespace(name="obj", entry={"st_size": 4})
        with patch.object(
            exec_mod,
            "_resolve_external",
            return_value=ctypes.addressof(source),
        ):
            self._elf()._apply_copy(ctypes.addressof(place), sym)
        self.assertEqual(place.raw[:4], b"ABCD")

    def test_a_missing_object_is_zeroed_and_reported(self):
        import io

        import perf.exec as exec_mod

        place = ctypes.create_string_buffer(b"\xff" * 8)
        sym = SimpleNamespace(name="missing", entry={"st_size": 0})
        err = io.StringIO()
        with (
            patch.object(exec_mod, "_resolve_external", return_value=None),
            patch("sys.stderr", err),
        ):
            self._elf()._apply_copy(ctypes.addressof(place), sym)
        self.assertEqual(place.raw[:8], b"\x00" * 8)
        self.assertIn("no definition", err.getvalue())

    def test_a_failing_copy_is_zeroed_and_reported(self):
        import io

        import perf.exec as exec_mod

        place = ctypes.create_string_buffer(b"\xff" * 8)
        sym = SimpleNamespace(name="obj", entry={"st_size": 8})
        err = io.StringIO()
        with (
            patch.object(exec_mod, "_resolve_external", return_value=0x1000),
            patch.object(
                exec_mod.ctypes,
                "memmove",
                side_effect=OSError("cannot copy"),
            ),
            patch("sys.stderr", err),
        ):
            self._elf()._apply_copy(ctypes.addressof(place), sym)
        self.assertEqual(place.raw[:8], b"\x00" * 8)
        self.assertIn("cannot copy", err.getvalue())


class TestHostSymbolUnit(unittest.TestCase):
    def _libc(self):
        for path in ("/lib/x86_64-linux-gnu/libc.so.6", "/lib64/libc.so.6"):
            if os.path.exists(path):
                return path
        raise unittest.SkipTest("no libc.so.6")

    def test_libc_symbol_resolves_inside_the_host_mapping(self):
        from perf.exec import _module_ranges, host_symbol

        libc = self._libc()
        addr = host_symbol(libc, "qsort")
        self.assertIsNotNone(addr)
        self.assertTrue(any(lo <= addr < hi for lo, hi in _module_ranges(libc)))

    def test_host_symbol_offset_is_relative_to_the_module_base(self):
        from perf.exec import host_symbol_offset

        libc = self._libc()
        for name in ("strlen", "qsort"):
            offset = host_symbol_offset(libc, name)
            self.assertIsNotNone(offset)
            self.assertIsInstance(offset, int)
            self.assertGreater(offset, 0)
            self.assertLess(offset, 1 << 32)
        self.assertIsNone(host_symbol_offset(libc, "__perf_missing_symbol__"))
        self.assertIsNone(host_symbol_offset("/nonexistent/perf-lib.so", "qsort"))

    def test_host_symbol_follows_a_linker_script(self):
        import perf.exec as exec_mod

        with tempfile.TemporaryDirectory() as directory:
            real = os.path.join(directory, "libreal.so")
            with open(real, "wb") as fh:
                fh.write(b"\x7fELFfake")
            script = os.path.join(directory, "libc.so")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(f"GROUP ( {real} )")
            with (
                patch.object(
                    exec_mod, "is_shared_library", return_value=True
                ) as shared,
                patch.object(exec_mod, "_resolve_external", return_value=0x1000),
                patch.object(
                    exec_mod, "_module_ranges", return_value=((0x1000, 0x2000),)
                ) as ranges,
            ):
                self.assertEqual(exec_mod.host_symbol(script, "qsort"), 0x1000)
            shared.assert_called_once_with(real)
            ranges.assert_called_once_with(real)

    def test_host_symbol_offset_follows_a_linker_script(self):
        import perf.exec as exec_mod

        with tempfile.TemporaryDirectory() as directory:
            real = os.path.join(directory, "libreal.so")
            with open(real, "wb") as fh:
                fh.write(b"\x7fELFfake")
            script = os.path.join(directory, "libc.so")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(f"GROUP ( {real} )")
            exec_mod.host_symbol_offset.cache_clear()
            with (
                patch.object(exec_mod, "host_symbol", return_value=0x1800),
                patch.object(exec_mod, "_module_base", return_value=0x1000) as base,
            ):
                self.assertEqual(exec_mod.host_symbol_offset(script, "qsort"), 0x800)
            base.assert_called_once_with(real, 0x1800)

    def test_unknown_libraries_and_symbols_are_not_borrowed(self):
        from perf.exec import host_symbol

        libc = self._libc()
        self.assertIsNone(host_symbol("/nonexistent/perf-lib.so", "qsort"))
        self.assertIsNone(host_symbol(libc, "__perf_missing_symbol__"))
        self.assertIsNone(host_symbol(libc, ""))
        self.assertIsNone(host_symbol(None, "qsort"))

    def test_host_symbol_swallows_resolver_errors(self):
        import perf.exec as exec_mod

        with (
            patch.object(exec_mod, "is_shared_library", return_value=True),
            patch.object(exec_mod, "_resolve_external", side_effect=RuntimeError),
        ):
            self.assertIsNone(exec_mod.host_symbol("libc.so.6", "qsort"))

    def test_module_ranges_skips_bad_maps_lines(self):
        import io

        import perf.exec as exec_mod

        text = (
            "1000-2000 r-xp 00000000 00:00 0 /tmp/nope.so\n"
            "3000-4000 rw-p 00000000\n"
            "zz-qq rw-p 00000000 00:00 0 /tmp/nope.so\n"
            "5000-6000 rw-p 00000000 00:00 0 /tmp/nope.so\n"
        )
        exec_mod._module_ranges.cache_clear()
        self.addCleanup(exec_mod._module_ranges.cache_clear)
        with patch("builtins.open", return_value=io.StringIO(text)):
            self.assertEqual(
                exec_mod._module_ranges("/tmp/nope.so"),
                ((0x1000, 0x2000), (0x5000, 0x6000)),
            )

    def test_module_ranges_handles_spaced_and_deleted_paths(self):
        import io

        import perf.exec as exec_mod

        text = (
            "1000-2000 r-xp 00000000 00:00 0 /tmp/with space/nope.so\n"
            "3000-4000 rw-p 00000000 00:00 0 /tmp/with space/nope.so (deleted)\n"
        )
        exec_mod._module_ranges.cache_clear()
        self.addCleanup(exec_mod._module_ranges.cache_clear)
        with patch("builtins.open", return_value=io.StringIO(text)):
            self.assertEqual(
                exec_mod._module_ranges("/tmp/with space/nope.so"),
                ((0x1000, 0x2000), (0x3000, 0x4000)),
            )

    def test_module_ranges_returns_empty_when_maps_is_unreadable(self):
        import perf.exec as exec_mod

        exec_mod._module_ranges.cache_clear()
        self.addCleanup(exec_mod._module_ranges.cache_clear)
        with patch("builtins.open", side_effect=OSError("no maps")):
            self.assertEqual(exec_mod._module_ranges("/tmp/nope.so"), ())


class TestDynamicLinkerHelpersUnit(unittest.TestCase):
    def _libc(self):
        return ctypes.util.find_library("c")

    def test_dlopen_loads_a_library_and_reports_failures(self):
        import io

        import perf.exec as exec_mod

        libc = self._libc()
        if not libc:
            self.skipTest("no libc")
        self.assertIsNotNone(exec_mod._dlopen(libc))
        err = io.StringIO()
        with patch("sys.stderr", err):
            self.assertIsNone(exec_mod._dlopen("/nonexistent/perf-lib.so"))
        self.assertIn("cannot load", err.getvalue())

    def test_dlopen_quiet_caches_handles(self):
        import perf.exec as exec_mod

        libc = self._libc()
        if not libc:
            self.skipTest("no libc")
        handle = exec_mod._dlopen_quiet(libc)
        self.assertIsNotNone(handle)
        self.assertIs(exec_mod._dlopen_quiet(libc), handle)
        self.assertIs(exec_mod._SHARED_LIBS[libc], handle)
        self.assertIsNone(exec_mod._dlopen_quiet("/nonexistent/perf-lib.so"))

    def test_external_symbols_resolve_through_libc(self):
        import perf.exec as exec_mod

        self.assertIsNone(exec_mod._resolve_external(None))
        self.assertTrue(exec_mod._resolve_external("malloc"))
        self.assertIsNone(exec_mod._resolve_external("__perf_missing_symbol_xyz__"))
        self.assertIsNotNone(exec_mod._dlsym_entry())
        self.assertTrue(exec_mod._dlsym(exec_mod._main_lib(), "malloc"))
        self.assertIsNone(exec_mod._dlsym(None, "malloc"))


class TestExitHooksUnit(unittest.TestCase):
    def setUp(self):
        import perf.exec as exec_mod

        self.exec_mod = exec_mod
        exec_mod.retire_exit_hooks()
        self.addCleanup(exec_mod.retire_exit_hooks)

    def test_hooks_record_unique_entries_and_retire_clears_them(self):
        hooks = self.exec_mod.exit_hooks()
        self.assertEqual(set(hooks), {"atexit", "__cxa_atexit"})
        self.assertEqual(hooks["atexit"](0x401000), 0)
        self.assertEqual(hooks["__cxa_atexit"](0x401008, 1, 0), 0)
        self.assertEqual(hooks["atexit"](0x401000), 0)
        self.assertEqual(self.exec_mod.retire_exit_hooks(), 2)
        self.assertEqual(self.exec_mod.retire_exit_hooks(), 0)


class TestInitializersRealBinary(unittest.TestCase):
    def test_the_running_interpreter_has_initializers(self):
        import sys

        entries = initializers(sys.executable)
        self.assertEqual(entries, [value for value in entries if value])
        self.assertTrue(all(isinstance(value, int) for value in entries))

    def test_missing_files_raise_and_elf_initializers_swallow_it(self):

        with self.assertRaises(OSError):
            initializers("/nonexistent/perf-binary")
        obj = Elf.__new__(Elf)
        obj.loader = SimpleNamespace(
            main_object=SimpleNamespace(binary="/nonexistent/perf-binary")
        )
        self.assertEqual(obj.initializers(), [])


class TestLiveRangesParsingUnit(unittest.TestCase):
    def test_valid_lines_are_parsed_and_bad_lines_skipped(self):
        import io

        import perf.exec as exec_mod

        text = "1000-2000 r-xp 00000000\nnot-a-range\nzz-qq x\n3000-4000 rw-p\n"
        with patch("builtins.open", return_value=io.StringIO(text)):
            self.assertEqual(
                exec_mod._live_ranges(),
                [(0x1000, 0x2000), (0x3000, 0x4000)],
            )

    def test_unreadable_maps_yield_no_ranges(self):
        import perf.exec as exec_mod

        with patch("builtins.open", side_effect=OSError("no maps")):
            self.assertEqual(exec_mod._live_ranges(), [])


class TestCallStubUnit(unittest.TestCase):
    def test_the_stub_is_executable_and_maps_to_the_code_length(self):
        from perf.exec import _call_stub

        code, buffer = _call_stub(0x1234)
        try:
            self.assertTrue(code)
            self.assertEqual(len(buffer), len(code))
        finally:
            buffer.close()


class TestCleanupObjLinksUnit(unittest.TestCase):
    def test_temporary_link_directories_are_removed(self):
        import perf.exec as exec_mod

        d = tempfile.mkdtemp()
        Path(d, "driver.c").write_text(
            "int main(void) { return 0; }\n", encoding="utf-8"
        )
        saved = list(exec_mod._OBJ_LINK_DEPS)
        self.addCleanup(exec_mod._OBJ_LINK_DEPS.__setitem__, slice(None), saved)
        exec_mod._OBJ_LINK_DEPS.append(d)
        exec_mod._cleanup_obj_links()
        self.assertFalse(os.path.exists(d))
        self.assertEqual(exec_mod._OBJ_LINK_DEPS, [])


class TestExecAuditRegressions(unittest.TestCase):
    def test_symtab_values_skip_undefined_symbols(self):

        class _Sym:
            def __init__(self, name, value, shndx):
                self.name = name
                self.entry = {
                    "st_value": value,
                    "st_shndx": shndx,
                }

        class _Section:
            def iter_symbols(self):
                return iter(
                    [
                        _Sym("defined", 0x1234, 1),
                        _Sym("undefined", 0, "SHN_UNDEF"),
                        _Sym("absolute", 0x20, "SHN_ABS"),
                    ]
                )

        class _Elf:
            def get_section_by_name(self, name):
                return _Section() if name == ".symtab" else None

        fd, path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.remove, path)
        _SYMTAB_CACHE.clear()
        self.addCleanup(_SYMTAB_CACHE.clear)
        with patch("perf.exec.ELFFile", return_value=_Elf()):
            values, _demangled = _symtab_values(path)
        self.assertEqual(values, {"defined": 0x1234})

    def test_shared_library_pie_flag_wins_over_soname(self):
        import perf.exec as exec_mod

        dynamic = MagicMock()
        dynamic.iter_tags.return_value = [
            SimpleNamespace(entry=SimpleNamespace(d_tag="DT_SONAME", d_val=1)),
            SimpleNamespace(
                entry=SimpleNamespace(d_tag="DT_FLAGS_1", d_val=0x08000000)
            ),
        ]
        elf = MagicMock()
        elf.header = {"e_type": "ET_DYN"}
        elf.get_section_by_name.side_effect = {".dynamic": dynamic}.get
        with (
            patch("builtins.open", MagicMock()),
            patch.object(exec_mod, "ELFFile", return_value=elf),
        ):
            self.assertFalse(exec_mod.is_shared_library("/tmp/pie"))

    def test_initializers_include_preinit_and_beyond_64(self):

        count = 70
        array = b"".join(struct.pack("<Q", 0x402000 + i) for i in range(count))
        data = b"\x00" * 64 + array
        dynamic = MagicMock()
        dynamic.iter_tags.return_value = [
            SimpleNamespace(
                entry=SimpleNamespace(d_tag="DT_PREINIT_ARRAY", d_val=0x40)
            ),
            SimpleNamespace(entry=SimpleNamespace(d_tag="DT_PREINIT_ARRAYSZ", d_val=8)),
            SimpleNamespace(entry=SimpleNamespace(d_tag="DT_INIT", d_val=0x401000)),
            SimpleNamespace(entry=SimpleNamespace(d_tag="DT_INIT_ARRAY", d_val=0x48)),
            SimpleNamespace(
                entry=SimpleNamespace(d_tag="DT_INIT_ARRAYSZ", d_val=8 * (count - 1))
            ),
        ]
        elf = MagicMock()
        elf.get_section_by_name.side_effect = {
            ".dynamic": dynamic,
            ".preinit_array": {"sh_addr": 0x40, "sh_entsize": 8},
            ".init_array": {"sh_addr": 0x48, "sh_entsize": 8},
        }.get
        arch = SimpleNamespace(
            _POINTER_SIZE=8,
            unpack_pointer=lambda blob, off: struct.unpack_from("<Q", blob, off)[0],
        )
        fd, path = tempfile.mkstemp()
        os.write(fd, data)
        os.close(fd)
        self.addCleanup(os.remove, path)
        with (
            patch("perf.exec.ELFFile", return_value=elf),
            patch("perf.exec.get_arch", return_value=arch),
            patch("perf.exec._vaddr_to_offset", side_effect=lambda _e, addr: addr),
        ):
            values = initializers(path)
        self.assertEqual(values[0], 0x402000)
        self.assertIn(0x401000, values)
        self.assertEqual(len(values), count + 1)
