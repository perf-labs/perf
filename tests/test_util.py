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

# pylint: disable=reimported,protected-access,too-few-public-methods

import functools
import importlib.machinery
import importlib.util
import io
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

from perf import util


@functools.cache
def _bench_cli():
    path = Path(__file__).resolve().parent.parent / "bin" / "perf-benchmark"
    loader = importlib.machinery.SourceFileLoader("perfcli_benchmark_util", str(path))
    spec = importlib.util.spec_from_loader("perfcli_benchmark_util", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class _ProgressTty(io.StringIO):
    def isatty(self):
        return True


class _ProgressBadTty:
    def isatty(self):
        raise OSError("no isatty")


class TestProgress(unittest.TestCase):
    def test_quiet_is_a_noop(self):
        progress = util.Progress(2, "fizz", quiet=True)
        progress.update("before")
        progress.advance()
        with patch.object(util.sys, "stderr", io.StringIO()) as err:
            with progress:
                progress.update("fizz/latency")
                progress.advance()
            progress.__exit__(None, None, None)
        self.assertEqual(err.getvalue(), "")

    def test_auto_requires_terminal(self):
        with patch.object(util.sys, "stderr", io.StringIO()):
            self.assertFalse(util.Progress(1, "x")._enabled)
        with patch.object(util.sys, "stderr", _ProgressTty()):
            self.assertTrue(util.Progress(1, "x")._enabled)
            self.assertFalse(util.Progress(1, "x", quiet=True)._enabled)
        with patch.object(util.sys, "stderr", _ProgressBadTty()):
            self.assertFalse(util.Progress(1, "x")._enabled)

    def test_transient_and_removed_after_exit(self):
        err = _ProgressTty()
        with patch.object(util.sys, "stderr", err):
            with util.Progress(1, "[bold]fizz") as progress:
                progress.update("[red]fizz/throughput")
                task = progress._bar.tasks[progress._task]
                desc = getattr(task.description, "plain", task.description)
                self.assertEqual(str(desc).lstrip("\\"), "[red]fizz/throughput")
                self.assertTrue(progress._bar.live.transient)
                progress.advance()
        self.assertIsNone(progress._bar)
        self.assertNotIn("fizz", err.getvalue())

    def test_set_total_updates_the_task(self):
        err = _ProgressTty()
        with patch.object(util.sys, "stderr", err):
            with util.Progress(1, "fizz") as progress:
                progress.set_total(3)
                task = progress._bar.tasks[progress._task]
                self.assertEqual(task.total, 3)

    def test_stops_on_exception(self):
        with patch.object(util.sys, "stderr", _ProgressTty()):
            progress = util.Progress(1, "fizz")
            with self.assertRaises(ValueError):
                with progress:
                    raise ValueError("boom")
        self.assertIsNone(progress._bar)

    def test_does_not_start_a_refresh_thread(self):
        err = _ProgressTty()
        before = threading.active_count()
        with patch.object(util.sys, "stderr", err):
            with util.Progress(1, "fizz") as progress:
                self.assertFalse(progress._bar.live.auto_refresh)
                self.assertEqual(threading.active_count(), before)
                progress.update("fizz/latency")
                progress.advance()
                self.assertEqual(threading.active_count(), before)
        self.assertEqual(threading.active_count(), before)

    def test_refresh_errors_are_ignored(self):
        err = _ProgressTty()
        with patch.object(util.sys, "stderr", err):
            with util.Progress(1, "fizz") as progress:
                with patch.object(
                    progress._bar, "refresh", side_effect=RuntimeError("boom")
                ):
                    progress.update("fizz/latency")
                    progress.set_total(3)
                    progress.begin("work")
                    progress.advance()

    def test_begin_without_stage_keeps_description(self):
        err = _ProgressTty()
        with patch.object(util.sys, "stderr", err):
            with util.Progress(None, "fizz") as progress:
                progress.begin("")
                progress.end()
                self.assertEqual(progress._done, 1)

    def _recording_bar(self, seen):
        class FakeBar(util.Progress):
            def __init__(self, total=None, description="", *, quiet=False):
                seen["init"] = (total, description, quiet)
                seen["bar"] = self
                seen["begins"] = []
                seen["advances"] = 0
                seen["labels"] = [description]
                seen["totals"] = []
                super().__init__(total, description, quiet=quiet)

            def begin(self, stage):
                seen["begins"].append(stage)
                super().begin(stage)

            def advance(self):
                seen["advances"] += 1
                super().advance()

            def set_label(self, label="", file=None):
                seen["labels"].append(label)
                super().set_label(label, file=file)

            def set_total(self, total):
                seen["totals"].append(total)
                super().set_total(total)

        return FakeBar

    def test_helpers_noop_without_bar(self):
        util.begin_stage("disassemble")
        util.end_stage()
        util.set_label("fizz")
        util.set_total(3)
        util.stop_progress()

    def test_dynamic_total_grows_per_stage(self):
        with util.Progress(None, "fizz", quiet=True) as progress:
            util.begin_stage("disassemble")
            self.assertEqual(progress._total, 1)
            util.end_stage()
            util.begin_stage("explore")
            self.assertEqual(progress._total, 2)
            util.end_stage()
            self.assertEqual(progress._done, 2)
            util.begin_stage("verify")
            util.end_stage()
            self.assertEqual(progress._done, 3)
        self.assertIsNone(progress._bar)
        self.assertIsNone(util._active_progress.get())

    def test_benchmark_quiet_and_label(self):
        from perf import bench

        seen = {}

        def fake_one(**kw):
            return pd.DataFrame([{"mode": kw["mode"]}])

        with (
            patch.object(util, "Progress", self._recording_bar(seen)),
            patch.object(bench, "_bench_one", fake_one),
        ):
            bench.benchmark(
                target={"asm": "nop"},
                name="fizz_buzz",
                mode=["latency"],
                quiet=True,
                config={"branch": "predictable"},
            )
        self.assertEqual(seen["init"], (None, "benchmark", True))
        self.assertEqual(seen["labels"], ["benchmark", "fizz_buzz"])
        self.assertEqual(seen["bar"]._total, seen["totals"][0])
        self.assertGreater(seen["totals"][0], 0)
        self.assertEqual(seen["begins"], ["latency"])
        self.assertEqual(seen["advances"], seen["totals"][0])

    def test_benchmark_label_includes_file_when_non_empty(self):
        from perf import bench

        seen = {}

        def fake_one(**kw):
            return pd.DataFrame([{"mode": kw["mode"]}])

        with (
            patch.object(util, "Progress", self._recording_bar(seen)),
            patch.object(bench, "_bench_one", fake_one),
            patch.object(
                bench,
                "_resolve_target",
                return_value=("fizz.out", "buzz", None, None, "fizz.out:buzz"),
            ),
        ):
            bench.benchmark(
                target={"file": "fizz.out", "symbol": "buzz"},
                mode=["latency"],
                quiet=True,
                config={"branch": "predictable"},
            )
        self.assertEqual(seen["labels"], ["benchmark", "fizz.out:buzz"])
        self.assertEqual(seen["bar"]._description, "fizz.out:buzz@latency")

    def test_benchmark_label_includes_file_with_region_and_name(self):
        from perf import bench

        seen = {}

        def fake_one(**kw):
            return pd.DataFrame([{"mode": kw["mode"]}])

        with (
            patch.object(util, "Progress", self._recording_bar(seen)),
            patch.object(bench, "_bench_one", fake_one),
            patch.object(
                bench,
                "_resolve_target",
                return_value=(
                    "fizz.out",
                    ("hot_begin", "hot_end"),
                    None,
                    None,
                    "fizz.out:hot_begin..hot_end",
                ),
            ),
        ):
            bench.benchmark(
                target={"file": "fizz.out", "region": ["hot_begin", "hot_end"]},
                mode=["latency"],
                quiet=True,
                config={"branch": "predictable"},
            )
        self.assertEqual(seen["labels"], ["benchmark", "fizz.out:hot_begin..hot_end"])

    def test_compare_stages(self):
        from perf.cmp import compare

        seen = {}
        df = pd.DataFrame(
            {
                "file": ["a.out@hash"] * 300,
                "name": ["base"] * 100 + ["same"] * 100 + ["fast"] * 100,
                "mode": ["latency"] * 300,
                "samples": list(range(100)) * 3,
                "cycles": [100.0] * 100 + [100.0] * 100 + [80.0] * 100,
            }
        )
        with patch.object(util, "Progress", self._recording_bar(seen)):
            out = compare(df, event="cycles")
        self.assertGreater(len(out), 0)
        self.assertEqual(seen["init"], (3, "compare", False))
        self.assertEqual(seen["begins"], ["prepare", "diff", "adjust"])
        self.assertEqual(seen["advances"], 3)

    def test_analyze_quiet_and_label(self):
        from perf import mca

        seen = {}
        with patch.object(util, "Progress", self._recording_bar(seen)):
            df = mca.analyze(target={"asm": "nop"}, name="fizz_buzz", quiet=True)
        self.assertEqual(len(df), 1)
        self.assertEqual(seen["init"], (None, "analyze", True))
        self.assertEqual(seen["labels"], ["analyze", "fizz_buzz"])
        self.assertEqual(seen["begins"], ["disassemble"])
        self.assertEqual(seen["advances"], 1)

    def test_set_label_formats_optional_file(self):
        with util.Progress(None, "initial", quiet=True) as progress:
            util.set_label("fizz", file="a.out")
            self.assertEqual(progress._description, "a.out:fizz")
            util.set_label("fizz")
            self.assertEqual(progress._description, "fizz")
            util.set_label(file="a.out")
            self.assertEqual(progress._description, "a.out")
            util.set_label("fizz", file="/tmp/dir/a.out")
            self.assertEqual(progress._description, "a.out:fizz")
            util.set_label(file="/tmp/dir/a.out")
            self.assertEqual(progress._description, "a.out")
            util.set_label("", file="")
            self.assertEqual(progress._description, "")

    def test_analyze_label_includes_file_when_non_empty(self):
        from perf import mca

        seen = {}
        with (
            patch.object(util, "Progress", self._recording_bar(seen)),
            patch.object(
                mca._bench,
                "_resolve_target",
                return_value=("fizz.out", "buzz", "nop", None, "fizz.out:buzz"),
            ),
        ):
            df = mca.analyze(target={"file": "fizz.out", "symbol": "buzz"}, quiet=True)
        self.assertEqual(len(df), 1)
        self.assertEqual(seen["labels"], ["analyze", "fizz.out:buzz"])

    def test_with_progress_suppresses_for_debug_and_quiet(self):
        seen = []

        class FakeProgress:
            def __init__(self, total=None, description="", *, quiet=False):
                seen.append((total, description, quiet))

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        @util.with_progress(None, "work")
        def run(debug=False, quiet=False):  # pylint: disable=unused-argument
            return "ok"

        with patch.object(util, "Progress", FakeProgress):
            self.assertEqual(run(), "ok")
            self.assertEqual(run(quiet=True), "ok")
            self.assertEqual(run(debug=True), "ok")
            self.assertEqual(run(debug=True, quiet=False), "ok")
        self.assertEqual(
            seen,
            [
                (None, "work", False),
                (None, "work", True),
                (None, "work", True),
                (None, "work", True),
            ],
        )

    def test_analyze_reports_required_stages(self):
        from perf import mca

        seen = {}
        with (
            patch.object(util, "Progress", self._recording_bar(seen)),
            patch.object(mca, "_explored_asm_addrs", return_value=(set(), {})),
        ):
            df = mca.analyze(
                target={"asm": "nop"},
                name="fizz_buzz",
                config={"mode": "explore"},
                quiet=True,
            )
        self.assertEqual(len(df), 1)
        self.assertEqual(seen["init"], (None, "analyze", True))
        self.assertEqual(seen["begins"], ["trace", "explore"])
        self.assertEqual(seen["advances"], 2)
        self.assertEqual(seen["bar"]._total, 2)

    def test_analyze_auto_explore_grows_total(self):
        from perf import mca

        seen = {}
        with (
            patch.object(util, "Progress", self._recording_bar(seen)),
            patch.object(mca, "_explored_asm_addrs", return_value=(set(), {})),
        ):
            mca.analyze(
                target={"asm": "mov eax, 1; jl 0x1000007; mov ebx, 2"},
                name="fizz_buzz",
                quiet=True,
            )
        self.assertEqual(seen["init"], (None, "analyze", True))
        self.assertEqual(seen["begins"], ["disassemble", "explore"])
        self.assertEqual(seen["advances"], 2)
        self.assertEqual(seen["bar"]._total, 2)

    def test_isolated_benchmark_progress_label(self):
        bm = _bench_cli()
        seen = []

        class FakeBar:
            def __init__(self, total=None, description="", *, quiet=False):
                seen.append((total, description, quiet))

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def advance(self):
                seen.append("advanced")

        args = types.SimpleNamespace(
            file="libfizz.so",
            interactive=False,
            list_targets=False,
            quiet=False,
        )
        done = Mock(returncode=0, stdout="", stderr="")
        with (
            patch.object(bm, "_ProgressBar", FakeBar),
            patch.dict(bm.os.environ, {"_PERF_BENCH_ISOLATED": ""}),
            patch("perf.elf.is_shared_library", return_value=True),
            patch.object(bm.subprocess, "run", return_value=done),
        ):
            self.assertEqual(bm._isolated_library_run(args), 0)
        self.assertEqual(seen, [(None, "benchmark libfizz.so", False), "advanced"])


class TestProgressRegression(unittest.TestCase):
    def test_update_sets_label_for_later_stages(self):
        with util.Progress(None, "initial", quiet=True) as progress:
            progress.update("renamed")
            progress.begin("stage")
            self.assertEqual(progress._description, "renamed@stage")

    def test_stage_advances_when_body_raises(self):
        with util.Progress(None, "work", quiet=True) as progress:
            with self.assertRaises(RuntimeError):
                with progress.stage("one"):
                    raise RuntimeError("boom")
            self.assertEqual(progress._done, 1)


class TestUtilHelpers(unittest.TestCase):
    def test_progress_context_and_stages(self):
        self.assertIsNone(util._active_progress.get())
        with util.Progress(2, "label") as p:
            self.assertIs(util._active_progress.get(), p)
            util.set_label("x")
            util.set_total(3)
            util.begin_stage("a")
            util.end_stage()
        self.assertIsNone(util._active_progress.get())

    def test_stop_progress_no_active(self):
        util.stop_progress()

    def test_stop_progress_active(self):
        with util.Progress(1, "x", quiet=True) as p:
            self.assertIs(util._active_progress.get(), p)
            util.stop_progress()
            self.assertIsNone(util._active_progress.get())

    def test_split_spec_and_option_value(self):
        self.assertEqual(util.split_spec("a, b,,c"), ["a", "b", "c"])
        self.assertEqual(util.parse_option_value("true"), True)
        self.assertEqual(util.parse_option_value("1"), 1)

    def test_format_table(self):
        import pandas as pd

        t = util.format_table(pd.DataFrame([{"h1": "a", "h2": "b"}]))
        self.assertIn("h1", t)

    def test_split_after_dashes_and_target_text(self):
        argv, tail = util.split_after_dashes(["a", "--", "b", "c"])
        self.assertEqual(argv, ["a"])
        self.assertEqual(tail, ["b", "c"])
        self.assertEqual(util.target_text("f:s"), "f:s")

    def test_parse_target_args_basic(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        args = util.parse_target_args(parser, ["ls:main"], allow_mode=False)
        self.assertEqual(args.target, "ls:main")

    def test_with_progress_decorator(self):
        @util.with_progress(2, "x")
        def f():
            util.set_label("l")
            util.begin_stage("s")
            util.end_stage()
            return 1

        self.assertEqual(f(), 1)

    def test_bench_snippet(self):
        self.assertEqual(util.bench_snippet("nop"), ["nop"])

    def test_parse_code(self):
        code = util.parse_code("mov rax,1")
        self.assertIn("mov rax,1", code)

    def test_progress_dynamic_total(self):
        with util.Progress(None, "x", quiet=True) as p:
            p.begin("stage")
            p.advance()
            p.set_total(5)
            self.assertEqual(p._done, 1)

    def test_progress_lock_blocks_updates_but_step_forces(self):
        p = util.Progress(2, "x", quiet=True)
        self.assertIs(p.lock(), p)
        p.update("y")
        p.begin("stage")
        p.set_total(9)
        p.advance()
        p.end()
        self.assertEqual(p._done, 0)
        self.assertEqual(p._total, 2)
        self.assertNotEqual(p._description, "y")
        p.step("stepped")
        self.assertEqual(p._done, 1)
        self.assertEqual(p._description, "stepped")
        p.step()
        self.assertEqual(p._done, 2)

    def test_progress_step_with_bar_and_failing_refresh(self):
        p = util.Progress(2, "x", quiet=True)
        p._bar = Mock()
        p._task = 1
        p.step("label")
        self.assertEqual(p._done, 1)
        p._bar.refresh.side_effect = RuntimeError("boom")
        p.advance()
        self.assertEqual(p._done, 2)
        p._bar = None
        p._refresh()

    def test_with_progress_inside_active_progress(self):

        @util.with_progress(1, "inner")
        def inner():
            return 7

        with util.Progress(1, "outer", quiet=True):
            self.assertEqual(inner(), 7)

    def test_progress_methods_without_bar(self):
        p = util.Progress(2, "x", quiet=True)
        p.update("y")
        p.begin("s")
        p.set_total(3)
        p.advance()
        p.end()

    def test_with_progress_quiet_bool(self):
        with patch.object(util, "Progress") as progress_cls:

            @util.with_progress(1, "x", quiet=True)
            def f():
                return "ran"

            self.assertEqual(f(), "ran")
        progress_cls.assert_called_once_with(1, "x", quiet=True)

    def test_progress_tty_rendering(self):
        class _FilenoTty(io.StringIO):
            def isatty(self):
                return True

            def fileno(self):
                return 2

        err = _FilenoTty()
        console = util.Console(file=io.StringIO(), force_terminal=True)
        with (
            patch.object(util.sys, "stderr", err),
            patch.object(util, "Console", return_value=console),
        ):
            with util.Progress(2, "label") as p:
                self.assertTrue(p._enabled)
                self.assertIsNotNone(p._bar)
                p.begin("stage")
                p.advance()
                p.set_total(2)
                p.end()
        self.assertIsNone(p._bar)

    def test_embed_opens_tty(self):
        import perf.util as pcli

        shell = Mock()
        fake = types.ModuleType("IPython.terminal.embed")
        fake.InteractiveShellEmbed = Mock(return_value=shell)
        with (
            patch.dict(
                sys.modules,
                {
                    "IPython": types.ModuleType("IPython"),
                    "IPython.terminal.embed": fake,
                },
            ),
            patch.object(sys.stdin, "isatty", return_value=False),
            patch("builtins.open", side_effect=OSError()),
        ):
            pcli.embed({"df": 1}, "help")
        shell.register_magic_function.assert_called_once()
        fn = shell.register_magic_function.call_args.args[0]
        fn(None)

    def test_parse_target_args_invalid_config_value(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config.repeat=notanum", "ls:main"], allow_mode=False
            )

    def test_parse_option_value_types(self):
        self.assertEqual(util.parse_option_value("'abc'"), "abc")
        self.assertEqual(util.parse_option_value("3.5"), 3.5)
        self.assertEqual(util.parse_option_value("0x10"), 16)

    def test_split_spec_and_target_text(self):
        self.assertEqual(util.split_spec("a,b, c"), ["a", "b", "c"])
        self.assertEqual(util.target_text(("f", "s")), "f..s")

    def test_progress_context_manager_disabled(self):
        p = util.Progress(1, "x", quiet=True)
        with p:
            p.begin("s")
            p.advance()
        self.assertIsNone(p._bar)

    def test_with_progress_quiet_callable(self):
        with patch.object(util, "Progress") as progress_cls:

            @util.with_progress(1, "x", quiet=lambda bound: bound.get("q"))
            def f(q=False):
                return q

            self.assertTrue(f(q=True))
            self.assertFalse(f(q=False))
        self.assertEqual(
            [c.kwargs["quiet"] for c in progress_cls.call_args_list],
            [True, False],
        )

    def test_parse_option_value_bool_and_number(self):
        self.assertTrue(util.parse_option_value("yes"))
        self.assertFalse(util.parse_option_value("off"))
        self.assertEqual(util.parse_option_value("42"), 42)
        self.assertEqual(util.parse_option_value("3.0"), 3.0)
        self.assertEqual(util.parse_option_value('"x"'), "x")

    def test_split_after_dashes(self):
        self.assertEqual(util.split_after_dashes(["a", "--", "b"]), (["a"], ["b"]))
        self.assertEqual(util.split_after_dashes(["a"]), (["a"], []))

    def test_target_and_code_wrappers(self):
        self.assertEqual(util.target_text("abc"), "abc")
        self.assertEqual(util.target_text(None), "")
        self.assertEqual(util.target_text(("a", "b")), "a..b")
        self.assertEqual(util.parse_code("mov rax, 1"), (None, None, "mov rax, 1"))
        self.assertEqual(util.bench_code("mov rax, 1"), (None, None, "mov rax, 1"))

    def test_split_after_dashes_no_separator(self):
        argv, tail = util.split_after_dashes(["a", "b"])
        self.assertEqual(argv, ["a", "b"])
        self.assertEqual(tail, [])

    def test_parse_option_value_passthrough(self):
        self.assertEqual(util.parse_option_value("foo"), "foo")
        self.assertEqual(util.parse_option_value("false"), False)

    def test_parse_target_args_data_and_config(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--data", '{"rax": 1}', "--config.dcache.hit_rate=80", "ls:main"],
            allow_mode=False,
        )
        self.assertEqual(args.target, "ls:main")
        self.assertEqual(args.config["dcache"]["hit_rate"], 80)
        self.assertEqual(args.data["reg"]["rax"], 1)

    def test_parse_target_args_data_overrides(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--data.rax=7", "ls:main"],
            allow_mode=False,
        )
        self.assertEqual(args.data["reg"]["rax"], 7)

    def test_parse_target_args_unknown_config(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config.nope=1", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_config_file(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "c.json"
            cfg.write_text('{"icache": 70}')
            args = util.parse_target_args(
                parser, ["--config", str(cfg), "ls:main"], allow_mode=False
            )
        self.assertEqual(args.config["icache"], 70)

    def test_parse_target_args_data_file(self):
        import argparse
        import tempfile
        from pathlib import Path

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "d.json"
            p.write_text('{"reg":{"rbx":9}}')
            args = util.parse_target_args(
                parser, ["--data", str(p), "ls:main"], allow_mode=False
            )
        self.assertEqual(args.data["reg"]["rbx"], 9)

    def test_parse_target_args_invalid_data_json(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(parser, ["--data", "{", "ls:main"], allow_mode=False)

    def test_parse_target_args_unknown_flag(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(parser, ["--wat=1", "ls:main"], allow_mode=False)

    def test_parse_target_args_rejects_unknown_config_key(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config.not_a_key=1", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_data_bracket_and_mem(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--data[rbx]=11", "--data.0x1000=0x22", "ls:main"],
            allow_mode=False,
        )
        self.assertEqual(args.data["reg"]["rbx"], 11)
        self.assertEqual(args.data["mem"]["0x1000"], 0x22)

    def test_parse_target_args_backend_and_branch(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--config.backend=loop", "--config.branch=predictable", "ls:main"],
            allow_mode=False,
        )
        self.assertEqual(args.config["backend"], "loop")
        self.assertEqual(args.config["branch"], "predictable")

    def test_parse_target_args_cache_shortcut(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--config.icache=hot", "ls:main"],
            allow_mode=False,
        )
        self.assertIn("icache", args.config)

    def test_parse_target_args_nested_config(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--config.stack.size=4096", "ls:main"],
            allow_mode=False,
        )
        self.assertEqual(args.config["stack"][0]["size"], 4096)

    def test_parse_target_args_mem_char_range(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ['--data.0x2000="ab"', "ls:main"],
            allow_mode=False,
        )
        self.assertIn("mem", args.data)

    def test_parse_target_args_data_ns_form_rejected(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--data.x[0]=1", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_data_dotted_form_rejected(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--data.rbx.x=1", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_unknown_data_key(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--data.foo.bar=1", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_branch_bool_and_cache_rate(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            [
                "--config.branch=true",
                "--config.branch.prediction=unpredictable",
                "--config.dcache=50",
                "--config.dcache.hit_rate=80",
                "ls:main",
            ],
            allow_mode=False,
        )
        self.assertEqual(args.config["branch"], {"prediction": "unpredictable"})
        self.assertEqual(args.config["dcache"], {"hit_rate": 80})

    def test_parse_target_args_backend_nested(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--config.backend.seed=3", "ls:main"],
            allow_mode=False,
        )
        self.assertEqual(args.config["backend"]["seed"], 3)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config.backend.unknown=1", "ls:main"], allow_mode=False
            )
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config.stack.unknown=1", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_config_container_sweep(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--config.code.align=[16,32]", "ls:main"],
            allow_mode=False,
        )
        self.assertIsInstance(args.config["code"], list)

    def test_parse_target_args_missing_data_key(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(parser, ["--data.=1", "ls:main"], allow_mode=False)

    def test_parse_target_args_bad_data_json_string(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--data", "{bad}", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_missing_config_key(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(parser, ["--config.=1", "ls:main"], allow_mode=False)

    def _parse_lenient(self, argv):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        errs = []
        parser.error = errs.append
        args = util.parse_target_args(parser, argv, allow_mode=False)
        return args, errs

    def test_parse_target_args_value_errors_are_reported(self):

        _args, errs = self._parse_lenient(["--data.rdi={baditem}", "ls:main"])
        self.assertTrue(any("invalid dict item" in e for e in errs), errs)
        _args, errs = self._parse_lenient(["--config.dcache={baditem}", "ls:main"])
        self.assertTrue(any("invalid dict item" in e for e in errs), errs)
        _args, errs = self._parse_lenient(["--data[0x1000:]=256", "ls:main"])
        self.assertTrue(any("byte range value" in e for e in errs), errs)
        _args, errs = self._parse_lenient(["--data[0x1000:]=[1,300]", "ls:main"])
        self.assertTrue(any("byte range value" in e for e in errs), errs)
        _args, errs = self._parse_lenient(["--data[0x1000:]=[]", "ls:main"])
        self.assertTrue(any("unknown data key" in e for e in errs), errs)

    def test_parse_target_args_rejected_forms_continue_leniently(self):

        args, errs = self._parse_lenient(["--data.x[0]=1", "ls:main"])
        self.assertTrue(any("unknown data key" in e for e in errs), errs)
        self.assertIsNone(args.data)
        args, errs = self._parse_lenient(["--data.rbx.x=1", "ls:main"])
        self.assertTrue(any("unknown data key" in e for e in errs), errs)
        args, errs = self._parse_lenient(["ls:main", "-z=1"])
        self.assertTrue(any("unknown argument: -z=1" in e for e in errs), errs)
        _args, errs = self._parse_lenient(["--config.backend.bogus=1", "ls:main"])
        self.assertTrue(any("backend.bogus" in e for e in errs), errs)

    def test_parse_target_args_empty_bracket_and_dotted_keys(self):
        import argparse

        for argv in (
            ["--config.[0x1000]=1", "ls:main"],
            ["--config..=1", "ls:main"],
        ):
            parser = argparse.ArgumentParser(prog="perf-benchmark")
            parser.add_argument("target")
            parser.add_argument("--config", default=None)
            parser.add_argument("--data", default=None)
            with self.assertRaises(SystemExit):
                util.parse_target_args(parser, argv, allow_mode=False)

    def test_parse_target_args_cache_shortcut_and_branch_value(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser,
                ["--config.dcache=bogusshortcut", "--config.dcache.L1=80", "ls:main"],
                allow_mode=False,
            )
        _args, errs = self._parse_lenient(
            ["--config.branch=boguspred", "--config.branch[0x1000]=1", "ls:main"]
        )
        self.assertTrue(any("branch prediction" in e for e in errs), errs)
        _args, errs = self._parse_lenient(["--config.dcache=bogusshortcut", "ls:main"])
        self.assertTrue(errs)

    def test_parse_target_args_nested_and_sweep_branches(self):

        args, _errs = self._parse_lenient(["--config.thread.a.b=1", "ls:main"])
        self.assertEqual(args.config["thread"][0][0]["a"], {"b": 1})
        args, _errs = self._parse_lenient(["--config.code.a.b=[1,2]", "ls:main"])
        self.assertEqual(
            args.config["code"],
            [{"align": 1, "a": {"b": 1}}, {"align": 1, "a": {"b": 2}}],
        )
        args, _errs = self._parse_lenient(
            [
                '--config.code=[{"align":16},{"align":16}]',
                "--config.code.a.b=[1,2]",
                "ls:main",
            ]
        )
        self.assertEqual(len(args.config["code"]), 2)
        args, _errs = self._parse_lenient(
            ["--config.branch[0x1000]=predictable", "ls:main"]
        )
        self.assertEqual(args.config["branch"][0]["0x1000"], "predictable")

    def test_parse_target_args_address_alternatives_from_file(self):
        import json

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump({"branch": None, "dcache": {"L1": "hot"}}, handle)
            cfg_path = handle.name
        self.addCleanup(lambda: Path(cfg_path).unlink(missing_ok=True))
        args, _errs = self._parse_lenient(
            [f"--config={cfg_path}", "--config.branch[0x1000]=predictable", "ls:main"]
        )
        self.assertEqual(args.config["branch"], {"0x1000": "predictable"})
        args, _errs = self._parse_lenient(
            [f"--config={cfg_path}", "--config.dcache.L1[0x1000]=hot", "ls:main"]
        )
        self.assertEqual(args.config["dcache"]["L1"], {"0x1000": "hot"})

    def test_parse_target_args_unreadable_data_file(self):
        import os

        if getattr(os, "geteuid", lambda: 1)() == 0:
            self.skipTest("root can read regardless of mode bits")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            handle.write("{}")
            data_path = handle.name
        os.chmod(data_path, 0)

        def restore():
            os.chmod(data_path, 0o600)
            Path(data_path).unlink(missing_ok=True)

        self.addCleanup(restore)
        _args, errs = self._parse_lenient(["--data", data_path, "ls:main"])
        self.assertTrue(any("cannot read --data" in e for e in errs), errs)

    def test_parse_target_args_remaining_branches(self):
        import argparse

        args, _errs = self._parse_lenient(
            [
                "--config.dcache.L1.hit_rate=90",
                "--config.dcache.L1[0x1000]=hot",
                "ls:main",
            ]
        )
        self.assertEqual(args.config["dcache"]["L1"], {"hit_rate": 90, "0x1000": "hot"})
        args, _errs = self._parse_lenient(
            ["--config.icache=hot", "--config.icache.L1i=80", "ls:main"]
        )
        self.assertEqual(args.config["icache"], {"hit_rate": 100, "L1i": 80})
        args, _errs = self._parse_lenient(
            [
                '--config.code=[{"align":16,"a":{"z":1}}]',
                "--config.code.a.b=[3,4]",
                "ls:main",
            ]
        )
        self.assertEqual(args.config["code"][0]["a"], {"z": 1, "b": 3})
        args, _errs = self._parse_lenient(
            ["--config.thread.a.b=1", "--config.thread.a.c=2", "ls:main"]
        )
        self.assertEqual(args.config["thread"][0][0]["a"], {"b": 1, "c": 2})
        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config.icache.L1[0x1000]=hot", "ls:main"], allow_mode=False
            )

    def test_with_progress_unbindable_arguments(self):

        @util.with_progress(1, "x")
        def needs_arg(value):
            return value

        with self.assertRaises(TypeError):
            # pylint: disable-next=no-value-for-parameter
            needs_arg()

    def test_progress_refresh_swallows_exception(self):
        p = util.Progress(1, "x", quiet=True)
        p._bar = Mock()
        p._task = 1
        p._bar.refresh.side_effect = RuntimeError("boom")
        p._refresh()

    def test_progress_is_file_and_target_text(self):
        self.assertFalse(util._is_file("a b"))
        self.assertEqual(util.target_text(["a", "b"]), "a..b")
        self.assertEqual(util.target_text(None), "")

    def test_with_progress_region_and_parse_code(self):
        seen = []

        def quiet(bound):
            seen.append(bound)
            return True

        @util.with_progress(1, "test", quiet=quiet)
        def sample(value, quiet=False):
            return value, quiet

        self.assertEqual(sample(3), (3, False))
        self.assertEqual(seen[0]["value"], 3)
        with self.assertRaises(ValueError):
            util.region(["a", ""])
        self.assertEqual(util.region(["a", "b"]), ("a", "b"))
        with self.assertRaises(ValueError):
            util.region("a..")
        self.assertIsNone(util.region(""))
        self.assertEqual(util.parse_code(":"), (None, None, None))
        self.assertEqual(util.bench_snippet(["foo", "bar"]), ["foo", "bar"])
        self.assertIsNone(util.bench_snippet(None))

    def test_state_column_helpers(self):
        self.assertTrue(util._is_state_col("data.rdi"))
        self.assertTrue(util._is_state_col("mem-0x0"))
        self.assertFalse(util._is_state_col("name"))
        formatted = util._format_state([[1.0, 2.5], None, "raw"])
        self.assertEqual(formatted, ["[1, 2.5]", "", "raw"])

    def test_embed_reopens_dev_tty(self):
        shell = Mock()
        fake = types.ModuleType("IPython.terminal.embed")
        fake.InteractiveShellEmbed = Mock(return_value=shell)
        tty_file = io.StringIO()
        orig_stdin = sys.stdin
        with (
            patch.dict(
                sys.modules,
                {
                    "IPython": types.ModuleType("IPython"),
                    "IPython.terminal.embed": fake,
                },
            ),
            patch.object(sys.stdin, "isatty", return_value=False),
            patch("builtins.open", return_value=tty_file) as open_mock,
        ):
            try:
                util.embed({"x": 1}, "usage")
            finally:
                sys.stdin = orig_stdin
        open_mock.assert_called_with("/dev/tty", encoding="utf-8")
        self.assertEqual(sys.stdin, orig_stdin)
        shell.assert_called_once()

    def test_parse_target_args_invalid_data_value(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--data.rdi={bad}", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_invalid_config_override_value(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config.foo={bad}", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_data_bracket_register(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser, ["--data[rax]=5", "ls:main"], allow_mode=False
        )
        self.assertEqual(args.data["reg"]["rax"], 5)

    def test_parse_target_args_rejects_non_object_data(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--data", "[1,2]", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_rejects_unknown_backend_name(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config.backend.nope=1", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_rejects_missing_config_path(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--config=not_a_file.json", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_rejects_data_file_read_error(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(
                parser, ["--data", "/no/such/data.json", "ls:main"], allow_mode=False
            )

    def test_parse_target_args_code_sweep(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--config.code.align=[16,32]", "ls:main"],
            allow_mode=False,
        )
        aligns = [c.get("align") for c in args.config["code"]]
        self.assertEqual(aligns, [16, 32])

    def test_parse_target_args_branch_address_override(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        args = util.parse_target_args(
            parser,
            ["--config.branch.mem[0x1000]=predictable", "ls:main"],
            allow_mode=False,
        )
        branch = (
            args.config["branch"][0]
            if isinstance(args.config["branch"], list)
            else args.config["branch"]
        )
        self.assertIn("0x1000", branch["mem"])

    def test_parse_target_args_unknown_flag_without_equals(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf-benchmark")
        parser.add_argument("target")
        parser.add_argument("--config", default=None)
        parser.add_argument("--data", default=None)
        with self.assertRaises(SystemExit):
            util.parse_target_args(parser, ["--bogus", "ls:main"], allow_mode=False)


class TestCliArgumentParsing(unittest.TestCase):
    def _parse(self, argv):
        bm = _bench_cli()
        return bm.parse_target_args(bm._build_parser(), argv)

    def test_shared_embed_invokes_ipython(self):
        import perf.util as pcli

        shell = Mock()
        shell_cls = Mock(return_value=shell)
        fake = types.ModuleType("IPython.terminal.embed")
        fake.InteractiveShellEmbed = shell_cls
        with (
            patch.dict(
                sys.modules,
                {
                    "IPython": types.ModuleType("IPython"),
                    "IPython.terminal.embed": fake,
                },
            ),
            patch.object(sys.stdin, "isatty", return_value=True),
        ):
            pcli.embed({"df": 1}, "help")
        shell_cls.assert_called_once()
        shell.register_magic_function.assert_called_once()
        shell.assert_called_once()

    def test_shared_embed_ignores_missing_tty(self):
        import perf.util as pcli

        shell_cls = Mock(return_value=Mock())
        fake = types.ModuleType("IPython.terminal.embed")
        fake.InteractiveShellEmbed = shell_cls
        with (
            patch.dict(
                sys.modules,
                {
                    "IPython": types.ModuleType("IPython"),
                    "IPython.terminal.embed": fake,
                },
            ),
            patch.object(sys.stdin, "isatty", return_value=False),
            patch("builtins.open", side_effect=OSError("no tty")),
        ):
            pcli.embed({"df": 1})
        shell_cls.assert_called_once()

    def test_address_and_nested_config_parsing(self):
        args = self._parse(
            [
                "mov eax, 42",
                "--config.branch.mem[0x1000]=predictable",
                "--config.dcache.L1[0x2000]=50",
                "--config.stack.size=[4096,8192]",
                "--config.thread.affinity=0",
                "--config.dcache.hit_rate=75",
                "--config.branch=predictable",
            ]
        )
        self.assertTrue(args.config_explicit)
        self.assertEqual(args.config["branch"], "predictable")
        self.assertEqual(args.config["dcache"]["hit_rate"], 75)
        self.assertEqual(args.config["thread"][0][0]["affinity"], 0)
        self.assertEqual(len(args.config["stack"]), 2)
        addressed = self._parse(
            [
                "mov eax, 42",
                "--config.branch.mem[0x1000]=predictable",
                "--config.dcache.L1[0x2000]=50",
            ]
        )
        self.assertIn("0x1000", addressed.config["branch"][0]["mem"])
        self.assertIn("L1", addressed.config["dcache"][0])

    def test_invalid_config_and_data_overrides_exit(self):
        bad = [
            ["--config.bogus=1"],
            ["--config.backend.bogus=1"],
            ["--config.backend.seed.extra=1"],
            ["--config.backend.iterations.min.extra=1"],
            ["--config.backend.iterations.bad=1"],
            ["--config.backend.external.bad=1"],
            ["--config.backend.external.lib.extra=1"],
            ["--config.backend.loop.bad=1"],
            ["--config.stack.bad=1"],
            ["--config.branch.bad[0x1000]=predictable"],
            ["--config.branch.mem.x[0x1000]=predictable"],
            ["--config.dcache.L4[0x1000]=50"],
            ["--config.dcache.L1.x[0x1000]=50"],
            ["--config.stack[0x1000]=1"],
            ["--config.=1"],
            ["--data.=1"],
            ["--data.bad.key=1"],
            ["--data[0x1000:]=[256]"],
            ["--config", "/nonexistent/config.json"],
            ["--data", "/nonexistent/data.json"],
            ["--data", "{bad json"],
        ]
        for extra in bad:
            with self.subTest(args=extra):
                with self.assertRaises(SystemExit):
                    self._parse(["mov eax, 42", *extra])

    def test_config_and_data_files_and_backend_map(self):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"backend": {"latency": "unroll"}}))
            data = Path(tmp) / "data.json"
            data.write_text(json.dumps({"rdi": 7}))
            args = self._parse(
                ["mov eax, 42", "--config", str(cfg), "--data", str(data)]
            )
            self.assertEqual(args.config["backend"]["latency"], "unroll")
            self.assertEqual(args.data["reg"]["rdi"], 7)
            invalid = Path(tmp) / "bad.json"
            invalid.write_text("[1]")
            with self.assertRaises(SystemExit):
                self._parse(["mov eax, 42", "--config", str(invalid)])
            invalid.write_text("{bad")
            with self.assertRaises(SystemExit):
                self._parse(["mov eax, 42", "--config", str(invalid)])
            with self.assertRaises(SystemExit):
                self._parse(["mov eax, 42", "--data", str(invalid)])
            has_data = Path(tmp) / "data_cfg.json"
            has_data.write_text(json.dumps({"data": {}}))
            with self.assertRaises(SystemExit):
                self._parse(["mov eax, 42", "--config", str(has_data)])

    def test_config_file_perfconfig_and_inline_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bench.perfconfig"
            path.write_text(
                "[benchmark]\ndcache = cold\nmode = latency\n",
                encoding="utf-8",
            )
            args = self._parse(["mov eax, 42", "--config", str(path)])
            self.assertEqual(args.config["dcache"], "cold")
        args = self._parse(["mov eax, 42", "--config", '{"dcache": "hot"}'])
        self.assertEqual(args.config["dcache"], "hot")
        args = self._parse(["mov eax, 42", "--config.dcache.L1=hit_rate:75"])
        self.assertEqual(args.config["dcache"]["L1"]["hit_rate"], 75)

    def test_data_pointer_and_char_range_and_unknown_argument(self):
        args = self._parse(
            [
                "mov eax, 42",
                "--data[0x4200000000:]=hi",
                "--data[0x4200000100]=7",
                "--data.rax=1",
            ]
        )
        self.assertIn("0x4200000000", args.data["mem"])
        self.assertIn("chars", args.data)
        with self.assertRaises(SystemExit):
            self._parse(["mov eax, 42", "--unknown=1"])
        with self.assertRaises(SystemExit):
            self._parse(["mov eax, 42", "--data.=1"])


class TestIsFile(unittest.TestCase):
    def test_is_file(self):
        from perf.util import _is_file

        self.assertFalse(_is_file("hello world"))
        self.assertFalse(_is_file("a,b"))
        self.assertTrue(_is_file("src/perf/util.py"))
        self.assertTrue(_is_file("./foo"))
        self.assertTrue(_is_file("~/foo"))


class TestNormalizeArgv(unittest.TestCase):
    def test_normalize_argv_converts_space_form(self):
        from perf.util import normalize_argv

        self.assertEqual(
            normalize_argv(["a.out:main", "--argv", "-a", "--argv", "/tmp"]),
            ["a.out:main", "--argv=-a", "--argv=/tmp"],
        )

    def test_normalize_argv_keeps_equals_form(self):
        from perf.util import normalize_argv

        self.assertEqual(
            normalize_argv(["--argv=-a", "--argv=--flag"]),
            ["--argv=-a", "--argv=--flag"],
        )

    def test_normalize_argv_leaves_missing_value_for_parser(self):
        from perf.util import normalize_argv

        self.assertEqual(normalize_argv(["--argv"]), ["--argv"])

    def test_normalize_argv_does_not_touch_other_args(self):
        from perf.util import normalize_argv

        argv = ["--env", "A=1", "--", "file.dat"]
        self.assertEqual(normalize_argv(argv), argv)


class TestFormatTable(unittest.TestCase):
    def test_format_table_renders_markdown(self):
        from perf.util import format_table

        df = pd.DataFrame({"name": ["a", "b"]})
        self.assertEqual(
            format_table(df),
            "|   | name |\n|--:|:-----|\n| 0 | a    |\n| 1 | b    |",
        )

    def test_format_table_handles_none(self):
        from perf.util import format_table

        self.assertEqual(format_table(None), "")

    def test_format_table_formats_state_columns(self):
        from perf.util import format_table

        df = pd.DataFrame(
            {
                "index": [0, 1],
                "data.rdi": [[1, 2], None],
                "name": ["a", "b"],
            }
        )
        text = format_table(df)
        self.assertIn("[1, 2]", text)
        self.assertNotIn("[[1, 2]]", text)
        self.assertNotIn("[]", text)
