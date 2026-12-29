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

import importlib as _importlib
import importlib.util as _importlib_util
import logging as _logging
import sys as _sys
import types as _types
from importlib.metadata import (
    PackageNotFoundError as _PackageNotFoundError,
    version as _version,
)
from types import SimpleNamespace as _SimpleNamespace

# pylint: disable=undefined-all-variable
__all__ = [
    "__version__",
    "analyze",
    "benchmark",
    "compare",
    "optimize",
    "plot",
    "profile",
    "prove",
    "system",
]

try:
    __version__ = _version("perf-labs")
except _PackageNotFoundError:
    __version__ = "0.0.0"

_SUBMODULES = {
    "arch",
    "bench",
    "cfg",
    "cmp",
    "core",
    "data",
    "mca",
    "opt",
    "plot",
    "prof",
    "util",
}
_ALIASES = {
    "dbg": "perf.core.dwarf",
    "exec": "perf.core.elf",
    "libc": "perf.core.libc",
    "plot": "perf.plt",
    "tune": "perf.core.sys",
}
_ATTRS = {
    "analyze": ("mca", "analyze"),
    "benchmark": ("bench", "benchmark"),
    "compare": ("cmp", "compare"),
    "optimize": ("opt", "optimize"),
    "profile": ("prof", "profile"),
    "prove": ("mca", "prove"),
}

_logging.getLogger("angr.state_plugins.unicorn_engine").setLevel(_logging.CRITICAL)
for _name in ("angr", "cle"):
    _logging.getLogger(_name).setLevel(_logging.ERROR)


class _AliasLoader:  # pylint: disable=too-few-public-methods
    def __init__(self, real):
        self.real = real

    def create_module(self, spec):  # pylint: disable=unused-argument
        return _importlib.import_module(self.real)

    def exec_module(self, module):
        _sys.modules[module.__name__] = module


class _AliasFinder:  # pylint: disable=too-few-public-methods
    def find_spec(self, fullname, path=None, target=None):  # pylint: disable=unused-argument
        short = fullname.removeprefix("perf.")
        real = _ALIASES.get(short)
        if real is None or fullname.count(".") != 1:
            return None
        spec = _importlib_util.find_spec(real)
        if spec is None:
            return None
        return _importlib_util.spec_from_loader(fullname, _AliasLoader(real))


def _load(name):
    return _importlib.import_module(f"perf.{name}")


def __getattr__(name):
    if name == "plot":
        mod = _load("plt")
        mod.__name__ = "perf.plot"
        mod.__package__ = "perf"
        mod.PlotConfig.__module__ = "perf.plot"
        mod.PlotConfig.__name__ = "plot"
        facade = mod.PlotConfig()
        facade.__name__ = "plot"
        globals()["plot"] = facade
        return facade
    if name == "system":
        value = _SimpleNamespace(
            info=_load("core").sys.cpuinfo,
            status=_load("core").sys.status,
            tune=_load("core").sys.tune,
            test=_load("core").sys.test,
        )
        globals()["system"] = value
        return value
    if name in _ATTRS:
        mod, attr = _ATTRS[name]
        value = getattr(_load(mod), attr)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        value = _load(name)
        globals()[name] = value
        return value
    real = _ALIASES.get(name)
    if real is not None:
        value = _importlib.import_module(real)
        globals()[name] = value
        _sys.modules[f"perf.{name}"] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _PerfModule(_types.ModuleType):  # pylint: disable=too-few-public-methods
    def __setattr__(self, name, value):
        if name == "plot" and isinstance(value, _types.ModuleType):
            facade = globals().get("plot")
            if not isinstance(facade, _types.ModuleType):
                if facade is None:
                    facade = value.PlotConfig()
                    facade.__name__ = "plot"
                super().__setattr__(name, facade)
                return
        super().__setattr__(name, value)


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)


_sys.meta_path.insert(0, _AliasFinder())
_sys.modules[__name__].__class__ = _PerfModule
