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
            patch("perf.exec.is_shared_library", return_value=True),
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


class TestSharedCliCoverage(unittest.TestCase):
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
            self.assertEqual(args.data["regs"]["rdi"], 7)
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


class TestUtilHelpers(unittest.TestCase):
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
