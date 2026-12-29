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

import ast
import importlib
import inspect
import unittest
from pathlib import Path

import perf

SRC = Path(__file__).resolve().parent.parent / "src" / "perf"


def _source_files():
    return sorted(SRC.rglob("*.py"))


def _module_name(path):
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(("perf", *parts))


def _declared(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets)
            and isinstance(node.value, (ast.List, ast.Tuple))
        ):
            return [
                item.value
                for item in node.value.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            ]
    return None


class TestModuleExports(unittest.TestCase):
    def test_lazy_attrs_and_aliases(self):
        self.assertTrue(perf.__version__)
        self.assertIs(perf.analyze, perf.mca.analyze)
        self.assertIs(perf.benchmark, perf.bench.benchmark)
        self.assertIs(perf.compare, perf.cmp.compare)
        self.assertIs(perf.optimize, perf.opt.optimize)
        self.assertIs(perf.profile, perf.prof.profile)
        self.assertIs(perf.prove, perf.mca.prove)
        self.assertIs(perf.plot, perf.plot)
        self.assertEqual(perf.system.info.__name__, "cpuinfo")
        self.assertEqual(perf.system.status.__name__, "status")
        self.assertEqual(perf.system.tune.__name__, "tune")
        self.assertEqual(perf.system.test.__name__, "test")
        mod = importlib.import_module("perf.dbg")
        self.assertEqual(mod.__name__, "perf.core.dwarf")
        mod2 = importlib.import_module("perf.exec")
        self.assertEqual(mod2.__name__, "perf.core.elf")
        with self.assertRaises(AttributeError):
            getattr(perf, "nope")
        self.assertIn("analyze", dir(perf))
        import perf.core as core
        self.assertIs(core.elf, core.elf)
        self.assertIs(core.sys, core.sys)
        self.assertIs(perf.analyze, perf.mca.analyze)
        self.assertIs(perf.benchmark, perf.bench.benchmark)
        self.assertIs(perf.compare, perf.cmp.compare)
        self.assertIs(perf.optimize, perf.opt.optimize)
        self.assertIs(perf.profile, perf.prof.profile)
        self.assertIs(perf.prove, perf.mca.prove)
        self.assertIs(perf.plot, perf.plot)
        self.assertEqual(perf.system.info.__name__, "cpuinfo")
        self.assertEqual(perf.system.status.__name__, "status")
        self.assertEqual(perf.system.tune.__name__, "tune")
        self.assertEqual(perf.system.test.__name__, "test")
        mod = importlib.import_module("perf.dbg")
        self.assertEqual(mod.__name__, "perf.core.dwarf")
        mod2 = importlib.import_module("perf.exec")
        self.assertEqual(mod2.__name__, "perf.core.elf")
        with self.assertRaises(AttributeError):
            getattr(perf, "nope")

    def test_every_module_declares_a_sorted_minimal_api(self):
        for path in _source_files():
            module_name = _module_name(path)
            with self.subTest(module=module_name):
                declared = _declared(path)
                self.assertIsInstance(declared, list)
                self.assertEqual(declared, sorted(declared))
                self.assertEqual(len(declared), len(set(declared)))
                module = importlib.import_module(module_name)
                self.assertEqual(module.__all__, declared)
                for name in declared:
                    self.assertTrue(
                        name == "__version__" or not name.startswith("_"), name
                    )
                    self.assertTrue(hasattr(module, name), name)

    def test_public_signatures_hide_private_parameters(self):
        for path in _source_files():
            module_name = _module_name(path)
            module = importlib.import_module(module_name)
            for name in getattr(module, "__all__", ()):
                obj = getattr(module, name)
                if not callable(obj):
                    continue
                try:
                    parameters = inspect.signature(obj).parameters
                except (TypeError, ValueError):
                    continue
                with self.subTest(module=module_name, name=name):
                    self.assertEqual(
                        [name for name in parameters if name.startswith("_")], []
                    )

    def test_internal_definitions_stay_private(self):
        for path in _source_files():
            module_name = _module_name(path)
            declared = set(_declared(path) or ())
            tree = ast.parse(path.read_text(encoding="utf-8"))
            public = set()
            for node in tree.body:
                if isinstance(
                    node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                ):
                    names = [node.name]
                elif isinstance(node, ast.Assign):
                    names = [
                        target.id
                        for target in node.targets
                        if isinstance(target, ast.Name)
                    ]
                else:
                    names = []
                public.update(
                    name
                    for name in names
                    if name != "__all__" and not name.startswith("_")
                )
            with self.subTest(module=module_name):
                self.assertEqual(public - declared, set())


class TestPublicPackage(unittest.TestCase):
    def test_top_level_exports_are_minimal_and_sorted(self):
        import perf

        expected = [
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
        self.assertEqual(perf.__all__, expected)
        submodules = {
            _module_name(path).rsplit(".", maxsplit=1)[-1] for path in _source_files()
        }
        self.assertEqual(submodules & set(perf.__all__), set())

    def test_dir_includes_lazy_public_names(self):
        import perf

        names = set(dir(perf))
        self.assertTrue(set(perf.__all__) <= names)

    def test_plot_attribute_uses_backend_class(self):
        import perf
        import perf.plt as plt  # pylint: disable=consider-using-from-import

        self.assertIs(perf.plot.__class__, plt.PlotConfig)

    def test_plot_module_alias_exposes_public_api(self):
        import perf.plot as plot_mod  # pylint: disable=import-error,no-name-in-module

        self.assertTrue(hasattr(plot_mod, "plot"))
        self.assertTrue(hasattr(plot_mod, "PlotConfig"))

    def test_plot_facade_exposes_plot_metadata(self):
        import perf
        import perf.plot as plot_module  # pylint: disable=import-error,no-name-in-module

        facade = getattr(perf, "plot")
        self.assertEqual(getattr(facade, "__name__"), "plot")
        self.assertIn(getattr(facade, "__module__"), {"perf.plot", "perf.plt"})
        self.assertEqual(getattr(facade, "__doc__"), plot_module.plot.__doc__)
        self.assertEqual(inspect.signature(facade), inspect.signature(plot_module.plot))

    def test_dir_includes_lazy_submodules(self):
        import perf

        names = set(dir(perf))
        self.assertTrue({"cfg", "data", "util", "plot", "system"} <= names)
        self.assertNotIn("misc", names)

    def test_unknown_attribute_is_rejected(self):
        import perf

        with self.assertRaises(AttributeError):
            getattr(perf, "_definitely_not_a_public_api_name")

    def test_core_lazy_modules(self):
        import perf.core as core  # pylint: disable=consider-using-from-import

        for name in ("dwarf", "elf", "libc", "pmc", "sys"):
            mod = getattr(core, name)
            self.assertTrue(hasattr(mod, "__name__"))


if __name__ == "__main__":
    unittest.main()
