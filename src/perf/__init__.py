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
import logging as _logging
import sys as _sys
import types as _types
from importlib.metadata import (
    PackageNotFoundError as _PackageNotFoundError,
    version as _version,
)
from types import SimpleNamespace as _SimpleNamespace

try:
    __version__ = _version("perf-labs")
except _PackageNotFoundError:
    __version__ = "0.0.0"

_logging.getLogger("angr.state_plugins.unicorn_engine").setLevel(_logging.CRITICAL)

for _noisy_logger in ("angr", "cle"):
    _logging.getLogger(_noisy_logger).setLevel(_logging.ERROR)

_SUBMODULES = frozenset(
    {
        "arch",
        "bench",
        "cfg",
        "cmp",
        "core",
        "data",
        "dbg",
        "exec",
        "info",
        "libc",
        "mca",
        "opt",
        "plot",
        "prof",
        "tune",
        "util",
    }
)
_ATTRS = {
    "benchmark": ("bench", "benchmark"),
    "compare": ("cmp", "compare"),
    "analyze": ("mca", "analyze"),
    "prove": ("mca", "prove"),
    "optimize": ("opt", "optimize"),
    "profile": ("prof", "profile"),
}


def _plot_config():
    module = _importlib.import_module("perf.plot")
    return module.PlotConfig()


def __getattr__(name):
    if name == "plot":
        value = _plot_config()
        globals()["plot"] = value
        return value
    if name == "system":
        info = __getattr__("info")
        tune = __getattr__("tune")
        value = _SimpleNamespace(
            info=info.cpuinfo,
            status=tune.status,
            tune=tune.tune,
            test=tune.test,
        )
        globals()["system"] = value
        return value
    if name in _ATTRS:
        module_name, attribute = _ATTRS[name]
        value = getattr(__getattr__(module_name), attribute)
        globals()[name] = value
        return value
    if name in _SUBMODULES:
        module = _importlib.import_module(f"perf.{name}")
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _PerfModule(_types.ModuleType):  # pylint: disable=too-few-public-methods
    def __setattr__(self, name, value):
        if (
            name == "plot"
            and isinstance(value, _types.ModuleType)
            and getattr(value, "__name__", "") == "perf.plot"
        ):
            value = _plot_config()
        super().__setattr__(name, value)


_sys.modules[__name__].__class__ = _PerfModule


def __dir__():
    return sorted(set(globals()) | set(__all__) | set(_SUBMODULES))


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
