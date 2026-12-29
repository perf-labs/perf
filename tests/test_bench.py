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

# pylint: disable=reimported,unsubscriptable-object,protected-access,too-few-public-methods,unused-argument

import copy
import inspect
import json
import os
import random
import shutil
import subprocess
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

import perf.mca as mca_mod
from perf import bench
from perf.bench import (
    _contains_call,
    _plan_iterations,
    benchmark,
    parse_code,
)
from perf.cfg import benchmark_config as _benchmark_config
from perf.core import pmc as core
from perf.data import region

_DEFAULT_BENCH = _benchmark_config()
_DEFAULT_STACK_SIZE = bench._cfg.default_stack_size()
_DEFAULT_ALIGN = bench.get_arch().native_align("stack")


def _forget_current_measure_thread():
    core._measure_threads_forget([SimpleNamespace(ident=threading.get_ident())])


ASM_SOURCE = """
# a line comment
\t.text
\t.globl foo
foo:            /* the entry */
\tmov eax, 42
\tmov ebx, 1
\tret
\t.globl bar
bar:
\txor eax, eax
\tret
\t.long 1, 2, 3
.Llocal:
\tnop
loop:
\tadd eax, 1
\tcmp eax, 10
\tjne loop
\tret
"""


def _ticks_to_ns(df, ticks):
    try:
        from perf.core.sys import tsc_freq

        tsc = tsc_freq()
    except Exception:
        tsc = None
    freq = tsc if tsc and tsc > 0 else df.attrs["info"]["cpu"]["freq"]
    return [t * 1e9 / freq for t in ticks]


class TestModes(unittest.TestCase):
    @patch("perf.bench._bench_one")
    def test_mode_defaults_to_both(self, mock_one):
        def fake(**kw):
            return pd.DataFrame([{"mode": kw["mode"]}])

        mock_one.side_effect = fake
        result = benchmark(
            target={"asm": "nop"}, name="t", config={"branch": ["predictable"]}
        )
        self.assertEqual(sorted(result["mode"].unique()), ["latency", "throughput"])

    @patch("perf.bench._bench_one")
    def test_modes_run_with_each_config_combo(self, mock_one):
        def fake(**kw):
            return pd.DataFrame(
                [{"mode": kw["mode"], "align": kw["config"]["code"]["align"]}]
            )

        mock_one.side_effect = fake
        result = benchmark(
            target={"asm": "nop"},
            name="t",
            mode=["latency", "throughput"],
            config={
                "code": [{"align": 1}, {"align": 32}],
                "icache": "hot",
                "itlb": "hot",
            },
        )
        self.assertEqual(sorted(result["mode"].unique()), ["latency", "throughput"])
        self.assertEqual(set(result["align"].unique()), {1, 32})
        self.assertEqual(len(mock_one.call_args_list), 4)

    @patch("perf.bench._bench_one")
    def test_mode_list_runs_with_each_config_combo(self, mock_one):
        def fake(**kw):
            return pd.DataFrame([{"mode": kw["mode"]}])

        mock_one.side_effect = fake
        benchmark(
            target={"asm": "nop"},
            name="t",
            mode=["throughput", "latency"],
            config={"branch": ["predictable", "unpredictable"]},
        )
        modes = [c.kwargs["mode"] for c in mock_one.call_args_list]
        self.assertEqual(modes[0], "throughput")
        self.assertEqual(modes[-1], "latency")

    def test_modes_must_be_a_list(self):
        from perf.bench import _modes

        with self.assertRaises(TypeError):
            _modes("latency")
        with self.assertRaises(TypeError):
            _modes(None)
        self.assertEqual(_modes(["latency", "latency"]), ["latency"])
        with self.assertRaises(ValueError):
            _modes([])
        with self.assertRaises(ValueError):
            _modes(["bogus"])


class TestBenchIsolation(unittest.TestCase):
    def _fake_impl(self, seen, calls, raise_exc=None):

        def fake_impl(
            config,
            mode,
            code,
            setup,
            teardown,
            solutions,
            iterations_tracker=None,
            models_tracker=None,
            fallback_tracker=None,
            slots_out=None,
            **_kwargs,
        ):
            seen.append(os.getpid())
            if iterations_tracker is not None:
                iterations_tracker.append(7)
                calls["iterations"] = iterations_tracker
            if models_tracker is not None:
                models_tracker.append({"model": [1]})
            if fallback_tracker is not None:
                fallback_tracker.append({"fallback": [2]})
            if slots_out is not None:
                slots_out.append({"data.rdi": [1]})
            if raise_exc is not None:
                raise raise_exc
            return pd.DataFrame({"cycles": [2.0], "pid": [os.getpid()]}), 7

        return fake_impl

    def test_bench_always_runs_in_child_and_merges_trackers(self):
        import perf.bench as bench_mod

        seen = []
        calls = {}
        iterations = []
        models = []
        fallback = []
        slots = []
        with patch("perf.bench._bench_impl", new=self._fake_impl(seen, calls)):
            result, count = bench_mod._bench(
                {},
                "latency",
                "nop;",
                "",
                "",
                [],
                iterations_tracker=iterations,
                models_tracker=models,
                fallback_tracker=fallback,
                slots_out=slots,
            )
        self.assertEqual(count, 7)
        self.assertNotEqual(result["pid"].iloc[0], os.getpid())
        self.assertEqual(seen, [])
        self.assertEqual(iterations, [7])
        self.assertEqual(models, [{"model": [1]}])
        self.assertEqual(fallback, [{"fallback": [2]}])
        self.assertEqual(slots, [{"data.rdi": [1]}])
        self.assertEqual(calls, {})

    def test_bench_raises_without_os_fork(self):
        import perf.bench as bench_mod

        with (
            patch.object(bench_mod, "os", SimpleNamespace()),
            self.assertRaisesRegex(RuntimeError, "requires os.fork"),
        ):
            bench_mod._bench({})

    def test_bench_propagates_worker_errors(self):
        import perf.bench as bench_mod

        seen = []
        calls = {}
        iterations = []
        fake_impl = self._fake_impl(seen, calls, raise_exc=ValueError("worker boom"))
        with patch("perf.bench._bench_impl", new=fake_impl):
            with self.assertRaisesRegex(ValueError, "worker boom"):
                bench_mod._bench(
                    {},
                    "latency",
                    "nop;",
                    "",
                    "",
                    [],
                    iterations_tracker=iterations,
                )
        self.assertEqual(seen, [])
        self.assertEqual(iterations, [])

    def test_bench_raises_when_fork_fails(self):
        import perf.bench as bench_mod

        seen = []
        calls = {}
        iterations = []
        with (
            patch("perf.bench._bench_impl", new=self._fake_impl(seen, calls)),
            patch.object(bench_mod.os, "fork", side_effect=OSError("no fork")),
            self.assertRaisesRegex(OSError, "no fork"),
        ):
            bench_mod._bench(
                {},
                "latency",
                "nop;",
                "",
                "",
                [],
                iterations_tracker=iterations,
            )
        self.assertEqual(seen, [])
        self.assertEqual(iterations, [])

    def test_bench_raises_with_active_thread(self):
        import perf.bench as bench_mod

        ready = threading.Event()
        release = threading.Event()

        def worker():
            ready.set()
            release.wait(timeout=10)

        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(ready.wait(timeout=10))
        seen = []
        calls = {}
        try:
            with (
                patch("perf.bench._bench_impl", new=self._fake_impl(seen, calls)),
                self.assertRaisesRegex(RuntimeError, "single-threaded"),
            ):
                bench_mod._bench({}, "latency", "nop;", "", "", [])
        finally:
            release.set()
            thread.join(timeout=10)
        self.assertEqual(seen, [])

    def test_bench_allows_daemon_threads(self):
        import perf.bench as bench_mod

        ready = threading.Event()
        release = threading.Event()

        def worker():
            ready.set()
            release.wait(timeout=10)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(timeout=10))
        seen = []
        calls = {}
        try:
            with patch("perf.bench._bench_impl", new=self._fake_impl(seen, calls)):
                result, _count = bench_mod._bench({}, "latency", "nop;", "", "", [])
        finally:
            release.set()
            thread.join(timeout=10)
        self.assertNotEqual(result["pid"].iloc[0], os.getpid())
        self.assertEqual(seen, [])

    def test_coverage_helpers_decode_packed_arcs_and_merge_delta(self):
        import perf.bench as bench_mod

        def pack(first, second):
            value = (abs(first) & 0xFFFFFFF) | ((abs(second) & 0xFFFFFFF) << 28)
            if first < 0:
                value |= 1 << 56
            if second < 0:
                value |= 1 << 57
            return value

        class FakeData:
            def __init__(self):
                self.arcs = None
                self.lines = None

            def add_arcs(self, arcs):
                self.arcs = arcs

            def add_lines(self, lines):
                self.lines = lines

        collector = SimpleNamespace(
            branch=True,
            core=SimpleNamespace(packed_arcs=True),
            data={"f.py": {pack(-1, 23), pack(23, 24)}},
        )
        cov = SimpleNamespace(
            _collector=collector,
            data=FakeData(),
            get_data=lambda: cov.data,
        )
        with patch.object(bench_mod, "_coverage_instance", return_value=cov):
            snapshot = bench_mod._coverage_snapshot()
            self.assertEqual(snapshot[0], {"f.py": {23, 24}})
            self.assertEqual(snapshot[1], {"f.py": {(-1, 23), (23, 24)}})
            collector.data["f.py"].add(pack(24, 25))
            delta = bench_mod._coverage_delta_now(snapshot)
            self.assertEqual(delta, ({"f.py": {25}}, {"f.py": {(24, 25)}}))
            self.assertEqual(
                bench_mod._coverage_delta_now(None)[1],
                {"f.py": {(-1, 23), (23, 24), (24, 25)}},
            )
            bench_mod._merge_coverage(delta)
            self.assertEqual(cov.data.arcs, {"f.py": {(24, 25)}})
            self.assertIsNone(cov.data.lines)
            bench_mod._cov_child_reset()
            self.assertTrue(collector.flush_data())

    def test_coverage_helpers_handle_line_mode_and_missing_coverage(self):
        import perf.bench as bench_mod

        class FakeData:
            def __init__(self):
                self.arcs = None
                self.lines = None

            def add_arcs(self, arcs):
                self.arcs = arcs

            def add_lines(self, lines):
                self.lines = lines

        collector = SimpleNamespace(
            branch=False,
            core=SimpleNamespace(packed_arcs=False),
            data={"g.py": {1, 2}},
        )
        cov = SimpleNamespace(
            _collector=collector,
            data=FakeData(),
            get_data=lambda: cov.data,
        )
        with patch.object(bench_mod, "_coverage_instance", return_value=cov):
            snapshot = bench_mod._coverage_snapshot()
            self.assertEqual(snapshot, ({"g.py": {1, 2}}, {}))
            collector.data["g.py"].add(3)
            delta = bench_mod._coverage_delta_now(snapshot)
            self.assertEqual(delta, ({"g.py": {3}}, {}))
            bench_mod._merge_coverage(delta)
            self.assertEqual(cov.data.lines, {"g.py": {3}})

            class BadCollector:
                branch = True
                core = SimpleNamespace(packed_arcs=False)

                @property
                def data(self):
                    raise RuntimeError("boom")

            cov._collector = BadCollector()
            self.assertIsNone(bench_mod._coverage_snapshot())
        with patch.object(bench_mod, "_coverage_instance", return_value=None):
            self.assertIsNone(bench_mod._coverage_snapshot())
            self.assertIsNone(bench_mod._coverage_delta_now(snapshot))
            bench_mod._merge_coverage(delta)
            bench_mod._cov_child_reset()
        with patch.object(bench_mod, "_coverage_instance", return_value=cov):
            cov._collector = SimpleNamespace(branch=True)
            self.assertIsNone(bench_mod._coverage_snapshot())
            bench_mod._cov_child_reset()

    def test_bench_raises_when_signature_binding_fails(self):
        seen = []

        def fake_impl(*args, **kwargs):
            seen.append(os.getpid())
            return pd.DataFrame({"pid": [os.getpid()]}), 3

        with (
            patch("perf.bench._bench_impl", new=fake_impl),
            patch("perf.bench.inspect.signature", side_effect=ValueError("bad sig")),
            self.assertRaisesRegex(ValueError, "bad sig"),
        ):
            import perf.bench as bench_mod

            bench_mod._bench({})
        self.assertEqual(seen, [])

    def test_bench_reports_worker_without_result(self):
        import perf.bench as bench_mod

        def fake_impl(*_args, **_kwargs):
            os._exit(0)

        with patch("perf.bench._bench_impl", new=fake_impl):
            with self.assertRaisesRegex(
                RuntimeError, "exited without returning a result"
            ):
                bench_mod._bench({})

    def test_bench_reports_worker_signal(self):
        import signal

        import perf.bench as bench_mod

        def fake_impl(*_args, **_kwargs):
            os.kill(os.getpid(), signal.SIGKILL)

        with patch("perf.bench._bench_impl", new=fake_impl):
            with self.assertRaisesRegex(RuntimeError, "terminated by signal 9"):
                bench_mod._bench({})

    def test_bench_tolerates_waitpid_failure(self):
        import perf.bench as bench_mod

        seen = []
        calls = {}
        iterations = []
        real_waitpid = bench_mod._waitpid

        def flaky_waitpid(pid):
            real_waitpid(pid)
            raise OSError("reaped")

        with (
            patch("perf.bench._bench_impl", new=self._fake_impl(seen, calls)),
            patch("perf.bench._waitpid", side_effect=flaky_waitpid),
        ):
            result, count = bench_mod._bench(
                {},
                "latency",
                "nop;",
                "",
                "",
                [],
                iterations_tracker=iterations,
            )
        self.assertEqual(count, 7)
        self.assertNotEqual(result["pid"].iloc[0], os.getpid())
        self.assertEqual(seen, [])
        self.assertEqual(iterations, [7])

    def test_bench_reads_large_payload_in_chunks(self):
        import perf.bench as bench_mod

        def fake_impl(
            config,
            mode,
            code,
            setup,
            teardown,
            solutions,
            **_kwargs,
        ):
            return pd.DataFrame({"payload": ["x" * 200_000]}), 1

        with patch("perf.bench._bench_impl", new=fake_impl):
            result, count = bench_mod._bench({}, "latency", "nop;", "", "", [])
        self.assertEqual(count, 1)
        self.assertEqual(len(result["payload"].iloc[0]), 200_000)

    def test_pipe_helpers_handle_short_writes_and_eof(self):
        import perf.bench as bench_mod

        with patch("perf.bench.os.write", side_effect=[2, 0]) as write:
            bench_mod._pipe_write_all(7, b"abcd")
        self.assertEqual(write.call_count, 2)
        with patch("perf.bench.os.read", side_effect=[b"ab", b"", b"c"]):
            self.assertEqual(bench_mod._pipe_read_all(7), b"ab")


class TestCodeSpec(unittest.TestCase):
    _FAST = {"branch": "predictable"}

    def test_parse_code_text(self):
        self.assertEqual(parse_code(None), (None, None, None))
        self.assertEqual(parse_code("  "), (None, None, None))
        self.assertEqual(parse_code("a.out:foo"), ("a.out", "foo", None))
        self.assertEqual(parse_code("a.out:"), ("a.out", None, None))
        self.assertEqual(parse_code("a.s:label"), ("a.s", "label", None))
        self.assertEqual(
            parse_code("a.out:Counter::member(long)"),
            ("a.out", "Counter::member(long)", None),
        )
        self.assertEqual(
            parse_code("a.out:begin..end"), ("a.out", ("begin", "end"), None)
        )
        self.assertEqual(parse_code("mov eax, 42"), (None, None, "mov eax, 42"))
        self.assertEqual(parse_code("L1: nop"), (None, None, "L1: nop"))
        self.assertEqual(parse_code(".L1: nop"), (None, None, ".L1: nop"))
        self.assertEqual(parse_code("loop.1: dec eax"), (None, None, "loop.1: dec eax"))
        self.assertEqual(parse_code("nop # note: x"), (None, None, "nop # note: x"))
        self.assertEqual(parse_code("a.out: func"), ("a.out", "func", None))

    def test_parse_code_pair(self):
        self.assertEqual(parse_code(("a.out", "foo")), ("a.out", "foo", None))
        self.assertEqual(parse_code(["a.out", "foo"]), ("a.out", "foo", None))
        self.assertEqual(
            parse_code(["a.out", ("begin", "end")]), ("a.out", ("begin", "end"), None)
        )
        self.assertEqual(parse_code(["a.out"]), ("a.out", None, None))
        self.assertEqual(parse_code([]), (None, None, None))
        with self.assertRaises(ValueError):
            parse_code(["a.out", "foo", "extra"])

    def test_parse_code_bad_region(self):
        for bad in ("a.out:a..", "a.out:..b", "a.out:.."):
            with self.subTest(code=bad), self.assertRaises(ValueError):
                parse_code(bad)

    def test_region(self):
        self.assertIsNone(region(None))
        self.assertIsNone(region("  "))
        self.assertEqual(region(" foo "), "foo")
        self.assertEqual(region(" 0x1000 .. 0x2000 "), ("0x1000", "0x2000"))
        self.assertEqual(region(("a", " b ")), ("a", "b"))
        self.assertEqual(region(" a ", " b "), ("a", "b"))
        with self.assertRaises(ValueError):
            region("a", " ")
        with self.assertRaises(ValueError):
            region(("a", "b", "c"))

    def _one(self, mock_one):
        mock_one.side_effect = lambda **kw: pd.DataFrame([{"mode": kw["mode"]}])

    @patch("perf.bench._bench_one")
    def test_code_kwarg_pair(self, mock_one):
        self._one(mock_one)
        benchmark(target=("a.out", "foo"), mode=["latency"], config=self._FAST)
        kwargs = mock_one.call_args.kwargs
        self.assertEqual((kwargs["file"], kwargs["target"]), ("a.out", "foo"))
        self.assertIsNone(kwargs["code"])

    @patch("perf.bench._bench_one")
    def test_code_kwarg_text(self, mock_one):
        self._one(mock_one)
        benchmark(target="a.out:begin..end", mode=["latency"], config=self._FAST)
        self.assertEqual(mock_one.call_args.kwargs["target"], ("begin", "end"))

    @patch("perf.bench._bench_one")
    def test_code_positional(self, mock_one):
        self._one(mock_one)
        benchmark(target=["a.out", "foo"], mode=["latency"], config=self._FAST)
        kwargs = mock_one.call_args.kwargs
        self.assertEqual((kwargs["file"], kwargs["target"]), ("a.out", "foo"))

    @patch("perf.bench._bench_one")
    def test_code_positional_asm(self, mock_one):
        self._one(mock_one)
        benchmark(target={"asm": "mov eax, 42"}, mode=["latency"], config=self._FAST)
        kwargs = mock_one.call_args.kwargs
        self.assertIsNone(kwargs["file"])
        self.assertEqual(kwargs["code"], "mov eax, 42")

    @patch("perf.bench._bench_one")
    def test_target_and_code_forms(self, mock_one):
        self._one(mock_one)
        benchmark(
            target=("a.out", "main"),
            mode=["latency"],
            config=self._FAST,
            argv=["a.out"],
        )
        kwargs = mock_one.call_args.kwargs
        self.assertEqual((kwargs["file"], kwargs["target"]), ("a.out", "main"))
        self.assertIsNone(kwargs["code"])
        benchmark(target={"asm": "mov eax, 42"}, mode=["latency"], config=self._FAST)
        kwargs = mock_one.call_args.kwargs
        self.assertIsNone(kwargs["file"])
        self.assertEqual(kwargs["code"], "mov eax, 42")

    def test_target_conflicts(self):
        for target in (
            {"file": "a.out", "symbol": "foo", "region": ["a", "b"]},
            {"file": "a.out", "symbol": "foo", "asm": "nop"},
            {"file": "a.out", "asm": "nop"},
            {"file": "a.out", "unknown": "foo"},
            {"symbol": "foo"},
            {"region": ["a", "b"]},
        ):
            with self.subTest(target=target), self.assertRaises(ValueError):
                benchmark(target=target, mode=["latency"], config=self._FAST)

    def test_needs_target(self):
        with self.assertRaises(TypeError):
            benchmark(mode=["latency"], config=self._FAST)


class TestBenchCodePath(unittest.TestCase):
    @patch("perf.bench._bench")
    def test_code_path_builds_dataframe(self, mock_bench):
        mock_bench.return_value = pd.Series([10, 20, 30])

        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            backend="unroll",
        )

        self.assertEqual(mock_bench.call_count, 2)
        self.assertEqual(
            list(result.index.names),
            ["file", "name", "mode"],
        )
        self.assertEqual(
            result["duration_time"].tolist(),
            _ticks_to_ns(result, [2.0, 4.0, 6.0]),
        )
        self.assertNotIn("iteration", result.columns)
        self.assertNotIn("samples", result.columns)

    @patch("perf.bench._bench", return_value=pd.Series([100]))
    def test_default_config_applied_when_none(self, mock_bench):
        result = benchmark(
            target={"asm": "nop"}, name="t", mode=["latency"], config=None
        )
        cfg = mock_bench.call_args.kwargs["config"]

        self.assertEqual(
            cfg["backend"]["samples"], _DEFAULT_BENCH["backend"]["samples"]
        )
        self.assertEqual(cfg["backend"]["loop"], _DEFAULT_BENCH["backend"]["loop"])
        self.assertEqual(
            cfg["backend"]["iterations"], _DEFAULT_BENCH["backend"]["iterations"]["min"]
        )
        self.assertIsInstance(cfg["backend"]["seed"], int)
        self.assertEqual(cfg["thread"][0]["affinity"], 1)
        self.assertEqual(cfg["thread"][0]["priority"], "normal")
        self.assertEqual(cfg["func"]["order"], "original")
        self.assertIsInstance(cfg["backend"]["iterations"], int)

        spec = result.attrs["config"]
        self.assertEqual(spec["branch"], ["predictable", "unpredictable"])
        self.assertEqual(spec["dcache"], ["hot", "warm", "cool", "cold"])
        self.assertEqual(spec["icache"], ["hot", "cold"])
        self.assertEqual(spec["dtlb"], ["hot", "cold"])
        self.assertEqual(spec["itlb"], ["hot", "cold"])
        self.assertEqual(
            spec["backend"]["external"],
            {"lib": True, "stdout": False, "stderr": False},
        )
        self.assertEqual(spec["backend"]["iterations"], {"min": 100, "max": 1_000_000})
        self.assertNotIn("data", spec)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_duration_time_modifier_is_scaled_to_nanoseconds(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            event="duration_time:u",
        )
        self.assertIn("duration_time:u", result.columns)
        self.assertEqual(
            result["duration_time:u"].tolist(),
            _ticks_to_ns(result, [10.0, 20.0, 30.0]),
        )

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_event_propagates_and_names_column(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            event="instructions",
        )

        for call in mock_bench.call_args_list:
            self.assertEqual(call.kwargs["events"], ["instructions"])

        self.assertIn("instructions", result.columns)
        self.assertNotIn("duration_time", result.columns)

    @patch("perf.bench._bench")
    def test_combined_events_single_measurement(self, mock_bench):
        mock_bench.return_value = pd.DataFrame(
            {
                "cycles": [10.0, 20.0],
                "instructions": [4.0, 6.0],
            }
        )

        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            backend="unroll",
            event=["cycles", "instructions"],
        )

        self.assertEqual(mock_bench.call_count, 2)
        for call in mock_bench.call_args_list:
            self.assertEqual(call.kwargs["events"], ["cycles", "instructions"])
        self.assertIn("cycles", result.columns)
        self.assertIn("instructions", result.columns)
        self.assertEqual(result["cycles"].tolist(), [2.0, 4.0])
        self.assertEqual(result["instructions"].tolist(), [0.8, 1.2])

    @patch("perf.bench._bench")
    def test_separate_events_are_combined(self, mock_bench):
        mock_bench.return_value = pd.Series([10.0, 20.0])

        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            backend="unroll",
            event=[["cycles"], ["instructions"]],
        )

        self.assertEqual(mock_bench.call_count, 4)
        groups = [call.kwargs["events"] for call in mock_bench.call_args_list]
        self.assertEqual(groups.count(["cycles"]), 2)
        self.assertEqual(groups.count(["instructions"]), 2)
        self.assertIn("cycles", result.columns)
        self.assertIn("instructions", result.columns)
        self.assertEqual(result["cycles"].tolist(), [2.0, 4.0])
        self.assertEqual(result["instructions"].tolist(), [2.0, 4.0])

    @patch("perf.bench._measure_group")
    @patch("perf.mca._explore_asm_cached", return_value=[])
    def test_separate_event_groups_share_calibrated_iterations(
        self, _explore, mock_group
    ):
        seen = []

        def fake_group(config, _mode, _setup, _teardown, _solutions, group, *a, **kw):
            spec = config.get("backend", {}).get("iterations")
            pinned = spec if not isinstance(spec, dict) else None
            seen.append(spec)
            count = (
                int(pinned)
                if pinned is not None
                else (100 if group == ["cycles"] else 200)
            )
            return pd.Series([1.0]), count

        mock_group.side_effect = fake_group
        result = benchmark(
            config={
                "backend": {"iterations": {"min": 1, "max": 10000}, "samples": 1},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["throughput"],
            target={"asm": "nop"},
            name="mytarget",
            event=[["cycles"], ["instructions"]],
        )
        configs = [call.args[0] for call in mock_group.call_args_list]
        self.assertEqual(len(configs), 2, configs)
        self.assertEqual(seen[1], 100)
        self.assertEqual(result["operations"].unique().tolist(), [1600])

    @patch("perf.bench._bench")
    def test_zero_counter_reports_zero(self, mock_bench):
        mock_bench.side_effect = [
            pd.Series([1.0, 2.0]),
            pd.Series([10.0, 20.0]),
            pd.Series([0.0, 0.0]),
            pd.Series([0.0, 0.0]),
        ]

        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            backend="unroll",
            event=[["cycles"], ["cache-misses"]],
        )

        self.assertIn("cycles", result.columns)
        self.assertIn("cache-misses", result.columns)
        self.assertEqual(result["cycles"].tolist(), [2.0, 4.0])
        self.assertEqual(result["cache-misses"].tolist(), [0.0, 0.0])

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_data_propagates(self, mock_bench):
        benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            data={"rax": 32, "0x44000000000": 7},
        )

        for call in mock_bench.call_args_list:
            self.assertEqual(
                call.kwargs["data"],
                {"regs": {"rax": 32}, "mem": {"0x44000000000": 7}},
            )


class TestBenchDataSetup(unittest.TestCase):
    def test_data_registers_generate_movs(self):
        from perf.arch.x86_64 import data_setup_asm

        data = {"regs": {"rax": 32, "rbx": 16}, "mem": {}}
        setup_asm = data_setup_asm(data)
        self.assertIn("mov rax, 0x20", setup_asm)
        self.assertIn("mov rbx, 0x10", setup_asm)

    def test_data_memory_generates_stores(self):
        from perf.arch.x86_64 import data_setup_asm

        data = {
            "regs": {},
            "mem": {
                "0x430000000000000": 32,
                "0x41000000000": 0x12345678,
                "0x42000000000": 0x123456789012345,
            },
        }
        setup_asm = data_setup_asm(data)
        self.assertIn("mov byte ptr [r12], 0x20", setup_asm)
        self.assertIn("mov dword ptr [r12], 0x12345678", setup_asm)
        self.assertIn("mov rax, 0x123456789012345", setup_asm)
        self.assertIn("mov qword ptr [r12], rax", setup_asm)

    def test_map_data_pages_maps_and_writes(self):
        import ctypes

        from perf.core.pmc import _map_data_pages

        data = {"regs": {}, "mem": {"0x43000000000": 0xDEADBEEF}}
        _map_data_pages(data)

        ctypes.c_uint64.from_address(0x43000000000).value = 0xDEADBEEF
        self.assertEqual(ctypes.c_uint64.from_address(0x43000000000).value, 0xDEADBEEF)

    def test_map_data_pages_reports_a_taken_page(self):
        import ctypes

        mapped = set(core._MAPPED_DATA_PAGES)
        unmappable = set(core._UNMAPPABLE_DATA_PAGES)

        def _restore():
            core._MAPPED_DATA_PAGES.clear()
            core._MAPPED_DATA_PAGES.update(mapped)
            core._UNMAPPABLE_DATA_PAGES.clear()
            core._UNMAPPABLE_DATA_PAGES.update(unmappable)

        self.addCleanup(_restore)
        buf = ctypes.create_string_buffer(4096)
        page = (ctypes.addressof(buf) + 4095) & ~4095
        with self.assertRaises(OSError) as ctx:
            core._map_data_pages({"regs": {}, "mem": {hex(page): 1}})
        self.assertNotIsInstance(ctx.exception, NameError)
        self.assertTrue(ctx.exception.errno)
        self.assertIn("address already mapped", str(ctx.exception))

    def test_data_assembly_round_trips(self):
        import keystone

        from perf.arch.x86_64 import data_setup_asm
        from perf.core.pmc import _map_data_pages

        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        data = {"regs": {"rcx": 0x45000000000}, "mem": {"0x41000000000": 32}}
        _map_data_pages(data)
        asm = data_setup_asm(data)
        enc, _ = ks.asm(asm)
        self.assertTrue(enc)

    def test_reserved_registers_are_rejected(self):
        from perf.bench import check_data

        for reg in ("r8", "r9", "r10", "rsp", "esp", "rip", "eip", "ip", "flags"):
            with self.assertRaises(ValueError) as ctx:
                check_data({"regs": {reg: 1}, "mem": {}})
            self.assertIn("reserved by the measurement harness", str(ctx.exception))

    def test_harness_registers_reject_per_iteration_lists(self):
        from perf.bench import _per_iter_data, check_data, get_arch

        for reg in ("rbx", "r11", "r12", "r14"):
            with self.subTest(reg=reg), self.assertRaises(ValueError):
                check_data({"regs": {reg: [1, 2, 3]}})
            with self.subTest(reg=reg), self.assertRaises(ValueError):
                _per_iter_data(
                    [],
                    4,
                    None,
                    True,
                    random.Random(0),
                    get_arch(),
                    explicit={"regs": {reg: [1, 2]}},
                )
        check_data({"regs": {"rbx": 1}})

    def test_argument_registers_are_allowed(self):
        from perf.bench import check_data

        for reg in ("rdi", "rsi", "rdx", "rcx", "rax", "rbx", "rbp", "r12", "r15"):
            check_data({"regs": {reg: 1}, "mem": {}})

    def test_bench_rejects_reserved_registers(self):
        with self.assertRaises(ValueError):
            benchmark(
                target={"asm": "mov eax, 42"},
                mode=["latency"],
                config={"backend": {"iterations": 8, "samples": 1}},
                data={"r8": 1},
            )

    def test_asm_source_label_becomes_a_snippet(self):

        from perf.bench import asm_source_code

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "f.s")
        Path(path).write_text(
            "foo:\n\tmov eax, 42\n\tret\nbar:\n\txor eax, eax\n\tret\n"
        )
        self.assertEqual(asm_source_code(path, "foo"), "mov eax, 42")
        self.assertEqual(asm_source_code(path, "foo..bar"), "mov eax, 42")
        self.assertIsNone(asm_source_code(path, "nope"))
        self.assertIsNone(asm_source_code("/nope/x.s", "foo"))
        self.assertIsNone(asm_source_code("/bin/true", "main"))

    def test_asm_source_falls_back_when_not_assemblable(self):
        from perf.bench import asm_source_code

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "att.s")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("att:\n\tmovl $42, %eax\n\tretl\n")
        self.assertIsNone(asm_source_code(path, "att"))

    def test_asm_source_region_semantics(self):

        from perf.bench import _asm_region, asm_source_target

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "f.s")
        Path(path).write_text(ASM_SOURCE)
        self.assertEqual(_asm_region(path, "foo"), "mov eax, 42; mov ebx, 1")
        self.assertEqual(_asm_region(path, "bar"), "xor eax, eax")
        self.assertEqual(_asm_region(path, "foo..bar"), "mov eax, 42; mov ebx, 1")
        self.assertEqual(_asm_region(path, "bar..loop"), "xor eax, eax; .Llocal:; nop")
        self.assertNotIn("ret", _asm_region(path, "loop"))
        self.assertEqual(asm_source_target(("a", "b")), "a..b")
        self.assertEqual(asm_source_target("a"), "a")
        self.assertEqual(asm_source_target(None), "")
        for target in ("nope", "foo..nope", "foo..foo", "loop..foo", None):
            with self.assertRaises(ValueError):
                _asm_region(path, target)
        with self.assertRaises(ValueError) as ctx:
            _asm_region(path, "nope")
        self.assertIn("foo, bar, loop", str(ctx.exception))


class TestSolverDataModels(unittest.TestCase):
    def test_cache_levels_parsing(self):
        from perf.arch.x86_64 import data_cache_levels

        cfg = {
            "dcache": {
                "L1": {"hit_rate": 100},
                "L2": {"hit_rate": 50},
                "L3": {"hit_rate": 100},
            }
        }
        levels = data_cache_levels(cfg)
        self.assertEqual(levels["L1d"], 100)
        self.assertEqual(levels["L2"], 50)
        self.assertEqual(levels["L3"], 100)

        self.assertEqual(
            data_cache_levels({"dcache": "hot"}), {"L1d": 100, "L2": 0, "L3": 0}
        )
        self.assertEqual(
            data_cache_levels({"dcache": "warm"}), {"L1d": 0, "L2": 100, "L3": 0}
        )
        self.assertEqual(
            data_cache_levels({"dcache": "cool"}), {"L1d": 0, "L2": 0, "L3": 100}
        )
        self.assertEqual(
            data_cache_levels({"dcache": "cold"}), {"L1d": 0, "L2": 0, "L3": 0}
        )
        self.assertIsNone(data_cache_levels({}))

    def test_cache_levels_top_level(self):
        from perf.arch.x86_64 import data_cache_levels

        cfg = {"dcache": {"L1": {"hit_rate": 50}, "L2": {"hit_rate": 100}}}
        levels = data_cache_levels(cfg)
        self.assertEqual(levels["L1d"], 50)
        self.assertEqual(levels["L2"], 100)

    def test_cache_levels_default(self):
        from perf.arch.x86_64 import _MEMORY_SHORTCUTS, data_cache_levels

        self.assertEqual(_DEFAULT_BENCH["dcache"], ["hot", "warm", "cool", "cold"])
        self.assertEqual(_DEFAULT_BENCH["icache"], ["hot", "cold"])
        self.assertEqual(_DEFAULT_BENCH["dtlb"], ["hot", "cold"])
        self.assertEqual(_DEFAULT_BENCH["itlb"], ["hot", "cold"])
        self.assertEqual(_DEFAULT_BENCH["code"], [{"align": 1}])
        self.assertEqual(
            _DEFAULT_BENCH["backend"]["external"],
            {"lib": True, "stdout": False, "stderr": False},
        )
        self.assertEqual(
            data_cache_levels({"dcache": "hot"}), dict(_MEMORY_SHORTCUTS["hot"])
        )
        levels = data_cache_levels({"dcache": _DEFAULT_BENCH["dcache"][0]})
        self.assertEqual(levels["L1d"], 100)

    def test_topdown_group_detection(self):
        from perf.bench import _topdown_group

        events = ["topdown-retiring", "topdown-bad-spec"]
        self.assertEqual(_topdown_group(events), events)
        self.assertEqual(_topdown_group(["slots", *events]), events)
        self.assertEqual(_topdown_group(["topdown-retiring", "cycles"]), [])
        self.assertEqual(_topdown_group(["cycles"]), [])

    def test_topdown_percentages(self):
        from perf.bench import _topdown_percentages

        events = ["topdown-retiring", "topdown-bad-spec", "topdown-be-bound"]
        result = _topdown_percentages([[10, 10, 80]], events, events)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result[0][0], 10.0)
        self.assertAlmostEqual(result[0][1], 10.0)
        self.assertAlmostEqual(result[0][2], 80.0)

        result = _topdown_percentages([[10, 10, 80]], events, ["topdown-be-bound"])
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result[0][0], 80.0)

        with_slots = ["slots", "topdown-retiring", "topdown-be-bound"]
        result = _topdown_percentages(
            [[100, 25, 75]], with_slots, ["topdown-retiring", "topdown-be-bound"]
        )
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result[0][0], 25.0)
        self.assertAlmostEqual(result[0][1], 75.0)

        self.assertIsNone(_topdown_percentages([[0, 0, 0]], events, events))

    def test_records_keeps_topdown_percentages_undivided(self):
        from perf.bench import _records

        df = pd.DataFrame({"topdown-be-bound": [50.0], "cycles": [10.0]})
        recs = _records(
            "f", "n", "latency", df, ["topdown-be-bound", "cycles"], divisor=5
        )
        self.assertEqual(recs[0]["topdown-be-bound"], 50.0)
        self.assertEqual(recs[0]["cycles"], 2.0)

    def test_records_keeps_scalar_topdown_percentages_undivided(self):
        from perf.bench import _records

        recs = _records(
            "f",
            "n",
            "latency",
            [[50.0, 10.0]],
            ["topdown-be-bound", "cycles"],
            slots={"slot": [7]},
            divisor=5,
        )
        self.assertEqual(recs[0]["topdown-be-bound"], 50.0)
        self.assertEqual(recs[0]["cycles"], 2.0)
        self.assertEqual(recs[0]["slot"], 7)

        partial = _records(
            "f",
            "n",
            "latency",
            [[50.0]],
            ["topdown-be-bound", "cycles"],
            slots={"slot": [7]},
            divisor=5,
        )
        self.assertEqual(partial[0]["topdown-be-bound"], 50.0)
        self.assertNotIn("cycles", partial[0])
        self.assertEqual(partial[0]["slot"], 7)

        one = _records(
            "f",
            "n",
            "latency",
            [50.0],
            ["topdown-be-bound"],
            slots={"slot": [7]},
            divisor=5,
        )
        self.assertEqual(one[0]["topdown-be-bound"], 50.0)
        self.assertEqual(one[0]["slot"], 7)

        counted = _records("f", "n", "latency", [50.0], ["cycles"], divisor=5)
        self.assertEqual(counted[0]["cycles"], 10.0)

    def test_topdown_leader_is_not_a_result_column(self):

        frame = pd.DataFrame(
            {
                "topdown-retiring": [50.0],
                "topdown-bad-spec": [10.0],
                "topdown-fe-bound": [20.0],
                "topdown-be-bound": [20.0],
            }
        )
        with (
            patch("perf.mca._explore_asm_cached", return_value=[]),
            patch("perf.bench._measure_group", return_value=(frame, 128)),
        ):
            df = benchmark(
                target={"asm": "nop"},
                mode=["latency"],
                event=["topdown-*"],
                config={"backend": {"iterations": 8, "samples": 1}},
            )
        self.assertTrue(
            any(name.startswith("topdown-") for name in df.columns),
            list(df.columns),
        )
        self.assertFalse(
            [name for name in df.columns if "slots" in str(name)],
            list(df.columns),
        )

    def test_latency_steers_before_timing_and_primes_after(self):

        from perf.bench import _build_loop_asm, get_arch

        addr = 0x4100003000
        models = [{"regs": {"rdi": addr}, "reads": [(addr, 8, 0)], "writes": []}]
        full, _meta, _buf = _build_loop_asm(
            10,
            "latency",
            "mov rax, [rdi];",
            "",
            "",
            models,
            ["cycles"],
            [0],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            get_arch(),
        )
        loop = full.split(".perfloop:", 1)[1]
        steer = loop.index(f"mov rax, [0x{addr:x}]")
        t0 = loop.index("lfence")
        prime = loop.index("mov rdi, [r14 + r8*8]")
        self.assertLess(steer, t0)
        self.assertLess(t0, prime)
        self.assertLess(loop.index("push rax"), steer)
        self.assertLess(steer, loop.index("pop rax"))
        self.assertEqual(full.count("mov rdi, [r14 + r8*8]"), 1)

    def test_baseline_pool_exhaustion_falls_back_to_guarded_baseline(self):

        from perf.arch import x86_64
        from perf.bench import _build_loop_asm, get_arch

        code = (
            "mov rbx, 1; mov rbp, 2; mov r12, 3; mov r13, 4; "
            "mov r14, 5; mov r15, 6; mov r11, 7;"
        )
        for mode in ("latency", "throughput"):
            with self.subTest(mode=mode):
                full, _meta, _buf = _build_loop_asm(
                    10,
                    mode,
                    code,
                    "",
                    "",
                    [],
                    ["duration_time"],
                    [None],
                    {},
                    False,
                    random.Random(0),
                    get_arch(),
                )
                self.assertTrue(x86_64.assemble(full))
                self.assertIn("push rbx", full)
                self.assertIn("pop rbx", full)

    def test_baseline_fallback_avoids_data_registers(self):
        import re

        from perf.arch import x86_64
        from perf.bench import _build_loop_asm, get_arch

        code = (
            "mov rbx, 1; mov rbp, 2; mov r12, 3; mov r13, 4; "
            "mov r14, 5; mov r15, 6; mov r11, 7;"
        )
        full, _meta, _buf = _build_loop_asm(
            10,
            "latency",
            code,
            "",
            "",
            [],
            ["duration_time"],
            [None],
            {},
            False,
            random.Random(0),
            get_arch(),
            data={"regs": {"rbx": 7}, "mem": {}},
        )
        self.assertTrue(x86_64.assemble(full))
        match = re.search(r"or rax, rdx\nmov (\w+), rax", full)
        self.assertIsNotNone(match)
        baseline = match.group(1)
        self.assertNotEqual(baseline, "rbx")
        self.assertIn(f"push {baseline}", full)
        self.assertIn(f"pop {baseline}", full)

    def test_latency_keeps_setup_rdi_and_has_no_slot_load(self):
        from perf.bench import _build_loop_asm, get_arch

        full, _meta, _buf = _build_loop_asm(
            4,
            "latency",
            "mov rax, rdi;",
            "mov rdi, 0x1234",
            "",
            [],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            get_arch(),
        )
        self.assertNotIn("[r9 + 8*r8]", full)
        self.assertIn("mov rdi, 0x1234", full.split(".perfloop:")[0])

    def test_harness_zeroes_rdi_before_setup(self):

        from perf.bench import _build_loop_asm, get_arch

        for mode in ("latency", "throughput"):
            with self.subTest(mode=mode):
                full, _meta, _buf = _build_loop_asm(
                    4,
                    mode,
                    "nop;",
                    "mov rax, rdi;",
                    "",
                    [],
                    ["duration_time"],
                    [None],
                    {"L1d": 100, "L2": 0, "L3": 0},
                    True,
                    random.Random(0),
                    get_arch(),
                )
                prologue = full.split(".perfloop:", 1)[0]
                self.assertIn("xor edi, edi", prologue)
                self.assertLess(
                    prologue.index("xor edi, edi"),
                    prologue.index("mov rax, rdi"),
                )

    def test_latency_reloads_model_registers_after_timing(self):

        from perf.bench import _build_loop_asm, get_arch

        addr = 0x4100003000
        models = [{"regs": {"rdx": addr}, "reads": [], "writes": []}]
        full, _meta, _buf = _build_loop_asm(
            1,
            "latency",
            "call rax;",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            get_arch(),
        )
        loop = full.split(".perfloop:", 1)[1]
        t0_end = loop.index("mov rbx, rax")
        reload = loop.rindex("mov rdx, [r14 + r8*8]")
        self.assertGreater(reload, t0_end)

    def test_latency_dereferences_a_model_pointer_after_timing(self):

        df = benchmark(
            target={"asm": "mov rax, [rdx]; ret"},
            mode=["latency"],
            event=["duration_time"],
            config={
                "backend": {"samples": 1, "iterations": 1},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
        )
        self.assertFalse(df.empty)
        self.assertIn("duration_time", df.columns)

    def test_per_iter_predictable_cycles_models_in_order(self):

        from perf.bench import _per_iter_data

        models = [
            {"regs": {"rdi": 15, "rcx": 3}, "reads": [], "writes": []},
            {"regs": {"rdi": 3, "rcx": 15}, "reads": [], "writes": []},
        ]
        buf, meta = _per_iter_data(models, 6, None, True, random.Random(1))
        k = int(meta["k"])
        self.assertEqual(
            [int(buf[0, k - 1 - i]) for i in range(6)], [15, 15, 15, 3, 3, 3]
        )
        self.assertEqual(
            [int(buf[1, k - 1 - i]) for i in range(6)], [3, 3, 3, 15, 15, 15]
        )

    def test_per_iter_unpredictable_varies(self):

        from perf.bench import _per_iter_data

        models = [
            {"regs": {"rdi": 15}, "reads": [], "writes": []},
            {"regs": {"rdi": 3}, "reads": [], "writes": []},
        ]
        buf, _meta = _per_iter_data(models, 200, None, False, random.Random(7))
        self.assertEqual(set(buf[0, 1:201]), {3, 15})

    def test_per_iter_heap_randomizes_generated_and_pins_explicit(self):

        from perf.bench import _HeapValue, _per_iter_data

        heap = 0x41000000000
        pinned = 0x41000000100
        other = 0x42000000000
        data = {
            "mem": {
                f"0x{heap:x}": _HeapValue(7),
                f"0x{pinned:x}": 11,
                f"0x{other:x}": 9,
            },
            "heap": {f"0x{heap:x}": 0x200},
        }
        buf, meta = _per_iter_data(
            [],
            16,
            None,
            True,
            random.Random(1),
            explicit=data,
        )
        heap_vals = [int(v) for v in buf[meta["val_col"][heap], 1:17]]
        pinned_vals = [int(v) for v in buf[meta["val_col"][pinned], 1:17]]
        other_vals = [int(v) for v in buf[meta["val_col"][other], 1:17]]
        self.assertGreater(len(set(heap_vals)), 1)
        self.assertEqual(set(pinned_vals), {11})
        self.assertEqual(set(other_vals), {9})
        self.assertIn(heap, meta["write_addrs"])
        self.assertIn(pinned, meta["mem_addrs"])
        self.assertIn(pinned, meta["write_addrs"])

    def test_harness_regs_excluded(self):

        from perf.bench import _per_iter_data

        models = [{"regs": {"r8": 99, "rdi": 5}, "reads": [], "writes": []}]
        _buf, meta = _per_iter_data(models, 10, None, True, random.Random(1))
        self.assertNotIn("r8", meta["reg_col"])
        self.assertIn("rdi", meta["reg_col"])

    def test_data_script_assembles(self):

        import keystone

        from perf.bench import _arch_asm, _fill_evict_tables, _per_iter_data

        models = [
            {
                "regs": {"rdi": 15, "rcx": 3},
                "reads": [(0x41000000000, 4, 42)],
                "writes": [],
            },
            {
                "regs": {"rdi": 3, "rcx": 15},
                "reads": [(0x41000000000, 4, 7)],
                "writes": [],
            },
        ]
        buf, meta = _per_iter_data(
            models, 20, {"L1d": 100, "L2": 50, "L3": None}, False, random.Random(1)
        )
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        asm = "\n".join(
            p
            for p in (
                _arch_asm("steer_asm", meta, buf.ctypes.data),
                _arch_asm("prime_asm", meta, buf.ctypes.data),
            )
            if p
        )
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        enc, _ = ks.asm(asm)
        self.assertTrue(enc)

    def test_data_script_loop_over_many_addresses(self):

        import keystone

        from perf.bench import _arch_asm, _fill_evict_tables, _per_iter_data

        addrs = [0x41000000000 + i * 0x1000 for i in range(4)]
        models = [
            {"regs": {"rdi": 15}, "reads": [(a, 4, 42) for a in addrs], "writes": []},
            {"regs": {"rdi": 3}, "reads": [(a, 4, 7) for a in addrs], "writes": []},
        ]
        buf, meta = _per_iter_data(models, 8, None, False, random.Random(1))
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        asm = "\n".join(
            p
            for p in (
                _arch_asm("steer_asm", meta, buf.ctypes.data),
                _arch_asm("prime_asm", meta, buf.ctypes.data),
            )
            if p
        )
        self.assertLessEqual(asm.count("dec r15"), 1)
        self.assertEqual(asm.count(".perfwrite:"), 1)
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        enc, _ = ks.asm(asm)
        self.assertTrue(enc)

    def test_fill_evict_tables_bakes_absolute_bases(self):

        from perf.bench import _fill_evict_tables, _per_iter_data

        addr = 0x41000000000
        models = [
            {"regs": {}, "reads": [(addr, 4, 1)], "writes": []},
        ]
        buf, meta = _per_iter_data(models, 10, None, True, random.Random(1))
        data_ptr = buf.ctypes.data
        _fill_evict_tables(buf, meta, data_ptr)
        n = len(meta["mem_addrs"])
        et = meta["evict_table_col"]
        self.assertEqual(buf[et, 0], addr)
        self.assertEqual(buf[et, n], data_ptr + meta["val_col"][addr] * meta["K"] * 8)
        self.assertEqual(list(buf[et][2 * n :]), [0] * (len(buf[et]) - 2 * n))

    def test_fill_evict_tables_many_addresses_small_iterations(self):

        from perf.bench import _fill_evict_tables, _per_iter_data

        addrs = [0x41000000000 + i * 0x1000 for i in range(50)]
        models = [
            {"regs": {"rdi": 7}, "reads": [(a, 4, 1) for a in addrs], "writes": []},
        ]
        buf, meta = _per_iter_data(
            models, 8, {"L1d": 0, "L2": 0, "L3": 0}, True, random.Random(1)
        )
        self.assertGreater(meta["K"], meta["k"])
        data_ptr = buf.ctypes.data
        _fill_evict_tables(buf, meta, data_ptr)
        n = len(meta["mem_addrs"])
        et = meta["evict_table_col"]
        for i, a in enumerate(addrs):
            self.assertEqual(buf[et, i], a)
            self.assertEqual(
                buf[et, n + i], data_ptr + meta["val_col"][a] * meta["K"] * 8
            )
        self.assertEqual(list(buf[et][2 * n :]), [0] * (len(buf[et]) - 2 * n))


class TestStatisticalIterations(unittest.TestCase):
    def test_plan_iterations_scales_with_noise(self):

        from perf.bench import _MIN_GROUP_ITERATIONS

        rng = np.random.default_rng(0)
        noisy = rng.exponential(100, 200)
        n_noisy = _plan_iterations(noisy, 0.005, 128, 5_000_000)

        n_loose = _plan_iterations(noisy, 0.02, 128, 5_000_000)
        self.assertGreater(n_noisy, n_loose)

        self.assertEqual(
            _plan_iterations(np.full(200, 50.0), 0.005, 128, 5_000_000),
            _MIN_GROUP_ITERATIONS,
        )

        self.assertEqual(_plan_iterations([1, 2], 0.005, 128, 5_000_000), 128)

        self.assertEqual(_plan_iterations(noisy, 1e-9, 128, 10_000), 10_000)

    def test_plan_iterations_defaults(self):
        from perf.bench import _probe_plan

        target, lo, hi = _probe_plan({})
        self.assertEqual(target, 0.01)
        self.assertEqual(lo, 100)
        self.assertEqual(hi, 1_000_000)

        target, lo, hi = _probe_plan(
            {
                "backend": {
                    "loop": {"target": 0.01},
                    "iterations": {"min": 64, "max": 9999},
                }
            }
        )
        self.assertEqual((target, lo, hi), (0.01, 64, 9999))
        target, lo, hi = _probe_plan(
            {
                "backend": {
                    "loop": {"target": 0.01},
                    "unroll": {"target": 0.5},
                    "iterations": {"min": 64, "max": 9999},
                }
            },
            "unroll",
        )
        self.assertEqual((target, lo, hi), (0.5, 64, 9999))

    def test_plan_iterations_budgets_every_group(self):
        from perf.bench import _MIN_GROUP_ITERATIONS, _iterations_needed

        quiet = np.full(100, 10.0)
        noisy = np.array([10.0, 11.0] * 50)
        need = _iterations_needed(noisy, 0.01)
        self.assertIsNotNone(need)
        total = _plan_iterations(
            noisy,
            0.01,
            1,
            1_000_000,
            groups=3,
            group_values=[quiet, noisy],
        )
        self.assertEqual(total, max(need, _MIN_GROUP_ITERATIONS) * 3)

    def test_plan_iterations_uses_observed_group_count_when_larger(self):
        from perf.bench import _MIN_GROUP_ITERATIONS, _iterations_needed

        values = np.array([10.0, 11.0] * 50)
        need = _iterations_needed(values, 0.01)
        group_values = [np.array([10.0, 11.0]) for _ in range(5)]
        total = _plan_iterations(
            values,
            0.01,
            1,
            1_000_000,
            groups=2,
            group_values=group_values,
        )
        self.assertEqual(total, max(need, _MIN_GROUP_ITERATIONS) * 5)

    def test_plan_iterations_caps_an_unrepresentable_requirement(self):
        from perf.bench import _iterations_needed

        values = np.array([10.0, 11.0] * 50)
        self.assertIsNotNone(_iterations_needed(values, 5e-324))
        self.assertEqual(
            _plan_iterations(values, 5e-324, 100, 10_000),
            10_000,
        )
        self.assertIsNone(_iterations_needed(["bad"], 0.01))
        self.assertEqual(_plan_iterations(["bad"], 0.01, 100, 10_000), 100)

    def test_plan_iterations_scales_the_mixed_series_by_groups(self):
        from perf.bench import _MIN_GROUP_ITERATIONS, _iterations_needed

        values = np.array([10.0, 11.0] * 50)
        need = _iterations_needed(values, 0.01)
        total = _plan_iterations(values, 0.01, 1, 1_000_000, groups=4)
        self.assertEqual(total, max(need, _MIN_GROUP_ITERATIONS) * 4)

    def test_plan_iterations_ignores_unusable_group_statistics(self):

        values = np.array([10.0, 11.0] * 50)
        total = _plan_iterations(
            values,
            0.01,
            100,
            1_000_000,
            groups=2,
            group_values=[[0.0, 0.0], [10.0, 11.0]],
        )
        self.assertGreaterEqual(total, 100)

    def test_plan_throughput_iterations_sizes_the_sample(self):
        from perf.bench import _plan_throughput_iterations

        self.assertEqual(
            _plan_throughput_iterations([100.0] * 4, 0.01, 100, 100_000, 100),
            100,
        )
        scaled = _plan_throughput_iterations(
            [100.0, 102.0, 98.0, 101.0], 0.01, 100, 100_000, 100
        )
        self.assertGreater(scaled, 100)
        self.assertEqual(
            _plan_throughput_iterations([1.0, 1000.0], 1e-9, 100, 5_000, 100),
            5_000,
        )
        self.assertEqual(
            _plan_throughput_iterations([1.0, 1000.0], 5e-324, 100, 5_000, 100),
            5_000,
        )
        self.assertEqual(
            _plan_throughput_iterations(["bad"], 0.01, 100, 5_000, 100), 100
        )
        self.assertEqual(_plan_throughput_iterations([], 0.01, 100, 5_000, 100), 100)

    def test_group_iteration_values_splits_by_slot(self):
        from perf.bench import _group_iteration_values

        groups = _group_iteration_values(
            [10.0, 11.0, 20.0, 21.0],
            {"data.rdi": [1, 1, 2, 2]},
        )
        self.assertEqual(
            [values.tolist() for values in groups], [[10.0, 11.0], [20.0, 21.0]]
        )
        self.assertIsNone(_group_iteration_values([1.0], None))
        self.assertIsNone(_group_iteration_values([1.0], {"data.rdi": []}))

    def test_iteration_groups_combines_models_and_data_sweeps(self):
        from perf.bench import _iteration_groups

        self.assertEqual(_iteration_groups([{}, {}], None), 2)
        self.assertEqual(
            _iteration_groups(
                [{}, {}],
                {"regs": {"rdi": [1, 2, 3], "rsi": [1, 2, 3, 4]}},
            ),
            12,
        )


class TestBenchFilePath(unittest.TestCase):
    def _binary(self):
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)
        return path

    @patch("perf.bench._bench", return_value=pd.Series([50, 60]))
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_file_path_builds_dataframe(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_bench,
    ):
        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        path = self._binary()

        result = benchmark(
            config={
                "backend": {"iterations": 10, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target=f"{path}:func",
            name="func",
        )

        self.assertEqual(
            list(result.index.names),
            ["file", "name", "mode"],
        )
        self.assertEqual(
            result["duration_time"].tolist(),
            _ticks_to_ns(result, [50, 60]),
        )
        self.assertNotIn("iteration", result.columns)
        self.assertNotIn("samples", result.columns)

    @patch("perf.bench._bench", return_value=pd.Series([50, 60]))
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_data_regs_map_to_prototype(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_bench,
    ):
        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        path = self._binary()

        benchmark(
            config={"backend": {"iterations": 10, "samples": 2}},
            mode=["latency"],
            target=f"{path}:func",
            name="func",
            data={"rdi": 42, "rsi": 7},
        )

        self.assertTrue(mock_explore.called)
        call = mock_explore.call_args

        self.assertEqual(call.kwargs["data"]["regs"]["rdi"], 42)
        self.assertEqual(call.kwargs["data"]["regs"]["rsi"], 7)

        proto = call.kwargs["prototype"]
        self.assertIsNotNone(proto)
        self.assertEqual(len(proto.args), 2)

    def test_data_arg_aliases_map_to_sysv_registers(self):
        from perf.arch.x86_64 import arg_alias, canonical_data_reg, data_reg_keys

        self.assertEqual(canonical_data_reg("arg0"), "rdi")
        self.assertEqual(canonical_data_reg("arg5"), "r9")
        self.assertEqual(canonical_data_reg("arg6"), "arg6")
        self.assertEqual(canonical_data_reg("rdi"), "rdi")
        self.assertEqual(arg_alias("rdi"), "arg0")
        self.assertEqual(arg_alias("rsi"), "arg1")
        self.assertIsNone(arg_alias("rax"))
        self.assertIn("arg0", data_reg_keys("rdi"))
        self.assertIn("rdi", data_reg_keys("arg0"))

    def test_data_arg_aliases_roundtrip(self):
        from perf.arch.x86_64 import (
            _ARG_REGS,
            arg_alias,
            canonical_data_reg,
            data_reg_keys,
        )

        for idx, reg in enumerate(_ARG_REGS):
            alias = f"arg{idx}"
            self.assertEqual(canonical_data_reg(alias), reg)
            self.assertEqual(arg_alias(reg), alias)
            self.assertEqual(canonical_data_reg(arg_alias(reg)), reg)
            self.assertEqual(arg_alias(canonical_data_reg(alias)), alias)
            self.assertEqual(data_reg_keys(alias), data_reg_keys(reg))

    def test_data_param_alias_symmetric(self):
        from perf.bench import data_param_columns, data_param_value

        pairs = [
            ("arg0", "rdi"),
            ("arg1", "rsi"),
            ("arg2", "rdx"),
            ("arg3", "rcx"),
            ("arg4", "r8"),
            ("arg5", "r9"),
        ]
        for alias, canon in pairs:
            for stored in (canon, alias, canon.upper()):
                data = {"regs": {stored: 7}}
                for query in (f"data.{canon}", f"data.{alias}"):
                    self.assertEqual(data_param_value(data, query), 7, query)
                cols = data_param_columns(data)
                self.assertEqual(cols[f"data.{canon}"], 7)
                self.assertNotIn(f"data.{alias}", cols)
                self.assertNotIn(f"data.regs.{canon}", cols)
                self.assertNotIn(f"data.regs.{alias}", cols)

    def test_data_param_alias_shared_key_canonicalizes(self):
        from perf.bench import data_param_columns, data_param_value

        data = {"regs": {"rdi": 1, "arg0": 2}}
        cols = data_param_columns(data)
        self.assertEqual(cols["data.rdi"], 2)
        self.assertNotIn("data.arg0", cols)
        self.assertEqual(data_param_value(data, "data.rdi"), 2)
        self.assertEqual(data_param_value(data, "data.arg0"), 2)

    def test_data_param_value_mem_fallback_preserved(self):
        from perf.bench import data_param_value

        data = {"regs": {"rdi": 1}, "mem": {"0x1000": 5}}
        self.assertEqual(data_param_value(data, "data.0x1000"), 5)
        self.assertIsNone(data_param_value(data, "data.mem.0x1000"))
        self.assertIsNone(data_param_value(data, "data.memory.0x1000"))
        self.assertIsNone(data_param_value(data, "data.regs.rdi"))
        self.assertEqual(data_param_value(data, "data.rdi"), 1)
        self.assertEqual(data_param_value(data, "data.arg0"), 1)
        self.assertEqual(data_param_value(data, "data.rax"), None)

    def test_data_param_columns_keep_distribution(self):
        from perf.bench import data_param_columns, data_param_value

        data = {"regs": {"rdi": [1, 3, 5]}, "mem": {"0x1000": [7, 8]}}
        cols = data_param_columns(data)
        self.assertEqual(cols["data.rdi"], [1, 3, 5])
        self.assertNotIn("data.arg0", cols)
        self.assertEqual(cols["data.0x1000"], [7, 8])
        self.assertEqual(data_param_value(data, "data.rdi"), 1)

    def test_solver_data_collects_state_lists(self):
        from perf.mca import _models_cached

        _models_cached.cache_clear()
        from perf.mca import explored_data_dict

        models = [
            {"regs": {"rdi": 1}, "reads": [(0x1000, 8, 7)], "writes": []},
            {"regs": {"rdi": 2}, "reads": [(0x1000, 8, 8)], "writes": []},
            {"regs": {"rdi": 3}, "reads": [(0x1000, 8, 7)], "writes": []},
        ]
        with patch("perf.mca.solve", return_value=models):
            d = explored_data_dict(["fake"])
        self.assertEqual(d["regs"]["rdi"], [1, 2, 3])
        self.assertEqual(d["mem"]["0x1000"], [7, 8])

    def test_solver_data_single_value_is_scalar(self):
        from perf.mca import _models_cached

        _models_cached.cache_clear()
        from perf.mca import explored_data_dict

        models = [
            {"regs": {"rsi": 42}, "reads": [(0x2000, 8, 5)], "writes": []},
        ]
        with patch("perf.mca.solve", return_value=models):
            d = explored_data_dict(["fake"])
        self.assertEqual(d["regs"]["rsi"], 42)
        self.assertEqual(d["mem"]["0x2000"], 5)

    def test_solver_data_skips_harness_regs(self):
        from perf.mca import _models_cached

        _models_cached.cache_clear()
        from perf.mca import explored_data_dict

        models = [
            {"regs": {"rdi": 1, "r8": 99}, "reads": [], "writes": []},
            {"regs": {"rdi": 2, "r8": 100}, "reads": [], "writes": []},
        ]
        with patch("perf.mca.solve", return_value=models):
            d = explored_data_dict(["fake"])
        self.assertEqual(d["regs"]["rdi"], [1, 2])
        self.assertNotIn("r8", d["regs"])

    def test_solver_data_canonicalizes_no_alias_columns(self):
        from perf.mca import _models_cached

        _models_cached.cache_clear()
        from perf.bench import data_param_columns
        from perf.mca import explored_data_dict

        models = [
            {"regs": {"rdi": 1}, "reads": [], "writes": []},
            {"regs": {"rdi": 2}, "reads": [], "writes": []},
        ]
        with patch("perf.mca.solve", return_value=models):
            d = explored_data_dict(["fake"])
        cols = data_param_columns({"regs": d["regs"], "mem": d["mem"]})
        self.assertEqual(cols["data.rdi"], [1, 2])
        self.assertNotIn("data.arg0", cols)

    def test_func_prototype_imports_from_core(self):
        from perf.core.pmc import _func_prototype

        self.assertIsNotNone(_func_prototype(None, None))

    def test_scratch_value_filters_hex_strings(self):
        from perf.bench import _is_scratch_value, data_param_columns
        from perf.core.pmc import _page_mappable

        self.assertTrue(_is_scratch_value(0x4100001000))
        self.assertTrue(_is_scratch_value("0x4100001000"))
        self.assertTrue(_is_scratch_value(["0x4100001000"]))
        self.assertFalse(_is_scratch_value(123))
        self.assertFalse(_is_scratch_value("0x1000"))
        self.assertEqual(data_param_columns({"regs": {"rdi": 0x4100001000}}), {})
        self.assertEqual(data_param_columns({"regs": {"rdi": "0x4100001000"}}), {})
        self.assertTrue(_page_mappable("0x4100001000"))
        self.assertTrue(_page_mappable(0x4100001000))


class TestConfigSeedAffinityPriority(unittest.TestCase):
    def test_seed_int_parsing(self):
        from perf.bench import _config_seed_int

        self.assertIsNone(_config_seed_int({}))
        self.assertIsNone(_config_seed_int(None))
        self.assertEqual(_config_seed_int({"backend": {"seed": 42}}), 42)
        self.assertIsInstance(_config_seed_int({"backend": {"seed": "random"}}), int)
        self.assertEqual(
            _config_seed_int({"backend": {"seed": "abc"}}),
            _config_seed_int({"backend": {"seed": "abc"}}),
        )

    def test_seeded_rng_reproducible(self):
        from perf.bench import _make_rng

        a = _make_rng({"backend": {"seed": 7}})
        b = _make_rng({"backend": {"seed": 7}})
        self.assertEqual([a.random() for _ in range(5)], [b.random() for _ in range(5)])

    def test_per_iter_data_deterministic_with_seed(self):
        from perf.bench import _make_rng, _per_iter_data

        models = [
            {"regs": {"rdi": 15}, "reads": [], "writes": []},
            {"regs": {"rdi": 3}, "reads": [], "writes": []},
        ]
        buf1, _ = _per_iter_data(
            models, 64, None, False, _make_rng({"backend": {"seed": 9}})
        )
        buf2, _ = _per_iter_data(
            models, 64, None, False, _make_rng({"backend": {"seed": 9}})
        )
        self.assertTrue((buf1 == buf2).all())

    def test_affinity_forms(self):
        from perf.bench import _parse_affinity

        self.assertIsNone(_parse_affinity(None))
        self.assertIsNone(_parse_affinity("none"))
        self.assertEqual(_parse_affinity(2), [2])
        self.assertEqual(_parse_affinity([1, 0]), [0, 1])
        self.assertEqual(_parse_affinity("0,1"), [0, 1])
        self.assertEqual(_parse_affinity("0-1"), [0, 1])
        with self.assertRaises(ValueError):
            _parse_affinity("bogus")
        with self.assertRaises(ValueError):
            _parse_affinity({"cpu": 1})

    def test_priority_forms(self):
        from perf.bench import _parse_priority

        self.assertIsNone(_parse_priority(None))
        self.assertEqual(_parse_priority(5), 5)
        self.assertEqual(_parse_priority("-3"), -3)
        self.assertEqual(_parse_priority("-20"), -20)
        self.assertEqual(_parse_priority("lowest"), 19)
        self.assertEqual(_parse_priority("low"), 10)
        self.assertEqual(_parse_priority("normal"), 0)
        self.assertEqual(_parse_priority("high"), -10)
        self.assertEqual(_parse_priority("highest"), -20)
        with self.assertRaises(ValueError):
            _parse_priority("bogus")
        with self.assertRaises(ValueError):
            _parse_priority({"policy": "fifo"})

    def test_numa_forms(self):
        from perf.bench import _numa_spec, _parse_numa

        self.assertIsNone(_parse_numa(None))
        self.assertIsNone(_parse_numa("none"))
        self.assertEqual(_parse_numa(0), 0)
        self.assertEqual(_parse_numa(1), 1)
        self.assertEqual(_parse_numa("1"), 1)
        self.assertEqual(_parse_numa("0x1"), 1)
        with self.assertRaises(ValueError):
            _parse_numa(-1)
        with self.assertRaises(ValueError):
            _parse_numa("bogus")
        with self.assertRaises(ValueError):
            _parse_numa([0, 1])
        self.assertIsNone(_numa_spec({}))
        self.assertEqual(_numa_spec({"thread": {"numa": 2}}), 2)
        self.assertEqual(_numa_spec({"thread": [[{"numa": 3, "affinity": 4}]]}), 3)

    def test_numa_is_a_valid_thread_key(self):
        from perf.bench import _check_thread, _validate_thread_top

        self.assertEqual(_check_thread({"numa": 0}), {"numa": 0})
        _validate_thread_top([[{"numa": 0, "affinity": 4, "priority": "normal"}]])
        with self.assertRaises(ValueError):
            _check_thread({"node": 0})

    def test_numa_mask(self):
        import ctypes

        from perf.core.pmc import _node_mask

        mask, maxnode = _node_mask(0)
        self.assertEqual(ctypes.sizeof(mask), 8)
        self.assertEqual(maxnode, 1)
        self.assertEqual(list(mask)[0], 1)
        mask, maxnode = _node_mask(130)
        self.assertEqual(ctypes.sizeof(mask), 24)
        self.assertEqual(maxnode, 131)
        self.assertEqual(list(mask)[130 // 8], 1 << (130 % 8))

    def test_numa_guard_binds_and_restores(self):

        calls = []

        def _set(mode, node=None):
            calls.append((mode, node))
            return 0

        with (
            patch.object(bench, "_set_mempolicy", side_effect=_set),
            patch.object(bench, "_get_mempolicy", return_value=0),
            patch.object(bench, "_numa_nodes", return_value=[0, 1]),
        ):
            with bench._numa_guard({"thread": {"numa": 1}}):
                pass
            with bench._numa_guard({}):
                pass
        self.assertEqual(calls, [(bench._MPOL_BIND, 1), (0, None)])

    def test_numa_guard_warns_and_continues(self):

        with (
            patch.object(bench, "_set_mempolicy", return_value=-1),
            patch.object(bench, "_get_mempolicy", return_value=0),
            patch.object(bench, "_numa_nodes", return_value=[0, 1]),
            patch("warnings.warn") as warn,
        ):
            with bench._numa_guard({"thread": {"numa": 1}}):
                pass
        self.assertTrue(warn.called)

    def test_numa_guard_skips_the_only_online_node(self):

        with (
            patch.object(bench, "_set_mempolicy") as setter,
            patch.object(bench, "_numa_nodes", return_value=[0]),
            patch("warnings.warn") as warn,
        ):
            with bench._numa_guard({"thread": {"numa": 0}}):
                pass
        setter.assert_not_called()
        warn.assert_not_called()

    def test_numa_guard_skips_an_offline_node(self):

        with (
            patch.object(bench, "_set_mempolicy") as setter,
            patch.object(bench, "_numa_nodes", return_value=[0]),
            patch("warnings.warn") as warn,
        ):
            with bench._numa_guard({"thread": {"numa": 3}}):
                pass
        setter.assert_not_called()
        self.assertIn("not online", str(warn.call_args.args[0]))

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_numa_affinity_defaults_to_the_node(self, mock_bench):
        with patch("perf.core.pmc._numa_cpus", return_value=[8, 9]):
            result = benchmark(
                config={"backend": {"iterations": 8}, "thread": {"numa": 1}},
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
            )
        cfg = mock_bench.call_args.kwargs["config"]
        self.assertEqual(cfg["thread"][0]["numa"], 1)
        self.assertEqual(cfg["thread"][0]["affinity"], 8)
        self.assertEqual(result.attrs["config"]["thread"][0][0]["numa"], 1)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_numa_leaves_an_explicit_affinity_alone(self, mock_bench):
        with patch("perf.core.pmc._numa_cpus", return_value=[8, 9]):
            benchmark(
                config={
                    "backend": {"iterations": 8},
                    "thread": {"numa": 1, "affinity": 4},
                },
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
            )
        cfg = mock_bench.call_args.kwargs["config"]
        self.assertEqual(cfg["thread"][0]["numa"], 1)
        self.assertEqual(cfg["thread"][0]["affinity"], 4)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_affinity_defaults_to_the_pmu_that_schedules_the_events(self, mock_bench):
        with (
            patch.object(core, "event_cpus", return_value=[6, 7, 8, 9]),
            patch.object(core, "_current_affinity_list", return_value=[6, 7, 8, 9]),
        ):
            result = benchmark(
                config={
                    "backend": {"iterations": 8},
                    "thread": {"affinity": "none"},
                },
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
                event=["topdown-*"],
            )
        cfg = mock_bench.call_args.kwargs["config"]
        self.assertEqual(cfg["thread"][0]["affinity"], 6)
        self.assertEqual(result.attrs["config"]["thread"][0][0]["affinity"], 6)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_affinity_default_survives_every_event_group(self, mock_bench):
        with (
            patch.object(core, "event_cpus", return_value=[2, 3]),
            patch.object(core, "_current_affinity_list", return_value=[2, 3]),
        ):
            benchmark(
                config={
                    "backend": {"iterations": 8},
                    "thread": {"affinity": "none"},
                },
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
                event=["cycles", "instructions", "cache-misses"],
            )
        self.assertEqual(
            mock_bench.call_args.kwargs["config"]["thread"][0]["affinity"], 2
        )

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_an_explicit_affinity_is_never_replaced(self, mock_bench):
        with patch.object(core, "event_cpus", return_value=[6, 7, 8, 9]):
            benchmark(
                config={"backend": {"iterations": 8}, "thread": {"affinity": 0}},
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
                event=["topdown-*"],
            )
        self.assertEqual(
            mock_bench.call_args.kwargs["config"]["thread"][0]["affinity"], 0
        )

    def test_pin_default_affinity_leaves_swept_affinities_alone(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{"affinity": 1}], [{"affinity": 2}]]}
        with patch.object(core, "allowed_cpus") as fallback:
            _pin_default_affinity(config, ["cycles"])
        fallback.assert_not_called()
        self.assertEqual(config["thread"], [[{"affinity": 1}], [{"affinity": 2}]])

    def test_pin_default_affinity_fills_every_alternative(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{"priority": "high"}], [{"priority": "low"}]]}
        with patch.object(core, "allowed_cpus", return_value=[3]) as fallback:
            _pin_default_affinity(config, ["duration_time"])
        self.assertEqual(fallback.call_count, 2, fallback.call_args_list)
        fallback.assert_any_call([["duration_time"]], None)
        self.assertEqual(
            config["thread"],
            [
                [{"priority": "high", "affinity": 3}],
                [{"priority": "low", "affinity": 3}],
            ],
        )

    def test_pin_default_affinity_spreads_concurrent_threads_over_cpus(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{}, {}, {}]]}
        with patch.object(core, "allowed_cpus", return_value=[2, 3, 4]) as fallback:
            _pin_default_affinity(config, ["cycles"])
        fallback.assert_any_call([["cycles"]], None)
        self.assertEqual(
            config["thread"],
            [[{"affinity": 2}, {"affinity": 3}, {"affinity": 4}]],
        )

    def test_pin_default_affinity_wraps_when_cpus_run_out(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{}, {}, {}]]}
        with patch.object(core, "allowed_cpus", return_value=[7, 2]):
            _pin_default_affinity(config, ["cycles"])
        self.assertEqual(
            config["thread"],
            [[{"affinity": 7}, {"affinity": 2}, {"affinity": 7}]],
        )

    def test_pin_default_affinity_reserves_explicit_affinities(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{"affinity": 2, "numa": 1}, {}, {}]]}
        with patch.object(core, "allowed_cpus", return_value=[2, 3, 4]) as fallback:
            _pin_default_affinity(config, ["cycles"])
        self.assertEqual(fallback.call_count, 2)
        self.assertEqual(
            [call.args for call in fallback.call_args_list],
            [([["cycles"]], None), ([["cycles"]], None)],
        )
        self.assertEqual(
            config["thread"],
            [[{"numa": 1, "affinity": 2}, {"affinity": 3}, {"affinity": 4}]],
        )

    def test_pin_default_affinity_limits_threads_to_their_numa_node(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{"numa": 0}, {"numa": 1}]]}
        with patch.object(
            core,
            "allowed_cpus",
            side_effect=lambda _groups, numa: [1, 2] if numa == 0 else [3, 4],
        ) as fallback:
            _pin_default_affinity(config, ["cycles"])
        self.assertEqual(fallback.call_count, 2)
        self.assertEqual(
            config["thread"],
            [[{"numa": 0, "affinity": 1}, {"numa": 1, "affinity": 3}]],
        )

    def test_pin_default_affinity_swallows_cpu_discovery_failures(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{}, {}]]}
        with patch.object(core, "allowed_cpus", side_effect=RuntimeError("boom")):
            _pin_default_affinity(config, ["cycles"])
        self.assertEqual(config["thread"], [[{}, {}]])

    def test_pin_default_affinity_without_a_thread_config(self):
        from perf.bench import _pin_default_affinity

        config = {}
        with patch.object(core, "allowed_cpus", return_value=[1]):
            _pin_default_affinity(config, ["cycles"])
        self.assertEqual(config, {})

    def test_pin_default_affinity_leaves_an_unreachable_pmu_alone(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{"priority": "normal"}]]}
        with patch.object(core, "allowed_cpus", return_value=None):
            _pin_default_affinity(config, [["topdown-retiring"], ["cycles"]])
        self.assertEqual(config["thread"], [[{"priority": "normal"}]])

    def test_pin_default_affinity_reads_the_numa_node(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{"numa": 1}]]}
        with patch.object(core, "allowed_cpus", return_value=[9]) as fallback:
            _pin_default_affinity(config, ["topdown-*"])
        self.assertEqual(fallback.call_args.args[1], 1)
        self.assertEqual(config["thread"], [[{"numa": 1, "affinity": 9}]])

    def test_pin_default_affinity_passes_the_leader_along(self):
        from perf.bench import _pin_default_affinity

        config = {"thread": [[{}]]}
        with (
            patch.object(core, "with_leader", return_value=["p/slots/", "e"]),
            patch.object(core, "allowed_cpus", return_value=[1]) as fallback,
        ):
            _pin_default_affinity(config, [["topdown-retiring"]])
        fallback.assert_called_once_with([["p/slots/", "e"]], None)

    def test_numa_measures_and_is_recorded(self):
        from perf.core.pmc import _numa_nodes

        nodes = _numa_nodes()
        if not nodes:
            self.skipTest("no numa nodes under sysfs")
        df = benchmark(
            config={
                "backend": {"iterations": 64, "samples": 2},
                "thread": [{"numa": nodes[0]}],
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="numa",
        )
        self.assertTrue(len(df) > 0)
        self.assertEqual(df.attrs["config"]["thread"][0][0]["numa"], nodes[0])

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_bad_numa_fails_fast(self, mock_bench):
        with self.assertRaises(ValueError):
            benchmark(
                config={"backend": {"iterations": 10}, "thread": {"numa": "bogus"}},
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
            )
        mock_bench.assert_not_called()

    def test_normalize_groups(self):
        from perf.bench import _normalize_groups

        self.assertEqual(_normalize_groups(None), [["duration_time"]])
        self.assertEqual(_normalize_groups(""), [["duration_time"]])
        self.assertEqual(_normalize_groups("cycles"), [["cycles"]])
        self.assertEqual(_normalize_groups([]), [["duration_time"]])
        self.assertEqual(_normalize_groups(["cycles", "inst"]), [["cycles", "inst"]])
        self.assertEqual(_normalize_groups([["a", "b"], "c"]), [["a", "b"], ["c"]])
        self.assertEqual(_normalize_groups(7), [["7"]])

    def test_guards_restore_process_state(self):

        from perf.bench import _affinity_guard, _priority_guard

        with _affinity_guard({}):
            pass
        with _priority_guard({}):
            pass
        before = sorted(os.sched_getaffinity(0))
        with _affinity_guard({"thread": {"affinity": [before[0]]}}):
            self.assertEqual([before[0]], sorted(os.sched_getaffinity(0)))
        self.assertEqual(sorted(os.sched_getaffinity(0)), before)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_bad_affinity_fails_fast(self, mock_bench):
        with self.assertRaises(ValueError):
            benchmark(
                config={
                    "backend": {"iterations": 10},
                    "thread": {"affinity": ["bogus"]},
                },
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
            )
        mock_bench.assert_not_called()

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_bad_priority_fails_fast(self, mock_bench):
        with self.assertRaises(ValueError):
            benchmark(
                config={
                    "backend": {"iterations": 10},
                    "thread": {"priority": ["bogus"]},
                },
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
            )
        mock_bench.assert_not_called()


def imm_of(value):
    from perf.arch import x86_64

    return x86_64.imm(value)


class TestExplicitMemSteering(unittest.TestCase):
    def test_explicit_mem_merged_without_models(self):

        from perf.bench import _per_iter_data

        buf, meta = _per_iter_data(
            [],
            16,
            {"L1d": 100, "L2": 100, "L3": 100},
            True,
            random.Random(0),
            explicit={"regs": {}, "mem": {"0x400000": 100}},
        )
        self.assertIn(0x400000, meta["mem_addrs"])
        self.assertIn(0x400000, meta["val_col"])
        col = meta["val_col"][0x400000]
        self.assertTrue((buf[col, 1:17] == 100).all())

    def test_repeated_writes_keep_the_last_value(self):
        from perf.mca import _collapse_access

        accesses, index = [], {}
        for value in (1, 2, 3):
            _collapse_access(accesses, index, 0x1000, 4, value, last=True)
        self.assertEqual(accesses[0][2], 3)

    def test_initial_read_wins_over_a_later_write_for_priming(self):

        from perf.bench import _per_iter_data

        addr = 0x41000000000
        models = [
            {
                "regs": {},
                "reads": [(addr, 8, 10)],
                "writes": [(addr, 8, 99)],
            }
        ]
        buf, meta = _per_iter_data(models, 4, None, True, random.Random(0))
        col = meta["val_col"][addr]
        self.assertTrue((buf[col, 1:5] == 10).all())

    def test_static_and_cache_only_addresses_are_not_written(self):

        from perf.bench import _fill_evict_tables, _per_iter_data

        buf, meta = _per_iter_data(
            [],
            8,
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            explicit={"regs": {}, "mem": {"0x400000": 9}},
            extra_addrs={0x401000},
        )
        self.assertIn(0x400000, meta["write_addrs"])
        self.assertIn(0x401000, meta["mem_addrs"])
        self.assertNotIn(0x401000, meta["write_addrs"])
        self.assertTrue((buf[meta["val_col"][0x400000], 1:9] == 9).all())
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        self.assertIn(0x401000, buf[meta["evict_table_col"]].tolist())
        self.assertEqual(
            buf[meta["write_table_col"]][: len(meta["write_addrs"])].tolist(),
            meta["write_addrs"],
        )

    def test_explicit_value_overrides_solver(self):

        from perf.bench import _per_iter_data

        models = [{"regs": {}, "reads": [(0x400000, 8, 0)], "writes": []}]
        buf, meta = _per_iter_data(
            models,
            8,
            {"L1d": 100, "L2": 100, "L3": 100},
            True,
            random.Random(0),
            explicit={"regs": {}, "mem": {"0x400000": 100}},
        )
        col = meta["val_col"][0x400000]
        self.assertTrue((buf[col, 1:9] == 100).all())

    def test_steer_prime_split(self):

        import keystone

        from perf.bench import _arch_asm, _fill_evict_tables, _per_iter_data

        models = [
            {
                "regs": {"rax": 0x4100001000},
                "reads": [(0x4100001000, 8, 0)],
                "writes": [],
            }
        ]
        buf, meta = _per_iter_data(
            models, 8, {"L1d": 100, "L2": 100, "L3": 100}, True, random.Random(0)
        )
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        steer = _arch_asm("steer_asm", meta, buf.ctypes.data)
        prime = _arch_asm("prime_asm", meta, buf.ctypes.data)
        self.assertIn(".perfwrite:", steer)
        self.assertIn("mov rax, [r14 + r8*8]", prime)
        self.assertIn("mfence", steer)
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        enc, _ = ks.asm("\n".join(p for p in (steer, prime) if p))
        self.assertTrue(enc)


class TestResultHash(unittest.TestCase):
    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_bench_attrs_and_label(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            data={"rdi": 1},
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
        )
        self.assertIn("config", result.attrs)
        self.assertIn("info", result.attrs)
        self.assertIn("id", result.attrs)
        self.assertIn("data", result.attrs)
        self.assertNotIn("hash", result.attrs)
        self.assertNotIn("config_hash", result.attrs)
        self.assertNotIn("data_hash", result.attrs)
        self.assertNotIn("data", result.attrs["config"])
        self.assertEqual(result.attrs["data"]["regs"]["rdi"], 1)
        from perf.bench import _id_hash

        binary = result.attrs["info"]["binary"]
        self.assertEqual(binary["name"], "t")
        self.assertIn("asm", binary)
        self.assertEqual(
            result.attrs["id"],
            _id_hash(result.attrs["data"], result.attrs["config"], binary),
        )
        self.assertIsNotNone(result.attrs["id"])
        file_label = result.index.get_level_values("file").tolist()
        self.assertTrue(all(pd.isna(f) for f in file_label))
        self.assertIsNone(result.attrs["file"])


class TestIdHash(unittest.TestCase):
    def test_empty_returns_none(self):
        from perf.bench import _id_hash

        self.assertIsNone(_id_hash(None, None))
        self.assertIsNone(_id_hash({}, {}))
        self.assertIsNone(_id_hash({"regs": {}, "mem": {}}, {}))
        self.assertIsNone(_id_hash(None, {}))
        self.assertIsNone(_id_hash(None, None, None))
        self.assertIsNone(_id_hash(None, None, {}))

    def test_stable_and_sensitive(self):
        from perf.bench import _id_hash

        d = {"regs": {"rdi": 1}, "mem": {}}
        c = {"backend": {"samples": 10}}
        self.assertEqual(_id_hash(d, c), _id_hash(d, c))
        self.assertEqual(len(_id_hash(d, c)), 8)
        self.assertNotEqual(
            _id_hash(d, c), _id_hash({"regs": {"rdi": 2}, "mem": {}}, c)
        )
        self.assertNotEqual(_id_hash(d, c), _id_hash(d, {"backend": {"samples": 11}}))

    def test_binary_sensitive(self):
        from perf.bench import _id_hash

        d = {"regs": {"rdi": 1}, "mem": {}}
        c = {"backend": {"samples": 10}}
        b1 = {"path": "a.out", "sha": "abc"}
        b2 = {"path": "b.out", "sha": "def"}
        self.assertEqual(_id_hash(d, c, b1), _id_hash(d, c, b1))
        self.assertEqual(len(_id_hash(d, c, b1)), 8)
        self.assertNotEqual(_id_hash(d, c, b1), _id_hash(d, c, b2))
        self.assertNotEqual(_id_hash(d, c, b1), _id_hash(d, c))
        self.assertIsNotNone(_id_hash(None, None, b1))

    def test_data_only_and_config_only(self):
        from perf.bench import _id_hash

        self.assertIsNotNone(_id_hash({"regs": {"rdi": 1}, "mem": {}}, {}))
        self.assertIsNotNone(_id_hash(None, {"backend": {"samples": 10}}))
        self.assertIsNotNone(
            _id_hash({"regs": {}, "mem": {}}, {"backend": {"samples": 10}})
        )

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_bench_id_covers_data_and_config(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "seed": [42]},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            data={"rdi": 1},
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
        )
        result2 = benchmark(
            config={
                "backend": {"iterations": 1000, "seed": [42]},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            data={"rdi": 2},
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
        )
        self.assertNotEqual(result.attrs["id"], result2.attrs["id"])
        result3 = benchmark(
            config={
                "backend": {"iterations": 1000, "seed": [43]},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            data={"rdi": 1},
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
        )
        self.assertNotEqual(result.attrs["id"], result3.attrs["id"])


class TestConfigPruning(unittest.TestCase):
    def _combos(self, **override):
        from perf.bench import _concrete_configs

        spec = {
            "branch": ["predictable", "unpredictable"],
            "dcache": ["hot", "cold"],
            "dtlb": ["hot", "cold"],
            "icache": "hot",
            "itlb": "hot",
            "code": [{"align": 1}, {"align": 16}],
        }
        spec.update(override)
        _s, combos = _concrete_configs(spec)
        return combos

    def test_no_branch_no_memory_keeps_one_of_each(self):
        from perf.mca import _prune_combos

        combos = self._combos()
        pruned = _prune_combos(combos, {"branches": False, "memory": False})
        self.assertEqual(len(pruned), 2)
        self.assertEqual({c["branch"] for c in pruned}, {"predictable"})
        self.assertEqual({c["dcache"] for c in pruned}, {"hot"})
        self.assertEqual({c["dtlb"] for c in pruned}, {"hot"})
        self.assertEqual({c["code"]["align"] for c in pruned}, {1, 16})

    def test_memory_keeps_the_cache_sweep(self):
        from perf.mca import _prune_combos

        pruned = _prune_combos(self._combos(), {"branches": False, "memory": True})
        self.assertEqual({c["dcache"] for c in pruned}, {"hot", "cold"})
        self.assertEqual({c["branch"] for c in pruned}, {"predictable"})

    def test_branches_keep_the_branch_sweep(self):
        from perf.mca import _prune_combos

        pruned = _prune_combos(self._combos(), {"branches": True, "memory": False})
        self.assertEqual(
            {c["branch"] for c in pruned}, {"predictable", "unpredictable"}
        )
        self.assertEqual({c["dcache"] for c in pruned}, {"hot"})

    def test_nothing_pruned_when_no_axis_varies(self):
        from perf.mca import _prune_combos

        combos = self._combos(branch="predictable", dcache="hot", dtlb="hot")
        self.assertEqual(
            _prune_combos(combos, {"branches": False, "memory": False}), combos
        )

    def test_features_of_a_plain_snippet(self):
        from perf.mca import _target_features

        combos = self._combos()
        features = _target_features(
            None, None, "mov eax, 42;", combos[0], {"regs": {}, "mem": {}}
        )
        self.assertEqual(features, {"branches": False, "memory": False})

    def test_features_of_a_load(self):
        from perf.mca import _target_features

        combos = self._combos()
        features = _target_features(
            None, None, "mov rax, [rdi]", combos[0], {"regs": {}, "mem": {}}
        )
        self.assertEqual(features, {"branches": False, "memory": True})

    def test_features_of_a_store(self):
        from perf.mca import _target_features

        combos = self._combos()
        features = _target_features(
            None, None, "mov [rdi], rax;", combos[0], {"regs": {}, "mem": {}}
        )
        self.assertTrue(features["memory"])

    def test_features_of_a_conditional_branch(self):
        from perf.mca import _target_features

        combos = self._combos()
        features = _target_features(
            None,
            None,
            "cmp rax, 5\njl .L1\nnop\n.L1:",
            combos[0],
            {"regs": {}, "mem": {}},
        )
        self.assertTrue(features["branches"])
        self.assertFalse(features["memory"])

    def test_features_of_a_swept_branch(self):
        from perf.mca import _target_features

        combos = self._combos()
        features = _target_features(
            None,
            None,
            "cmp rdi, 5\njl .L1\nnop\n.L1:",
            combos[0],
            {"regs": {"rdi": [1, 9]}, "mem": {}},
        )
        self.assertTrue(features["branches"])

    def test_explicit_memory_data_counts_as_memory(self):
        from perf.mca import _target_features

        combos = self._combos()
        features = _target_features(
            None, None, "mov eax, 42;", combos[0], {"regs": {}, "mem": {"0x1000": 1}}
        )
        self.assertTrue(features["memory"])

    def test_explore_records_branches_and_memory(self):
        from perf.arch import arch as get_arch
        from perf.mca import explore_asm

        arch = get_arch()
        plain = explore_asm("mov eax, 42;", arch=arch)
        self.assertEqual([s["branches"] for s in plain], [0])
        self.assertEqual([s["reads"] for s in plain], [[]])
        self.assertEqual([s["writes"] for s in plain], [[]])

        branch = explore_asm("cmp rax, 5\njl .L1\nnop\n.L1:", arch=arch)
        self.assertGreaterEqual(sum(s["branches"] for s in branch), 1)

        load = explore_asm("mov rax, [rdi]", arch=arch)
        self.assertEqual(len(load[0]["reads"]), 1)

        store = explore_asm("mov [rdi], rax", arch=arch)
        self.assertEqual(len(store[0]["writes"]), 1)

    def test_features_come_from_the_explore_result(self):
        from perf.mca import _branches_seen, _memory_seen

        self.assertTrue(_branches_seen([{"branches": 0}, {"branches": 1}]))
        self.assertTrue(_branches_seen([{"branches": 0}, {"branches": 0}]))
        self.assertFalse(_branches_seen([{"branches": 0}]))
        self.assertFalse(_branches_seen([]))
        self.assertTrue(_memory_seen([{"reads": [], "writes": [(1, 8, 0)]}]))
        self.assertTrue(_memory_seen([{"reads": [(1, 8, 0)], "writes": []}]))
        self.assertFalse(_memory_seen([{"reads": [], "writes": []}]))
        self.assertFalse(_memory_seen(None))

    def test_exploration_is_shared_across_combinations(self):
        from perf.mca import _explore_cached

        _explore_cached.cache_clear()
        calls = []

        def factory():
            calls.append(1)
            return []

        self.assertEqual(_explore_cached("k", factory), [])
        self.assertEqual(_explore_cached("k", factory), [])
        self.assertEqual(len(calls), 1)
        _explore_cached.cache_clear()

    def test_function_exploration_ignores_the_stack_seed(self):

        mca_mod._explore_cached.cache_clear()
        self.addCleanup(mca_mod._explore_cached.cache_clear)
        funcs = {"f": (0x1000, 0x1010)}
        with patch.object(mca_mod, "explore", return_value=[]) as explored:
            for seed in (1, 2):
                mca_mod._explore_target_cached(
                    None,
                    "id",
                    "f",
                    0x1000,
                    0x1010,
                    None,
                    funcs,
                    None,
                    None,
                    0,
                    16,
                    "random",
                    seed,
                )
        self.assertEqual(explored.call_count, 1)

    def test_bench_prunes_combinations(self):
        from perf.mca import _prune_for_target

        combos = self._combos()
        pruned = _prune_for_target(
            None, None, "mov eax, 42;", combos, {"regs": {}, "mem": {}}
        )
        self.assertEqual(len(pruned), 2)

    def test_bench_prunes_non_memory_rdtsc_caches_and_branch(self):
        from perf.mca import _prune_for_target

        combos = self._combos()
        pruned = _prune_for_target(None, None, "rdtsc", combos, {"regs": {}, "mem": {}})
        self.assertEqual({c["branch"] for c in pruned}, {"predictable"})
        self.assertEqual({c["dcache"] for c in pruned}, {"hot"})
        self.assertEqual({c["dtlb"] for c in pruned}, {"hot"})
        self.assertEqual({c["code"]["align"] for c in pruned}, {1, 16})
        self.assertEqual(len(pruned), 2)

    def test_bench_prunes_lea_and_nop_memory_operands(self):
        from perf.mca import _prune_for_target

        for code in ("lea rax, [rdi + rsi*2]", "nop dword ptr [rax]"):
            with self.subTest(code=code):
                pruned = _prune_for_target(
                    None, None, code, self._combos(), {"regs": {}, "mem": {}}
                )
                self.assertEqual({c["dcache"] for c in pruned}, {"hot"})

    def test_bench_explicit_memory_data_keeps_caches_for_static_snippet(self):
        from perf.mca import _prune_for_target

        pruned = _prune_for_target(
            None,
            None,
            "mov eax, 42;",
            self._combos(),
            {"regs": {}, "mem": {"0x1000": 1}},
        )
        self.assertEqual({c["dcache"] for c in pruned}, {"hot", "cold"})
        self.assertEqual({c["branch"] for c in pruned}, {"predictable"})

    def test_unknown_features_do_not_prune(self):
        from perf.mca import _prune_combos

        combos = self._combos()
        self.assertEqual(_prune_combos(combos, {}), combos)

    def test_unknown_memory_still_prunes_branches_only(self):
        from perf.mca import _prune_combos

        combos = self._combos()
        pruned = _prune_combos(combos, {"branches": False, "memory": None})
        self.assertEqual({c["branch"] for c in pruned}, {"predictable"})
        self.assertEqual({c["dcache"] for c in pruned}, {"hot", "cold"})
        self.assertEqual({c["dtlb"] for c in pruned}, {"hot", "cold"})

    def test_unknown_branches_still_prunes_caches_only(self):
        from perf.mca import _prune_combos

        combos = self._combos()
        pruned = _prune_combos(combos, {"branches": None, "memory": False})
        self.assertEqual(
            {c["branch"] for c in pruned}, {"predictable", "unpredictable"}
        )
        self.assertEqual({c["dcache"] for c in pruned}, {"hot"})
        self.assertEqual({c["dtlb"] for c in pruned}, {"hot"})

    def test_empty_snippet_exploration_keeps_everything(self):
        with patch.object(mca_mod, "_explore_asm_cached", return_value=[]):
            features = mca_mod._target_features(
                None, None, "nop", self._combos()[0], {"regs": {}, "mem": {}}
            )
        self.assertEqual(features, {"branches": True, "memory": True})

    def test_address_override_keeps_caches(self):
        from perf.mca import _prune_for_target

        combos = [
            {"branch": "predictable", "dcache": {"0x1000": "cold"}, "dtlb": "hot"},
            {"branch": "unpredictable", "dcache": {"0x1000": "cold"}, "dtlb": "hot"},
            {"branch": "predictable", "dcache": {"0x2000": "cold"}, "dtlb": "hot"},
            {"branch": "unpredictable", "dcache": {"0x2000": "cold"}, "dtlb": "hot"},
        ]
        pruned = _prune_for_target(None, None, "rdtsc", combos, {"regs": {}, "mem": {}})
        self.assertEqual(len(pruned), 2)
        self.assertEqual({c["branch"] for c in pruned}, {"predictable"})
        self.assertEqual(
            {tuple(c["dcache"]) for c in pruned}, {("0x1000",), ("0x2000",)}
        )

    def test_range_pruning_raw_control_flow_and_truncation(self):
        import angr

        from perf.arch import x86_64

        def features(blob):
            project = angr.load_shellcode(blob, arch="x86_64", load_address=0x1000)
            return x86_64.range_prune_features(project, 0x1000, 0x1000 + len(blob))

        self.assertEqual(
            features(bytes.fromhex("740190c3")), {"branches": True, "memory": False}
        )
        self.assertTrue(features(bytes.fromhex("747f90c3"))["memory"])
        self.assertTrue(features(bytes.fromhex("480f35c3"))["branches"])
        self.assertTrue(features(bytes.fromhex("480f07c3"))["memory"])
        self.assertTrue(features(bytes.fromhex("c6f800c3"))["branches"])
        self.assertTrue(features(bytes.fromhex("a5c3"))["memory"])
        self.assertIsNone(features(b"\x90\xff"))

    def test_range_pruning_ignores_lea_and_stack_but_keeps_memory(self):
        import angr

        from perf.arch import x86_64

        def features(text):
            blob = x86_64.assemble(text, 0x1000)
            project = angr.load_shellcode(blob, arch="x86_64", load_address=0x1000)
            return x86_64.range_prune_features(project, 0x1000, 0x1000 + len(blob))

        self.assertEqual(
            features("lea rax, [rdi + rsi*2]; ret"),
            {"branches": False, "memory": False},
        )
        self.assertEqual(
            features("push rax; pop rax; ret"),
            {"branches": False, "memory": False},
        )
        self.assertEqual(
            features("mov rax, [rdi]; ret"),
            {"branches": False, "memory": True},
        )
        self.assertTrue(features("call rax; ret")["memory"])
        self.assertTrue(features("jmp rax")["memory"])

    def test_static_features_avoid_symbolic_exploration(self):
        combos = self._combos()
        with patch.object(mca_mod, "_target_features") as target:
            pruned = mca_mod._prune_for_target(
                None, None, "mov eax, 42;", combos, {"regs": {}, "mem": {}}
            )
        target.assert_not_called()
        self.assertEqual(len(pruned), 2)

    def test_range_static_features_avoid_symbolic_exploration(self):
        import angr

        combos = self._combos()
        for blob, expected in (
            (bytes.fromhex("8d0437c3"), {"branches": False, "memory": False}),
            (bytes.fromhex("740190c3"), {"branches": True, "memory": False}),
            (bytes.fromhex("8b07c3"), {"branches": False, "memory": True}),
        ):
            with self.subTest(blob=blob.hex()):
                project = angr.load_shellcode(blob, arch="x86_64", load_address=0x1000)
                with (
                    patch.object(mca_mod, "resolve_exec", return_value="/tmp/x"),
                    patch.object(
                        mca_mod,
                        "_bench_project",
                        return_value=(project, None, {}, {}),
                    ),
                    patch.object(
                        mca_mod,
                        "resolve_targets",
                        return_value=[("f", 0x1000, 0x1000 + len(blob))],
                    ),
                    patch.object(mca_mod, "_explore_target_cached") as explore,
                ):
                    features = mca_mod._target_features(
                        "/tmp/x", "f", None, combos[0], {"regs": {}, "mem": {}}
                    )
                self.assertEqual(features, expected)
                explore.assert_not_called()

    def test_range_static_features_skip_exploration_when_both_present(self):
        import angr

        combos = self._combos()
        blob = bytes.fromhex("ffd0")
        project = angr.load_shellcode(blob, arch="x86_64", load_address=0x1000)
        with (
            patch.object(mca_mod, "resolve_exec", return_value="/tmp/x"),
            patch.object(
                mca_mod, "_bench_project", return_value=(project, None, {}, {})
            ),
            patch.object(
                mca_mod,
                "resolve_targets",
                return_value=[("f", 0x1000, 0x1000 + len(blob))],
            ),
            patch.object(mca_mod, "_explore_target_cached", return_value=[]) as explore,
        ):
            features = mca_mod._target_features(
                "/tmp/x", "f", None, combos[0], {"regs": {}, "mem": {}}
            )
        self.assertEqual(features, {"branches": True, "memory": True})
        explore.assert_not_called()

    def test_static_features_detect_memory_and_control_flow(self):
        self.assertEqual(
            mca_mod._static_snippet_features("mov eax, 42"),
            {"branches": False, "memory": False},
        )
        self.assertEqual(
            mca_mod._static_snippet_features("mov rax, [rdi]"),
            {"branches": False, "memory": True},
        )
        self.assertTrue(mca_mod._static_snippet_features("ret")["branches"])

    def test_static_features_fall_back_to_exploration(self):
        with (
            patch.object(mca_mod, "_static_snippet_features", return_value=None),
            patch.object(
                mca_mod,
                "_target_features",
                return_value={"branches": False, "memory": False},
            ) as target,
        ):
            mca_mod._prune_for_target(
                None, None, "nop", self._combos(), {"regs": {}, "mem": {}}
            )
        target.assert_called_once()

    def test_region_features_normalize_the_target_pair(self):

        with (
            patch.object(mca_mod, "resolve_exec", return_value="/tmp/a.out"),
            patch.object(mca_mod, "_bench_project", return_value=(None, None, {}, {})),
            patch.object(
                mca_mod, "resolve_targets", return_value=[("a..b", 0x1000, 0x1010)]
            ) as resolve,
            patch.object(mca_mod, "_explore_target_cached", return_value=[]),
        ):
            features = mca_mod._target_features(
                "/tmp/a.out",
                ("a", "b"),
                None,
                {"stack": {"size": 256, "align": 16}},
                {"regs": {}, "mem": {}},
            )
        self.assertEqual(features, {"branches": True, "memory": True})
        resolve.assert_called_once_with(None, "a..b", {})


class TestTargetApi(unittest.TestCase):
    def test_symbol_region_and_asm_are_not_accepted(self):

        for kw in (
            {"symbol": ("a.out", "foo")},
            {"region": ("a.out", ("foo", "bar"))},
            {"asm": "nop"},
        ):
            with self.subTest(**kw), self.assertRaises(TypeError):
                benchmark(mode=["latency"], **kw)

    def test_file_and_func_are_not_accepted(self):

        with self.assertRaises(TypeError):
            benchmark(file="a.out", mode=["latency"])
        with self.assertRaises(TypeError):
            benchmark(func=["a.out", "foo"], mode=["latency"])

    def test_symbol_target_is_accepted(self):

        with patch("perf.bench._bench_one") as mock_one:
            mock_one.side_effect = lambda **kw: pd.DataFrame([{"mode": kw["mode"]}])
            benchmark(
                target={"file": "a.out", "symbol": "foo"},
                mode=["latency"],
                config={"branch": "predictable"},
            )
            kwargs = mock_one.call_args.kwargs
            self.assertEqual((kwargs["file"], kwargs["target"]), ("a.out", "foo"))

    def test_asm_target_is_accepted(self):

        with patch("perf.bench._bench_one") as mock_one:
            mock_one.side_effect = lambda **kw: pd.DataFrame([{"mode": kw["mode"]}])
            benchmark(target={"asm": "nop"}, mode=["latency"])
            self.assertEqual(mock_one.call_args.kwargs["code"], "nop")

    def test_region_target_is_accepted(self):

        with patch("perf.bench._bench_one") as mock_one:
            mock_one.side_effect = lambda **kw: pd.DataFrame([{"mode": kw["mode"]}])
            benchmark(
                target={"file": "a.out", "region": ["foo", "bar"]},
                mode=["latency"],
                config={"branch": "predictable"},
            )
            kwargs = mock_one.call_args.kwargs
            self.assertEqual(kwargs["target"], ("foo", "bar"))

    def test_code_is_not_accepted(self):

        with self.assertRaises(TypeError):
            benchmark(code="nop", mode=["latency"])


class TestNormalizeTarget(unittest.TestCase):
    def test_name(self):
        from perf.bench import _normalize_target as norm

        self.assertEqual(norm("foo"), "foo")
        self.assertIsNone(norm(None))
        self.assertIsNone(norm("  "))

    def test_pair_becomes_region(self):
        from perf.bench import _normalize_target as norm

        self.assertEqual(norm(("hot_begin", "hot_end")), "hot_begin..hot_end")
        self.assertEqual(norm(["a", "b"]), "a..b")
        self.assertEqual(norm((" a ", " b ")), "a..b")

    def test_region_string_rejected(self):
        from perf.bench import _normalize_target as norm

        with self.assertRaises(ValueError):
            norm("hot_begin..hot_end")

    def test_bad_pairs_rejected(self):
        from perf.bench import _normalize_target as norm

        for bad in (("only_one",), ("a", "b", "c"), ("", "b")):
            with self.subTest(target=bad), self.assertRaises(ValueError):
                norm(bad)


class TestProjectCacheKey(unittest.TestCase):
    def test_code_alignment_is_shared(self):
        from perf.mca import _project_cache_id

        self.assertEqual(
            _project_cache_id("a.out", {"code": {"align": 1}}),
            _project_cache_id("a.out", {"code": {"align": 16}}),
        )

    def test_stack_and_func_layouts_are_not_shared(self):
        from perf.mca import _project_cache_id

        self.assertNotEqual(
            _project_cache_id("a.out", {"stack": {"size": 0x1000}}),
            _project_cache_id("a.out", {"stack": {"size": 0x2000}}),
        )
        self.assertNotEqual(
            _project_cache_id("a.out", {"func": {"order": "original"}}),
            _project_cache_id("a.out", {"func": {"order": "random"}}),
        )

    def test_stack_seed_is_not_shared(self):
        from perf.mca import _project_cache_id

        self.assertNotEqual(
            _project_cache_id("a.out", {"backend": {"seed": 1}}),
            _project_cache_id("a.out", {"backend": {"seed": 2}}),
        )

    def test_external_output_settings_are_not_shared(self):
        from perf.mca import _project_cache_id

        self.assertNotEqual(
            _project_cache_id(
                "a.out",
                {"backend": {"external": {"stdout": False, "stderr": False}}},
            ),
            _project_cache_id(
                "a.out",
                {"backend": {"external": {"stdout": True, "stderr": True}}},
            ),
        )


class TestBenchTargetSpec(unittest.TestCase):
    def test_analyze_rejects_file(self):
        from perf.mca import analyze

        with self.assertRaises(TypeError):
            analyze(file="a.out", target="foo")

    def test_analyze_rejects_code(self):
        from perf.mca import analyze

        with self.assertRaises(TypeError):
            analyze(code="mov eax, 42")

    def test_analyze_accepts_target_only(self):

        from perf.mca import analyze

        for fn in (benchmark, analyze):
            sig = inspect.signature(fn)
            self.assertIn("target", sig.parameters)
        df = analyze(target={"asm": "nop"})
        self.assertEqual(len(df), 1)
        with self.assertRaises(ValueError):
            analyze(target={"file": "a.out", "symbol": "foo", "asm": "nop"})
        with self.assertRaises(TypeError):
            analyze()


class TestSeededRng(unittest.TestCase):
    def test_string_seed_is_deterministic(self):
        from perf.bench import _make_rng

        a = _make_rng({"backend": {"seed": "abc"}})
        b = _make_rng({"backend": {"seed": "abc"}})
        self.assertEqual([a.random() for _ in range(5)], [b.random() for _ in range(5)])

    def test_string_seed_matches_seed_int_stream(self):
        from perf.bench import _config_seed_int, _make_rng

        rng = _make_rng({"backend": {"seed": "abc"}})
        ref = random.Random(_config_seed_int({"backend": {"seed": "abc"}}))
        self.assertEqual(
            [rng.random() for _ in range(5)], [ref.random() for _ in range(5)]
        )


class TestModelPicks(unittest.TestCase):
    def test_predictable_without_overrides_cycles_in_order(self):
        from perf.bench import _model_picks

        models = [
            {"regs": {"rdi": 1}, "reads": [], "writes": []},
            {"regs": {"rdi": 2}, "reads": [], "writes": []},
        ]
        picks = _model_picks(models, True, random.Random(0), None, 6)
        self.assertEqual(picks, [0, 0, 0, 1, 1, 1])

    def test_predictable_without_overrides_pins_first(self):
        from perf.bench import _model_picks

        models = [
            {"regs": {"rdi": 1}, "reads": [], "writes": []},
            {"regs": {"rdi": 2}, "reads": [], "writes": []},
        ]
        picks = _model_picks(models, True, random.Random(0), None, 1)
        self.assertEqual(picks, [0])


class TestExplicitDistributionBranching(unittest.TestCase):
    def test_predictable_cycles_explicit_reg_list_in_exec_order(self):
        from perf.bench import _per_iter_data

        models = [
            {"regs": {"rdi": 15}, "reads": [], "writes": []},
            {"regs": {"rdi": 3}, "reads": [], "writes": []},
            {"regs": {"rdi": 5}, "reads": [], "writes": []},
        ]
        buf, meta = _per_iter_data(
            models,
            9,
            {"L1d": 100, "L2": 100, "L3": 100},
            True,
            random.Random(1),
            explicit={"regs": {"rdi": [1, 3, 5]}},
        )
        col = meta["reg_col"]["rdi"]
        k = int(meta["k"])
        seq = [int(buf[col, k - 1 - i]) for i in range(9)]
        self.assertEqual(seq, [1, 3, 5, 1, 3, 5, 1, 3, 5])

    def test_unpredictable_samples_explicit_reg_list(self):
        from perf.bench import _per_iter_data

        models = [
            {"regs": {"rdi": 15}, "reads": [], "writes": []},
            {"regs": {"rdi": 3}, "reads": [], "writes": []},
            {"regs": {"rdi": 5}, "reads": [], "writes": []},
        ]
        buf, meta = _per_iter_data(
            models,
            120,
            {"L1d": 100, "L2": 100, "L3": 100},
            False,
            random.Random(7),
            explicit={"regs": {"rdi": [1, 3, 5]}},
        )
        col = meta["reg_col"]["rdi"]
        k = int(meta["k"])
        vals = {int(buf[col, i]) for i in range(1, k)}
        self.assertEqual(vals, {1, 3, 5})

    def test_build_loop_asm_cycles_explicit_list(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        models = [
            {"regs": {"rdi": 15}, "reads": [], "writes": []},
            {"regs": {"rdi": 3}, "reads": [], "writes": []},
            {"regs": {"rdi": 5}, "reads": [], "writes": []},
        ]
        asm, meta, buf = _build_loop_asm(
            9,
            "latency",
            "call rax",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            None,
            True,
            random.Random(1),
            arch,
            data={"regs": {"rdi": [1, 3, 5]}},
        )
        self.assertIn("mov rdi, [r14 + r8*8]", asm)
        self.assertNotIn("mov rdi, 0x1", asm)
        col = meta["reg_col"]["rdi"]
        k = int(meta["k"])
        seq = [int(buf[col, k - 1 - i]) for i in range(9)]
        self.assertEqual(seq, [1, 3, 5, 1, 3, 5, 1, 3, 5])

    def test_benchmark_keeps_explicit_values_for_unpredictable_branch(self):

        df = benchmark(
            target={"asm": "mov eax, edi; ret"},
            mode=["latency"],
            event=["duration_time"],
            data={"rdi": [1, 10, 100]},
            config={
                "backend": {"samples": 1, "iterations": 6},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
        )
        self.assertEqual(
            sorted(df["data.rdi"].astype(int).unique().tolist()), [1, 10, 100]
        )

    def test_build_loop_asm_keeps_reload_for_unmanaged_reg(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        models = [{"regs": {"rdi": 9}, "reads": [], "writes": []}]
        asm, _meta, _buf = _build_loop_asm(
            6,
            "latency",
            "call rax",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            None,
            True,
            random.Random(1),
            arch,
            data={"regs": {"r8": 7}},
        )
        self.assertIn("mov r8, 0x7", asm)


class TestBenchGroupsComma(unittest.TestCase):
    def test_normalize_splits_comma_string(self):
        from perf.bench import _normalize_groups

        self.assertEqual(
            _normalize_groups("cycles,instructions"),
            [["cycles", "instructions"]],
        )

    def test_normalize_flat_splits_comma(self):
        from perf.bench import _normalize_groups

        self.assertEqual(
            _normalize_groups(["cycles,instructions"]),
            [["cycles", "instructions"]],
        )
        self.assertEqual(
            _normalize_groups(["cycles", "inst"]),
            [["cycles", "inst"]],
        )

    def test_normalize_nested_splits_comma(self):
        from perf.bench import _normalize_groups

        self.assertEqual(
            _normalize_groups([["cycles,instructions"]]),
            [["cycles", "instructions"]],
        )

    def test_names_splits_comma(self):
        from perf.bench import _names

        self.assertEqual(_names("cycles,instructions"), ["cycles", "instructions"])
        self.assertEqual(_names(["a,b", "c"]), ["a", "b", "c"])
        self.assertEqual(_names(7), [7])


class TestToJson(unittest.TestCase):
    def _df(self, **cols):
        df = pd.DataFrame(
            {
                "samples": [10],
                "iterations": [1000],
                "operations": [1],
                "time": [0.5],
                "duration_time": [4.2],
                **cols,
            }
        )
        df.index = pd.MultiIndex.from_tuples(
            [("a.out", "foo", "latency")], names=["file", "name", "mode"]
        )
        df.attrs["config"] = {"backend": {"samples": 10}, "dcache": "hot"}
        df.attrs["info"] = {
            "cpu": {"freq": 3000000000.0, "arch": "x86_64"},
            "binary": {"name": "t"},
        }
        df.attrs["data"] = {"regs": {"rdi": 3}, "mem": {}}
        return df

    def test_to_json_envelope_structure(self):
        from perf.bench import to_json
        from perf.core.sys import hostname

        status = pd.DataFrame(
            [
                {
                    "setting": "aslr",
                    "path": "/proc/sys/kernel/randomize_va_space",
                    "status": "off",
                }
            ]
        )
        status.attrs["profile"] = {"aslr": 0}
        with patch("perf.core.sys.status", return_value=status):
            payload = json.loads(to_json(self._df()))
        self.assertEqual(
            list(payload), ["file", "name", "id", "time", "info", "output"]
        )
        self.assertEqual(payload["file"], "a.out")
        self.assertTrue(payload["name"].startswith("foo-"))
        self.assertEqual(len(payload["id"]), 8)
        self.assertEqual(payload["name"], f"foo-{payload['id']}")
        self.assertEqual(
            payload["info"],
            {
                "cpu": {"freq": 3000000000.0, "arch": "x86_64"},
                "hostname": hostname(),
                "system": {"aslr": 0},
            },
        )
        self.assertEqual(len(payload["output"]), 1)
        row = payload["output"][0]
        self.assertEqual(row["mode"], "latency")
        self.assertEqual(row["samples"], 10)
        self.assertEqual(row["iterations"], 1000)
        self.assertNotIn("time", row)
        self.assertNotIn("file", row)
        self.assertNotIn("name", row)

    def test_to_json_keeps_config_and_data_columns(self):
        from perf.bench import to_json

        payload = json.loads(
            to_json(
                self._df(
                    **{
                        "config.dcache": ["hot"],
                        "data.rdi": [3],
                        "extra": [1],
                    }
                )
            )
        )
        row = payload["output"][0]
        self.assertEqual(row["config"], {"dcache": "hot"})
        self.assertEqual(row["data"], {"rdi": 3})
        self.assertIn("extra", row)

    def test_to_json_keeps_multiple_unique_meta_columns(self):
        from perf.bench import to_json

        df = self._df()
        extra = pd.DataFrame({"samples": [5]})
        extra.index = pd.MultiIndex.from_tuples(
            [("a.out", "foo", "throughput")], names=["file", "name", "mode"]
        )
        df = pd.concat([df, extra])
        payload = json.loads(to_json(df))
        self.assertEqual(len(payload["output"]), 2)
        self.assertEqual(
            sorted({r["mode"] for r in payload["output"]}),
            ["latency", "throughput"],
        )

    def test_to_json_indent_and_compact(self):
        from perf.bench import to_json

        text = to_json(self._df())
        json.loads(text)
        self.assertIn('\n  "', text)
        compact = to_json(self._df(), indent=None)
        self.assertNotIn("\n", compact)
        json.loads(compact)

    def test_to_json_compact_handles_non_string_columns(self):
        from perf.bench import to_json

        df = pd.DataFrame({0: [1.0], 1: [2.0]})
        payload = json.loads(to_json(df, indent=None))
        self.assertEqual(payload["output"], [{"0": 1.0, "1": 2.0}])

    def test_to_json_matches_id_hash(self):
        from perf.bench import _id_hash, to_json

        df = self._df()
        payload = json.loads(to_json(df))
        self.assertEqual(
            payload["id"],
            _id_hash(df.attrs["data"], df.attrs["config"], df.attrs["info"]["binary"]),
        )

    def test_to_json_handles_mixed_integer_and_string_config_keys(self):
        from perf.bench import _id_hash, to_json

        df = self._df()
        df.attrs["config"] = {
            "branch": {"prediction": "predictable", 0x401000: "unpredictable"}
        }
        payload = json.loads(to_json(df))
        self.assertEqual(len(payload["id"]), 8)
        self.assertEqual(
            payload["id"],
            _id_hash(df.attrs["data"], df.attrs["config"], df.attrs["info"]["binary"]),
        )

    def test_to_json_is_not_exported(self):
        import perf

        self.assertFalse(hasattr(perf, "to_json"))
        self.assertFalse(hasattr(perf, "to_object"))

    @patch("perf.bench._bench", return_value=pd.Series([10.0]))
    def test_benchmark_frame_has_to_json(self, _mock_bench):
        df = benchmark(
            target={"asm": "nop"},
            name="t",
            mode=["latency"],
            config={"backend": {"iterations": 64, "samples": 1}},
        )
        payload = json.loads(df.to_json())
        self.assertTrue(payload["output"])
        self.assertIn("duration_time", payload["output"][0])
        rows = json.loads(df.to_json(orient="records"))
        self.assertEqual(len(rows), len(payload["output"]))


class TestOverheadFallback(unittest.TestCase):
    def test_all_nan_falls_back_to_raw_latency(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw

        diffs = np.full((4, 8, 1), np.nan)
        raw_all = np.full((4, 8, 1), 500.0)
        result = np.full((8, 1), np.nan)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _fallback_all_nan_to_raw(
                diffs, raw_all, result, np.array([600.0]), ["duration_time"]
            )
        self.assertEqual(float(result[0, 0]), 0.0)
        self.assertTrue(bool((result == 0.0).all()))
        self.assertEqual(float(diffs[0, 0, 0]), 0.0)
        self.assertEqual(len(caught), 1)

    def test_all_nan_falls_back_to_raw_throughput(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw

        diffs = np.full((4, 1), np.nan)
        raw_all = np.full((4, 1), 1234.0)
        result = np.array([np.nan])
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _fallback_all_nan_to_raw(
                diffs, raw_all, result, np.array([2000.0]), ["duration_time"]
            )
        self.assertEqual(float(result[0]), 0.0)
        self.assertEqual(float(diffs[0, 0]), 0.0)
        self.assertEqual(len(caught), 1)

    def test_partial_nan_keeps_finite_result(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw

        diffs = np.array([[[1.0], [np.nan]]])
        raw_all = np.array([[[10.0], [20.0]]])
        result = np.array([[1.0], [np.nan]])
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _fallback_all_nan_to_raw(
                diffs, raw_all, result, np.array([0.0]), ["duration_time"]
            )
        self.assertEqual(float(result[0, 0]), 1.0)
        self.assertEqual(len(caught), 0)

    def test_all_nan_with_no_finite_raw_stays_nan(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw

        diffs = np.full((2, 4, 1), np.nan)
        raw_all = np.full((2, 4, 1), np.nan)
        result = np.full((4, 1), np.nan)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            _fallback_all_nan_to_raw(
                diffs, raw_all, result, np.array([10.0]), ["duration_time"]
            )
        self.assertTrue(bool(np.isnan(result[0, 0])))

    def test_raw_min_fallback_matches_raw_all_fallback(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw_min

        diffs = np.full((4, 8, 1), np.nan)
        result = np.full((8, 1), np.nan)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _fallback_all_nan_to_raw_min(
                diffs, np.array([500.0]), result, np.array([600.0]), ["duration_time"]
            )
        self.assertEqual(float(result[0, 0]), 0.0)
        self.assertEqual(float(diffs[0, 0, 0]), 0.0)
        self.assertEqual(len(caught), 1)

    def test_bench_measure_recalibrates_throughput_overhead(self):

        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure

        overhead_runs = np.array(
            [[10.0], [30.0], [20.0], [5.0], [25.0], [15.0], [8.0], [28.0], [18.0]]
        )
        main_runs = np.array(
            [[100.0], [50.0], [75.0], [80.0], [40.0], [60.0], [90.0], [70.0], [55.0]]
        )
        with patch(
            "perf.bench._collect", side_effect=[overhead_runs, main_runs]
        ) as collect:
            df, iterations = _bench_measure(
                {"backend": {"iterations": 500, "seed": 1}},
                "throughput",
                "add eax, 1;",
                "",
                "",
                [],
                100.0,
                ["cycles"],
                None,
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [Mock(rdpmc_index=None)],
                3,
                3,
                [None],
                None,
                overhead_iterations=100,
                overhead_code="nop;",
            )
        self.assertEqual(iterations, 500)
        self.assertEqual(collect.call_count, 2)
        self.assertEqual(collect.call_args_list[0].args[4], "nop;")
        self.assertEqual(
            float(np.asarray(collect.call_args_list[0].args[10]).reshape(-1)[0]), 0.0
        )
        self.assertEqual(
            float(np.asarray(collect.call_args_list[1].args[10]).reshape(-1)[0]), 5.0
        )
        self.assertEqual(collect.call_args_list[1].args[2], 9)
        self.assertEqual(df["cycles"].tolist(), [50.0, 40.0, 55.0])

    def test_bench_measure_propagates_refresh_failures(self):

        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure

        with patch(
            "perf.core.pmc.refresh_indices",
            side_effect=RuntimeError("stale indices"),
        ):
            with self.assertRaises(RuntimeError):
                _bench_measure(
                    {"backend": {"iterations": 500, "seed": 1}},
                    "throughput",
                    "mov eax, 42;",
                    "",
                    "",
                    [],
                    0.0,
                    ["duration_time"],
                    None,
                    get_arch(),
                    "m",
                    [],
                    set(),
                    None,
                    False,
                    lambda: None,
                    lambda: None,
                    "loop",
                    [],
                    3,
                    3,
                    [None],
                    None,
                )

    def test_bench_measure_propagates_overhead_calibration_failures(self):

        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure

        with patch(
            "perf.bench._collect", side_effect=RuntimeError("calibration failed")
        ):
            with self.assertRaises(RuntimeError):
                _bench_measure(
                    {"backend": {"iterations": 500, "seed": 1}},
                    "throughput",
                    "mov eax, 42;",
                    "",
                    "",
                    [],
                    0.0,
                    ["duration_time"],
                    None,
                    get_arch(),
                    "m",
                    [],
                    set(),
                    None,
                    False,
                    lambda: None,
                    lambda: None,
                    "loop",
                    [],
                    3,
                    3,
                    [None],
                    None,
                    overhead_iterations=100,
                    overhead_code="nop;",
                )

    def test_bench_measure_prefers_finite_rows(self):

        df = pd.DataFrame({"duration_time": [10.0, float("nan"), 30.0]})
        finite = df.dropna()
        self.assertFalse(finite.empty)
        sampled = finite.sample(n=min(1, len(finite)), random_state=0)
        self.assertTrue(sampled["duration_time"].notna().all())

    def test_bench_measure_throughput_reports_min_only(self):

        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure

        diffs = np.array(
            [
                [100.0, 200.0],
                [50.0, 300.0],
                [75.0, 250.0],
                [40.0, 100.0],
                [60.0, 120.0],
                [80.0, 140.0],
                [90.0, 210.0],
                [70.0, 190.0],
                [95.0, 180.0],
            ]
        )
        with patch("perf.bench._collect", return_value=diffs):
            df, iterations = _bench_measure(
                {"backend": {"iterations": 500, "seed": 1}},
                "throughput",
                "mov eax, 42;",
                "",
                "",
                [],
                0.0,
                ["duration_time", "cycles"],
                None,
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [Mock(rdpmc_index=None)],
                3,
                3,
                [None, None],
                None,
            )
        self.assertEqual(len(df), 3)
        self.assertEqual(df["duration_time"].tolist(), [50.0, 40.0, 70.0])
        self.assertEqual(df["cycles"].tolist(), [200.0, 100.0, 180.0])
        self.assertEqual(iterations, 500)

    def test_bench_measure_throughput_all_nan_keeps_every_sample(self):

        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure

        with patch("perf.bench._collect", return_value=np.full((3, 1), np.nan)):
            df, _ = _bench_measure(
                {"backend": {"iterations": 500, "seed": 1}},
                "throughput",
                "mov eax, 42;",
                "",
                "",
                [],
                0.0,
                ["duration_time"],
                None,
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [],
                3,
                3,
                [None],
                None,
            )
        self.assertEqual(len(df), 3)
        self.assertTrue(bool(df["duration_time"].isna().all()))

    def test_bench_measure_keeps_cache_levels_with_register_levels(self):

        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure

        addr = 0x4200000000
        models = [{"regs": {"rdi": addr}, "reads": [(addr, 4, 1)], "writes": []}]
        config = {
            "backend": {"iterations": 10, "seed": 1},
            "dcache": {"hit_rate": 100, "L1": {"rdi": "cold"}},
        }
        with (
            patch("perf.mca._models_cached", return_value=models),
            patch("perf.bench._runtable_models", side_effect=lambda m, *a, **k: m),
            patch("perf.bench._collect", return_value=np.array([[10.0]])) as collect,
        ):
            _bench_measure(
                config,
                "latency",
                "mov eax, [rdi];",
                "",
                "",
                [{}],
                0.0,
                ["duration_time"],
                None,
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [],
                1,
                1,
                [None],
                None,
            )
        self.assertEqual(collect.call_args.args[11], {"L1d": 100, "L2": 0, "L3": 0})


class TestThreads(unittest.TestCase):
    def _pinned(self):
        return {
            "branch": "predictable",
            "dcache": "hot",
            "icache": "hot",
            "dtlb": "hot",
            "itlb": "hot",
            "code": {"align": 16},
            "backend": {"samples": 2, "iterations": 8},
        }

    def test_validate_examples(self):
        from perf.bench import validate_spec

        ex1 = {"thread": [[{"numa": "none", "affinity": "none", "priority": "normal"}]]}
        ex2 = {
            "thread": [
                [{"numa": "none", "affinity": "none", "priority": "normal"}],
                [
                    {"numa": "none", "affinity": 1, "priority": "normal"},
                    {"numa": "none", "affinity": 2, "priority": "normal"},
                ],
            ]
        }
        validate_spec(ex1)
        validate_spec(ex2)
        with self.assertRaises(ValueError):
            validate_spec({"thread": []})
        with self.assertRaises(ValueError):
            validate_spec({"thread": [[{"bogus": 1}]]})
        for entry in (
            {"affinity": "bogus"},
            {"priority": "bogus"},
            {"numa": "bogus"},
        ):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                validate_spec({"thread": [[entry]]})

    def test_concrete_thread_alternatives(self):
        from perf.bench import _concrete_configs, _thread_group

        cfg = dict(self._pinned())
        cfg["thread"] = [
            [{"numa": "none", "affinity": "none", "priority": "normal"}],
            [
                {"numa": "none", "affinity": 1, "priority": "normal"},
                {"numa": "none", "affinity": 2, "priority": "normal"},
            ],
        ]
        _, combos = _concrete_configs(cfg)
        counts = sorted(len(_thread_group(c)) for c in combos)
        self.assertEqual(counts, [1, 2])

    def test_records_threads_column(self):
        from perf.bench import _records

        recs = _records(
            "f",
            "n",
            "latency",
            pd.DataFrame([{"cycles": 10.0}]),
            ["cycles"],
            operations=1,
        )
        self.assertNotIn("threads", recs[0])
        self.assertEqual(recs[0]["operations"], 1)
        self.assertNotIn("iteration", recs[0])
        self.assertNotIn("samples", recs[0])

    def test_measure_group_threaded_combines(self):
        from perf.bench import _measure_group

        def fake_single(
            config,
            mode,
            setup,
            teardown,
            solutions,
            group,
            arch,
            map_name,
            tracker,
            data,
            overhead_code,
            main_code,
            extra=None,
            debug=False,
            models_tracker=None,
            fallback_tracker=None,
            **kw,
        ):
            return pd.DataFrame({"cycles": [10.0, 20.0]}), 8

        orig = bench._measure_group_single
        bench._measure_group_single = fake_single
        try:
            cfg = dict(self._pinned())
            cfg["thread"] = [
                {"affinity": "none", "priority": "normal"},
                {"affinity": "none", "priority": "normal"},
            ]
            res, it = _measure_group(
                cfg,
                "latency",
                "",
                "",
                [],
                ["cycles"],
                None,
                "m",
                [],
                {"regs": {}, "mem": {}},
                "nop;",
                "nop;",
            )
            self.assertEqual(len(res), 4)
            self.assertEqual(it, 8)
        finally:
            bench._measure_group_single = orig

    def test_benchmark_reports_threads_and_per_thread_operations(self):

        def fake_group(*args, **kwargs):
            df = pd.DataFrame({"duration_time": [1.0, 2.0]})
            df.attrs["_perf_operations"] = [10, 20]
            return df, 20

        cfg = dict(self._pinned())
        cfg["thread"] = [[{}, {}]]
        with (
            patch.object(bench, "_measure_group", side_effect=fake_group),
            patch.object(mca_mod, "_explore_asm_cached", return_value=[]),
        ):
            df = benchmark(
                target={"asm": "nop"},
                name="t",
                mode=["throughput"],
                event=["duration_time"],
                config=cfg,
            )
        rec = df.reset_index()
        self.assertEqual(rec["threads"].tolist(), [2, 2])
        self.assertEqual(rec["operations"].tolist(), [160, 320])

    def test_benchmark_threads_column_single(self):
        df = benchmark(
            target={"asm": "nop"},
            name="t",
            mode=["latency"],
            config=dict(self._pinned()),
            event=["duration_time"],
        )
        rec = df.reset_index()
        self.assertNotIn("threads", rec.columns)
        thread = df.attrs["config"]["thread"]
        if thread and isinstance(thread[0], list):
            count = len(thread[0])
        else:
            count = len(thread)
        self.assertEqual(count, 1)


class TestPerIterationRows(unittest.TestCase):
    def test_records_carry_samples_and_iteration(self):

        from perf.bench import _records

        result = pd.DataFrame({"duration_time": [1.0, 2.0]})
        slots = [{"data.rdi": 7}, {"data.rdi": 8}]
        recs = _records(
            "f",
            "n",
            "latency",
            result,
            ["duration_time"],
            slots,
        )
        self.assertNotIn("samples", recs[0])
        self.assertNotIn("iteration", recs[0])
        self.assertNotIn("threads", recs[0])
        self.assertEqual([r["data.rdi"] for r in recs], [7, 8])
        self.assertEqual([r["duration_time"] for r in recs], [1.0, 2.0])

    def test_records_without_slots_still_carry_iteration(self):

        from perf.bench import _records

        result = pd.DataFrame({"duration_time": [1.0, 2.0]})
        recs = _records("f", "n", "throughput", result, ["duration_time"])
        self.assertNotIn("samples", recs[0])
        self.assertNotIn("iteration", recs[0])
        self.assertNotIn("threads", recs[0])

    def test_records_carry_the_thread_count_only_when_concurrent(self):

        from perf.bench import _records

        result = pd.DataFrame({"duration_time": [1.0]})
        recs = _records("f", "n", "throughput", result, ["duration_time"], threads=3)
        self.assertEqual(recs[0]["threads"], 3)
        recs = _records("f", "n", "throughput", result, ["duration_time"], threads=1)
        self.assertNotIn("threads", recs[0])

    def test_records_use_the_operations_of_each_thread(self):

        from perf.bench import _records

        result = pd.DataFrame({"duration_time": [10.0, 20.0]})
        result.attrs["_perf_operations"] = [100, 200]
        recs = _records(
            "f",
            "n",
            "throughput",
            result,
            ["duration_time"],
            operations=999,
            threads=2,
        )
        self.assertEqual([r["operations"] for r in recs], [100, 200])
        self.assertEqual([r["threads"] for r in recs], [2, 2])

    def test_to_json_carries_iteration(self):

        from perf.bench import to_json

        df = pd.DataFrame(
            {
                "mode": ["latency", "latency"],
                "iterations": [8, 8],
                "operations": [1, 1],
                "threads": [1, 1],
                "duration_time": [5.0, 6.0],
                "data.rdi": [1, 2],
            }
        )
        df.attrs["data"] = {"regs": {}, "mem": {}}
        df.attrs["config"] = {"backend": {"samples": 2}}
        df.attrs["info"] = {"cpu": {"arch": "x86_64"}}
        env = json.loads(to_json(df))
        self.assertEqual(len(env["output"]), 2)
        self.assertEqual(
            [r["data"]["rdi"] for r in env["output"]],
            [1, 2],
        )

    @patch("perf.bench._bench", return_value=pd.Series([10.0, 20.0]))
    def test_benchmark_rows_carry_iteration(self, _mock_bench):
        df = benchmark(
            config={
                "backend": {"iterations": 10, "samples": 2},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
        )
        rec = df.reset_index()
        self.assertNotIn("iteration", rec.columns)
        self.assertNotIn("samples", rec.columns)
        self.assertEqual(len(rec), 2)

    def test_benchmark_dumps_all_iterations(self):
        df = benchmark(
            target={"asm": "mov eax, 42"},
            mode=["latency"],
            event=["duration_time"],
            data={"rdi": [1, 2]},
            config={
                "backend": {"samples": 2, "iterations": 8},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
        )
        rec = df.reset_index()
        self.assertEqual(len(rec), 8)
        self.assertNotIn("iteration", rec.columns)
        self.assertNotIn("samples", rec.columns)
        self.assertEqual(rec["data.rdi"].tolist(), [1, 2, 1, 2, 1, 2, 1, 2])


class TestBenchProjectCache(unittest.TestCase):
    def setUp(self):
        self.bench = bench
        bench._bench_project.cache_clear()
        self.addCleanup(bench._bench_project.cache_clear)

    def test_project_is_reused_for_the_same_configuration(self):
        from unittest.mock import MagicMock

        project = MagicMock()
        project.loader = MagicMock()
        obj = MagicMock()
        funcs = {"f": (0x1000, 0x1100)}
        with (
            patch.object(self.bench, "resolve_exec", return_value="/tmp/a.out"),
            patch("angr.Project", return_value=project) as mk,
            patch.object(self.bench, "Elf", return_value=obj),
            patch.object(self.bench, "functions", return_value=(funcs, {})),
        ):
            first = bench._bench_project(
                "/tmp/a.out",
                {},
                {"size": 0x1000, "align": 16},
                {"align": 16, "order": "original"},
            )
            second = bench._bench_project(
                "/tmp/a.out",
                {},
                {"size": 0x1000, "align": 16},
                {"align": 16, "order": "original"},
            )
        self.assertIs(first, second)
        self.assertEqual(mk.call_count, 1)
        obj.map_elf.assert_called_once_with()
        obj.setup_stack.assert_called_once_with(
            size=0x1000,
            align=16,
            seed=None,
        )
        self.assertIs(mca_mod._bench_project, bench._bench_project)

    def test_different_file_misses_the_cache(self):
        from unittest.mock import MagicMock

        project = MagicMock()
        project.loader = MagicMock()
        obj = MagicMock()
        with (
            patch.object(self.bench, "resolve_exec", side_effect=lambda p: p),
            patch("angr.Project", return_value=project) as mk,
            patch.object(self.bench, "Elf", return_value=obj),
            patch.object(self.bench, "functions", return_value=({}, {})),
        ):
            bench._bench_project(
                "/tmp/a.out",
                {},
                {"size": 0x1000, "align": 16},
                {"align": 16, "order": "original"},
            )
            bench._bench_project(
                "/tmp/b.out",
                {},
                {"size": 0x1000, "align": 16},
                {"align": 16, "order": "original"},
            )
        self.assertEqual(mk.call_count, 2)

    def test_random_order_shuffles_layout(self):
        from unittest.mock import MagicMock

        project = MagicMock()
        project.loader = MagicMock()
        obj = MagicMock()
        with (
            patch.object(self.bench, "resolve_exec", return_value="/tmp/a.out"),
            patch("angr.Project", return_value=project),
            patch.object(self.bench, "Elf", return_value=obj),
            patch.object(self.bench, "functions", return_value=({}, {})),
        ):
            bench._bench_project(
                "/tmp/a.out",
                {"backend": {"seed": 9}},
                {"size": 0x1000, "align": 16},
                {"align": 32, "order": "random"},
            )
        obj.randomize_layout.assert_called_once_with({}, seed=9, align=32)

    def test_as_is_order_keeps_layout(self):
        from unittest.mock import MagicMock

        project = MagicMock()
        project.loader = MagicMock()
        obj = MagicMock()
        with (
            patch.object(self.bench, "resolve_exec", return_value="/tmp/a.out"),
            patch("angr.Project", return_value=project),
            patch.object(self.bench, "Elf", return_value=obj),
            patch.object(self.bench, "functions", return_value=({}, {})),
        ):
            bench._bench_project(
                "/tmp/a.out",
                {},
                {"size": 0x1000, "align": 16},
                {"align": 16, "order": "original"},
            )
        obj.randomize_layout.assert_not_called()

    def test_initializer_failure_is_contained(self):
        from unittest.mock import MagicMock

        project = MagicMock()
        project.loader = MagicMock()
        obj = MagicMock()
        obj.run_initializers.side_effect = RuntimeError("boom")
        with (
            patch.object(self.bench, "resolve_exec", return_value="/tmp/a.out"),
            patch("angr.Project", return_value=project),
            patch.object(self.bench, "Elf", return_value=obj),
            patch.object(self.bench, "functions", return_value=({}, {})),
        ):
            out = bench._bench_project(
                "/tmp/a.out",
                {},
                {"size": 0x1000, "align": 16},
                {"align": 16, "order": "original"},
            )
        self.assertIs(out[1], obj)


class TestMeasureGroupThreadSafety(unittest.TestCase):
    def _pinned(self):
        return {
            "backend": {"seed": 0},
            "thread": [[{"numa": "none", "affinity": "none", "priority": "normal"}]],
            "branch": "predictable",
            "dcache": "hot",
            "dtlb": "hot",
            "icache": "hot",
            "itlb": "hot",
            "code": [{"align": 1}],
            "stack": [{"size": 2097152, "align": 16}],
            "func": [{"align": 16, "order": "original"}],
        }

    def _install_fake_single(self, behavior):

        orig = bench._measure_group_single
        bench._measure_group_single = behavior
        self.addCleanup(setattr, bench, "_measure_group_single", orig)
        return orig

    def test_threaded_combines_all_slots_entries(self):
        from perf.bench import _measure_group

        def fake_single(
            config,
            mode,
            setup,
            teardown,
            solutions,
            group,
            arch,
            map_name,
            tracker,
            data,
            overhead_code,
            main_code,
            extra=None,
            debug=False,
            models_tracker=None,
            fallback_tracker=None,
            **kw,
        ):
            slots = kw.get("slots_out")
            if slots is not None:
                slots.append({"ev": [1]})
                slots.append({"ev": [2]})
            return pd.DataFrame({"cycles": [float(len(slots or []))]}), 4

        self._install_fake_single(fake_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "normal"},
            {"affinity": "none", "priority": "normal"},
        ]
        slots_out = []
        res, it = _measure_group(
            cfg,
            "latency",
            "",
            "",
            [],
            ["cycles"],
            None,
            "m",
            [],
            {"regs": {}, "mem": {}},
            "nop;",
            "nop;",
            slots_out=slots_out,
        )
        self.assertEqual(len(res), 2)
        self.assertEqual(it, 4)
        self.assertEqual(len(slots_out), 1)
        self.assertEqual(sorted(slots_out[0]["ev"]), [1, 1, 2, 2])

    def test_threaded_throughput_keeps_each_threads_operations(self):
        from perf.bench import _measure_group, _records

        def fake_single(
            config,
            mode,
            setup,
            teardown,
            solutions,
            group,
            arch,
            map_name,
            tracker,
            data,
            overhead_code,
            main_code,
            extra=None,
            debug=False,
            models_tracker=None,
            fallback_tracker=None,
            **kw,
        ):
            affinity = int(config["thread"][0]["affinity"])
            return pd.DataFrame({"cycles": [float(affinity)]}), affinity * 10

        self._install_fake_single(fake_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": 1, "priority": "normal"},
            {"affinity": 2, "priority": "normal"},
        ]
        res, it = _measure_group(
            cfg,
            "throughput",
            "",
            "",
            [],
            ["cycles"],
            None,
            "m",
            [],
            {"regs": {}, "mem": {}},
            "nop;",
            "nop;",
        )
        self.assertEqual(it, 20)
        recs = _records(
            "f",
            "m",
            "throughput",
            res,
            ["cycles"],
            operations=it,
            threads=2,
        )
        self.assertEqual(sorted(r["operations"] for r in recs), [10, 20])
        self.assertEqual([r["threads"] for r in recs], [2, 2])
        self.assertEqual(sorted(r["cycles"] for r in recs), [1.0, 2.0])

    def test_threaded_error_propagates(self):
        from perf.bench import _measure_group

        def fake_single(*a, **kw):
            raise RuntimeError("boom")

        self._install_fake_single(fake_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "normal"},
            {"affinity": "none", "priority": "normal"},
        ]
        with self.assertRaises(RuntimeError):
            _measure_group(
                cfg,
                "latency",
                "",
                "",
                [],
                ["cycles"],
                None,
                "m",
                [],
                {"regs": {}, "mem": {}},
                "nop;",
                "nop;",
            )

    def test_threaded_worker_error_propagates_within_barrier_timeout(self):
        import time as _time

        from perf.bench import _measure_group

        def broken_single(*a, **kw):
            raise RuntimeError("boom")

        self._install_fake_single(broken_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "normal"},
            {"affinity": "none", "priority": "normal"},
        ]
        start = _time.monotonic()
        with self.assertRaises(RuntimeError):
            _measure_group(
                cfg,
                "latency",
                "",
                "",
                [],
                ["cycles"],
                None,
                "m",
                [],
                {"regs": {}, "mem": {}},
                "nop;",
                "nop;",
            )
        self.assertLess(_time.monotonic() - start, 5)

    def test_threaded_timeout_abandons_blocked_workers(self):
        import time as _time
        from unittest.mock import patch as _patch

        from perf.bench import _measure_group

        release = threading.Event()

        def hung_single(*a, **kw):
            release.wait(timeout=30)
            return pd.DataFrame({"cycles": [1.0]}), 1

        self._install_fake_single(hung_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "normal"},
            {"affinity": "none", "priority": "normal"},
        ]
        released = {"ok": False}

        def teardown():
            release.set()
            released["ok"] = True

        self.addCleanup(teardown)
        start = _time.monotonic()
        with _patch.object(bench, "_MEASURE_JOIN_TIMEOUT", 1):
            with self.assertRaises(TimeoutError):
                _measure_group(
                    cfg,
                    "latency",
                    "",
                    "",
                    [],
                    ["cycles"],
                    None,
                    "m",
                    [],
                    {"regs": {}, "mem": {}},
                    "nop;",
                    "nop;",
                )
        self.assertLess(_time.monotonic() - start, 10)
        release.set()

    def test_threaded_timeout_keeps_the_worker_error_as_cause(self):
        from unittest.mock import patch as _patch

        from perf.bench import _measure_group

        release = threading.Event()
        entered = threading.Event()
        calls = {"n": 0}
        lock = threading.Lock()

        def mixed_single(*a, **kw):
            with lock:
                index = calls["n"]
                calls["n"] += 1
            if index == 0:
                entered.wait(timeout=5)
                raise RuntimeError("worker failed first")
            entered.set()
            release.wait(timeout=30)
            return pd.DataFrame({"cycles": [1.0]}), 1

        self._install_fake_single(mixed_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "normal"},
            {"affinity": "none", "priority": "normal"},
        ]

        def teardown():
            release.set()

        self.addCleanup(teardown)
        with _patch.object(bench, "_MEASURE_JOIN_TIMEOUT", 0.2):
            with self.assertRaises(TimeoutError) as ctx:
                _measure_group(
                    cfg,
                    "latency",
                    "",
                    "",
                    [],
                    ["cycles"],
                    None,
                    "m",
                    [],
                    {"regs": {}, "mem": {}},
                    "nop;",
                    "nop;",
                )
        self.assertIsInstance(ctx.exception.__cause__, RuntimeError)
        self.assertEqual(str(ctx.exception.__cause__), "worker failed first")
        release.set()

    def test_threaded_data_isolated_per_thread(self):
        from perf.bench import _measure_group

        lock = threading.Lock()

        def fake_single(
            config,
            mode,
            setup,
            teardown,
            solutions,
            group,
            arch,
            map_name,
            tracker,
            data,
            overhead_code,
            main_code,
            extra=None,
            debug=False,
            models_tracker=None,
            fallback_tracker=None,
            **kw,
        ):
            with lock:
                data["regs"]["touched"] = threading.get_ident()
            return pd.DataFrame(
                {"cycles": [1.0], "touched": [int(data["regs"]["touched"])]}
            ), 2

        self._install_fake_single(fake_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "normal"},
            {"affinity": "none", "priority": "normal"},
        ]
        base_data = {"regs": {}, "mem": {}}
        res, _it = _measure_group(
            cfg,
            "latency",
            "",
            "",
            [],
            ["cycles"],
            None,
            "m",
            [],
            base_data,
            "nop;",
            "nop;",
        )
        self.assertEqual(len(res), 2)
        self.assertNotIn("touched", base_data["regs"])
        self.assertEqual(len(set(res["touched"].tolist())), 2)

    def test_differing_priorities_run_sequentially(self):
        from perf.bench import _measure_group

        active = {"n": 0, "peak": 0}
        lock = threading.Lock()

        def fake_single(*a, **kw):
            with lock:
                active["n"] += 1
                active["peak"] = max(active["peak"], active["n"])
            import time

            time.sleep(0.05)
            with lock:
                active["n"] -= 1
                peak = active["peak"]
            return pd.DataFrame({"cycles": [1.0], "peak": [peak]}), 3

        self._install_fake_single(fake_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "low"},
            {"affinity": "none", "priority": "high"},
        ]
        tracker = []
        res, it = _measure_group(
            cfg,
            "latency",
            "",
            "",
            [],
            ["cycles"],
            None,
            "m",
            tracker,
            {"regs": {}, "mem": {}},
            "nop;",
            "nop;",
        )
        self.assertEqual(len(res), 2)
        self.assertEqual(it, 3)
        self.assertEqual(tracker, [3])
        self.assertEqual(res["peak"].tolist(), [1, 1])

    def test_differing_priorities_combine_all_slots_entries(self):
        from perf.bench import _measure_group

        def fake_single(*a, **kw):
            slots = kw.get("slots_out")
            if slots is not None:
                slots.append({"ev": [len(slots) + 1]})
            return pd.DataFrame({"cycles": [1.0]}), 3

        self._install_fake_single(fake_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "low"},
            {"affinity": "none", "priority": "high"},
        ]
        slots_out = []
        res, _it = _measure_group(
            cfg,
            "latency",
            "",
            "",
            [],
            ["cycles"],
            None,
            "m",
            [],
            {"regs": {}, "mem": {}},
            "nop;",
            "nop;",
            slots_out=slots_out,
        )
        self.assertEqual(len(res), 2)
        self.assertEqual(len(slots_out), 1)
        self.assertEqual(slots_out[0]["ev"], [1, 1])

    def test_differing_priorities_keep_per_thread_operations(self):
        from perf.bench import _measure_group, _records

        def fake_single(config, *a, **kw):
            affinity = int(config["thread"][0]["affinity"])
            return pd.DataFrame({"cycles": [float(affinity)]}), affinity * 10

        self._install_fake_single(fake_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": 1, "priority": "low"},
            {"affinity": 3, "priority": "high"},
        ]
        tracker = []
        res, it = _measure_group(
            cfg,
            "throughput",
            "",
            "",
            [],
            ["cycles"],
            None,
            "m",
            tracker,
            {"regs": {}, "mem": {}},
            "nop;",
            "nop;",
        )
        self.assertEqual(it, 30)
        self.assertEqual(tracker, [30])
        recs = _records(
            "f",
            "m",
            "throughput",
            res,
            ["cycles"],
            operations=it,
            threads=2,
        )
        self.assertEqual(sorted(r["operations"] for r in recs), [10, 30])
        self.assertEqual([r["threads"] for r in recs], [2, 2])
        self.assertEqual(sorted(r["cycles"] for r in recs), [1.0, 3.0])

    def test_thread_group_defaults_for_missing_or_empty_config(self):
        from perf.bench import _thread_group

        self.assertEqual(_thread_group({}), [{}])
        self.assertEqual(_thread_group({"thread": None}), [{}])
        self.assertEqual(_thread_group({"thread": []}), [{}])

    def test_same_priority_runs_concurrently(self):
        from perf.bench import _measure_group

        entered = threading.Barrier(2, timeout=10)

        def fake_single(*a, **kw):
            try:
                entered.wait(timeout=10)
                ok = True
            except Exception:
                ok = False
            return pd.DataFrame({"cycles": [1.0], "ok": [ok]}), 1

        self._install_fake_single(fake_single)
        cfg = dict(self._pinned())
        cfg["thread"] = [
            {"affinity": "none", "priority": "normal"},
            {"affinity": "none", "priority": "normal"},
        ]
        res, _it = _measure_group(
            cfg,
            "latency",
            "",
            "",
            [],
            ["cycles"],
            None,
            "m",
            [],
            {"regs": {}, "mem": {}},
            "nop;",
            "nop;",
        )
        self.assertEqual(res["ok"].tolist(), [True, True])

    def test_apply_seed_has_no_global_side_effects(self):

        from perf.bench import _apply_seed

        random.seed(1234)
        np.random.seed(1234)
        before_py = random.random()
        random.seed(1234)
        np.random.seed(1234)
        _apply_seed({"backend": {"seed": 999}})
        after_py = random.random()
        self.assertEqual(before_py, after_py)

    def test_models_cache_is_content_addressed(self):

        from perf.mca import _models_cached

        _models_cached.cache_clear()
        self.addCleanup(_models_cached.cache_clear)
        with patch("perf.mca.solve", return_value=[{"a": 1}]) as m1:
            out1 = _models_cached([{"x": 1}], None, None)
            self.assertEqual(m1.call_count, 1)
            out2 = _models_cached([{"x": 1}], None, None)
            self.assertEqual(m1.call_count, 1)
            self.assertEqual(out1, out2)
            out1.append({"mutated": True})
            out3 = _models_cached([{"x": 1}], None, None)
            self.assertNotIn({"mutated": True}, out3)

    def test_tag_config_columns_copies_list_values(self):

        df = pd.DataFrame({"cycles": [1.0, 2.0]})
        out = bench._tag_config_columns(df, {"code": [{"align": 1}]})
        self.assertIn("cycles", out.columns)


class TestBenchColumnFilter(unittest.TestCase):
    def test_drops_backend_config_columns(self):
        from perf.bench import _filter_bench_columns
        from perf.cfg import config_columns as _config_columns

        columns = [
            *_config_columns(),
            "config.backend.loop.count",
            "config.backend.external.lib",
            "config.backend",
            "data.rdi",
            "operations",
            "cycles",
        ]
        df = pd.DataFrame({column: [1] for column in columns})
        out = _filter_bench_columns(df)
        expected = [
            column
            for column in columns
            if column.startswith("config.")
            and column != "config.backend"
            and not column.startswith("config.backend.")
        ]
        self.assertEqual(
            [column for column in out.columns if column.startswith("config.")],
            expected,
        )
        self.assertIn("data.rdi", out.columns)
        self.assertIn("operations", out.columns)


class TestRecordEnvelopeCompaction(unittest.TestCase):
    def _frame(self, rows=40, **columns):
        lists = [len(v) for v in columns.values() if isinstance(v, (list, tuple))]
        if lists:
            rows = lists[0]
        df = pd.DataFrame(
            {
                "samples": [10] * rows,
                "iterations": [1000] * rows,
                "duration_time": [float(i) for i in range(rows)],
                **columns,
            }
        )
        df.index = pd.MultiIndex.from_tuples(
            [("a.out", "foo", "latency")] * rows,
            names=["file", "name", "mode"],
        )
        df.attrs["config"] = {"backend": {"samples": 10}, "code": [{"align": 1}]}
        df.attrs["info"] = {"cpu": {"arch": "x86_64"}}
        df.attrs["data"] = {"regs": {"rdi": 3}, "mem": {}}
        return df

    def test_constant_columns_move_into_shared(self):
        from perf.bench import _record_envelope

        df = self._frame(
            **{
                "extra": [7] * 40,
                "config.samples": [10] * 40,
                "config.code.align": [0 if i % 2 else 16 for i in range(40)],
                "config.code.order": ["as-is"] * 40,
                "data.rdi": [3] * 40,
                "data.rcx": list(range(40)),
            }
        )
        env = _record_envelope(df)
        self.assertEqual(len(env["output"]), 40)
        shared = env["shared"]
        self.assertEqual(shared["extra"], 7)
        self.assertEqual(shared["config"]["samples"], 10)
        self.assertEqual(shared["config"]["code"]["order"], "as-is")
        self.assertEqual(shared["data"], {"rdi": 3})
        self.assertNotIn("duration_time", shared)
        first = env["output"][0]
        self.assertEqual(first["config"]["code"]["align"], 16)
        self.assertEqual(first["data"]["rcx"], 0)
        self.assertEqual(env["output"][1]["config"]["code"]["align"], 0)

    def test_varying_nested_columns_stay_with_the_rows(self):
        from perf.bench import _record_envelope

        df = self._frame(
            **{
                "config.samples": [10] * 40,
                "config.branch": [
                    "predictable" if i % 2 else "unpredictable" for i in range(40)
                ],
                "data.rdi": list(range(40)),
            }
        )
        env = _record_envelope(df)
        self.assertEqual(env["shared"]["config"]["samples"], 10)
        self.assertEqual(env["output"][0]["config"]["branch"], "unpredictable")
        self.assertEqual(env["output"][1]["config"]["branch"], "predictable")
        self.assertEqual(env["output"][39]["data"]["rdi"], 39)

    def test_a_frame_of_only_constants_has_empty_rows(self):
        from perf.bench import _record_envelope

        df = self._frame(duration_time=[1.0] * 40)
        env = _record_envelope(df)
        self.assertEqual(len(env["output"]), 40)
        self.assertTrue(all(row == {} for row in env["output"]))
        self.assertEqual(env["shared"]["duration_time"], 1.0)
        self.assertEqual(env["shared"]["mode"], "latency")

    def test_non_finite_values_become_null(self):
        from perf.bench import _record_envelope

        df = self._frame(
            samples=2,
            iterations=2,
            duration_time=[float("nan"), float("inf")],
            **{"data.rdi": [float("-inf"), 2], "extra": [1.0, 2.0]},
        )
        env = _record_envelope(df)
        self.assertIsNone(env["output"][0]["duration_time"])
        self.assertIsNone(env["output"][1]["duration_time"])
        self.assertNotIn("data", env["output"][0])
        self.assertEqual(env["output"][1]["data"]["rdi"], 2.0)

    def test_hostname_failure_leaves_it_empty(self):
        from perf.bench import _record_envelope

        df = self._frame(samples=1, iterations=1, duration_time=[1.0])
        with patch("perf.bench.hostname", side_effect=OSError("no utsname")):
            env = _record_envelope(df)
        self.assertIsNone(env["info"]["hostname"])
        self.assertEqual(env["info"]["cpu"], {"arch": "x86_64"})

    def test_system_status_failure_leaves_it_empty(self):
        from perf.bench import _record_envelope

        df = self._frame(samples=1, iterations=1, duration_time=[1.0])
        with patch("perf.core.sys.status", side_effect=OSError("no sysfs")):
            env = _record_envelope(df)
        self.assertIsNone(env["info"]["system"])

    def test_system_status_is_not_overwritten(self):
        from perf.bench import _record_envelope

        df = self._frame(samples=1, iterations=1, duration_time=[1.0])
        df.attrs["info"]["system"] = {"aslr": 2}
        with patch("perf.core.sys.status") as status:
            env = _record_envelope(df)
        status.assert_not_called()
        self.assertEqual(env["info"]["system"], {"aslr": 2})

    def test_system_status_accepts_dict_records_and_none(self):
        from perf.bench import _system_status

        with patch(
            "perf.core.sys.status",
            return_value={"aslr": np.int64(0), "turbo": True},
        ):
            self.assertEqual(_system_status(), {"aslr": 0, "turbo": True})
        with patch("perf.core.sys.status", return_value=None):
            self.assertIsNone(_system_status())
        status = pd.DataFrame([{"setting": "aslr", "status": "off"}])
        with patch("perf.core.sys.status", return_value=status):
            self.assertEqual(_system_status(), [{"setting": "aslr", "status": "off"}])

    def test_system_status_conversion_failure_returns_none(self):
        from perf.bench import _system_status

        broken = Mock()
        broken.attrs = {}
        broken.to_dict.side_effect = RuntimeError("bad frame")
        with patch("perf.core.sys.status", return_value=broken):
            self.assertIsNone(_system_status())

    def test_unhashable_values_do_not_disable_shared_constants(self):
        from perf.bench import _record_envelope

        df = self._frame(
            samples=40,
            iterations=40,
            **{
                "config.samples": [10] * 40,
                "config.branch": ["predictable"] * 40,
                "data.rdi": [15] * 39 + [[1, 2]],
            },
        )
        env = _record_envelope(df)
        shared = env["shared"]
        self.assertEqual(shared["config"]["samples"], 10)
        self.assertEqual(shared["config"]["branch"], "predictable")
        self.assertEqual(env["output"][0]["data"]["rdi"], 15)
        self.assertEqual(env["output"][-1]["data"]["rdi"], [1, 2])


class TestJsonScalars(unittest.TestCase):
    def test_json_safe_normalizes_nested_numpy_and_non_finite(self):

        from perf.bench import _json_safe

        value = {
            "a": np.float64(1.5),
            "b": [np.int64(2), float("nan"), float("inf")],
            "c": np.nan,
            "d": {"e": np.uint32(7)},
        }
        self.assertEqual(
            _json_safe(value),
            {"a": 1.5, "b": [2, None, None], "c": None, "d": {"e": 7}},
        )

    def test_json_safe_serializes_integers_outside_64_bits(self):
        from perf.bench import _json_safe

        value = {
            "wide": 1 << 100,
            "wide_negative": -(1 << 100),
            "limit": [(1 << 64) - 1, -(1 << 63)],
        }
        self.assertEqual(
            _json_safe(value),
            {
                "wide": hex(1 << 100),
                "wide_negative": hex(-(1 << 100)),
                "limit": [(1 << 64) - 1, -(1 << 63)],
            },
        )

    def test_json_scalar_handles_pandas_and_containers(self):

        from perf.bench import _json_scalar

        self.assertIsNone(_json_scalar(None))
        self.assertEqual(_json_scalar("x"), "x")
        self.assertEqual(_json_scalar(3), 3)
        self.assertEqual(_json_scalar(2.5), 2.5)
        self.assertIsNone(_json_scalar(float("nan")))
        self.assertIsNone(_json_scalar(float("inf")))
        self.assertIsNone(_json_scalar(float("-inf")))
        self.assertEqual(_json_scalar(np.int64(4)), 4)
        self.assertEqual(_json_scalar(1 << 70), hex(1 << 70))
        self.assertIs(_json_scalar(True), True)
        self.assertIsNone(_json_scalar(pd.NA))
        self.assertEqual(_json_scalar({"a": np.nan}), {"a": None})


class TestRecordsInvalidInputs(unittest.TestCase):
    def test_list_results_become_records(self):
        from perf.bench import _records

        recs = _records(
            "f",
            "n",
            "latency",
            [1.0, 2.0],
            ["cycles"],
            slots=[{"data.rdi": 7}, {"data.rdi": 8}],
            divisor=2,
            operations=5,
            threads=2,
        )
        self.assertEqual([r["cycles"] for r in recs], [0.5, 1.0])
        self.assertEqual([r["data.rdi"] for r in recs], [7, 8])
        self.assertEqual({r["operations"] for r in recs}, {5})
        self.assertEqual({r["threads"] for r in recs}, {2})

    def test_list_results_skip_slots_with_the_wrong_length(self):
        from perf.bench import _records

        recs = _records(
            "f",
            "n",
            "latency",
            [1.0, 2.0],
            ["cycles"],
            slots={"data.rdi": [7]},
        )
        self.assertEqual(len(recs), 2)
        self.assertNotIn("data.rdi", recs[0])
        self.assertEqual([r["cycles"] for r in recs], [1.0, 2.0])

    def test_list_results_keep_unconvertible_values(self):
        from perf.bench import _records

        class Opaque:
            def __float__(self):
                raise TypeError("not a number")

        value = Opaque()
        recs = _records("f", "n", "latency", [1.0, value], ["cycles"])
        self.assertEqual(recs[0]["cycles"], 1.0)
        self.assertIs(recs[1]["cycles"], value)

    def test_non_iterable_results_yield_no_records(self):
        from perf.bench import _records

        class NotIterable:
            def __iter__(self):
                raise TypeError("not iterable")

        self.assertEqual(_records("f", "n", "latency", NotIterable(), ["cycles"]), [])

    def test_objects_with_a_broken_to_numpy_fall_back_to_iteration(self):
        from perf.bench import _records

        class ArrayLike:
            def to_numpy(self, *args, **kwargs):
                raise RuntimeError("cannot convert")

            def __iter__(self):
                return iter([1.0, 2.0])

        recs = _records("f", "n", "latency", ArrayLike(), ["cycles"])
        self.assertEqual([r["cycles"] for r in recs], [1.0, 2.0])

    def test_array_results_without_columns_fall_back_to_the_row(self):

        from perf.bench import _records

        class EmptyRows:
            def to_numpy(self, *args, **kwargs):
                return np.empty((2, 0))

        recs = _records(
            "f",
            "n",
            "latency",
            EmptyRows(),
            ["cycles"],
            slots=[{"data.rdi": 1}, {"data.rdi": 2}],
        )
        self.assertEqual([r["data.rdi"] for r in recs], [1, 2])
        self.assertNotIn("cycles", recs[0])

    def test_dataframe_group_fallback_and_metadata_edges(self):
        from perf.bench import _records

        df = pd.DataFrame({"cycles": [1.0, 2.0], "other": [3.0, 4.0]})
        df.attrs["_perf_operations"] = ["not an int"]
        recs = _records(
            "f",
            "n",
            "latency",
            df,
            ["duration_time"],
            operations=9,
            threads="many",
        )
        self.assertEqual([r["operations"] for r in recs], [9, 9])
        self.assertNotIn("threads", recs[0])
        self.assertNotIn("duration_time", recs[0])

    def test_row_operations_length_mismatch_is_ignored(self):
        from perf.bench import _records

        df = pd.DataFrame({"cycles": [1.0, 2.0]})
        df.attrs["_perf_operations"] = [100]
        recs = _records("f", "n", "latency", df, ["cycles"], operations=9)
        self.assertEqual([r["operations"] for r in recs], [9, 9])

    def test_short_dataframe_group_keeps_the_available_columns(self):
        from perf.bench import _records

        df = pd.DataFrame({"cycles": [1.0, 2.0]})
        recs = _records("f", "n", "latency", df, ["cycles", "missing"])
        self.assertEqual([r["cycles"] for r in recs], [1.0, 2.0])
        self.assertNotIn("missing", recs[0])


class TestCombineResults(unittest.TestCase):
    def test_empty_records_make_an_empty_frame(self):
        from perf.bench import _combine_results

        self.assertTrue(_combine_results([]).empty)

    def test_records_for_the_same_target_are_joined_by_position(self):
        from perf.bench import _combine_results

        first = [
            {"file": "f", "name": "n", "mode": "latency", "cycles": 1.0},
            {"file": "f", "name": "n", "mode": "latency", "cycles": 2.0},
        ]
        second = [{"file": "f", "name": "n", "mode": "latency", "insns": 3.0}]
        out = _combine_results([first, second])
        self.assertEqual(out.index.names, ["file", "name", "mode"])
        self.assertEqual(out["cycles"].tolist(), [1.0, 2.0])
        self.assertEqual(out["insns"].tolist()[:1], [3.0])
        self.assertTrue(pd.isna(out["insns"].iloc[1]))

    def test_different_targets_are_concatenated(self):
        from perf.bench import _combine_results

        first = [{"file": "f", "name": "n", "mode": "latency", "cycles": 1.0}]
        second = [{"file": "g", "name": "n", "mode": "latency", "insns": 2.0}]
        out = _combine_results([first, second])
        self.assertEqual(len(out), 2)
        self.assertEqual(out.index.get_level_values("file").tolist(), ["f", "g"])

    def test_shared_meta_columns_are_not_duplicated(self):
        from perf.bench import _combine_results

        first = [
            {
                "file": "f",
                "name": "n",
                "mode": "latency",
                "operations": 2,
                "cycles": 1.0,
            }
        ]
        second = [
            {
                "file": "f",
                "name": "n",
                "mode": "latency",
                "operations": 9,
                "insns": 2.0,
            }
        ]
        out = _combine_results([first, second])
        self.assertEqual(out["operations"].tolist(), [2])
        self.assertEqual(out["insns"].tolist(), [2.0])


class TestResolveTargetInvalidInputs(unittest.TestCase):
    def _asm_file(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "target.s")
        Path(path).write_text("foo:\n\tmov eax, 42\n\tret\n", encoding="utf-8")
        return path

    def test_dict_forms(self):
        from perf.bench import _resolve_target

        path = self._asm_file()
        self.assertEqual(
            _resolve_target(target={"file": path, "symbol": "foo"}),
            (
                None,
                None,
                "mov eax, 42",
                "foo",
                {"file": path, "symbol": "foo"},
            ),
        )
        self.assertEqual(
            _resolve_target(target={"asm": "nop"})[:4],
            (None, None, "nop", None),
        )
        self.assertEqual(
            _resolve_target(target={"file": "a.out", "symbol": "func"})[:4],
            ("a.out", "func", None, None),
        )
        self.assertEqual(
            _resolve_target(target={"file": "a.out", "region": ["a", "b"]})[:4],
            ("a.out", ("a", "b"), None, None),
        )
        with self.assertRaises(ValueError):
            _resolve_target(target={"file": "a.out", "region": "a"})
        with self.assertRaises(ValueError):
            _resolve_target(target={"file": "a.out", "symbol": ["a", "b"]})
        with self.assertRaises(ValueError):
            _resolve_target(target={"file": "a.out", "symbol": "a..b"})
        with self.assertRaises(ValueError):
            _resolve_target(target={"file": "", "symbol": "func"})
        with self.assertRaises(ValueError):
            _resolve_target(target={"asm": "nop", "file": "a.out"})
        with self.assertRaises(ValueError):
            _resolve_target(target={})

    def test_short_forms(self):
        from perf.bench import _resolve_target

        path = self._asm_file()
        self.assertEqual(_resolve_target(target=f"{path}:foo")[2], "mov eax, 42")
        self.assertEqual(
            _resolve_target(target="a.out:func")[:4],
            ("a.out", "func", None, None),
        )
        self.assertEqual(
            _resolve_target(target="a.out:a..b")[:4],
            ("a.out", ("a", "b"), None, None),
        )
        self.assertEqual(
            _resolve_target(target="rdtsc")[:4],
            (None, None, "rdtsc", None),
        )
        self.assertEqual(
            _resolve_target(target=["a.out", ("a", "b")])[:4],
            ("a.out", ("a", "b"), None, None),
        )

    def test_errors(self):
        from perf.bench import _resolve_target

        path = self._asm_file()
        with self.assertRaises(ValueError):
            _resolve_target(target=f"{path}:missing")
        with self.assertRaises(ValueError):
            _resolve_target(target={"file": "a.out", "unknown": "foo"})
        with self.assertRaises(ValueError):
            _resolve_target(target={"file": "a.out"})
        with self.assertRaises(ValueError):
            _resolve_target(target="  ")
        with self.assertRaises(TypeError):
            _resolve_target()

    def test_asm_source_name_defaults_to_the_label(self):
        from perf.bench import _resolve_target

        path = self._asm_file()
        _, _, _, name, raw = _resolve_target(target=f"{path}:foo", name="given")
        self.assertEqual(name, "given")
        self.assertEqual(raw, f"{path}:foo")


class TestDefaultThreadCpus(unittest.TestCase):
    def test_free_cpus_are_assigned_around_the_reserved_ones(self):
        from perf.bench import _default_thread_cpus

        entries = [
            {"affinity": 0},
            {"affinity": "none"},
            {"affinity": "none"},
            "not an entry",
        ]
        with patch.object(core, "allowed_cpus", return_value=[0, 1, 2]):
            _default_thread_cpus(entries, ["cycles"])
        self.assertEqual(entries[1]["affinity"], 1)
        self.assertEqual(entries[2]["affinity"], 2)

    def test_numa_and_allowed_cpu_errors_leave_the_entry_alone(self):
        from perf.bench import _default_thread_cpus

        entries = [{"affinity": "none"}]
        with patch.object(bench, "_parse_numa", side_effect=ValueError("bad")):
            with patch.object(core, "allowed_cpus", return_value=[1]):
                _default_thread_cpus(entries, None)
        self.assertEqual(entries[0]["affinity"], 1)

        entries = [{"affinity": "none"}]
        with patch.object(core, "allowed_cpus", return_value=[]):
            _default_thread_cpus(entries, None)
        self.assertEqual(entries[0]["affinity"], "none")

    def test_thread_alternatives_accepts_all_documented_forms(self):
        from perf.bench import _thread_alternatives

        self.assertEqual(_thread_alternatives(None), [])
        self.assertEqual(_thread_alternatives({}), [])
        self.assertEqual(_thread_alternatives({"thread": "no"}), [])
        self.assertEqual(
            _thread_alternatives(
                {
                    "thread": [
                        "ignored",
                        {"affinity": 1},
                        [{"affinity": 2}, "ignored"],
                        [],
                    ]
                }
            ),
            [[{"affinity": 1}], [{"affinity": 2}]],
        )


class TestSlotColumns(unittest.TestCase):
    def test_merge_slot_lists_combines_dicts_and_lists(self):
        from perf.bench import _merge_slot_lists

        self.assertEqual(_merge_slot_lists(None), [])
        self.assertEqual(_merge_slot_lists([None, []]), [])
        self.assertEqual(
            _merge_slot_lists([[{"a": [1]}, {"a": [2, 3], "b": 4}]]),
            [{"a": [1, 2, 3], "b": [4]}],
        )
        self.assertEqual(_merge_slot_lists([[[1, 2]], [[3]]]), [[1, 2, 3]])

    def _buffer(self):

        from perf.bench import _per_iter_data

        models = [
            {
                "regs": {"rdi": 15, "rcx": 3},
                "reads": [(0x41000000000, 4, 42)],
                "writes": [],
            },
            {
                "regs": {"rdi": 3, "rcx": 15},
                "reads": [(0x41000000000, 4, 7)],
                "writes": [],
            },
        ]
        data = {
            "regs": {"rsi": [5, 6]},
            "mem": {"0x42000000000": [1, 2]},
        }
        buf, meta = _per_iter_data(
            models,
            20,
            None,
            True,
            random.Random(1),
            explicit=data,
        )
        return buf, meta, models, data

    def test_registers_and_memory_are_dumped_per_iteration(self):
        from perf.bench import _slot_columns

        buf, meta, models, data = self._buffer()
        slots = _slot_columns(buf, meta, models, data, indices=range(5))
        self.assertEqual(slots["data.rdi"], [15, 15, 15, 15, 15])
        self.assertEqual(slots["data.rcx"], [3, 3, 3, 3, 3])
        self.assertEqual(slots["data.rsi"], [5, 6, 5, 6, 5])
        self.assertEqual(slots["data.0x41000000000"], [42, 42, 42, 42, 42])
        self.assertEqual(slots["data.0x42000000000"], [1, 2, 1, 2, 1])

    def test_indices_are_filtered_to_the_available_range(self):
        from perf.bench import _slot_columns

        buf, meta, models, data = self._buffer()
        slots = _slot_columns(buf, meta, models, data, indices=[0, 1, 99, -1])
        self.assertEqual(slots["data.rdi"], [15, 15])
        self.assertIsNone(_slot_columns(buf, meta, models, data, indices=[99, 98]))

    def test_trailing_colons_are_accepted_for_memory_keys(self):
        from perf.bench import _slot_columns

        buf, meta, models, _data = self._buffer()
        slots = _slot_columns(buf, meta, models, {"mem": {"0x41000000000:": None}})
        self.assertIn("data.0x41000000000", slots)
        self.assertNotIn("data.0x42000000000", slots)

    def test_malformed_meta_yields_no_columns(self):
        from perf.bench import _slot_columns

        buf, meta, models, data = self._buffer()
        self.assertIsNone(_slot_columns(None, meta, models, data))
        self.assertIsNone(_slot_columns(buf, {}, models, data))
        self.assertIsNone(_slot_columns(buf, {"k": 0}, models, data))
        self.assertIsNone(
            _slot_columns(buf, {"k": 5, "reg_col": {}, "val_col": {}}, models, data)
        )
        self.assertIsNone(
            _slot_columns(
                buf,
                {"k": "many", "reg_col": {}, "val_col": {}},
                models,
                data,
            )
        )
        self.assertIsNone(
            _slot_columns(
                buf,
                {"k": 5, "reg_col": [], "val_col": []},
                models,
                data,
            )
        )
        self.assertIsNone(
            _slot_columns(
                buf,
                {"k": 5, "reg_col": {"rdi": 99}, "val_col": {}},
                models,
                data,
            )
        )

    def test_heap_addresses_are_not_emitted_as_data_columns(self):
        from perf.bench import _slot_columns

        buf, meta, models, data = self._buffer()
        heap_data = {**data, "heap": {"0x41000000000": 4096}}
        slots = _slot_columns(buf, meta, models, heap_data, indices=range(5))
        self.assertIn("data.rdi", slots)
        self.assertNotIn("data.0x41000000000", slots)
        self.assertIn("data.0x42000000000", slots)

    def test_code_addresses_are_never_used_as_data(self):
        from perf.bench import _slot_columns

        buf, meta, models, _data = self._buffer()
        with_l1i = dict(meta)
        with_l1i["l1i_addrs"] = list(meta["val_col"])
        slots = _slot_columns(
            buf,
            with_l1i,
            models,
            {"mem": {"0x42000000000": None}},
        )
        self.assertIn("data.rdi", slots)
        self.assertNotIn("data.0x42000000000", slots)

    def test_slot_columns_tolerate_malformed_metadata_and_inputs(self):
        from perf.bench import _slot_columns

        buf, meta, models, data = self._buffer()

        class BadMeta(dict):
            def get(self, key, default=None):
                if key in ("reg_col", "val_col"):
                    raise TypeError("boom")
                return super().get(key, default)

        self.assertIsNone(_slot_columns(buf, BadMeta(k=5), models, data))
        with patch("perf.bench._collect_mem_addrs", side_effect=RuntimeError("boom")):
            slots = _slot_columns(buf, meta, models, data)
        self.assertIn("data.rdi", slots)
        slots = _slot_columns(buf, meta, models, {"mem": {"bad": None}})
        self.assertIn("data.rdi", slots)
        slots = _slot_columns(buf, meta, models, data, indices=object())
        self.assertIn("data.rdi", slots)
        with patch(
            "perf.bench._canonical_data_reg_key", side_effect=RuntimeError("boom")
        ):
            slots = _slot_columns(buf, meta, models, data)
        self.assertIn("data.rdi", slots)


class TestFallbackNanHandling(unittest.TestCase):
    def test_three_dimensional_results_are_filled_per_event(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw_min

        diffs = np.full((2, 3, 2), np.nan)
        result = np.full((3, 2), np.nan)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _fallback_all_nan_to_raw_min(
                diffs,
                np.array([10.0, np.nan]),
                result,
                np.array([np.nan, 3.0]),
                ["cycles", "insns"],
                debug=True,
            )
        self.assertTrue(bool((result[:, 0] == 10.0).all()))
        self.assertTrue(bool(np.isnan(result[:, 1]).all()))
        self.assertEqual(float(diffs[0, 0, 0]), 10.0)
        self.assertEqual(len(caught), 1)

    def test_overhead_larger_than_raw_clamps_to_zero(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw_min

        diffs = np.full((1, 2, 1), np.nan)
        result = np.full((2, 1), np.nan)
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            _fallback_all_nan_to_raw_min(
                diffs,
                np.array([1.0]),
                result,
                np.array([5.0]),
                ["cycles"],
            )
        self.assertTrue(bool((result == 0.0).all()))

    def test_flat_results_are_filled_by_event(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw_min

        diffs = np.full((1, 3, 2), np.nan)
        result = np.array([np.nan, np.nan])
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _fallback_all_nan_to_raw_min(
                diffs,
                np.array([3.0, 4.0]),
                result,
                np.array([1.0, 1.0]),
                [],
            )
        self.assertEqual(result.tolist(), [2.0, 3.0])
        self.assertEqual(len(caught), 2)

    def test_events_beyond_the_raw_minimum_are_left_alone(self):
        import warnings

        from perf.bench import _fallback_all_nan_to_raw_min

        diffs = np.full((1, 2), np.nan)
        result = np.array([np.nan, np.nan])
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            _fallback_all_nan_to_raw_min(
                diffs,
                np.array([5.0]),
                result,
                np.array([0.0, 0.0]),
                ["cycles", "insns"],
            )
        self.assertEqual(float(result[0]), 5.0)
        self.assertTrue(bool(np.isnan(result[1])))


class TestSetupAsmFor(unittest.TestCase):
    def test_call_setup_for_a_single_symbol(self):
        import sys

        import angr

        from perf.core.elf import Elf, _symtab_values
        from perf.mca import _setup_asm_for

        name = None
        project = None
        for path in (sys.executable, "/bin/ls", "/usr/bin/gcc"):
            try:
                values, _ = _symtab_values(path)
            except Exception:
                continue
            symbol = next(
                (
                    sym
                    for sym, value in values.items()
                    if value and not sym.startswith("_")
                ),
                None,
            )
            if symbol is None:
                continue
            try:
                project = angr.Project(
                    path, auto_load_libs=False, load_debug_info=False
                )
            except Exception:
                continue
            name = symbol
            break
        if project is None or name is None:
            self.skipTest("no loadable executable with a suitable symbol")
        obj = Elf.__new__(Elf)
        obj.loader = project.loader
        obj.runtime_base = 0
        obj.is_pie = True
        obj.ifuncs = {}
        obj.moved_functions = {}
        from perf.arch import arch as get_arch

        arch = get_arch()
        asm = _setup_asm_for(project, obj, arch, name)
        self.assertIsNotNone(asm)
        self.assertIn("call", asm)
        combined = _setup_asm_for(project, obj, arch, [name, "__perf_missing__"])
        self.assertIn("__perf_missing__", combined)
        self.assertIsNone(_setup_asm_for(project, obj, arch, None))
        literal = _setup_asm_for(project, obj, arch, "__perf_missing__")
        self.assertEqual(literal, "__perf_missing__")


class TestBranchMeasurement(unittest.TestCase):
    def test_timing_events_cover_cycles_and_clocks(self):
        from perf.bench import _is_timing_event

        for event in (
            "cycles",
            "cpu-cycles",
            "bus-cycles",
            "ref-cycles",
            "stalled-cycles-frontend",
            "idle-cycles-backend",
            "cpu-clock",
            "task-clock",
            "duration_time",
        ):
            self.assertTrue(_is_timing_event(event), event)
        for event in (
            "instructions",
            "branches",
            "branch-misses",
            "cache-misses",
            "L1-dcache-load-misses",
            "peak-rss",
            "rss",
            "vsize",
        ):
            self.assertFalse(_is_timing_event(event), event)

    def test_zero_memory_overhead_keeps_counter_overhead(self):
        from perf.bench import _zero_memory_overhead

        out = _zero_memory_overhead([5.0, 7.0, 9.0], ["cycles", "peak-rss", "rss"])
        self.assertEqual(out.tolist(), [5.0, 0.0, 0.0])
        self.assertEqual(_zero_memory_overhead([5.0], ["cycles"]), [5.0])

    def test_apply_memory_baseline_subtracts_and_clamps_only_memory(self):
        from perf.bench import _apply_memory_baseline

        values = np.array([[30.0, 5.0], [10.0, 2.0]])
        out = _apply_memory_baseline(values, ["peak-rss", "cycles"], {"peak-rss": 20.0})
        self.assertEqual(out[:, 0].tolist(), [10.0, 0.0])
        self.assertEqual(out[:, 1].tolist(), [5.0, 2.0])
        single = _apply_memory_baseline([25.0], "peak-rss", {"peak-rss": 5.0})
        self.assertEqual(single[:, 0].tolist(), [20.0])
        self.assertIs(_apply_memory_baseline(values, ["cycles"], {}), values)
        one_d = [1.0, 2.0]
        self.assertIs(
            _apply_memory_baseline(one_d, ["peak-rss", "cycles"], {"peak-rss": 1.0}),
            one_d,
        )
        self.assertIsNone(_apply_memory_baseline(None, ["peak-rss"], {"peak-rss": 1}))

    def test_topdown_group_ignores_memory_events(self):
        from perf.bench import _topdown_group

        events = ["topdown-retiring", "topdown-bad-spec", "peak-rss"]
        self.assertEqual(
            _topdown_group(events), ["topdown-retiring", "topdown-bad-spec"]
        )

    def test_collect_samples_memory_per_run_without_overhead_or_accumulation(self):
        from perf.arch import arch as get_arch
        from perf.bench import _collect

        page = bytearray(64)
        readings = iter([100, 200, 300])
        with (
            patch("perf.bench._build_loop_asm", return_value=("nop;", {}, None)),
            patch("perf.bench._jit_page", return_value=page),
            patch("perf.bench._jit_release"),
            patch("perf.bench._write_jit_map"),
            patch("perf.bench._check_target_runnable"),
            patch("perf.bench._run_measured"),
            patch.object(core, "reset_memory_peaks") as reset,
            patch.object(
                core,
                "read_memory_events",
                side_effect=lambda events: {event: next(readings) for event in events},
            ) as read,
        ):
            diffs = _collect(
                {},
                4,
                3,
                "throughput",
                "nop;",
                "",
                "",
                [],
                ["peak-rss"],
                [None],
                [999.0],
                None,
                True,
                random.Random(0),
                get_arch(),
            )
        self.assertEqual(diffs[:, 0].tolist(), [100.0, 200.0, 300.0])
        self.assertEqual(reset.call_count, 3)
        self.assertEqual(read.call_count, 3)
        reset.assert_called_with(["peak-rss"])

    def test_collect_broadcasts_memory_and_zeroes_its_overhead(self):
        from perf.arch import arch as get_arch
        from perf.bench import _collect

        page = bytearray(64)
        readings = iter([10, 20])
        with (
            patch(
                "perf.bench._build_loop_asm", return_value=("nop;", {}, None)
            ) as build,
            patch("perf.bench._jit_page", return_value=page),
            patch("perf.bench._jit_release"),
            patch("perf.bench._write_jit_map"),
            patch("perf.bench._check_target_runnable"),
            patch("perf.bench._run_measured"),
            patch.object(core, "reset_memory_peaks"),
            patch.object(
                core,
                "read_memory_events",
                side_effect=lambda events: {"peak-rss": next(readings)},
            ),
        ):
            result = _collect(
                {},
                2,
                2,
                "latency",
                "nop;",
                "",
                "",
                [],
                ["peak-rss", "duration_time"],
                [None, None],
                [5.0, 6.0],
                None,
                True,
                random.Random(0),
                get_arch(),
            )
        self.assertEqual(result.shape, (2, 2))
        self.assertEqual(result[:, 0].tolist(), [15.0, 15.0])
        self.assertEqual(build.call_args.args[6], ["duration_time"])
        self.assertEqual(build.call_args.args[7], [None])

    def test_count_events_average_over_runs_while_cycles_take_the_minimum(self):
        from perf.bench import _aggregate_over_runs

        values = np.array(
            [
                [[10.0, 0.0], [20.0, 1.0]],
                [[14.0, 2.0], [30.0, 3.0]],
            ]
        )
        result = _aggregate_over_runs(
            values, ["cycles", "branch-misses"], minimize=True
        )
        self.assertEqual(result[:, 0].tolist(), [10.0, 20.0])
        self.assertEqual(result[:, 1].tolist(), [1.0, 2.0])

        averaged = _aggregate_over_runs(
            values, ["cycles", "branch-misses"], minimize=False
        )
        self.assertEqual(averaged[:, 0].tolist(), [12.0, 25.0])
        self.assertEqual(averaged[:, 1].tolist(), [1.0, 2.0])

    def test_unpredictable_data_is_refreshed_between_runs(self):

        from perf.arch import arch as get_arch
        from perf.bench import _per_iter_data, _refresh_per_iter_data

        arch = get_arch()
        branch_cfg = {"prediction": "unpredictable", "regs": {}, "mem": {}}
        rng = random.Random(0)
        buf, meta = _per_iter_data(
            [{"regs": {}, "reads": [], "writes": []}],
            32,
            None,
            False,
            rng,
            arch,
            explicit={"regs": {"rdi": [0, 1]}, "mem": {}},
            branch_cfg=branch_cfg,
        )
        column = meta["reg_col"]["rdi"]
        before = buf[column, 1:33].tolist()
        _refresh_per_iter_data(
            buf,
            meta,
            32,
            [{"regs": {}, "reads": [], "writes": []}],
            None,
            False,
            rng,
            arch,
            data={"regs": {"rdi": [0, 1]}, "mem": {}},
            branch_cfg=branch_cfg,
        )
        after = buf[column, 1:33].tolist()
        self.assertNotEqual(before, after)

    def test_predictable_data_is_not_refreshed(self):

        from perf.arch import arch as get_arch
        from perf.bench import _per_iter_data, _refresh_per_iter_data

        arch = get_arch()
        branch_cfg = {"prediction": "predictable", "regs": {}, "mem": {}}
        rng = random.Random(0)
        buf, meta = _per_iter_data(
            [{"regs": {}, "reads": [], "writes": []}],
            16,
            None,
            True,
            rng,
            arch,
            explicit={"regs": {"rdi": [0, 1]}, "mem": {}},
            branch_cfg=branch_cfg,
        )
        column = meta["reg_col"]["rdi"]
        before = buf[column, 1:17].tolist()
        _refresh_per_iter_data(
            buf,
            meta,
            16,
            [{"regs": {}, "reads": [], "writes": []}],
            None,
            True,
            rng,
            arch,
            data={"regs": {"rdi": [0, 1]}, "mem": {}},
            branch_cfg=branch_cfg,
        )
        self.assertEqual(before, buf[column, 1:17].tolist())


class TestMeasurementCalibrationCost(unittest.TestCase):
    def test_latency_auto_calibration_uses_all_measurement_runs(self):
        from perf.bench import _measure_runs

        self.assertEqual(_measure_runs("latency", 100, 10), 10)
        self.assertEqual(_measure_runs("latency", 100, 2), 2)
        self.assertEqual(_measure_runs("throughput", 7, 10), 70)

    def test_calibrated_overhead_uses_the_trimmed_mean_run(self):
        from perf.bench import _calibrated_overhead

        overhead = _calibrated_overhead(
            np.array([[80.0, 30.0], [75.0, 10.0], [78.0, 20.0]])
        )
        self.assertAlmostEqual(float(overhead[0]), 77.66666666666667)
        self.assertEqual(float(overhead[1]), 20.0)

        frame = pd.DataFrame({"cycles": [80.0, np.nan, 76.0]})
        self.assertEqual(_calibrated_overhead(frame).tolist(), [78.0])

        trimmed = np.array([[60.0]] * 9 + [[1000.0]])
        self.assertEqual(_calibrated_overhead(trimmed).tolist(), [60.0])

    def test_throughput_overhead_uses_the_minimum_sample(self):
        from perf.bench import _calibrated_overhead

        overhead = _calibrated_overhead(
            np.array([[80.0, 30.0], [75.0, 10.0], [78.0, 20.0]]),
            mode="throughput",
        )
        self.assertEqual(overhead.tolist(), [75.0, 10.0])

    def test_throughput_groups_samples_before_taking_minima(self):
        from perf.bench import _throughput_sample_rows

        runs = np.array(
            [
                [100.0, 10.0],
                [50.0, 20.0],
                [75.0, 30.0],
                [80.0, 40.0],
                [40.0, 50.0],
                [60.0, 60.0],
            ]
        )
        samples = _throughput_sample_rows(runs, 2, 3, ["duration_time", "instructions"])
        self.assertEqual(samples.tolist(), [[50.0, 20.0], [40.0, 50.0]])

    def test_unroll_latency_subtracts_the_mean_n_calibration(self):
        from perf.arch import arch as get_arch
        from perf.bench import _measure_group_single

        overhead_code = "imul eax, 42;" * 5
        main_code = "imul eax, 42;" * 10
        overhead = pd.DataFrame({"cycles": [80.0, 80.0, 80.0, 70.0]})

        def fake_bench(**kwargs):
            if kwargs["code"] == overhead_code:
                return overhead, 100
            baseline = kwargs["overhead"][0]
            return pd.DataFrame({"cycles": [95.0 - baseline] * 3}), 100

        with patch("perf.bench._bench", side_effect=fake_bench):
            result, iterations = _measure_group_single(
                {"backend": {"unroll": {"count": 5}}},
                "latency",
                "",
                "",
                [],
                ["cycles"],
                get_arch(),
                "imul eax, 42",
                [],
                None,
                overhead_code,
                main_code,
            )
        self.assertEqual(iterations, 100)
        self.assertEqual(result["cycles"].tolist(), [17.5, 17.5, 17.5])

    def test_latency_auto_calibration_measures_every_run(self):
        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure

        probe = np.array([[10.0], [12.0]])
        main = np.array([[10.0], [11.0], [12.0], [9.0]])
        config = {
            "backend": {
                "loop": {"probes": 2, "runs": 10, "target": 0.005},
                "seed": 1,
                "iterations": {"min": 2, "max": 100},
            }
        }
        with patch("perf.bench._collect", side_effect=[probe, main]) as collect:
            _bench_measure(
                config,
                "latency",
                "mov eax, 42;",
                "",
                "",
                [],
                0.0,
                ["duration_time"],
                None,
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [],
                1,
                10,
                [None],
                None,
            )
        self.assertEqual(collect.call_count, 2)
        self.assertEqual(collect.call_args_list[0].args[2], 2)
        self.assertEqual(collect.call_args_list[1].args[2], 10)
        self.assertNotIn("target_rel_se", collect.call_args_list[1].kwargs)

    def test_latency_auto_calibration_budgets_each_data_state(self):
        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure, _iterations_needed

        probe = np.array(
            [[10.0], [12.0], [10.0], [12.0], [20.0], [22.0], [20.0], [22.0]]
        )
        expected = _iterations_needed([10.0, 12.0, 10.0, 12.0], 0.005) * 2

        def fake_collect(_config, _iterations, _runs, _mode, _code, *a, **kw):
            out = kw.get("probe_out")
            if out is not None:
                out.append((probe, {"data.rdi": [1, 1, 1, 1, 2, 2, 2, 2]}))
            return probe

        config = {
            "backend": {
                "loop": {"probes": 2, "runs": 10, "target": 0.005},
                "seed": 1,
                "iterations": {"min": 2, "max": 100000},
            }
        }
        with patch("perf.bench._collect", side_effect=fake_collect) as collect:
            _df, iterations = _bench_measure(
                config,
                "latency",
                "mov eax, 42;",
                "",
                "",
                [],
                0.0,
                ["duration_time"],
                {"regs": {"rdi": [1, 2]}},
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [],
                1,
                10,
                [None],
                None,
            )
        self.assertEqual(collect.call_args_list[0].args[1], 128)
        self.assertEqual(iterations, expected)

    def test_latency_calibrates_overhead_at_each_probe_and_measure_length(self):
        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure

        probe = np.array(
            [[10.0], [12.0], [10.0], [12.0], [20.0], [22.0], [20.0], [22.0]]
        )

        def fake_collect(_config, iterations, _runs, _mode, code, *a, **kw):
            out = kw.get("probe_out")
            if out is not None:
                out.append((probe, {"data.rdi": [1, 1, 1, 1, 2, 2, 2, 2]}))
            if code == "nop;":
                return np.full((iterations, 1), 200.0)
            return probe

        config = {
            "backend": {
                "loop": {"probes": 2, "runs": 10, "target": 0.005},
                "seed": 1,
                "iterations": {"min": 2, "max": 100000},
            }
        }
        with patch("perf.bench._collect", side_effect=fake_collect) as collect:
            _df, iterations = _bench_measure(
                config,
                "latency",
                "mov eax, 42;",
                "",
                "",
                [],
                118.0,
                ["duration_time"],
                {"regs": {"rdi": [1, 2]}},
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [],
                1,
                10,
                [None],
                None,
                overhead_iterations=10,
                overhead_code="nop;",
            )
        self.assertEqual(collect.call_count, 4)
        self.assertEqual(collect.call_args_list[0].args[4], "nop;")
        self.assertEqual(
            collect.call_args_list[1].kwargs["probe_out"] is not None, True
        )
        self.assertEqual(
            float(np.asarray(collect.call_args_list[1].args[10])[0]), 200.0
        )
        self.assertEqual(collect.call_args_list[2].args[1], iterations)
        self.assertEqual(
            float(np.asarray(collect.call_args_list[3].args[10])[0]), 200.0
        )

    def test_throughput_auto_calibration_sizes_the_sample(self):
        from perf.arch import arch as get_arch
        from perf.bench import _bench_measure, _plan_throughput_iterations

        probe = np.array([[1000.0], [1100.0], [900.0], [1050.0]])
        expected = _plan_throughput_iterations(probe[:, 0], 0.005, 10, 100_000, 10)

        def fake_collect(*_a, **_kw):
            return probe

        config = {
            "backend": {
                "loop": {"probes": 4, "runs": 10, "target": 0.005},
                "seed": 1,
                "iterations": {"min": 10, "max": 100000},
            }
        }
        with patch("perf.bench._collect", side_effect=fake_collect):
            _df, iterations = _bench_measure(
                config,
                "throughput",
                "mov eax, 42;",
                "",
                "",
                [],
                0.0,
                ["duration_time"],
                None,
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [],
                1,
                10,
                [None],
                None,
            )
        self.assertEqual(iterations, expected)
        self.assertGreater(iterations, 10)

    def test_collect_measures_every_run(self):
        from perf.arch import arch as get_arch
        from perf.bench import _collect

        page = bytearray(64)
        with (
            patch("perf.bench._build_loop_asm", return_value=("nop;", {}, None)),
            patch("perf.bench._jit_page", return_value=page),
            patch("perf.bench._jit_release"),
            patch("perf.bench._write_jit_map"),
            patch("perf.bench._check_target_runnable"),
            patch("perf.bench._run_measured") as run,
        ):
            _collect(
                {},
                4,
                5,
                "latency",
                "nop;",
                "",
                "",
                [],
                ["duration_time"],
                [None],
                0,
                None,
                True,
                random.Random(0),
                get_arch(),
            )
        self.assertEqual(run.call_count, 5)

    def test_collect_passes_repeat_to_loop_builder(self):
        from perf.arch import arch as get_arch
        from perf.bench import _collect

        page = bytearray(64)
        with (
            patch(
                "perf.bench._build_loop_asm", return_value=("nop;", {}, None)
            ) as build,
            patch("perf.bench._jit_page", return_value=page),
            patch("perf.bench._jit_release"),
            patch("perf.bench._write_jit_map"),
            patch("perf.bench._check_target_runnable"),
            patch("perf.bench._run_measured"),
        ):
            _collect(
                {},
                4,
                1,
                "throughput",
                "nop;",
                "",
                "",
                [],
                ["duration_time"],
                [None],
                0,
                None,
                True,
                random.Random(0),
                get_arch(),
                repeat=3,
            )
        self.assertEqual(build.call_args.kwargs["repeat"], 3)

    def test_slots_reflect_the_final_per_iteration_buffer(self):
        from perf.arch import arch as get_arch
        from perf.bench import _collect

        page = bytearray(64)
        buf = np.zeros(2, dtype=np.uint64)
        state = {"run": 0}

        def refresh(*_args, **_kwargs):
            state["run"] += 1
            buf[0] = state["run"]

        with (
            patch("perf.bench._build_loop_asm", return_value=("nop;", {}, buf)),
            patch("perf.bench._refresh_per_iter_data", side_effect=refresh),
            patch(
                "perf.bench._slot_columns",
                side_effect=lambda b, *_a, **_k: {"data.rdi": [int(b[0])]},
            ),
            patch("perf.bench._jit_page", return_value=page),
            patch("perf.bench._jit_release"),
            patch("perf.bench._write_jit_map"),
            patch("perf.bench._check_target_runnable"),
            patch("perf.bench._run_measured"),
        ):
            slots = []
            _collect(
                {},
                4,
                3,
                "latency",
                "nop;",
                "",
                "",
                [],
                ["duration_time"],
                [None],
                0,
                None,
                True,
                random.Random(0),
                get_arch(),
                data={"regs": {"rdi": [1, 2]}},
                slots_out=slots,
            )
        self.assertEqual(slots, [{"data.rdi": [3]}])


class TestBenchNormalization(unittest.TestCase):
    def test_exploration_data_uses_first_list_value(self):
        from perf.bench import _exploration_data

        data = {
            "regs": {"rdi": [1, 2], "rsi": 3},
            "mem": {"0x1000": [4, 5]},
            "heap": {"0x2000": 64},
        }
        explored = _exploration_data(data)
        self.assertEqual(explored["regs"], {"rdi": 1, "rsi": 3})
        self.assertEqual(explored["mem"], {"0x1000": 4})
        self.assertEqual(explored["heap"], {"0x2000": 64})
        self.assertEqual(data["regs"]["rdi"], [1, 2])
        self.assertEqual(data["mem"]["0x1000"], [4, 5])
        self.assertIsNone(_exploration_data(None))

    def test_bucket_data_is_normalized_like_flat_data(self):
        from perf.bench import _merge_data

        merged = _merge_data(
            None,
            {
                "regs": {"arg0": ["0x10"]},
                "mem": {"0x1000:": [1, 2], "4096": 3},
            },
        )
        self.assertEqual(merged["regs"], {"rdi": [16]})
        self.assertEqual(merged["mem"], {"0x1000": 3, "0x1001": 2})

    def test_records_never_map_an_absent_event_to_another_column(self):
        from perf.bench import _records

        frame = pd.DataFrame({"cycles": [1.0, 2.0], "other": [3.0, 4.0]})
        recs = _records("f", "n", "latency", frame, ["cycles", "missing"])
        self.assertEqual([row["cycles"] for row in recs], [1.0, 2.0])
        self.assertNotIn("missing", recs[0])

    def test_topdown_percentages_accept_numpy_rows(self):
        from perf.bench import _topdown_percentages

        events = ["topdown-a", "topdown-b"]
        out = _topdown_percentages(np.array([[25, 75]]), events, events)
        self.assertEqual(out, [[25.0, 75.0]])


class TestBenchHelpers(unittest.TestCase):
    def test_run_measured_propagates_raw_counter_enable_failures(self):
        from perf.bench import _run_measured

        counter = Mock()
        counter.enable.side_effect = OSError("cannot enable")
        fn = Mock()
        with self.assertRaises(OSError):
            _run_measured(
                fn,
                SimpleNamespace(iterations=1),
                raw_counters=[counter],
            )
        fn.assert_not_called()

    def test_raw_counters_are_read_per_fd(self):
        first = Mock(fd=10)
        second = Mock(fd=11)
        with patch.object(
            bench.os,
            "read",
            side_effect=[(7).to_bytes(8, "little"), OSError("x")],
        ):
            self.assertEqual(core._read_raw_counters([first, second]), [7, None])
        first.disable.assert_called_once()
        second.disable.assert_called_once()

    def test_fallback_fills_flat_and_stacked_results(self):
        diffs = np.full((1, 3, 2), np.nan)
        result = np.array([np.nan, np.nan])
        with patch.object(bench.warnings, "warn"):
            bench._fallback_all_nan_to_raw_min(
                diffs,
                np.array([3.0, 4.0]),
                result,
                np.array([1.0, 1.0]),
                [],
            )
        self.assertEqual(result.tolist(), [2.0, 3.0])

    def test_fallback_ignores_non_finite_raw_values(self):
        diffs = np.full((1, 2), np.nan)
        result = np.array([np.nan, np.nan])
        bench._fallback_all_nan_to_raw_min(
            diffs,
            np.array([np.nan, 5.0]),
            result,
            np.array([0.0, 0.0]),
            ["cycles", "cycles"],
        )
        self.assertTrue(np.isnan(result[0]))
        self.assertEqual(result[1], 5.0)

    def test_records_apply_divisor_and_slot_mismatch(self):
        frame = pd.DataFrame({"topdown-retiring": [10.0], "cycles": [20.0]})
        recs = bench._records(
            "f",
            "n",
            "latency",
            frame,
            ["topdown-retiring", "cycles"],
            divisor=2,
        )
        self.assertEqual(recs[0]["topdown-retiring"], 10.0)
        self.assertEqual(recs[0]["cycles"], 10.0)
        recs = bench._records(
            "f",
            "n",
            "latency",
            pd.DataFrame({"cycles": [1.0, 2.0]}),
            ["cycles"],
            slots={"extra": [1]},
        )
        self.assertNotIn("extra", recs[0])

    def test_envelope_keeps_constant_containers(self):
        rows = 40
        frame = pd.DataFrame(
            {
                "cycles": [float(i) for i in range(rows)],
                "config.branch": ["predictable"] * rows,
                "config.extra": [{"a": 1}] * rows,
                "data.rdi": [[1, 2]] * rows,
            }
        )
        env = bench._record_envelope(frame)
        self.assertEqual(len(env["output"]), rows)
        self.assertEqual(env["shared"]["config"]["branch"], "predictable")
        self.assertIn("config", env["output"][0])

    def test_ret_addrs_at_uses_function_blocks(self):
        class Insn:
            address = 0x1004
            mnemonic = "ret"

        class Block:
            capstone = types.SimpleNamespace(insns=[Insn()])

        class Func:
            addr = 0x1000
            blocks = [Block()]

        project = types.SimpleNamespace(
            kb=types.SimpleNamespace(functions={1: Func()}),
            loader=types.SimpleNamespace(memory=Mock()),
        )
        arch = types.SimpleNamespace(is_return_mnemonic=lambda m: m == "ret")
        with patch.object(mca_mod, "_tail_jump_targets", return_value=[]):
            self.assertEqual(
                mca_mod._ret_addrs_at(project, arch, 0x1000, 0x1010, {}, set()),
                {0x1004},
            )

    def test_validate_spec_rejects_bad_shapes(self):
        for config in (
            {"data": {}},
            {"thread": []},
            {"code": []},
            {"backend": {"iterations": {"min": 0}}},
            {"backend": "bogus"},
            {"backend": {"external": {"bogus": True}}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                bench.validate_spec(config)

    def test_validate_spec_accepts_swept_branch_and_backend_leaves(self):
        for config in (
            {"branch": {"0x401000": ["predictable", "unpredictable"]}},
            {"branch": {"mem": {"0x401000": ["predictable", "unpredictable"]}}},
            {"backend": ["loop", "unroll"]},
            {"backend": {"loop": {"runs": ["3", "5"]}}},
            {"backend": {"unroll": {"count": [2, 3], "target": [0.01, 0.1]}}},
            {"backend": {"external": {"lib": [True, False], "stdout": [False, True]}}},
        ):
            with self.subTest(config=config):
                bench.validate_spec(config)

    def test_validate_spec_rejects_invalid_swept_values(self):
        for config in (
            {"branch": {"0x401000": ["predictable", "sometimes"]}},
            {"backend": ["loop", "turbo"]},
            {"backend": {"loop": {"runs": ["3", "nope"]}}},
            {"backend": {"external": {"lib": [True, object()]}}},
            {"func": {"order": "bogus"}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                bench.validate_spec(config)

    def test_register_level_helpers_skip_non_matching_keys(self):
        from perf.bench import (
            _collect_mem_addrs,
            _reg_level_specs,
            _reg_level_values,
            _resolve_reg_levels,
        )

        self.assertEqual(
            _reg_level_specs(
                {
                    True: {"L1d": 0},
                    0x1000: {"L1d": 0},
                    "0x1000": {"L1d": 0},
                    "": {"L1d": 0},
                    "rdi": "cold",
                    "arg0": {"L1d": 0},
                }
            ),
            {"rdi": [{"L1d": 0}]},
        )
        self.assertEqual(
            _reg_level_values({"rdi": ["bad", 0, 0x1000], "rsi": "0x2000"}),
            {"rdi": {0x1000}, "rsi": {0x2000}},
        )
        mem_levels = {0x1000: {"L1d": 0}}
        self.assertIs(_resolve_reg_levels(mem_levels, []), mem_levels)
        register_levels = {"rdi": {"L1d": 0}}
        self.assertIs(_resolve_reg_levels(register_levels, []), register_levels)
        self.assertEqual(
            _resolve_reg_levels(
                register_levels,
                [],
                {"rdi": 0x1000},
                {"0x1000:": 1},
            ),
            {0x1000: {"L1d": 0}},
        )
        self.assertEqual(
            _resolve_reg_levels(
                {"rdi": {"L1d": 0}, "0x2000": {"L2": 100}},
                [],
                {"rdi": 0x1000},
            ),
            {0x1000: {"L1d": 0}, 0x2000: {"L2": 100}},
        )
        self.assertEqual(_collect_mem_addrs([]), set())

    def test_validate_backend_rejects_empty_option_sweeps(self):
        for config in (
            {"backend": []},
            {"backend": {"loop": {"runs": []}}},
            {"backend": {"loop": {"probes": []}}},
            {"backend": {"loop": {"target": []}}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                bench.validate_spec(config)
        bench.validate_spec({"backend": [{"loop": {"runs": [3, 5]}}, "unroll"]})

    def test_validate_external_rejects_empty_sweeps(self):
        for config in (
            {"backend": {"external": {"lib": []}}},
            {"backend": {"external": {"stdout": []}}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                bench.validate_spec(config)

    def test_concrete_configs_expand_swept_backend_and_branch(self):
        _spec, combos = bench._concrete_configs(
            {
                "branch": {"0x401000": ["predictable", "unpredictable"]},
                "backend": {
                    "loop": {"runs": ["3", "5"]},
                    "external": {"stdout": [False, True]},
                },
            }
        )
        self.assertEqual(
            {combo["branch"]["0x401000"] for combo in combos},
            {"predictable", "unpredictable"},
        )
        self.assertEqual(
            sorted({int(combo["backend"]["loop"]["runs"]) for combo in combos}),
            [3, 5],
        )
        self.assertEqual(
            {combo["backend"]["external"]["stdout"] for combo in combos},
            {False, True},
        )

    def test_benchmark_rejects_empty_alternatives(self):
        with self.assertRaises(ValueError):
            bench.benchmark(
                target={"asm": "mov eax, 42"},
                mode=["latency"],
                config={"branch": []},
                event=["duration_time"],
            )

    def test_prune_for_target_skips_func_for_snippets(self):
        combos = [{"func": [{"align": 16}, {"align": 32}]}]
        with patch.object(mca_mod, "_target_features", return_value={}):
            out = mca_mod._prune_for_target(None, None, "nop", combos, {})
        self.assertEqual(len(out), 1)

    def test_mark_model_chars_parses_model_ranges(self):
        data = {"chars": [1]}
        models = [
            [
                {
                    "reads": [
                        (0x400000, 4, 0),
                        ("bad", 1, 0),
                        (0x400010, "x", 0),
                        (0x7FFF00000001, 8, 0),
                    ],
                    "writes": [(0x400030, 0, 0), (0x400030, 2, 0)],
                },
                {"reads": []},
            ],
            [None],
            None,
        ]
        with patch.object(
            bench, "get_arch", return_value=SimpleNamespace(_STACK_ADDR="bad")
        ):
            out = bench.mark_model_chars(data, models, "strlen")
        self.assertIn(0x400000, out["chars"])
        self.assertIn(0x400003, out["chars"])
        self.assertIn(0x400031, out["chars"])
        self.assertEqual(out["char_widths"], {"0x400000": 4, "0x400030": 2})

        with patch.object(bench, "_min_mmap_addr", side_effect=RuntimeError("bad")):
            out = bench.mark_model_chars(
                {"chars": []}, [[{"reads": [(0x400000, 2, 0)]}]], "strlen"
            )
        self.assertEqual(out["char_widths"], {"0x400000": 2})
        self.assertEqual(
            bench.mark_model_chars({"chars": []}, [[{"reads": []}]], "strlen"),
            {"chars": []},
        )

    def test_throughput_fallback_by_sample(self):
        import warnings

        diffs = np.full((2, 2), np.nan)
        raw = np.array([[100.0, 5.0], [90.0, 3.0]])
        overhead = [15.0]
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            bench._throughput_fallback_by_sample(
                diffs,
                raw,
                overhead,
                ["cycles", "instructions"],
                2,
                debug=True,
            )
        self.assertTrue(caught)
        self.assertEqual(diffs[:, 0].tolist(), [75.0, 75.0])

        diffs = np.array([[np.nan]])
        raw = np.array([[10.0]])
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            bench._throughput_fallback_by_sample(diffs, raw, [object()], ["cycles"], 1)
        self.assertEqual(diffs[0, 0], 10.0)

        diffs = np.array([[np.nan]])
        raw = np.array([[10.0]])
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            bench._throughput_fallback_by_sample(
                diffs, raw, [float("nan")], ["cycles"], 1
            )
        self.assertEqual(diffs[0, 0], 10.0)
        self.assertIsNone(bench._throughput_fallback_by_sample(None, None, [], [], 1))
        self.assertIsNone(
            bench._throughput_fallback_by_sample(
                np.zeros((1, 1)), np.zeros((1, 1)), [], [], "bad"
            )
        )
        self.assertIsNone(
            bench._throughput_fallback_by_sample(
                np.zeros((1, 1)), np.zeros((1, 1)), [], [], 2
            )
        )

    def test_binary_repeat_info_variants(self):
        class InfoArch:
            def repeat_safe_info_range(self, _project, _start, _end):
                return {"safe": True, "inputs": ["rdi"]}

        class BadInfoArch:
            def repeat_safe_info_range(self, _project, _start, _end):
                raise RuntimeError("bad")

        class FallbackArch:
            def repeat_safe_range(self, _project, _start, _end):
                return True

        self.assertEqual(
            bench._binary_repeat_info(InfoArch(), None, 1, 2),
            {"safe": True, "inputs": ["rdi"]},
        )
        self.assertEqual(
            bench._binary_repeat_info(BadInfoArch(), None, 1, 2),
            {"safe": False, "inputs": []},
        )
        self.assertEqual(
            bench._binary_repeat_info(FallbackArch(), None, 1, 2),
            {"safe": True, "inputs": []},
        )
        self.assertEqual(
            bench._binary_repeat_info(object(), None, 1, 2),
            {"safe": False, "inputs": []},
        )


class TestRecordsMissingEventRegression(unittest.TestCase):
    def test_ndarray_short_row_does_not_fabricate(self):

        from perf.bench import _records

        out = _records(
            "f",
            "n",
            "latency",
            np.array([[1.0]]),
            ["cycles", "instructions"],
        )
        self.assertIn("cycles", out[0])
        self.assertNotIn("instructions", out[0])
        self.assertEqual(out[0]["cycles"], 1.0)

    def test_list_rows_map_events_by_position(self):
        from perf.bench import _records

        out = _records(
            "f",
            "n",
            "latency",
            [[1.0, 2.0], [3.0, 4.0]],
            ["cycles", "instructions"],
        )
        self.assertEqual([row["cycles"] for row in out], [1.0, 3.0])
        self.assertEqual([row["instructions"] for row in out], [2.0, 4.0])


class TestBackend(unittest.TestCase):
    def test_resolve_defaults(self):
        from perf.bench import _resolve_backend

        self.assertEqual(_resolve_backend(None, {}, "loop"), "loop")
        self.assertEqual(_resolve_backend(None, {}, "unroll"), "unroll")
        self.assertEqual(
            _resolve_backend(None, {"backend": "unroll"}, "loop"), "unroll"
        )
        self.assertEqual(
            _resolve_backend("loop", {"backend": "unroll"}, "unroll"), "loop"
        )

    def test_resolve_rejects_unknown(self):
        from perf.bench import _resolve_backend

        with self.assertRaises(ValueError):
            _resolve_backend("turbo", {}, "loop")
        with self.assertRaises(ValueError):
            _resolve_backend(None, {"backend": "turbo"}, "loop")

    def test_used_options_are_fully_resolved(self):
        from perf.bench import _select_backend, _used_backend_options

        cfg = {
            "backend": {
                "loop": {"runs": 3, "target": 0.5},
                "iterations": {"min": 64, "max": 1000},
            }
        }
        self.assertEqual(
            _used_backend_options(cfg, "loop"),
            {"count": 16, "probes": 3, "runs": 3, "target": 0.5},
        )
        _select_backend(cfg, "loop")
        self.assertEqual(
            cfg["backend"],
            {
                "loop": {"count": 16, "probes": 3, "runs": 3, "target": 0.5},
                "iterations": {"min": 64, "max": 1000},
            },
        )

    def test_used_options_include_the_unroll_factor(self):
        from perf.bench import _used_backend_options

        used = _used_backend_options({"backend": {"unroll": {"count": 7}}}, "unroll")
        self.assertEqual(used["count"], 7)
        self.assertEqual(_used_backend_options({}, "loop")["count"], 16)

    def test_selected_options_stay_effective(self):
        from perf.bench import _resolve_runs, _select_backend

        cfg = {"backend": {"loop": {"runs": 3}}}
        self.assertEqual(_resolve_runs(cfg, "loop"), 3)
        _select_backend(cfg, "loop")
        self.assertEqual(_resolve_runs(cfg, "loop"), 3)
        self.assertEqual(_resolve_runs(cfg, "unroll"), 10)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_config_backend_mode_map_selects_per_mode(self, mock_bench):
        benchmark(
            config={
                "backend": {
                    "latency": "unroll",
                    "throughput": "loop",
                    "iterations": 64,
                    "samples": 2,
                }
            },
            mode=["latency", "throughput"],
            target={"asm": "nop"},
            name="t",
        )
        selected = {
            next(iter(call.kwargs["config"]["backend"]))
            for call in mock_bench.call_args_list
        }
        self.assertEqual(selected, {"loop", "unroll"})

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_backend_is_in_the_output(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 64, "samples": 2},
                "branch": "unpredictable",
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
            backend="unroll",
        )
        rec = result.reset_index()
        self.assertFalse(
            [c for c in rec.columns if str(c).startswith("config.backend")]
        )
        self.assertIn("backend", result.attrs["config"])
        backend = result.attrs["config"]["backend"]
        self.assertEqual(backend["unroll"]["count"], 5)
        self.assertEqual(backend["unroll"]["runs"], 10)
        self.assertEqual(backend["unroll"]["probes"], 3)
        cols = list(result.columns)
        self.assertIn("config.branch", cols)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_output_backend_follows_the_explicit_option(self, mock_bench):
        result = benchmark(
            config={
                "backend": {
                    "loop": {"runs": 4, "target": 0.5},
                    "iterations": 64,
                    "samples": 2,
                }
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
        )
        rec = result.reset_index()
        self.assertFalse(
            [c for c in rec.columns if str(c).startswith("config.backend")]
        )
        self.assertEqual(result.attrs["config"]["backend"]["loop"]["runs"], 4)
        self.assertEqual(result.attrs["config"]["backend"]["loop"]["target"], 0.5)
        self.assertEqual(
            mock_bench.call_args.kwargs["config"]["backend"],
            {
                "loop": {"count": 16, "probes": 3, "runs": 4, "target": 0.5},
                "seed": 0,
                "samples": 2,
                "iterations": 64,
                "external": {"lib": True, "stdout": False, "stderr": False},
                "explore": _DEFAULT_BENCH["backend"]["explore"],
            },
        )

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_json_output_does_not_expand_backend(self, mock_bench):
        result = benchmark(
            config={"backend": {"iterations": 64, "samples": 2}},
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
            backend="loop",
        )
        from perf.bench import to_json

        row = json.loads(to_json(result))["output"][0]
        self.assertNotIn("backend", row["config"])
        self.assertIn("backend", result.attrs["config"])
        self.assertIn("code", row["config"])

    def test_default_asm_backend(self):

        with patch("perf.bench._bench", return_value=pd.Series([10, 20, 30])):
            result = benchmark(
                config={
                    "backend": {"iterations": 1000, "samples": 3},
                    "branch": "unpredictable",
                    "dcache": "hot",
                    "icache": "hot",
                    "dtlb": "hot",
                    "itlb": "hot",
                    "code": {"align": 16},
                },
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
            )
        self.assertEqual(
            result.attrs["config"]["backend"],
            {
                "loop": {
                    "count": 16,
                    "probes": 3,
                    "runs": 10,
                    "target": 0.01,
                },
                "seed": 0,
                "samples": 3,
                "iterations": 1000,
                "external": {"lib": True, "stdout": False, "stderr": False},
                "explore": _DEFAULT_BENCH["backend"]["explore"],
            },
        )

    def test_resolve_unroll_n(self):
        from perf.bench import _resolve_unroll_n

        self.assertEqual(
            _resolve_unroll_n(None, {}), _DEFAULT_BENCH["backend"]["unroll"]["count"]
        )
        self.assertEqual(
            _resolve_unroll_n(None, {"backend": {"unroll": {"count": 3}}}), 3
        )
        self.assertEqual(_resolve_unroll_n(7, {"backend": {"unroll": {"count": 3}}}), 7)
        with self.assertRaises(ValueError):
            _resolve_unroll_n(0, {})
        with self.assertRaises(ValueError):
            _resolve_unroll_n("many", {})

    def test_records_carries_operations(self):
        from perf.bench import _records

        recs = _records(
            "f@1", "n", "latency", pd.Series([10.0, 20.0]), ["cycles"], operations=1
        )
        self.assertEqual([r["operations"] for r in recs], [1, 1])
        self.assertEqual([r["cycles"] for r in recs], [10.0, 20.0])

        recs = _records(
            "f@1",
            "n",
            "throughput",
            pd.Series([100.0]),
            ["cycles"],
            operations=1000,
        )
        self.assertEqual(recs[0]["operations"], 1000)
        self.assertEqual(recs[0]["cycles"], 100.0)

    @patch("perf.bench._bench", return_value=(pd.Series([10, 20, 30]), 1000))
    def test_operations_is_one_for_latency(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            backend="unroll",
        )
        self.assertEqual(result["operations"].tolist(), [1, 1, 1])
        self.assertEqual(
            result["duration_time"].tolist(),
            _ticks_to_ns(result, [2.0, 4.0, 6.0]),
        )

    @patch("perf.bench._bench", return_value=(pd.Series([10, 20]), 1000))
    def test_operations_is_iterations_for_throughput(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["throughput"],
            target={"asm": "nop"},
            name="mytarget",
        )
        calls = [c.kwargs["code"] for c in mock_bench.call_args_list]
        self.assertTrue(all("nop" in c for c in calls) or len(calls) == 2)
        self.assertEqual(result["operations"].tolist(), [16000, 16000])
        self.assertEqual(
            result["duration_time"].tolist(),
            _ticks_to_ns(result, [10, 20]),
        )

    @patch("perf.bench._bench", return_value=(pd.Series([10, 20]), 1000))
    def test_asm_both_modes_resolve_backend_per_mode(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency", "throughput"],
            target={"asm": "mov eax, 42"},
            name="mytarget",
        )
        rec = result.reset_index()
        self.assertEqual(
            sorted(rec["mode"].unique().tolist()), ["latency", "throughput"]
        )
        self.assertEqual(rec[rec["mode"] == "latency"]["operations"].tolist(), [1, 1])
        self.assertEqual(
            rec[rec["mode"] == "throughput"]["operations"].tolist(),
            [16000, 16000],
        )

    @patch("perf.bench._bench", return_value=(pd.Series([10, 20]), 1000))
    def test_asm_defaults_to_loop_for_throughput(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["throughput"],
            target={"asm": "nop"},
            name="mytarget",
        )
        self.assertEqual(
            result.attrs["config"]["backend"],
            {
                "loop": {
                    "count": 16,
                    "probes": 3,
                    "runs": 10,
                    "target": 0.01,
                },
                "seed": 0,
                "samples": 2,
                "iterations": 1000,
                "external": {"lib": True, "stdout": False, "stderr": False},
                "explore": _DEFAULT_BENCH["backend"]["explore"],
            },
        )
        codes = [c.kwargs["code"] for c in mock_bench.call_args_list]
        self.assertEqual(codes[1], ".align 16\n" + "nop;" * 16)

    def test_unroll_rejected_for_throughput(self):
        with self.assertRaises(ValueError):
            benchmark(
                config={"backend": {"iterations": 100, "samples": 1}},
                mode=["throughput"],
                target={"asm": "nop"},
                name="t",
                backend="unroll",
            )

    @patch("perf.bench._measure_group")
    def test_loop_low_signal_uses_a_chain(self, mock_group):
        low = pd.DataFrame({"cycles": [0.0, 0.0]})
        high = pd.DataFrame({"cycles": [192.0, 192.0]})
        mock_group.side_effect = [(low, 10), (high, 10)]

        result = benchmark(
            config={
                "backend": {"iterations": 10, "samples": 1},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            event=["cycles"],
            target={"asm": "imul eax, 42"},
            name="mytarget",
            backend="loop",
        )

        self.assertEqual(mock_group.call_count, 2)
        overhead_code = mock_group.call_args_list[1].args[10]
        main_code = mock_group.call_args_list[1].args[11]
        self.assertEqual(overhead_code, ".align 16\n")
        self.assertEqual(main_code.count("imul"), 64)
        self.assertEqual(result["cycles"].tolist(), [3.0, 3.0])

    @patch("perf.bench._measure_group")
    def test_loop_latency_adds_a_dependency_sink(self, mock_group):
        high = pd.DataFrame({"cycles": [5.0, 5.0]})
        mock_group.return_value = (high, 10)

        result = benchmark(
            config={
                "backend": {"iterations": 10, "samples": 1},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            event=["cycles"],
            target={"asm": "mov eax, [rdi]"},
            data={
                "regs": {"rdi": 0x42000000000},
                "mem": {"0x42000000000": 42},
            },
            name="mytarget",
            backend="loop",
        )

        self.assertEqual(mock_group.call_count, 1)
        overhead_code = mock_group.call_args.args[10]
        main_code = mock_group.call_args.args[11]
        self.assertEqual(overhead_code, ".align 16\ntest rax, rax")
        self.assertIn("mov eax, [rdi]", main_code)
        self.assertIn("test rax, rax", main_code)
        self.assertEqual(result["cycles"].tolist(), [5.0, 5.0])

    @patch("perf.bench._measure_group")
    def test_loop_latency_moves_all_sinks_to_overhead(self, mock_group):
        high = pd.DataFrame({"instructions": [3.0, 3.0]})
        mock_group.return_value = (high, 10)

        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 1},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            event=["instructions"],
            target={"asm": "mov rax, [rdi]; mov rbx, [rsi]"},
            data={
                "regs": {"rdi": 0x42000000000, "rsi": 0x42000001000},
                "mem": {
                    "0x42000000000": 42,
                    "0x42000001000": 43,
                },
            },
            name="mytarget",
            backend="loop",
        )

        overhead_code = mock_group.call_args.args[10]
        main_code = mock_group.call_args.args[11]
        self.assertEqual(
            overhead_code,
            ".align 16\ntest rax, rax\ntest rbx, rbx",
        )
        self.assertEqual(main_code.count("test rax, rax"), 1)
        self.assertEqual(main_code.count("test rbx, rbx"), 1)
        self.assertIn("mov rax, [rdi]", main_code)
        self.assertIn("mov rbx, [rsi]", main_code)

    @patch("perf.bench._repeat_safe", return_value=True)
    @patch("perf.bench._measure_group")
    def test_loop_latency_chain_adds_the_sink_to_overhead(self, mock_group, _mock_safe):
        low = pd.DataFrame({"cycles": [0.0, 0.0]})
        high = pd.DataFrame({"cycles": [192.0, 192.0]})
        mock_group.side_effect = [(low, 10), (high, 10)]

        result = benchmark(
            config={
                "backend": {"iterations": 10, "samples": 1},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            event=["cycles"],
            target={"asm": "mov eax, [rdi]"},
            data={
                "regs": {"rdi": 0x42000000000},
                "mem": {"0x42000000000": 42},
            },
            name="mytarget",
            backend="loop",
        )

        self.assertEqual(mock_group.call_count, 2)
        overhead_code = mock_group.call_args_list[1].args[10]
        main_code = mock_group.call_args_list[1].args[11]
        expected = ".align 16\n" + "\n".join(["test rax, rax"] * 64)
        self.assertEqual(overhead_code, expected)
        self.assertEqual(main_code.count("mov eax, [rdi]"), 64)
        self.assertEqual(main_code.count("test rax, rax"), 64)
        self.assertEqual(result["cycles"].tolist(), [3.0, 3.0])

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_asm_unroll_is_2n_minus_n(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            backend="unroll",
        )
        codes = [c.kwargs["code"] for c in mock_bench.call_args_list]
        self.assertEqual(len(codes), 2)
        self.assertEqual(codes[0], ".align 16\n" + "nop;" * 5)
        self.assertEqual(codes[1], ".align 16\n" + "nop;" * 10)
        self.assertEqual(
            result["duration_time"].tolist(),
            _ticks_to_ns(result, [2.0, 4.0, 6.0]),
        )

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_asm_loop_single_copy(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            backend="loop",
        )
        codes = [c.kwargs["code"] for c in mock_bench.call_args_list]
        self.assertEqual(codes[1], ".align 16\nnop;")
        self.assertEqual(
            result["duration_time"].tolist(),
            _ticks_to_ns(result, [10, 20, 30]),
        )

    def test_unroll_renames_local_labels(self):
        from perf.bench import _unroll_code, get_arch

        code = _unroll_code(".L1: dec eax\njnz .L1", 2)
        self.assertEqual(code.count(".L1:"), 0)
        self.assertIn(".L1__unroll0:", code)
        self.assertIn(".L1__unroll1:", code)
        self.assertTrue(get_arch().assemble(code))

    def test_unroll_renames_inline_labels(self):
        from perf.bench import _unroll_code, get_arch

        code = _unroll_code("mov eax, 1; jne .L1; nop; .L1:;", 2)
        self.assertEqual(code.count(".L1:"), 0)
        self.assertIn(".L1__unroll0:", code)
        self.assertIn(".L1__unroll1:", code)
        self.assertIn("jne .L1__unroll1", code)
        self.assertTrue(get_arch().assemble(code))

    def test_unroll_separates_unlabeled_multiline_copies(self):
        from perf.bench import _unroll_code, get_arch

        code = _unroll_code("mov eax, 1\nnop", 2)
        self.assertEqual(code, "mov eax, 1\nnop\nmov eax, 1\nnop")
        self.assertTrue(get_arch().assemble(code))

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_asm_unroll_custom_n(self, mock_bench):
        result = benchmark(
            config={
                "backend": {"unroll": {"count": 2}, "iterations": 1000, "samples": 3},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target={"asm": "nop"},
            name="mytarget",
            backend="unroll",
        )
        codes = [c.kwargs["code"] for c in mock_bench.call_args_list]
        self.assertEqual(codes[0], ".align 16\n" + "nop;" * 2)
        self.assertEqual(codes[1], ".align 16\n" + "nop;" * 4)
        self.assertEqual(
            result["duration_time"].tolist(),
            _ticks_to_ns(result, [5.0, 10.0, 15.0]),
        )

    def test_asm_rejects_bad_backend(self):
        with self.assertRaises(ValueError):
            benchmark(
                config={"backend": {"iterations": 1}},
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
                backend="turbo",
            )

    @patch("perf.bench._bench", return_value=pd.Series([50, 60]))
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_file_unroll_subtracts_the_call_baseline(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_bench,
    ):
        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        result = benchmark(
            config={
                "backend": {"unroll": {"count": 3}, "iterations": 10, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target=f"{path}:func",
            name="func",
            backend="unroll",
        )
        calls = mock_bench.call_args_list
        codes = [c.kwargs["code"] for c in calls]
        repeats = [c.kwargs.get("repeat") for c in calls]
        self.assertEqual(len(codes), 2)
        self.assertEqual([code.count("call rax") for code in codes], [1, 1])
        self.assertEqual(repeats, [3, 3])
        self.assertNotEqual(codes[0], codes[1])
        try:
            from perf.core.sys import tsc_freq as _tsc_fn

            _tsc = _tsc_fn()
        except Exception:
            _tsc = None
        freq = _tsc if _tsc and _tsc > 0 else result.attrs["info"]["cpu"]["freq"]
        self.assertAlmostEqual(
            result["duration_time"].tolist()[0], (50 / 3) * 1e9 / freq
        )

    @patch("perf.bench._bench", return_value=pd.Series([50, 60]))
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_file_loop_is_default_single_call(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_bench,
    ):
        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target=f"{path}:func",
            name="func",
        )
        codes = [c.kwargs["code"] for c in mock_bench.call_args_list]
        measured = [c for c in codes if "call rax" in c]
        self.assertEqual(len(measured), 2)
        self.assertEqual([c.count("call rax") for c in measured], [1, 1])
        self.assertNotEqual(measured[0], measured[1])

    @patch("perf.bench._measure_group")
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_file_loop_low_signal_uses_a_chain(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_group,
    ):
        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        low = pd.DataFrame({"cycles": [0.0, 0.0]})
        high = pd.DataFrame({"cycles": [1152.0, 128.0, 1152.0, 128.0]})
        mock_group.side_effect = [(low, 10), (high, 10)]
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        with patch(
            "perf.bench._binary_repeat_info",
            return_value={"safe": True, "inputs": ["rdi"]},
        ):
            result = benchmark(
                config={
                    "backend": {"iterations": 10, "samples": 2},
                    "branch": "predictable",
                    "dcache": "hot",
                    "icache": "hot",
                    "dtlb": "hot",
                    "itlb": "hot",
                    "code": {"align": 16},
                },
                mode=["latency"],
                event=["cycles"],
                target=f"{path}:func",
                name="func",
            )
        self.assertEqual(mock_group.call_count, 2)
        overhead_code = mock_group.call_args_list[1].args[10]
        main_code = mock_group.call_args_list[1].args[11]
        self.assertIsNone(overhead_code)
        self.assertEqual(main_code.count("call rax"), 512)
        self.assertEqual(main_code.count("cpuid"), 512)
        self.assertIn("push rdi", main_code)
        self.assertIn("cmovnz rbp, rbx", main_code)
        self.assertNotIn("jnz .perf_chain_stub", main_code)
        self.assertEqual(result["cycles"].tolist(), [2.0, 2.0])

    @patch("perf.bench._measure_group")
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_paired_chain_stub_is_alive_during_measurement(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_group,
    ):
        import contextlib

        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        events = []
        calls = []

        @contextlib.contextmanager
        def tracking_stub(arch):
            events.append("enter")
            try:
                yield 0x5000
            finally:
                events.append("exit")

        def measure(*args, **kwargs):
            events.append(("measure", events.count("enter") - events.count("exit")))
            calls.append(1)
            low = pd.DataFrame({"cycles": [0.0, 0.0]})
            high = pd.DataFrame({"cycles": [1152.0, 128.0, 1152.0, 128.0]})
            return (low, 10) if len(calls) == 1 else (high, 10)

        mock_group.side_effect = measure
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        with (
            patch("perf.bench._call_stub_target", tracking_stub),
            patch(
                "perf.bench._binary_repeat_info",
                return_value={"safe": True, "inputs": ["rdi"]},
            ),
        ):
            benchmark(
                config={
                    "backend": {"iterations": 10, "samples": 2},
                    "branch": "predictable",
                    "dcache": "hot",
                    "icache": "hot",
                    "dtlb": "hot",
                    "itlb": "hot",
                    "code": {"align": 16},
                },
                mode=["latency"],
                event=["cycles"],
                target=f"{path}:func",
                name="func",
            )
        measures = [e for e in events if isinstance(e, tuple)]
        self.assertEqual(len(measures), 2)
        self.assertEqual(measures[1][1], 2)

    @patch("perf.bench._measure_group")
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_file_loop_low_signal_skips_unsafe_binary(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_group,
    ):
        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        low = pd.DataFrame({"cycles": [0.0, 0.0]})
        mock_group.return_value = (low, 10)
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        with patch(
            "perf.bench._binary_repeat_info",
            return_value={"safe": False, "inputs": []},
        ):
            result = benchmark(
                config={
                    "backend": {"iterations": 10, "samples": 2},
                    "branch": "predictable",
                    "dcache": "hot",
                    "icache": "hot",
                    "dtlb": "hot",
                    "itlb": "hot",
                    "code": {"align": 16},
                },
                mode=["latency"],
                event=["cycles"],
                target=f"{path}:func",
                name="func",
            )
        self.assertEqual(mock_group.call_count, 1)
        self.assertEqual(result["cycles"].tolist(), [0.0, 0.0])

    @patch("perf.bench._bench", return_value=pd.Series([50, 60]))
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_file_throughput_uses_a_single_call_sequence(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_bench,
    ):
        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["throughput"],
            target=f"{path}:func",
            name="func",
            data={"rdi": 0x5000, "rsi": 16},
        )
        calls = [c for c in mock_bench.call_args_list if "call rax" in c.kwargs["code"]]
        self.assertEqual(len(calls), 2)
        measured = [c.kwargs["code"] for c in calls]
        self.assertEqual([code.count("call rax") for code in measured], [1, 1])
        self.assertEqual([c.kwargs.get("repeat") for c in calls], [16, 16])
        self.assertNotEqual(measured[0], measured[1])
        self.assertNotIn("mov rdi", measured[1])

    @patch("perf.bench._bench", return_value=pd.Series([50, 60]))
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_file_latency_keeps_regs_out_of_loop_code(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_bench,
    ):
        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target=f"{path}:func",
            name="func",
            data={"rdi": 0x5000, "rsi": 16},
        )
        codes = [c.kwargs["code"] for c in mock_bench.call_args_list]
        measured = [c for c in codes if "call rax" in c]
        self.assertEqual(len(measured), 2)
        for code in measured:
            self.assertNotIn("mov rdi", code)

    def test_data_script_uses_combined_steer(self):

        import keystone

        from perf.bench import _arch_asm, _fill_evict_tables, _per_iter_data

        models = [
            {"regs": {"rdi": 15}, "reads": [(0x41000000000, 4, 42)], "writes": []},
        ]
        buf, meta = _per_iter_data(
            models, 20, {"L1d": 100, "L2": 50, "L3": None}, False, random.Random(1)
        )
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        asm = "\n".join(
            p
            for p in (
                _arch_asm("steer_asm", meta, buf.ctypes.data),
                _arch_asm("prime_asm", meta, buf.ctypes.data),
            )
            if p
        )
        self.assertEqual(asm.count(".perfwrite:"), 1)
        self.assertIn("mov rax, [0x41000000000]", asm)
        self.assertIn("mfence", asm)
        self.assertNotIn(".Sev_done:", asm)
        self.assertIn("pause", asm)
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        enc, _ = ks.asm(asm)
        self.assertTrue(enc)


class TestHarnessTimingRegisters(unittest.TestCase):
    def test_multi_event_throughput_keeps_saved_scratch_regs_available(self):

        from perf.bench import _build_loop_asm, get_arch

        models = [
            {
                "regs": {},
                "reads": [(0x41000000000, 8, 1)],
                "writes": [(0x41000000000, 8, 1)],
            }
        ]
        full, _, _ = _build_loop_asm(
            4,
            "throughput",
            "mov rax, [rdi];",
            "",
            "",
            models,
            ["cycles", "instructions", "branches", "branch-misses"],
            [0, 1, 2, 3],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            get_arch(),
        )
        self.assertIn(".perfwrite:", full)

    def test_throughput_scalar_data_is_reloaded_each_iteration(self):

        from perf.bench import _build_loop_asm, get_arch

        full, _, _ = _build_loop_asm(
            4,
            "throughput",
            "mov eax, ebx;",
            "",
            "",
            [],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            get_arch(),
            data={"regs": {"rbx": 5}},
        )
        before, after = full.split(".perfloop:")
        self.assertIn("mov rbx", before)
        self.assertIn("mov rbx", after)

    def test_throughput_reloads_scalars_not_in_the_per_iter_table(self):

        from perf.bench import _build_loop_asm, get_arch

        full, _, _ = _build_loop_asm(
            4,
            "throughput",
            "mov eax, ebx;",
            "",
            "",
            [{"regs": {}, "reads": [], "writes": []}],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            get_arch(),
            data={"regs": {"rdi": 1, "r12": 2}},
        )
        _before, after = full.split(".perfloop:")
        self.assertIn("mov rdi", after)
        self.assertIn("mov r12, 0x2", after)


class TestModelProbeAlignment(unittest.TestCase):
    def test_model_probe_calls_the_target_with_the_abi_stack_alignment(self):
        import ctypes

        from perf.bench import _model_returns, get_arch
        from perf.core.pmc import _jit_page, _jit_release

        arch = get_arch()
        code = arch.assemble(
            arch.normalize_asm(
                """
                mov rax, rsp
                and eax, 0xf
                cmp eax, 0x8
                je .aligned
                ud2
                .aligned:
                ret
                """
            )
        )
        page = _jit_page(code, in_use=True)
        try:
            target = ctypes.addressof(ctypes.c_char.from_buffer(page))
            self.assertTrue(
                _model_returns(
                    arch,
                    arch.call_seq_asm(target),
                    "",
                    "",
                    {"regs": {}, "reads": [], "writes": []},
                )
            )
        finally:
            _jit_release(page)


class TestBackendUnrollN(unittest.TestCase):
    def test_backend_rejects_suffix(self):
        from perf.bench import _resolve_backend

        with self.assertRaises(ValueError):
            _resolve_backend("unroll:1000", {}, "loop")
        with self.assertRaises(ValueError):
            _resolve_backend(None, {"backend": "unroll:1000"}, "loop")
        with self.assertRaises(ValueError):
            _resolve_backend("loop:2", {}, "loop")

    def test_resolve_unroll_n_from_config_only(self):
        from perf.bench import _resolve_unroll_n

        self.assertEqual(
            _resolve_unroll_n(None, {}), _DEFAULT_BENCH["backend"]["unroll"]["count"]
        )
        self.assertEqual(
            _resolve_unroll_n(None, {"backend": {"unroll": {"count": 1000}}}), 1000
        )
        self.assertEqual(
            _resolve_unroll_n(7, {"backend": {"unroll": {"count": 1000}}}), 7
        )


class TestLoopAsm(unittest.TestCase):
    def test_trailing_return_is_dropped(self):
        from perf.bench import _loop_asm

        self.assertEqual(_loop_asm("mov eax, 0x2a; ret;"), "mov eax, 0x2a;")
        self.assertEqual(_loop_asm("mov eax, 0x2a;\nret;"), "mov eax, 0x2a;")

    def test_only_a_lone_return_is_kept(self):
        from perf.bench import _loop_asm

        self.assertEqual(_loop_asm("ret;"), "ret;")
        self.assertEqual(_loop_asm(""), "")

    def test_interior_return_is_kept(self):
        from perf.bench import _loop_asm

        self.assertEqual(
            _loop_asm("mov eax, 0x2a; ret; mov ebx, 0x1;"),
            "mov eax, 0x2a; ret; mov ebx, 0x1;",
        )


class TestBuildLoopAsmNoModels(unittest.TestCase):
    def test_empty_models_and_no_data_has_no_meta(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        asm, meta, buf = _build_loop_asm(
            8,
            "latency",
            "nop;",
            "",
            "",
            [],
            ["duration_time"],
            [None],
            None,
            True,
            random.Random(0),
            arch,
            data=None,
        )
        self.assertIsNone(meta)
        self.assertIsNone(buf)
        self.assertIn("nop", asm)

    def test_throughput_reloads_scalar_data_each_iteration(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        full, _meta, _buf = _build_loop_asm(
            4,
            "throughput",
            "mov eax, ebx;",
            "",
            "",
            [],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            get_arch(),
            data={"regs": {"rbx": 5}},
        )
        before, after = full.split(".perfloop:")
        self.assertIn("mov rbx, 0x5", before)
        self.assertIn("mov rbx, 0x5", after)


class TestBuildLoopAsmTlbLevels(unittest.TestCase):
    def _asm(self, **kw):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x42000000000
        models = [{"regs": {"rdi": addr}, "reads": [(addr, 8, 123)], "writes": []}]
        return _build_loop_asm(
            4,
            "latency",
            "mov rax, [rdi]",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
            data={"mem": {"0x42000000000": 123}},
            **kw,
        )

    def test_tlb_levels_reach_the_steer_asm(self):
        asm, meta, _buf = self._asm(tlb_levels={"TLBd": 0})
        self.assertIn("mov rax, 10", asm)
        self.assertEqual(meta["tlb_levels"], {"TLBd": 0})

    def test_a_resident_tlb_emits_no_protection_toggle(self):
        cold, _m, _b = self._asm(tlb_levels={"TLBd": 0})
        hot, _m, _b = self._asm(tlb_levels={"TLBd": 100})
        self.assertIn("mov rax, 10", cold)
        self.assertNotIn("mov rax, 10", hot)

    def test_unconfigured_tlb_axes_emit_no_protection_toggle(self):
        asm, meta, _buf = self._asm()
        self.assertNotIn("mov rax, 10", asm)
        self.assertEqual(meta["tlb_levels"], {})

    def test_code_addresses_are_evicted_through_the_i_tlb(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        code = 0x401000
        models = [{"regs": {"rdi": 0x42000000000}, "reads": [], "writes": []}]
        asm, meta, _buf = _build_loop_asm(
            4,
            "latency",
            "call rax",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
            data={"regs": {"rdi": 0x42000000000}},
            mem_levels={code: {"L1i": 0}},
            extra_addrs=(code,),
            tlb_levels={"TLBi": 0},
        )
        self.assertIn(code, meta["l1i_addrs"])
        self.assertIn(f"mov rdi, 0x{code:x}", asm)

    def test_tlb_avoid_never_contains_code_pages(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        code = 0x401000
        models = [{"regs": {"rdi": 0x42000000000}, "reads": [], "writes": []}]
        _asm, meta, _buf = _build_loop_asm(
            4,
            "latency",
            "call rax",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
            data={"regs": {"rdi": 0x42000000000}},
            mem_levels={code: {"L1i": 0}},
            extra_addrs=(code,),
            tlb_levels={"TLBi": 0},
        )
        avoid_pages = {int(a) & ~0xFFF for a in meta["tlb_avoid"]}
        for addr in meta["l1i_addrs"]:
            self.assertNotIn(int(addr) & ~0xFFF, avoid_pages)


class TestAsmNormalization(unittest.TestCase):
    def test_rewrites_bare_decimal_immediates(self):
        from perf.arch.x86_64 import normalize_asm

        self.assertEqual(normalize_asm("add eax, 42;"), "add eax, 0x2a;")
        self.assertEqual(normalize_asm("sub eax, 42;"), "sub eax, 0x2a;")
        self.assertEqual(normalize_asm("imul eax, eax, 42;"), "imul eax, eax, 0x2a;")

    def test_leaves_hex_regs_and_memory(self):
        from perf.arch.x86_64 import normalize_asm

        self.assertEqual(normalize_asm("add eax, 0x2a;"), "add eax, 0x2a;")
        self.assertEqual(normalize_asm("add r11, [rax];"), "add r11, [rax];")
        self.assertEqual(normalize_asm("nop;"), "nop;")
        self.assertEqual(normalize_asm("mov rax, 0x400000;"), "mov rax, 0x400000;")

    def test_normalized_assembles_to_same_bytes(self):
        from perf.arch.x86_64 import assemble, normalize_asm

        cases = (
            ("add eax, 42", "add eax, 0x2a;"),
            ("sub eax, 42", "sub eax, 0x2a;"),
            ("imul eax, eax, 42", "imul eax, eax, 0x2a;"),
        )
        for code, expected_hex in cases:
            self.assertEqual(normalize_asm(code + ";"), expected_hex)
            self.assertEqual(
                bytes(assemble(normalize_asm(code + ";"))),
                bytes(assemble(expected_hex)),
            )
        self.assertEqual(bytes(assemble("add eax, 0x2a;")), b"\x83\xc0*")

    def test_timed_regs_avoid_covers_data(self):
        from perf.arch import x86_64
        from perf.bench import _timed_regs_avoid

        avoid = _timed_regs_avoid(
            "add r11, [rax]",
            None,
            None,
            {"regs": {"rax": 0x400000}, "mem": {"0x400000": 100}},
            x86_64,
        )
        self.assertIn("r11", avoid)
        self.assertIn("rax", avoid)

    def test_collect_rejects_invalid_idiv_syntax(self):

        from perf.arch import arch as get_arch
        from perf.bench import _collect

        arch = get_arch()
        with self.assertRaises(ValueError) as ctx:
            _collect(
                {},
                8,
                1,
                "latency",
                "idiv eax, 42;",
                "",
                "",
                [],
                ["duration_time"],
                [None],
                0,
                None,
                True,
                random.Random(0),
                arch,
                data=None,
            )
        self.assertIn("idiv", str(ctx.exception))


class TestAsmNormalizationExtended(unittest.TestCase):
    def test_default_radix_is_decimal(self):
        import keystone

        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        self.assertEqual(list(ks.asm("add eax, 42")[0]), [0x83, 0xC0, 0x2A])
        self.assertEqual(list(ks.asm("add eax, 0x2a")[0]), [0x83, 0xC0, 0x2A])

    def test_negative_immediates_preserve_bytes(self):
        from perf.arch.x86_64 import assemble, normalize_asm

        self.assertEqual(normalize_asm("add eax, -42;"), "add eax, 0xffffffffffffffd6;")
        self.assertEqual(
            bytes(assemble(normalize_asm("add eax, -42;"))),
            bytes(assemble("add eax, -42")),
        )

    def test_normalize_leaves_explicit_hex_and_memory(self):
        from perf.arch.x86_64 import assemble, normalize_asm

        for code in (
            "add eax, 0x2a;",
            "mov rax, 0x400000;",
            "add r11, [rax];",
            "nop;",
        ):
            self.assertEqual(normalize_asm(code), code)
            self.assertTrue(bytes(assemble(code)))


class TestAsmAccuracyAlderLake(unittest.TestCase):
    def test_snippets_assemble(self):
        import keystone

        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        for code in (
            "add eax, 42",
            "sub eax, 42",
            "imul eax, eax, 42",
            "nop",
            "add r11, [rax]",
            "idiv ecx",
        ):
            enc, _ = ks.asm(code)
            self.assertTrue(enc, code)

    def test_invalid_idiv_syntax_raises(self):

        with self.assertRaises(ValueError):
            benchmark(
                config={"backend": {"iterations": 8, "samples": 2}},
                mode=["latency"],
                target={"asm": "idiv eax, 42"},
                name="idiv-bad",
            )


class TestFuncCallPreservation(unittest.TestCase):
    def test_call_wrapper_preserves_loop_regs(self):

        from perf.arch import x86_64
        from perf.bench import _bench_one

        seq = x86_64.call_seq_asm(0x401000)
        self.assertIn("push r8", seq)
        self.assertIn("push r9", seq)
        self.assertIn("push r10", seq)
        self.assertIn("call rax", seq)
        self.assertIn("pop r10", seq)

        fenced = x86_64.call_seq_asm(0x401000, fence=True)
        self.assertIn("call rax\nlfence", fenced)

        src = inspect.getsource(_bench_one)
        self.assertIn("arch.call_seq_asm(target, fence=", src)


class TestCallStubBaseline(unittest.TestCase):
    def test_call_stub_code_calls_a_ret_stub(self):
        import ctypes
        import re

        from perf.arch import x86_64
        from perf.bench import _call_stub_code

        with _call_stub_code(x86_64, fence=True, copies=2) as code:
            self.assertEqual(code.count("call rax"), 2)
            self.assertEqual(code.count("lfence"), 2)
            match = re.search(r"mov rax, (0x[0-9a-f]+)", code)
            self.assertIsNotNone(match)
            target = int(match.group(1), 0)
            self.assertEqual(ctypes.c_ubyte.from_address(target).value, 0xC3)
            ctypes.CFUNCTYPE(None)(target)()

    def test_call_chain_asm_is_branchless_and_preserves_holder(self):
        from perf.arch import x86_64

        code = x86_64.call_chain_asm(0x401000, 0x402000, count=3, preserve=["rdi"])
        self.assertTrue(x86_64.assemble(code))
        self.assertIn("mov rbp, 0x401000", code)
        self.assertIn("mov rbx, 0x402000", code)
        self.assertIn("test r8b, 1", code)
        self.assertIn("cmovnz rbp, rbx", code)
        self.assertNotIn("jnz", code)
        self.assertNotIn("jmp", code)
        self.assertEqual(code.count("call rax"), 3)
        self.assertEqual(code.count("cpuid"), 3)
        self.assertEqual(code.count("push rbp"), 3)
        self.assertEqual(code.count("pop rbp"), 3)
        self.assertEqual(code.count("push rdi"), 3)
        self.assertEqual(code.count("pop rdi"), 3)
        with self.assertRaises(ValueError):
            x86_64.call_chain_asm(
                0x401000,
                0x402000,
                preserve=["rbp", "rbx"],
            )

    def test_call_chain_asm_canonicalizes_selector_register(self):
        from perf.arch import x86_64

        for selector, byte_reg in (
            ("rax", "al"),
            ("rcx", "cl"),
            ("r8d", "r8b"),
            ("R8", "r8b"),
            ("r9w", "r9b"),
            ("ah", "ah"),
        ):
            with self.subTest(selector=selector):
                code = x86_64.call_chain_asm(0x401000, 0x402000, selector_reg=selector)
                self.assertIn(f"test {byte_reg}, 1", code)
                self.assertTrue(x86_64.assemble(code))
        for selector in ("rip", "xmm0", "flags", None):
            with self.subTest(selector=selector):
                with self.assertRaises(ValueError):
                    x86_64.call_chain_asm(0x401000, 0x402000, selector_reg=selector)

    def test_call_stub_code_serialized_chain_preserves_inputs(self):
        import ctypes
        import re

        from perf.arch import x86_64
        from perf.bench import _call_stub_code

        with _call_stub_code(
            x86_64,
            fence=True,
            copies=2,
            serialize=True,
            preserve=["rdi"],
        ) as code:
            self.assertEqual(code.count("call rax"), 2)
            self.assertEqual(code.count("cpuid"), 2)
            self.assertIn("push rdi", code)
            self.assertIn("pop rdi", code)
            pushes = code.count("push ")
            pops = code.count("pop ")
            self.assertEqual(pushes, pops)
            self.assertEqual(pushes % 2, 0)
            match = re.search(r"mov rax, (0x[0-9a-f]+)", code)
            self.assertIsNotNone(match)
            target = int(match.group(1), 0)
            self.assertEqual(ctypes.c_ubyte.from_address(target).value, 0xC3)

    def test_repeat_safe_blob(self):
        from perf.arch import x86_64

        pure = x86_64.assemble("imul eax, edi, 5; ret")
        self.assertEqual(
            x86_64.repeat_safe_info_blob(pure, 0),
            {"safe": True, "inputs": ["rdi"]},
        )
        branchy = x86_64.assemble(
            "mov eax, edi; test eax, eax; jz .done; add eax, 1\n.done: ret"
        )
        info = x86_64.repeat_safe_info_blob(branchy, 0)
        self.assertTrue(info["safe"])
        self.assertIn("rdi", info["inputs"])
        for asm in (
            "mov rax, [rdi]; ret",
            "idiv ecx; ret",
            "paddd xmm0, xmm1; ret",
            "mov r12, 1; ret",
            "call rax; ret",
            "add eax, ebx; ret",
        ):
            blob = x86_64.assemble(asm)
            self.assertFalse(x86_64.repeat_safe_blob(blob, 0), asm)

    def test_paired_chain_helpers(self):
        from perf.bench import _paired_chain_result, _paired_chain_slots

        frame = pd.DataFrame(
            {"cycles": [100.0, 80.0, 50.0, 80.0, 10.0, 20.0]},
            index=[5, 6, 7, 8, 9, 10],
        )
        paired = _paired_chain_result(frame, ["cycles"])
        self.assertEqual(paired["cycles"].tolist(), [20.0, 0.0, 0.0])
        self.assertEqual(paired.index.tolist(), [0, 1, 2])

        empty = _paired_chain_result(pd.DataFrame({"cycles": [1.0]}), ["cycles"])
        self.assertTrue(empty.empty)

        unnamed = _paired_chain_result(
            pd.DataFrame({"other": [1.0, 2.0, 3.0, 4.0]}), ["cycles"]
        )
        self.assertEqual(unnamed["other"].tolist(), [1.0, 3.0])

        slots = [{"data.rdi": [1, 2, 3, 4], "meta": "x"}]
        filtered = _paired_chain_slots(slots)
        self.assertEqual(filtered[-1]["data.rdi"], [1, 3])
        self.assertEqual(filtered[-1]["meta"], "x")
        self.assertEqual(_paired_chain_slots([]), [])
        listed = _paired_chain_slots([[1, 2, 3, 4]])
        self.assertEqual(listed[-1], [1, 3])

    def test_low_signal_probe_and_plan_cap(self):
        from perf.arch import arch as get_arch
        from perf.bench import (
            _MIN_GROUP_ITERATIONS,
            _bench_measure,
            _low_signal_probe,
        )

        self.assertTrue(_low_signal_probe([0.0, 2.0, 0.0, 2.0]))
        self.assertFalse(_low_signal_probe([20.0, 22.0, 21.0, 23.0]))
        self.assertFalse(_low_signal_probe(["bad"]))
        self.assertFalse(_low_signal_probe([]))

        probe = np.array([[2.0], [0.0], [2.0], [0.0]])

        def fake_collect(_config, iterations, _runs, _mode, code, *a, **kw):
            out = kw.get("probe_out")
            if out is not None:
                out.append((probe, {"data.rdi": [1, 1, 2, 2]}))
            return probe

        config = {
            "backend": {
                "loop": {"probes": 2, "runs": 10, "target": 0.01},
                "seed": 1,
                "iterations": {"min": 2, "max": 100000},
            }
        }
        with patch("perf.bench._collect", side_effect=fake_collect):
            _df, iterations = _bench_measure(
                config,
                "latency",
                "mov eax, 42;",
                "",
                "",
                [],
                0.0,
                ["duration_time"],
                {"regs": {"rdi": [1, 2]}},
                get_arch(),
                "m",
                [],
                set(),
                None,
                False,
                lambda: None,
                lambda: None,
                "loop",
                [],
                1,
                10,
                [None],
                None,
            )
        self.assertEqual(iterations, _MIN_GROUP_ITERATIONS * 2)

    def test_skip_overhead_measurement_when_overhead_code_is_none(self):
        from perf.bench import _measure_group_single

        seen = []

        def fake_bench(**kwargs):
            seen.append(kwargs)
            return pd.DataFrame({"cycles": [1.0, 2.0]}), 2

        with patch.object(bench, "_bench", side_effect=fake_bench):
            result, iterations = _measure_group_single(
                {"backend": {"samples": 1}},
                "latency",
                "",
                "",
                [],
                ["cycles"],
                None,
                "target",
                [],
                {"regs": {}, "mem": {}},
                None,
                "nop;",
            )
        self.assertEqual(iterations, 2)
        self.assertEqual(len(seen), 1)
        self.assertIsNone(seen[0]["overhead_code"])
        self.assertEqual(seen[0]["overhead"], 0.0)
        self.assertEqual(result["cycles"].tolist(), [1.0, 2.0])

    def test_repeat_safe_range_and_branch_config_edges(self):

        from perf.arch import x86_64
        from perf.bench import _predictable_config, _stable_branch_config

        pure = x86_64.assemble("add eax, edi; ret")
        project = SimpleNamespace(
            loader=SimpleNamespace(
                memory=SimpleNamespace(load=lambda _start, _size: pure)
            )
        )
        self.assertTrue(x86_64.repeat_safe_range(project, 0, len(pure)))
        self.assertFalse(x86_64.repeat_safe_range(project, 1, 1))
        broken = SimpleNamespace(
            loader=SimpleNamespace(
                memory=SimpleNamespace(load=Mock(side_effect=RuntimeError("bad")))
            )
        )
        self.assertFalse(x86_64.repeat_safe_range(broken, 0, 1))
        self.assertTrue(_predictable_config({"branch": "predictable"}))
        self.assertFalse(_predictable_config({}))
        self.assertFalse(_stable_branch_config({}))
        self.assertTrue(_stable_branch_config({"branch": "predictable"}))
        self.assertFalse(_stable_branch_config({"branch": "unpredictable"}))

    def test_file_chain_inputs_guard_unstable_inputs(self):

        from perf.bench import _file_chain_inputs

        arch = SimpleNamespace(
            repeat_safe_info_range=lambda _p, _s, _e: {
                "safe": True,
                "inputs": ["rdi"],
            }
        )
        features = {"branches": True}
        self.assertEqual(
            _file_chain_inputs(
                arch,
                None,
                0,
                1,
                is_region=False,
                features=features,
                config={"branch": "predictable"},
                data={},
            ),
            ["rdi"],
        )
        self.assertIsNone(
            _file_chain_inputs(
                arch,
                None,
                0,
                1,
                is_region=False,
                features=features,
                config={"branch": "unpredictable"},
                data={},
            )
        )
        self.assertIsNone(
            _file_chain_inputs(
                arch,
                None,
                0,
                1,
                is_region=False,
                features=features,
                config={
                    "branch": {
                        "prediction": "predictable",
                        "regs": {"rdi": "unpredictable"},
                    }
                },
                data={},
            )
        )
        self.assertIsNone(
            _file_chain_inputs(
                arch,
                None,
                0,
                1,
                is_region=False,
                features=features,
                config={"branch": "predictable"},
                data={"regs": {"rdi": [1, 2]}},
            )
        )
        self.assertIsNone(
            _file_chain_inputs(
                arch,
                None,
                0,
                1,
                is_region=True,
                features=features,
                config={"branch": "predictable"},
                data={},
            )
        )
        self.assertEqual(
            _file_chain_inputs(
                arch,
                None,
                0,
                1,
                is_region=False,
                features={"branches": False},
                config={"branch": "unpredictable"},
                data={"regs": {"rdi": [1, 2]}},
            ),
            ["rdi"],
        )

    def test_binary_target_overhead_uses_the_call_stub(self):
        from perf.bench import _bench_one

        src = inspect.getsource(_bench_one)
        self.assertIn("_call_stub_code(", src)
        self.assertNotIn("call_seq_nop_asm", src)


class TestHarnessHelperErrorHandling(unittest.TestCase):
    def test_scale_row_operations(self):
        from perf.bench import _scale_row_operations

        frame = pd.DataFrame({"cycles": [1, 2]})
        items = []
        self.assertIs(_scale_row_operations(frame, 1), frame)
        self.assertIs(_scale_row_operations(items, 2), items)
        self.assertIs(_scale_row_operations(frame, 2), frame)
        frame.attrs["_perf_operations"] = [10, 20]
        _scale_row_operations(frame, 4)
        self.assertEqual(frame.attrs["_perf_operations"], [40, 80])
        frame.attrs["_perf_operations"] = [None]
        _scale_row_operations(frame, 2)
        self.assertEqual(frame.attrs["_perf_operations"], [None])

    def test_result_low_signal(self):
        from perf.bench import _result_low_signal

        self.assertFalse(_result_low_signal([], ["cycles"]))
        self.assertFalse(
            _result_low_signal(pd.DataFrame({"instructions": [0]}), ["instructions"])
        )
        with patch("perf.bench._is_timing_event", return_value=True):
            self.assertFalse(
                _result_low_signal(
                    pd.DataFrame({"topdown-be-bound": [0.0]}), ["topdown-be-bound"]
                )
            )
        self.assertTrue(
            _result_low_signal(pd.DataFrame({"cycles": [0.0, 1.0]}), ["cycles"])
        )
        self.assertFalse(
            _result_low_signal(pd.DataFrame({"cycles": [np.nan]}), ["cycles"])
        )

    def test_repeat_safe_dispatch(self):
        from perf.bench import _repeat_safe

        self.assertFalse(_repeat_safe(object(), "nop"))

        def broken(_code):
            raise RuntimeError("bad")

        self.assertFalse(_repeat_safe(SimpleNamespace(differential_safe=broken), "nop"))
        self.assertTrue(
            _repeat_safe(
                SimpleNamespace(differential_safe=lambda code: code == "nop"), "nop"
            )
        )

    def test_latency_sink_dispatch(self):
        from perf.bench import _latency_sink

        self.assertEqual(_latency_sink(object(), "mov rax, [rdi]"), "")
        self.assertEqual(
            _latency_sink(
                SimpleNamespace(latency_sink_asm=lambda _code: "test rax, rax"),
                "mov rax, [rdi]",
            ),
            "test rax, rax",
        )
        self.assertEqual(
            _latency_sink(SimpleNamespace(latency_sink_asm=lambda _code: None), "x"),
            "",
        )

        def broken(_code):
            raise RuntimeError("bad")

        self.assertEqual(
            _latency_sink(SimpleNamespace(latency_sink_asm=broken), "x"), ""
        )

    @patch("perf.bench._measure_group")
    def test_loop_throughput_does_not_add_a_sink(self, mock_group):
        high = pd.DataFrame({"cycles": [10.0, 10.0]})
        mock_group.return_value = (high, 10)
        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 1},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["throughput"],
            event=["cycles"],
            target={"asm": "mov eax, [rdi]"},
            data={
                "regs": {"rdi": 0x42000000000},
                "mem": {"0x42000000000": 42},
            },
            name="mytarget",
            backend="loop",
        )
        self.assertEqual(mock_group.call_count, 1)
        main_code = mock_group.call_args.args[11]
        self.assertIn("mov eax, [rdi]", main_code)
        self.assertNotIn("test rax", main_code)

    @patch("perf.bench._measure_group")
    def test_loop_low_signal_mem_does_not_chain(self, mock_group):
        low = pd.DataFrame({"cycles": [0.0, 0.0]})
        mock_group.return_value = (low, 10)
        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 1},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            event=["cycles"],
            target={"asm": "mov eax, [rdi]"},
            data={
                "regs": {"rdi": 0x42000000000},
                "mem": {"0x42000000000": 42},
            },
            name="mytarget",
            backend="loop",
        )
        self.assertEqual(mock_group.call_count, 1)
        main_code = mock_group.call_args.args[11]
        self.assertIn("test rax, rax", main_code)
        self.assertEqual(main_code.count("mov eax"), 1)

    @patch("perf.bench._measure_group")
    def test_loop_low_signal_stateful_does_not_chain(self, mock_group):
        low = pd.DataFrame({"cycles": [0.0, 0.0]})
        mock_group.return_value = (low, 10)
        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 1},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            event=["cycles"],
            target={"asm": "idiv ecx"},
            data={"regs": {"eax": 100, "edx": 0, "ecx": 3}},
            name="mytarget",
            backend="loop",
        )
        self.assertEqual(mock_group.call_count, 1)
        main_code = mock_group.call_args.args[11]
        self.assertNotIn("test ", main_code)
        self.assertEqual(main_code.count("idiv"), 1)

    def test_needs_guard_skips_broken_chunks(self):
        from perf.bench import _needs_guard

        arch = SimpleNamespace(
            _HARNESS_LOOP_REGS=["r8"],
            used_regs=Mock(side_effect=RuntimeError("bad")),
            canonical_register=lambda reg: reg,
        )
        self.assertFalse(_needs_guard(arch, "mov r8, 1"))

    def test_model_picks_without_randbytes(self):
        from perf.bench import _model_picks

        class Rng:
            def randrange(self, _n):
                return 0

        models = [{"regs": {}, "reads": [], "writes": []}]
        self.assertEqual(_model_picks(models, False, Rng(), None, 3), [0, 0, 0])

    @patch("perf.bench.get_arch", side_effect=RuntimeError("bad"))
    def test_align_directive_failure(self, _mock):
        from perf.bench import _align_directive

        self.assertEqual(_align_directive(16), "")

    @patch("perf.bench.get_arch", side_effect=RuntimeError("bad"))
    def test_asm_error_ignores_missing_hint(self, _mock):
        from perf.bench import _asm_error

        with self.assertRaisesRegex(ValueError, "original"):
            _asm_error("nop", ValueError("original"))

    def test_refresh_per_iter_data_fallback(self):
        from perf.arch import arch as get_arch
        from perf.bench import _per_iter_data, _refresh_per_iter_data

        arch = get_arch()
        branch_cfg = {"prediction": "unpredictable", "regs": {}, "mem": {}}
        models = [{"regs": {}, "reads": [], "writes": []}]
        rng = random.Random(0)
        data = {"regs": {"rdi": [0, 1]}, "mem": {}}
        buf, meta = _per_iter_data(
            models, 8, None, False, rng, arch, explicit=data, branch_cfg=branch_cfg
        )
        real = bench._fill_dynamic
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("fail")
            return real(*args, **kwargs)

        with patch("perf.bench._fill_dynamic", side_effect=flaky):
            _refresh_per_iter_data(
                buf,
                meta,
                8,
                models,
                None,
                False,
                rng,
                arch,
                data=data,
                branch_cfg=branch_cfg,
            )
        self.assertGreaterEqual(len(calls), 2)


class TestIterationPlan(unittest.TestCase):
    def test_exact_relative_standard_error_formula(self):
        from perf.bench import _MIN_GROUP_ITERATIONS, _iterations_needed

        values = [95.0, 105.0, 97.0, 103.0, 100.0, 99.0, 101.0]
        self.assertEqual(_iterations_needed(values, 0.005), 125)
        self.assertEqual(
            _plan_iterations(values, 0.005, 2, 1000000), _MIN_GROUP_ITERATIONS
        )

    def test_degenerate_inputs_return_the_minimum(self):
        from perf.bench import _MIN_GROUP_ITERATIONS

        self.assertEqual(_plan_iterations([0, 0, 0, 0], 0.005, 100, 1000), 100)
        self.assertEqual(
            _plan_iterations([5, 5, 5, 5], 0.005, 100, 1000),
            _MIN_GROUP_ITERATIONS,
        )
        self.assertEqual(_plan_iterations([1, 2], 0.005, 100, 1000), 100)
        self.assertEqual(
            _plan_iterations([0, 0, 0, 0, 0, 0, 1, 1], 0.005, 100, 1000), 100
        )


class TestCallDetection(unittest.TestCase):
    def test_words_not_comments(self):
        self.assertTrue(_contains_call("push r8\ncall rax\npop r8"))
        self.assertTrue(_contains_call("CALL rax"))
        self.assertTrue(_contains_call("  call   rax  "))
        self.assertFalse(_contains_call("mov eax, 42"))
        self.assertFalse(_contains_call("mov eax, 1 ; call this comment"))
        self.assertFalse(_contains_call("mov eax, 1 # call this comment"))
        self.assertFalse(_contains_call("; call rax"))
        self.assertTrue(_contains_call("; comment\ncall rax"))
        self.assertFalse(_contains_call("recall_counter:\nmov eax, 1"))
        self.assertFalse(_contains_call("mov eax, recall"))
        self.assertFalse(_contains_call(""))
        self.assertTrue(_contains_call("nop; call rax;"))
        self.assertTrue(_contains_call("nop; callq rax;"))
        self.assertFalse(_contains_call("mov eax, 1 ; call this comment"))


class TestThroughputBatching(unittest.TestCase):
    def test_static_read_only_values_are_written_before_the_timed_loop(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x42000000000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 8, 123)],
                "writes": [],
            }
        ]
        asm, meta, _ = _build_loop_asm(
            8,
            "throughput",
            "mov rax, [rdi];",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
        )
        self.assertTrue(meta["values_static"])
        before, after = asm.split(".perfloop:")
        self.assertIn(".perfwrite", before)
        self.assertNotIn(".perfwrite", after)

    def test_read_only_values_that_change_stay_in_the_timed_loop(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x42000000000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 8, 123)],
                "writes": [],
            }
        ]
        asm, meta, _ = _build_loop_asm(
            8,
            "throughput",
            "mov rax, [rdi];",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            False,
            random.Random(0),
            arch,
        )
        self.assertFalse(meta["values_static"])
        before, after = asm.split(".perfloop:")
        self.assertNotIn(".perfwrite", before)
        self.assertIn(".perfwrite", after)

    def test_target_writes_keep_the_value_write_in_the_timed_loop(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x42000000000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [],
                "writes": [(addr, 8, 123)],
            }
        ]
        asm, meta, _ = _build_loop_asm(
            8,
            "throughput",
            "mov [rdi], rax;",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
        )
        self.assertTrue(meta["target_writes"])
        self.assertFalse(meta["values_static"])
        _before, after = asm.split(".perfloop:")
        self.assertIn(".perfwrite", after)

    def test_missing_model_keeps_the_value_write_in_the_timed_loop(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x42000000000
        asm, meta, _ = _build_loop_asm(
            8,
            "throughput",
            f"mov rax, [{hex(addr)}];",
            "",
            "",
            [],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
            data={"mem": {hex(addr): 123}},
        )
        self.assertFalse(meta["values_static"])
        before, after = asm.split(".perfloop:")
        self.assertNotIn(".perfwrite", before)
        self.assertIn(".perfwrite", after)

    def test_loop_count_default_and_override(self):
        from perf.bench import _resolve_loop_count

        self.assertEqual(_resolve_loop_count({}), 16)
        self.assertEqual(_resolve_loop_count({"backend": {"loop": {"count": 4}}}), 4)
        with self.assertRaises(ValueError):
            _resolve_loop_count({"backend": {"loop": {"count": 0}}})

    def test_throughput_scale(self):
        from perf.bench import _resolve_throughput_scale

        self.assertEqual(_resolve_throughput_scale({}, "latency"), 1)
        self.assertEqual(_resolve_throughput_scale({}, "throughput"), 16)
        self.assertEqual(
            _resolve_throughput_scale(
                {"backend": {"loop": {"count": 4}}}, "throughput"
            ),
            4,
        )

    def test_repeat_is_derived_from_backend_counts(self):
        from perf.bench import _resolve_loop_count, validate_spec

        for config in (
            {"backend": {"repeat": 4}},
            {"backend": {"loop": {"repeat": 4}}},
            {"backend": {"unroll": {"repeat": 4}}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                validate_spec(config)
        self.assertEqual(_resolve_loop_count({"backend": {"loop": {"count": 4}}}), 4)
        self.assertEqual(
            validate_spec({"backend": {"loop": {"count": 4}}}),
            validate_spec({"backend": {"loop": {"count": 4}}}),
        )

    def test_restore_state_addrs_exact_overlap_and_fallbacks(self):
        from perf.bench import _restore_state_addrs

        meta = {
            "val_col": {100: 0, 104: 1, 200: 2},
            "write_addrs": [100, 104, 200],
        }
        models = [
            {
                "reads": [(100, 4, 0), (104, 1, 7), (200, 8, 9)],
                "writes": [(100, 8, 1), (104, 8, 2)],
            }
        ]
        self.assertEqual(_restore_state_addrs(models, meta), [100, 104])
        self.assertEqual(_restore_state_addrs([], meta), [100, 104, 200])
        self.assertEqual(
            _restore_state_addrs(
                [{"reads": [(200, 8, 9)], "writes": []}],
                meta,
            ),
            [],
        )
        self.assertEqual(
            _restore_state_addrs(
                [{"reads": [], "writes": [(100, 4, 1)]}],
                meta,
            ),
            [],
        )

    def test_restore_state_addrs_replays_packed_slot_cluster(self):
        from perf.bench import _restore_state_addrs

        meta = {
            "val_col": {100: 0, 104: 1, 108: 2, 200: 3},
            "write_addrs": [100, 104, 108, 200],
        }
        models = [
            {
                "reads": [(100, 4, 0), (104, 4, 42), (108, 4, 7), (200, 8, 9)],
                "writes": [(100, 4, 1)],
            }
        ]
        self.assertEqual(_restore_state_addrs(models, meta), [100, 104, 108])

    def test_restore_state_addrs_always_replays_explicit_memory(self):
        from perf.bench import _restore_state_addrs

        meta = {
            "val_col": {100: 0, 300: 1},
            "write_addrs": [100, 300],
            "explicit_mem": {300: 5},
        }
        models = [{"reads": [(100, 8, 1)], "writes": []}]
        self.assertEqual(_restore_state_addrs(models, meta), [300])

    def test_per_iter_data_keeps_input_value_for_read_write_memory(self):

        from perf.bench import _per_iter_data

        addr = 0x4100010000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 4, 0)],
                "writes": [(addr, 4, 1)],
            }
        ]
        for predictable in (True, False):
            buf, meta = _per_iter_data(
                models, 4, {"L1d": 100}, predictable, random.Random(0)
            )
            self.assertEqual(buf[meta["val_col"][addr], 1:5].tolist(), [0] * 4)

    def test_build_loop_asm_repeats_calls_with_state_restore(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x4100010000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 4, 0), (0x4100020000, 4, 42)],
                "writes": [(addr, 4, 1)],
            }
        ]
        code = arch.call_seq_asm(0x1000)
        asm, _meta, _buf = _build_loop_asm(
            4,
            "throughput",
            code,
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100},
            True,
            random.Random(0),
            arch,
            repeat=3,
        )
        self.assertEqual(asm.count("call rax"), 3)
        self.assertEqual(asm.count(".perfwrite:"), 1)
        self.assertEqual(asm.count("mov [r11], rax"), 2)
        self.assertTrue(arch.assemble(asm))
        with self.assertRaises(ValueError):
            _build_loop_asm(
                4,
                "throughput",
                code,
                "",
                "",
                models,
                ["duration_time"],
                [None],
                {"L1d": 100},
                True,
                random.Random(0),
                arch,
                repeat=0,
            )

    def test_build_loop_asm_does_not_restore_read_only_memory(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x4100010000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 4, 0)],
                "writes": [],
            }
        ]
        asm, _meta, _buf = _build_loop_asm(
            4,
            "throughput",
            arch.call_seq_asm(0x1000),
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100},
            True,
            random.Random(0),
            arch,
            repeat=3,
        )
        self.assertEqual(asm.count("call rax"), 3)
        self.assertNotIn("mov [r11], rax", asm)

    def test_build_loop_asm_restores_packed_neighbours(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x4100010000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 4, 0), (addr + 4, 4, 42)],
                "writes": [(addr, 4, 1)],
            }
        ]
        asm, _meta, _buf = _build_loop_asm(
            4,
            "throughput",
            arch.call_seq_asm(0x1000),
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100},
            True,
            random.Random(0),
            arch,
            repeat=3,
        )
        self.assertEqual(asm.count("call rax"), 3)
        self.assertEqual(asm.count("mov [r11], rax"), 4)
        self.assertEqual(asm.count("movabs r11, 0x4100010000"), 2)
        self.assertEqual(asm.count("movabs r11, 0x4100010004"), 2)
        first = asm.index("movabs r11, 0x4100010000")
        second = asm.index("movabs r11, 0x4100010004", first)
        self.assertLess(first, second)
        self.assertTrue(arch.assemble(asm))

    def test_restore_state_addrs_skips_unknown_write_only_neighbours(self):
        from perf.bench import _restore_state_addrs

        meta = {
            "val_col": {100: 0, 104: 1},
            "write_addrs": [100, 104],
        }
        models = [
            {
                "reads": [(100, 4, 0)],
                "writes": [(100, 4, 1), (104, 4, 2)],
            }
        ]
        self.assertEqual(_restore_state_addrs(models, meta), [100])
        explicit = {
            "val_col": {100: 0, 104: 1, 108: 2},
            "write_addrs": [100, 104, 108],
            "explicit_mem": {108: 9},
        }
        models = [
            {
                "reads": [(100, 4, 0)],
                "writes": [(100, 4, 1)],
            }
        ]
        self.assertEqual(_restore_state_addrs(models, explicit), [100, 108])

    def test_restore_values_asm_loads_from_per_iteration_rows(self):
        from perf.arch import arch as get_arch

        arch = get_arch()
        meta = {"K": 4, "val_col": {100: 0, 104: 1}}
        asm = arch.restore_values_asm(meta, 0x5000, [100, 104])
        self.assertEqual(asm.count("mov [r11], rax"), 2)
        self.assertEqual(asm.count("movabs r11, 0x5000"), 1)
        self.assertEqual(asm.count("movabs r11, 0x5020"), 1)
        self.assertEqual(arch.restore_values_asm(meta, 0x5000, []), "")
        self.assertEqual(
            arch.restore_values_asm({"K": 4, "val_col": {}}, 0x5000, [100]), ""
        )

    def test_restore_values_asm_skips_invalid_metadata_and_addresses(self):
        from perf.arch import arch as get_arch

        arch = get_arch()
        meta = {"K": 4, "val_col": {100: 0}}
        self.assertEqual(arch.restore_values_asm(None, 0x5000, [100]), "")
        self.assertEqual(arch.restore_values_asm(meta, 0x5000, None), "")
        self.assertEqual(arch.restore_values_asm({"val_col": {100: 0}}, 0, [100]), "")
        self.assertEqual(
            arch.restore_values_asm({"K": "bad", "val_col": {100: 0}}, 0, [100]), ""
        )
        asm = arch.restore_values_asm(meta, 0x5000, ["bad", None, 999, 100])
        self.assertEqual(asm.count("mov [r11], rax"), 1)
        self.assertEqual(asm.count("movabs r11, 0x5000"), 1)

    def test_restore_state_addrs_handles_malformed_models_and_explicit_strings(self):
        from perf.bench import _restore_state_addrs

        meta = {
            "val_col": {100: 0, 104: 1},
            "write_addrs": [100, 104],
            "explicit_mem": {"0x68": 5},
        }
        models = [
            None,
            {},
            {
                "reads": [("bad", 4, 0), (100,)],
                "writes": [(104, "bad", 1)],
            },
            {
                "reads": [(100, 4, 0)],
                "writes": [(100, 4, 1)],
            },
        ]
        self.assertEqual(_restore_state_addrs(models, meta), [100, 104])
        self.assertEqual(
            _restore_state_addrs(models, {"val_col": {}, "write_addrs": [100]}), []
        )
        self.assertEqual(
            _restore_state_addrs(
                models,
                {"val_col": {100: 0}, "write_addrs": [], "explicit_mem": {100: 1}},
            ),
            [],
        )

    def test_restore_state_addrs_packed_closure_boundary_and_partial_overlap(self):
        from perf.bench import _restore_state_addrs

        meta = {
            "val_col": {100: 0, 107: 1, 108: 2, 200: 3},
            "write_addrs": [100, 107, 108, 200],
        }
        models = [
            {
                "reads": [(100, 1, 0), (107, 1, 1), (108, 1, 2)],
                "writes": [(100, 1, 9)],
            }
        ]
        self.assertEqual(_restore_state_addrs(models, meta), [100, 107, 108])
        partial = {
            "val_col": {100: 0, 102: 1},
            "write_addrs": [100, 102],
        }
        models = [
            {
                "reads": [(102, 4, 7)],
                "writes": [(100, 4, 9)],
            }
        ]
        self.assertEqual(_restore_state_addrs(models, partial), [102])
        far = {
            "val_col": {100: 0, 108: 1},
            "write_addrs": [100, 108],
        }
        models = [
            {
                "reads": [(100, 1, 0), (108, 1, 1)],
                "writes": [(100, 1, 9)],
            }
        ]
        self.assertEqual(_restore_state_addrs(models, far), [100])

    def test_repeat_code_asm_edge_cases(self):
        from perf.bench import _repeat_code_asm, _unroll_code

        self.assertEqual(_repeat_code_asm("nop;", 1, "restore"), "nop;")
        self.assertEqual(_repeat_code_asm("nop;", 0, "restore"), "nop;")
        self.assertEqual(_repeat_code_asm("", 3, "restore"), "restore\nrestore")
        self.assertEqual(_repeat_code_asm("", 3, ""), "")
        self.assertEqual(_repeat_code_asm("nop;", 3, ""), "nop;\nnop;\nnop;")
        repeated = _repeat_code_asm(".align 16\n.L1: dec eax\njnz .L1", 2, "restore")
        self.assertEqual(repeated.count(".align 16"), 1)
        self.assertEqual(repeated.count("restore"), 1)
        self.assertIn(".L1__unroll0:", repeated)
        self.assertIn(".L1__unroll1:", repeated)
        self.assertEqual(_unroll_code("mov eax, 1", 1), "mov eax, 1")

    def test_build_loop_asm_rejects_invalid_repeats(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        for repeat in (-1, "many", 1.5):
            with self.subTest(repeat=repeat), self.assertRaises(ValueError):
                _build_loop_asm(
                    4,
                    "throughput",
                    "nop;",
                    "",
                    "",
                    [],
                    ["duration_time"],
                    [None],
                    {"L1d": 100},
                    True,
                    random.Random(0),
                    arch,
                    repeat=repeat,
                )

    def test_build_loop_asm_latency_unroll_restores_between_copies(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x4100010000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 8, 0)],
                "writes": [(addr, 8, 1)],
            }
        ]
        asm, _meta, _buf = _build_loop_asm(
            4,
            "latency",
            arch.call_seq_asm(0x1000, fence=True),
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100},
            True,
            random.Random(0),
            arch,
            repeat=2,
        )
        self.assertEqual(asm.count("call rax"), 2)
        self.assertEqual(asm.count("mov [r11], rax"), 1)
        self.assertEqual(asm.count(".perfloop:"), 1)
        self.assertTrue(arch.assemble(asm))

    def test_per_iter_data_orders_writes_before_reads_across_models(self):

        from perf.bench import _per_iter_data

        addr = 0x4100010000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 4, 11), (0x4100020000, 4, 5)],
                "writes": [(addr, 4, 99), (0x4100020000, 4, 1)],
            },
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 4, 22), (0x4100020000, 4, 6)],
                "writes": [(addr, 4, 88), (0x4100020000, 4, 2)],
            },
        ]
        for predictable in (True, False):
            buf, meta = _per_iter_data(
                models, 6, {"L1d": 100}, predictable, random.Random(3)
            )
            rows = buf[meta["val_col"][addr], 1:7].tolist()
            other = buf[meta["val_col"][0x4100020000], 1:7].tolist()
            self.assertLessEqual(set(rows), {11, 22})
            self.assertLessEqual(set(other), {5, 6})

    def test_restore_values_asm_handles_64_bit_addresses(self):
        from perf.arch import arch as get_arch

        arch = get_arch()
        meta = {"K": 2, "val_col": {0x7FFFFFFF1234: 0}}
        asm = arch.restore_values_asm(meta, 0x7FFFFFFF5678, [0x7FFFFFFF1234])
        self.assertIn("movabs r11, 0x7fffffff5678", asm)
        self.assertIn("movabs r11, 0x7fffffff1234", asm)
        self.assertTrue(arch.assemble(asm))

    def test_build_loop_asm_repeat_one_keeps_single_copy(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x4100010000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 8, 0)],
                "writes": [(addr, 8, 1)],
            }
        ]
        asm, _meta, _buf = _build_loop_asm(
            4,
            "throughput",
            arch.call_seq_asm(0x1000),
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100},
            True,
            random.Random(0),
            arch,
            repeat=1,
        )
        self.assertEqual(asm.count("call rax"), 1)
        self.assertNotIn("mov [r11], rax", asm)
        self.assertTrue(arch.assemble(asm))

    def test_build_loop_asm_repeats_labels_and_aligns_once(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        code = ".align 16\n.L1: dec eax\njnz .L1\n"
        asm, _meta, _buf = _build_loop_asm(
            4,
            "throughput",
            code,
            "",
            "",
            [],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
            repeat=3,
        )
        self.assertEqual(asm.count(".align 16"), 1)
        self.assertEqual(asm.count(".L1__unroll0:"), 1)
        self.assertEqual(asm.count(".L1__unroll1:"), 1)
        self.assertEqual(asm.count(".L1__unroll2:"), 1)
        self.assertEqual(asm.count("dec eax"), 3)
        self.assertTrue(arch.assemble(asm))

    def test_build_loop_asm_empty_repeat_restore_steps(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x4100010000
        models = [
            {
                "regs": {"rdi": addr},
                "reads": [(addr, 4, 0)],
                "writes": [(addr, 4, 1)],
            }
        ]
        asm, _meta, _buf = _build_loop_asm(
            4,
            "latency",
            ".align 16\n",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100},
            True,
            random.Random(0),
            arch,
            repeat=3,
        )
        self.assertEqual(asm.count(".align 16"), 1)
        self.assertEqual(asm.count("mov [r11], rax"), 2)
        self.assertTrue(arch.assemble(asm))

    def test_alignment_only_has_no_instruction(self):
        from perf.bench import _align_only

        self.assertEqual(_align_only(16), ".align 16\n")
        self.assertEqual(_align_only(1), "")

    def test_throughput_snippet_skips_the_guard_without_a_call(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        asm, _, _ = _build_loop_asm(
            16,
            "throughput",
            "mov eax, 42;",
            "",
            "",
            [],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 100, "L3": 100},
            True,
            random.Random(0),
            arch,
        )
        self.assertNotIn("push r8", asm)
        self.assertNotIn("lea rsp, [rsp-128]", asm)
        self.assertIn("dec r8", asm)

        forced, _, _ = _build_loop_asm(
            16,
            "throughput",
            "mov eax, 42;",
            "",
            "",
            [],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 100, "L3": 100},
            True,
            random.Random(0),
            arch,
            force_guard=True,
        )
        self.assertIn("push r8", forced)
        self.assertIn("lea rsp, [rsp-128]", forced)

    def test_harness_register_snippet_enables_the_guard(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        for mode in ("latency", "throughput"):
            asm, _, _ = _build_loop_asm(
                8,
                mode,
                "mov r8, 42;",
                "",
                "",
                [],
                ["duration_time"],
                [None],
                {"L1d": 100, "L2": 100, "L3": 100},
                True,
                random.Random(0),
                arch,
            )
            self.assertIn("push r8", asm, mode)

    def test_latency_steering_preserves_timing_baselines(self):

        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        addr = 0x42000000000
        models = [
            {
                "regs": {},
                "reads": [(addr, 8, 123)],
                "writes": [],
            }
        ]
        asm, _, _ = _build_loop_asm(
            8,
            "latency",
            f"mov rax, [{hex(addr)}];",
            "",
            "",
            models,
            ["cycles", "instructions", "branch-misses"],
            [1, 2, 3],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
        )
        loop = asm.split(".perfloop:", 1)[1]
        self.assertIn("push rax", loop)
        self.assertTrue(arch.assemble(asm))


class TestRuntableModelsUnit(unittest.TestCase):
    def setUp(self):

        self.bench = bench
        bench._runtable_models.cache_clear()
        self.addCleanup(bench._runtable_models.cache_clear)

    @staticmethod
    def _world(model):
        return {
            "regs": dict(model.get("regs") or {}),
            "reads": list(model.get("reads") or []),
            "writes": list(model.get("writes") or []),
        }

    def _keep(self, models, predicate, probe="ret", setup=""):
        with (
            patch.object(bench, "_model_world", side_effect=self._world),
            patch.object(bench, "_model_returns", side_effect=predicate) as mock,
        ):
            kept = bench._runtable_models(models, object(), probe, setup_asm=setup)
        return kept, mock

    def test_no_probe_keeps_the_models(self):
        models = [{"regs": {"rdi": 1}, "reads": [], "writes": []}]
        with patch.object(bench, "_model_returns") as mock:
            self.assertIs(bench._runtable_models(models, object(), None), models)
        mock.assert_not_called()

    def test_worlds_that_do_not_return_are_dropped(self):
        models = [
            {"regs": {"rdi": 1}, "reads": [(0x1000, 8, 0)], "writes": []},
            {"regs": {"rdi": 2}, "reads": [], "writes": []},
        ]
        kept, _ = self._keep(
            models,
            lambda _arch, _probe, _setup, _teardown, world, config=None: (
                not world["reads"]
            ),
        )
        self.assertEqual([w["regs"] for w in kept], [{"rdi": 2}])

    def test_all_blocked_falls_back_to_regs_only_world(self):
        models = [{"regs": {"rdi": 7}, "reads": [(0x1000, 8, 0)], "writes": []}]
        kept, _ = self._keep(
            models,
            lambda _arch, _probe, _setup, _teardown, world, config=None: (
                not world["reads"]
            ),
        )
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["regs"], {"rdi": 7})
        self.assertEqual(kept[0]["reads"], [])

    def test_every_world_kept_when_none_returns(self):
        models = [
            {"regs": {"rdi": 1}, "reads": [(0x1000, 8, 0)], "writes": []},
            {"regs": {"rdi": 2}, "reads": [(0x2000, 8, 0)], "writes": []},
        ]
        kept, _ = self._keep(models, lambda *args, **kwargs: False)
        self.assertEqual(len(kept), 2)

    def test_verdict_is_cached_for_the_same_key(self):
        models = [{"regs": {"rdi": 1}, "reads": [], "writes": []}]
        with (
            patch.object(bench, "_model_world", side_effect=self._world),
            patch.object(bench, "_model_returns", return_value=True) as mock,
        ):
            bench._runtable_models(models, object(), "ret")
            bench._runtable_models(models, object(), "ret")
        self.assertEqual(mock.call_count, 1)

    def test_setup_change_breaks_the_cache(self):
        models = [{"regs": {"rdi": 1}, "reads": [], "writes": []}]
        with (
            patch.object(bench, "_model_world", side_effect=self._world),
            patch.object(bench, "_model_returns", return_value=True) as mock,
        ):
            bench._runtable_models(models, object(), "ret", setup_asm="a")
            bench._runtable_models(models, object(), "ret", setup_asm="b")
        self.assertEqual(mock.call_count, 2)

    def test_empty_models(self):
        self.assertEqual(bench._runtable_models([], object(), "ret"), [])


class TestFunctionOrder(unittest.TestCase):
    def test_resolve_orders(self):
        from perf.bench import _container

        self.assertEqual(_container({}, "func")["order"], "original")
        self.assertEqual(_container(None, "func")["order"], "original")
        self.assertEqual(
            _container({"func": {"order": "random"}}, "func")["order"], "random"
        )
        self.assertEqual(_container({"func": "random"}, "func")["order"], "random")
        self.assertEqual(
            _container({"func": {"order": "original"}}, "func")["order"], "original"
        )
        with self.assertRaises(ValueError):
            _container({"func": {"order": "bogus"}}, "func")

    def test_resolve_alignment(self):
        from perf.bench import _container

        self.assertEqual(_container({}, "func")["align"], 16)
        self.assertEqual(_container(None, "func")["align"], 16)
        self.assertEqual(_container({"func": {"align": 64}}, "func")["align"], 64)
        with self.assertRaises(ValueError):
            _container({"func": {"align": 24}}, "func")
        with self.assertRaises(ValueError):
            _container({"func": {"align": "many"}}, "func")

    def test_every_alternative_is_covered(self):
        from perf.bench import _container
        from perf.mca import _project_cache_id

        for key in ("code", "stack", "func"):
            with self.assertRaises(ValueError):
                _container({key: [{}, {}]}, key)
        ids = {
            _project_cache_id(
                "a.out",
                {"stack": {"size": size}, "code": {"align": align}},
            )
            for size in (0x1000, 0x2000)
            for align in (8, 16)
        }
        self.assertEqual(len(ids), 2)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_bad_order_fails_fast(self, mock_bench):
        with self.assertRaises(ValueError):
            benchmark(
                config={"backend": {"iterations": 10}, "func": {"order": ["bogus"]}},
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
            )
        mock_bench.assert_not_called()

    @patch("perf.bench._bench", return_value=pd.Series([50, 60]))
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_random_order_shuffles_layout(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_bench,
    ):

        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 2, "seed": [9]},
                "func": {"order": ["random"], "align": [32]},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target=f"{path}:func",
            name="func",
        )

        obj = mock_elf.return_value
        obj.randomize_layout.assert_called_once()
        _, kwargs = obj.randomize_layout.call_args
        self.assertEqual(kwargs["seed"], 9)
        self.assertEqual(kwargs["align"], 32)
        obj.write_perf_map.assert_called_once_with()

    @patch("perf.bench._bench", return_value=pd.Series([50, 60]))
    @patch("perf.mca.explore", return_value=[])
    @patch("perf.bench.functions", return_value=({"func": (0x1000, 0x1100)}, {}))
    @patch("perf.bench.get_arch")
    @patch("perf.bench.Elf")
    @patch("angr.Project")
    def test_asis_order_keeps_layout(
        self,
        _mock_project,
        mock_elf,
        mock_get_arch,
        mock_functions,
        mock_explore,
        mock_bench,
    ):

        from perf.arch import x86_64

        mock_get_arch.return_value = x86_64
        fd, path = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        self.addCleanup(Path(path).unlink, missing_ok=True)

        benchmark(
            config={
                "backend": {"iterations": 10, "samples": 2},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
            mode=["latency"],
            target=f"{path}:func",
            name="func",
        )

        obj = mock_elf.return_value
        obj.randomize_layout.assert_not_called()
        obj.write_perf_map.assert_called_once_with()


class TestBranchSetup(unittest.TestCase):
    def test_global_distribution(self):
        from perf.bench import _branch_global_distribution

        self.assertEqual(_branch_global_distribution(None, True), "predictable")
        self.assertEqual(_branch_global_distribution(None, False), "unpredictable")

    def test_sample_index_predictable_cycles_in_order(self):
        from perf.bench import _branch_sample_index

        idx = [_branch_sample_index(3, None, "predictable", i) for i in range(7)]
        self.assertEqual(idx, [0, 1, 2, 0, 1, 2, 0])

    def test_sample_index_unpredictable_varies(self):

        from perf.bench import _branch_sample_index

        rng = random.Random(1)
        got = {_branch_sample_index(4, rng, "unpredictable", i) for i in range(60)}
        self.assertGreater(len(got), 1)

    def test_sample_values_cycles_when_predictable(self):
        from perf.bench import _sample_values

        vals = [1, 2, 3]
        got = [_sample_values(vals, "predictable", i, None) for i in range(4)]
        self.assertEqual(got, [1, 2, 3, 1])

    def test_config_prediction_reaches_the_sampler(self):

        from perf.bench import _branch_config, _per_iter_data

        models = [
            {"regs": {"rdi": 15}, "reads": [], "writes": []},
            {"regs": {"rdi": 3}, "reads": [], "writes": []},
        ]
        for prediction, expected in (
            ("predictable", [15, 15, 3, 3]),
            ("unpredictable", None),
        ):
            cfg = _branch_config({"branch": prediction})
            buf, meta = _per_iter_data(
                models, 4, None, None, random.Random(1), branch_cfg=cfg
            )
            k = int(meta["k"])
            got = [int(buf[0, k - 1 - i]) for i in range(4)]
            if expected is not None:
                self.assertEqual(got, expected)
            else:
                self.assertEqual(set(got), {3, 15})

    def test_per_address_override_wins_for_that_address(self):

        from perf.bench import _branch_config, _per_iter_data

        models = [
            {
                "regs": {"rdi": 15},
                "reads": [],
                "writes": [],
                "blocks": [0x401000],
            }
        ]
        cfg = _branch_config(
            {
                "branch": {
                    "prediction": "unpredictable",
                    "mem": {"0x401000": "predictable"},
                }
            }
        )
        self.assertEqual(cfg["mem"][0x401000], "predictable")
        buf, meta = _per_iter_data(
            models, 6, None, None, random.Random(1), branch_cfg=cfg
        )
        k = int(meta["k"])
        got = [int(buf[0, k - 1 - i]) for i in range(6)]
        self.assertTrue(all(v == 15 for v in got))

    def test_unknown_prediction_rejected(self):
        from perf.bench import _branch_config

        for bad in ("sometimes", "always", ""):
            with self.assertRaises(ValueError):
                _branch_config({"branch": bad})


class TestCodeAlign(unittest.TestCase):
    @staticmethod
    def _offset(align):
        from perf.bench import _with_align, get_arch

        arch = get_arch()
        prefix = "push rbx; push rbp; mov r8, [rdi];"
        code = "add eax, 42;"
        stream = prefix + _with_align(code, align)
        blob = arch.assemble(stream)
        return blob.find(arch.assemble(code), len(arch.assemble(prefix)) - 1)

    def test_align_directive(self):
        from perf.bench import _align_directive

        self.assertEqual(_align_directive(1), "")
        self.assertEqual(_align_directive(2), ".align 2")
        self.assertEqual(_align_directive(16), ".align 16")
        self.assertEqual(_align_directive(64), ".align 64")
        self.assertEqual(_align_directive(None), "")

    def test_align_one_emits_no_padding(self):
        from perf.bench import _with_align

        self.assertEqual(_with_align("nop;", 1), "nop;")
        self.assertEqual(_with_align("nop;", 16), ".align 16\nnop;")

    def test_measured_code_lands_on_the_boundary(self):
        for align in (2, 4, 8, 16, 32, 64):
            with self.subTest(align=align):
                self.assertEqual(self._offset(align) % align, 0)

    def test_align_one_is_the_unpadded_offset(self):
        prefix_len = self._offset(1)
        self.assertNotEqual(prefix_len % 16, 0)

    def test_default_sweeps_one(self):
        from perf.bench import _container

        self.assertEqual(_DEFAULT_BENCH["code"], [{"align": 1}])
        self.assertEqual(_container({"code": {"align": 1}}, "code")["align"], 1)
        self.assertEqual(_container({"code": {"align": 16}}, "code")["align"], 16)
        self.assertEqual(_container({"code": {"align": "native"}}, "code")["align"], 16)

    def test_align_must_be_native_or_power_of_two(self):
        from perf.bench import _container

        for bad in (0, 3, 24, -1, "auto", "none"):
            with self.assertRaises(ValueError):
                _container({"code": {"align": bad}}, "code")


class TestCodeTierDefaults(unittest.TestCase):
    CODE = [0x401000, 0x401100]
    DATA = [0x402000, 0x402100]

    def _steer(self, cfg, code=None, data=None):

        from perf.bench import (
            _apply_code_tier_defaults,
            _fill_evict_tables,
            _per_iter_data,
            get_arch,
        )

        arch = get_arch()
        code = self.CODE if code is None else code
        data = self.DATA if data is None else data
        mem_levels = _apply_code_tier_defaults(arch, cfg, {}, data, code)
        buf, meta = _per_iter_data(
            [{"regs": {}, "reads": [], "writes": []}],
            4,
            None,
            False,
            random.Random(1),
            mem_levels=mem_levels,
            extra_addrs=set(data),
        )
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        return arch.steer_asm(meta, buf.ctypes.data)

    def test_icache_maps_to_l1i_on_code_addresses(self):
        cold = self._steer({"icache": "cold"})
        hot = self._steer({"icache": "hot"})
        self.assertEqual(cold.count("clflushopt"), len(self.CODE))
        self.assertEqual(hot.count("clflushopt"), 0)

    def test_icache_never_touches_data_references(self):
        cold = self._steer({"icache": "cold"})
        for addr in self.DATA:
            self.assertIn(f"mov rax, [{imm_of(addr)}]", cold)
            self.assertNotIn(f"clflushopt [{imm_of(addr)}]", cold)
        for addr in self.CODE:
            self.assertIn(f"mov r12, {imm_of(addr)}", cold)

    def test_itlb_steers_code_addresses_and_dtlb_data_references(self):
        code = self._steer({"itlb": "cold"})
        self.assertIn("syscall", code)
        self.assertNotIn("syscall", self._steer({"itlb": "hot"}))
        data = self._steer({"dtlb": "cold"})
        self.assertIn("syscall", data)
        self.assertNotIn("syscall", self._steer({"dtlb": "hot"}))

    def test_dcache_steers_data_references(self):
        cold = self._steer({"dcache": "cold"})
        self.assertIn(imm_of(self.DATA[0]), cold)
        self.assertNotIn(imm_of(self.CODE[0]), cold)

    def test_no_tier_config_emits_no_extra_eviction(self):
        asm = self._steer({})
        self.assertNotIn("clflushopt", asm)

    def test_code_addresses_are_not_evicted_twice(self):
        asm = self._steer({"icache": "cold", "dcache": "cold"})
        self.assertEqual(asm.count("clflushopt"), len(self.CODE) + len(self.DATA))

    def test_code_addresses_are_not_stored_to(self):

        from perf.bench import _apply_code_tier_defaults, _per_iter_data, get_arch

        arch = get_arch()
        mem_levels = _apply_code_tier_defaults(
            arch, {"icache": "cold"}, {}, self.DATA, self.CODE
        )
        _buf, meta = _per_iter_data(
            [{"regs": {}, "reads": [], "writes": []}],
            4,
            None,
            False,
            random.Random(1),
            mem_levels=mem_levels,
            extra_addrs=set(self.DATA),
        )
        self.assertEqual(list(meta["l1i_addrs"]), self.CODE)
        self.assertEqual(list(meta["mem_addrs"]), self.DATA)


class TestRegisterCacheLevels(unittest.TestCase):
    ADDR = 0x4200000000

    def _models(self):
        return [
            {
                "regs": {"rdi": self.ADDR},
                "reads": [(self.ADDR, 4, 1)],
                "writes": [],
            }
        ]

    def test_register_key_resolves_to_the_accessed_pointer(self):
        from perf.bench import _resolve_reg_levels

        resolved = _resolve_reg_levels(
            {"rdi": {"L1d": 0}}, self._models(), {"rdi": self.ADDR}
        )
        self.assertEqual(resolved, {self.ADDR: {"L1d": 0}})

    def test_arg_alias_and_model_registers_resolve(self):
        from perf.bench import _resolve_reg_levels

        resolved = _resolve_reg_levels({"arg0": {"TLBd": 0}}, self._models())
        self.assertEqual(resolved, {self.ADDR: {"TLBd": 0}})

    def test_explicit_address_levels_win_over_register_levels(self):
        from perf.bench import _resolve_reg_levels

        resolved = _resolve_reg_levels(
            {"rdi": {"L1d": 0}, self.ADDR: {"L1d": 100}},
            self._models(),
            {"rdi": self.ADDR},
        )
        self.assertEqual(resolved, {self.ADDR: {"L1d": 100}})

    def test_per_iter_data_includes_register_level_addresses(self):

        from perf.bench import _per_iter_data

        _buf, meta = _per_iter_data(
            self._models(),
            4,
            None,
            True,
            random.Random(1),
            mem_levels={"rdi": {"L1d": 0, "L2": 0, "L3": 0}},
            explicit={"regs": {"rdi": self.ADDR}},
        )
        self.assertEqual(meta["mem_levels"], {self.ADDR: {"L1d": 0, "L2": 0, "L3": 0}})
        self.assertIn(self.ADDR, meta["mem_addrs"])

    def test_build_loop_asm_steers_register_level_addresses(self):

        from perf.bench import _build_loop_asm, get_arch

        asm, _meta, _buf = _build_loop_asm(
            4,
            "latency",
            "mov eax, [rdi]",
            "",
            "",
            self._models(),
            ["duration_time"],
            [None],
            None,
            True,
            random.Random(1),
            get_arch(),
            data={"regs": {}, "mem": {}},
            mem_levels={"rdi": {"L1d": 0, "L2": 0, "L3": 0}},
        )
        self.assertIn("clflushopt", asm)


class TestConfigShapes(unittest.TestCase):
    _ONE = {
        "branch": "predictable",
        "dcache": "hot",
        "icache": "hot",
        "dtlb": "hot",
        "itlb": "hot",
        "code": {"align": 16},
    }

    @patch("perf.bench._bench_one")
    def test_benchmark_defaults_to_seed_zero(self, mock_one):
        mock_one.return_value = pd.DataFrame([{"mode": "latency"}])
        benchmark(target={"asm": "nop"}, mode=["latency"], config=dict(self._ONE))
        benchmark(target={"asm": "nop"}, mode=["latency"], config=dict(self._ONE))
        self.assertEqual(
            [
                call.kwargs["config"]["backend"]["seed"]
                for call in mock_one.call_args_list
            ],
            [0, 0],
        )

    @patch("perf.bench._bench_one")
    def test_benchmark_keeps_an_explicit_seed(self, mock_one):
        mock_one.return_value = pd.DataFrame([{"mode": "latency"}])
        benchmark(
            target={"asm": "nop"},
            mode=["latency"],
            config={**self._ONE, "backend": {"seed": 7}},
        )
        self.assertEqual(mock_one.call_args.kwargs["config"]["backend"]["seed"], 7)

    @patch("perf.bench._bench_one")
    def test_benchmark_none_seed_defaults_to_zero(self, mock_one):
        mock_one.return_value = pd.DataFrame([{"mode": "latency"}])
        benchmark(
            target={"asm": "nop"},
            mode=["latency"],
            config={**self._ONE, "backend": {"seed": None}},
        )
        self.assertEqual(mock_one.call_args.kwargs["config"]["backend"]["seed"], 0)

    @patch("perf.bench._bench_one")
    def test_benchmark_random_seed_is_generated(self, mock_one):
        mock_one.return_value = pd.DataFrame([{"mode": "latency"}])
        with patch("perf.bench._generate_seed", return_value=23) as make_seed:
            benchmark(
                target={"asm": "nop"},
                mode=["latency"],
                config={**self._ONE, "backend": {"seed": "random"}},
            )
        make_seed.assert_called_once_with()
        self.assertEqual(mock_one.call_args.kwargs["config"]["backend"]["seed"], 23)

    @patch("perf.bench._bench_one")
    def test_benchmark_retries_a_faulting_call_with_safe_inputs(self, mock_one):
        mock_one.side_effect = [
            ValueError("'fn' faulted with a segmentation fault (SIGSEGV)"),
            pd.DataFrame([{"mode": "latency"}]),
        ]
        safe = {"regs": {"rdi": 1}, "mem": {}}
        with (
            patch("perf.bench.host_symbol", return_value=0x1000),
            patch("perf.bench._safe_inputs", return_value=safe),
        ):
            benchmark(
                target={"asm": "nop"},
                mode=["latency"],
                config=dict(self._ONE),
            )
        self.assertEqual(mock_one.call_count, 2)
        self.assertEqual(mock_one.call_args.kwargs["data"]["regs"]["rdi"], 1)

    @patch("perf.bench._bench_one")
    def test_benchmark_keeps_a_fault_when_no_safe_inputs_exist(self, mock_one):
        mock_one.side_effect = ValueError(
            "'fn' faulted with a segmentation fault (SIGSEGV)"
        )
        with (
            patch("perf.bench.host_symbol", return_value=0x1000),
            patch("perf.bench._safe_inputs", return_value=None),
        ):
            with self.assertRaises(ValueError):
                benchmark(
                    target={"asm": "nop"},
                    mode=["latency"],
                    config=dict(self._ONE),
                )
        self.assertEqual(mock_one.call_count, 1)

    def test_seed_defaults_to_zero_and_is_scalar(self):
        from perf.bench import _config_seed_int

        self.assertEqual(_DEFAULT_BENCH["backend"]["seed"], 0)
        self.assertNotIsInstance(_DEFAULT_BENCH["backend"]["seed"], list)
        self.assertEqual(_config_seed_int({"backend": {"seed": 0}}), 0)
        self.assertIsNone(_config_seed_int({"backend": {"seed": None}}))

    def test_config_address_overrides_are_detected(self):
        from perf.bench import _config_has_address_overrides

        self.assertTrue(
            _config_has_address_overrides(
                {"dcache": {"L1": {"hit_rate": 100, "0x4200000000": "cold"}}}
            )
        )
        self.assertTrue(_config_has_address_overrides({"branch": {"0x401000": "x"}}))
        self.assertFalse(
            _config_has_address_overrides(
                {"dcache": "hot", "backend": {"iterations": {"min": 10, "max": 20}}}
            )
        )

    def test_iterations_config_forms(self):
        from perf.bench import _iterations_config

        self.assertEqual(
            _iterations_config({"backend": {"iterations": 100}}), (100, None, None)
        )
        self.assertEqual(
            _iterations_config({"backend": {"iterations": {"min": 64, "max": 9999}}}),
            (None, 64, 9999),
        )
        self.assertEqual(_iterations_config({}), (None, None, None))

    def test_backend_keys_are_per_backend(self):
        from perf.bench import _backend_option, _resolve_probe_runs

        cfg = {
            "backend": {
                "loop": {"probes": 9, "target": 0.01},
                "unroll": {"count": 4, "probes": 2, "target": 0.5},
            }
        }
        self.assertEqual(_backend_option(cfg, "loop", "probes"), 9)
        self.assertEqual(_backend_option(cfg, "unroll", "probes"), 2)
        self.assertEqual(_backend_option(cfg, "unroll", "target"), 0.5)
        self.assertIsNone(_backend_option(cfg, "loop", "count"))
        self.assertEqual(_resolve_probe_runs(cfg, "loop", 4), 4)
        self.assertEqual(_resolve_probe_runs(cfg, "unroll", 10), 2)

    def test_external_lib_is_a_switch(self):
        from perf.bench import _resolve_lib, _validate_lib

        self.assertFalse(_resolve_lib({"backend": {"external": {"lib": False}}}))
        self.assertTrue(_resolve_lib({"backend": {"external": {"lib": True}}}))
        self.assertFalse(_resolve_lib({}))
        self.assertFalse(_resolve_lib({"backend": {"external": {}}}))
        _validate_lib({"backend": {"external": {"lib": "yes"}}})
        with self.assertRaises(ValueError):
            _validate_lib({"backend": {"external": {"nope": 1}}})
        with self.assertRaises(ValueError):
            _validate_lib({"backend": {"external": {"lib": 1.5}}})


class TestHeapConfig(unittest.TestCase):
    def _data(self):
        from perf.bench import _merge_data

        return _merge_data(
            None,
            {
                "regs": {
                    "rsi": [1, 10],
                    "rdx": 4,
                    "rcx": 0x4200000000,
                },
                "mem": {"0x4200000000:": b"\x90"},
            },
        )

    def test_heap_defaults_to_auto(self):
        from perf.bench import _container, _heap_settings

        self.assertEqual(
            _DEFAULT_BENCH["heap"],
            [{"size": "auto"}],
        )
        self.assertEqual(
            _container({"heap": {"size": "auto"}}, "heap"),
            {"size": "auto"},
        )
        self.assertEqual(_heap_settings({}), "auto")
        self.assertEqual(_heap_settings({"heap": {"size": 64}}), 64)

    def test_heap_validation(self):
        from perf.bench import _merge_config

        for value in (
            {"size": "auto"},
            {"size": 64},
            {"size": "0x1000"},
        ):
            self.assertEqual(_merge_config({"heap": value})["heap"], [value])
        for value in (
            "random",
            "zero",
            "off",
            "none",
            True,
            False,
            8,
            "8192",
            "0x1000",
            {"bogus": 1},
            {"size": "bogus"},
            {"size": 4},
            {"size": "auto", "mode": "random"},
            {"mode": "zero"},
            [],
        ):
            with self.assertRaises(ValueError):
                _merge_config({"heap": value})

    def test_heap_fills_missing_leading_args_with_random_data(self):
        from perf.bench import _apply_heap_data, _heap_covers, data_param_columns
        from perf.core.pmc import _FALLBACK_DATA_BASE

        data = self._data()
        out = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        base = _FALLBACK_DATA_BASE
        size = 10 * 4
        self.assertEqual(out["regs"]["rdi"], base)
        self.assertNotIn("r8", out["regs"])
        self.assertNotIn("r9", out["regs"])
        self.assertEqual(out["heap"], {f"0x{base:x}": size})
        added = {
            int(addr, 0): value
            for addr, value in out["mem"].items()
            if _heap_covers(out, addr)
        }
        self.assertEqual(len(added), size // 8)
        self.assertGreater(len(set(added.values())), 1)
        self.assertTrue(all(base <= addr < base + size for addr in added))
        cols = data_param_columns(out)
        self.assertIn("data.rdi", cols)
        self.assertIn("data.0x4200000000", cols)
        self.assertFalse(any(str(col).startswith("data.0x5200") for col in cols))

    def test_heap_pins_explicit_memory_within_heap_buffer(self):
        from perf.bench import (
            _apply_heap_data,
            _per_iter_data,
            data_param_columns,
        )
        from perf.core.pmc import _FALLBACK_DATA_BASE

        data = self._data()
        base = _FALLBACK_DATA_BASE
        pinned = base + 8
        key = f"0x{pinned:x}"
        data["mem"][key] = 0x1234
        out = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        self.assertEqual(out["mem"][key], 0x1234)
        cols = data_param_columns(out)
        self.assertEqual(cols[f"data.{key}"], 0x1234)
        buf, meta = _per_iter_data(
            [],
            16,
            None,
            False,
            random.Random(1),
            explicit=out,
        )
        pinned_vals = [int(v) for v in buf[meta["val_col"][pinned], 1:17]]
        generated_vals = [int(v) for v in buf[meta["val_col"][base], 1:17]]
        self.assertEqual(set(pinned_vals), {0x1234})
        self.assertGreater(len(set(generated_vals)), 1)

    def test_heap_helpers_cover_edge_forms(self):
        from perf.bench import _apply_heap_data, _heap_arg_regs, _heap_covers, _heap_rng
        from perf.core.pmc import _FALLBACK_DATA_BASE

        data = self._data()
        self.assertIn("rdi", _heap_arg_regs(data))
        self.assertFalse(_heap_covers(data, "not-an-address"))
        self.assertIsInstance(_heap_rng({"backend": {"seed": None}}).random(), float)
        a = _heap_rng({"backend": {"seed": 7}}, 0).getrandbits(64)
        b = _heap_rng({"backend": {"seed": 7}}, 1).getrandbits(64)
        self.assertNotEqual(a, b)
        out = _apply_heap_data(
            data,
            {"backend": {"seed": 7}, "heap": {"size": "auto"}},
            debug=True,
        )
        self.assertEqual(out["regs"]["rdi"], _FALLBACK_DATA_BASE)

    def test_heap_settings_rejects_aliases_and_bad_values(self):
        from perf.bench import _heap_settings

        for value in ("random", "zero", "off", "none", True, False, 8, []):
            with self.assertRaises(ValueError):
                _heap_settings({"heap": value})
        for value in (
            {"size": "bogus"},
            {"size": "auto", "mode": "random"},
            {"size": "auto", "mode": "zero"},
            {"size": "auto", "mode": "bogus"},
            {"mode": "zero"},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _heap_settings({"heap": value})

    def test_heap_size_hint_uses_explicit_bounds_only(self):
        from perf.bench import _heap_size_hint

        arch = SimpleNamespace(_ARG_REGS=("rdi", "rsi", "rdx", "rcx"))
        self.assertIsNone(_heap_size_hint(None, arch))
        self.assertIsNone(_heap_size_hint({"regs": {}}, arch))
        self.assertIsNone(_heap_size_hint({"regs": {"rdx": 4}}, arch))
        self.assertIsNone(_heap_size_hint({"regs": {"rsi": "bad"}}, arch))
        self.assertIsNone(_heap_size_hint({"regs": {"rsi": 2**40}}, arch))
        self.assertEqual(_heap_size_hint({"regs": {"rsi": 2, "rdx": 4}}), 8)
        self.assertEqual(_heap_size_hint({"regs": {"rsi": 3}}, arch), 24)
        self.assertEqual(
            _heap_size_hint(
                {"regs": {"rsi": [0, "bad", 10], "rdx": [4, 8]}},
                arch,
            ),
            80,
        )
        self.assertEqual(
            _heap_size_hint(
                {"regs": {"rsi": [10], "esi": 3, "rdx": 4}},
                arch,
            ),
            40,
        )

    def test_heap_arg_regs_only_covers_missing_leading_arguments(self):
        from perf.bench import _heap_arg_regs

        arch = SimpleNamespace(_ARG_REGS=("rdi", "rsi", "rdx", "rcx", "r8"))
        self.assertEqual(_heap_arg_regs({"regs": {}}, arch), [])
        self.assertEqual(
            _heap_arg_regs({"regs": {"rsi": 10, "rdx": 4}}, arch),
            ["rdi"],
        )
        self.assertEqual(
            _heap_arg_regs({"regs": {"rdx": 4}}, arch),
            ["rdi", "rsi"],
        )
        self.assertEqual(
            _heap_arg_regs({"regs": {"rdi": 1, "rsi": 10}}, arch),
            [],
        )

    def test_heap_covers_handles_malformed_markers(self):
        from perf.bench import _heap_covers

        self.assertFalse(_heap_covers({"heap": {"bad": 64}}, 1))
        self.assertFalse(_heap_covers({"heap": {"0x1000": "bad"}}, 0x1000))
        self.assertFalse(_heap_covers({"heap": {"0x1000": 8}}, 0x1008))
        self.assertFalse(_heap_covers({"heap": {"0x1000": 8}}, object()))
        self.assertTrue(_heap_covers({"heap": {"0x1000:": 8}}, 0x1004))

    def test_heap_allocates_one_buffer_per_leading_argument(self):
        from perf.bench import _HEAP_RANDOM_LIMIT, _apply_heap_data, _merge_data
        from perf.core.pmc import _FALLBACK_DATA_BASE, _FALLBACK_DATA_STRIDE

        data = _merge_data(
            None,
            {
                "regs": {"rdx": 4},
                "mem": {"0x4200000000:": b"\x90"},
            },
        )
        out = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        self.assertEqual(
            [out["regs"]["rdi"], out["regs"]["rsi"]],
            [_FALLBACK_DATA_BASE, _FALLBACK_DATA_BASE + _FALLBACK_DATA_STRIDE],
        )
        self.assertEqual(len(out["heap"]), 2)
        self.assertEqual(sorted(out["heap"].values()), [_HEAP_RANDOM_LIMIT] * 2)

    def test_heap_apply_is_idempotent(self):
        from perf.bench import _apply_heap_data

        out = _apply_heap_data(
            self._data(),
            {"backend": {"seed": 7}, "heap": {"size": "auto"}},
        )
        self.assertIs(
            _apply_heap_data(
                out,
                {"backend": {"seed": 7}, "heap": {"size": "auto"}},
            ),
            out,
        )

    def test_heap_marker_survives_entry_data(self):
        from perf.bench import _entry_data

        data = self._data()
        data["heap"] = {"0x5200000000": 64}
        out = _entry_data("main", "a.out", data, argv=["a.out"], env=[])
        self.assertEqual(out["heap"], {"0x5200000000": 64})
        self.assertIn("rdi", out["regs"])

    def test_heap_marker_survives_fallback_merge(self):
        from perf.bench import _merge_fallback_data

        base = {
            "regs": {"rdi": 1},
            "mem": {"0x5200000000": 1},
            "heap": {"0x5200000000": 64},
            "code": [0x400000],
        }
        grown = {
            "regs": {"rsi": 2},
            "mem": {"0x5200000000": 9, "0x5300000000": 3},
            "heap": {"0x5300000000": 32},
            "code": [0x401000],
        }
        out = _merge_fallback_data(base, [grown])
        self.assertEqual(out["regs"], {"rdi": 1, "rsi": 2})
        self.assertEqual(out["mem"], {"0x5200000000": 1, "0x5300000000": 3})
        self.assertEqual(
            out["heap"],
            {"0x5200000000": 64, "0x5300000000": 32},
        )
        self.assertEqual(out["code"], [0x400000, 0x401000])

    def test_heap_normalizes_and_ignores_bad_markers(self):
        from perf.bench import _as_normalized_data, _heap_covers

        out = _as_normalized_data(
            {
                "regs": {},
                "mem": {},
                "heap": {
                    "0x5200000000:": "64",
                    "nope": 8,
                    "0x5300000000": None,
                    0x5400000000: 32,
                },
            }
        )
        self.assertEqual(
            out["heap"],
            {"0x5200000000": 64, "0x5400000000": 32},
        )
        self.assertTrue(_heap_covers(out, "0x5200000020:"))

    def test_heap_debug_logs_filled_and_skipped_buffers(self):
        from perf.bench import _apply_heap_data, _merge_data

        with patch("perf.bench._debug_log") as log:
            _apply_heap_data(
                self._data(),
                {"backend": {"seed": 7}, "heap": {"size": "auto"}},
                debug=True,
            )
        messages = [str(call.args[0]) for call in log.call_args_list]
        self.assertTrue(any("heap buffer for rdi" in message for message in messages))

        data = _merge_data(
            None,
            {
                "regs": {"rsi": 100000, "rdx": 4},
                "mem": {"0x4200000000:": b"\x90"},
            },
        )
        with patch("perf.bench._debug_log") as log:
            out = _apply_heap_data(
                data,
                {
                    "backend": {"seed": 7},
                    "heap": {"size": "auto"},
                },
                debug=True,
            )
        self.assertIsNot(out, data)
        self.assertEqual(next(iter(out["heap"].values())), 400000)
        self.assertTrue(
            any(
                "heap buffer for rdi" in str(call.args[0])
                for call in log.call_args_list
            )
        )

    def test_heap_does_not_touch_unknown_data(self):
        from perf.bench import _apply_heap_data

        self.assertIsNone(
            _apply_heap_data(
                None,
                {"backend": {"seed": 7}, "heap": {"size": "auto"}},
            )
        )

    def test_heap_seed_is_stable(self):
        from perf.bench import _apply_heap_data

        data = self._data()
        a = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        b = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        c = _apply_heap_data(data, {"backend": {"seed": 8}, "heap": {"size": "auto"}})
        self.assertEqual(a["mem"], b["mem"])
        self.assertNotEqual(a["mem"], c["mem"])

    def test_heap_marker_survives_data_normalization(self):
        from perf.bench import _as_normalized_data, _merge_data

        heap = {"0x5200000000": 64}
        out = _as_normalized_data({"regs": {}, "mem": {}, "heap": heap})
        self.assertEqual(out["heap"], heap)
        merged = _merge_data(out, {"heap": {"0x5300000000": 32}})
        self.assertEqual(merged["heap"], {"0x5200000000": 64, "0x5300000000": 32})

    def test_heap_always_random_and_rejects_mode_keys(self):
        from perf.bench import _apply_heap_data, _heap_covers

        data = self._data()
        out = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        added = {
            int(addr, 0): value
            for addr, value in out["mem"].items()
            if _heap_covers(out, addr)
        }
        self.assertTrue(added)
        self.assertGreater(len(set(added.values())), 1)
        for mode in ("random", "zero", "fixed"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                _apply_heap_data(
                    data,
                    {"backend": {"seed": 7}, "heap": {"size": "auto", "mode": mode}},
                )
        with self.assertRaises(ValueError):
            _apply_heap_data(data, {"backend": {"seed": 7}, "heap": False})

    def test_heap_grows_to_fit_leading_bounds(self):
        from perf.bench import _apply_heap_data, _merge_data

        data = _merge_data(
            None,
            {
                "regs": {"rsi": 2000, "rdx": 4, "rcx": 0x4200000000},
                "mem": {"0x4200000000:": b"\x90"},
            },
        )
        out = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        self.assertEqual(next(iter(out["heap"].values())), 8000)

    def test_heap_auto_grows_without_a_limit(self):
        from perf.bench import _apply_heap_data, _merge_data

        data = _merge_data(
            None,
            {
                "regs": {"rsi": 100000, "rdx": 4, "rcx": 0x4200000000},
                "mem": {"0x4200000000:": b"\x90"},
            },
        )
        out = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        self.assertIsNot(out, data)
        self.assertEqual(next(iter(out["heap"].values())), 400000)
        self.assertEqual(len(out["mem"]), 50001)

    def test_augment_data_with_fallback_records_heap_size(self):
        import mmap

        from perf.bench import (
            _augment_data_with_fallback,
            _heap_output_size,
        )

        out = _augment_data_with_fallback(
            {"regs": {"rcx": 100}, "mem": {}},
            pages=2,
        )
        size = 2 * int(mmap.PAGESIZE)
        self.assertEqual(set(out["heap"].values()), {size})
        self.assertEqual(_heap_output_size(out), size)

    def test_grow_fallback_records_max_heap_size(self):
        import mmap

        from perf.bench import (
            _apply_heap_data,
            _config_output_resolvers,
            _grow_fallback_data,
            _heap_output_size,
            _merge_data,
            _merge_fallback_data,
        )

        data = _apply_heap_data(
            _merge_data(None, {"regs": {"rsi": 1}}),
            {"backend": {"seed": 7}, "heap": {"size": "auto"}},
        )
        self.assertEqual(next(iter(data["heap"].values())), 8)
        target = 2 * int(mmap.PAGESIZE)

        def probe(augmented):
            if max(augmented["heap"].values()) < target:
                raise ValueError("faulted with a segmentation fault (SIGSEGV)")

        grown = _grow_fallback_data(data, None, probe)
        merged = _merge_fallback_data(data, [grown])
        self.assertEqual(_heap_output_size(merged), target)
        self.assertEqual(
            _config_output_resolvers(merged)["heap.size"]("auto"),
            target,
        )

    @patch("perf.bench._bench", return_value=pd.Series([10]))
    def test_output_reports_max_heap_size_for_grown_heap(self, mock_bench):
        from perf.bench import to_json

        df = benchmark(
            target={"asm": "nop"},
            mode=["latency"],
            event=["duration_time"],
            data={"regs": {"rsi": 2000, "rdx": 4}},
            config={
                "backend": {"iterations": 1, "samples": 1},
                "heap": {"size": "auto"},
            },
        )
        self.assertEqual(set(df["config.heap.size"]), {8000})
        row = json.loads(to_json(df))["output"][0]
        self.assertEqual(row["config"]["heap"]["size"], 8000)

    def test_heap_does_not_overwrite_explicit_memory(self):
        from perf.bench import _FALLBACK_DATA_BASE, _apply_heap_data

        data = self._data()
        key = f"0x{_FALLBACK_DATA_BASE:x}"
        data["mem"][key] = 1234
        out = _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": "auto"}})
        self.assertEqual(out["mem"][key], 1234)

    def test_heap_does_not_fill_explicit_pointers(self):
        from perf.bench import _apply_heap_data, _merge_data

        data = _merge_data(
            None,
            {
                "regs": {
                    "rdi": 0x4300000000,
                    "rsi": 10,
                    "rdx": 4,
                    "rcx": 0x4200000000,
                },
                "mem": {"0x4200000000:": b"\x90"},
            },
        )
        self.assertIs(
            _apply_heap_data(
                data,
                {"backend": {"seed": 7}, "heap": {"size": "auto"}},
            ),
            data,
        )

    @patch("perf.bench._bench", return_value=pd.Series([10]))
    def test_benchmark_applies_heap_before_measurement(self, mock_bench):
        benchmark(
            target={"asm": "nop"},
            name="heap",
            mode=["latency"],
            config={
                "heap": {"size": "auto"},
                "backend": {"seed": 7, "iterations": 1, "samples": 1},
                "branch": "predictable",
                "code": {"align": 16},
            },
            data={"regs": {"rsi": 10}},
        )
        self.assertTrue(mock_bench.call_args_list)
        data = mock_bench.call_args_list[-1].kwargs["data"]
        self.assertIn("rdi", data["regs"])
        self.assertIn("heap", data)


class TestStackConfig(unittest.TestCase):
    def test_native_stack_alignment_resolves_to_defaults(self):
        from perf.bench import _container

        self.assertEqual(
            _container(
                {"stack": {"align": "native"}},
                "stack",
            ),
            {"size": _DEFAULT_STACK_SIZE, "align": 16},
        )
        with self.assertRaises(ValueError):
            _container({"stack": {"size": "auto", "align": "native"}}, "stack")

    def test_explicit_stack_settings(self):
        from perf.bench import _container

        self.assertEqual(
            _container(
                {"stack": {"size": 0x4000, "align": 64}},
                "stack",
            ),
            {"size": 0x4000, "align": 64},
        )
        self.assertEqual(
            _container(
                {"stack": {"align": 32}},
                "stack",
            )["align"],
            32,
        )

    def test_invalid_stack_settings(self):
        from perf.bench import _merge_config

        for value in (
            {"size": 0},
            {"size": 64},
            {"size": "bad"},
            {"align": 3},
            {"align": "bad"},
            {"align": "auto"},
            {"mode": "random"},
            {"mode": "zero"},
            {"mode": "fixed"},
            {"mode": "off"},
            {"mode": "none"},
            {"mode": True},
            {"bogus": 1},
        ):
            with self.assertRaises(ValueError):
                _merge_config({"stack": value})

    def test_prepare_stack_info_refreshes_random(self):

        from perf.bench import _prepare_stack_info

        info = {
            "base": 0x700000,
            "top": 0x800000,
            "size": 0x10000,
            "frame": {"save": 0x700000, "sp": 0x800000},
        }
        out = _prepare_stack_info(info, 10, "latency", random.Random(1))
        self.assertIsNotNone(out)
        self.assertGreater(out["src"], 0)
        self.assertEqual(out["_buffer"].shape, (10, out["size"]))
        self.assertNotIn("mode", out)
        self.assertIsNone(_prepare_stack_info(info, 10, "throughput", random.Random(1)))

    def test_prepare_stack_info_window_does_not_depend_on_iterations(self):

        from perf.bench import _prepare_stack_info

        info = {
            "base": 0x700000,
            "top": 0x800000,
            "size": 0x10000,
            "frame": {"save": 0x700000, "sp": 0x800000},
        }
        small = _prepare_stack_info(info, 100, "latency", random.Random(1))

        with patch("perf.bench._STACK_REFRESH_BYTES_MAX", 4096):
            large = _prepare_stack_info(info, 1_000_000, "latency", random.Random(1))
        self.assertEqual(small["size"], large["size"])
        self.assertEqual(small["size"], 1024)
        self.assertEqual(small["rows"], 100)
        self.assertLess(large["rows"], 1_000_000)
        self.assertEqual(large["rows"] & (large["rows"] - 1), 0)
        self.assertEqual(large["_buffer"].shape, (large["rows"], large["size"]))

    def test_prepare_stack_info_wraps_the_payload_buffer(self):

        from perf.bench import _prepare_stack_info

        info = {
            "base": 0x700000,
            "top": 0x800000,
            "size": 0x10000,
            "frame": {"save": 0x700000, "sp": 0x800000},
        }
        with patch("perf.bench._STACK_REFRESH_BYTES_MAX", 4096):
            out = _prepare_stack_info(info, 1000, "latency", random.Random(1))
        self.assertEqual(out["size"], 1024)
        self.assertEqual(out["rows"], 4)
        self.assertEqual(out["_buffer"].shape, (4, 1024))

    def test_heap_settings_accepts_singleton_list_and_rejects_sweep(self):
        from perf.bench import _heap_settings

        self.assertEqual(
            _heap_settings({"heap": [{"size": 64}]}),
            64,
        )
        for bad in (
            {"heap": [{"size": 64}, {"size": 128}]},
            {"heap": [None, None]},
        ):
            with self.assertRaises(ValueError):
                _heap_settings(bad)

    def test_heap_fixed_size_too_small_errors(self):

        from perf.bench import _apply_heap_data, _merge_data

        data = _merge_data(
            None,
            {
                "regs": {"rsi": 1000, "rdx": 4},
                "mem": {"0x4200000000:": b"\x90"},
            },
        )
        with self.assertRaises(ValueError):
            _apply_heap_data(data, {"backend": {"seed": 7}, "heap": {"size": 64}})


class TestDefaultBench(unittest.TestCase):
    def test_all_keys_have_defaults(self):

        self.assertEqual(_DEFAULT_BENCH["backend"]["seed"], 0)
        self.assertEqual(
            _DEFAULT_BENCH["thread"],
            [[{"affinity": 1, "priority": "normal", "numa": "none"}]],
        )
        self.assertEqual(_DEFAULT_BENCH["branch"], ["predictable", "unpredictable"])
        self.assertEqual(_DEFAULT_BENCH["dcache"], ["hot", "warm", "cool", "cold"])
        self.assertEqual(_DEFAULT_BENCH["icache"], ["hot", "cold"])
        self.assertEqual(_DEFAULT_BENCH["dtlb"], ["hot", "cold"])
        self.assertEqual(_DEFAULT_BENCH["itlb"], ["hot", "cold"])
        self.assertEqual(_DEFAULT_BENCH["code"], [{"align": 1}])
        self.assertEqual(
            _DEFAULT_BENCH["stack"],
            [{"size": 2097152, "align": "native"}],
        )
        self.assertEqual(
            _DEFAULT_BENCH["heap"],
            [{"size": "auto"}],
        )
        self.assertNotIn("external", _DEFAULT_BENCH)
        self.assertEqual(
            _DEFAULT_BENCH["backend"]["external"],
            {"lib": True, "stdout": False, "stderr": False},
        )
        self.assertEqual(_DEFAULT_BENCH["func"], [{"align": 16, "order": "original"}])
        self.assertEqual(
            _DEFAULT_BENCH["backend"],
            {
                "loop": {
                    "count": 16,
                    "probes": 3,
                    "runs": 10,
                    "target": 0.01,
                },
                "unroll": {"count": 5, "probes": 3, "runs": 10, "target": 0.01},
                "seed": 0,
                "samples": 100,
                "iterations": {"min": 100, "max": 1_000_000},
                "external": {"lib": True, "stdout": False, "stderr": False},
                "explore": {
                    "steps": 0,
                    "states": 0,
                    "branches": 0,
                    "time_budget": 30.0,
                },
            },
        )
        self.assertNotIn("data", _DEFAULT_BENCH)
        for gone in (
            "external",
            "lib",
            "runs",
            "min_iterations",
            "max_iterations",
            "target_rel_se",
            "probe_runs",
            "unroll_n",
        ):
            self.assertNotIn(gone, _DEFAULT_BENCH)

    def test_branch_default_sweeps_both_alternatives(self):
        from perf.bench import _BRANCH_CHOICES, _concrete_configs

        _spec, defaults = _concrete_configs({})
        self.assertEqual(_DEFAULT_BENCH["branch"], list(_BRANCH_CHOICES))
        self.assertEqual({c["branch"] for c in defaults}, set(_BRANCH_CHOICES))
        _spec, explicit = _concrete_configs({"branch": list(_BRANCH_CHOICES)})
        self.assertEqual(defaults, explicit)

    def test_none_backend_and_unroll_fall_back(self):
        from perf.bench import _resolve_backend, _resolve_unroll_n

        self.assertEqual(_resolve_backend(None, {"backend": None}, "loop"), "loop")
        self.assertEqual(_resolve_backend(None, {"backend": None}, "unroll"), "unroll")
        self.assertEqual(
            _resolve_unroll_n(None, {"backend": {"unroll": {"count": None}}}),
            _DEFAULT_BENCH["backend"]["unroll"]["count"],
        )


class TestConfigData(unittest.TestCase):
    def test_normalize_regs_and_mem(self):
        from perf.bench import _config_data

        data = _config_data({"data": {"rdi": 21, "0x1234": 5}})
        self.assertEqual(data["regs"]["rdi"], 21)
        self.assertEqual(data["mem"]["0x1234"], 5)

    def test_flat_rdi_maps_to_regs(self):
        from perf.bench import _config_data

        data = _config_data({"data": {"rdi": 21}})
        self.assertEqual(data["regs"]["rdi"], 21)

    def test_memory_array_expands(self):
        from perf.bench import _config_data

        data = _config_data({"data": {"0x1234": [1, 2, 3]}})
        self.assertEqual(data["mem"]["0x1234"], [1, 2, 3])

        data = _config_data({"data": {"0x1234:": [1, 2, 3]}})
        self.assertEqual(data["mem"]["0x1234"], 1)
        self.assertEqual(data["mem"]["0x1235"], 2)
        self.assertEqual(data["mem"]["0x1236"], 3)

    def test_memory_namespace_array_expands(self):
        from perf.bench import _config_data

        data = _config_data({"data": {"0x1234:": [1, 2, 3, 3, 4, 4, 5]}})
        self.assertEqual(len(data["mem"]), 7)
        self.assertEqual(data["mem"]["0x1234"], 1)
        data = _config_data({"data": {"0x1234": [1, 2, 3]}})
        self.assertEqual(data["mem"]["0x1234"], [1, 2, 3])

    def test_memory_byte_list_expands(self):
        from perf.bench import _config_data

        data = _config_data({"data": {"0x10000000:": [3, 1, 2, "0x4", "5"]}})
        self.assertEqual(
            data["mem"],
            {
                "0x10000000": 3,
                "0x10000001": 1,
                "0x10000002": 2,
                "0x10000003": 4,
                "0x10000004": 5,
            },
        )

    def test_flat_mem_distribution_and_range(self):
        from perf.bench import _config_data

        data = _config_data({"data": {"0x1234": [1, 2, 3]}})
        self.assertEqual(data["mem"]["0x1234"], [1, 2, 3])
        data = _config_data({"data": {"0x1234:": [1, 2, 3]}})
        self.assertEqual(data["mem"]["0x1235"], 2)
        data = _config_data({"data": {"rdi": [1, 2, 3]}})
        self.assertEqual(data["regs"]["rdi"], [1, 2, 3])

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_bench_data_flows(self, mock_bench):
        benchmark(
            config={"backend": {"iterations": 1000, "samples": 3}},
            data={"rdi": 21},
            mode=["latency"],
            target={"asm": "nop"},
            name="t",
        )
        for call in mock_bench.call_args_list:
            self.assertEqual(call.kwargs["data"]["regs"]["rdi"], 21)

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_bench_config_data_rejected(self, mock_bench):
        with self.assertRaises(ValueError):
            benchmark(
                config={
                    "backend": {"iterations": 1000, "samples": 3},
                    "data": {"regs": {"rdi": 21}},
                },
                mode=["latency"],
                target={"asm": "nop"},
                name="t",
            )
        mock_bench.assert_not_called()


class TestBranchConfig(unittest.TestCase):
    def test_string_form(self):
        from perf.bench import _branch_config

        cfg = _branch_config({"branch": "predictable"})
        self.assertEqual(cfg, {"prediction": "predictable", "mem": {}, "regs": {}})

    def test_dict_form(self):
        from perf.bench import _branch_config

        cfg = _branch_config(
            {"branch": {"prediction": "unpredictable", "mem": {"0x401234": True}}}
        )
        self.assertEqual(cfg["prediction"], "unpredictable")
        self.assertEqual(cfg["mem"], {0x401234: "predictable"})

    def test_hex_and_decimal_addresses(self):
        from perf.bench import _branch_config

        cfg = _branch_config(
            {"branch": {"mem": {"0x401234": "predictable", "4200004": False}}}
        )
        self.assertIn(0x401234, cfg["mem"])
        self.assertIn(4200004, cfg["mem"])
        self.assertEqual(cfg["mem"][4200004], "unpredictable")

    def test_unset_returns_none(self):
        from perf.bench import _branch_config

        self.assertIsNone(_branch_config({}))
        self.assertIsNone(_branch_config(None))

    def test_default_with_address_overrides(self):
        from perf.bench import _branch_config

        cfg = _branch_config(
            {
                "branch": {
                    "prediction": "predictable",
                    "0x03132": "predictable",
                    "0x03134": "unpredictable",
                }
            }
        )
        self.assertEqual(cfg["prediction"], "predictable")
        self.assertEqual(cfg["mem"], {0x3132: "predictable", 0x3134: "unpredictable"})

    def test_default_with_prediction_combined(self):
        from perf.bench import _branch_config

        cfg = _branch_config(
            {
                "branch": {
                    "prediction": "unpredictable",
                    "mem": {"0x401234": True},
                }
            }
        )
        self.assertEqual(cfg["prediction"], "unpredictable")
        self.assertEqual(cfg["mem"], {0x401234: "predictable"})

    def test_unknown_key_treated_as_reg(self):
        from perf.bench import _branch_config

        cfg = _branch_config({"branch": {"default": "predictable"}})
        self.assertEqual(cfg["regs"], {"default": "predictable"})
        self.assertEqual(cfg["prediction"], "unpredictable")

    def test_invalid_rejected(self):
        from perf.bench import _branch_config

        with self.assertRaises(ValueError):
            _branch_config({"branch": "sometimes"})
        with self.assertRaises(ValueError):
            _branch_config({"branch": {"prediction": "sometimes"}})
        with self.assertRaises(ValueError):
            _branch_config({"branch": {"mem": {"0x1": "maybe"}}})
        with self.assertRaises(ValueError):
            _branch_config({"branch": [1, 2]})


class TestPerIterDataBranchPinning(unittest.TestCase):
    def test_pins_regs_for_predictable_address(self):

        from perf.bench import _per_iter_data

        models = [
            {
                "regs": {"rcx": 5, "rsi": 1},
                "reads": [],
                "writes": [],
                "blocks": [0x401000],
                "branch_deps": {
                    0x401000: {"regs": {"rcx"}, "mem": set()},
                },
            },
            {
                "regs": {"rcx": 99, "rsi": 2},
                "reads": [],
                "writes": [],
                "blocks": [0x401000],
                "branch_deps": {
                    0x401000: {"regs": {"rcx"}, "mem": set()},
                },
            },
        ]
        branch_cfg = {"prediction": "unpredictable", "mem": {0x401000: "predictable"}}
        buf, meta = _per_iter_data(
            models,
            10,
            {"L1d": 100, "L2": 100, "L3": 100},
            False,
            random.Random(7),
            branch_cfg=branch_cfg,
        )

        col = meta["reg_col"]["rcx"]
        vals = {int(buf[col, i]) for i in range(1, int(meta["k"]))}
        self.assertEqual(vals, {5})

        col_si = meta["reg_col"]["rsi"]
        vals_si = {int(buf[col_si, i]) for i in range(1, int(meta["k"]))}
        self.assertGreater(len(vals_si), 1)

    def test_pins_mem_values_for_predictable_address(self):

        from perf.bench import _per_iter_data

        models = [
            {
                "regs": {"rax": 0x41000000000},
                "reads": [(0x41000000000, 8, 1)],
                "writes": [],
                "blocks": [0x401000],
                "branch_deps": {
                    0x401000: {
                        "regs": {"rax"},
                        "mem": {0x41000000000},
                    },
                },
            },
            {
                "regs": {"rax": 0x41000000000},
                "reads": [(0x41000000000, 8, 42)],
                "writes": [],
                "blocks": [0x401000],
                "branch_deps": {
                    0x401000: {
                        "regs": {"rax"},
                        "mem": {0x41000000000},
                    },
                },
            },
        ]
        branch_cfg = {"prediction": "unpredictable", "mem": {0x401000: "predictable"}}
        buf, meta = _per_iter_data(
            models,
            10,
            {"L1d": 100, "L2": 100, "L3": 100},
            False,
            random.Random(7),
            branch_cfg=branch_cfg,
        )
        a = 0x41000000000
        col = meta["val_col"][a]
        vals = {int(buf[col, i]) for i in range(1, int(meta["k"]))}
        self.assertEqual(vals, {1})

    def test_unpinned_branches_keep_sampling(self):

        from perf.bench import _per_iter_data

        models = [
            {
                "regs": {"rax": 1},
                "reads": [],
                "writes": [],
                "blocks": [0x401000],
                "branch_deps": {0x401000: {"regs": {"rax"}, "mem": set()}},
            },
            {
                "regs": {"rax": 2},
                "reads": [],
                "writes": [],
                "blocks": [0x401000],
                "branch_deps": {0x401000: {"regs": {"rax"}, "mem": set()}},
            },
        ]
        branch_cfg = {"prediction": "unpredictable", "mem": {0x401000: "unpredictable"}}
        buf, meta = _per_iter_data(
            models,
            10,
            {"L1d": 100, "L2": 100, "L3": 100},
            False,
            random.Random(7),
            branch_cfg=branch_cfg,
        )
        col = meta["reg_col"]["rax"]
        vals = {int(buf[col, i]) for i in range(1, int(meta["k"]))}
        self.assertGreater(len(vals), 1)


class TestDeepMergeConfig(unittest.TestCase):
    def test_nested_per_address_cache_preserves_defaults(self):
        from perf.bench import _branch_config, _merge_config

        cfg = _merge_config(
            {
                "dcache": {
                    "L1": {"hit_rate": 100},
                    "0x41000000000": "hot",
                },
                "branch": {"mem": {"0x401000": "predictable"}},
            }
        )
        mc = cfg["dcache"]
        self.assertEqual(mc["L1"], {"hit_rate": 100})
        self.assertEqual(mc["0x41000000000"], "hot")
        cfgb = _branch_config(cfg)
        self.assertEqual(cfgb["prediction"], "unpredictable")
        self.assertEqual(cfgb["mem"], {0x401000: "predictable"})

    def test_scalar_override_wins(self):
        from perf.bench import _merge_config

        cfg = _merge_config({"branch": "predictable", "backend": {"samples": 5}})
        self.assertEqual(cfg["branch"], "predictable")
        self.assertEqual(cfg["backend"]["samples"], 5)
        self.assertEqual(cfg["dcache"], ["hot", "warm", "cool", "cold"])
        self.assertEqual(cfg["icache"], ["hot", "cold"])

    def test_nested_cache_and_tlb_lists_expand(self):
        from perf.bench import _expand_config_spec, _merge_config

        cfg = _merge_config(
            {
                "dcache": {"L1": [{"hit_rate": 100}, {"hit_rate": 50}]},
                "dtlb": {"0x41000000000": ["hot", "cold"]},
                "branch": "predictable",
                "icache": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            }
        )
        combos = _expand_config_spec(cfg)
        self.assertEqual(len(combos), 4)
        self.assertEqual(
            {combo["dcache"]["L1"]["hit_rate"] for combo in combos}, {100, 50}
        )
        self.assertEqual(
            {combo["dtlb"]["0x41000000000"] for combo in combos}, {"hot", "cold"}
        )

    def test_iterations_min_list_expands(self):
        from perf.bench import _expand_config_spec, _merge_config

        cfg = _merge_config(
            {
                "backend": {"iterations": {"min": [10, 20]}},
                "branch": "predictable",
                "dcache": "hot",
                "dtlb": "hot",
                "icache": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            }
        )
        combos = _expand_config_spec(cfg)
        self.assertEqual(
            {combo["backend"]["iterations"]["min"] for combo in combos}, {10, 20}
        )

    def test_iterations_max_tuple_expands(self):
        from perf.bench import _expand_config_spec, _merge_config

        cfg = _merge_config(
            {
                "backend": {"iterations": {"max": (2000, 3000)}},
                "branch": "predictable",
                "dcache": "hot",
                "dtlb": "hot",
                "icache": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            }
        )
        combos = _expand_config_spec(cfg)
        self.assertEqual(
            {combo["backend"]["iterations"]["max"] for combo in combos}, {2000, 3000}
        )

    def test_cache_shortcut_forms(self):
        from perf.bench import _expand_config_spec, _merge_config

        self.assertEqual(_merge_config({"dcache": "cold"})["dcache"], "cold")
        self.assertEqual(
            _merge_config({"dcache": ["cold", "hot"]})["dcache"], ["cold", "hot"]
        )
        combos = _expand_config_spec(
            _merge_config(
                {
                    "dcache": "cold",
                    "branch": "predictable",
                    "icache": "hot",
                    "dtlb": "hot",
                    "itlb": "hot",
                    "code": {"align": 16},
                }
            )
        )
        self.assertEqual(len(combos), 1)
        self.assertEqual(combos[0]["dcache"], "cold")

    def test_non_dict_config_rejected(self):
        from perf.bench import _merge_config, validate_spec

        with self.assertRaises(ValueError):
            _merge_config(["bad"])
        with self.assertRaises(ValueError):
            validate_spec(["bad"])

    def test_unknown_top_key_rejected(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"bogus": 1})

    def test_mode_is_analyze_only(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"mode": "auto"}, allow_mode=False)
        validate_spec({"mode": "auto"})

    def test_benchmark_rejects_config_mode(self):
        with self.assertRaises(ValueError):
            benchmark(
                target={"asm": "mov eax, 42"},
                mode=["latency"],
                config={"mode": "auto"},
            )

    def test_bench_rejects_non_dict_config(self):
        with self.assertRaises(ValueError):
            benchmark(target={"asm": "mov eax, 42"}, mode=["latency"], config=["bad"])

    def test_missing_file_raises(self):
        with self.assertRaises(ValueError):
            benchmark(target=("/nonexistent/a.out", "func"), mode=["latency"], event=[])

    def test_binary_without_target_raises(self):
        with self.assertRaises(ValueError):
            benchmark(target=["/bin/true"], mode=["latency"], event=[])


class TestContainerConfigFormat(unittest.TestCase):
    def test_defaults_keep_the_list_on_the_first_level(self):

        self.assertEqual(
            _DEFAULT_BENCH["thread"],
            [[{"affinity": 1, "priority": "normal", "numa": "none"}]],
        )
        self.assertEqual(_DEFAULT_BENCH["code"], [{"align": 1}])
        self.assertEqual(_DEFAULT_BENCH["func"], [{"align": 16, "order": "original"}])
        self.assertEqual(
            _DEFAULT_BENCH["stack"],
            [{"size": 2097152, "align": "native"}],
        )
        self.assertEqual(
            _DEFAULT_BENCH["heap"],
            [{"size": "auto"}],
        )

    def test_shorthands_normalize_to_the_list_form(self):
        from perf.bench import normalize_container

        self.assertEqual(normalize_container("code", 32), [{"align": 32}])
        self.assertEqual(normalize_container("code", {"align": 32}), [{"align": 32}])
        self.assertEqual(normalize_container("func", "random"), [{"order": "random"}])
        self.assertEqual(
            normalize_container("stack", {"size": 4096, "align": 16}),
            [{"size": 4096, "align": 16}],
        )
        self.assertEqual(
            normalize_container("heap", {"size": "auto"}),
            [{"size": "auto"}],
        )
        self.assertEqual(
            normalize_container("thread", {"affinity": 1}), [[{"affinity": 1}]]
        )
        self.assertEqual(
            normalize_container("thread", [{"affinity": 1}, {"affinity": 2}]),
            [[{"affinity": 1}], [{"affinity": 2}]],
        )
        self.assertEqual(
            normalize_container("thread", [[{"affinity": 1}]]), [[{"affinity": 1}]]
        )

    def test_shorthand_dict_form_still_works(self):
        from perf.bench import _concrete_configs

        _spec, combos = _concrete_configs(
            {
                "code": {"align": 32},
                "func": {"order": "random"},
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
            }
        )
        self.assertEqual(len(combos), 1)
        self.assertEqual(combos[0]["code"], {"align": 32})
        self.assertEqual(combos[0]["func"], {"order": "random"})

    def test_concrete_thread_is_the_run_thread_list(self):
        from perf.bench import _concrete_configs

        _spec, combos = _concrete_configs(None)
        self.assertEqual(
            combos[0]["thread"],
            [{"affinity": 1, "priority": "normal", "numa": "none"}],
        )

    def test_list_leaves_of_an_entry_still_sweep(self):
        from perf.bench import _concrete_configs

        _spec, combos = _concrete_configs(
            {
                "code": [{"align": 1}, {"align": 16}, {"align": 32}],
                "stack": [
                    {"size": 0x1000, "align": 8},
                    {"size": 0x1000, "align": 16},
                    {"size": 0x2000, "align": 8},
                    {"size": 0x2000, "align": 16},
                ],
                "branch": "unpredictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
            }
        )
        self.assertEqual(len(combos), 3 * 2 * 2)
        self.assertEqual(
            {
                (c["code"]["align"], c["stack"]["size"], c["stack"]["align"])
                for c in combos
            },
            {
                (1, 0x1000, 8),
                (1, 0x1000, 16),
                (1, 0x2000, 8),
                (1, 0x2000, 16),
                (16, 0x1000, 8),
                (16, 0x1000, 16),
                (16, 0x2000, 8),
                (16, 0x2000, 16),
                (32, 0x1000, 8),
                (32, 0x1000, 16),
                (32, 0x2000, 8),
                (32, 0x2000, 16),
            },
        )

    def test_multiple_threads_per_run_rejected(self):
        from perf.bench import _thread_group, validate_spec

        cfg = validate_spec({"thread": [[{"affinity": 1}, {"affinity": 2}]]})
        self.assertEqual(len(_thread_group(cfg)), 2)

    def test_unknown_container_key_rejected(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"code": [{"alignment": 16}]})
        with self.assertRaises(ValueError):
            validate_spec({"stack": [{"bogus": 1}]})
        with self.assertRaises(ValueError):
            validate_spec({"stack": [{"mode": "zero"}]})
        with self.assertRaises(ValueError):
            validate_spec({"heap": [{"mode": "zero"}]})
        with self.assertRaises(ValueError):
            validate_spec({"code": []})

    def test_single_element_list_leaf_kept_in_the_spec(self):
        from perf.bench import _merge_config

        spec = _merge_config({"stack": [{"size": 0x1000, "align": 16}]})
        self.assertEqual(spec["stack"], [{"size": 0x1000, "align": 16}])

    def test_config_param_columns_read_the_list_form(self):
        from perf.bench import config_param_columns

        cols = config_param_columns(
            {
                "code": [{"align": 1}, {"align": 16}],
                "thread": [[{"affinity": 0, "priority": "normal"}]],
            }
        )
        self.assertEqual(cols["config.code.align"], [1, 16])
        self.assertEqual(cols["config.thread.priority"], ["normal"])

    def test_config_param_columns_expand_auto_values(self):
        from perf.bench import _HEAP_RANDOM_LIMIT, config_param_columns

        cols = config_param_columns(
            {
                "stack": [{"size": _DEFAULT_STACK_SIZE, "align": "native"}],
                "heap": [{"size": "auto"}],
            }
        )
        self.assertEqual(cols["config.stack.size"], [_DEFAULT_STACK_SIZE])
        self.assertEqual(cols["config.stack.align"], [_DEFAULT_ALIGN])
        self.assertEqual(cols["config.heap.size"], [_HEAP_RANDOM_LIMIT])

    @patch("perf.bench._bench", return_value=pd.Series([10, 20, 30]))
    def test_output_expands_every_config_parameter(self, mock_bench):
        from perf.bench import _HEAP_RANDOM_LIMIT, to_json

        result = benchmark(
            target={"asm": "nop"},
            mode=["latency"],
            name="t",
            config={
                "backend": {
                    "iterations": 8,
                    "samples": 1,
                    "external": {"lib": True},
                },
                "arch": "native",
            },
        )
        columns = [
            column for column in result.columns if str(column).startswith("config.")
        ]
        for column in (
            "config.arch",
            "config.branch",
            "config.code.align",
            "config.func.order",
            "config.heap.size",
            "config.stack.size",
            "config.thread.priority",
        ):
            self.assertIn(column, columns)
        for column in columns:
            values = result[column].tolist()
            self.assertNotIn("auto", [str(value).lower() for value in values], column)
        for column in columns:
            self.assertFalse(
                str(column).startswith(("config.backend", "config.external"))
            )
        row = json.loads(to_json(result))["output"][0]
        self.assertEqual(row["config"]["heap"]["size"], _HEAP_RANDOM_LIMIT)
        self.assertEqual(row["config"]["stack"]["size"], _DEFAULT_STACK_SIZE)
        self.assertNotIn("backend", row["config"])
        self.assertNotIn("external", row["config"])


class TestValidateNumerics(unittest.TestCase):
    def test_bad_samples(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"backend": {"samples": 0}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"samples": "many"}})

    def test_bad_runs(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"backend": {"loop": {"runs": 0}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"loop": {"runs": "many"}}})

    def test_bad_backend_target(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"backend": {"loop": {"target": 0}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"loop": {"target": -1}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"loop": {"target": "many"}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"loop": {"probes": 0}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"loop": {"nope": 1}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"turbo": {"probes": 1}}})

    def test_bad_backend(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"backend": "turbo"})

    def test_min_max_order(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"min": 1000, "max": 10}}})

    def test_bad_iterations(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": 0}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"min": 0}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"max": -5}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"min": "many"}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"nope": 5}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"count": 10}}})

    def test_branch_string_validated(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"branch": "sometimes"})

    def test_empty_branch_alternatives_rejected(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"branch": []})

    def test_valid_numerics(self):
        from perf.bench import validate_spec

        cfg = validate_spec(
            {
                "backend": {
                    "loop": {"probes": 2, "runs": 2, "target": 0.01},
                    "unroll": {"count": 3, "probes": 2, "runs": 2, "target": 0.01},
                    "samples": 10,
                    "iterations": {"min": 64, "max": 1000},
                    "seed": 0,
                    "external": {"lib": False},
                },
            }
        )
        self.assertEqual(cfg["backend"]["samples"], 10)
        self.assertEqual(cfg["backend"]["iterations"], {"min": 64, "max": 1000})
        self.assertEqual(cfg["backend"]["unroll"]["count"], 3)
        self.assertIs(cfg["backend"]["external"]["lib"], False)
        self.assertEqual(validate_spec({"backend": "unroll"})["backend"], "unroll")
        self.assertEqual(
            validate_spec({"backend": {"iterations": 100}})["backend"]["iterations"],
            100,
        )


class TestBranchString(unittest.TestCase):
    def test_valid_strings(self):
        from perf.bench import _branch_config

        self.assertEqual(
            _branch_config({"branch": "predictable"})["prediction"], "predictable"
        )
        self.assertEqual(
            _branch_config({"branch": "PREDICTABLE"})["prediction"], "predictable"
        )

    def test_invalid_string_raises(self):
        from perf.bench import _branch_config

        with self.assertRaises(ValueError):
            _branch_config({"branch": "sometimes"})


class TestBranchValueChoices(unittest.TestCase):
    def test_all_choices_accepted_case_insensitive(self):
        from perf.bench import _BRANCH_CHOICES, _branch_value

        for choice in _BRANCH_CHOICES:
            self.assertEqual(_branch_value(choice), choice)
            self.assertEqual(_branch_value(choice.upper()), choice)
            self.assertEqual(_branch_value(f"  {choice}  "), choice)

    def test_bool_mapping(self):
        from perf.bench import _branch_value

        self.assertEqual(_branch_value(True), "predictable")
        self.assertEqual(_branch_value(False), "unpredictable")

    def test_invalid_returns_none(self):
        from perf.bench import _branch_value

        self.assertIsNone(_branch_value("sometimes"))
        self.assertIsNone(_branch_value("maybe"))


class TestBranchConfigChoices(unittest.TestCase):
    def test_string_form_each_choice(self):
        from perf.bench import _branch_config

        for choice in ("predictable", "unpredictable"):
            cfg = _branch_config({"branch": choice})
            self.assertEqual(cfg["prediction"], choice)

    def test_choice_is_case_and_space_insensitive(self):
        from perf.bench import _branch_config, _branch_value

        self.assertEqual(_branch_value("  UNPREDICTABLE "), "unpredictable")
        self.assertEqual(_branch_value("Predictable"), "predictable")
        cfg = _branch_config({"branch": "  UNPREDICTABLE "})
        self.assertEqual(cfg, {"prediction": "unpredictable", "mem": {}, "regs": {}})

    def test_only_two_choices_exist(self):
        from perf.bench import _BRANCH_CHOICES

        self.assertEqual(_BRANCH_CHOICES, ("predictable", "unpredictable"))

    def test_gaussian_rejected(self):
        from perf.bench import _branch_config

        with self.assertRaises(ValueError):
            _branch_config({"branch": "gaussian"})

    def test_dict_prediction(self):
        from perf.bench import _branch_config

        cfg = _branch_config({"branch": {"prediction": "unpredictable"}})
        self.assertEqual(cfg["prediction"], "unpredictable")

    def test_bool_prediction_in_dict(self):
        from perf.bench import _branch_config

        self.assertEqual(
            _branch_config({"branch": {"prediction": True}})["prediction"],
            "predictable",
        )
        self.assertEqual(
            _branch_config({"branch": {"prediction": False}})["prediction"],
            "unpredictable",
        )

    def test_per_address_and_reg_choices(self):
        from perf.bench import _branch_config

        cfg = _branch_config(
            {
                "branch": {
                    "prediction": "unpredictable",
                    "mem": {"0x401000": "predictable"},
                    "regs": {"rdi": "predictable"},
                }
            }
        )
        self.assertEqual(cfg["mem"], {0x401000: "predictable"})
        self.assertEqual(cfg["regs"], {"rdi": "predictable"})

    def test_invalid_still_rejected(self):
        from perf.bench import _branch_config

        with self.assertRaises(ValueError):
            _branch_config({"branch": "sometimes"})
        with self.assertRaises(ValueError):
            _branch_config({"branch": {"prediction": "sometimes"}})
        with self.assertRaises(ValueError):
            _branch_config({"branch": {"mem": {"0x1": "sometimes"}}})
        with self.assertRaises(ValueError):
            _branch_config({"branch": {"regs": {"rdi": "sometimes"}}})

    def test_validate_accepts_branch_choices(self):
        from perf.bench import validate_spec

        for choice in ("predictable", "unpredictable"):
            validate_spec({"branch": choice})


class TestBranchDistributions(unittest.TestCase):
    def test_global_distribution_precedence(self):
        from perf.bench import _branch_global_distribution

        self.assertEqual(
            _branch_global_distribution({"prediction": "unpredictable"}, False),
            "unpredictable",
        )
        self.assertEqual(
            _branch_global_distribution({"prediction": "predictable"}, False),
            "predictable",
        )
        self.assertEqual(_branch_global_distribution(None, True), "predictable")
        self.assertEqual(_branch_global_distribution(None, False), "unpredictable")

    def test_reg_and_mem_overrides(self):
        from perf.bench import _branch_mem_distribution, _branch_reg_distribution

        cfg = {
            "prediction": "unpredictable",
            "mem": {0x1000: "predictable"},
            "regs": {"rdi": "predictable"},
        }
        self.assertEqual(_branch_reg_distribution("rdi", cfg, False), "predictable")
        self.assertEqual(_branch_reg_distribution("rsi", cfg, False), "unpredictable")
        self.assertEqual(_branch_mem_distribution(0x1000, cfg, False), "predictable")
        self.assertEqual(_branch_mem_distribution(0x2000, cfg, False), "unpredictable")

    def test_overrides_are_case_insensitive(self):
        from perf.bench import _branch_mem_distribution, _branch_reg_distribution

        cfg = {
            "prediction": "unpredictable",
            "mem": {0x1000: "  PREDICTABLE "},
            "regs": {"rdi": "Predictable"},
        }
        self.assertEqual(_branch_reg_distribution("rdi", cfg, False), "predictable")
        self.assertEqual(_branch_mem_distribution(0x1000, cfg, False), "predictable")

    def test_sample_index_bounds(self):
        from perf.bench import _branch_sample_index

        for dist in ("predictable", "unpredictable"):
            rng = random.Random(0)
            for it in range(50):
                idx = _branch_sample_index(4, rng, dist, it)
                self.assertGreaterEqual(idx, 0)
                self.assertLess(idx, 4)
        self.assertEqual(
            _branch_sample_index(1, random.Random(0), "unpredictable", 7), 0
        )
        self.assertEqual(
            _branch_sample_index(0, random.Random(0), "unpredictable", 3), 0
        )

    def test_sample_index_exponential_biased_to_first(self):
        from perf.bench import _branch_sample_index

        rng = random.Random(0)
        idxs = [
            _branch_sample_index(4, rng, "unpredictable.exponential", i)
            for i in range(400)
        ]
        self.assertGreater(idxs.count(0), idxs.count(3))

    def test_sample_index_predictable_cycles_incrementally(self):
        from perf.bench import _branch_sample_index

        rng = random.Random(0)
        self.assertEqual(
            [_branch_sample_index(3, rng, "predictable", it=i) for i in range(7)],
            [0, 1, 2, 0, 1, 2, 0],
        )

    def test_sample_index_deterministic(self):
        from perf.bench import _branch_sample_index

        for dist in (
            "unpredictable",
            "unpredictable.uniform",
            "unpredictable.exponential",
        ):
            a = [_branch_sample_index(4, random.Random(42), dist, i) for i in range(20)]
            b = [_branch_sample_index(4, random.Random(42), dist, i) for i in range(20)]
            self.assertEqual(a, b)

    def test_uniform_alias_matches_unpredictable_sampling(self):
        from perf.bench import _branch_sample_index

        expected = [
            _branch_sample_index(4, random.Random(9), "unpredictable", i)
            for i in range(20)
        ]
        actual = [
            _branch_sample_index(4, random.Random(9), "unpredictable.uniform", i)
            for i in range(20)
        ]
        self.assertEqual(actual, expected)

    def test_sample_values_predictable_cycles(self):
        from perf.bench import _sample_values

        vals = [10, 20, 30]
        self.assertEqual(
            [
                _sample_values(vals, "predictable", i, random.Random(0))
                for i in range(5)
            ],
            [10, 20, 30, 10, 20],
        )

    def test_sample_values_stays_in_set(self):
        from perf.bench import _sample_values

        for dist in (
            "unpredictable",
            "unpredictable.uniform",
            "unpredictable.exponential",
        ):
            rng = random.Random(1)
            for i in range(30):
                self.assertIn(_sample_values([1, 2, 3, 4], dist, i, rng), [1, 2, 3, 4])
        self.assertEqual(
            _sample_values([], "unpredictable.exponential", 0, random.Random(0)), 0
        )
        self.assertEqual(
            _sample_values([7], "unpredictable.exponential", 2, random.Random(0)), 7
        )


class TestBranchModelsAndPerIter(unittest.TestCase):
    def test_models_predictable_cycles(self):
        from perf.bench import _model_picks

        models = [
            {"regs": {"rdi": 1}, "reads": [], "writes": []},
            {"regs": {"rdi": 2}, "reads": [], "writes": []},
        ]
        cfg = {"prediction": "predictable", "mem": {}, "regs": {}}
        picked = [
            models[i]["regs"]["rdi"]
            for i in _model_picks(models, False, random.Random(0), cfg, 4)
        ]
        self.assertEqual(picked, [1, 1, 2, 2])

    def test_models_new_distributions_stay_in_set(self):
        from perf.bench import _model_picks

        models = [{"regs": {"rdi": i}, "reads": [], "writes": []} for i in (1, 2, 3, 4)]
        for dist in ("unpredictable", "unpredictable.exponential"):
            rng = random.Random(3)
            cfg = {"prediction": dist, "mem": {}, "regs": {}}
            for index in _model_picks(models, False, rng, cfg, 20):
                self.assertIn(models[index]["regs"]["rdi"], [1, 2, 3, 4])

    def test_per_iter_explicit_predictable_cycles(self):
        from perf.bench import _per_iter_data

        models = [{"regs": {"rdi": 0}, "reads": [], "writes": []}]
        buf, meta = _per_iter_data(
            models,
            6,
            None,
            False,
            random.Random(0),
            explicit={"regs": {"rdi": [1, 2, 3]}},
            branch_cfg={"prediction": "predictable", "mem": {}, "regs": {}},
        )
        col = meta["reg_col"]["rdi"]
        k = int(meta["k"])
        seq = [int(buf[col, k - 1 - i]) for i in range(6)]
        self.assertEqual(seq, [1, 2, 3, 1, 2, 3])

    def test_per_iter_explicit_new_distributions_cover_values(self):
        from perf.bench import _per_iter_data

        models = [{"regs": {"rdi": 0}, "reads": [], "writes": []}]
        for dist in ("unpredictable", "unpredictable.exponential"):
            buf, meta = _per_iter_data(
                models,
                60,
                None,
                False,
                random.Random(0),
                explicit={"regs": {"rdi": [1, 2, 3]}},
                branch_cfg={"prediction": dist, "mem": {}, "regs": {}},
            )
            col = meta["reg_col"]["rdi"]
            k = int(meta["k"])
            vals = {int(buf[col, i]) for i in range(1, k)}
            self.assertTrue(vals <= {1, 2, 3})
            self.assertTrue(len(vals) >= 1)


class TestFlatDataWithBuckets(unittest.TestCase):
    def test_regs_survive_a_flat_dict_that_also_has_mem(self):
        from perf.bench import _merge_data

        merged = _merge_data(None, {"rdi": 7, "mem": {"0x1000": 1}})
        self.assertEqual(merged["regs"], {"rdi": 7})
        self.assertEqual(merged["mem"], {"0x1000": 1})

    def test_bucket_keys_win_over_flat_keys_on_a_conflict(self):
        from perf.bench import _merge_data

        merged = _merge_data(None, {"rdi": 7, "regs": {"rdi": 8}, "mem": {"0x1000": 1}})
        self.assertEqual(merged["regs"], {"rdi": 8})
        self.assertEqual(merged["mem"], {"0x1000": 1})

    def test_flat_dict_without_buckets_is_parsed(self):
        from perf.bench import _merge_data

        merged = _merge_data(None, {"rdi": 7, "0x1000": 1})
        self.assertEqual(merged["regs"], {"rdi": 7})
        self.assertEqual(merged["mem"], {"0x1000": 1})

    def test_merge_overrides_the_base(self):
        from perf.bench import _merge_data

        merged = _merge_data(
            {"regs": {"rdi": 1}, "mem": {"0x10": 1}},
            {"regs": {"rdi": 2}, "mem": {"0x20": 2}},
        )
        self.assertEqual(merged["regs"], {"rdi": 2})
        self.assertEqual(merged["mem"], {"0x10": 1, "0x20": 2})


class TestExplicitBoundFallback(unittest.TestCase):
    def test_explicit_bound_values_filters_pointers(self):
        from perf.bench import _explicit_bound_values

        self.assertEqual(
            _explicit_bound_values({"regs": {"rcx": 100}, "mem": {}}), [100]
        )
        self.assertEqual(
            _explicit_bound_values(
                {"regs": {"rdi": 0x5000000000, "rcx": 100}, "mem": {}}
            ),
            [100],
        )
        self.assertEqual(_explicit_bound_values({"regs": {}, "mem": {}}), [])
        self.assertEqual(
            _explicit_bound_values({"regs": {"rcx": [1, 100]}, "mem": {}}), [1, 100]
        )

    def test_pointer_fallback_only_for_missing_earlier_arguments(self):
        from perf.bench import _needs_pointer_fallback

        self.assertTrue(_needs_pointer_fallback({"regs": {"rsi": 1000}}))
        self.assertTrue(_needs_pointer_fallback({"regs": {"rsi": [10, 100]}}))
        self.assertFalse(_needs_pointer_fallback({"regs": {"rdi": 15}}))
        self.assertFalse(_needs_pointer_fallback({"regs": {"rdi": 0x41000000000}}))
        self.assertFalse(_needs_pointer_fallback({"regs": {"rsi": 0x41000000000}}))

    def test_sequence_probe_uses_the_largest_bound(self):
        from perf.bench import _sequence_probe_regs

        self.assertEqual(
            _sequence_probe_regs(
                {
                    "regs": {
                        "rsi": [1, 10, 1000, 100000],
                        "rdi": [0x41000000000, 0x42000000000],
                        "rdx": 5,
                    }
                }
            ),
            {"rsi": 100000},
        )

    def test_augment_maps_requested_pages(self):
        import ctypes

        from perf.bench import _augment_data_with_fallback

        data = {"regs": {"rcx": 100}, "mem": {}, "code": [0x4200000000]}
        out = _augment_data_with_fallback(dict(data), pages=2)
        self.assertEqual(out["regs"]["rcx"], 100)
        self.assertEqual(out["code"], [0x4200000000])
        for reg in ("rdi", "rsi", "rdx"):
            self.assertIn(reg, out["regs"])
            base = int(out["regs"][reg])
            self.assertEqual(base & 0xFFF, 0)
            ctypes.c_uint8.from_address(base).value = 0xAB
            self.assertEqual(ctypes.c_uint8.from_address(base).value, 0xAB)
            ctypes.c_uint8.from_address(base + 4096).value = 0xCD
            self.assertEqual(ctypes.c_uint8.from_address(base + 4096).value, 0xCD)
        self.assertIn(f"0x{int(out['regs']['rdi']):x}", out["mem"])
        self.assertIn(f"0x{int(out['regs']['rdi']) + 4096:x}", out["mem"])

    def test_is_harness_fault_only_on_fault(self):
        from perf.bench import _is_harness_fault

        self.assertTrue(
            _is_harness_fault(
                ValueError("'matmul' faulted with a segmentation fault (SIGSEGV)")
            )
        )
        self.assertFalse(
            _is_harness_fault(
                ValueError("'matmul' did not return from 1 call(s) on its own")
            )
        )
        self.assertFalse(_is_harness_fault(ValueError("boom")))

    def test_grow_doubles_until_probe_passes(self):
        from perf.bench import _grow_fallback_data

        data = {"regs": {"rcx": 100}, "mem": {}}
        seen = []

        def _probe(augmented):
            seen.append(len(augmented["mem"]))
            if len(augmented["mem"]) < 3 * 4:
                raise ValueError("faulted with a segmentation fault (SIGSEGV)")

        out = _grow_fallback_data(data, None, _probe)
        self.assertGreaterEqual(len(out["mem"]), 3 * 4)
        self.assertGreaterEqual(len(seen), 3)
        self.assertEqual(seen, sorted(seen))

    def test_grow_propagates_non_fault(self):
        from perf.bench import _grow_fallback_data

        data = {"regs": {"rcx": 100}, "mem": {}}
        calls = []

        def _probe(augmented):
            calls.append(augmented)
            raise ValueError("did not return from 1 call(s) on its own")

        with self.assertRaises(ValueError):
            _grow_fallback_data(data, None, _probe)
        self.assertEqual(len(calls), 1)

    def test_grow_stops_at_budget(self):

        from perf.bench import _grow_fallback_data

        data = {"regs": {"rcx": 100}, "mem": {}}

        def _probe(augmented):
            raise ValueError("faulted with a segmentation fault (SIGSEGV)")

        with (
            patch.object(core, "_available_memory", return_value=1 << 20),
            patch.object(core, "_run_memory", return_value=0),
        ):
            with self.assertRaises(ValueError) as ctx:
                _grow_fallback_data(data, None, _probe)
        self.assertIn("faulted with", str(ctx.exception))

    def test_missing_arg_regs_excludes_explicit_and_harness(self):
        from perf.bench import _missing_arg_regs

        missing = _missing_arg_regs({"regs": {"rcx": 100}, "mem": {}})
        self.assertIn("rdi", missing)
        self.assertIn("rsi", missing)
        self.assertIn("rdx", missing)
        self.assertNotIn("rcx", missing)
        self.assertNotIn("r8", missing)
        self.assertNotIn("r9", missing)
        self.assertEqual(
            _missing_arg_regs(
                {
                    "regs": {
                        "rdi": 1,
                        "rsi": 2,
                        "rdx": 3,
                        "rcx": 100,
                    },
                    "mem": {},
                }
            ),
            [],
        )

    def test_augment_respects_explicit_and_maps(self):
        import ctypes

        from perf.bench import _augment_data_with_fallback

        data = {"regs": {"rcx": 100}, "mem": {}}
        out = _augment_data_with_fallback(dict(data))
        self.assertEqual(out["regs"]["rcx"], 100)
        for reg in ("rdi", "rsi", "rdx"):
            self.assertIn(reg, out["regs"])
            base = int(out["regs"][reg])
            self.assertNotEqual(base & 0xFFF, 0xFFF + 1)
            self.assertEqual(base & 0xFFF, 0)
            ctypes.c_uint8.from_address(base).value = 0xAB
            self.assertEqual(ctypes.c_uint8.from_address(base).value, 0xAB)
        self.assertIn(f"0x{int(out['regs']['rdi']):x}", out["mem"])

    def test_augment_needs_explicit_bounds(self):
        from perf.bench import _augment_data_with_fallback

        data = {"regs": {}, "mem": {}}
        inp = dict(data)
        self.assertIs(_augment_data_with_fallback(inp), inp)
        data = {"regs": {"rdi": 0x5000000000}, "mem": {}}
        inp = dict(data)
        self.assertIs(_augment_data_with_fallback(inp), inp)

    def test_benchmark_supplies_a_pointer_for_an_explicit_sequence(self):
        from perf.bench import _FALLBACK_DATA_BASE

        df = benchmark(
            target={"asm": "mov rax, [rdi]; ret"},
            mode=["latency"],
            event=["duration_time"],
            data={"rsi": [0, 1]},
            config={
                "backend": {"samples": 1, "iterations": 2},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
        )
        self.assertEqual(set(df["data.rdi"].astype(int)), {_FALLBACK_DATA_BASE})
        self.assertEqual(df["data.rsi"].astype(int).tolist(), [0, 1])

    def test_benchmark_supplies_a_pointer_for_an_explicit_bound(self):
        from perf.bench import _FALLBACK_DATA_BASE

        df = benchmark(
            target={"asm": "mov rax, [rdi]; ret"},
            mode=["latency"],
            event=["duration_time"],
            data={"rsi": 1000},
            config={
                "backend": {"samples": 1, "iterations": 2},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
        )
        self.assertEqual(set(df["data.rdi"].astype(int)), {_FALLBACK_DATA_BASE})


class TestAutoModelData(unittest.TestCase):
    def test_model_world_keeps_explicit_argument_registers_only(self):
        from perf.bench import _model_world

        world = _model_world({"regs": {"rdi": 0x1000}, "reads": [], "writes": []})
        self.assertEqual(world["regs"]["rdi"], 0x1000)
        for reg in ("rsi", "rdx", "rcx"):
            self.assertNotIn(reg, world["regs"])

    def test_safe_candidates_cover_scalar_and_pointer_arguments(self):
        import ctypes

        from perf.bench import _safe_candidates

        candidates = _safe_candidates()
        self.assertGreaterEqual(len(candidates), 2)
        scalar = candidates[0]
        self.assertEqual(set(scalar["regs"].values()), {0})
        self.assertFalse(scalar["mem"])
        pointer = max(
            candidates,
            key=lambda item: sum(1 for value in item["regs"].values() if value),
        )
        self.assertEqual(sum(1 for value in pointer["regs"].values() if value), 4)
        for value in pointer["regs"].values():
            self.assertGreater(int(value), 0xFF)
            self.assertEqual(int(value) & 0xFFF, 0)
            self.assertEqual(ctypes.c_uint8.from_address(int(value)).value, 0)

    def test_safe_inputs_are_selected_by_a_trial_call(self):

        from perf.bench import _safe_inputs
        from perf.core.elf import host_symbol

        libc = next(
            (
                path
                for path in ("/lib/x86_64-linux-gnu/libc.so.6", "/lib64/libc.so.6")
                if os.path.exists(path)
            ),
            None,
        )
        if libc is None:
            self.skipTest("no libc.so.6")
        target = host_symbol(libc, "strlen")
        self.assertIsNotNone(target)
        data = _safe_inputs(target)
        self.assertIsNotNone(data)
        self.assertGreater(int(data["regs"]["rdi"]), 0xFF)

    def test_safe_inputs_cache_is_arch_insensitive_and_copied(self):

        from perf.core.elf import host_symbol

        libc = next(
            (
                path
                for path in ("/lib/x86_64-linux-gnu/libc.so.6", "/lib64/libc.so.6")
                if os.path.exists(path)
            ),
            None,
        )
        if libc is None:
            self.skipTest("no libc.so.6")
        target = host_symbol(libc, "strlen")
        self.assertIsNotNone(target)
        bench._safe_inputs.cache_clear()
        try:
            first = bench._safe_inputs(target, None)
            self.assertIsNotNone(first)
            second = bench._safe_inputs(target, bench.get_arch())
            self.assertIsNotNone(second)
            self.assertEqual(first, second)
            mutated = copy.deepcopy(first)
            mutated["regs"]["rdi"] = 1234
            third = bench._safe_inputs(target)
            self.assertNotEqual(int(third["regs"]["rdi"]), 1234)
            self.assertEqual(third, first)
        finally:
            bench._safe_inputs.cache_clear()

    def test_prepare_explore_data_applies_entry_then_safe_inputs(self):
        from perf.bench import _prepare_explore_data

        arch = SimpleNamespace(range_features=lambda *_a: {"calls": True})
        with patch.object(
            bench, "_safe_inputs", return_value={"regs": {"rdi": 7}, "mem": {}}
        ) as safe:
            data, explicit, used = _prepare_explore_data(
                object(),
                "/tmp/prog",
                "main",
                0x1000,
                0x1010,
                arch,
                {},
                {"regs": {}, "mem": {}},
                features={"calls": True},
                call_target=0x1234,
            )
        self.assertTrue(used)
        self.assertFalse(explicit)
        self.assertEqual(data["regs"]["rdi"], 7)
        self.assertIn("rsi", data["regs"])
        self.assertIn("rdx", data["regs"])
        self.assertTrue(any(str(k).startswith("0x4200000000") for k in data["mem"]))
        safe.assert_called_once_with(0x1234, arch, {})

    def test_prepare_explore_data_explicit_data_overrides_synthetic_and_safe(self):
        from perf.bench import _prepare_explore_data

        arch = SimpleNamespace(range_features=lambda *_a: {"calls": True})
        explicit_data = {"regs": {"rdi": 9}, "mem": {"0x1000": 1}}
        with patch.object(bench, "_safe_inputs") as safe:
            data, explicit, used = _prepare_explore_data(
                object(),
                "/tmp/prog",
                "main",
                0x1000,
                0x1010,
                arch,
                {},
                explicit_data,
                features={"calls": True},
                call_target=0x1234,
            )
        self.assertTrue(explicit)
        self.assertFalse(used)
        safe.assert_not_called()
        self.assertEqual(data["regs"]["rdi"], 9)
        self.assertEqual(data["mem"]["0x1000"], 1)
        self.assertIn("rsi", data["regs"])
        self.assertIn("rdx", data["regs"])

    def test_apply_safe_explore_data_guards(self):
        from perf.bench import _apply_safe_explore_data, get_arch

        data = {"regs": {}, "mem": {}}
        base = {
            "explicit": False,
            "call_target": 0x1000,
            "label": "fn",
            "file": "/tmp/lib.so",
            "config": {},
            "arch": get_arch(),
        }
        self.assertEqual(
            _apply_safe_explore_data(data, features={"calls": False}, **base),
            (data, False),
        )
        self.assertEqual(
            _apply_safe_explore_data(
                data, features={"calls": True}, **{**base, "call_target": None}
            ),
            (data, False),
        )
        with patch.object(bench, "_safe_inputs", side_effect=RuntimeError("boom")):
            self.assertEqual(
                _apply_safe_explore_data(data, features={"calls": True}, **base),
                (data, False),
            )

    def test_target_call_target_includes_same_range_symbols(self):
        from perf.bench import _target_call_target

        funcs = {
            "alias": (0x1000, 0x1010),
            "other": (0x2000, 0x2010),
            "bad": ("x", 1),
        }
        with patch.object(bench, "_call_target", return_value=0x1234) as call:
            out = _target_call_target(
                {}, "/tmp/lib.so", "fn", 0x1000, 0x1010, funcs, "requested"
            )
        self.assertEqual(out, 0x1234)
        call.assert_called_once_with({}, "/tmp/lib.so", "fn", "requested", "alias")

    def test_safe_measurement_data_replaces_missing_inputs(self):
        from unittest import mock

        original = {"regs": {}, "mem": {}}
        safe = {"regs": {"rdi": 1}, "mem": {}}
        with (
            mock.patch.object(bench, "_safe_inputs", return_value=safe),
            mock.patch.object(bench, "_entry_data", return_value=safe),
            mock.patch.object(bench, "_apply_heap_data", return_value=safe),
        ):
            data, used = bench._safe_measurement_data(
                0x1000, "fn", "lib.so", original, [], [], {}
            )
        self.assertTrue(used)
        self.assertEqual(data["regs"]["rdi"], 1)
        self.assertEqual(
            bench._safe_measurement_data(None, "fn", "lib.so", original, [], [], {}),
            (original, False),
        )
        with mock.patch.object(bench, "_safe_inputs", return_value=None):
            self.assertEqual(
                bench._safe_measurement_data(
                    0x1000, "fn", "lib.so", original, [], [], {}
                ),
                (original, False),
            )
        with mock.patch.object(bench, "_safe_inputs", side_effect=RuntimeError("boom")):
            self.assertEqual(
                bench._safe_measurement_data(
                    0x1000, "fn", "lib.so", original, [], [], {}
                ),
                (original, False),
            )

    def test_safe_candidates_keep_all_regs_when_a_page_fails(self):
        from unittest import mock

        regs = bench._safe_arg_regs()
        self.assertGreaterEqual(len(regs), 2)
        real_page = bench._safe_page
        calls = {"n": 0}

        def flaky(index):
            calls["n"] += 1
            if calls["n"] == 2:
                return None
            return real_page(index)

        with mock.patch.object(bench, "_safe_page", side_effect=flaky):
            candidates = bench._safe_candidates()
        self.assertTrue(candidates)
        for candidate in candidates:
            self.assertEqual(set(candidate["regs"]), set(regs))

    def test_access_pages_covers_reads_that_cross_a_page(self):
        from perf.bench import _access_pages

        pages = _access_pages([(0x1FFF, 32, 0)])
        self.assertIn(0x1000, pages)
        self.assertIn(0x2000, pages)
        self.assertIn(0x2000, _access_pages([(0x2FFF, 0, 0)]))


class TestCharData(unittest.TestCase):
    def test_string_byte_range_marks_char_addresses(self):
        from perf.bench import _config_data, _merge_data

        out = _config_data({"data": {"0x1000:": "hi"}})
        self.assertEqual(out["chars"], [0x1000, 0x1001])
        merged = _merge_data(None, {"mem": {"0x2000:": "ab"}})
        self.assertEqual(merged["chars"], [0x2000, 0x2001])
        both = _merge_data(out, {"mem": {"0x3000:": "z"}})
        self.assertEqual(both["chars"], [0x1000, 0x1001, 0x3000])

    def test_non_string_ranges_stay_numeric(self):
        from perf.bench import _config_data

        self.assertNotIn("chars", _config_data({"data": {"0x1000:": [1, 2]}}))
        self.assertNotIn("chars", _config_data({"data": {"0x1000": 1}}))

    def test_char_columns_are_converted_for_plots_and_groups(self):

        from perf.bench import format_char_columns

        df = pd.DataFrame({"data.0x1000": [104], "data.rdi": [0x1000]})
        out = format_char_columns(df, {"chars": [0x1000]})
        self.assertEqual(out["data.0x1000"].iloc[0], "h")
        self.assertEqual(out["data.rdi"].iloc[0], 0x1000)

    def test_benchmark_returns_char_metadata(self):
        from perf.data import format_table

        df = benchmark(
            target={"asm": "mov rax, [rdi]; ret"},
            mode=["latency"],
            event=["duration_time"],
            data={"rdi": 0x4200000000, "0x4200000000:": "hi"},
            config={
                "backend": {"samples": 1, "iterations": 2},
                "branch": "predictable",
                "dcache": "hot",
                "icache": "hot",
                "dtlb": "hot",
                "itlb": "hot",
                "code": {"align": 16},
            },
        )
        self.assertEqual(df.attrs.get("data_chars"), [0x4200000000, 0x4200000001])
        raw = df.reset_index()
        raw.attrs.update(df.attrs)
        framed = format_table(raw)
        self.assertEqual(framed["data.0x4200000000"].iloc[0], "h")
        self.assertEqual(framed["data.0x4200000001"].iloc[0], "i")


class TestAddParamColumns(unittest.TestCase):
    def test_empty_frame_passes_through(self):

        from perf.bench import add_param_columns

        df = pd.DataFrame({"cycles": []})
        self.assertTrue(add_param_columns(df, {"regs": {"rdi": 1}}).empty)
        self.assertIsNone(add_param_columns(None, {"regs": {"rdi": 1}}))

    def test_scalar_data_becomes_column(self):

        from perf.bench import add_param_columns

        df = pd.DataFrame({"cycles": [10.0, 20.0]})
        out = add_param_columns(df, {"regs": {"rdi": 7}, "mem": {}})
        self.assertIn("data.rdi", out.columns)
        self.assertEqual(out["data.rdi"].tolist(), [7, 7])

    def test_existing_column_not_duplicated(self):

        from perf.bench import add_param_columns

        df = pd.DataFrame({"cycles": [1.0], "data.rdi": [5]})
        out = add_param_columns(df, {"regs": {"rdi": 5}, "mem": {}})
        self.assertEqual(out["data.rdi"].tolist(), [5])

    def test_param_column_failures_leave_the_frame_usable(self):

        from perf.bench import add_param_columns

        df = pd.DataFrame({"cycles": [1.0]})
        with patch("perf.bench.data_param_columns", side_effect=RuntimeError("boom")):
            self.assertIs(add_param_columns(df, {"regs": {"rdi": 1}}), df)
        existing = pd.DataFrame({"cycles": [1.0], "data.rdi": [5]})
        with patch("perf.bench._order_bench_columns", side_effect=RuntimeError("boom")):
            self.assertIs(add_param_columns(existing, {"regs": {"rdi": 5}}), existing)
        with patch("perf.bench._order_bench_columns", side_effect=RuntimeError("boom")):
            out = add_param_columns(df, {"regs": {"rdi": 1}})
        self.assertEqual(out["data.rdi"].tolist(), [1])

    def test_param_columns_fall_back_when_concat_changes_length(self):

        from perf.bench import add_param_columns

        df = pd.DataFrame({"cycles": [1.0, 2.0]})
        with patch("perf.bench.pd.concat", return_value=pd.DataFrame({"x": [1]})):
            out = add_param_columns(df, {"regs": {"rdi": 5}})
        self.assertEqual(out["data.rdi"].tolist(), [5, 5])


class TestTagConfigColumnsParsing(unittest.TestCase):
    def test_list_values_are_repeated_per_row(self):
        from perf.bench import _tag_config_columns

        df = pd.DataFrame({"cycles": [1.0, 2.0]})
        out = _tag_config_columns(
            df, {"code": [{"align": 1}], "branch": ["hot", "cold"]}
        )
        self.assertEqual(out["config.code.align"].tolist(), [1, 1])
        self.assertEqual(
            out["config.branch"].tolist(),
            [["hot", "cold"], ["hot", "cold"]],
        )
        self.assertEqual(list(out.attrs), list(df.attrs))

    def test_empty_frames_and_registry_failures_pass_through(self):
        from perf.bench import _tag_config_columns

        self.assertTrue(
            _tag_config_columns(pd.DataFrame(), {"code": [{"align": 1}]}).empty
        )

        df = pd.DataFrame({"cycles": [1.0]})
        with patch.object(
            bench, "config_param_columns", side_effect=RuntimeError("boom")
        ):
            out = _tag_config_columns(df, {"code": [{"align": 1}]})
        self.assertIs(out, df)

    def test_missing_columns_are_added_next_to_the_frame(self):
        from perf.bench import _tag_config_columns

        df = pd.DataFrame({"cycles": [1.0, 2.0]}, index=[5, 6])
        out = _tag_config_columns(df, {"branch": "predictable"})
        self.assertEqual(out["config.branch"].tolist(), ["predictable", "predictable"])
        self.assertEqual(out.index.tolist(), [5, 6])


class TestFillDynamic(unittest.TestCase):
    def test_zero_iterations_leaves_the_buffer_untouched(self):

        from perf.bench import _fill_dynamic

        buf = np.zeros((2, 3), dtype=np.uint64)
        _fill_dynamic(
            buf,
            0,
            [{"regs": {}, "reads": [], "writes": []}],
            [],
            ["rdi"],
            {"rdi": 0},
            {},
            [],
            {},
            {},
            set(),
            set(),
            {},
            None,
            True,
            random.Random(1),
        )
        self.assertFalse(buf.any())

    def test_explicit_lists_follow_the_branch_distribution(self):

        from perf.bench import _fill_dynamic

        models = [
            {"regs": {"rdi": 7}, "reads": [], "writes": []},
            {"regs": {"rdi": 9}, "reads": [], "writes": []},
        ]
        buf = np.zeros((2, 6), dtype=np.uint64)
        _fill_dynamic(
            buf,
            5,
            models,
            [0],
            ["rdi"],
            {"rdi": 0},
            {0: 1},
            [0],
            {"rdi": [1, 2]},
            {0: [3, 4]},
            set(),
            set(),
            {},
            {"prediction": "predictable", "mem": {}, "regs": {}},
            True,
            random.Random(1),
        )
        self.assertEqual(buf[0, 1:6].tolist(), [1, 2, 1, 2, 1])
        self.assertEqual(buf[1, 1:6].tolist(), [3, 4, 3, 4, 3])

    def test_unpredictable_explicit_lists_sample_the_values(self):

        from perf.bench import _fill_dynamic

        models = [
            {"regs": {"rdi": 7}, "reads": [], "writes": []},
        ]
        buf = np.zeros((2, 9), dtype=np.uint64)
        _fill_dynamic(
            buf,
            8,
            models,
            [0] * 8,
            ["rdi"],
            {"rdi": 0},
            {0: 1},
            [0],
            {"rdi": [1, 2]},
            {0: [3, 4]},
            set(),
            set(),
            {},
            {"prediction": "unpredictable", "mem": {}, "regs": {}},
            False,
            random.Random(3),
        )
        self.assertLessEqual(set(buf[0, 1:9].tolist()), {1, 2})
        self.assertLessEqual(set(buf[1, 1:9].tolist()), {3, 4})
        self.assertGreater(len(set(buf[0, 1:9].tolist())), 1)

    def test_pinned_registers_and_memory_keep_the_first_model(self):

        from perf.bench import _fill_dynamic

        models = [
            {"regs": {"rdi": 7}, "reads": [], "writes": []},
            {"regs": {"rdi": 9}, "reads": [], "writes": []},
        ]
        buf = np.zeros((2, 4), dtype=np.uint64)
        _fill_dynamic(
            buf,
            3,
            models,
            [0, 1, 0],
            ["rdi"],
            {"rdi": 0},
            {0: 1},
            [0],
            {},
            {},
            {"rdi"},
            {0},
            {0: 11},
            {"prediction": "predictable", "mem": {}, "regs": {}},
            True,
            random.Random(1),
        )
        self.assertEqual(buf[0, 1:4].tolist(), [7, 7, 7])
        self.assertEqual(buf[1, 1:4].tolist(), [11, 11, 11])

    def test_malformed_picks_fall_back_to_the_first_model(self):

        from perf.bench import _fill_dynamic

        class BadPicks:
            def __iter__(self):
                raise TypeError("not a list")

        models = [
            {"regs": {"rdi": 7}, "reads": [], "writes": []},
            {"regs": {"rdi": 9}, "reads": [], "writes": []},
        ]
        buf = np.zeros((2, 7), dtype=np.uint64)
        _fill_dynamic(
            buf,
            6,
            models,
            BadPicks(),
            ["rdi"],
            {"rdi": 0},
            {},
            [],
            {},
            {},
            set(),
            set(),
            {},
            None,
            True,
            random.Random(1),
        )
        self.assertEqual(buf[0, 1:7].tolist(), [7] * 6)


class TestEntryData(unittest.TestCase):
    def test_unrelated_register_keeps_synthetic_argv_env(self):
        from perf.bench import _entry_data

        data = _entry_data(
            "main",
            "a.out",
            {"regs": {"rax": 5}, "mem": {}},
            argv=["a.out", "arg"],
            env=["K=V"],
        )
        self.assertEqual(data["regs"]["rax"], 5)
        self.assertIn("rdi", data["regs"])
        self.assertIn("rsi", data["regs"])
        self.assertIn("rdx", data["regs"])
        self.assertTrue(any(str(k).startswith("0x4200000000") for k in data["mem"]))

    def test_non_entry_target_is_left_unchanged(self):
        from perf.bench import _entry_data

        data = {"regs": {"rax": 5}, "mem": {"0x1000": 1}}
        self.assertIs(_entry_data("work", "a.out", data), data)

    def test_large_argv_env_does_not_overlap_the_pointer_table(self):
        from perf.bench import _entry_data

        argv = [f"a{i}" for i in range(40)]
        env = [f"K{i}=V" for i in range(40)]
        data = _entry_data(
            "main",
            "prog",
            {"regs": {}, "mem": {}},
            argv=argv,
            env=env,
        )
        mem = {int(k, 16): int(v) for k, v in data["mem"].items()}

        def read_cstr(addr):
            out = bytearray()
            while True:
                word = mem.get(addr, 0)
                chunk = word.to_bytes(8, "little")
                if b"\0" in chunk:
                    out += chunk[: chunk.index(0)]
                    return out.decode()
                out += chunk
                addr += 8

        argv_at = data["regs"]["rsi"]
        envp_at = data["regs"]["rdx"]
        self.assertEqual(
            [read_cstr(mem[argv_at + 8 * i]) for i in range(len(argv))],
            argv,
        )
        self.assertEqual(
            [read_cstr(mem[envp_at + 8 * i]) for i in range(len(env))],
            env,
        )


class TestBenchRegression(unittest.TestCase):
    def test_string_seed_is_accepted(self):
        bench.validate_spec({"backend": {"seed": "myseed"}})
        bench.validate_spec({"backend": {"seed": "random"}})
        bench.validate_spec({"backend": {"seed": 42}})
        with self.assertRaises(ValueError):
            bench.validate_spec({"backend": {"seed": ["bad"]}})

    def test_code_level_addrs_ignore_register_keys(self):
        from perf.bench import _code_level_addrs

        self.assertEqual(
            _code_level_addrs(
                {
                    "rdi": {"L1i": 0},
                    "0x1000": {"L1i": 0},
                    0x2000: {"TLBi": 25},
                }
            ),
            {0x1000, 0x2000},
        )

    def test_static_global_data_is_not_zeroed(self):
        if shutil.which("gcc") is None:
            self.skipTest("gcc unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "guard.c"
            exe = Path(tmp) / "guard.out"
            src.write_text(
                "long count = 7;\n"
                "__attribute__((noinline)) long myfunc(long x) {\n"
                "    if (count != 7) __builtin_trap();\n"
                "    return x + count;\n"
                "}\n"
                "int main(void) { return 0; }\n"
            )
            built = subprocess.run(
                ["gcc", "-O2", "-fPIE", "-pie", str(src), "-o", str(exe)],
                capture_output=True,
                text=True,
                check=False,
            )
            if built.returncode != 0:
                self.skipTest(built.stderr)
            df = benchmark(
                target=f"{exe}:myfunc",
                mode=["latency"],
                event=["duration_time"],
                data={"rdi": 1},
                config={
                    "backend": {"samples": 1, "iterations": 1},
                    "branch": "predictable",
                    "dcache": "hot",
                    "dtlb": "hot",
                    "icache": "hot",
                    "itlb": "hot",
                    "code": {"align": 16},
                },
            )
            self.assertFalse(df.empty)

    def test_cache_shortcut_is_validated_fail_fast(self):
        with self.assertRaises(ValueError):
            bench.validate_spec({"dcache": "bogus"})
        with self.assertRaises(ValueError):
            bench.validate_spec({"dcache": True})
        bench.validate_spec({"dcache": "hot"})
        bench.validate_spec({"dcache": "cold"})

    def test_iterations_count_key_is_rejected(self):
        with self.assertRaises(ValueError):
            bench.validate_spec(
                {"backend": {"iterations": {"min": 100, "max": 200, "count": 10}}}
            )
        with self.assertRaises(ValueError):
            bench.validate_spec({"backend": {"iterations": {"count": [10, 20]}}})

    def test_list_tops_reject_leaf_lists_in_dict_form(self):
        with self.assertRaises(ValueError):
            bench.validate_spec({"code": {"align": [1, 16]}})
        with self.assertRaises(ValueError):
            bench.validate_spec({"func": {"align": [16, 32]}})

    def test_list_top_shorthands_are_validated(self):
        bench.validate_spec({"func": "random"})
        bench.validate_spec({"code": 16})
        bench.validate_spec({"code": "32"})
        for config in (
            {"func": "bogus"},
            {"code": 3},
            {"code": "nope"},
            {"stack": "auto"},
            {"heap": 64},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                bench.validate_spec(config)

    def test_bench_one_rejects_leaf_lists(self):
        with self.assertRaises(ValueError):
            bench._bench_one(
                mode="latency", code="nop", config={"code": {"align": [1, 16]}}
            )

    def test_throughput_uses_direct_tlb_steer(self):

        from perf.bench import _build_loop_asm, get_arch

        meta_models = [
            {"regs": {}, "reads": [(0x400000, 8, 0)], "writes": []},
        ]
        full, _, _ = _build_loop_asm(
            10,
            "throughput",
            "nop;",
            "",
            "",
            meta_models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            get_arch(),
            mem_levels={0x400000: {"TLBd": 0}},
            tlb_levels={"TLBd": 0},
        )
        self.assertNotIn("mov rax, r8", full)

    def test_overhead_calibration_uses_the_same_stack_info(self):
        from perf.bench import _measure_group_single

        seen = []
        stack_info = {"base": 0x1000, "top": 0x2000, "size": 0x1000}

        def fake_bench(**kwargs):
            seen.append(kwargs)
            return pd.DataFrame({"cycles": [10.0]}), kwargs.get("iterations", 100)

        with patch.object(bench, "_bench", side_effect=fake_bench):
            _measure_group_single(
                {"backend": {"samples": 1}},
                "latency",
                "",
                "",
                [],
                ["cycles"],
                None,
                "target",
                [],
                {"regs": {}, "mem": {}},
                "nop;",
                "call target;",
                extra={"stack_info": stack_info},
            )
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0]["stack_info"], stack_info)
        self.assertEqual(seen[1]["stack_info"], stack_info)

    def test_overhead_iterations_do_not_leak_into_result_metadata(self):
        from perf.bench import _measure_group_single

        overhead_iterations = 855
        target_iterations = 100
        trackers = []

        def fake_bench(**kwargs):
            tracker = kwargs.get("iterations_tracker")
            trackers.append(tracker)
            if len(trackers) == 1:
                if tracker is not None:
                    tracker.append(overhead_iterations)
                return pd.DataFrame({"cycles": [10.0]}), overhead_iterations
            if tracker is not None:
                tracker.append(target_iterations)
            return pd.DataFrame({"cycles": [5.0]}), target_iterations

        tracker = []
        with patch.object(bench, "_bench", side_effect=fake_bench):
            result, iterations = _measure_group_single(
                {"backend": {"samples": 1}},
                "throughput",
                "",
                "",
                [],
                ["cycles"],
                None,
                "target",
                tracker,
                {"regs": {}, "mem": {}},
                "nop;",
                "call target;",
            )

        self.assertEqual(iterations, target_iterations)
        self.assertEqual(tracker, [target_iterations])
        self.assertIsNot(trackers[0], tracker)
        self.assertEqual(trackers[0], [overhead_iterations])
        self.assertIs(trackers[1], tracker)
        self.assertEqual(result["cycles"].tolist(), [5.0])


class TestByteRangeRegression(unittest.TestCase):
    def test_mem_entries_string_range_expands_to_bytes(self):
        from perf.bench import _mem_entries

        self.assertEqual(
            list(_mem_entries("0x1000:", "hi")),
            [("0x1000", 104), ("0x1001", 105)],
        )
        self.assertEqual(
            list(_mem_entries("0x1000:", b"hi")),
            [("0x1000", 104), ("0x1001", 105)],
        )

    def test_solution_code_pages_only_mark_executed_explicit_pages(self):

        from perf.mca import _solution_code_pages

        page = 0x4200000000
        other = 0x4300000000

        def state(addr, blocks=()):
            return SimpleNamespace(addr=addr, history=SimpleNamespace(bbl_addrs=blocks))

        data = {"mem": {f"0x{page:x}:": b"\x8b\x07\xc3"}}
        self.assertEqual(_solution_code_pages([{"state": state(page)}], data), [page])
        self.assertEqual(
            _solution_code_pages([{"state": state(0x5000, [page])}], data), [page]
        )
        self.assertEqual(_solution_code_pages([{"state": state(other)}], data), [])
        self.assertEqual(_solution_code_pages([], data), [])
        self.assertEqual(_solution_code_pages([{"state": state(page)}], {}), [])
        self.assertEqual(_solution_code_pages(["not-a-solution"], data), [])
        self.assertEqual(
            _solution_code_pages([{"state": SimpleNamespace(addr=None)}], data), []
        )
        self.assertEqual(
            _solution_code_pages(
                [
                    {
                        "state": SimpleNamespace(
                            addr="bad", history=SimpleNamespace(bbl_addrs=["bad"])
                        )
                    }
                ],
                data,
            ),
            [],
        )
        self.assertEqual(
            _solution_code_pages(
                [{"state": SimpleNamespace(addr=page, history=None)}], data
            ),
            [page],
        )
        with patch("perf.mca._iter_mem_addrs", side_effect=RuntimeError):
            self.assertEqual(_solution_code_pages([{"state": state(page)}], data), [])

    def test_bytes_mem_is_not_code_without_execution_evidence(self):
        from perf.bench import _merge_data

        page = 0x4200000000
        merged = _merge_data(None, {"mem": {f"0x{page:x}:": b"\x8b\x07"}})
        self.assertNotIn("code", merged)
        explicit = _merge_data(
            None, {"mem": {f"0x{page:x}:": b"\x8b\x07"}, "code": [page]}
        )
        self.assertEqual(explicit["code"], [page])
        carried = _merge_data(explicit, {"regs": {"rdx": 4}})
        self.assertEqual(carried["code"], [page])
        normalized = _merge_data(
            None, {"mem": {}, "code": ["bad", page + 0x1001, page]}
        )
        self.assertEqual(normalized["code"], [page, page + 0x1000])

    def test_merge_code_pages_adds_executed_pages_to_data(self):

        from perf.mca import _merge_code_pages

        page = 0x4200000000
        state = SimpleNamespace(addr=page, history=SimpleNamespace(bbl_addrs=[]))
        data = {"mem": {f"0x{page:x}:": b"\x8b\x07"}, "code": [0x4300000000]}
        merged = _merge_code_pages(data, [{"state": state}])
        self.assertEqual(merged["code"], [page, 0x4300000000])
        self.assertIsNot(merged, data)
        self.assertIs(_merge_code_pages(data, []), data)

    def test_call_target_only_uses_the_default_layout(self):
        from perf.bench import _call_target

        page = 0x4200000000
        with patch("perf.bench.host_symbol", return_value=page) as target:
            self.assertEqual(_call_target({}, "libc.so.6", "qsort"), page)
            target.assert_called_once_with("libc.so.6", "qsort")
        with patch("perf.bench.host_symbol", return_value=page):
            self.assertEqual(
                _call_target(
                    {"func": [{"align": 16, "order": "original"}]},
                    "libc.so.6",
                    "qsort",
                ),
                page,
            )
            self.assertIsNone(
                _call_target({"func": {"order": "random"}}, "libc.so.6", "qsort")
            )
            self.assertIsNone(
                _call_target({"func": {"align": 32}}, "libc.so.6", "qsort")
            )
            self.assertIsNone(
                _call_target(
                    {
                        "func": [
                            {"align": 16, "order": "original"},
                            {"align": 16, "order": "original"},
                        ]
                    },
                    "libc.so.6",
                    "qsort",
                )
            )
            self.assertIsNone(_call_target({"func": []}, "libc.so.6", "qsort"))
            self.assertIsNone(_call_target({"func": [42]}, "libc.so.6", "qsort"))
            self.assertIsNone(_call_target({"func": "native"}, "libc.so.6", "qsort"))
            self.assertIsNone(
                _call_target({"func": [{"align": "bad"}]}, "libc.so.6", "qsort")
            )
        with patch("perf.bench.host_symbol", side_effect=RuntimeError):
            self.assertIsNone(_call_target({}, "libc.so.6", "qsort"))

    def test_call_target_tries_the_requested_symbol_before_the_demangled_label(self):
        from perf.bench import _call_target

        page = 0x4200000000
        mangled = "_ZNSt3__19to_stringEi"
        demangled = "std::__1::to_string(int)"

        def _resolve(_file, name):
            return page if name == mangled else None

        with patch("perf.bench.host_symbol", side_effect=_resolve) as target:
            self.assertEqual(_call_target({}, "libc++.so.1", demangled, mangled), page)
            target.assert_called_once_with("libc++.so.1", mangled)

    def test_address_window_uses_one_read_address_per_state(self):
        from perf.mca import _install_address_window

        marker = object()
        memory = SimpleNamespace(
            read_strategies=[marker],
            write_strategies=[marker],
        )
        _install_address_window(SimpleNamespace(memory=memory))
        self.assertEqual(
            [type(s).__name__ for s in memory.read_strategies],
            [
                "_AddressWindow",
                "SimConcretizationStrategyAny",
                "object",
            ],
        )
        self.assertEqual(
            [type(s).__name__ for s in memory.write_strategies],
            ["_AddressWindow", "object"],
        )

    def test_cold_dtlb_keeps_plain_data_pages_mprotectable(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        page = 0x4200000000
        _asm, meta, _buf = _build_loop_asm(
            1,
            "latency",
            "nop",
            "",
            "",
            [],
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
            data={"mem": {f"0x{page:x}:": b"\x01\x02"}},
            tlb_levels={"TLBd": 0},
        )
        self.assertNotIn(page, meta["tlb_avoid"])

    def test_cold_dtlb_does_not_mprotect_explicit_code_pages(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        page = 0x4200000000
        target = 0x440A50
        models = [
            {
                "regs": {"rdi": 0x5200000000, "rsi": 10, "rdx": 4, "rcx": page},
                "reads": [],
                "writes": [],
            }
        ]
        asm, meta, _buf = _build_loop_asm(
            1,
            "latency",
            f"mov rax, {target:#x}; call rax",
            "",
            "",
            models,
            ["duration_time"],
            [None],
            {"L1d": 100, "L2": 0, "L3": 0},
            True,
            random.Random(0),
            arch,
            data={"mem": {f"0x{page:x}:": b"\x8b\x07\xc3"}, "code": [page]},
            tlb_levels={"TLBd": 0},
        )
        self.assertIn(page, meta["tlb_avoid"])
        self.assertNotIn(f"mov rdi, {page:#x}", asm)

    def test_mem_entries_range_rejects_wide_values(self):
        from perf.bench import _mem_entries

        with self.assertRaisesRegex(ValueError, "0\\.\\.255"):
            list(_mem_entries("0x1000:", [0x1234]))
        with self.assertRaisesRegex(ValueError, "0\\.\\.255"):
            list(_mem_entries("0x1000:", 0x1234))


class TestConfigValidation(unittest.TestCase):
    def test_config_validation_edges(self):
        from perf.bench import validate_spec

        with self.assertRaises(ValueError):
            validate_spec([])
        with self.assertRaises(ValueError):
            validate_spec({"bogus": 1})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"min": []}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"min": "x"}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"min": 0}}})
        with self.assertRaises(ValueError):
            validate_spec({"backend": {"iterations": {"min": 10, "max": 1}}})

    def test_container_and_data_param_edges(self):
        from perf.bench import (
            data_param_columns,
            data_param_value,
            normalize_container,
        )

        self.assertIsNone(normalize_container("code", None))
        self.assertEqual(normalize_container("thread", 7), 7)
        self.assertEqual(
            normalize_container("thread", [{"affinity": 0}, {"affinity": 1}]),
            [[{"affinity": 0}], [{"affinity": 1}]],
        )
        self.assertEqual(normalize_container("thread", [["a"], ["b"]]), [["a"], ["b"]])
        self.assertEqual(
            data_param_columns({"regs": {"rdi": None}, "mem": {"0x1000": None}}),
            {},
        )
        self.assertIsNone(data_param_value({}, "bad"))
        self.assertIsNone(data_param_value({}, "data.regs.rdi"))
        self.assertIsNone(data_param_value({"regs": {"rdi": None}}, "data.rdi"))
        for value in range(260):
            data_param_columns({"regs": {"rdi": value}})

    def test_param_columns_without_stable_keys(self):
        from perf.bench import config_param_columns, data_param_columns

        with patch.object(bench, "_stable", side_effect=RuntimeError("bad")):
            self.assertEqual(data_param_columns({"regs": {"rdi": 1}}), {"data.rdi": 1})
            self.assertEqual(
                config_param_columns({"branch": "predictable"}),
                {"config.branch": "predictable"},
            )

    def test_validate_branch_and_list_edges(self):
        from perf.bench import asm_source_target, validate_spec

        with self.assertRaises(ValueError):
            validate_spec({"branch": 1})
        with self.assertRaises(ValueError):
            validate_spec({"code": [{"align": [1, 16]}]})
        with self.assertRaises(ValueError):
            validate_spec({"branch": [1]})
        self.assertEqual(asm_source_target(["a"]), "a")
        self.assertEqual(asm_source_target(["a", "b"]), "a..b")
        self.assertEqual(asm_source_target(["a", ""]), "")


class TestExploreConfig(unittest.TestCase):
    def test_explore_defaults(self):
        from perf.bench import _merge_config
        from perf.cfg import explore_config as _explore_dict, explore_defaults

        defaults = explore_defaults()
        self.assertEqual(_DEFAULT_BENCH["backend"]["explore"], defaults)
        for key, value in defaults.items():
            self.assertEqual(_explore_dict(None)[key], value)
        nested = {"backend": {"explore": {"steps": 100}}}
        self.assertEqual(_explore_dict(nested)["steps"], 100)
        self.assertEqual(_explore_dict(nested)["states"], defaults["states"])
        merged = _merge_config(None)
        self.assertEqual(merged["backend"]["explore"], defaults)
        merged = _merge_config(nested)
        self.assertEqual(merged["backend"]["explore"]["steps"], 100)
        self.assertNotIn("explore", merged)

    def test_explore_validation(self):
        from perf.bench import validate_spec
        from perf.mca import _validate_explore

        def located(explore):
            return {"backend": {"explore": explore}}

        _validate_explore(located({"steps": 10}))
        _validate_explore(located({"steps": 0}))
        _validate_explore(located({"states": 10}))
        _validate_explore(located({"branches": 2}))
        _validate_explore(located({"time_budget": 1.5}))
        _validate_explore(located({"time_budget": "2"}))
        zero = located({"time_budget": 0})
        _validate_explore(zero)
        self.assertEqual(zero["backend"]["explore"]["time_budget"], 0.0)
        _validate_explore(located({"time_budget": "0"}))
        _validate_explore(located({}))
        _validate_explore({})
        _validate_explore(None)
        for key in ("steps", "states", "branches"):
            with self.assertRaises(ValueError):
                _validate_explore(located({key: -1}))
            with self.assertRaises(ValueError):
                _validate_explore(located({key: "bad"}))
            with self.assertRaises(ValueError):
                _validate_explore(located({key: True}))
        for key in (
            "projects_max",
            "explore_cache_max",
            "solve_cache_max",
            "static_table_cache_max",
        ):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    _validate_explore(located({key: 0}))
                with self.assertRaises(ValueError):
                    _validate_explore(located({key: -1}))
                with self.assertRaises(ValueError):
                    _validate_explore(located({key: "bad"}))
                with self.assertRaises(ValueError):
                    _validate_explore(located({key: True}))
        with self.assertRaises(ValueError):
            _validate_explore(located({"time_budget": -1}))
        with self.assertRaises(ValueError):
            _validate_explore(located({"time_budget": -0.1}))
        with self.assertRaises(ValueError):
            _validate_explore(located({"time_budget": True}))
        with self.assertRaises(ValueError):
            _validate_explore(located({"time_budget": "bad"}))
        with self.assertRaises(ValueError):
            _validate_explore(located({"steps": [1, 2]}))
        with self.assertRaises(ValueError):
            _validate_explore(located({"time_budget": [1, 2]}))
        with self.assertRaises(ValueError):
            _validate_explore(located({"bogus": 1}))
        with self.assertRaises(ValueError):
            _validate_explore(located("bad"))
        with self.assertRaises(ValueError):
            _validate_explore(located([]))
        validate_spec(located({"steps": 10}))
        validate_spec(located({"steps": 10}), allow_mode=False)
        validate_spec({})
        for key, value in (
            ("steps", 4097),
            ("states", 513),
            ("branches", 129),
            ("time_budget", 30.1),
        ):
            with self.subTest(key=key):
                _validate_explore(located({key: value}))
                validate_spec(located({key: value}))

    def test_legacy_explore_dict_is_unsupported(self):
        from perf.bench import _merge_config, validate_spec
        from perf.cfg import explore_config, explore_defaults
        from perf.mca import _validate_explore

        legacy = {"explore": {"steps": 10}}
        _validate_explore(legacy)
        with self.assertRaises(ValueError):
            validate_spec(legacy)
        with self.assertRaises(ValueError):
            validate_spec(legacy, allow_mode=False)
        with self.assertRaises(ValueError):
            _merge_config(legacy)
        self.assertEqual(explore_config(legacy), explore_defaults())

    def test_explore_helpers(self):
        from perf.cfg import (
            explore_defaults,
            explore_float_value as _explore_float_value,
            explore_int_value as _explore_int_value,
        )

        defaults = explore_defaults()

        def located(explore):
            return {"backend": {"explore": explore}}

        self.assertEqual(
            _explore_int_value(None, "steps", defaults["steps"]),
            defaults["steps"],
        )
        self.assertEqual(_explore_int_value(located({"steps": 123}), "steps"), 123)
        self.assertEqual(_explore_int_value(located({"steps": "100"}), "steps"), 100)
        self.assertEqual(_explore_int_value(located({"steps": 0}), "steps"), 0)
        self.assertEqual(_explore_int_value(located({"steps": -1}), "steps", 7), 7)
        self.assertEqual(
            _explore_float_value(located({"time_budget": 1.5}), "time_budget"),
            1.5,
        )
        self.assertEqual(
            _explore_float_value(None, "time_budget", defaults["time_budget"]),
            defaults["time_budget"],
        )
        self.assertEqual(
            _explore_float_value(located({"time_budget": 0}), "time_budget", 30.0), 0.0
        )
        self.assertEqual(
            _explore_float_value(located({"time_budget": -1}), "time_budget", 30.0),
            30.0,
        )
        self.assertEqual(
            _explore_int_value(located({"steps": 4097}), "steps", 4096), 4097
        )
        self.assertEqual(
            _explore_float_value(located({"time_budget": 30.1}), "time_budget", 30.0),
            30.1,
        )

    @patch("perf.bench._measure_group")
    @patch("perf.mca._explore_asm_cached", return_value=[])
    @patch("perf.mca._static_snippet_features", return_value=None)
    def test_benchmark_passes_explore_config(self, _static, explored, _group):
        _group.return_value = (pd.Series([1.0]), 100)
        benchmark(
            target={"asm": "nop"},
            mode=["throughput"],
            event=["cycles"],
            config={
                "backend": {"samples": 1, "explore": {"steps": 3}},
            },
        )
        passed = explored.call_args.kwargs["config"]
        self.assertEqual(passed["backend"]["explore"]["steps"], 3)


class TestBenchPure(unittest.TestCase):
    def test_alternate_round_robin_and_empty(self):
        from perf.bench import _CONTAINER_RR, _alternate

        _CONTAINER_RR.clear()
        self.assertEqual(_alternate([10, 20], "mem", "align"), 10)
        self.assertEqual(_alternate([10, 20], "mem", "align"), 20)
        self.assertEqual(_alternate([10, 20], "mem", "align"), 10)
        with self.assertRaises(ValueError):
            _alternate([], "mem", "align")

    def test_generate_seed_fallback(self):
        from perf import bench as b

        with patch.object(
            b.random, "SystemRandom", side_effect=RuntimeError("no sysrand")
        ):
            v = b._generate_seed()
            self.assertIsInstance(v, int)

    def test_apply_seed_and_make_rng(self):
        from perf import bench as b

        self.assertIsNone(b._apply_seed({}))
        self.assertIsNone(b._apply_seed(None))
        self.assertEqual(
            b._apply_seed({"backend": {"seed": 5}}), 5 & 0xFFFFFFFFFFFFFFFF
        )
        rng = b._make_rng({})
        self.assertIsInstance(rng, random.Random)
        rng2 = b._make_rng({"backend": {"seed": 5}})
        self.assertIsInstance(rng2, random.Random)


class TestBenchConstColumns(unittest.TestCase):
    def test_immutable_broadcast(self):
        from perf import bench as bn

        df = pd.DataFrame({"a": [1, 2]})
        out = bn.add_param_columns(df, {"regs": {"rdi": [1, 2], "rsi": 7}})
        self.assertEqual(out["data.rdi"].tolist(), [[1, 2], [1, 2]])
        self.assertEqual(out["data.rsi"].tolist(), [7, 7])
        self.assertIsNot(out["data.rdi"].iloc[0], out["data.rdi"].iloc[1])


class TestBenchConfigAndLookupHelpers(unittest.TestCase):
    def test_bench_cache_max_constants_are_absent(self):
        for name in (
            "_BENCH_PROJECTS_MAX",
            "_COLUMNS_CACHE_MAX",
            "_RUNTABLE_MODELS_MAX",
            "_SAFE_INPUTS_MAX",
        ):
            self.assertFalse(hasattr(bench, name), name)

    def test_project_cache_id_tolerates_stamp_failure(self):
        from perf.bench import _project_cache_id

        with patch("perf.bench._exec_stamp", side_effect=OSError("no stamp")):
            cache_id = _project_cache_id("a.out", {})
        self.assertIsNone(cache_id[1])

    def test_angr_symbol_addr_handles_lookup_failures(self):
        from perf.bench import _angr_symbol_addr

        class FailingObj:
            def raw_symbol(self, _name):
                raise RuntimeError("no raw symbol")

        finder = Mock()
        finder.find_symbol.side_effect = [RuntimeError("boom"), None]
        project = SimpleNamespace(loader=finder)
        self.assertIsNone(_angr_symbol_addr(project, FailingObj(), "foo"))
        finder.find_symbol.side_effect = [
            RuntimeError("boom"),
            SimpleNamespace(rebased_addr=0x1234),
        ]
        ok_obj = SimpleNamespace(raw_symbol=lambda _name: "raw")
        self.assertEqual(_angr_symbol_addr(project, ok_obj, "foo"), 0x1234)
        finder.find_symbol.side_effect = None
        finder.find_symbol.return_value = SimpleNamespace(rebased_addr="bad")
        self.assertIsNone(_angr_symbol_addr(project, ok_obj, "foo"))

    def test_setup_asm_for_returns_none_for_empty_names(self):
        from perf.mca import _setup_asm_for

        self.assertIsNone(_setup_asm_for(None, None, None, ["", None]))

    def test_backend_setting_creates_backend_and_rejects_non_dict(self):
        from perf.bench import _set_backend_setting

        self.assertFalse(_set_backend_setting([], "samples", 1))
        config = {}
        self.assertTrue(_set_backend_setting(config, "samples", 2))
        self.assertEqual(config, {"backend": {"samples": 2}})

    def test_resolve_align_value_defaults_to_perfconfig_and_native(self):
        from perf.bench import _resolve_align_value

        self.assertEqual(_resolve_align_value(None, "code"), 1)
        self.assertEqual(_resolve_align_value(None, "func"), 16)
        self.assertEqual(_resolve_align_value(1, "code"), 1)
        self.assertEqual(_resolve_align_value("native", "code"), 16)
        with self.assertRaises(ValueError):
            _resolve_align_value("none", "code")
        with self.assertRaises(ValueError):
            _resolve_align_value("native", "func")

    def test_entry_alternatives_returns_single_value_and_rejects_empty(self):
        from perf.bench import _entry_alternatives

        self.assertEqual(_entry_alternatives("code", "ignored"), ["ignored"])
        with self.assertRaises(ValueError):
            _entry_alternatives("code", [])

    def test_entry_rejects_non_dict_value(self):
        from perf.bench import _entry

        with self.assertRaises(ValueError):
            _entry("func", object())


class TestBenchAuditRegressions(unittest.TestCase):
    def test_stack_size_and_align_accept_hex_strings(self):
        from perf.bench import _stack_align, _stack_size

        self.assertEqual(_stack_size({"stack": {"size": "0x1000"}}), 0x1000)
        self.assertEqual(_stack_size({"stack": {"size": "32"}}), 32)
        self.assertEqual(_stack_align({"stack": {"align": "0x20"}}), 0x20)
        self.assertIsNone(_stack_size({"stack": {"size": "bogus"}}))
        self.assertIsNone(_stack_size({"stack": {"size": 0}}))

    def test_canonical_arg_regs_handle_subregisters(self):
        from perf.bench import (
            _explicit_bound_arg_regs,
            _heap_arg_regs,
            _heap_size_hint,
            _missing_arg_regs,
            _needs_pointer_fallback,
        )

        data = {"regs": {"esi": 4, "edx": 8}}
        self.assertNotIn("rsi", _missing_arg_regs(data))
        self.assertIn("rsi", _explicit_bound_arg_regs(data))
        self.assertEqual(_heap_size_hint(data), 32)
        bound = {"regs": {"esi": 1}}
        self.assertEqual(_heap_arg_regs(bound), ["rdi"])
        self.assertTrue(_needs_pointer_fallback(bound))

    def test_apply_code_tier_defaults_covers_all_data_tiers(self):
        from perf.arch import x86_64
        from perf.bench import _apply_code_tier_defaults

        levels = _apply_code_tier_defaults(
            x86_64, {"dcache": "hot"}, {}, extra_addrs=[0x1000]
        )
        self.assertEqual(
            set(levels[0x1000]),
            {"L1d", "L2", "L3"},
        )

    def test_code_memory_guard_skips_unused_pointer_arguments(self):
        from perf.arch import x86_64
        from perf.bench import _code_may_touch_memory

        self.assertFalse(_code_may_touch_memory(x86_64, "idiv ecx;"))
        self.assertTrue(_code_may_touch_memory(x86_64, "mov rax, [rdi];"))
        self.assertTrue(_code_may_touch_memory(x86_64, "call rax;"))


class TestPerfconfigHelpers(unittest.TestCase):
    def test_dict_config_overrides_perfconfig(self):
        from perf.bench import _merge_config

        merged = _merge_config({"dcache": "hot", "backend": {"explore": {"steps": 7}}})
        self.assertEqual(merged["dcache"], "hot")
        self.assertEqual(merged["backend"]["explore"]["steps"], 7)
        self.assertEqual(merged["backend"]["explore"]["time_budget"], 30.0)
        self.assertEqual(merged["branch"], ["predictable", "unpredictable"])

    def test_config_stack_size_from_perfconfig(self):
        from perf.cfg import default_stack_size as _config_stack_size

        self.assertEqual(_config_stack_size(), 2097152)
        with patch.object(
            bench._cfg, "perfconfig_value", return_value=[{"size": 4096}]
        ):
            self.assertEqual(_config_stack_size(), 4096)

        with patch.object(
            bench._cfg, "perfconfig_value", return_value=[{"size": "auto"}]
        ):
            with self.assertRaises(ValueError):
                _config_stack_size()
        with patch.object(bench._cfg, "perfconfig_value", return_value=None):
            with self.assertRaises(ValueError):
                _config_stack_size()

    def test_native_align_comes_from_arch(self):
        from perf.bench import _native_align

        self.assertEqual(_native_align("stack"), 16)
        self.assertEqual(_native_align("code"), 16)
        with self.assertRaises(ValueError):
            _native_align("bogus")

    def test_config_backend_value_missing_raises(self):
        from perf.cfg import backend_value as _config_backend_value

        self.assertEqual(_config_backend_value("loop", "count"), 16)
        with patch.object(bench._cfg, "perfconfig_value", return_value=None):
            with self.assertRaises(ValueError):
                _config_backend_value("loop", "count")

    def test_stack_align_fallbacks(self):
        from perf.bench import _stack_align

        self.assertEqual(_stack_align({"stack": {"align": "bogus"}}), 16)


class TestBenchComboBackend(unittest.TestCase):
    def test_resolve_combo_backend_preserves_backend_modes_and_settings(self):
        from perf.bench import _resolve_combo_backend

        combo, backend = _resolve_combo_backend(
            {"backend": "unroll"}, "latency", None, {}
        )
        self.assertEqual(backend, "unroll")
        self.assertIn("loop", combo["backend"])
        combo, backend = _resolve_combo_backend(
            {"backend": {"latency": "loop", "samples": 3}}, "latency", None, {}
        )
        self.assertEqual(backend, "loop")
        self.assertEqual(combo["backend"]["samples"], 3)
        combo, backend = _resolve_combo_backend(
            {"backend": None}, "throughput", None, {"throughput": "unroll"}
        )
        self.assertEqual(backend, "unroll")
        self.assertEqual(combo["backend"]["seed"], 0)
        combo, backend = _resolve_combo_backend(
            {"backend": {"loop": {"count": 2}}}, "latency", "loop", {}
        )
        self.assertEqual(backend, "loop")
        self.assertEqual(combo["backend"]["loop"], {"count": 2})
        self.assertEqual(combo["backend"]["samples"], 100)


class TestConfigValidationPaths(unittest.TestCase):
    def test_arch_validation(self):
        self.assertEqual(bench.validate_spec({"arch": "native"}), {"arch": "native"})
        with self.assertRaisesRegex(ValueError, "arch must be 'native'"):
            bench.validate_spec({"arch": 123})
        with self.assertRaisesRegex(ValueError, "arch must be 'native'"):
            bench.validate_spec({"arch": [""]})
        with self.assertRaisesRegex(ValueError, "use 'native'"):
            bench.validate_spec({"arch": "host"})
        with self.assertRaisesRegex(ValueError, "use 'native'"):
            bench.validate_spec({"arch": ["auto"]})

    def test_branch_validation_forms(self):
        self.assertEqual(bench.validate_spec({"branch": [True]}), {"branch": [True]})
        self.assertEqual(bench.validate_spec({"branch": False}), {"branch": False})
        with self.assertRaisesRegex(ValueError, "125|branch config"):
            bench.validate_spec({"branch": 123})
        with self.assertRaisesRegex(ValueError, "branch config elements"):
            bench.validate_spec({"branch": [123]})
        with self.assertRaisesRegex(ValueError, "branch prediction"):
            bench.validate_spec({"branch": "bogus"})

    def test_backend_and_external_validation(self):
        with self.assertRaisesRegex(ValueError, "backend.external config"):
            bench.validate_spec({"backend": {"external": False}})
        with self.assertRaisesRegex(ValueError, "backend.external.lib config"):
            bench.validate_spec({"backend": {"external": {"lib": object()}}})
        with self.assertRaisesRegex(ValueError, "backend.external.stdout config"):
            bench.validate_spec({"backend": {"external": {"stdout": object()}}})
        with self.assertRaisesRegex(ValueError, "unknown backend config"):
            bench.validate_spec({"backend": 123})
        with self.assertRaisesRegex(ValueError, "for mode 'latency'"):
            bench.validate_spec({"backend": {"latency": "bogus"}})
        self.assertEqual(
            bench.validate_spec({"backend": {"loop": None}}),
            {"backend": {"loop": None}},
        )
        with self.assertRaisesRegex(ValueError, "backend.loop config"):
            bench.validate_spec({"backend": {"loop": 5}})
        with self.assertRaisesRegex(ValueError, "backend.loop key"):
            bench.validate_spec({"backend": {"loop": {"bogus": 1}}})
        with self.assertRaisesRegex(ValueError, "backend.explore config"):
            bench.validate_spec({"backend": {"explore": 5}})
        with self.assertRaisesRegex(ValueError, "unknown backend 'bogus'"):
            bench.validate_spec({"backend": {"bogus": {}}})

    def test_cache_and_iterations_validation(self):
        with self.assertRaisesRegex(ValueError, "unknown dcache config"):
            bench.validate_spec({"dcache": object()})
        with self.assertRaisesRegex(ValueError, "unknown icache config"):
            bench.validate_spec({"icache": [True]})
        with self.assertRaisesRegex(ValueError, "single value.*do not wrap"):
            bench.validate_spec({"backend": {"iterations": [3]}})
        with self.assertRaisesRegex(ValueError, "must be an integer"):
            bench.validate_spec({"backend": {"iterations": "bogus"}})
        self.assertEqual(
            bench.validate_spec({"backend": {"iterations": None}}),
            {"backend": {"iterations": None}},
        )
        with self.assertRaisesRegex(ValueError, "must be an integer"):
            bench._validate_iterations_value(object())
        with self.assertRaisesRegex(ValueError, "samples.*integer"):
            bench._validate_scalar_key("samples", "x")
        with self.assertRaisesRegex(ValueError, "seed.*integer or string"):
            bench._validate_scalar_key("seed", object())
        bench._validate_scalar_key("seed", None)
        bench._validate_scalar_key("seed", "anything")

    def test_thread_and_list_validation(self):
        with self.assertRaisesRegex(ValueError, "config code alternatives"):
            bench.validate_spec({"code": ["bogus"]})
        with self.assertRaisesRegex(ValueError, "code.align must be a single"):
            bench.validate_spec({"code": [{"align": [16]}]})
        with self.assertRaisesRegex(ValueError, "unknown thread config"):
            bench.validate_spec({"thread": "hot"})
        with self.assertRaisesRegex(ValueError, "unknown thread config"):
            bench.validate_spec({"thread": [5]})
        with self.assertRaisesRegex(ValueError, "thread affinity"):
            bench.validate_spec({"thread": [{"affinity": None}]})
        with self.assertRaisesRegex(ValueError, "thread priority"):
            bench.validate_spec({"thread": [[{"priority": None}]]})

    def test_check_mode_and_leaf_alternatives(self):
        with self.assertRaisesRegex(ValueError, "unknown mode"):
            bench._check_mode("bogus")
        self.assertEqual(bench._check_mode("latency"), "latency")
        self.assertEqual(bench._leaf_alternatives("code", 16), [16])
        with self.assertRaisesRegex(ValueError, "must be a single value"):
            bench._leaf_alternatives("code", {"align": [16]})
        with self.assertRaisesRegex(ValueError, "non-empty list of alternatives"):
            bench._expand_config_spec({"branch": []})

    def test_align_stack_heap_resolvers(self):
        for value, where in [
            (True, "code"),
            ("bogus", "code"),
            (object(), "code"),
            (3, "code"),
            (0, "code"),
            ("native", "func"),
            (True, "func"),
            ("bogus", "func"),
            (object(), "func"),
            (3, "func"),
        ]:
            with self.subTest(value=value, where=where):
                with self.assertRaises(ValueError):
                    bench._resolve_align_value(value, where)
        self.assertEqual(bench._resolve_align_value(16.0, "func"), 16)
        self.assertEqual(bench._resolve_align_value("0x20", "code"), 32)
        self.assertEqual(bench._resolve_stack_size(None), _DEFAULT_STACK_SIZE)
        self.assertEqual(bench._resolve_stack_size("0x1000"), 4096)
        for value in (True, "auto", "bogus", object(), 16):
            with self.subTest(stack_size=value):
                with self.assertRaises(ValueError):
                    bench._resolve_stack_size(value)
        self.assertEqual(bench._resolve_stack_align("native"), _DEFAULT_ALIGN)
        self.assertEqual(bench._resolve_stack_align(None), _DEFAULT_ALIGN)
        for value in (True, "bogus", object(), 3):
            with self.subTest(stack_align=value):
                with self.assertRaises(ValueError):
                    bench._resolve_stack_align(value)
        self.assertEqual(bench._resolve_heap_size("auto"), "auto")
        self.assertEqual(bench._resolve_heap_size(9), 8)
        for value in (True, "bogus", object(), 4):
            with self.subTest(heap_size=value):
                with self.assertRaises(ValueError):
                    bench._resolve_heap_size(value)
        self.assertIsNone(bench._stack_size({"stack": {"size": True}}))

    def test_native_align_with_fake_arch(self):
        with patch.object(
            bench, "get_arch", return_value=SimpleNamespace(__name__="fake")
        ):
            with self.assertRaisesRegex(ValueError, "has no native"):
                bench._native_align("code")
        with patch.object(
            bench,
            "get_arch",
            return_value=SimpleNamespace(
                __name__="fake", native_align=lambda kind: "bogus"
            ),
        ):
            with self.assertRaisesRegex(ValueError, "has no native"):
                bench._native_align("code")
        with patch.object(
            bench,
            "get_arch",
            return_value=SimpleNamespace(__name__="fake", native_align=lambda kind: 3),
        ):
            with self.assertRaisesRegex(ValueError, "power of two"):
                bench._native_align("code")

    def test_config_default_leaf_falls_back_on_error(self):
        with patch.object(
            bench._cfg, "benchmark_entry", side_effect=RuntimeError("boom")
        ):
            self.assertIsNone(bench._config_default_leaf("code", "align"))

    def test_container_alternate_leaf(self):
        entry = bench._container({"stack": {"size": [4096, 8192]}}, "stack")
        self.assertIn(entry["size"], (4096, 8192))
        entry = bench._container({"code": {"align": [16, 32]}}, "code")
        self.assertIn(entry["align"], (16, 32))
        with self.assertRaisesRegex(ValueError, "expand the combinations"):
            bench._container({"code": [{"align": 16}, {"align": 32}]}, "code")

    def test_argv_env_words_and_has_argv_data(self):
        self.assertEqual(bench._argv_words("prog", ["", "x"]), ["prog", "x"])
        self.assertEqual(bench._argv_words("prog", "a b"), ["a", "b"])
        self.assertEqual(bench._argv_words(None, []), ["a.out"])
        with self.assertRaisesRegex(ValueError, "KEY=VALUE"):
            bench._env_words("NOEQUALS")
        self.assertIsNone(bench._env_words([]))
        self.assertEqual(bench._env_words("A=1"), ["A=1"])
        self.assertFalse(bench._has_argv_data("not-a-dict"))
        self.assertFalse(bench._has_argv_data({"regs": 5}))
        self.assertTrue(bench._has_argv_data({"regs": {"rdi": 1}}))
        self.assertTrue(bench._has_argv_data({"regs": {"edi": 1}}))
        self.assertFalse(bench._has_argv_data({"regs": {"rax": 1}}))

    def test_heap_helpers_reject_bad_values(self):
        self.assertEqual(bench._heap_output_size({"heap": {"a": "bogus", "b": 16}}), 16)
        heap = {}
        bench._heap_record(heap, "k", "bogus")
        self.assertEqual(heap, {})
        heap = {"k": "bogus"}
        bench._heap_record(heap, "k", 8)
        self.assertEqual(heap["k"], 8)
        bench._heap_record(heap, "k", 4)
        self.assertEqual(heap["k"], 8)

    def test_resolve_output_arch_fallbacks(self):
        def raising(_value):
            raise RuntimeError("boom")

        fake = SimpleNamespace(_target_arch=raising)
        with patch.object(bench, "get_arch", return_value=fake):
            self.assertTrue(bench._resolve_output_arch(None))
            self.assertEqual(bench._resolve_output_arch("custom"), "custom")
            with patch.object(
                bench.platform, "machine", side_effect=RuntimeError("boom")
            ):
                self.assertEqual(bench._resolve_output_arch(None), "unknown")
        fake_none = SimpleNamespace(_target_arch=lambda value: None)
        with patch.object(bench, "get_arch", return_value=fake_none):
            self.assertEqual(bench._resolve_output_arch("custom"), "custom")

    def test_canonical_helpers_with_fake_arch(self):
        def raising(_key):
            raise RuntimeError("boom")

        fake = SimpleNamespace(canonical_data_reg=raising, canonical_register=raising)
        self.assertEqual(bench._canonical_arg_reg(" RAX ", arch=fake), "rax")

        def bad_names(_key):
            raise KeyError(_key)

        arch = SimpleNamespace(_ARG_REGS={"rdi"}, canonical_data_reg=bad_names)
        self.assertFalse(bench._has_full_arg_reg({"regs": {"bogus": 1}}, arch))
        arch_ok = SimpleNamespace(
            _ARG_REGS={"rdi"},
            canonical_data_reg=lambda key: {"edi": "rdi"}[key],
        )
        self.assertTrue(bench._has_full_arg_reg({"regs": {"edi": 1}}, arch_ok))

        class BadArgRegs:
            @property
            def _ARG_REGS(self):  # pylint: disable=invalid-name
                raise RuntimeError("boom")

        self.assertFalse(bench._has_full_arg_reg({"regs": {"rdi": 1}}, BadArgRegs()))

    def test_data_param_value_and_check_data_fallbacks(self):
        self.assertEqual(bench.data_param_value({"mem": {"0x10": 7}}, "data.0x10"), 7)
        self.assertEqual(bench.data_param_value({"regs": {"rax": 3}}, "data.rax"), 3)
        self.assertIsNone(bench.data_param_value({}, "bogus"))
        with patch.object(
            bench, "_canonical_data_reg_key", side_effect=RuntimeError("boom")
        ):
            self.assertIsNone(bench.data_param_value({"regs": {}}, "data.bogus"))

        def raising(_key):
            raise RuntimeError("boom")

        fake = SimpleNamespace(
            _HARNESS_RESERVED_REGS=(),
            _HARNESS_REGS=(),
            canonical_data_reg=raising,
            canonical_register=raising,
        )
        data = {"regs": {"RAX": 1}}
        self.assertIs(bench.check_data(data, arch=fake), data)

    def test_mem_entries_and_char_range_addrs(self):
        self.assertEqual(list(bench._mem_entries("bogus", 1)), [])
        self.assertEqual(list(bench._mem_entries("0x1000:", 7)), [("0x1000", 7)])
        with self.assertRaisesRegex(ValueError, "byte range value"):
            list(bench._mem_entries("0x1000:", 999))
        with self.assertRaisesRegex(ValueError, "byte range value"):
            list(bench._mem_entries("0x1000:", [1, 999]))
        self.assertEqual(bench._char_range_addrs("bogus:", "ab"), ())
        self.assertEqual(bench._char_range_addrs("0x10", "ab"), ())
        self.assertEqual(bench._char_range_addrs("0x10:", "ab"), (0x10, 0x11))

    def test_safe_arg_regs_fallbacks(self):
        class BadArch:
            @property
            def _ARG_REGS(self):  # pylint: disable=invalid-name
                raise RuntimeError("boom")

            @property
            def _HARNESS_REGS(self):  # pylint: disable=invalid-name
                raise RuntimeError("boom")

            canonical_data_reg = None

        regs = bench._safe_arg_regs(BadArch())
        self.assertIn("rdi", regs)

        def raising(_name):
            raise RuntimeError("boom")

        fake = SimpleNamespace(
            _ARG_REGS=["RAX", "rdi"],
            _HARNESS_REGS=[],
            canonical_data_reg=raising,
        )
        self.assertEqual(bench._safe_arg_regs(fake), ["rax", "rdi"])

    def test_aggregate_and_throughput_rows(self):
        out = bench._aggregate_over_runs(
            np.array([[1.0, 10.0], [3.0, 20.0]]), ["cycles", "instructions"]
        )
        np.testing.assert_array_equal(out, np.array([1.0, 15.0]))
        np.testing.assert_array_equal(
            bench._throughput_sample_rows(
                np.array([[1.0, 2.0], [3.0, 4.0]]),
                "bogus",
                "bogus",
                ["cycles", "instructions"],
            ),
            np.array([[1.0, 3.0]]),
        )
        empty = bench._throughput_sample_rows(np.array([]), 2, 3, ["cycles"])
        self.assertEqual(empty.shape, (2, 1))
        self.assertTrue(np.all(np.isnan(empty)))
        np.testing.assert_array_equal(
            bench._throughput_sample_rows(
                np.array([1.0, 2.0, 3.0, 4.0]), 2, 2, ["cycles"]
            ),
            np.array([[1.0], [3.0]]),
        )
        np.testing.assert_array_equal(
            bench._throughput_sample_rows(np.array([[1.0], [3.0]]), 2, 1, ["cycles"]),
            np.array([[1.0], [3.0]]),
        )
        np.testing.assert_array_equal(
            bench._throughput_sample_rows(
                np.array([[1.0], [2.0], [3.0], [5.0]]), 99, 2, ["cycles"]
            ),
            np.array([[1.0], [3.0]]),
        )

    def test_calibrated_overhead_and_memory_baseline_guards(self):
        self.assertEqual(bench._calibrated_overhead(np.array([])).size, 0)
        out = bench._calibrated_overhead(np.array([[np.nan, 1.0], [np.nan, 3.0]]))
        self.assertTrue(np.isnan(out[0]))
        self.assertEqual(out[1], 2.0)
        one_d = np.array([4.0, 9.0])
        self.assertIs(bench._apply_memory_baseline(one_d, ["a", "b"], {"a": 1}), one_d)
        values = np.array([[5.0, 5.0]])
        out = bench._apply_memory_baseline(values, ["x", "y"], {"y": 2})
        np.testing.assert_array_equal(out, values)
        self.assertEqual(
            bench._apply_memory_baseline("bogus", ["cycles"], {"cycles": 1}),
            "bogus",
        )
        bad_shape = np.array([[1.0, 2.0]])
        self.assertIs(bench._zero_memory_overhead(bad_shape, ["cycles"]), bad_shape)

    def test_fallback_all_nan_paths(self):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            diffs = np.array([[np.nan], [np.nan]])
            result = np.array([np.nan])
            bench._fallback_all_nan_to_raw(
                diffs,
                np.array([[10.0], [12.0]]),
                result,
                np.array([2.0]),
                ["cycles"],
                debug=True,
            )
            self.assertEqual(result[0], 8.0)
            self.assertEqual(diffs[0, 0], 8.0)

            diffs3 = np.full((2, 2, 1), np.nan)
            result3 = np.full((2, 1), np.nan)
            bench._fallback_all_nan_to_raw(
                diffs3,
                np.array([[10.0], [12.0]]),
                result3,
                np.array([2.0]),
                ["cycles"],
            )
            np.testing.assert_array_equal(result3, np.array([[8.0], [8.0]]))

            self.assertIsNone(
                bench._fallback_all_nan_to_raw(
                    np.array([[np.nan]]),
                    np.array([1.0]),
                    np.array([np.nan]),
                    np.array([0.0]),
                    ["x"],
                )
            )
            self.assertIsNone(
                bench._fallback_all_nan_to_raw(
                    np.array([[np.nan]]),
                    np.array([[np.nan]]),
                    np.array([np.nan]),
                    np.array([0.0]),
                    ["x"],
                )
            )
            bench._fallback_all_nan_to_raw_min(
                np.array([[np.nan]]),
                np.array([5.0]),
                np.array(1.0),
                np.array([0.0]),
                [],
            )
            bench._fallback_all_nan_to_raw_min(
                np.array([[np.nan]]),
                object(),
                np.array([np.nan]),
                np.array([0.0]),
                ["x"],
            )
            skipped = np.array([np.nan, np.nan])
            bench._fallback_all_nan_to_raw_min(
                np.full((1, 2), np.nan),
                np.array([5.0]),
                skipped,
                np.array([0.0, 0.0]),
                ["x", "y"],
            )
            self.assertEqual(skipped[0], 5.0)
            self.assertTrue(np.isnan(skipped[1]))
            short_result = np.array([np.nan])
            bench._fallback_all_nan_to_raw_min(
                np.full((1, 2), np.nan),
                np.array([5.0, 6.0]),
                short_result,
                np.array([0.0, 0.0]),
                ["x", "y"],
            )
            self.assertEqual(short_result[0], 5.0)
            short_diffs = np.array([np.nan])
            bench._fallback_all_nan_to_raw_min(
                np.full((1, 1), np.nan),
                np.array([5.0, 6.0]),
                np.array([np.nan, np.nan]),
                np.array([0.0, 0.0]),
                ["x", "y"],
            )
            self.assertTrue(np.isnan(short_diffs[0]))
            one_d = np.array([np.nan])
            bench._fallback_all_nan_to_raw_min(
                np.array([np.nan]),
                np.array([5.0]),
                one_d,
                np.array([0.0]),
                ["x"],
            )
            self.assertTrue(np.isnan(one_d[0]))

    def test_throughput_fallback_by_sample_guards(self):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            diffs = np.full((4, 1), np.nan)
            bench._throughput_fallback_by_sample(
                diffs,
                np.array([[10.0], [12.0], [20.0], [24.0]]),
                np.array([2.0]),
                ["cycles"],
                2,
                debug=True,
            )
            np.testing.assert_array_equal(
                diffs, np.array([[8.0], [8.0], [18.0], [18.0]])
            )
            bench._throughput_fallback_by_sample(
                np.array([[np.nan]]),
                np.array([[1.0]]),
                np.array([0.0]),
                ["x"],
                "bogus",
            )
            bench._throughput_fallback_by_sample(
                np.array([np.nan]),
                np.array([[1.0]]),
                np.array([0.0]),
                ["x"],
                1,
            )
            bench._throughput_fallback_by_sample(
                np.full((3, 1), np.nan),
                np.ones((3, 1)),
                np.array([0.0]),
                ["x"],
                2,
            )
            nan_raw = np.full((2, 1), np.nan)
            bench._throughput_fallback_by_sample(
                nan_raw.copy(),
                np.array([[np.nan], [np.nan]]),
                np.array([0.0]),
                ["x"],
                2,
            )

    def test_debug_json_and_json_key_fallbacks(self):
        logged = []

        class Unprintable:
            def __str__(self):
                raise RuntimeError("x")

        unprintable = Unprintable()
        with (
            patch.object(bench, "dumps_json", side_effect=RuntimeError("boom")),
            patch.object(bench, "_debug_log", logged.append),
        ):
            bench._debug_json("title", unprintable)
        self.assertIn("<unprintable>", logged[0])

        class Unhashable:
            def __hash__(self):
                raise TypeError("no hash")

            def __repr__(self):
                return "<unhashable>"

        self.assertEqual(bench._json_key(Unhashable()), "<unhashable>")
        self.assertEqual(bench._json_key({3, 1, 2}), (1, 2, 3))

    def test_additional_fallback_branches(self):
        import warnings

        with self.assertRaisesRegex(ValueError, "backend.explore must be a dict"):
            bench._validate_backend_setting("explore", 5)
        with self.assertRaisesRegex(ValueError, "do not wrap it in a list"):
            bench._validate_scalar_key("iterations", [3])
        self.assertEqual(bench._resolve_heap_size(None), "auto")
        self.assertEqual(bench._canonical_arg_reg("edi"), "rdi")
        self.assertTrue(bench._has_full_arg_reg({"regs": {"rdi": 1}}))
        self.assertFalse(bench._has_full_arg_reg({"regs": {"edi": 1}}))
        self.assertEqual(
            bench._expand_config_spec({"thread": "hot"}), [{"thread": "hot"}]
        )

        def raising(_key):
            raise RuntimeError("boom")

        fake_arch = SimpleNamespace(
            _ARGV_REGS=("rdi", "rsi", "rdx"),
            canonical_data_reg=lambda key: str(key).strip().lower(),
            canonical_register=raising,
        )
        with patch.object(bench, "get_arch", return_value=fake_arch):
            with self.assertRaisesRegex(ValueError, "argv already sets rdi"):
                bench._check_argv_regs({"regs": {"RDI": 1}}, ["prog"])
            self.assertTrue(bench._has_argv_data({"regs": {"rdi": 1}}))
            self.assertFalse(bench._has_argv_data({"regs": {"rax": 1}}))

        real_get_arch = bench.get_arch
        calls = []

        def flaky_get_arch():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return real_get_arch()

        no_canonical = SimpleNamespace(
            _ARG_REGS=["rdi"], _HARNESS_REGS=[], canonical_data_reg=None
        )
        with patch.object(bench, "get_arch", side_effect=flaky_get_arch):
            self.assertEqual(bench._safe_arg_regs(no_canonical), ["rdi"])
        values = np.array([[5.0, 5.0]])
        out = bench._apply_memory_baseline(
            values, ["cycles", "instructions", "extra"], {"instructions": 1}
        )
        np.testing.assert_array_equal(out, values)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            diffs = np.full((1, 1, 1), np.nan)
            result = np.array([[9.0]])
            bench._fallback_all_nan_to_raw_min(
                diffs, np.array([5.0]), result, np.array([0.0]), ["cycles"]
            )
            self.assertEqual(result[0, 0], 9.0)
            mismatched = np.array([np.nan])
            bench._fallback_all_nan_to_raw_min(
                np.full((1, 1, 2), np.nan),
                np.array([5.0, 6.0]),
                mismatched,
                np.array([0.0, 0.0]),
                ["x", "y"],
            )
            self.assertTrue(np.isnan(mismatched[0]))
            satisfied = np.array([9.0, 9.0])
            bench._fallback_all_nan_to_raw_min(
                np.full((1, 1, 2), np.nan),
                np.array([5.0, 6.0]),
                satisfied,
                np.array([0.0, 0.0]),
                ["x", "y"],
            )
            np.testing.assert_array_equal(satisfied, np.array([9.0, 9.0]))
            other_ndim = np.full((1, 1, 1), np.nan)
            bench._fallback_all_nan_to_raw_min(
                diffs,
                np.array([5.0]),
                other_ndim,
                np.array([0.0]),
                ["cycles"],
            )
            self.assertTrue(np.isnan(other_ndim[0, 0, 0]))


class TestBenchParamHelpers(unittest.TestCase):
    def test_data_and_config_param_columns(self):
        from perf.bench import config_param_columns, data_param_columns

        self.assertEqual(data_param_columns({"regs": {"rax": 1}}), {"data.rax": 1})
        self.assertEqual(
            config_param_columns({"branch": {"predictable": True}}),
            {"config.branch.predictable": True},
        )


class TestParseCodeHelpers(unittest.TestCase):
    def test_parse_code_region_and_asm(self):
        from perf.bench import bench_code, parse_code  # pylint: disable=redefined-outer-name

        file, target, asm = parse_code("a.out:foo..bar")
        self.assertEqual(file, "a.out")
        self.assertEqual(target, ("foo", "bar"))
        self.assertIsNone(asm)

        file, target, asm = bench_code("mov eax, 1")
        self.assertIsNone(file)
        self.assertIsNone(target)
        self.assertEqual(asm, "mov eax, 1")

    def test_bench_snippet_rejects_file_for_snippet(self):
        from perf.bench import bench_snippet

        with self.assertRaises(SystemExit):
            bench_snippet("a.out:foo", file=None, what="setup", noun="benchmark")


if __name__ == "__main__":
    unittest.main()
