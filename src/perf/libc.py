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

from perf.arch import arch as get_arch

from .pmc import _LazyModule

__all__ = []

_angr = _LazyModule("angr")
_claripy = _LazyModule("angr", ("claripy",))


def _entry_reg(state, index):
    return getattr(state.regs, get_arch().argument_register(index))


def _readable_pointer(state, expr):
    try:
        if state.solver.symbolic(expr):
            return None
        addr = int(state.solver.eval(expr))
        if addr <= 0:
            return None
        state.memory.load(addr, state.arch.bytes, inspect=False)
        return addr
    except Exception:
        return None


def _null_environment(state):
    environ = state.heap._malloc(state.arch.bytes)
    state.memory.store(
        environ,
        _claripy.BVV(0, state.arch.bits),
        inspect=False,
        disable_actions=True,
    )
    return environ


def _init_ctype_tables(state, libc):
    try:
        if getattr(libc, "ctype_b_loc_table_ptr", None) is None:
            table = state.heap._malloc(len(libc.LOCALE_ARRAY) * 2)
            ptr = state.heap._malloc(state.arch.bytes)
            for pos, char in enumerate(libc.LOCALE_ARRAY):
                state.memory.store(
                    table + pos * 2,
                    _claripy.BVV(char, 16),
                    inspect=False,
                    disable_actions=True,
                )
            table += 128 * 2
            state.memory.store(
                ptr,
                table,
                size=state.arch.bytes,
                endness=state.arch.memory_endness,
                inspect=False,
                disable_actions=True,
            )
            libc.ctype_b_loc_table_ptr = ptr
    except Exception:
        pass
    for attr, values in (
        ("ctype_tolower_loc_table_ptr", getattr(libc, "TOLOWER_LOC_ARRAY", ())),
        ("ctype_toupper_loc_table_ptr", getattr(libc, "TOUPPER_LOC_ARRAY", ())),
    ):
        try:
            if getattr(libc, attr, None) is not None:
                continue
            table = state.heap._malloc(len(values) * 4)
            ptr = state.heap._malloc(state.arch.bytes)
            for pos, char in enumerate(values):
                state.memory.store(
                    table + pos * 4,
                    _claripy.BVV(char, 32),
                    endness=state.arch.memory_endness,
                    inspect=False,
                    disable_actions=True,
                )
            table += 128 * 4
            state.memory.store(
                ptr,
                table,
                size=state.arch.bytes,
                endness=state.arch.memory_endness,
                inspect=False,
                disable_actions=True,
            )
            setattr(libc, attr, ptr)
        except Exception:
            pass


def _init_libc_state(state):
    libc = getattr(state, "libc", None)
    posix = getattr(state, "posix", None)
    if libc is None:
        return
    try:
        if getattr(libc, "errno_location", None) is None:
            addr = state.heap._malloc(state.arch.bytes)
            state.memory.store(
                addr,
                _claripy.BVS("errno_initial", 32),
                inspect=False,
                disable_actions=True,
            )
            libc.errno_location = addr
    except Exception:
        pass
    _init_ctype_tables(state, libc)
    if posix is None:
        return
    try:
        if getattr(posix, "argc", None) is None:
            posix.argc = _entry_reg(state, 0)
    except Exception:
        pass
    try:
        if getattr(posix, "argv", None) is None:
            value = _entry_reg(state, 1)
            argv = _readable_pointer(state, value)
            posix.argv = argv if argv is not None else value
    except Exception:
        pass
    try:
        if getattr(posix, "environ", None) is None:
            value = _entry_reg(state, 2)
            environ = _readable_pointer(state, value)
            posix.environ = environ if environ is not None else _null_environment(state)
    except Exception:
        pass
    try:
        if getattr(posix, "auxv", None) is None:
            auxv = state.heap._malloc(state.arch.bytes * 2)
            for index in range(2):
                state.memory.store(
                    auxv + index * state.arch.bytes,
                    _claripy.BVV(0, state.arch.bits),
                    size=state.arch.bytes,
                    endness=state.arch.memory_endness,
                    inspect=False,
                    disable_actions=True,
                )
            posix.auxv = auxv
    except Exception:
        pass


def _hook_external_calls(proj):
    try:
        obj = getattr(getattr(proj, "loader", None), "main_object", None)
        plt = getattr(obj, "plt", None) or {}
        plt_items = list(plt.items())
    except Exception:
        return
    if not plt_items:
        return
    try:
        simprocedure = _angr.SimProcedure
    except Exception:
        return

    def _unknown_result(state, name="external", addr=0, bits=None):
        try:
            count = int(state.globals.get("_external_calls", 0) or 0) + 1
        except Exception:
            count = 1
        state.globals["_external_calls"] = count
        width = state.arch.bits
        if bits is not None:
            try:
                width = int(bits)
            except (TypeError, ValueError):
                width = state.arch.bits
        return _claripy.BVS(f"external_{name}_{addr:x}_{count}", width)

    def _return_bits(procedure):
        try:
            size = int(
                getattr(getattr(procedure, "prototype", None), "returnty", None).size
            )
        except Exception:
            return None
        return size if 0 < size <= 1024 else None

    class _ExternalReturn(simprocedure):
        ARGS_MISMATCH = True

        def run(self, *_args, **_kwargs):
            name = getattr(self, "display_name", None) or "external"
            return _unknown_result(
                self.state,
                name,
                getattr(self, "addr", 0),
                _return_bits(self),
            )

    def _safe_procedure(base):
        class _SafeExternal(base):
            def run(self, *args, **kwargs):
                try:
                    return super().run(*args, **kwargs)
                except Exception:
                    name = getattr(self, "display_name", None) or "external"
                    return _unknown_result(
                        self.state,
                        name,
                        getattr(self, "addr", 0),
                        _return_bits(self),
                    )

        return _SafeExternal

    for name, address in plt_items:
        try:
            address = int(address)
        except Exception:
            continue
        if proj.is_hooked(address):
            continue
        proc = None
        try:
            symbol = proj.loader.find_symbol(name)
            resolved = getattr(symbol, "resolvedby", None) or symbol
            resolved_addr = int(getattr(resolved, "rebased_addr", 0) or 0)
            if (
                resolved_addr
                and resolved_addr != address
                and proj.is_hooked(resolved_addr)
            ):
                existing = proj.hooked_by(resolved_addr)
                proc = _safe_procedure(type(existing))(
                    project=proj,
                    prototype=existing.prototype,
                    display_name=str(name),
                )
        except Exception:
            proc = None
        if proc is None:
            try:
                proc = _ExternalReturn(project=proj, display_name=str(name))
            except Exception:
                continue
        try:
            proj.hook(address, proc, replace=False)
        except Exception:
            continue
