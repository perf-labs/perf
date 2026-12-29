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

# pylint: disable=protected-access,too-few-public-methods

import os
import shutil
import subprocess
import tempfile
import unittest

from perf.core.dwarf import field_rows, source_code, source_lines, source_text

_SOURCE = """
struct Pair { double first; double second; };
struct Record { long id; double value; struct Pair pair; };
struct Record record = {1, 2.5, {4.0, 5.0}};
__attribute__((noinline)) double value_of(struct Record *r) {
  return r->value;
}
int main(void) { return (int)value_of(&record); }
"""


class _FakeInsn:
    def __init__(self, address=0, size=1, operands=(), mnemonic="nop"):
        self.address = address
        self.size = size
        self.operands = list(operands)
        self.mnemonic = mnemonic


def _exe(test, debug=True):
    if shutil.which("gcc") is None:
        test.skipTest("gcc unavailable")
    directory = tempfile.mkdtemp(prefix="perf-dbg-")
    source = os.path.join(directory, "prog.c")
    with open(source, "w", encoding="utf-8") as handle:
        handle.write(_SOURCE)
    command = ["gcc", "-O2"]
    if debug:
        command.append("-g")
    command += ["-fno-inline", "-o", "prog", "prog.c"]
    done = subprocess.run(command, cwd=directory, capture_output=True, check=False)
    exe = os.path.join(directory, "prog")
    if done.returncode != 0 or not os.path.exists(exe):
        test.skipTest("gcc build failed")
    return exe


class TestDbgFields(unittest.TestCase):
    def test_missing_file_yields_blank_fields(self):
        rows = field_rows("/nope/missing", [_FakeInsn()])
        self.assertEqual(rows, [(None, None, None)])

    def test_non_elf_yields_blank_fields(self):
        path = os.path.join(tempfile.mkdtemp(prefix="perf-dbg-"), "note.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("not an elf")
        self.assertEqual(field_rows(path, [_FakeInsn()]), [(None, None, None)])

    def test_elf_without_dwarf_yields_blank_fields(self):
        exe = _exe(self, debug=False)
        self.assertEqual(field_rows(exe, [_FakeInsn()]), [(None, None, None)])

    def test_instruction_without_operands_has_no_field(self):
        exe = _exe(self)
        self.assertEqual(field_rows(exe, [_FakeInsn()]), [(None, None, None)])

    def test_malformed_instruction_has_no_field(self):
        exe = _exe(self)

        class Broken:
            address = object()

        self.assertEqual(field_rows(exe, [Broken()]), [(None, None, None)])

    def test_loclist_offset_entries_use_base_address(self):
        from types import SimpleNamespace

        from elftools.dwarf.locationlists import BaseAddressEntry, LocationEntry

        from perf.core.dwarf import _FieldIndex

        index = object.__new__(_FieldIndex)
        entries = [
            BaseAddressEntry(0, 0, 0x1000),
            LocationEntry(0, 0, 0x10, 0x20, b"\x50", False),
            LocationEntry(0, 0, 0x30, 0x40, b"\x51", True),
        ]
        index._locations = SimpleNamespace(
            parse_from_attribute=lambda attr, version, die: entries
        )
        die = SimpleNamespace(
            attributes={
                "DW_AT_location": SimpleNamespace(form="DW_FORM_loclistx", value=0)
            },
            cu=SimpleNamespace(header=SimpleNamespace(version=5)),
        )
        self.assertEqual(index._expressions(die, 0x1015), [b"\x50"])
        self.assertEqual(index._expressions(die, 0x35), [b"\x51"])
        self.assertEqual(index._expressions(die, 0x15), [])

    def test_source_lines_text_and_code(self):
        directory = tempfile.mkdtemp(prefix="perf-dbg-")
        path = os.path.join(directory, "sample.c")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("one\ntwo\n")
        cache = {}
        self.assertEqual(source_lines(path, cache), ["one", "two"])
        self.assertEqual(source_lines(path, cache), ["one", "two"])
        self.assertEqual(source_text(path, 2, cache), "two")
        self.assertEqual(source_text(path, "1", cache), "one")
        self.assertEqual(source_text(path, 0, cache), "")
        self.assertEqual(source_text(path, "bad", cache), "")
        self.assertEqual(source_text(path, 10, cache), "")
        self.assertEqual(source_code(path, 2, cache), "two")
        self.assertEqual(source_code(path, 2, cache, "fallback"), "fallback")
        self.assertEqual(source_code(path, "bad", cache), "")
        missing = os.path.join(directory, "missing.c")
        self.assertEqual(source_lines(missing, cache), [])
        self.assertEqual(source_text(missing, 1, cache), "")
        self.assertEqual(source_code(missing, 1, cache), "")
