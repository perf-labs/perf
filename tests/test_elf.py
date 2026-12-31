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

import io
import os
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from perf import elf as info
from perf.elf import _span, functions, perf_labels, targets


def _write_binary(case, blob):
    fd, path = tempfile.mkstemp()
    with os.fdopen(fd, "wb") as f:
        f.write(blob)
    case.addCleanup(os.remove, path)
    return path


class TestLabels(unittest.TestCase):
    def _project(self, blob, label=".perf.label"):
        project = Mock()
        obj = project.loader.main_object
        obj.binary = "/nonexistent"
        obj.mapped_base = 0x400000
        obj.pic = True
        obj.sections_map = {label: Mock(offset=0, filesize=len(blob))}
        return project, label

    def test_no_section_returns_empty(self):
        project = Mock()
        project.loader.main_object.sections_map = {}
        self.assertEqual(perf_labels(project), [])

    def test_parses_labels(self):
        blob = (
            struct.pack("<Q", 0x1234)
            + b"main\0"
            + struct.pack("<Q", 0x5678)
            + b"helper\0"
        )
        project, _label = self._project(blob)
        obj = project.loader.main_object
        obj.binary = _write_binary(self, blob)
        self.assertEqual(
            perf_labels(project),
            [("main", 0x400000 + 0x1234), ("helper", 0x400000 + 0x5678)],
        )

    def test_no_pie_labels_are_absolute(self):
        blob = (
            struct.pack("<Q", 0x401174)
            + b"hot_begin\0"
            + struct.pack("<Q", 0x401189)
            + b"hot_end\0"
        )
        project, _ = self._project(blob)
        obj = project.loader.main_object
        obj.pic = False
        obj.binary = _write_binary(self, blob)
        self.assertEqual(
            perf_labels(project),
            [("hot_begin", 0x401174), ("hot_end", 0x401189)],
        )

    def test_labels_are_sorted_by_address(self):
        blob = (
            struct.pack("<Q", 0x1135)
            + b"foo_begin\0"
            + struct.pack("<Q", 0x112E)
            + b"foo_end\0"
        )
        project, _ = self._project(blob)
        obj = project.loader.main_object
        obj.pic = False
        obj.binary = _write_binary(self, blob)
        self.assertEqual(
            perf_labels(project),
            [("foo_end", 0x112E), ("foo_begin", 0x1135)],
        )

    def test_parses_high_addresses(self):
        blob = (
            struct.pack("<Q", 0x100002000)
            + b"hot_begin\0"
            + struct.pack("<Q", 0x100003000)
            + b"hot_end\0"
        )
        project, _ = self._project(blob)
        obj = project.loader.main_object
        obj.binary = _write_binary(self, blob)
        self.assertEqual(
            perf_labels(project),
            [
                ("hot_begin", 0x400000 + 0x100002000),
                ("hot_end", 0x400000 + 0x100003000),
            ],
        )

    def test_no_pie_high_addresses(self):
        blob = struct.pack("<Q", 0x401174) + b"hot_begin\0"
        project, _ = self._project(blob)
        obj = project.loader.main_object
        obj.pic = False
        obj.binary = _write_binary(self, blob)
        self.assertEqual(perf_labels(project), [("hot_begin", 0x401174)])

    def test_truncated_address_raises(self):
        blob = b"\x34\x12"
        project, _ = self._project(blob)
        obj = project.loader.main_object
        obj.binary = _write_binary(self, blob)
        with self.assertRaises(ValueError):
            perf_labels(project)

    def test_missing_null_terminator_raises(self):
        blob = struct.pack("<Q", 0x1234) + b"hot_begin"
        project, _ = self._project(blob)
        obj = project.loader.main_object
        obj.binary = _write_binary(self, blob)
        with self.assertRaises(ValueError):
            perf_labels(project)


class TestFunctions(unittest.TestCase):
    def test_returns_function_ranges(self):
        project = Mock()
        cfg = project.analyses.CFGFast.return_value

        block_a = Mock(addr=0x1000, size=4)
        block_b = Mock(addr=0x1010, size=8)
        func = Mock()
        func.name = "foo"
        func.addr = 0x1000
        func.blocks = [block_a, block_b]
        func.prototype = None
        cfg.kb.functions.values.return_value = iter([func])

        funcs, protos = functions(project)
        self.assertEqual(funcs, {"foo": (0x1000, 0x1018)})
        self.assertEqual(protos, {})


class TestSymtabFallback(unittest.TestCase):
    def test_empty_symtab_falls_through_to_dynsym(self):
        import importlib

        info_mod = importlib.import_module("perf.elf")

        class _Sym:
            def __init__(self, name, value, size):
                self.name = name
                self.entry = {
                    "st_info": {"type": "STT_FUNC"},
                    "st_shndx": "SHN_TEXT",
                    "st_value": value,
                    "st_size": size,
                }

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
                    return _Section([_Sym("exported", 0x1234, 8)])
                return None

        project = Mock()
        project.loader.main_object.binary = _write_binary(self, b"")
        project.loader.main_object.mapped_base = 0
        project.loader.main_object.pic = False

        with patch.object(info_mod, "ELFFile", return_value=_Elf()):
            self.assertEqual(
                list(info_mod._symtab_functions(project)),
                [(0x1234, 8, "exported")],
            )


class TestTargets(unittest.TestCase):
    @patch("perf.elf.perf_labels", return_value=[])
    @patch(
        "perf.elf.functions",
        return_value=({"foo": (0x1122, 0x1133)}, {}),
    )
    def test_regex_matches_function_names(self, mock_functions, mock_labels):
        self.assertEqual(list(targets(None, "foo")), [("foo", 0x1122, 0x1133)])

    @patch("perf.elf.perf_labels", return_value=[])
    @patch(
        "perf.elf.functions",
        return_value=({"foo": (0x1122, 0x1133)}, {}),
    )
    def test_partial_name_does_not_match(self, mock_functions, mock_labels):
        got = list(targets(None, "o"))
        self.assertEqual(got, [])

    @patch("perf.elf.perf_labels", return_value=[])
    @patch("perf.elf.functions", return_value=({}, {}))
    def test_no_match_is_empty(self, mock_functions, mock_labels):
        self.assertEqual(list(targets(None, "nope")), [])

    def test_blank_name_is_empty(self):
        self.assertEqual(list(targets(None, "   ", {})), [])

    @patch(
        "perf.elf.perf_labels",
        return_value=[("hot_begin", 0x1000), ("hot_end", 0x2000)],
    )
    def test_range_spec_uses_labels(self, mock_labels):
        self.assertEqual(
            list(targets(None, "hot_begin..hot_end")),
            [("hot_begin..hot_end", 0x1000, 0x2000)],
        )

    @patch("perf.elf.perf_labels", return_value=[("hot_begin", 0x1000)])
    def test_range_spec_missing_end_is_empty(self, mock_labels):
        self.assertEqual(list(targets(None, "hot_begin..missing")), [])

    @patch(
        "perf.elf.perf_labels",
        return_value=[("foo_end", 0x1000), ("foo_begin", 0x2000)],
    )
    def test_range_spec_normalizes_reordered_pair(self, mock_labels):
        self.assertEqual(
            list(targets(None, "foo_begin..foo_end")),
            [("foo_begin..foo_end", 0x1000, 0x2000)],
        )

    def test_range_spec_hex_addresses(self):
        self.assertEqual(
            list(targets(None, "0x1000..0x2000")),
            [("0x1000..0x2000", 0x1000, 0x2000)],
        )

    def test_range_spec_reversed_hex_addresses(self):
        self.assertEqual(
            list(targets(None, "0x2000..0x1000")),
            [("0x2000..0x1000", 0x1000, 0x2000)],
        )

    def test_range_spec_hex_and_decimal_with_spaces(self):
        self.assertEqual(
            list(targets(None, "  0x1000 .. 8192  ")),
            [("  0x1000 .. 8192  ", 0x1000, 8192)],
        )

    @patch("perf.elf.perf_labels", return_value=[])
    def test_range_spec_func_endpoints(self, mock_labels):
        funcs = {"main": (0x1000, 0x1100), "foo": (0x2000, 0x2100)}
        self.assertEqual(
            list(targets(None, "main..foo", funcs=funcs)),
            [("main..foo", 0x1000, 0x2100)],
        )
        self.assertEqual(
            list(targets(None, "main..main", funcs=funcs)),
            [("main..main", 0x1000, 0x1100)],
        )

    @patch("perf.elf.perf_labels", return_value=[])
    def test_range_spec_offsets(self, mock_labels):
        funcs = {"main": (0x1000, 0x1100), "foo": (0x2000, 0x2100)}
        self.assertEqual(
            list(targets(None, "main+0x10..foo-0x10", funcs=funcs)),
            [("main+0x10..foo-0x10", 0x1010, 0x1FF0)],
        )
        self.assertEqual(
            list(targets(None, "0x1000+0x10..0x2000-16", funcs=funcs)),
            [("0x1000+0x10..0x2000-16", 0x1010, 0x1FF0)],
        )
        self.assertEqual(
            list(targets(None, "main..main+0x20", funcs=funcs)),
            [("main..main+0x20", 0x1000, 0x1020)],
        )
        self.assertEqual(
            list(targets(None, " main + 0x10 .. main + 0x20 ", funcs=funcs)),
            [(" main + 0x10 .. main + 0x20 ", 0x1010, 0x1020)],
        )

    @patch(
        "perf.elf.perf_labels",
        return_value=[("hot_begin", 0x1000), ("hot_end", 0x2000)],
    )
    def test_range_spec_labels_kept_with_offsets_and_mixed_sides(self, mock_labels):
        funcs = {"foo": (0x3000, 0x3100)}
        self.assertEqual(
            list(targets(None, "hot_begin+0x10..hot_end-16", funcs=funcs)),
            [("hot_begin+0x10..hot_end-16", 0x1010, 0x1FF0)],
        )
        self.assertEqual(
            list(targets(None, "hot_begin..0x3000", funcs=funcs)),
            [("hot_begin..0x3000", 0x1000, 0x3000)],
        )
        self.assertEqual(
            list(targets(None, "0x1000..foo", funcs=funcs)),
            [("0x1000..foo", 0x1000, 0x3100)],
        )
        self.assertEqual(
            list(targets(None, "hot_begin..foo", funcs=funcs)),
            [("hot_begin..foo", 0x1000, 0x3100)],
        )

    @patch("perf.elf.perf_labels", return_value=[])
    def test_range_spec_partial_and_ambiguous(self, mock_labels):
        funcs = {"main": (0x1000, 0x1100)}
        self.assertEqual(list(targets(None, "mai..0x2000", funcs=funcs)), [])
        ambiguous = {"main": (0x1000, 0x1100), "maintain": (0x2000, 0x2100)}
        self.assertEqual(
            list(targets(None, "main..0x3000", funcs=ambiguous)),
            [("main..0x3000", 0x1000, 0x3000)],
        )
        self.assertEqual(list(targets(None, "mai..0x3000", funcs=ambiguous)), [])
        self.assertEqual(list(targets(None, "missing..0x3000", funcs=funcs)), [])

    @patch("perf.elf.perf_labels", return_value=[])
    @patch(
        "perf.elf.functions",
        return_value=({"foo": (0x1000, 0x1005)}, {}),
    )
    def test_precomputed_functions_avoid_cfg(self, mock_functions, mock_labels):
        targets(None, "foo", funcs={"foo": (0x1000, 0x1005)})
        mock_functions.assert_not_called()

    def test_variadic_function_name_is_not_a_region(self):
        funcs = {"foo(int, ...)": (0x1000, 0x1100)}
        self.assertEqual(
            list(targets(None, "foo(int, ...)", funcs=funcs)),
            [("foo(int, ...)", 0x1000, 0x1100)],
        )

    def test_span_normalizes_endpoints_before_adding_the_base(self):
        project = Mock()
        project.loader.main_object.mapped_base = 0x400000
        self.assertEqual(
            _span(project, "x", 0x4010B5, 0x3000), ("x", 0x4010B5, 0x403000)
        )
        self.assertEqual(
            _span(project, "x", 0x1000, 0x400000), ("x", 0x400000, 0x401000)
        )


class TestTargetsNamespace(unittest.TestCase):
    @patch("perf.elf.perf_labels", return_value=[])
    def test_bare_name_matches_namespaced_symbol(self, mock_labels):
        funcs = {"ns::foo": (0x1000, 0x1010)}
        self.assertEqual(
            list(targets(None, "foo", funcs=funcs)),
            [("ns::foo", 0x1000, 0x1010)],
        )

    @patch("perf.elf.perf_labels", return_value=[])
    def test_qualified_name_does_not_suffix_match(self, mock_labels):
        funcs = {"ns::foo": (0x1000, 0x1010)}
        self.assertEqual(list(targets(None, "other::foo", funcs=funcs)), [])

    @patch("perf.elf.perf_labels", return_value=[])
    def test_ambiguous_suffix_is_empty(self, mock_labels):
        funcs = {"a::foo": (0x1000, 0x1010), "b::foo": (0x2000, 0x2010)}
        self.assertEqual(list(targets(None, "foo", funcs=funcs)), [])

    @patch("perf.elf.perf_labels", return_value=[])
    def test_same_address_suffix_resolves(self, mock_labels):
        funcs = {"a::foo": (0x1000, 0x1010), "b::foo": (0x1000, 0x1010)}
        got = list(targets(None, "foo", funcs=funcs))
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][1:], (0x1000, 0x1010))

    @patch("perf.elf.perf_labels", return_value=[])
    def test_signature_suffix_matches(self, mock_labels):
        funcs = {"ns::foo(int)": (0x1000, 0x1010)}
        self.assertEqual(
            list(targets(None, "foo", funcs=funcs)),
            [("ns::foo(int)", 0x1000, 0x1010)],
        )


class TestTargetsClones(unittest.TestCase):
    @patch("perf.elf.perf_labels", return_value=[])
    def test_constprop_clone_resolves_base(self, mock_labels):
        funcs = {
            "func(int)": (0x1000, 0x1100),
            "func(int).constprop.0": (0x2000, 0x2100),
        }
        self.assertEqual(
            list(targets(None, "func", funcs=funcs)),
            [("func(int)", 0x1000, 0x1100)],
        )

    @patch("perf.elf.perf_labels", return_value=[])
    def test_clone_bracket_form_resolves_base(self, mock_labels):
        funcs = {
            "func(int)": (0x1000, 0x1100),
            "func(int) [clone .constprop.0]": (0x2000, 0x2100),
        }
        self.assertEqual(
            list(targets(None, "func", funcs=funcs)),
            [("func(int)", 0x1000, 0x1100)],
        )

    @patch("perf.elf.perf_labels", return_value=[])
    def test_cold_partition_resolves_base(self, mock_labels):
        funcs = {
            "func(int)": (0x1000, 0x1100),
            "func(int).cold": (0x2000, 0x2100),
        }
        self.assertEqual(
            list(targets(None, "func", funcs=funcs)),
            [("func(int)", 0x1000, 0x1100)],
        )

    @patch("perf.elf.perf_labels", return_value=[])
    def test_namespaced_clone_resolves_base(self, mock_labels):
        funcs = {
            "ns::foo(int)": (0x1000, 0x1010),
            "ns::foo(int).constprop.0": (0x2000, 0x2010),
        }
        self.assertEqual(
            list(targets(None, "foo", funcs=funcs)),
            [("ns::foo(int)", 0x1000, 0x1010)],
        )

    @patch("perf.elf.perf_labels", return_value=[])
    def test_all_clones_stays_unresolved(self, mock_labels):
        funcs = {
            "func(int).constprop.0": (0x1000, 0x1100),
            "func(int).constprop.1": (0x2000, 0x2100),
        }
        self.assertEqual(list(targets(None, "func", funcs=funcs)), [])

    @patch("perf.elf.perf_labels", return_value=[])
    def test_distinct_overloads_stay_unresolved(self, mock_labels):
        funcs = {
            "foo(int)": (0x1000, 0x1100),
            "foo(long)": (0x2000, 0x2100),
        }
        self.assertEqual(list(targets(None, "foo", funcs=funcs)), [])
        self.assertEqual(
            list(targets(None, "foo(int)", funcs=funcs)),
            [("foo(int)", 0x1000, 0x1100)],
        )


class TestTargetsFromLabelBlob(unittest.TestCase):
    @staticmethod
    def _blob(*addr_name):
        return b"".join(struct.pack("<Q", a) + n.encode() + b"\0" for a, n in addr_name)

    def _project(self, blob, pic=True):
        project = Mock()
        obj = project.loader.main_object
        obj.binary = "/nonexistent"
        obj.mapped_base = 0x400000
        obj.pic = pic
        obj.sections_map = {".perf.label": Mock(offset=0, filesize=len(blob))}
        return project

    def test_pie_range_addresses(self):
        blob = self._blob((0x1184, "hot_begin"), (0x1199, "hot_end"))
        project = self._project(blob, pic=True)
        project.loader.main_object.binary = _write_binary(self, blob)
        got = list(targets(project, "hot_begin..hot_end"))
        self.assertEqual(len(got), 1)
        start, end = got[0][1], got[0][2]
        self.assertEqual(start, 0x400000 + 0x1184)
        self.assertEqual(end, 0x400000 + 0x1199)
        self.assertLess(start, end)

    def test_no_pie_range_addresses(self):
        blob = self._blob((0x401174, "hot_begin"), (0x401189, "hot_end"))
        project = self._project(blob, pic=False)
        project.loader.main_object.binary = _write_binary(self, blob)
        got = list(targets(project, "hot_begin..hot_end"))
        self.assertEqual(len(got), 1)
        start, end = got[0][1], got[0][2]
        self.assertEqual(start, 0x401174)
        self.assertEqual(end, 0x401189)
        self.assertLess(start, end)

    def test_pie_large_range_span(self):
        blob = self._blob((0x1000, "func_begin"), (0x100000, "func_end"))
        project = self._project(blob, pic=True)
        project.loader.main_object.binary = _write_binary(self, blob)
        got = list(targets(project, "func_begin..func_end"))
        self.assertEqual(len(got), 1)
        start, end = got[0][1], got[0][2]
        self.assertEqual(end - start, 0x100000 - 0x1000)
        self.assertLess(start, end)

    def test_pie_single_byte_range(self):
        blob = self._blob((0x5000, "seq_begin"), (0x5001, "seq_end"))
        project = self._project(blob, pic=True)
        project.loader.main_object.binary = _write_binary(self, blob)
        got = list(targets(project, "seq_begin..seq_end"))
        self.assertEqual(len(got), 1)
        start, end = got[0][1], got[0][2]
        self.assertEqual(end - start, 1)
        self.assertLess(start, end)


class TestMetadata(unittest.TestCase):
    @patch("angr.Project")
    @patch("perf.elf.perf_labels")
    @patch("perf.elf.functions")
    def test_metadata_returns_all_kinds(
        self, mock_functions, mock_labels, _mock_project
    ):
        import pandas as pd

        from perf.elf import metadata

        mock_labels.return_value = [("main", 0x401000), ("helper", 0x402000)]
        mock_functions.return_value = (
            {"foo": (0x401000, 0x401017), "bar": (0x402000, 0x402010)},
            {},
        )

        df = metadata("a.out")

        self.assertIsInstance(df, pd.DataFrame)
        self.assertEqual(list(df.columns), ["kind", "begin", "end", "size", "name"])
        self.assertEqual(len(df), 4)
        kinds = df["kind"].tolist()
        self.assertEqual(kinds.count("label"), 2)
        self.assertEqual(kinds.count("func"), 2)
        self.assertNotIn("region", kinds)

    @patch("angr.Project")
    @patch("perf.elf.perf_labels")
    @patch("perf.elf.functions")
    def test_only_functions_have_size(self, mock_functions, mock_labels, _mock_project):
        import pandas as pd

        from perf.elf import metadata

        mock_labels.return_value = [("hot_begin", 0x401000)]
        mock_functions.return_value = ({"foo": (0x402000, 0x402010)}, {})

        df = metadata("a.out")

        sizes = dict(zip(df["name"], df["size"], strict=True))
        self.assertTrue(pd.isna(sizes["hot_begin"]))
        self.assertEqual(sizes["foo"], 16)

    @patch("angr.Project")
    @patch("perf.elf.perf_labels", return_value=[])
    @patch("perf.elf.functions", return_value=({}, {}))
    def test_metadata_empty_output(self, mock_functions, mock_labels, _mock_project):
        import pandas as pd

        from perf.elf import metadata

        df = metadata("a.out")

        self.assertIsInstance(df, pd.DataFrame)
        self.assertEqual(list(df.columns), ["kind", "begin", "end", "size", "name"])
        self.assertEqual(len(df), 0)

    @patch("angr.Project")
    @patch("perf.elf.functions", return_value=({}, {}))
    def test_metadata_warns_on_reordered_pair(self, mock_functions, _mock_project):
        from perf.elf import metadata

        with patch(
            "perf.elf.perf_labels",
            return_value=[("foo_begin", 0x401135), ("foo_end", 0x40112E)],
        ):
            buf = io.StringIO()
            with patch("sys.stderr", buf):
                metadata("a.out")
        err = buf.getvalue()
        self.assertIn("'foo_end' (0x40112e) precedes 'foo_begin' (0x401135)", err)

    @patch("angr.Project")
    @patch("perf.elf.functions", return_value=({}, {}))
    def test_metadata_no_warning_for_ordered_pair(self, mock_functions, _mock_project):
        from perf.elf import metadata

        with patch(
            "perf.elf.perf_labels",
            return_value=[("foo_begin", 0x40112E), ("foo_end", 0x401135)],
        ):
            buf = io.StringIO()
            with patch("sys.stderr", buf):
                metadata("a.out")
        self.assertEqual(buf.getvalue(), "")

    def test_list_exported(self):
        import perf

        self.assertTrue(callable(perf.elf.metadata))
        self.assertFalse(hasattr(perf, "metadata"))
        self.assertTrue(callable(perf.system.info))
        self.assertTrue(callable(perf.system.status))
        self.assertTrue(callable(perf.system.tune))
        self.assertFalse(hasattr(perf.system, "reset"))
        self.assertFalse(hasattr(perf, "cpuinfo"))
        self.assertFalse(callable(getattr(perf, "tune", None)))
        self.assertFalse(hasattr(perf, "info"))
        self.assertFalse(hasattr(perf, "cpu_hz"))
        self.assertFalse(hasattr(perf, "trace"))
        self.assertFalse(hasattr(perf, "asm"))


class TestDemangledNames(unittest.TestCase):
    def test_plain(self):
        from perf.elf import _demangled_names

        self.assertEqual(_demangled_names("foo"), {"foo"})

    def test_mangled(self):
        from perf.elf import _demangled_names

        names = _demangled_names("_Z3fooi")
        self.assertIn("_Z3fooi", names)
        self.assertIn("foo(int)", names)


class TestMetadataNewlineSanitization(unittest.TestCase):
    @patch("angr.Project")
    @patch("perf.elf.perf_labels")
    @patch("perf.elf.functions")
    def test_names_have_no_newlines(self, mock_functions, mock_labels, _mock_project):
        from perf.elf import metadata

        mock_labels.return_value = [("bad\nlabel", 0x401000)]
        mock_functions.return_value = ({"bad\nfunc": (0x402000, 0x402010)}, {})
        df = metadata("a.out")
        for name in df["name"].tolist():
            self.assertNotIn("\n", str(name))
            self.assertNotIn("\r", str(name))


class TestElfHelpers(unittest.TestCase):
    def test_resolve_exec_for_existing_file(self):
        import sys

        from perf.elf import resolve_exec

        path = resolve_exec(sys.executable)
        self.assertTrue(path)

    def test_align_helpers(self):
        from perf.elf import align_down, align_up

        self.assertEqual(align_down(0x1234, 0x1000), 0x1000)
        self.assertEqual(align_up(0x1234, 0x1000), 0x2000)
        self.assertEqual(align_up(0x2000, 0x1000), 0x2000)

    def test_file_type_helpers_on_non_elf(self):
        import tempfile  # pylint: disable=redefined-outer-name
        from pathlib import Path

        from perf.elf import (
            is_archive,
            is_pie,
            is_relocatable,
            is_shared_library,
            needs_link,
        )

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "not_elf.bin"
            p.write_bytes(b"not an elf")
            self.assertFalse(is_archive(str(p)))
            self.assertFalse(is_relocatable(str(p)))
            self.assertFalse(is_pie(str(p)))
            self.assertFalse(is_shared_library(str(p)))
            self.assertFalse(needs_link(str(p)))


class TestRegion(unittest.TestCase):
    def test_region_parses_begin_end(self):
        from perf.elf import region

        self.assertEqual(region("foo..bar"), ("foo", "bar"))
        self.assertEqual(region(("foo", "bar")), ("foo", "bar"))
        self.assertEqual(region("foo", "bar"), ("foo", "bar"))
        self.assertIsNone(region(""))

    def test_region_rejects_invalid_input(self):
        from perf.elf import region

        with self.assertRaises(ValueError):
            region("foo..")
        with self.assertRaises(ValueError):
            region(("foo",))


class TestHexAddresses(unittest.TestCase):
    def test_formats_int_columns(self):
        import pandas as pd

        from perf.elf import hex_addresses

        df = pd.DataFrame({"begin": [4096, 8192], "name": ["a", "b"]})
        out = hex_addresses(df)
        self.assertEqual(out["begin"].tolist(), ["0x1000", "0x2000"])
        self.assertEqual(out["name"].tolist(), ["a", "b"])

    def test_missing_column_skipped(self):
        import pandas as pd

        from perf.elf import hex_addresses

        df = pd.DataFrame({"name": ["a"]})
        out = hex_addresses(df, columns=("begin",))
        self.assertEqual(out["name"].tolist(), ["a"])

    def test_does_not_mutate_input(self):
        import pandas as pd

        from perf.elf import hex_addresses

        df = pd.DataFrame({"begin": [4096]})
        hex_addresses(df)
        self.assertEqual(df["begin"].tolist(), [4096])


class TestFunctionsCacheConcurrency(unittest.TestCase):
    def test_functions_cache_releases_lock_during_compute(self):

        info._functions_cached.cache_clear()
        self.addCleanup(info._functions_cached.cache_clear)
        held_during_compute = {}

        real_analyze = info._analyze_functions

        def fake_analyze(symtab, cfg):
            # pylint: disable-next=consider-using-with
            held_during_compute["held"] = info._FUNCTIONS_LOCK.acquire(blocking=False)
            if held_during_compute["held"]:
                info._FUNCTIONS_LOCK.release()
            return real_analyze(symtab, cfg)

        with (
            patch("angr.Project"),
            patch.object(
                info, "_analyze_functions", side_effect=fake_analyze
            ) as mock_analyze,
        ):
            mock_analyze.return_value = ({}, {})
            try:
                info._functions_cached(("fake",), ())
            except Exception:
                pass
        self.assertIn("held", held_during_compute)
        self.assertTrue(held_during_compute["held"])


class TestElfProject(unittest.TestCase):
    def test_unsupported_arch_is_a_clear_error(self):
        from perf.elf import elf_project

        with patch("perf.elf.get_arch", side_effect=ValueError("bogus")):
            with self.assertRaisesRegex(ValueError, "no elf fallback"):
                elf_project("a.out")

    def test_elf_project_resolves_the_executable(self):
        from perf.elf import ElfProject, elf_project

        with (
            patch("perf.elf.get_arch"),
            patch("perf.elf.resolve_exec", return_value="/bin/true") as resolve,
            patch("perf.elf._MainObject") as main,
        ):
            project = elf_project("prog")
        self.assertIsInstance(project, ElfProject)
        resolve.assert_called_once_with("prog")
        main.assert_called_once_with("/bin/true")

    def test_main_object_reads_elf_metadata(self):
        import importlib

        info_mod = importlib.import_module("perf.elf")

        class Section:
            name = ".text"

            def __getitem__(self, key):
                return {"sh_offset": 0x1000, "sh_size": 0x200}[key]

        class Elf:
            header = {"e_type": "ET_DYN"}

            def iter_sections(self):
                return iter([Section()])

        with (
            patch.object(info_mod, "ELFFile", return_value=Elf()),
            tempfile.NamedTemporaryFile() as fh,
        ):
            obj = info_mod._MainObject(fh.name)
        self.assertTrue(obj.pic)
        self.assertEqual(obj.mapped_base, info_mod._ANGR_MAIN_BASE)
        self.assertEqual(obj.sections_map[".text"].offset, 0x1000)
        self.assertEqual(obj.sections_map[".text"].filesize, 0x200)

    def test_main_object_no_pie_uses_zero_base(self):
        import importlib

        info_mod = importlib.import_module("perf.elf")
        elf = SimpleNamespace(
            header={"e_type": "ET_EXEC"},
            iter_sections=lambda: iter(()),
        )
        with (
            patch.object(info_mod, "ELFFile", return_value=elf),
            tempfile.NamedTemporaryFile() as fh,
        ):
            obj = info_mod._MainObject(fh.name)
        self.assertFalse(obj.pic)
        self.assertEqual(obj.mapped_base, 0)

    def test_pic_base(self):
        from perf.elf import _pic_base

        with patch(
            "perf.elf.elf_project",
            return_value=SimpleNamespace(
                loader=SimpleNamespace(
                    main_object=SimpleNamespace(pic=True, mapped_base=0x400000)
                )
            ),
        ):
            self.assertEqual(_pic_base("prog"), (True, 0x400000))
        with patch("perf.elf.elf_project", side_effect=ValueError("bad")):
            self.assertEqual(_pic_base("prog"), (False, 0))

    def test_project_loads_without_libraries(self):
        import importlib

        info_mod = importlib.import_module("perf.elf")
        project = object()
        with (
            patch("angr.Project", return_value=project) as load,
            patch("perf.elf.resolve_exec", return_value="/bin/true"),
        ):
            self.assertIs(info_mod._project("prog"), project)
        load.assert_called_once_with(
            "/bin/true", auto_load_libs=False, load_debug_info=False
        )


class TestRelocations(unittest.TestCase):
    def setUp(self):
        import importlib

        self.info = importlib.import_module("perf.elf")
        fd, self.binary = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.remove, self.binary)

        class RelocSection:
            name = ".rela.dyn"

            def __init__(self, relocs, rela=True):
                self._relocs = relocs
                self._rela = rela

            def is_RELA(self):  # pylint: disable=invalid-name
                return self._rela

            def iter_relocations(self):
                if isinstance(self._relocs, Exception):
                    raise self._relocs
                return iter(self._relocs)

        class Elf:
            def __init__(self, sections):
                self._sections = sections

            def iter_sections(self):
                return iter(self._sections)

        self.reloc_section = RelocSection
        self.elf_cls = Elf

    def test_rela_addends_filters_relocations(self):
        relocs = [
            {"r_info_type": 8, "r_offset": 0x1000, "r_addend": 1},
            {"r_info_type": 1, "r_info_sym": 0, "r_offset": 0x1008, "r_addend": 2},
            {"r_info_type": 1, "r_info_sym": 1, "r_offset": 0x1010, "r_addend": 3},
            {"r_info_type": 7, "r_offset": 0x1018, "r_addend": 4},
            {"r_info_type": "bad", "r_offset": 0x1020},
            {"r_info_type": 8, "r_offset": "bad"},
            {"r_info_type": 8, "r_offset": 0x2000, "r_addend": 5},
            {"r_info_type": 8, "r_offset": 0x1028, "r_addend": "bad"},
            {
                "r_info_type": 1,
                "r_info_sym": "bad",
                "r_offset": 0x1030,
                "r_addend": 6,
            },
        ]
        elf = self.elf_cls([self.reloc_section(relocs)])
        with (
            patch.object(self.info, "ELFFile", return_value=elf),
            patch.object(self.info, "RelocationSection", self.reloc_section),
        ):
            out = self.info._rela_addends(self.binary, 0x1000, 0x2000)
        self.assertEqual(out, {0x1000: 1, 0x1008: 2})

    def test_rela_addends_skips_unusable_sections(self):
        class BadName:
            @property
            def name(self):
                raise RuntimeError("bad")

            def is_RELA(self):  # pylint: disable=invalid-name
                return True

            def iter_relocations(self):
                return iter(())

        sections = [
            BadName(),
            SimpleNamespace(name=".rela.plt"),
            self.reloc_section([], rela=False),
            SimpleNamespace(name=".text"),
            self.reloc_section([], rela=True),
            self.reloc_section(RuntimeError("bad")),
        ]
        sections[1].is_RELA = lambda: True
        sections[1].iter_relocations = lambda: iter(())
        elf = self.elf_cls(sections)
        with (
            patch.object(self.info, "ELFFile", return_value=elf),
            patch.object(self.info, "RelocationSection", self.reloc_section),
        ):
            self.assertEqual(self.info._rela_addends(self.binary, 0, 1), {})

    def test_rela_addends_tolerates_bad_binaries(self):
        with patch.object(self.info, "ELFFile", side_effect=ValueError("not an elf")):
            self.assertEqual(self.info._rela_addends(self.binary, 0, 1), {})
        self.assertEqual(self.info._rela_addends("/nonexistent-perf-test", 0, 1), {})

    def test_label_section_range(self):
        header = {"sh_addr": 0x400000, "sh_offset": 0x10, "sh_size": 0x20}
        section = SimpleNamespace(header=header)
        elf = SimpleNamespace(get_section_by_name=lambda label: section)
        with patch.object(self.info, "ELFFile", return_value=elf):
            self.assertEqual(
                self.info._label_section_range(self.binary, ".perf.label"),
                (0x400000, 0x10, 0x20),
            )
        with patch.object(
            self.info,
            "ELFFile",
            return_value=SimpleNamespace(get_section_by_name=lambda label: None),
        ):
            self.assertIsNone(
                self.info._label_section_range(self.binary, ".perf.label")
            )
        with patch.object(self.info, "ELFFile", side_effect=ValueError("bad")):
            self.assertIsNone(
                self.info._label_section_range(self.binary, ".perf.label")
            )


class TestLabelRelocations(unittest.TestCase):
    def _project(self, blob):
        project = Mock()
        obj = project.loader.main_object
        obj.binary = _write_binary(self, blob)
        obj.mapped_base = 0
        obj.pic = False
        obj.sections_map = {".perf.label": Mock(offset=0, filesize=len(blob))}
        return project

    def test_relocated_label_addresses_use_their_addends(self):
        blob = struct.pack("<Q", 0x1234) + b"main\0"
        project = self._project(blob)
        with (
            patch(
                "perf.elf._label_section_range",
                return_value=(0x400000, 0, 9),
            ),
            patch(
                "perf.elf._rela_addends",
                return_value={0x400000: 0x5000},
            ),
        ):
            self.assertEqual(perf_labels(project), [("main", 0x5000)])

    def test_relocation_errors_fall_back_to_the_raw_address(self):
        blob = struct.pack("<Q", 0x1234) + b"main\0"
        project = self._project(blob)
        with patch(
            "perf.elf._label_section_range",
            side_effect=ValueError("bad"),
        ):
            self.assertEqual(perf_labels(project), [("main", 0x1234)])

        class BrokenAddends(dict):
            def get(self, key):
                raise RuntimeError("bad")

        with (
            patch(
                "perf.elf._label_section_range",
                return_value=(0x400000, 0, 9),
            ),
            patch(
                "perf.elf._rela_addends",
                return_value=BrokenAddends(),
            ),
        ):
            self.assertEqual(perf_labels(project), [("main", 0x1234)])

    def test_rela_addends_errors_are_ignored(self):
        blob = struct.pack("<Q", 0x1234) + b"main\0"
        project = self._project(blob)
        with (
            patch(
                "perf.elf._label_section_range",
                return_value=(0x400000, 0, 9),
            ),
            patch(
                "perf.elf._rela_addends",
                side_effect=ValueError("bad"),
            ),
        ):
            self.assertEqual(perf_labels(project), [("main", 0x1234)])


class TestFunctionTables(unittest.TestCase):
    def setUp(self):
        import importlib

        self.info = importlib.import_module("perf.elf")
        self.info._functions_cached.cache_clear()
        self.addCleanup(self.info._functions_cached.cache_clear)

    @staticmethod
    def _project(binary="/bin/true"):
        project = Mock()
        project.loader.main_object.binary = binary
        return project

    def test_fast_mode_uses_the_symbol_table(self):
        with (
            patch.object(self.info, "_symtab_functions", return_value=[(1, 1, "f")]),
            patch.object(
                self.info,
                "_symtab_only_functions",
                return_value=({"f": (1, 2)}, {}),
            ) as fast,
        ):
            self.assertEqual(
                self.info.functions(self._project(), fast=True),
                ({"f": (1, 2)}, {}),
            )
        fast.assert_called_once()

    def test_large_binaries_use_the_symbol_table(self):
        project = self._project()
        with (
            patch.object(self.info.os.path, "getsize", return_value=2 * 1024 * 1024),
            patch.object(self.info, "_symtab_functions", return_value=[(1, 1, "f")]),
            patch.object(
                self.info,
                "_symtab_only_functions",
                return_value=({"f": (1, 2)}, {}),
            ) as fast,
        ):
            self.assertEqual(self.info.functions(project), ({"f": (1, 2)}, {}))
        fast.assert_called_once()

    def test_shared_libraries_use_the_symbol_table(self):
        project = self._project("/tmp/libperf-test.so")
        with (
            patch.object(self.info, "is_shared_library", return_value=True),
            patch.object(self.info, "_symtab_functions", return_value=[(1, 1, "f")]),
            patch.object(
                self.info,
                "_symtab_only_functions",
                return_value=({"f": (1, 2)}, {}),
            ) as fast,
        ):
            self.assertEqual(self.info.functions(project), ({"f": (1, 2)}, {}))
        fast.assert_called_once()

    def test_shared_detection_failure_falls_back_to_the_cfg(self):
        project = self._project()
        with (
            patch.object(self.info.os.path, "getsize", return_value=1),
            patch.object(
                self.info, "is_shared_library", side_effect=RuntimeError("bad")
            ),
            patch.object(self.info, "_symtab_functions", return_value=[]),
            patch.object(
                self.info,
                "_analyze_functions",
                return_value=({"f": (1, 2)}, {}),
            ) as analyze,
        ):
            self.assertEqual(
                self.info.functions(project, fast=True), ({"f": (1, 2)}, {})
            )
        analyze.assert_called_once()

    def test_cache_key_and_memoized_path(self):
        project = self._project()
        stat = SimpleNamespace(st_dev=1, st_ino=2, st_size=3, st_mtime_ns=4)
        with (
            patch.object(self.info.os.path, "getsize", return_value=10),
            patch.object(self.info.os, "stat", return_value=stat),
            patch.object(self.info, "_symtab_functions", return_value=[]),
            patch.object(
                self.info,
                "_functions_cached",
                return_value=({"f": (1, 2)}, {"f": "proto"}),
            ) as cached,
        ):
            self.assertEqual(
                self.info.functions(project), ({"f": (1, 2)}, {"f": "proto"})
            )
        cached.assert_called_once_with(("/bin/true", 1, 2, 3, 4), [])

    def test_functions_cached_hits_and_copies(self):
        self.info._functions_cached.cache_clear()
        cfg = Mock()
        with (
            patch("angr.Project") as load,
            patch.object(
                self.info,
                "_analyze_functions",
                return_value=({"f": (1, 2)}, {}),
            ),
        ):
            load.return_value.analyses.CFGFast.return_value = cfg
            first = self.info._functions_cached(("prog", 1, 2, 3, 4), ())
            self.assertEqual(first, ({"f": (1, 2)}, {}))
            first[0]["f"] = (9, 9)
            second = self.info._functions_cached(("prog", 1, 2, 3, 4), ())
            self.assertEqual(second, ({"f": (1, 2)}, {}))
        self.assertEqual(load.call_count, 1)

    def test_functions_cache_is_unlimited(self):
        self.info._functions_cached.cache_clear()
        with (
            patch("angr.Project"),
            patch.object(
                self.info, "_analyze_functions", return_value=({"f": (1, 2)}, {})
            ),
        ):
            for index in range(12):
                self.info._functions_cached((str(index),), ())
        self.assertEqual(self.info._functions_cached.cache_info().currsize, 12)

    def test_analyze_functions_merges_symbols_and_prototypes(self):
        class Block:
            def __init__(self, addr, size):
                self.addr = addr
                self.size = size

        class Func:
            def __init__(self, name, addr, blocks, prototype=None):
                self.name = name
                self.addr = addr
                self.blocks = blocks
                self.prototype = prototype

        good = Func(
            "good",
            0x1000,
            [Block(0x1000, 4), Block(0x1004, 4)],
            prototype="int good()",
        )
        broken = Func("broken", 0x2000, [])
        broken.blocks = Mock(side_effect=RuntimeError("bad"))
        cfg = SimpleNamespace(
            kb=SimpleNamespace(
                functions={
                    0x1000: good,
                    0x2000: broken,
                    0x3000: Func("", 0x3000, []),
                    0x4000: Func("Unresolvable_1", 0x4000, []),
                }
            )
        )
        symtab = [(0x1000, 8, "_Z4goodv"), (0x2000, 4, "raw")]
        found, prototypes = self.info._analyze_functions(symtab, cfg)
        self.assertIn("_Z4goodv", found)
        self.assertIn("good()", found)
        self.assertEqual(found["_Z4goodv"], (0x1000, 0x1008))
        self.assertEqual(found["raw"], (0x2000, 0x2004))
        self.assertNotIn("", found)
        self.assertNotIn("Unresolvable_1", found)
        self.assertEqual(prototypes, {"good": "int good()"})

    def test_symbol_table_function_filters(self):
        def sym(name, value, size, typ="STT_FUNC", shndx="SHN_TEXT"):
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
            sym("ok", 0x1000, 8),
            sym("undef", 0x1000, 8, shndx="SHN_UNDEF"),
            sym("abs", 0x1000, 8, shndx="SHN_ABS"),
            sym("common", 0x1000, 8, shndx="SHN_COMMON"),
            sym("object", 0x1000, 8, typ="STT_OBJECT"),
            sym("zero", 0x1000, 0),
            sym("", 0x1000, 8),
            SimpleNamespace(name="bad", entry={}),
        ]
        section = SimpleNamespace(iter_symbols=lambda: iter(symbols))
        elf = SimpleNamespace(get_section_by_name=lambda name: section)
        project = self._project()
        project.loader.main_object.mapped_base = 0x400000
        project.loader.main_object.pic = True
        with patch.object(self.info, "ELFFile", return_value=elf):
            got = list(self.info._symtab_functions(project))
        self.assertEqual(got, [(0x401000, 8, "ok")])

    def test_symtab_only_functions_demangles_and_deduplicates(self):
        symtab = [
            (0x1000, 8, "_Z3fooi"),
            (0x1000, 8, "foo"),
            (0x2000, 4, "bar"),
        ]
        found, prototypes = self.info._symtab_only_functions(None, symtab)
        self.assertIn("_Z3fooi", found)
        self.assertIn("foo(int)", found)
        self.assertEqual(found["bar"], (0x2000, 0x2004))
        self.assertEqual(prototypes, {})
        self.assertTrue(self.info._is_function_type("STT_GNU_IFUNC"))
        self.assertFalse(self.info._is_function_type("STT_OBJECT"))


class TestTargetsRegions(unittest.TestCase):
    def test_range_falls_back_when_functions_fail(self):
        with (
            patch("perf.elf.perf_labels", return_value=[]),
            patch("perf.elf.functions", side_effect=RuntimeError("bad")),
        ):
            self.assertEqual(list(targets(None, "missing..0x2000")), [])

    def test_short_signature_matches(self):
        funcs = {"foo(int)": (0x1000, 0x1010)}
        self.assertEqual(
            list(targets(None, "foo", funcs=funcs)),
            [("foo(int)", 0x1000, 0x1010)],
        )

    def test_numeric_target_inside_a_function(self):
        funcs = {"f": (0x1000, 0x2000)}
        self.assertEqual(
            list(targets(None, "0x1500", funcs=funcs)),
            [("f", 0x1000, 0x2000)],
        )
        self.assertEqual(
            list(targets(None, "0x5000", funcs=funcs)),
            [("0x5000", 0x5000, 0x5001)],
        )

    def test_region_endpoint_resolution(self):
        from perf.elf import _region_endpoint

        entries = {"f": (0x1000, 0x2000), "ns::foo(int)": (0x3000, 0x4000)}
        self.assertEqual(_region_endpoint("0x1234", {}, {}, True), 0x1234)
        self.assertEqual(_region_endpoint("label", {"label": 0x10}, {}, True), 0x10)
        self.assertEqual(_region_endpoint("f", {}, entries, True), 0x1000)
        self.assertEqual(_region_endpoint("f", {}, entries, False), 0x2000)
        self.assertEqual(_region_endpoint("ns::foo(int)", {}, entries, True), 0x3000)
        self.assertEqual(_region_endpoint("ns::foo(...)", {}, entries, False), 0x4000)
        self.assertEqual(_region_endpoint("ns::foo", {}, {}, False), None)
        self.assertEqual(_region_endpoint("", {}, {}, False), None)
        self.assertEqual(_region_endpoint("f+0x20", {}, entries, True), 0x1020)
        self.assertEqual(_region_endpoint("f+0x20", {}, entries, False), 0x1020)
        self.assertEqual(_region_endpoint("0x1234+0x10", {}, {}, True), 0x1244)
        self.assertEqual(_region_endpoint("0x1234-16", {}, {}, False), 0x1224)

    def test_region_endpoint_cloned_labels_follow_side(self):
        from perf.elf import _region_endpoint

        addrs = {"hot": [100, 200, 300]}
        self.assertEqual(_region_endpoint("hot", addrs, {}, True), 100)
        self.assertEqual(_region_endpoint("hot", addrs, {}, False), 300)
        self.assertEqual(_region_endpoint("hot+5", addrs, {}, True), 105)
        self.assertEqual(_region_endpoint("hot+5", addrs, {}, False), 305)

    def test_region_endpoint_rejects_ambiguous_short_names(self):
        from perf.elf import _region_endpoint

        entries = {"a::foo": (0x1000, 0x1100), "b::foo": (0x2000, 0x2100)}
        self.assertIsNone(_region_endpoint("foo", {}, entries, True))

    def test_metadata_skips_duplicate_function_ranges(self):
        from perf.elf import metadata

        with (
            patch("perf.elf._project"),
            patch("perf.elf.perf_labels", return_value=[]),
            patch(
                "perf.elf.functions",
                return_value=(
                    {"a": (0x401000, 0x401010), "b": (0x401000, 0x401010)},
                    {},
                ),
            ),
        ):
            df = metadata("a.out")
        self.assertEqual(len(df), 1)
        self.assertEqual(df.iloc[0]["name"], "a")

    def test_safe_labels_and_span_errors(self):
        from perf.elf import _safe_labels

        with patch("perf.elf.perf_labels", side_effect=RuntimeError("bad")):
            self.assertEqual(_safe_labels(None), [])
        project = Mock()
        project.loader.main_object.mapped_base = Mock(side_effect=ValueError("bad"))
        self.assertEqual(_span(project, "x", 1, 2), ("x", 1, 2))

    def test_inverted_and_cloned_labels(self):
        from perf.elf import _cloned_labels, _inverted_pairs

        entries = [
            ("foo_begin", 0x2000),
            ("foo_end", 0x1000),
            ("bar_begin", 0x1000),
            ("bar_end", 0x2000),
            ("dup", 0x3000),
            ("dup", 0x4000),
        ]
        self.assertEqual(_inverted_pairs(entries), [("foo", 0x2000, 0x1000)])
        self.assertEqual(_cloned_labels(entries), [("dup", [0x3000, 0x4000])])


class TestHexAddressFallbacks(unittest.TestCase):
    def test_numeric_conversion_fallback(self):
        import pandas as pd

        from perf.elf import hex_addresses

        df = pd.DataFrame({"begin": ["4096"]})
        with patch.object(pd, "to_numeric", side_effect=ValueError("bad")):
            out = hex_addresses(df)
        self.assertEqual(out["begin"].tolist(), ["0x1000"])

    def test_unconvertible_values_are_left_alone(self):
        import pandas as pd

        from perf.elf import hex_addresses

        df = pd.DataFrame({"begin": ["nope"]})
        with patch.object(pd, "to_numeric", side_effect=ValueError("bad")):
            out = hex_addresses(df)
        self.assertEqual(out["begin"].tolist(), ["nope"])


class TestTargetsErrorPaths(unittest.TestCase):
    def test_function_lookup_failure_is_contained(self):
        with patch.object(info, "functions", side_effect=RuntimeError("bad")):
            self.assertEqual(list(info.targets(None, "missing")), [])

    def test_short_name_and_signature_match(self):
        funcs = {"foo": (0x1000, 0x1010)}
        self.assertEqual(
            list(info.targets(None, "foo(int)", funcs=funcs)),
            [("foo", 0x1000, 0x1010)],
        )

    def test_bad_function_bounds_are_skipped(self):
        funcs = {"bad": ("nope", 0x10)}
        self.assertEqual(
            list(info.targets(None, "0x5", funcs=funcs)),
            [("0x5", 0x5, 0x6)],
        )

    def test_region_short_label_and_function_endpoints(self):
        self.assertEqual(
            info._region_endpoint("foo(int)", {"foo": 0x10}, {}, True), 0x10
        )
        self.assertEqual(
            info._region_endpoint(
                "foo(int)", {}, {"foo": (0x20, 0x30)}, is_begin=False
            ),
            0x30,
        )


class TestMetadataWarnings(unittest.TestCase):
    def test_cloned_labels_are_reported(self):
        with (
            patch.object(info, "_project"),
            patch.object(
                info,
                "perf_labels",
                return_value=[("hot", 0x1000), ("hot", 0x2000)],
            ),
            patch.object(info, "functions", return_value=({}, {})),
            patch("sys.stderr", io.StringIO()) as err,
        ):
            info.metadata("a.out")
        self.assertIn("marked 2 times", err.getvalue())


class TestFunctionsCachedRace(unittest.TestCase):
    def test_cached_entries_are_returned_as_copies(self):
        found = {"f": (0x1000, 0x1010)}
        project = SimpleNamespace(analyses=SimpleNamespace(CFGFast=SimpleNamespace))
        info._functions_cached.cache_clear()
        self.addCleanup(info._functions_cached.cache_clear)
        with (
            patch("angr.Project", return_value=project),
            patch.object(info, "_analyze_functions", return_value=(found, {})),
        ):
            out = info._functions_cached(("k",), [])
            out[0]["new"] = (0, 1)
            again = info._functions_cached(("k",), [])
        self.assertEqual(again, (found, {}))


class TestElfPureHelpers(unittest.TestCase):
    def test_resolve_exec_uses_path(self):
        import shutil

        path = shutil.which("ls")
        if path:
            self.assertEqual(info.resolve_exec("ls"), "ls")

    def test_resolve_exec_absolute(self):
        import shutil

        path = shutil.which("ls")
        if path:
            resolved = info.resolve_exec(path)
            self.assertTrue(os.path.isabs(resolved))
            self.assertTrue(os.path.exists(resolved))

    def test_is_pie_and_image_end_on_system_binary(self):
        import shutil

        path = shutil.which("ls")
        if not path:
            self.skipTest("ls not found")
        self.assertIsInstance(info.is_pie(path), bool)
        end = info.image_end(path)
        self.assertIsInstance(end, int)
        self.assertGreater(end, 0)

    def test_region(self):
        self.assertEqual(info.region(0x1000, 0x1010), ("4096", "4112"))
        self.assertEqual(info.region("bad"), "bad")


class TestElfMappingAndNameHelpers(unittest.TestCase):
    def test_align_helpers(self):
        self.assertEqual(info.align_down(0x1234, 0x1000), 0x1000)
        self.assertEqual(info.align_up(0x1234, 0x1000), 0x2000)

    def test_perf_map_path_and_write(self):
        path = info.perf_map_path(12345)
        self.assertTrue(path.endswith("12345.map"))
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "perf.map")
            info.write_perf_map(
                [(0x10, 4, "foo"), ("bad", 1, "skip")], path=out, append=False
            )
            with open(out, encoding="utf-8") as f:
                data = f.read()
        self.assertIn("10 4 foo", data)

    def test_is_relocatable_and_archive(self):
        with tempfile.TemporaryDirectory() as td:
            obj = os.path.join(td, "a.o")
            with open(obj, "wb") as f:
                f.write(b"!<arch>\nrest")
            self.assertTrue(info.is_archive(obj))
            self.assertFalse(info.is_relocatable(obj))
            bad = os.path.join(td, "b.txt")
            with open(bad, "wb") as f:
                f.write(b"hello")
            self.assertFalse(info.is_archive(bad))
            self.assertFalse(info.needs_link(bad))

    def test_clone_helpers(self):
        self.assertTrue(info._is_clone("foo[clone .cold]"))
        self.assertTrue(info._is_clone("foo.constprop.0"))
        self.assertFalse(info._is_clone("foo"))
        cands = [("foo[clone .cold]", 1), ("foo", 2)]
        self.assertEqual(info._prefer_uncloned(cands), [("foo", 2)])

    def test_demangled_names(self):
        self.assertEqual(info._demangled_names("plain"), {"plain"})
        names = info._demangled_names("_Z3foov")
        self.assertIn("_Z3foov", names)


class TestElfSymbolAndRegionHelpers(unittest.TestCase):
    def test_short_symbol(self):
        self.assertEqual(info._short_symbol("plain"), "plain")
        self.assertIn("@", info._short_symbol("foo@@GLIBC_2.2.5"))

    def test_is_shared_library(self):
        import shutil

        path = shutil.which("ls")
        if path:
            self.assertFalse(info.is_shared_library(path))

    def test_parse_region_addr_and_offset(self):
        self.assertEqual(info._parse_region_addr("0x10"), 16)
        self.assertEqual(info._parse_region_addr("16"), 16)
        self.assertIsNone(info._parse_region_addr("abc"))
        self.assertIsNone(info._region_offset("0x10"))

    def test_shared_libraries_on_binary(self):
        import shutil

        path = shutil.which("ls")
        if not path:
            self.skipTest("ls not found")
        libs = info.shared_libraries(path)
        self.assertIsInstance(libs, list)


class TestElfMetadataHelpers(unittest.TestCase):
    def test_hex_addresses_no_columns(self):
        import pandas as pd

        df = pd.DataFrame({"a": [1]})
        out = info.hex_addresses(df, columns=["missing"])
        self.assertTrue(out.equals(df))

    def test_write_perf_map_append(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "perf.map")
            info.write_perf_map([(1, 2, "a")], path=out, append=False)
            info.write_perf_map([(3, 4, "b")], path=out, append=True)
            with open(out, encoding="utf-8") as fh:
                data = fh.read()
        self.assertIn("1 2 a", data)
        self.assertIn("3 4 b", data)


class TestElfMapAndResolveHelpers(unittest.TestCase):
    def test_perf_map_path_default_pid(self):
        path = info.perf_map_path()
        self.assertIn(str(os.getpid()), path)

    def test_resolve_exec_real_binary(self):
        import shutil

        path = shutil.which("ls")
        if not path:
            self.skipTest("ls not found")
        resolved = info.resolve_exec(path)
        self.assertTrue(os.path.exists(resolved))


class TestElfMetadata(unittest.TestCase):
    def test_metadata_on_system_binary(self):
        import shutil

        path = shutil.which("ls")
        if not path:
            self.skipTest("ls not found")
        df = info.metadata(path)
        self.assertIn("name", df.columns)
        self.assertIn("kind", df.columns)

    def test_hex_addresses_formats_columns(self):
        import pandas as pd

        df = pd.DataFrame({"begin": [16], "end": [32], "name": ["x"]})
        out = info.hex_addresses(df, columns=["begin", "end"])
        self.assertEqual(out.loc[0, "begin"], "0x10")
        self.assertEqual(out.loc[0, "end"], "0x20")


class TestElfSharedLibraryHelpers(unittest.TestCase):
    def test_load_shared_libraries_empty(self):
        self.assertEqual(info.load_shared_libraries([]), {})

    def test_shared_library_detection(self):
        import ctypes.util

        name = ctypes.util.find_library("c")
        if not name:
            self.skipTest("libc not found")
        path = None
        maps = "/proc/self/maps"
        if os.path.exists(maps):
            with open(maps, encoding="utf-8") as fh:
                for line in fh:
                    parts = line.strip().split()
                    if len(parts) < 6:
                        continue
                    candidate = parts[-1]
                    if os.path.basename(candidate).startswith(
                        "libc"
                    ) and os.path.exists(candidate):
                        path = candidate
                        break
        if path is None:
            self.skipTest("libc path not found")
        self.assertTrue(info.is_shared_library(path))
        self.assertIsInstance(info.image_end(path), int)

    def test_resolve_exec_missing_returns_name(self):
        self.assertEqual(
            info.resolve_exec("definitely-missing-binary-xyz-123"),
            "definitely-missing-binary-xyz-123",
        )


class TestRandomizeLayout(unittest.TestCase):
    def _layout_elf(self, codes=None):
        import ctypes

        elf = info.Elf.__new__(info.Elf)
        elf.loader = SimpleNamespace(main_object=SimpleNamespace(mapped_base=0))
        elf.arch = SimpleNamespace(
            disassembler=lambda: SimpleNamespace(detail=False),
            layout_hazard=lambda code, in_image, md=None: False,
            _BRANCH_REACH=1 << 30,
            _FILL_BYTE=0xCC,
        )
        elf.runtime_base = 0x555555554000
        elf.mapped_regions = []
        elf.is_pie = False
        elf.moved_functions = {"stale": 1}
        elf.layout_names = {"stale": 1}
        elf.writes = []
        buf = ctypes.create_string_buffer(1 << 20)
        elf.buf = buf
        region = ctypes.addressof(buf)
        elf.region = region
        data = dict(codes or {})
        elf._text_range = lambda: (0, 0x10000)
        elf.segment_runtime_ranges = lambda: [(0, 0x10000, 0, "RX")]
        elf.runtime_addr = int
        elf.read_memory = lambda addr, size: data.get(addr, b"")[:size]
        elf.write_memory = lambda addr, blob: elf.writes.append((addr, bytes(blob)))
        elf._relocate_blob = lambda code, fs, new_base, reloc_map, md, orig_base: code
        elf.mmap = lambda *args: region
        return elf

    def test_randomize_layout_moves_functions(self):

        elf = self._layout_elf({0x1000: b"\x90\x90\x90\xc3"})
        result = elf.randomize_layout({"foo": (0x1000, 0x1004)}, seed=42)
        self.assertEqual(list(result), ["foo"])
        new_base = result["foo"]
        self.assertTrue(elf.region <= new_base < elf.region + (1 << 20))
        self.assertEqual(elf.layout_names, result)
        self.assertEqual(elf.moved_functions, {0x1000: (0x1004, new_base)})
        self.assertEqual(elf.writes, [(new_base, b"\x90\x90\x90\xc3")])
        self.assertEqual(len(elf.mapped_regions), 1)
        self.assertEqual(elf.mapped_regions[0][0], elf.region)

    def test_randomize_layout_rejects_bad_arguments(self):

        elf = self._layout_elf()
        with self.assertRaises(ValueError):
            elf.randomize_layout({}, alignment=16)
        with self.assertRaises(TypeError):
            elf.randomize_layout({}, bogus=1)
        with self.assertRaises(ValueError):
            elf.randomize_layout({}, align="nope")
        with self.assertRaises(ValueError):
            elf.randomize_layout({}, align=3)
        with self.assertRaises(ValueError):
            elf.randomize_layout({}, align=0)
        elf.runtime_base = 0
        with self.assertRaises(RuntimeError):
            elf.randomize_layout({})

    def test_randomize_layout_empty_and_filtered_inputs(self):

        elf = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        self.assertEqual(elf.randomize_layout(None, seed=1), {})
        self.assertEqual(elf.moved_functions, {})
        self.assertEqual(elf.randomize_layout({"foo": (0x1000, 0x1000)}), {})
        self.assertEqual(elf.randomize_layout({"foo": (0x1004, 0x1000)}), {})
        self.assertEqual(elf.randomize_layout({"foo": ("bad",)}), {})
        self.assertEqual(elf.randomize_layout({"plt_helper": (0x1000, 0x1004)}), {})
        self.assertEqual(elf.randomize_layout({"far": (0x90000, 0x90004)}), {})

    def test_randomize_layout_without_text_range_uses_segments(self):

        elf = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        elf._text_range = lambda: None
        result = elf.randomize_layout({"foo": (0x1000, 0x1004)}, seed=3)
        self.assertEqual(list(result), ["foo"])
        elf2 = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        elf2._text_range = lambda: None
        elf2.segment_runtime_ranges = lambda: [(0, 0x10000, 0, "RW")]
        self.assertEqual(elf2.randomize_layout({"foo": (0x1000, 0x1004)}), {})

    def test_randomize_layout_skips_unreadable_hazardous_and_jump_table(self):

        elf = self._layout_elf({0x2000: b"\xc3\x90\x90\x90"})

        def read_memory(addr, size):
            if addr == 0x1000:
                raise ValueError("gone")
            return b"\xc3\x90\x90\x90"[:size]

        elf.read_memory = read_memory
        result = elf.randomize_layout(
            {"foo": (0x1000, 0x1004), "bar": (0x2000, 0x2004)}, seed=5
        )
        self.assertEqual(list(result), ["bar"])
        elf.arch.layout_hazard = lambda code, in_image, md=None: not in_image(0x1000)
        result = elf.randomize_layout({"bar": (0x2000, 0x2004)}, seed=5)
        self.assertEqual(list(result), ["bar"])
        elf.arch.layout_hazard = lambda code, in_image, md=None: in_image(0x1000)
        self.assertEqual(elf.randomize_layout({"bar": (0x2000, 0x2004)}), {})
        elf.arch.layout_hazard = lambda code, in_image, md=None: False
        elf.arch.has_jump_table = lambda code, fs: False
        result = elf.randomize_layout({"bar": (0x2000, 0x2004)}, seed=5)
        self.assertEqual(list(result), ["bar"])
        hazardous = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        hazardous.arch = SimpleNamespace(
            disassembler=lambda: SimpleNamespace(detail=False),
            layout_hazard=lambda code, in_image, md=None: True,
            _BRANCH_REACH=1 << 30,
            _FILL_BYTE=0xCC,
        )
        self.assertEqual(hazardous.randomize_layout({"foo": (0x1000, 0x1004)}), {})
        jumpy = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        jumpy.arch = SimpleNamespace(
            disassembler=lambda: SimpleNamespace(detail=False),
            layout_hazard=lambda code, in_image, md=None: False,
            has_jump_table=lambda code, fs: True,
            _BRANCH_REACH=1 << 30,
            _FILL_BYTE=0xCC,
        )
        self.assertEqual(jumpy.randomize_layout({"foo": (0x1000, 0x1004)}), {})
        broken = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        broken.arch = SimpleNamespace(
            disassembler=lambda: SimpleNamespace(detail=False),
            layout_hazard=lambda code, in_image, md=None: False,
            has_jump_table=Mock(side_effect=RuntimeError("boom")),
            _BRANCH_REACH=1 << 30,
            _FILL_BYTE=0xCC,
        )
        self.assertEqual(broken.randomize_layout({"foo": (0x1000, 0x1004)}), {})

    def test_randomize_layout_retries_unrelocatable_blobs(self):

        elf = self._layout_elf(
            {0x1000: b"\xc3\x90\x90\x90", 0x2000: b"\xc3\x90\x90\x90"}
        )
        calls = []

        def relocate(code, fs, new_base, reloc_map, md, orig_base):
            calls.append(fs)
            if fs == 0x1000:
                raise info._Unrelocatable("never")
            return code

        elf._relocate_blob = relocate
        result = elf.randomize_layout(
            {"foo": (0x1000, 0x1004), "bar": (0x2000, 0x2004)}, seed=7
        )
        self.assertEqual(list(result), ["bar"])
        self.assertEqual(elf.writes[0][1], b"\xc3\x90\x90\x90")
        elf._relocate_blob = Mock(side_effect=info._Unrelocatable("never"))
        self.assertEqual(elf.randomize_layout({"foo": (0x1000, 0x1004)}, seed=7), {})
        self.assertEqual(elf.moved_functions, {})

    def test_randomize_layout_pie_and_broken_loader(self):

        elf = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        elf.is_pie = True
        elf.loader = SimpleNamespace(main_object=SimpleNamespace(mapped_base=0x10000))
        result = elf.randomize_layout({"foo": (0x11000, 0x11004)}, seed=9)
        self.assertEqual(list(result), ["foo"])
        self.assertEqual(list(elf.moved_functions), [0x1000])
        broken = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        broken.loader = None
        result = broken.randomize_layout({"foo": (0x1000, 0x1004)}, seed=9)
        self.assertEqual(list(result), ["foo"])

    def test_randomize_layout_mapping_failure(self):
        import ctypes

        elf = self._layout_elf({0x1000: b"\xc3\x90\x90\x90"})
        elf.mmap = lambda *args: ctypes.c_void_p(-1).value
        with self.assertRaises(OSError):
            elf.randomize_layout({"foo": (0x1000, 0x1004)}, seed=11)


class TestElfFakeMethods(unittest.TestCase):
    def _bare_elf(self):
        elf = info.Elf.__new__(info.Elf)
        elf.loader = SimpleNamespace(
            main_object=SimpleNamespace(mapped_base=0, binary="prog", segments=[])
        )
        elf.arch = SimpleNamespace(_POINTER_SIZE=8)
        elf.runtime_base = 0x400000
        elf.mapped_regions = []
        elf.is_pie = False
        elf.moved_functions = {}
        elf.layout_names = {}
        elf.relocated_units = {}
        elf.stack_base = 1
        elf.stack_top = 2
        elf.writes = []
        return elf

    def test_close_unmaps_regions_and_resets_state(self):
        import ctypes

        elf = self._bare_elf()
        elf.mapped_regions = [
            (0x1000, 0x100),
            (ctypes.c_void_p(0x2000), ctypes.c_size_t(0x100)),
            (SimpleNamespace(value=0x3000), SimpleNamespace(value=0x100)),
            ("bad", "bad"),
            (0, 0x100),
            (0x4000, 0),
        ]
        calls = []

        def munmap(addr, size):
            calls.append((addr.value, size.value))
            if addr.value == 0x3000:
                raise OSError("cannot unmap")

        with patch.object(info.Elf, "munmap", side_effect=munmap):
            elf.close()
        self.assertEqual(calls, [(0x1000, 0x100), (0x2000, 0x100), (0x3000, 0x100)])
        self.assertEqual(elf.mapped_regions, [])
        self.assertEqual(elf.runtime_base, 0)
        self.assertEqual((elf.stack_base, elf.stack_top), (0, 0))
        self.assertEqual(elf.moved_functions, {})
        self.assertEqual(elf.layout_names, {})
        self.assertEqual(elf.relocated_units, {})

    def test_close_without_regions_attribute(self):

        elf = info.Elf.__new__(info.Elf)
        elf.close()
        self.assertEqual(elf.mapped_regions, [])

    def test_write_and_read_memory_roundtrip(self):
        import ctypes

        elf = self._bare_elf()
        buf = ctypes.create_string_buffer(b"\x00" * 8)
        elf.write_memory(ctypes.addressof(buf), "AB")
        elf.write_memory(ctypes.addressof(buf) + 2, b"CD")
        self.assertEqual(buf.raw[:4], b"ABCD")
        self.assertEqual(elf.read_memory(ctypes.addressof(buf), 4), b"ABCD")

    def test_segment_runtime_ranges_flags_and_types(self):

        elf = self._bare_elf()
        elf.loader.main_object.segments = [
            SimpleNamespace(vaddr=0x1000, memsize=0x100, type="PT_LOAD", flags=5),
            SimpleNamespace(vaddr=0x2000, memsize=0x100, type="PT_GNU_STACK"),
            SimpleNamespace(vaddr=0x3000, memsize=0x100),
            SimpleNamespace(
                vaddr=0x4000,
                memsize=0x100,
                type="PT_LOAD",
                header=SimpleNamespace(p_flags=3),
            ),
            SimpleNamespace(vaddr=0x5000, memsize=0x100, type="PT_LOAD", flags="rw-"),
            SimpleNamespace(vaddr=0x6000, memsize=0x100, type="PT_LOAD", flags=None),
        ]
        ranges = elf.segment_runtime_ranges()
        self.assertEqual(
            ranges,
            [
                (0x1000, 0x100, 0x401000, "RX"),
                (0x3000, 0x100, 0x403000, ""),
                (0x4000, 0x100, 0x404000, "WX"),
                (0x5000, 0x100, 0x405000, "rw-"),
                (0x6000, 0x100, 0x406000, ""),
            ],
        )
        elf.runtime_base = 0
        with self.assertRaises(RuntimeError):
            elf.segment_runtime_ranges()

    def test_runtime_addr_hit_and_miss(self):

        elf = self._bare_elf()
        elf.segment_runtime_ranges = lambda: [(0x1000, 0x100, 0x400000, "RX")]
        self.assertEqual(elf.runtime_addr(0x1010), 0x400010)
        with self.assertRaises(ValueError):
            elf.runtime_addr(0x2000)

    def test_text_range_from_section_header(self):

        elf = self._bare_elf()
        elf.loader.main_object.binary = _write_binary(self, b"\x7fELF")
        section = SimpleNamespace(header={"sh_addr": 0x1000, "sh_size": 0x100})
        fake = SimpleNamespace(get_section_by_name=lambda name: section)
        with patch.object(info, "ELFFile", return_value=fake):
            self.assertEqual(elf._text_range(), (0x1000, 0x1100))
        fake_none = SimpleNamespace(get_section_by_name=lambda name: None)
        with patch.object(info, "ELFFile", return_value=fake_none):
            self.assertIsNone(elf._text_range())
        elf.loader.main_object.binary = "/does/not/exist"
        self.assertIsNone(elf._text_range())

    def test_map_code_region_fallback_and_failure(self):
        import ctypes

        elf = self._bare_elf()
        elf.segment_runtime_ranges = lambda: [(0, 0x10000, 0x400000, "RX")]
        buf = ctypes.create_string_buffer(b"\x00" * 0x10000)
        addr = ctypes.addressof(buf)
        elf.mmap = lambda *args: addr
        elf.munmap = lambda *args: 0
        aligned = elf._map_code_region(32, 16)
        self.assertEqual(aligned, (addr + 15) & ~15)
        self.assertEqual(elf.mapped_regions, [(addr, 4096)])
        elf.mmap = lambda *args: ctypes.c_void_p(-1).value
        with self.assertRaises(OSError):
            elf._map_code_region(32, 16)

    def test_apply_copy_copies_and_warns(self):
        import ctypes

        elf = self._bare_elf()
        src = ctypes.create_string_buffer(b"12345678")
        dst = ctypes.create_string_buffer(b"\x00" * 8)
        place = ctypes.addressof(dst)
        sym = SimpleNamespace(name="obj", entry={"st_size": 4})
        with patch.object(
            info, "_resolve_external", return_value=ctypes.addressof(src)
        ):
            elf._apply_copy(place, sym)
        self.assertEqual(dst.raw[:4], b"1234")
        with patch.object(info, "_resolve_external", return_value=None):
            elf._apply_copy(place, sym)
        self.assertEqual(dst.raw[:8], b"\x00" * 8)
        bad_size = SimpleNamespace(name="obj", entry={"st_size": 0})
        with patch.object(
            info, "_resolve_external", return_value=ctypes.addressof(src)
        ):
            elf._apply_copy(place, bad_size)
        self.assertEqual(dst.raw[:8], b"\x00" * 8)
        no_entry = SimpleNamespace(name="obj", entry={})
        dst2 = ctypes.create_string_buffer(b"\x00" * 8)
        with patch.object(
            info, "_resolve_external", return_value=ctypes.addressof(src)
        ):
            elf._apply_copy(ctypes.addressof(dst2), no_entry)
        self.assertEqual(dst2.raw[:8], b"12345678")
        ctypes.memmove(place, b"XYZW", 4)
        with patch.object(
            info,
            "_resolve_external",
            return_value=ctypes.addressof(src),
        ):
            with patch.object(
                info.ctypes, "memmove", side_effect=ctypes.ArgumentError("bad")
            ):
                elf._apply_copy(place, sym)
        self.assertEqual(dst.raw[:8], b"\x00" * 8)

    def test_resolve_ifuncs_limit_and_fallback(self):

        elf = self._bare_elf()
        elf.loader.main_object.binary = "prog"
        symbols = [("a", 1, 1), ("b", 2, 1), ("c", 3, 1)]
        with (
            patch.object(info, "_dlopen_quiet", return_value=Mock()) as dlopen,
            patch.object(info, "_ifunc_symbols", return_value=symbols),
            patch.object(info, "_resolve_external", side_effect={"a": 0xA}.get),
            patch.object(
                info, "_dlsym", side_effect=lambda handle, name: {"b": 0xB}.get(name)
            ),
        ):
            found = elf.resolve_ifuncs(limit=2)
        dlopen.assert_called_once_with("prog")
        self.assertEqual(found, {"a": 0xA, "b": 0xB})
        self.assertEqual(elf.ifuncs, found)

    def test_relocated_addresses_skips_bad_records(self):

        elf = self._bare_elf()
        elf.runtime_addr = lambda addr: addr + 0x400000
        elf.applied_relocs = [
            {"offset": 0x10},
            {"bad": 1},
            42,
            {"offset": "bad"},
        ]
        self.assertEqual(elf.relocated_addresses(), {0x400010})

    def test_perf_map_entries_segments_symbols_and_moved(self):

        elf = self._bare_elf()
        elf.loader.main_object.binary = _write_binary(self, b"\x7fELF")
        elf.segment_runtime_ranges = lambda: [
            (0x1000, 0x100, 0x400000, "RX"),
            (0x2000, 0, 0x401000, "RW"),
        ]
        elf.moved_functions = {0x1000: (0x1010, 0x500000)}
        elf.layout_names = {"foo": 0x500000, "other": 0x600000}

        def sym(name, st_type="STT_FUNC", shndx="1", size=16, value=0x1000):
            return SimpleNamespace(
                name=name,
                entry={
                    "st_info": {"type": st_type},
                    "st_shndx": shndx,
                    "st_size": size,
                    "st_value": value,
                },
            )

        good = sym("func")
        bad_entry = SimpleNamespace(name="bad", entry={})
        symbols = [
            good,
            sym("object", "STT_OBJECT"),
            sym("note", "STT_NOTYPE", value=0x1000),
            bad_entry,
            sym("section", "STT_SECTION"),
            sym("undef", shndx="SHN_UNDEF"),
            sym("", size=16),
            sym("tiny", size=0),
            sym("func"),
        ]
        section = SimpleNamespace(iter_symbols=lambda: iter(symbols))
        fake = SimpleNamespace(
            get_section_by_name=lambda name: section if name == ".symtab" else None
        )

        def get_symbol(name, value=0):
            if name == "object":
                raise ValueError("gone")
            return value + 0x400000

        elf.get_symbol = get_symbol
        binary = os.path.basename(elf.loader.main_object.binary)
        with patch.object(info, "ELFFile", return_value=fake):
            entries = elf.perf_map_entries()
        self.assertEqual(
            entries,
            [
                (0x400000, 0x100, f"perf_exec:{binary}:seg0"),
                (0x401000, 16, "func"),
                (0x401000, 16, "note"),
                (0x500000, 0x10, "foo"),
            ],
        )
        bare = info.Elf.__new__(info.Elf)
        bare.loader = SimpleNamespace(
            main_object=SimpleNamespace(binary="/does/not/exist")
        )
        bare.segment_runtime_ranges = lambda: []
        bare.moved_functions = {}
        bare.layout_names = {}
        self.assertEqual(bare.perf_map_entries(), [])
        self.assertEqual(bare.perf_map_entries(include_symbols=False), [])
        with (
            patch.object(info, "ELFFile", return_value=fake),
            patch.object(info, "write_perf_map", return_value="written") as write,
        ):
            self.assertEqual(elf.write_perf_map(pid=7, path="p"), "written")
        write.assert_called_once()
        self.assertEqual(write.call_args.kwargs["pid"], 7)

    def test_disable_aslr_and_resolve_ifunc_at(self):

        elf = self._bare_elf()
        elf.arch = SimpleNamespace()
        fake_libc = SimpleNamespace(personality=Mock(return_value=0))
        with patch.object(info.Elf, "libc", fake_libc):
            elf._disable_aslr()
        fake_libc.personality.assert_called_once_with(0x40000)
        fake_libc.personality = Mock(side_effect=OSError("nope"))
        with patch.object(info.Elf, "libc", fake_libc):
            elf._disable_aslr()
        elf.ifunc_names = lambda: {0x1000: "foo"}
        with patch.object(info, "_resolve_external", return_value=0xABCD):
            self.assertEqual(elf._resolve_ifunc_at(0x1000, 0x1111), 0xABCD)
        with patch.object(info, "_resolve_external", return_value=None):
            self.assertEqual(elf._resolve_ifunc_at(0x1000, 0x1111), 0x1111)

    def test_place_code_happy_path_and_cache(self):
        import ctypes

        from perf.arch import x86_64 as real_arch

        elf = self._bare_elf()
        elf.arch = real_arch
        source = b"\x55\x48\x89\xe5\x5d\xc3"
        region = ctypes.addressof(ctypes.create_string_buffer(b"\x00" * 4096))
        elf.buf = ctypes.c_char.from_address(region)
        elf.region = region
        elf.runtime_addr = int
        elf.read_memory = lambda addr, size: source[:size]
        elf._map_code_region = lambda size, align: region
        captured = {}

        def relocate_span(blob, fs, new_base, reloc_map, md, orig_base):
            captured["reloc_map"] = reloc_map
            return blob

        elf._relocate_span_blob = relocate_span
        elf.write_memory = lambda addr, blob: elf.writes.append((addr, bytes(blob)))
        elf.moved_functions = {
            0x1000: (0x1006, 0x9999),
            0x2000: (0x2004, 0x8888),
        }
        placed = elf.place_code(0x1000, 0x1006, 16)
        self.assertEqual(placed, region)
        self.assertEqual(elf.relocated_units, {(0x1000, 0x1006, 16, False): region})
        self.assertEqual(elf.writes, [(region, source)])
        self.assertEqual(
            captured["reloc_map"],
            {0x1000: (0x1006, region), 0x2000: (0x2004, 0x8888)},
        )
        elf.read_memory = Mock(side_effect=RuntimeError("must not read"))
        self.assertEqual(elf.place_code(0x1000, 0x1006, 16), region)

    def test_place_code_rejects_and_wraps_failures(self):

        elf = self._bare_elf()
        elf.runtime_addr = int
        with self.assertRaises(ValueError):
            elf.place_code(0x1000, 0x1000, 16)
        with self.assertRaises(ValueError):
            elf.place_code(0x1000, 0x1004, 3)
        elf.runtime_base = 0
        self.assertEqual(elf.place_code(0x1000, 0x1004, 1), 0x1000)
        elf.relocated_units = {(0x1000, 0x1004, 16, False): 0x7777}
        self.assertEqual(elf.place_code(0x1000, 0x1004, 16), 0x7777)
        elf.relocated_units = {}
        with self.assertRaises(RuntimeError):
            elf.place_code(0x1000, 0x1004, 16)
        elf.runtime_base = 0x400000
        from perf.arch import x86_64 as real_arch

        elf.arch = real_arch
        elf.read_memory = Mock(side_effect=RuntimeError("gone"))
        with self.assertRaises(info._Unrelocatable):
            elf.place_code(0x1000, 0x1004, 16)
        elf.read_memory = lambda addr, size: b""
        with self.assertRaises(info._Unrelocatable):
            elf.place_code(0x1000, 0x1004, 16)
        elf.read_memory = lambda addr, size: b"\x90" * size

        def bad_disasm(blob, addr):
            raise RuntimeError("bad md")

        bad_md = SimpleNamespace(disasm=bad_disasm, detail=False)
        with self.assertRaises(info._Unrelocatable):
            elf.place_code(0x1000, 0x1004, 16, md=bad_md)
        short_md = SimpleNamespace(
            disasm=lambda blob, addr: iter([SimpleNamespace(size=1)]),
            detail=False,
        )
        with self.assertRaises(info._Unrelocatable):
            elf.place_code(0x1000, 0x1004, 16, md=short_md)
        empty_md = SimpleNamespace(disasm=lambda blob, addr: iter(()), detail=False)
        with self.assertRaises(info._Unrelocatable):
            elf.place_code(0x1000, 0x1004, 16, md=empty_md)

    def test_place_code_terminate_and_jump_table(self):
        import ctypes

        from perf.arch import x86_64 as real_arch

        elf = self._bare_elf()
        elf.arch = real_arch
        elf.runtime_addr = int
        elf.read_memory = lambda addr, size: b"\xc3\x90\x90"[:size]
        region = ctypes.addressof(ctypes.create_string_buffer(b"\x00" * 4096))
        elf.buf = ctypes.c_char.from_address(region)
        elf._map_code_region = lambda size, align: region
        elf._relocate_span_blob = lambda blob, fs, new_base, reloc_map, md, orig_base: (
            blob
        )
        elf.write_memory = lambda addr, blob: elf.writes.append((addr, bytes(blob)))
        placed = elf.place_code(0x1000, 0x1003, 16, terminate=True)
        self.assertEqual(placed, region)
        self.assertTrue(elf.writes[0][1].startswith(b"\xc3"))
        self.assertGreater(len(elf.writes[0][1]), 1)
        jumpy = self._bare_elf()
        jumpy.arch = SimpleNamespace(
            disassembler=real_arch.disassembler,
            has_jump_table=lambda blob, base: True,
        )
        jumpy.runtime_addr = int
        jumpy.read_memory = lambda addr, size: b"\xc3\x90\x90"[:size]
        jumpy._map_code_region = lambda size, align: region
        with self.assertRaises(info._Unrelocatable):
            jumpy.place_code(0x1000, 0x1003, 16)
        jumpy.arch.has_jump_table = Mock(side_effect=RuntimeError("boom"))
        jumpy._relocate_span_blob = (
            lambda blob, fs, new_base, reloc_map, md, orig_base: blob
        )
        jumpy.write_memory = lambda addr, blob: jumpy.writes.append((addr, bytes(blob)))
        self.assertEqual(jumpy.place_code(0x1000, 0x1003, 16), region)
        jumpy.relocated_units = {}
        jumpy._relocate_span_blob = Mock(side_effect=RuntimeError("nope"))
        with self.assertRaises(info._Unrelocatable) as ctx:
            jumpy.place_code(0x1000, 0x1003, 16)
        self.assertIn("nope", str(ctx.exception))
        jumpy._relocate_span_blob = Mock(side_effect=info._Unrelocatable("stuck"))
        with self.assertRaises(info._Unrelocatable) as ctx:
            jumpy.place_code(0x1000, 0x1003, 16)
        self.assertIn("stuck", str(ctx.exception) + str(ctx.exception.__cause__))

    def test_reachable_region_end_real_code(self):
        from perf.arch import x86_64 as real_arch

        elf = self._bare_elf()
        elf.arch = real_arch
        cases = [
            (b"\x90\xc3", 2),
            (b"\xe8\x00\x00\x00\x00\xc3", 6),
            (b"\xeb\xfe", 2),
            (b"\x74\x01\x90\xc3", 4),
            (b"\xff\xd0\xc3", 3),
            (b"\x55\x48\x89\xe5\x5d\xc3", 6),
        ]
        for source, expected in cases:
            with self.subTest(source=source.hex()):
                self.assertEqual(elf._reachable_region_end(source, 0x1000), expected)

    def test_reachable_region_end_errors(self):

        elf = self._bare_elf()

        def bad_disasm(blob, addr):
            raise RuntimeError("bad md")

        bad_md = SimpleNamespace(disasm=bad_disasm, detail=False)
        with self.assertRaises(info._Unrelocatable):
            elf._reachable_region_end(b"\x90\xc3", 0x1000, bad_md)
        empty_md = SimpleNamespace(disasm=lambda blob, addr: iter(()), detail=False)
        with self.assertRaises(info._Unrelocatable):
            elf._reachable_region_end(b"\x90\xc3", 0x1000, empty_md)
        zero_md = SimpleNamespace(
            disasm=lambda blob, addr: iter([SimpleNamespace(size=0)]),
            detail=False,
        )
        with self.assertRaises(info._Unrelocatable):
            elf._reachable_region_end(b"\x90\xc3", 0x1000, zero_md)
        wide_md = SimpleNamespace(
            disasm=lambda blob, addr: iter(
                [SimpleNamespace(size=99, mnemonic="nop", operands=[])]
            ),
            detail=False,
        )
        with self.assertRaises(info._Unrelocatable):
            elf._reachable_region_end(b"\x90\xc3", 0x1000, wide_md)

        class BadInsn:
            size = 2
            mnemonic = "call"

            @property
            def operands(self):
                raise RuntimeError("bad operands")

        elf.arch = SimpleNamespace(
            is_call=lambda insn: True,
            is_jump=lambda insn: False,
            is_unconditional_jump=lambda mnemonic: False,
            is_return_mnemonic=lambda mnemonic: False,
            disassembler=lambda: bad_md,
        )
        md = SimpleNamespace(disasm=lambda blob, addr: iter([BadInsn()]), detail=False)
        self.assertEqual(elf._reachable_region_end(b"\x90\xc3", 0x1000, md), 2)

    def test_offset_to_vaddr_and_file_vaddr(self):

        elf = self._bare_elf()
        elf.loader.main_object.segments = [
            SimpleNamespace(offset="bad", vaddr=0x9999, filesize=1),
            SimpleNamespace(offset=0x1000, vaddr=0x4000, filesize=0x100),
        ]
        elf.loader.main_object.mapped_base = 0x400000
        self.assertEqual(elf._offset_to_vaddr(0x1010), 0x4010)
        self.assertEqual(elf._offset_to_vaddr(0x9000), 0x9000)
        elf.is_pie = True
        self.assertEqual(elf._offset_to_vaddr(0x1010), 0x4010 - 0x400000)
        elf.loader = None
        self.assertEqual(elf._file_vaddr(0x4010), 0x4010)


class TestMapHelpers(unittest.TestCase):
    def test_live_ranges_and_overlap(self):
        from unittest.mock import mock_open

        lines = "00400000-00401000 r-xp\nbadline\nzz-zz r--\n00500000-00502000 rw-\n"
        with patch("builtins.open", mock_open(read_data=lines)):
            self.assertEqual(
                info._live_ranges(),
                [(0x400000, 0x401000), (0x500000, 0x502000)],
            )
        with patch("builtins.open", side_effect=OSError("no maps")):
            self.assertEqual(info._live_ranges(), [])
        with patch.object(info, "_live_ranges", return_value=[(0x1000, 0x2000)]):
            self.assertEqual(info._live_overlap(0x1800, 0x100), (0x1000, 0x2000))
            self.assertIsNone(info._live_overlap(0x9000, 0x100))

    def test_module_mappings_parses_maps(self):
        from unittest.mock import mock_open

        lines = (
            "00400000-00401000 r-xp 00000000 08:01 1 /lib/prog\n"
            "short\n"
            "00401000-00402000 r--p 00001000 08:01 2 relative/path\n"
            "00402000-00403000 rw-p 00002000 08:01 3 /lib/prog (deleted)\n"
            "bad-hex-00403000 rw-p 00003000 08:01 4 /lib/prog\n"
        )
        with patch("builtins.open", mock_open(read_data=lines)):
            with patch.object(os.path, "realpath", side_effect=lambda p: p):
                self.assertEqual(
                    info._module_mappings("/lib/prog"),
                    ((0x400000, 0x401000, 0), (0x402000, 0x403000, 0x2000)),
                )
        with patch("builtins.open", side_effect=OSError("no maps")):
            self.assertEqual(info._module_mappings("/lib/prog"), ())

    def test_module_base_matches_segments(self):
        from unittest.mock import mock_open

        segments = [
            {
                "p_offset": 0x1000,
                "p_vaddr": 0x401000,
                "p_memsz": 0x100,
                "p_type": "PT_LOAD",
            },
            {
                "p_offset": 0x2000,
                "p_vaddr": 0x402000,
                "p_memsz": 0x100,
                "p_type": "PT_GNU_STACK",
            },
        ]
        fake = SimpleNamespace(iter_segments=lambda: iter(segments))
        mappings = (
            (0x500000, 0x501000, 0x1000),
            (0x600000, 0x601000, 0x9000),
        )
        with (
            patch.object(info, "ELFFile", return_value=fake),
            patch.object(info, "_module_mappings", return_value=mappings),
            patch("builtins.open", mock_open(read_data=b"\x7fELF")),
        ):
            self.assertEqual(info._module_base("prog", 0x500010), 0x500000 - 0x401000)
            self.assertEqual(info._module_base("prog", 0x600010), 0x600000 - 0x9000)
            self.assertIsNone(info._module_base("prog", 0x700000))
        with patch("builtins.open", side_effect=OSError("no file")):
            self.assertIsNone(info._module_base("prog", 0x500010))
