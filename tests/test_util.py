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

import io
import unittest
from unittest.mock import patch

import pandas as pd

import perf.util as util


class _ProgressTty(io.StringIO):
    def isatty(self):
        return True


class _ProgressBadTty:
    def isatty(self):
        raise OSError("no isatty")


class TestProgress(unittest.TestCase):
    def test_quiet_is_a_noop(self):
        bar = util.Progress(2, "fizz", quiet=True)
        bar.update("before")
        bar.advance()
        with patch.object(util.sys, "stderr", io.StringIO()) as err:
            with bar:
                bar.update("fizz/latency")
                bar.advance()
            bar.__exit__(None, None, None)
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
            with util.Progress(1, "[bold]fizz") as bar:
                bar.update("[red]fizz/throughput")
                task = bar._bar.tasks[bar._task]
                desc = getattr(task.description, "plain", task.description)
                self.assertEqual(str(desc).lstrip("\\"), "[red]fizz/throughput")
                self.assertTrue(bar._bar.live.transient)
                bar.advance()
        self.assertIsNone(bar._bar)
        self.assertNotIn("fizz", err.getvalue())

    def test_set_total_updates_the_task(self):
        err = _ProgressTty()
        with patch.object(util.sys, "stderr", err):
            with util.Progress(1, "fizz") as bar:
                bar.set_total(3)
                task = bar._bar.tasks[bar._task]
                self.assertEqual(task.total, 3)

    def test_stops_on_exception(self):
        with patch.object(util.sys, "stderr", _ProgressTty()):
            bar = util.Progress(1, "fizz")
            with self.assertRaises(ValueError):
                with bar:
                    raise ValueError("boom")
        self.assertIsNone(bar._bar)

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

            def set_label(self, label):
                seen["labels"].append(label)
                super().set_label(label)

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
        with util.progress_stage("explore"):
            pass

    def test_dynamic_total_grows_per_stage(self):
        with util.Progress(None, "fizz", quiet=True) as bar:
            util.begin_stage("disassemble")
            self.assertEqual(bar._total, 1)
            util.end_stage()
            util.begin_stage("explore")
            self.assertEqual(bar._total, 2)
            util.end_stage()
            self.assertEqual(bar._done, 2)
            with util.progress_stage("verify"):
                pass
            self.assertEqual(bar._done, 3)
        self.assertIsNone(bar._bar)
        self.assertIsNone(util._active_progress.get())

    def test_benchmark_quiet_and_label(self):
        import perf.bench as bench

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
        self.assertEqual(seen["init"], (None, "benchmarking", True))
        self.assertEqual(seen["labels"], ["benchmarking", "fizz_buzz"])
        self.assertEqual(seen["bar"]._total, seen["totals"][0])
        self.assertGreater(seen["totals"][0], 0)
        self.assertEqual(seen["begins"], ["latency"])
        self.assertEqual(seen["advances"], seen["totals"][0])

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
        self.assertEqual(seen["init"], (3, "comparing", False))
        self.assertEqual(seen["begins"], ["prepare", "compare", "adjust"])
        self.assertEqual(seen["advances"], 3)

    def test_analyze_quiet_and_label(self):
        import perf.mca as mca

        seen = {}
        with patch.object(util, "Progress", self._recording_bar(seen)):
            df = mca.analyze(target={"asm": "nop"}, name="fizz_buzz", quiet=True)
        self.assertEqual(len(df), 1)
        self.assertEqual(seen["init"], (None, "analyzing", True))
        self.assertEqual(seen["labels"], ["analyzing", "fizz_buzz"])
        self.assertEqual(seen["begins"], ["disassemble"])
        self.assertEqual(seen["advances"], 1)

    def test_analyze_reports_required_stages(self):
        import perf.mca as mca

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
        self.assertEqual(seen["init"], (None, "analyzing", True))
        self.assertEqual(seen["begins"], ["trace", "explore"])
        self.assertEqual(seen["advances"], 2)
        self.assertEqual(seen["bar"]._total, 2)

    def test_analyze_auto_explore_grows_total(self):
        import perf.mca as mca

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
        self.assertEqual(seen["init"], (None, "analyzing", True))
        self.assertEqual(seen["begins"], ["disassemble", "explore"])
        self.assertEqual(seen["advances"], 2)
        self.assertEqual(seen["bar"]._total, 2)
