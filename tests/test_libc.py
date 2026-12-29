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

import unittest
from types import SimpleNamespace

import angr
from angr import claripy

from perf.core.libc import (
    _hook_external_calls,
    _init_ctype_tables,
    _init_libc_state,
    _readable_pointer,
)


class TestInitLibcState(unittest.TestCase):
    def _state(self):
        project = angr.load_shellcode(b"\x90", arch="x86_64", load_address=0x1000)
        return project.factory.blank_state(addr=0x1000)

    def test_initializes_symbolic_libc_and_posix_state(self):
        state = self._state()
        state.regs.rdi = claripy.BVV(2, 64)
        _init_libc_state(state)
        self.assertIsNotNone(state.libc.errno_location)
        errno = state.memory.load(state.libc.errno_location, 4)
        self.assertTrue(state.solver.symbolic(errno))
        self.assertIsNotNone(state.libc.ctype_b_loc_table_ptr)
        self.assertIsNotNone(state.libc.ctype_tolower_loc_table_ptr)
        self.assertIsNotNone(state.libc.ctype_toupper_loc_table_ptr)
        self.assertEqual(state.posix.argc, state.regs.rdi)
        self.assertIsNotNone(state.posix.argv)
        self.assertIsNotNone(state.posix.environ)
        self.assertIsNotNone(state.posix.auxv)
        self.assertEqual(state.memory.load(state.posix.environ, 8), claripy.BVV(0, 64))
        self.assertEqual(state.memory.load(state.posix.auxv, 8), claripy.BVV(0, 64))

    def test_uses_readable_entry_environment_and_preserves_existing_values(self):
        state = self._state()
        envp = 0x4200000000
        state.memory.map_region(envp, 0x1000, 7, init_zero=True)
        state.memory.store(envp, claripy.BVV(0, 64))
        state.regs.rsi = claripy.BVV(envp, 64)
        state.regs.rdx = claripy.BVV(envp, 64)
        _init_libc_state(state)
        self.assertEqual(state.posix.argv, envp)
        self.assertEqual(state.posix.environ, envp)
        state.posix.environ = 0x1234
        _init_libc_state(state)
        self.assertEqual(state.posix.environ, 0x1234)

    def test_initializes_non_angr_states_safely(self):
        class _NoLibc:
            pass

        state = _NoLibc()
        _init_libc_state(state)

    def test_readable_pointer_handles_symbolic_invalid_and_valid_addresses(self):
        state = self._state()
        self.assertIsNone(_readable_pointer(state, claripy.BVS("sym", 64)))
        self.assertIsNone(_readable_pointer(state, claripy.BVV(0, 64)))
        state.memory.map_region(0x4000, 0x1000, 7, init_zero=True)
        self.assertEqual(_readable_pointer(state, claripy.BVV(0x4000, 64)), 0x4000)

        def _fail(*_args, **_kwargs):
            raise RuntimeError("unmapped")

        fake = SimpleNamespace(
            solver=SimpleNamespace(
                symbolic=lambda _expr: False,
                eval=lambda _expr: 0x4000,
            ),
            arch=SimpleNamespace(bytes=8),
            memory=SimpleNamespace(load=_fail),
        )
        self.assertIsNone(_readable_pointer(fake, object()))

    def test_init_ctype_tables_tolerates_allocation_failures(self):
        class _BoomHeap:
            def _malloc(self, _size):
                raise RuntimeError("boom")

        state = SimpleNamespace(heap=_BoomHeap())
        libc = SimpleNamespace()
        _init_ctype_tables(state, libc)
        self.assertIsNone(getattr(libc, "ctype_b_loc_table_ptr", None))
        self.assertIsNone(getattr(libc, "ctype_tolower_loc_table_ptr", None))

    def test_init_libc_state_tolerates_failing_components(self):
        class _Boom:
            def __getattr__(self, name):
                if name in (
                    "errno_location",
                    "argc",
                    "argv",
                    "environ",
                    "auxv",
                ):
                    raise RuntimeError("boom")
                raise AttributeError(name)

        _init_libc_state(SimpleNamespace(libc=_Boom(), posix=_Boom()))

    def test_hook_external_calls_skips_empty_and_bad_plts(self):
        _hook_external_calls(SimpleNamespace(loader=None))
        empty = SimpleNamespace(
            loader=SimpleNamespace(main_object=SimpleNamespace(plt={}))
        )
        _hook_external_calls(empty)

        class _FakeProject:
            loader = SimpleNamespace(
                main_object=SimpleNamespace(
                    plt={"bad": object(), "hooked": 0x2000, "new": 0x3000}
                )
            )

            def is_hooked(self, address):
                return address == 0x2000

        _hook_external_calls(_FakeProject())

    def test_unknown_external_result_matches_return_width(self):
        class _SimProcedure:
            def __init__(self, project=None, prototype=None, display_name=None, **_kw):
                self.project = project
                self.prototype = prototype
                self.display_name = display_name

            def run(self, *_args, **_kwargs):
                return 1

        class _Claripy:
            @staticmethod
            def _bvs(name, bits):
                return SimpleNamespace(op="BVS", args=(name, bits), length=bits)

        _Claripy.BVS = staticmethod(_Claripy._bvs)

        from perf import libc as libc_mod  # pylint: disable=no-name-in-module

        state = SimpleNamespace(
            globals={},
            arch=SimpleNamespace(bits=64),
            solver=SimpleNamespace(Unconstrained=None),
        )
        procedure_holder = {}

        class _FakeProj:
            is_hooked = staticmethod(lambda _addr: False)
            loader = SimpleNamespace(
                main_object=SimpleNamespace(plt={"ext": 0x4000}),
                find_symbol=lambda _name: None,
            )

            def hook(self, _addr, proc, **_kwargs):
                procedure_holder["proc"] = proc

        old_angr = libc_mod._angr
        old_claripy = libc_mod._claripy
        libc_mod._angr = SimpleNamespace(SimProcedure=_SimProcedure)
        libc_mod._claripy = _Claripy
        try:
            _hook_external_calls(_FakeProj())
            proc = procedure_holder["proc"]
            proc.state = state
            proc.addr = 0x4000
            proc.prototype = SimpleNamespace(returnty=SimpleNamespace(size=32))
            result = proc.run()
            self.assertEqual(result.length, 32)
            self.assertEqual(state.globals["_external_calls"], 1)
        finally:
            libc_mod._angr = old_angr
            libc_mod._claripy = old_claripy


if __name__ == "__main__":
    unittest.main()
