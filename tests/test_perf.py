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

# pylint: disable=no-member,reimported,protected-access,too-few-public-methods,unused-argument

import contextlib
import ctypes
import importlib.machinery
import importlib.metadata
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

import perf
from perf.bench import _as_records, _entry_data, _record_envelope, benchmark

_pbench = importlib.import_module("perf.bench")
_pcfg = importlib.import_module("perf.bench")
_FAST = {
    "backend": {"iterations": 128, "samples": 2},
    "branch": "unpredictable",
    "dcache": "hot",
    "icache": "hot",
    "dtlb": "hot",
    "itlb": "hot",
    "code": {"align": 16},
}


def _cmd(name):
    path = Path(__file__).resolve().parent.parent / "bin" / f"perf-{name}"
    loader = importlib.machinery.SourceFileLoader(f"perfcli_{name}", str(path))
    spec = importlib.util.spec_from_loader(f"perfcli_{name}", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


_ALIASES = {
    "analyze": "a",
    "benchmark": "bm",
    "compare": "c2",
    "system": "s",
    "plot": "p",
    "profile": "t",
    "view": "v",
}


class TestLazyImports(unittest.TestCase):
    def test_version_matches_distribution_metadata(self):
        self.assertEqual(perf.__version__, importlib.metadata.version("perf-labs"))
        self.assertIn("__version__", perf.__all__)

    def test_version_falls_back_when_distribution_is_not_installed(self):
        code = (
            "import importlib.metadata as metadata\n"
            "def missing(name):\n"
            "    raise metadata.PackageNotFoundError(name)\n"
            "metadata.version = missing\n"
            "import perf\n"
            "assert perf.__version__ == '0.0.0', perf.__version__\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=False
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_import_perf_does_not_load_angr_or_matplotlib(self):
        code = (
            "import sys, perf; "
            "heavy = [m for m in ('angr', 'matplotlib') if m in sys.modules]; "
            "assert not heavy, heavy"
        )
        done = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=False
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_plot_attribute_is_lazy(self):
        original = perf.plot
        try:
            del perf.plot
            self.assertIsInstance(perf.plot, type(original))
        finally:
            perf.plot = original


class _Cli:
    pass


cli = _Cli()
for _name, _alias in _ALIASES.items():
    setattr(cli, _alias, _cmd(_name))
    setattr(cli, _name, getattr(cli, _alias))
setattr(cli, "perf", perf)
tune_mod = importlib.import_module("perf.tune")


def _df():
    return pd.DataFrame(
        {
            "file": ["a", "a", "b", "b"],
            "name": ["f", "f", "g", "g"],
            "mode": ["latency"] * 4,
            "time": ["t0"] * 4,
            "samples": [0, 1, 0, 1],
            "duration_time": [10.0, 20.0, 30.0, 40.0],
            "cycles": [100.0, 200.0, 300.0, 400.0],
            "instructions": [50.0, 100.0, 150.0, 200.0],
        }
    )


def _view_df():
    df = _df().copy()
    df["operations"] = [1, 2, 1, 2]
    df["data.rdi"] = [15, 15, 16, 16]
    return df


def _env_df():
    df = pd.DataFrame(
        {
            "file": ["bin@abc"] * 2,
            "name": ["fizz"] * 2,
            "mode": ["latency"] * 2,
            "samples": [1, 2],
            "duration_time": [2.0, 3.0],
        }
    )
    df.attrs["config"] = {"backend": {"samples": 100}}
    df.attrs["data"] = {"reg": {"rdi": 5}, "mem": {}}
    df.attrs["info"] = {
        "cpu": {"arch": "x86_64"},
        "binary": {"path": "bin", "sha": "abc"},
    }
    return df


def _table_df():
    return pd.DataFrame(
        {
            "file": ["", ""],
            "name": ["mov r11, rax", "mov r11, rax"],
            "mode": ["latency", "latency"],
            "operations": [1, 1],
            "samples": [0, 1],
            "duration_time": [1.5, 2250.0],
            "cycles": [10.0, 20.0],
            "config.branch": ["unpredictable", "as-is"],
        }
    )


class TestModuleConstants(unittest.TestCase):
    def test_default_groupby(self):
        from perf.cfg import groupby_default

        self.assertEqual(
            groupby_default("view"),
            [
                "file",
                "name",
                "mode",
                "config.branch",
                "config.code.align",
                "config.dcache",
                "config.icache",
                "config.dtlb",
                "config.itlb",
                "config.func.align",
                "config.func.order",
                "config.heap.size",
                "config.stack.align",
                "config.stack.size",
                "config.thread.affinity",
                "config.thread.numa",
                "config.thread.priority",
                "data.*",
            ],
        )

    def test_default_events(self):
        from perf.cfg import perfconfig_list

        self.assertEqual(
            perfconfig_list("view", "event"),
            [
                "time",
                "file",
                "name",
                "mode",
                "operations",
                "auto/operations",
            ],
        )

    def test_default_stats(self):
        from perf.cfg import perfconfig_list

        self.assertEqual(
            perfconfig_list("view", "stat"),
            ["min", "median", "p10", "p50", "p90", "p99", "max"],
        )

    def test_baseline_re_pattern(self):
        m = cli.v._BASELINE_RE.fullmatch("'group'.metric_name")
        self.assertIsNotNone(m)
        self.assertEqual(m.group("key"), "group")
        self.assertEqual(m.group("metric"), "metric_name")

    def test_baseline_re_double_quotes(self):
        m = cli.v._BASELINE_RE.fullmatch('"group".metric')
        self.assertIsNotNone(m)
        self.assertEqual(m.group("key"), "group")

    def test_baseline_re_requires_dot(self):
        m = cli.v._BASELINE_RE.fullmatch("no-dot-here")
        self.assertIsNone(m)


class TestFormatDuration(unittest.TestCase):
    def test_ns(self):
        self.assertTrue(cli.v.format_duration(15.0).endswith("ns"))

    def test_us(self):
        self.assertTrue(cli.v.format_duration(15e3).endswith("us"))

    def test_ms(self):
        self.assertTrue(cli.v.format_duration(15e6).endswith("ms"))

    def test_seconds(self):
        self.assertTrue(cli.v.format_duration(5e9).endswith("s"))

    def test_nan_value(self):
        result = cli.v.format_duration(float("nan"))
        self.assertEqual(result, "")

    def test_non_numeric_returns_str(self):
        self.assertEqual(cli.v.format_duration("abc"), "abc")

    def test_none_returns_str(self):
        self.assertEqual(cli.v.format_duration(None), "")


class TestFormatNumber(unittest.TestCase):
    def test_rounds_to_two(self):
        self.assertEqual(cli.v.format_number(1.234), "1.23")

    def test_nan(self):
        result = cli.v.format_number(float("nan"))
        self.assertEqual(result, "")

    def test_non_numeric(self):
        self.assertEqual(cli.v.format_number("n/a"), "n/a")

    def test_integer(self):
        self.assertEqual(cli.v.format_number(42), "42.00")

    def test_none(self):
        self.assertEqual(cli.v.format_number(None), "")


class TestSplitList(unittest.TestCase):
    def test_none_returns_empty(self):
        from perf.pmc import _split_list

        self.assertEqual(_split_list(None), [])

    def test_empty_string(self):
        from perf.pmc import _split_list

        self.assertEqual(_split_list(""), [])

    def test_comma_separated(self):
        from perf.pmc import _split_list

        self.assertEqual(
            _split_list("a,b,c"),
            ["a", "b", "c"],
        )

    def test_single_string(self):
        from perf.pmc import _split_list

        self.assertEqual(_split_list(["x"]), ["x"])

    def test_list_of_strings(self):
        from perf.pmc import _split_list

        self.assertEqual(
            _split_list(["a,b", "c"]),
            ["a", "b", "c"],
        )

    def test_none_elements_skipped(self):
        from perf.pmc import _split_list

        self.assertEqual(
            _split_list([None, "a"]),
            ["a"],
        )

    def test_empty_list(self):
        from perf.pmc import _split_list

        self.assertEqual(_split_list([]), [])


class TestGroups(unittest.TestCase):
    def _groups(self, value):
        from perf.pmc import _split_groups

        return _split_groups(value, ["duration_time"])

    def test_none_returns_default(self):
        self.assertEqual(self._groups(None), [["duration_time"]])

    def test_empty_string(self):
        self.assertEqual(self._groups(""), [["duration_time"]])

    def test_single_string(self):
        self.assertEqual(
            self._groups("cycles"),
            [["cycles"]],
        )

    def test_comma_in_string(self):
        self.assertEqual(
            self._groups("cycles,instructions"),
            [["cycles", "instructions"]],
        )

    def test_list_of_strings(self):
        self.assertEqual(
            self._groups(["a,b", "c"]),
            [["a", "b"], ["c"]],
        )

    def test_list_of_lists(self):
        self.assertEqual(
            self._groups([["a", "b"], ["c"]]),
            [["a", "b"], ["c"]],
        )


class TestSplitSpec(unittest.TestCase):
    def test_none_is_empty(self):
        self.assertEqual(cli.v.split_spec(None), [])

    def test_empty_string(self):
        self.assertEqual(cli.v.split_spec(""), [])

    def test_splits(self):
        self.assertEqual(cli.v.split_spec("a,b"), ["a", "b"])


class TestAsRecords(unittest.TestCase):
    def test_multiindex_reset(self):
        df = _df().set_index(["file", "name", "mode"])
        rec = _as_records(df)
        self.assertIn("file", rec.columns)

    def test_no_meta_index(self):
        df = pd.DataFrame({"cycles": [1, 2]})
        result = _as_records(df)
        self.assertEqual(list(result.columns), ["cycles"])


class TestMetricColumns(unittest.TestCase):
    def test_excludes_meta(self):
        df = _df()
        cols = cli.v.metric_columns(df)
        self.assertNotIn("file", cols)
        self.assertNotIn("name", cols)
        self.assertNotIn("mode", cols)
        self.assertNotIn("samples", cols)
        self.assertIn("cycles", cols)
        self.assertIn("duration_time", cols)

    def test_explicit_event_keeps_bookkeeping(self):
        df = _df()
        df["operations"] = [1] * 4
        _df2, out = cli.v.eval_events(df, ["operations"])
        self.assertIn("operations", out)

    def test_excludes_data_columns(self):
        df = _df()
        df["data.rdi"] = [1] * 4
        df["config.foo"] = [2] * 4
        cols = cli.v.metric_columns(df)
        self.assertNotIn("data.rdi", cols)
        self.assertNotIn("config.foo", cols)

    def test_derived_metrics_present(self):
        df = _df()
        df["operations"] = [1, 2, 3, 4]
        self.assertEqual(
            set(cli.v.derived_metrics(df)),
            {
                "duration_time/operations",
                "cycles/operations",
                "instructions/operations",
                "instructions/cycles",
            },
        )

    def test_derived_metrics_partial(self):
        df = _df()
        self.assertEqual(cli.v.derived_metrics(df), ["instructions/cycles"])
        df2 = _df().drop(columns=["cycles"])
        df2["operations"] = [1, 2, 3, 4]
        self.assertEqual(
            cli.v.derived_metrics(df2),
            ["duration_time/operations", "instructions/operations"],
        )

    def test_derived_metrics_ignores_non_numeric(self):
        df = pd.DataFrame({"duration_time": ["x", "y"], "operations": ["a", "b"]})
        self.assertEqual(cli.v.derived_metrics(df), [])


class TestJsonFlag(unittest.TestCase):
    def test_all_commands_accept_json(self):
        modules = (
            (cli.bm, "bm", []),
            (cli.a, "a", []),
            (cli.s, "s:info", ["info"]),
            (cli.s, "s:status", ["status"]),
            (cli.s, "s:tune", ["tune"]),
            (cli.c2, "c2", []),
            (cli.v, "v", []),
            (cli.p, "p", []),
            (cli.t, "t", []),
            (_cmd("optimize"), "o", []),
        )
        for mod, prog, prefix in modules:
            with self.subTest(prog=prog):
                parser = mod._build_parser()
                args = parser.parse_args([*prefix, "--json"])
                self.assertIs(args.json, True, prog)
                with patch("sys.stderr", new=io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args([*prefix, "--json=out.json"])

    def test_all_commands_accept_output(self):
        modules = (
            (cli.bm, "bm", []),
            (cli.a, "a", []),
            (cli.s, "s:info", ["info"]),
            (cli.s, "s:status", ["status"]),
            (cli.s, "s:tune", ["tune"]),
            (cli.c2, "c2", []),
            (cli.v, "v", []),
            (cli.p, "p", []),
            (cli.t, "t", []),
            (_cmd("optimize"), "o", []),
        )
        for mod, prog, prefix in modules:
            with self.subTest(prog=prog):
                parser = mod._build_parser()
                args = parser.parse_args([*prefix, "--output", "out.json"])
                self.assertEqual(args.output, "out.json", prog)
                args = parser.parse_args([*prefix, "--output", "-"])
                self.assertEqual(args.output, "-", prog)

    def test_benchmark_json_skips_the_table(self):
        args = SimpleNamespace(json=True)
        with patch("sys.stdout", new=io.StringIO()) as out:
            cli.bm._print_result(args, _env_df(), None)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["file"], "bin@abc")
        self.assertNotIn("duration_time", out.getvalue().splitlines()[0])

    def test_system_info_without_cpu_flag(self):
        parser = cli.s._build_parser()
        args = parser.parse_args(["info", "--json"])
        self.assertEqual(args.command, "info")
        self.assertFalse(hasattr(args, "cpu"))
        self.assertTrue(args.json)


class TestDurationColumns(unittest.TestCase):
    def test_duration_modifiers_are_recognized(self):
        self.assertTrue(cli.bm.is_duration_col("duration_time"))
        self.assertTrue(cli.bm.is_duration_col("duration_time:u"))
        self.assertTrue(cli.bm.is_duration_col("duration_time/operations"))
        self.assertFalse(cli.bm.is_duration_col("cycles:u"))

    def test_per_operation_column_keeps_the_event_modifier(self):
        df = pd.DataFrame({"operations": [2, 4], "duration_time:u": [10.0, 20.0]})
        out = cli.bm._ensure_perop(df)
        self.assertEqual(out["duration_time:u/operations"].tolist(), [5.0, 5.0])


class TestBenchFailureText(unittest.TestCase):
    def _args(self):
        return SimpleNamespace(file="a.out", interactive=False, json=False)

    def test_a_failure_becomes_the_exit_text(self):
        def boom():
            raise ValueError("first line\nsecond line")

        with self.assertRaises(SystemExit) as ex:
            cli.bm._measure(self._args(), boom, None)
        self.assertEqual(str(ex.exception), "first line")

    def test_the_exit_text_does_not_claim_a_list_was_printed(self):
        def boom():
            raise ValueError("'f' faulted when called on its own")

        with self.assertRaises(SystemExit) as ex:
            cli.bm._measure(self._args(), boom, None)
        self.assertNotIn("available symbols", str(ex.exception))


class TestEnvelope(unittest.TestCase):
    def test_structure_keys(self):
        env = _record_envelope(_env_df())
        self.assertEqual(
            list(env),
            [
                "file",
                "name",
                "id",
                "time",
                "info",
                "output",
            ],
        )

    def test_file(self):
        env = _record_envelope(_env_df())
        self.assertEqual(env["file"], "bin@abc")

    def test_name_includes_id(self):
        from perf.bench import _id_hash

        df = _env_df()
        env = _record_envelope(df)
        binary = df.attrs["info"]["binary"]
        self.assertEqual(
            env["id"], _id_hash(df.attrs["data"], df.attrs["config"], binary)
        )
        self.assertEqual(env["name"], f"fizz-{env['id']}")

    def test_id_covers_binary(self):
        from perf.bench import _id_hash

        df = _env_df()
        env = _record_envelope(df)
        other = dict(df.attrs["info"]["binary"])
        other["sha"] = "different"
        self.assertNotEqual(
            env["id"], _id_hash(df.attrs["data"], df.attrs["config"], other)
        )

    def test_mode_is_per_output_entry(self):
        env = _record_envelope(_env_df())
        self.assertEqual([r["mode"] for r in env["output"]], ["latency", "latency"])

    def test_config_and_data_are_per_output_entry(self):
        env = _record_envelope(_env_df())
        self.assertNotIn("config", env)
        self.assertNotIn("data", env)
        df = _env_df()
        df["config.dcache"] = ["hot", "cold"]
        df["data.rdi"] = [5, 7]
        rows = _record_envelope(df)["output"]
        self.assertEqual([r["config"]["dcache"] for r in rows], ["hot", "cold"])
        self.assertEqual([r["data"]["rdi"] for r in rows], [5, 7])

    def test_info_has_cpu(self):
        env = _record_envelope(_env_df())
        self.assertIn("cpu", env["info"])

    def test_output_records(self):
        env = _record_envelope(_env_df())
        self.assertEqual(len(env["output"]), 2)
        self.assertIn("duration_time", env["output"][0])

    def test_time_format(self):
        env = _record_envelope(_env_df())
        self.assertTrue(re.match(r"\d{4}-\d{2}-\d{2}", env["time"]))

    def test_no_id(self):
        df = _df()
        env = _record_envelope(df)
        self.assertEqual(env["name"], "f")

    def test_missing_file_label_not_baked_as_nan(self):
        import numpy as np

        df = pd.DataFrame(
            {
                "file": [np.nan, np.nan],
                "name": ["imul eax, 0", "imul eax, 0"],
                "mode": ["latency", "latency"],
                "samples": [0, 1],
                "cycles": [10.0, 20.0],
            }
        )
        df.attrs["config"] = {"backend": {"samples": 2}}
        df.attrs["data"] = {"reg": {}, "mem": {}}
        df.attrs["info"] = {"cpu": {"arch": "x86_64"}}
        env = _record_envelope(df)
        self.assertEqual(env["file"], "")
        self.assertTrue(env["name"].startswith("imul eax, 0-"))
        self.assertNotIn("nan", env["file"])
        self.assertNotIn("nan", env["name"])

    def test_missing_name_stays_empty(self):
        import numpy as np

        df = pd.DataFrame(
            {
                "file": [np.nan, np.nan],
                "name": [np.nan, np.nan],
                "mode": ["latency", "latency"],
                "samples": [0, 1],
                "cycles": [10.0, 20.0],
            }
        )
        df.attrs["config"] = {"backend": {"samples": 2}}
        df.attrs["data"] = {"reg": {}, "mem": {}}
        df.attrs["info"] = {"cpu": {"arch": "x86_64"}}
        env = _record_envelope(df)
        self.assertEqual(env["file"], "")
        self.assertEqual(env["name"], "")

    def test_text_or_empty(self):
        import numpy as np

        from perf.pmc import _text

        self.assertEqual(_text(np.nan), "")
        self.assertEqual(_text(None), "")
        self.assertEqual(_text("nan"), "")
        self.assertEqual(_text("None"), "")
        self.assertEqual(_text(""), "")
        self.assertEqual(_text("a.out@abc"), "a.out@abc")

    def test_wildcard_keeps_names(self):
        df = pd.DataFrame(
            {
                "file": ["x", "y"],
                "name": ["a", "b"],
                "mode": ["lat", "lat"],
                "samples": [0, 0],
                "duration_time": [1.0, 2.0],
            }
        )
        env = _record_envelope(df)
        self.assertIn("name", env["output"][0])


class TestModeArg(unittest.TestCase):
    @staticmethod
    def _parser():
        import argparse

        from perf.cfg import perfconfig_list

        p = argparse.ArgumentParser(prog="perf")
        p.add_argument(
            "-m",
            "--mode",
            action=cli.bm._ModeAction,
            default=perfconfig_list("benchmark", "mode"),
        )
        return p

    def _parse(self, *extra):
        return self._parser().parse_args(list(extra))

    def test_default_both(self):
        from perf.cfg import perfconfig_list

        args = SimpleNamespace(mode=perfconfig_list("benchmark", "mode"))
        self.assertEqual(cli.bm._require_mode_arg(args), ["latency", "throughput"])
        self.assertEqual(
            cli.bm._require_mode_arg(self._parse()), ["latency", "throughput"]
        )

    def test_single_flag(self):
        for argv in (["-m", "latency"], ["--mode", "latency"], ["--mode=latency"]):
            with self.subTest(argv=argv):
                self.assertEqual(
                    cli.bm._require_mode_arg(self._parse(*argv)), ["latency"]
                )

    def test_comma_separated(self):
        args = self._parse("--mode", "latency,throughput")
        self.assertEqual(cli.bm._require_mode_arg(args), ["latency", "throughput"])

    def test_repeated_flag(self):
        args = self._parse("-m", "latency", "-m", "throughput")
        self.assertEqual(cli.bm._require_mode_arg(args), ["latency", "throughput"])

    def test_repeated_dedupes(self):
        args = self._parse("-m", "latency,throughput", "-m", "latency")
        self.assertEqual(cli.bm._require_mode_arg(args), ["latency", "throughput"])

    def test_space_separated_not_split(self):
        args = self._parse("-m", "latency throughput")
        with self.assertRaises(SystemExit):
            cli.bm._require_mode_arg(args)

    def test_present(self):
        args = SimpleNamespace(mode="latency")
        self.assertEqual(cli.bm._require_mode_arg(args), ["latency"])

    def test_string_list_value(self):
        args = SimpleNamespace(mode=["latency,throughput"])
        self.assertEqual(cli.bm._require_mode_arg(args), ["latency", "throughput"])

    def test_missing_raises(self):
        for bad in (None, ""):
            with self.subTest(mode=bad), self.assertRaises(SystemExit):
                cli.bm._require_mode_arg(SimpleNamespace(mode=bad))

    def test_unknown_raises(self):
        for bad in ("bogus", ["latency", "bogus"]):
            with self.subTest(mode=bad), self.assertRaises(SystemExit):
                cli.bm._require_mode_arg(SimpleNamespace(mode=bad))


class TestBenchTargetArg(unittest.TestCase):
    def test_target_text(self):
        self.assertEqual(cli.bm.target_text(("a", "b")), "a..b")
        self.assertEqual(cli.bm.target_text("foo"), "foo")
        self.assertEqual(cli.bm.target_text(None), "")

    def test_code_file_and_target(self):
        args = SimpleNamespace(code="a.out:foo", list=False, setup=None, teardown=None)
        cli.bm._resolve_targets(args)
        self.assertEqual((args.file, args.target, args.asm), ("a.out", "foo", None))

    def test_code_region_pair(self):
        args = SimpleNamespace(
            code="a.out:begin..end", list=False, setup=None, teardown=None
        )
        cli.bm._resolve_targets(args)
        self.assertEqual(args.target, ("begin", "end"))

    def test_asm_target_moves_to_asm(self):
        args = SimpleNamespace(
            code="mov eax, 42", list=False, setup=None, teardown=None
        )
        cli.bm._resolve_targets(args)
        self.assertEqual(args.asm, "mov eax, 42")
        self.assertIsNone(args.file)
        self.assertIsNone(args.target)

    def test_file_without_colon_is_asm(self):
        with patch("os.path.exists", return_value=False):
            args = SimpleNamespace(code="a.out", list=False, setup=None, teardown=None)
            cli.bm._resolve_targets(args)
        self.assertEqual(args.asm, "a.out")
        self.assertIsNone(args.file)

    def test_list_takes_the_positional_as_file(self):
        args = SimpleNamespace(code="a.out:", list=True, setup=None, teardown=None)
        cli.bm._resolve_targets(args)
        self.assertEqual(args.file, "a.out")
        self.assertIsNone(args.target)
        self.assertIsNone(args.asm)

    def test_setup_and_teardown_are_code(self):
        args = SimpleNamespace(
            code="a.out:foo",
            list=False,
            setup="a.out:init",
            teardown="mov ebx, 1",
        )
        cli.bm._resolve_targets(args)
        self.assertEqual(args.setup, ["init"])
        self.assertEqual(args.teardown, ["mov ebx, 1"])

    def test_setup_of_another_file_raises(self):
        with self.assertRaises(SystemExit):
            cli.bm._resolve_targets(
                SimpleNamespace(
                    code="a.out:foo", list=False, setup="b.out:init", teardown=None
                )
            )

    def test_setup_file_without_binary_raises(self):
        with self.assertRaises(SystemExit):
            cli.bm._resolve_targets(
                SimpleNamespace(
                    code="mov eax, 42", list=False, setup="a.out:init", teardown=None
                )
            )


class TestStatFunc(unittest.TestCase):
    def test_median_passthrough(self):
        name, func = cli.v._stat_func("median")
        self.assertEqual(name, "median")
        self.assertEqual(func, "median")

    def test_min_passthrough(self):
        name, _func = cli.v._stat_func("min")
        self.assertEqual(name, "min")

    def test_p50(self):
        name, func = cli.v._stat_func("p50")
        self.assertEqual(name, "p50")
        self.assertTrue(callable(func))
        s = pd.Series([1, 2, 3, 4, 5])
        self.assertEqual(func(s), 3.0)

    def test_p99(self):
        name, func = cli.v._stat_func("p99")
        self.assertEqual(name, "p99")
        s = pd.Series(list(range(100)))
        self.assertAlmostEqual(func(s), 98.01, places=1)

    def test_p0(self):
        name, func = cli.v._stat_func("p0")
        self.assertEqual(name, "p0")
        s = pd.Series([10, 20])
        self.assertEqual(func(s), 10.0)

    def test_p100(self):
        _name, func = cli.v._stat_func("p100")
        s = pd.Series([10, 20])
        self.assertEqual(func(s), 20.0)

    def test_uppercase_p(self):
        name, func = cli.v._stat_func("P50")
        self.assertEqual(name, "p50")
        s = pd.Series([1, 2, 3])
        self.assertEqual(func(s), 2.0)

    def test_decimal_percentile(self):
        name, func = cli.v._stat_func("p33.3")
        self.assertEqual(name, "p33.3")
        self.assertTrue(callable(func))

    def test_invalid_over_100(self):
        with self.assertRaises(SystemExit):
            cli.v._stat_func("p101")


class TestAggregate(unittest.TestCase):
    def test_groupby_and_stat(self):
        df = _df()
        out = cli.v._aggregate(
            df,
            ["file", "name", "mode"],
            ["cycles"],
            ["min", "max"],
        )
        self.assertIn("stat", out.columns)
        self.assertEqual(set(out["stat"]), {"min", "max"})

    def test_missing_event_raises(self):
        df = _df()
        with self.assertRaises(SystemExit):
            cli.v._aggregate(
                df,
                ["file"],
                ["nonexistent"],
                ["min"],
            )

    def test_no_groupby_raises(self):
        df = pd.DataFrame({"cycles": [1, 2]})
        with self.assertRaises(SystemExit):
            cli.v._aggregate(df, [], ["cycles"], ["min"])

    def test_percentile_stat(self):
        df = _df()
        out = cli.v._aggregate(df, ["file", "name", "mode"], ["cycles"], ["p50"])
        self.assertEqual(set(out["stat"]), {"p50"})


class TestFormatTable(unittest.TestCase):
    def test_duration_time_formatted(self):
        df = pd.DataFrame(
            {
                "duration_time": [3.0],
            }
        )
        result = cli.v.format_table(df)
        val = result["duration_time"].iloc[0]
        self.assertTrue(val.endswith("s") or val.endswith("ms") or val.endswith("us"))
        self.assertTrue(val.endswith("ns"))

    def test_numeric_columns_formatted(self):
        df = pd.DataFrame({"value": [1.23456, 7.89012]})
        result = cli.v.format_table(df)
        self.assertEqual(result["value"].iloc[0], "1.23")

    def test_meta_columns_not_formatted(self):
        df = pd.DataFrame({"stat": ["min"], "cycles": [100.0]})
        result = cli.v.format_table(df)
        self.assertEqual(result["stat"].iloc[0], "min")

    def test_iterations_operations_not_float_formatted(self):
        df = pd.DataFrame(
            {
                "iterations": [30905],
                "operations": [1],
                "duration_time": [3.0],
            }
        )
        result = cli.v.format_table(df)
        self.assertEqual(str(result["iterations"].iloc[0]), "30905")
        self.assertEqual(str(result["operations"].iloc[0]), "1")
        self.assertTrue(str(result["duration_time"].iloc[0]).endswith("ns"))


class TestPrintTable(unittest.TestCase):
    def _frame(self, n):
        return pd.DataFrame(
            {
                "name": [f"f{i}" for i in range(n)],
                "duration_time": [float(i) for i in range(n)],
            }
        )

    def _printed(self, module, df, tty, **kwargs):
        from unittest.mock import MagicMock

        out, err = MagicMock(), MagicMock()
        out.isatty.return_value = tty
        with patch("sys.stdout", out), patch("sys.stderr", err):
            module.print_table(df, **kwargs)
        text = "".join(c.args[0] for c in out.write.call_args_list)
        notes = "".join(c.args[0] for c in err.write.call_args_list)
        return text, notes

    def test_piped_output_is_complete(self):
        text, _ = self._printed(cli.v, self._frame(100), False)
        self.assertIn("f99", text)

    def test_tty_shows_large_tables_completely(self):
        text, notes = self._printed(cli.v, self._frame(100), True)
        self.assertIn("f49", text)
        self.assertIn("f50", text)
        self.assertIn("f99", text)
        self.assertEqual(notes, "")

    def test_tty_small_tables_unaffected(self):
        text, notes = self._printed(cli.bm, self._frame(10), True)
        self.assertIn("f9", text)
        self.assertEqual(notes, "")

    def test_benchmark_large_tables_are_complete(self):
        text, notes = self._printed(cli.bm, self._frame(1500), False)
        self.assertIn("f1499", text)
        self.assertNotIn("truncated", text)
        self.assertEqual(notes, "")

    def test_benchmark_explicit_max_rows_still_truncates(self):
        text, notes = self._printed(cli.bm, self._frame(10), False, max_rows=4)
        self.assertIn("f3", text)
        self.assertNotIn("f4", text)
        self.assertEqual(notes, "")


class TestFormatTraceTable(unittest.TestCase):
    def test_empty_df(self):
        df = pd.DataFrame()
        result = cli.s.format_trace_table(df)
        self.assertIsInstance(result, str)

    def test_none_df(self):
        result = cli.s.format_trace_table(None)
        self.assertEqual(result, "")

    def test_basic_table(self):
        df = pd.DataFrame({"name": ["a", "b"], "val": [1, 2]})
        result = cli.s.format_trace_table(df)
        self.assertIn("name", result)
        self.assertIn("val", result)

    def test_numeric_table_round_trips(self):
        from perf.data import table_to_df

        df = pd.DataFrame({"n": [1, 22, 333]})
        result = cli.s.format_trace_table(df)
        self.assertEqual(table_to_df(result)["n"].tolist(), [1, 22, 333])

    def test_string_left_justified(self):
        df = pd.DataFrame({"s": ["hi", "hello"]})
        result = cli.s.format_trace_table(df)
        self.assertIn("hi", result)

    def test_newlines_sanitized_no_embedded_blank_lines(self):
        from perf.data import table_to_df

        df = pd.DataFrame({"name": ["a\nb", "c\rd"], "val": [1, 2]})
        result = cli.s.format_trace_table(df)
        self.assertEqual(table_to_df(result)["name"].tolist(), ["a b", "c d"])
        self.assertNotIn("a\nb", result)
        self.assertIn("a b", result)
        self.assertNotIn("\n\n", result)

    def test_one_line_per_record_without_trailing_whitespace(self):
        from perf.data import table_to_df

        df = pd.DataFrame({"kind": ["label", "func"], "name": ["a", "bb"]})
        text = cli.s.format_trace_table(df)
        lines = text.splitlines()
        self.assertEqual(len(table_to_df(text)), 2)
        for line in lines:
            self.assertEqual(line, line.rstrip())

    def test_missing_values_render_empty(self):
        from perf.data import table_to_df

        df = pd.DataFrame({"size": pd.array([pd.NA, 4], dtype="Int64")})
        result = cli.s.format_trace_table(df)
        parsed = table_to_df(result)
        self.assertTrue(pd.isna(parsed["size"].iloc[0]))
        self.assertEqual(parsed["size"].iloc[1], 4)
        self.assertNotIn("NA", result)
        self.assertNotIn("nan", result)


class TestInteractiveBenchDf(unittest.TestCase):
    def _bench_df(self):
        df = pd.DataFrame(
            {
                "iterations": [128, 128],
                "samples": [0, 1],
                "operations": [1, 1],
                "data.rdi": [15, 15],
                "duration_time": [1.0, 2.0],
            }
        )
        df = df.set_index(
            pd.MultiIndex.from_arrays(
                [["f@1", "f@1"], ["n", "n"], ["latency", "latency"]],
                names=["file", "name", "mode"],
            )
        )
        df.attrs["config"] = {"backend": {"samples": 2}}
        df.attrs["data"] = {"reg": {"rdi": 15}, "mem": {}}
        return df

    def test_mode_is_a_column(self):
        rec = cli.bm._interactive_df(self._bench_df(), [["duration_time"]])
        self.assertIn("mode", rec.columns)
        self.assertIn("file", rec.columns)
        self.assertIn("name", rec.columns)
        self.assertEqual(rec["mode"].tolist(), ["latency", "latency"])

    def test_data_columns_separated_before_events(self):
        rec = cli.bm._interactive_df(self._bench_df(), [["duration_time"]])
        cols = list(rec.columns)
        self.assertIn("data.rdi", cols)
        self.assertIn("duration_time", cols)
        self.assertLess(cols.index("data.rdi"), cols.index("duration_time"))

    def test_attrs_preserved(self):
        rec = cli.bm._interactive_df(self._bench_df(), [["duration_time"]])
        self.assertEqual(rec.attrs["data"], {"reg": {"rdi": 15}, "mem": {}})
        self.assertEqual(rec.attrs["config"], {"backend": {"samples": 2}})

    def test_sort_by_sorts_interactive_frame(self):
        rec = cli.bm._interactive_df(
            self._bench_df(), [["duration_time"]], sort_by="-duration_time"
        )
        self.assertEqual(rec["duration_time"].tolist(), [2.0, 1.0])


class TestIsTraceNumeric(unittest.TestCase):
    def test_numeric(self):
        df = pd.DataFrame({"n": [1, 2]})
        self.assertTrue(perf.data._is_numeric(df, "n"))

    def test_bool_not_numeric(self):
        df = pd.DataFrame({"b": [True, False]})
        self.assertFalse(perf.data._is_numeric(df, "b"))

    def test_string_not_numeric(self):
        df = pd.DataFrame({"s": ["a", "b"]})
        self.assertFalse(perf.data._is_numeric(df, "s"))


class TestEvalEvents(unittest.TestCase):
    def test_plain_column(self):
        df = _df()
        result, events = cli.v.eval_events(df, ["cycles"])
        self.assertEqual(events, ["cycles"])
        self.assertIn("cycles", result.columns)

    def test_expression(self):
        df = _df()
        result, events = cli.v.eval_events(df, ["cycles/instructions"])
        self.assertEqual(events, ["cycles/instructions"])
        self.assertIn("cycles/instructions", result.columns)

    def test_auto_detect_metrics(self):
        df = _df()
        _, events = cli.v.eval_events(df, None)
        self.assertIn("cycles", events)
        self.assertIn("instructions", events)

    def test_auto_detect_adds_derived(self):
        df = _df()
        df["operations"] = [1, 2, 3, 4]
        df2, events = cli.v.eval_events(df, None)
        self.assertIn("duration_time/operations", events)
        self.assertIn("cycles/operations", events)
        self.assertIn("instructions/operations", events)
        self.assertIn("instructions/cycles", events)
        self.assertIn("duration_time", events)
        self.assertEqual(df2["instructions/cycles"].tolist(), [0.5, 0.5, 0.5, 0.5])
        self.assertEqual(
            df2["cycles/operations"].tolist(), [100.0, 100.0, 100.0, 100.0]
        )
        self.assertEqual(
            df2["instructions/operations"].tolist(), [50.0, 50.0, 50.0, 50.0]
        )
        self.assertEqual(
            df2["duration_time/operations"].tolist(), [10.0, 10.0, 10.0, 10.0]
        )

    def test_unknown_column_raises(self):
        df = _df()
        with self.assertRaises(SystemExit):
            cli.v.eval_events(df, ["nonexistent"])

    def test_wildcard_expands_to_the_metrics(self):
        df = _df()
        _, events = cli.v.eval_events(df, ["*"])
        self.assertEqual(events, ["duration_time", "cycles", "instructions"])

    def test_wildcard_expands_the_data_columns(self):
        df = _view_df()
        _, events = cli.v.eval_events(df, ["data*"])
        self.assertEqual(events, ["data.rdi"])

    def test_wildcard_expands_among_the_names(self):
        df = _df()
        _, events = cli.v.eval_events(df, ["*ions"])
        self.assertEqual(events, ["instructions"])

    def test_no_metrics_raises(self):
        df = pd.DataFrame({"file": ["x"], "name": ["y"]})
        with self.assertRaises(SystemExit):
            cli.v.eval_events(df, ["nonexistent"])


class TestApplyFilter(unittest.TestCase):
    def test_none_filter(self):
        df = _df()
        result = cli.v.apply_filter(df, None)
        self.assertEqual(len(result), len(df))

    def test_empty_filter(self):
        df = _df()
        result = cli.v.apply_filter(df, "")
        self.assertEqual(len(result), len(df))

    def test_valid_filter(self):
        df = _df()
        result = cli.v.apply_filter(df, 'name == "f"')
        self.assertEqual(len(result), 2)

    def test_invalid_filter_raises(self):
        df = _df()
        with self.assertRaises(SystemExit):
            cli.v.apply_filter(df, "this is not valid python")


class TestResolveGroupby(unittest.TestCase):
    def test_default(self):
        df = _df()
        result = cli.v.resolve_groupby(df, None)
        self.assertEqual(result, ["file", "name", "mode"])

    def test_default_expands_data_columns(self):
        df = _view_df()
        result = cli.v.resolve_groupby(df, None)
        self.assertEqual(result, ["file", "name", "mode", "data.rdi"])
        result = cli.p.resolve_groupby(df, None)
        self.assertEqual(result, ["file", "name", "mode", "data.rdi"])

    def test_custom_wildcard_expands_data_columns(self):
        df = _view_df()
        result = cli.v.resolve_groupby(df, "data.*,file")
        self.assertEqual(result, ["data.rdi", "file"])

    def test_custom(self):
        df = _df()
        result = cli.v.resolve_groupby(df, "file,mode")
        self.assertEqual(result, ["file", "mode"])

    def test_nonexistent_column_filtered(self):
        df = _df()
        result = cli.v.resolve_groupby(df, "file,nonexistent")
        self.assertEqual(result, ["file"])

    def test_empty_string(self):
        df = _df()
        result = cli.v.resolve_groupby(df, "")
        self.assertEqual(result, [])


class TestExpandNames(unittest.TestCase):
    def test_no_wildcard_is_untouched(self):
        df = _df()
        self.assertEqual(
            cli.v.expand_names(df, ["file", "cycles/instructions"]),
            ["file", "cycles/instructions"],
        )

    def test_wildcard_expands_in_order(self):
        df = _df()
        self.assertEqual(
            cli.v.expand_names(df, cli.v.split_spec("time,fi*,samples")),
            ["time", "file", "samples"],
        )

    def test_question_mark_matches_one(self):
        df = _df()
        self.assertEqual(cli.v.expand_names(df, ["nam?"]), ["name"])

    def test_unmatched_pattern_is_kept(self):
        df = _df()
        self.assertEqual(cli.v.expand_names(df, ["nope*"]), ["nope*"])

    def test_pool_limits_the_matches(self):
        df = _df()
        self.assertEqual(cli.v.expand_names(df, ["*"], pool=["cycles"]), ["cycles"])


class TestSplitSpecRepeat(unittest.TestCase):
    def test_comma_and_repeat(self):
        self.assertEqual(cli.v.split_spec("a,b"), ["a", "b"])
        self.assertEqual(cli.v.split_spec(["a", "b,c"]), ["a", "b", "c"])
        self.assertEqual(cli.v.split_spec(None), [])

    def test_wildcard_is_not_a_pmu_pattern(self):
        self.assertEqual(cli.v.split_spec("*"), ["*"])
        self.assertEqual(cli.v.split_spec("data*"), ["data*"])


class TestSplitSeq(unittest.TestCase):
    def test_comma(self):
        self.assertEqual(cli.bm._split_seq("a,b,c"), ["a", "b", "c"])

    def test_space(self):
        self.assertEqual(cli.bm._split_seq("a b c"), ["a", "b", "c"])

    def test_mixed(self):
        self.assertEqual(cli.bm._split_seq("a, b  c"), ["a", "b", "c"])

    def test_empty(self):
        self.assertEqual(cli.bm._split_seq(""), [])

    def test_leading_trailing_space(self):
        self.assertEqual(cli.bm._split_seq("  a, b  "), ["a", "b"])


class TestParseAtom(unittest.TestCase):
    def test_int(self):
        self.assertEqual(cli.bm._parse_atom("42"), 42)

    def test_hex(self):
        self.assertEqual(cli.bm._parse_atom("0x10"), 0x10)

    def test_float(self):
        self.assertAlmostEqual(cli.bm._parse_atom("3.14"), 3.14)

    def test_true(self):
        self.assertIs(cli.bm._parse_atom("true"), True)

    def test_false(self):
        self.assertIs(cli.bm._parse_atom("false"), False)

    def test_string(self):
        self.assertEqual(cli.bm._parse_atom("hello"), "hello")

    def test_dict_literal(self):
        result = cli.bm._parse_atom("{a:1}")
        self.assertEqual(result, {"a": 1})

    def test_list_literal(self):
        result = cli.bm._parse_atom("[1,2,3]")
        self.assertEqual(result, [1, 2, 3])

    def test_comma_string(self):
        result = cli.bm._parse_atom("1,2,3")
        self.assertEqual(result, [1, 2, 3])


class TestParseValue(unittest.TestCase):
    def test_int(self):
        self.assertEqual(cli.p.parse_value("42"), 42)

    def test_hex(self):
        self.assertEqual(cli.p.parse_value("0xFF"), 0xFF)

    def test_float(self):
        self.assertAlmostEqual(cli.p.parse_value("1.5"), 1.5)

    def test_bool_true(self):
        self.assertIs(cli.p.parse_value("true"), True)

    def test_bool_false(self):
        self.assertIs(cli.p.parse_value("false"), False)

    def test_string(self):
        self.assertEqual(cli.p.parse_value("hello"), "hello")

    def test_dict_simple(self):
        result = cli.p.parse_value("{a:1}")
        self.assertEqual(result, {"a": 1})

    def test_dict_nested(self):
        result = cli.p.parse_value("{branch:predictable}")
        self.assertEqual(result, {"branch": "predictable"})

    def test_list(self):
        result = cli.p.parse_value("[1,2,3]")
        self.assertEqual(result, [1, 2, 3])

    def test_empty_dict(self):
        self.assertEqual(cli.p.parse_value("{}"), {})

    def test_comma_separated(self):
        result = cli.p.parse_value("a,b,c")
        self.assertEqual(result, ["a", "b", "c"])

    def test_single_colon_makes_dict(self):
        result = cli.p.parse_value("k:v")
        self.assertEqual(result, {"k": "v"})


class TestResolvePlotConfig(unittest.TestCase):
    def test_overrides(self):
        args = SimpleNamespace(config=None)
        config = cli.p._resolve_plot_config(
            args,
            [
                "--config.style=dark_background",
                "--config.axes.grid=False",
            ],
        )
        self.assertEqual(config["style"], "dark_background")
        self.assertFalse(config["axes"]["grid"])

    def test_rejects_unknown(self):
        args = SimpleNamespace(config=None)
        with self.assertRaises(SystemExit):
            cli.p._resolve_plot_config(args, ["--bogus=1"])

    def test_file_load(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"style": "dark_background"}, f)
            f.flush()
            args = SimpleNamespace(config=f.name)
            config = cli.p._resolve_plot_config(args, [])
        os.unlink(f.name)
        self.assertEqual(config["style"], "dark_background")

    def test_dict_value(self):
        args = SimpleNamespace(config=None)
        config = cli.p._resolve_plot_config(
            args,
            ["--config.figure.figsize=[12,7]"],
        )
        self.assertEqual(config["figure"]["figsize"], [12, 7])

    def test_empty_override(self):
        args = SimpleNamespace(config=None)
        config = cli.p._resolve_plot_config(args, [])
        self.assertEqual(config, {})


class TestLoad(unittest.TestCase):
    def test_json_envelope(self):
        env = _record_envelope(_env_df())
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "x.json").write_text(json.dumps(env), encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(
            loaded["file"].tolist(),
            ["bin@abc"] * 2,
        )

    def test_no_data_raises(self):
        with self.assertRaises(SystemExit):
            cli.v.load(SimpleNamespace(data=None))

    def test_empty_dir_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                cli.v.load(SimpleNamespace(data=[tmp]))

    def test_plain_json_loaded(self):
        records = [
            {"cycles": 10, "name": "a"},
            {"cycles": 20, "name": "b"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "x.json").write_text(json.dumps(records), encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(loaded["name"].tolist(), ["a", "b"])
        self.assertEqual(loaded["cycles"].tolist(), [10, 20])

    def test_multiple_envelopes_concat(self):
        env1 = _record_envelope(_env_df())
        env2 = _record_envelope(_env_df())
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.json").write_text(json.dumps(env1), encoding="utf-8")
            Path(tmp, "b.json").write_text(json.dumps(env2), encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(len(loaded), 4)

    def test_bench_result_table_file(self):
        raw = cli.v.format_table(_table_df()).to_string(index=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "run.txt")
            path.write_text(raw, encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[str(path)]))
        self.assertEqual(loaded["name"].tolist(), ["mov r11, rax"] * 2)
        self.assertEqual(loaded[cli.v._SOURCE_COL].tolist(), ["run.txt"] * 2)
        self.assertTrue(pd.api.types.is_numeric_dtype(loaded["duration_time"]))

    def test_csv_result_table_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "run.csv")
            path.write_text(
                "file,name,mode,duration_time\na.out,foo,latency,1.5\n",
                encoding="utf-8",
            )
            loaded = cli.v.load(SimpleNamespace(data=[str(path)]))
        self.assertEqual(loaded["name"].tolist(), ["foo"])
        self.assertEqual(loaded["duration_time"].tolist(), [1.5])

    def test_tsv_result_table_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "run.tsv")
            path.write_text(
                "file\tname\tmode\tduration_time\na.out\tfoo\tlatency\t1.5\n",
                encoding="utf-8",
            )
            loaded = cli.v.load(SimpleNamespace(data=[str(path)]))
        self.assertEqual(loaded["name"].tolist(), ["foo"])

    def test_table_files_are_found_in_directories(self):
        raw = cli.v.format_table(_table_df()).to_string(index=False)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "run.txt").write_text(raw, encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(len(loaded), 2)

    def test_unparsable_table_file_reports_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "run.txt")
            path.write_text("definitely not a table")
            with self.assertRaises(SystemExit) as ex:
                cli.v.load(SimpleNamespace(data=[str(path)]))
        self.assertIn("result table", str(ex.exception))

    def test_unparsable_table_in_directory_is_skipped(self):
        raw = cli.v.format_table(_table_df()).to_string(index=False)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "run.txt").write_text(raw, encoding="utf-8")
            Path(tmp, "notes.txt").write_text("not a table at all")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(len(loaded), 2)


class TestPrintBenchVerbose(unittest.TestCase):
    def _run(self):
        args = SimpleNamespace(json=False)
        df = _df()
        df.attrs["info"] = {"cpu": {"arch": "x86_64"}}
        df.attrs["config"] = {"backend": {"samples": 10}}
        df.attrs["data"] = {"reg": {"rdi": 5}}
        fake = io.StringIO()
        with patch("sys.stdout", fake):
            cli.bm._print_result(args, df, [["duration_time"]])
        return fake.getvalue()

    def test_prints_info_and_config(self):
        text = self._run()
        self.assertIn("cycles", text)

    def test_no_state(self):
        args = SimpleNamespace(json=False)
        df = _df()
        df.attrs["info"] = {}
        df.attrs["config"] = {}
        df.attrs["data"] = None
        fake = io.StringIO()
        with patch("sys.stdout", fake):
            cli.bm._print_result(args, df, [["duration_time"]])
        self.assertIn("duration_time", fake.getvalue())


class TestPrintBenchDf(unittest.TestCase):
    def test_prints_table(self):
        df = _df()
        args = SimpleNamespace(json=False)
        fake = io.StringIO()
        with patch("sys.stdout", fake):
            cli.bm._print_result(args, df, [["duration_time"]])
        text = fake.getvalue()
        self.assertIn("cycles", text)


class TestPrintResult(unittest.TestCase):
    def _run(self, json_output):
        args = SimpleNamespace(json=json_output)
        fake = io.StringIO()
        with patch("sys.stdout", fake):
            cli.bm._print_result(args, _env_df(), [["duration_time"]])
        return fake.getvalue()

    def test_no_json_prints_table(self):
        text = self._run(False)
        self.assertIn("duration_time", text)
        self.assertNotIn('"output"', text)

    def test_json_prints_envelope(self):
        text = self._run(True)
        data = json.loads(text)
        self.assertEqual(data["file"], "bin@abc")
        self.assertTrue(data["name"].startswith("fizz-"))
        self.assertEqual(data["name"], f"fizz-{data['id']}")
        self.assertIn("output", data)

    def test_sort_by_sorts_json_and_table_result(self):
        args = SimpleNamespace(json=True, sort_by="-duration_time")
        fake = io.StringIO()
        with patch("sys.stdout", fake):
            cli.bm._print_result(args, _env_df(), [["duration_time"]])
        data = json.loads(fake.getvalue())
        self.assertEqual([row["duration_time"] for row in data["output"]], [3.0, 2.0])
        args = SimpleNamespace(json=False, sort_by="-duration_time")
        fake = io.StringIO()
        with patch("sys.stdout", fake):
            cli.bm._print_result(args, _env_df(), [["duration_time"]])
        text = fake.getvalue()
        self.assertLess(text.index("3.00ns"), text.index("2.00ns"))


class TestFindBaselineRows(unittest.TestCase):
    def test_found_by_file(self):
        df = _df()
        self.assertEqual(len(cli.v._find_baseline_rows(df, "a")), 2)

    def test_found_by_name(self):
        df = _df()
        self.assertEqual(len(cli.v._find_baseline_rows(df, "g")), 2)

    def test_not_found(self):
        self.assertIsNone(cli.v._find_baseline_rows(_df(), "nonexistent"))


class TestBaselineValues(unittest.TestCase):
    def test_scalar_baseline(self):
        df = _df().drop(columns=["samples"])
        result = cli.v._baseline_values(df, "a", "cycles")
        self.assertAlmostEqual(result, 150.0)

    def test_sample_aligned_baseline(self):
        df = _df()
        result = cli.v._baseline_values(df, "a", "cycles")
        self.assertAlmostEqual(result, 150.0)

    def test_unknown_group_raises(self):
        df = _df()
        with self.assertRaises(ValueError):
            cli.v._baseline_values(df, "nope", "cycles")

    def test_unknown_metric_raises(self):
        df = _df()
        with self.assertRaises(ValueError):
            cli.v._baseline_values(df, "a", "nonexistent")


class TestInjectBaselines(unittest.TestCase):
    def test_temp_columns_cleaned(self):
        df = _df()
        df["name"] = ["a", "a", "b", "b"]
        counter = [0]
        rewritten, temps = cli.v._inject_baselines(df, "cycles", counter)
        self.assertIsInstance(rewritten, str)
        for t in temps:
            self.assertIn(t, df.columns)

    def test_unknown_group_raises(self):
        df = _df()
        counter = [0]
        with self.assertRaises(ValueError):
            cli.v._inject_baselines(df, "'nope'.cycles", counter)


class TestConfigArgShorthand(unittest.TestCase):
    @staticmethod
    def _parser():
        import argparse

        parser = argparse.ArgumentParser(prog="perf")
        parser.add_argument("-m", "--mode", dest="mode")
        parser.add_argument("--backend")
        parser.add_argument("--config")
        parser.add_argument("--data")
        parser.add_argument("-e", "--event")
        return parser

    def _expand(self, *argv, dotted=("config.", "data."), value_keys=()):
        from perf.cfg import expand_config_args

        return expand_config_args(self._parser(), list(argv), dotted, value_keys)

    def test_plain_key(self):
        self.assertEqual(self._expand("--dtlb=hot"), ["--config.dtlb=hot"])
        self.assertEqual(self._expand("--iterations=4"), ["--config.iterations=4"])
        self.assertEqual(self._expand("--mode=auto"), ["--mode=auto"])

    def test_nested_and_bracket_keys(self):
        self.assertEqual(
            self._expand("--dcache.L1=hit_rate:100"),
            ["--config.dcache.L1=hit_rate:100"],
        )
        self.assertEqual(
            self._expand("--branch[0x1000]=predictable"),
            ["--config.branch[0x1000]=predictable"],
        )

    def test_native_option_stays_native(self):
        self.assertEqual(self._expand("--mode=latency"), ["--mode=latency"])
        self.assertEqual(self._expand("--backend=unroll"), ["--backend=unroll"])
        self.assertEqual(self._expand("--event=cpu"), ["--event=cpu"])

    def test_nested_native_prefix_is_config(self):
        self.assertEqual(
            self._expand("--backend.loop.count=16"),
            ["--config.backend.loop.count=16"],
        )

    def test_existing_namespaces_are_untouched(self):
        for arg in (
            "--config.dtlb=hot",
            "--data.rdi=15",
            "--data[0x1000]=1",
        ):
            with self.subTest(arg=arg):
                self.assertEqual(self._expand(arg), [arg])

    def test_value_keys(self):
        self.assertEqual(
            self._expand("--backend", "loop", value_keys=("backend",)),
            ["--config.backend=loop"],
        )
        self.assertEqual(
            self._expand("--backend=loop", value_keys=("backend",)),
            ["--config.backend=loop"],
        )
        self.assertEqual(
            self._expand("--backend", "--", "loop", value_keys=("backend",)),
            ["--backend", "--", "loop"],
        )

    def test_after_double_dash_is_untouched(self):
        self.assertEqual(
            self._expand("--json", "--", "--dtlb=hot"),
            ["--json", "--", "--dtlb=hot"],
        )

    def test_without_equals_is_untouched(self):
        self.assertEqual(self._expand("--dtlb"), ["--dtlb"])
        self.assertEqual(
            self._expand("--dtlb=hot", "tail"), ["--config.dtlb=hot", "tail"]
        )

    def test_no_dotted_keys_returns_copy(self):
        argv = ["--dtlb=hot"]
        out = self._expand("--dtlb=hot", dotted=())
        self.assertEqual(out, argv)
        self.assertIsNot(out, argv)

    def test_system_test_cpu_option_and_removed_options(self):
        path = (
            Path(__file__).resolve().parent.parent
            / "bin"
            / "x86_64"
            / "perf-system-test"
        )
        loader = importlib.machinery.SourceFileLoader("pst_shorthand", str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        parser = module._build_parser()
        self.assertEqual(parser.parse_args(["--cpu=1"]).cpu, ["1"])
        self.assertEqual(
            parser.parse_args(["--cpu", "0,1,2", "--cpu", "3"]).cpu,
            ["0,1,2", "3"],
        )
        for arg in (
            "--config.cpu=1",
            "--iterations=50",
            "--samples=2",
            "--config.iterations=50",
            "--config.samples=2",
        ):
            with self.subTest(arg=arg), self.assertRaises(SystemExit):
                module.main([arg])


class TestDataOverridesParse(unittest.TestCase):
    @staticmethod
    def _bench_parser():
        return cli.bm._build_parser()

    def _parse(self, *extra):
        return cli.bm.parse_target_args(self._bench_parser(), list(extra))

    def test_reg_by_name(self):
        args = self._parse("--data.rdi=15")
        self.assertEqual(args.data, {"reg": {"rdi": 15}, "mem": {}})

    def test_reg_by_arg_alias(self):
        args = self._parse("--data.arg0=15")
        self.assertEqual(args.data, {"reg": {"rdi": 15}, "mem": {}})

    def test_arg_alias_canonicalized(self):
        args = self._parse("--data.arg0=15", "--data.rdi=16")
        self.assertEqual(args.data, {"reg": {"rdi": 16}, "mem": {}})

    def test_namespaced_mem_form_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse("--data.mem[0x1000]=1")

    def test_bracket_addr(self):
        args = self._parse("--data[0x1000]=42")
        self.assertEqual(
            args.data,
            {"reg": {}, "mem": {"0x1000": 42}},
        )

    def test_bracket_reg(self):
        args = self._parse("--data[rdi]=99")
        self.assertEqual(
            args.data,
            {"reg": {"rdi": 99}, "mem": {}},
        )

    def test_json_string(self):
        args = self._parse("--data", '{"reg": {"rdi": 15}}')
        self.assertEqual(
            args.data,
            {"reg": {"rdi": 15}, "mem": {}},
        )

    def test_unknown_dotted_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse("--data.reg.rdi=15")

    def test_config_override(self):
        args = self._parse("--config.branch=predictable")
        self.assertEqual(args.config["branch"], "predictable")

    def test_config_mode_is_analyze_only(self):
        with self.assertRaises(SystemExit):
            self._parse("--config.mode=auto")

    def test_config_shorthand(self):
        args = self._parse("--dtlb=hot")
        self.assertEqual(args.config["dtlb"], "hot")
        args = self._parse("--dcache.L1=hit_rate:100")
        self.assertEqual(args.config["dcache"]["L1"]["hit_rate"], 100)
        args = self._parse("--backend.loop.count=16")
        self.assertEqual(args.config["backend"]["loop"]["count"], 16)
        args = self._parse("--code=64")
        self.assertEqual(args.config["code"], [{"align": 64}])

    def test_config_shorthand_keeps_native_mode(self):
        args = self._parse("--mode=latency")
        self.assertEqual(args.mode, ["latency"])

    def test_analyze_config_shorthand(self):
        args = cli.a.parse_target_args(
            cli.a._build_parser(),
            ["--mode=auto", "--backend.explore.steps=5"],
        )
        self.assertEqual(args.config["mode"], "auto")
        self.assertEqual(args.config["backend"]["explore"]["steps"], 5)

    def test_config_tracks_explicit_keys(self):
        args = self._parse()
        self.assertEqual(args.config_explicit, ())
        args = self._parse(
            "--config.branch=predictable",
            "--config.dcache=hot",
            "--config.dcache.L1=hit_rate:50",
        )
        self.assertEqual(args.config_explicit, ("branch", "dcache"))

    def test_config_branch_choices_accepted(self):
        for choice in ("predictable", "unpredictable"):
            args = self._parse(f"--config.branch={choice}")
            self.assertEqual(args.config["branch"], choice)

    def test_config_branch_invalid_rejected(self):
        for bad in (
            "uniform",
            "unpredictable.uniform",
            "unpredictable.exponential",
            "random",
        ):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                self._parse(f"--config.branch={bad}")

    def test_config_address_override(self):
        args = self._parse("--config.branch[0x401234]=predictable")
        branch = args.config["branch"]
        self.assertIsInstance(branch, list)
        self.assertEqual(branch[0]["0x401234"], "predictable")

    def test_config_cache_rate_string(self):
        args = self._parse("--config.dcache.L1=hit_rate:100")
        level = args.config["dcache"]["L1"]
        self.assertEqual(level["hit_rate"], 100)


class TestConfigFile(unittest.TestCase):
    @staticmethod
    def _bench_parser():
        return cli.bm._build_parser()

    def _parse_config(self, config_dict, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp, "config.json")
            cfg_path.write_text(json.dumps(config_dict), encoding="utf-8")
            argv = [f"--config={cfg_path}", *extra]
            return cli.bm.parse_target_args(self._bench_parser(), argv)

    def test_per_address_branch_and_cache(self):
        config = {
            "branch": {"0x401000": "predictable"},
            "dcache": {"L1": {"0x10008000": {"hit_rate": 50}}},
        }
        args = self._parse_config(config)
        self.assertEqual(
            args.config["branch"]["0x401000"],
            "predictable",
        )
        self.assertEqual(
            args.config["dcache"]["L1"]["0x10008000"]["hit_rate"],
            50,
        )

    def test_iterations_scalar_and_nested(self):
        args = self._parse_config({}, "--config.backend.iterations=100")
        self.assertEqual(args.config["backend"]["iterations"], 100)
        args = self._parse_config({}, "--config.backend.iterations.max=10000")
        self.assertEqual(
            args.config["backend"]["iterations"], {"min": 100, "max": 10000}
        )
        args = self._parse_config({}, "--config.backend.iterations.min=64")
        self.assertEqual(
            args.config["backend"]["iterations"], {"min": 64, "max": 1_000_000}
        )

    def test_backend_select_and_options(self):
        from perf.cfg import explore_defaults

        args = self._parse_config({}, "--config.backend=unroll")
        self.assertEqual(args.config["backend"], "unroll")
        args = self._parse_config({}, "--config.backend=loop")
        self.assertEqual(args.config["backend"], "loop")
        args = self._parse_config({}, "--config.backend.unroll.count=4")
        self.assertEqual(
            args.config["backend"],
            {
                "loop": {"count": 16, "probes": 3, "runs": 10, "target": 0.01},
                "unroll": {"count": 4, "probes": 3, "runs": 10, "target": 0.01},
                "seed": 0,
                "samples": 100,
                "iterations": {"min": 100, "max": 1_000_000},
                "external": {"lib": True, "stdout": False, "stderr": False},
                "explore": explore_defaults(),
            },
        )
        args = self._parse_config({}, "--config.backend.loop.target=0.5")
        self.assertEqual(
            args.config["backend"]["loop"],
            {"count": 16, "probes": 3, "runs": 10, "target": 0.5},
        )
        args = self._parse_config({}, "--config.backend.unroll.runs=4")
        self.assertEqual(args.config["backend"]["unroll"]["runs"], 4)

    def test_legacy_explore_cli_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.explore.steps=1")

    def test_priority_perfconfig_json_then_cli(self):
        args = self._parse_config(
            {"dcache": "cold", "backend": {"explore": {"steps": 11}}},
            "--config.dcache=hot",
            "--config.backend.explore.time_budget=3",
        )
        self.assertEqual(args.config["dcache"], "hot")
        self.assertEqual(args.config["backend"]["explore"]["steps"], 11)
        self.assertEqual(args.config["backend"]["explore"]["time_budget"], 3)
        self.assertEqual(args.config["branch"], ["predictable", "unpredictable"])

    def test_backend_explore_unknown_leaf_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.backend.explore.bogus=1")
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.backend.explore.steps.extra=1")

    def test_backend_option_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.backend.unroll.nope=1")
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.backend.turbo.count=1")
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.backend.nope=1")

    def test_external_lib_override(self):
        args = self._parse_config({}, "--config.backend.external.lib=true")
        self.assertTrue(args.config["backend"]["external"]["lib"])
        args = self._parse_config({}, "--config.backend.external.lib=false")
        self.assertIs(args.config["backend"]["external"]["lib"], False)

    def test_external_output_override(self):
        args = self._parse_config({}, "--config.backend.external.stdout=false")
        self.assertIs(args.config["backend"]["external"]["stdout"], False)
        args = self._parse_config({}, "--config.backend.external.stderr=true")
        self.assertIs(args.config["backend"]["external"]["stderr"], True)

    def test_external_output_defaults_to_faked(self):
        args = self._parse_config({})
        self.assertEqual(
            args.config["backend"]["external"],
            {"lib": True, "stdout": False, "stderr": False},
        )

    def test_backend_options_rejected(self):
        for arg in (
            "--config.backend.iterations.nope=5",
            "--config.backend.iterations.count=5",
            "--config.backend.external.nope=5",
            "--config.backend.external.nope=true",
        ):
            with self.subTest(arg=arg), self.assertRaises(SystemExit):
                self._parse_config({}, arg)

    def test_seed_override(self):
        args = self._parse_config({}, "--config.backend.seed=7")
        self.assertEqual(args.config["backend"]["seed"], 7)

    def test_default_config_keeps_the_list_form(self):
        args = self._parse_config({})
        self.assertEqual(
            args.config["thread"],
            [[{"affinity": 1, "priority": "normal", "numa": "none"}]],
        )
        self.assertEqual(args.config["code"], [{"align": 1}])
        self.assertEqual(args.config["func"], [{"align": 16, "order": "original"}])
        self.assertEqual(
            args.config["stack"],
            [{"size": 2097152, "align": "native"}],
        )
        self.assertEqual(
            args.config["heap"],
            [{"size": "auto"}],
        )

    def test_container_leaf_override_pins_the_first_alternative(self):
        args = self._parse_config({}, "--config.code.align=32")
        self.assertEqual(args.config["code"], [{"align": 32}])
        args = self._parse_config({}, "--config.func.order=random")
        self.assertEqual(args.config["func"], [{"align": 16, "order": "random"}])
        args = self._parse_config({}, "--config.stack.size=4096")
        self.assertEqual(
            args.config["stack"],
            [{"size": 4096, "align": "native"}],
        )
        args = self._parse_config({}, "--config.stack.align=native")
        self.assertEqual(
            args.config["stack"],
            [{"size": 2097152, "align": "native"}],
        )
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.stack.align=auto")
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.stack.align=3")
        args = self._parse_config({}, "--config.heap.size=64")
        self.assertEqual(
            args.config["heap"],
            [{"size": 64}],
        )
        args = self._parse_config({}, "--config.thread.priority=high")
        self.assertEqual(
            args.config["thread"],
            [[{"affinity": 1, "priority": "high", "numa": "none"}]],
        )

    def test_thread_numa_override(self):
        args = self._parse_config({}, "--config.thread.numa=1")
        self.assertEqual(
            args.config["thread"],
            [[{"affinity": 1, "priority": "normal", "numa": 1}]],
        )
        args = self._parse_config({"thread": {"numa": 0, "affinity": 4}})
        self.assertEqual(args.config["thread"], [[{"affinity": 4, "numa": 0}]])

    def test_legacy_config_spellings_are_rejected(self):
        for arg in (
            "--config.code.align=none",
            "--config.code.align=0",
            "--config.func.order=native",
            "--config.stack.size=auto",
            "--config.stack.align=auto",
            "--config.arch=auto",
            "--config.arch=host",
        ):
            with self.subTest(arg=arg), self.assertRaises(SystemExit):
                self._parse_config({}, arg)

    def test_container_shorthand_override(self):
        args = self._parse_config({}, "--config.code=64")
        self.assertEqual(args.config["code"], [{"align": 64}])
        args = self._parse_config({}, "--config.func=random")
        self.assertEqual(args.config["func"], [{"order": "random"}])

    def test_container_leaf_override_may_still_sweep(self):
        args = self._parse_config({}, "--config.code.align=[1,32]")
        self.assertEqual(args.config["code"], [{"align": 1}, {"align": 32}])

    def test_container_file_config_is_normalized(self):
        args = self._parse_config({"code": {"align": 32}, "thread": {"affinity": 1}})
        self.assertEqual(args.config["code"], [{"align": 32}])
        self.assertEqual(args.config["thread"], [[{"affinity": 1}]])
        from perf.bench import _concrete_configs

        _spec, combos = _concrete_configs(args.config)
        self.assertEqual(combos[0]["code"], {"align": 32})
        self.assertEqual(combos[0]["thread"], [{"affinity": 1}])

    def test_container_override_rejects_unknown_key(self):
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.code.bogus=1")
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.stack.bogus=1")
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.thread.bogus=1")

    def test_config_with_data_rejected(self):
        config = {"data": {"rdi": 1}}
        with self.assertRaises(SystemExit):
            self._parse_config(config)

    def test_branch_address_override(self):
        args = self._parse_config({}, "--config.branch[0x401234]=predictable")
        branch = args.config["branch"]
        self.assertIsInstance(branch, list)
        self.assertEqual(branch[0]["0x401234"], "predictable")

    def test_cache_address_override(self):
        args = self._parse_config(
            {},
            "--config.dcache.L1[0x10008000]=cold",
        )
        dcache = args.config["dcache"]
        self.assertIsInstance(dcache, list)
        self.assertEqual(dcache[0]["L1"]["0x10008000"], "cold")

    def test_cache_rate_string_override(self):
        args = self._parse_config({}, "--config.dcache.L1=hit_rate:100")
        level = args.config["dcache"]["L1"]
        self.assertEqual(level["hit_rate"], 100)

    def test_cache_shortcut(self):
        args = self._parse_config({}, "--config.dcache=cold")
        self.assertEqual(args.config["dcache"], "cold")

    def test_cache_shortcut_list(self):
        args = self._parse_config({}, "--config.dcache=[cold,hot]")
        self.assertEqual(args.config["dcache"], ["cold", "hot"])

    def test_single_tier_hit_rate_after_shortcut(self):
        for key in ("icache", "dtlb", "itlb"):
            with self.subTest(key=key):
                args = self._parse_config(
                    {},
                    f"--config.{key}=cold",
                    f"--config.{key}.hit_rate=50",
                )
                self.assertEqual(args.config[key], {"hit_rate": 50})

    def test_dcache_hit_rate_after_shortcut_replaces_tiers(self):
        args = self._parse_config(
            {},
            "--config.dcache=hot",
            "--config.dcache.hit_rate=50",
        )
        self.assertEqual(args.config["dcache"], {"hit_rate": 50})
        from perf.bench import _concrete_configs, get_arch

        _spec, combos = _concrete_configs(args.config)
        self.assertEqual(
            get_arch().data_cache_levels(combos[0]),
            {"L1d": 50, "L2": 0, "L3": 0},
        )

    def test_dcache_level_address_override_preserves_shortcut(self):
        from perf.bench import _concrete_configs, get_arch

        args = self._parse_config(
            {},
            "--config.dcache=hot",
            "--config.dcache.L1[0x1000]=cold",
        )
        _spec, combos = _concrete_configs(args.config)
        self.assertEqual(
            get_arch().data_cache_levels(combos[0]),
            {"L1d": 100, "L2": 0, "L3": 0},
        )
        self.assertEqual(get_arch().resolve_mem_cache(combos[0]), {0x1000: {"L1d": 0}})

    def test_single_tier_address_override_preserves_shortcut(self):
        from perf.bench import _concrete_configs, get_arch

        for key, tier in (("icache", "L1i"), ("dtlb", "TLBd"), ("itlb", "TLBi")):
            with self.subTest(key=key):
                args = self._parse_config(
                    {},
                    f"--config.{key}=cold",
                    f"--config.{key}[0x1000]=hot",
                )
                _spec, combos = _concrete_configs(args.config)
                levels = get_arch().resolve_mem_cache(combos[0])
                self.assertEqual(levels, {0x1000: {tier: 100}})

    def test_address_override_rejects_unknown_nested_keys(self):
        for arg in (
            "--config.icache.hit_rate[0x1000]=hot",
            "--config.dcache.L4[0x1000]=hot",
            "--config.branch.prediction[0x401000]=predictable",
        ):
            with self.subTest(arg=arg), self.assertRaises(SystemExit):
                self._parse_config({}, arg)

    def test_branch_address_override_preserves_global_prediction(self):
        from perf.bench import _branch_config, _concrete_configs

        args = self._parse_config(
            {},
            "--config.branch=predictable",
            "--config.branch[0x401000]=unpredictable",
        )
        _spec, combos = _concrete_configs(args.config)
        cfg = _branch_config(combos[0])
        self.assertEqual(cfg["prediction"], "predictable")
        self.assertEqual(cfg["mem"], {0x401000: "unpredictable"})

    def test_container_leaf_sweeps_combine(self):
        from perf.bench import _concrete_configs

        cases = (
            (
                "stack",
                ("--config.stack.size=4096,8192", "--config.stack.align=16,64"),
                {("4096", "16"), ("4096", "64"), ("8192", "16"), ("8192", "64")},
                lambda combo: (
                    str(combo["stack"]["size"]),
                    str(combo["stack"]["align"]),
                ),
            ),
            (
                "heap",
                ("--config.heap.size=64,128",),
                {"64", "128"},
                lambda combo: str(combo["heap"]["size"]),
            ),
            (
                "func",
                ("--config.func.order=original,random", "--config.func.align=16,32"),
                {
                    ("original", "16"),
                    ("original", "32"),
                    ("random", "16"),
                    ("random", "32"),
                },
                lambda combo: (combo["func"]["order"], str(combo["func"]["align"])),
            ),
        )
        for key, argv, expected, pick in cases:
            with self.subTest(key=key):
                args = self._parse_config({}, *argv)
                _spec, combos = _concrete_configs(args.config)
                self.assertEqual({pick(combo) for combo in combos}, expected)

    def test_backend_option_sweep_is_accepted(self):
        from perf.bench import _concrete_configs

        args = self._parse_config({}, "--config.backend.loop.runs=3,5")
        _spec, combos = _concrete_configs(args.config)
        self.assertEqual(
            sorted({int(combo["backend"]["loop"]["runs"]) for combo in combos}),
            [3, 5],
        )

    def test_backend_list_sweep_is_accepted(self):
        from perf.bench import _concrete_configs

        args = self._parse_config({}, "--config.backend=loop,unroll")
        _spec, combos = _concrete_configs(args.config)
        self.assertEqual(
            sorted({combo["backend"] for combo in combos}),
            ["loop", "unroll"],
        )

    def test_backend_mode_map_from_config_file(self):
        from perf.cfg import explore_defaults

        configured = {"latency": "unroll", "throughput": "loop"}
        args = self._parse_config({"backend": configured}, "-m", "latency")
        self.assertEqual(
            args.config["backend"],
            {
                **configured,
                "seed": 0,
                "samples": 100,
                "iterations": {"min": 100, "max": 1_000_000},
                "external": {"lib": True, "stdout": False, "stderr": False},
                "explore": explore_defaults(),
            },
        )
        with self.assertRaises(SystemExit):
            self._parse_config({"backend": {"latency": "turbo"}})
        with self.assertRaises(SystemExit):
            self._parse_config({"backend": {"latency": "unroll", "loop": "unroll"}})

    def test_branch_address_sweep_is_accepted(self):
        from perf.bench import _concrete_configs

        args = self._parse_config(
            {}, "--config.branch[0x401000]=predictable,unpredictable"
        )
        _spec, combos = _concrete_configs(args.config)
        self.assertEqual(
            {combo["branch"]["0x401000"] for combo in combos},
            {"predictable", "unpredictable"},
        )
        self.assertEqual(
            {combo["branch"]["prediction"] for combo in combos},
            {"predictable", "unpredictable"},
        )

    def test_address_override_applies_to_every_default_alternative(self):
        from perf.bench import _concrete_configs, get_arch

        args = self._parse_config({}, "--config.dcache.L1[0x1000]=cold")
        dcache = args.config["dcache"]
        self.assertIsInstance(dcache, list)
        self.assertEqual(len(dcache), 4)
        for alternative in dcache:
            self.assertEqual(alternative["L1"]["0x1000"], "cold")
        _spec, combos = _concrete_configs(args.config)
        self.assertEqual(
            {
                tuple(
                    get_arch().data_cache_levels(combo)[tier]
                    for tier in ("L1d", "L2", "L3")
                )
                for combo in combos
            },
            {(100, 0, 0), (0, 100, 0), (0, 0, 100), (0, 0, 0)},
        )

    def test_branch_address_override_keeps_default_sweep(self):
        args = self._parse_config({}, "--config.branch[0x401000]=unpredictable")
        branch = args.config["branch"]
        self.assertIsInstance(branch, list)
        self.assertEqual(
            {alternative["prediction"] for alternative in branch},
            {"predictable", "unpredictable"},
        )
        for alternative in branch:
            self.assertEqual(alternative["0x401000"], "unpredictable")

    def test_invalid_func_order_is_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse_config({}, "--config.func.order=bogus")


class TestMemEntries(unittest.TestCase):
    def test_scalar(self):
        entries = list(_pcfg._mem_entries("0x1000", 7))
        self.assertEqual(entries, [("0x1000", 7)])

    def test_list(self):
        entries = list(_pcfg._mem_entries("0x1000", [1, 2]))
        self.assertEqual(entries, [("0x1000", [1, 2])])

    def test_range(self):
        entries = list(_pcfg._mem_entries("0x1000:", [1, 2]))
        self.assertEqual(
            entries,
            [("0x1000", 1), ("0x1001", 2)],
        )

    def test_non_numeric_key(self):
        entries = list(_pcfg._mem_entries("bogus", 1))
        self.assertEqual(entries, [])


class TestConfigData(unittest.TestCase):
    def test_none(self):
        result = _pcfg._config_data(None)
        self.assertEqual(result, {"reg": {}, "mem": {}})

    def test_empty(self):
        result = _pcfg._config_data({})
        self.assertEqual(result, {"reg": {}, "mem": {}})

    def test_rejects_non_dict(self):
        with self.assertRaises(ValueError):
            _pcfg._config_data({"data": [1, 2]})


class TestConfigParamColumns(unittest.TestCase):
    def test_flattens(self):
        cols = _pcfg.config_param_columns({"branch": "predictable"})
        self.assertIn("config.branch", cols)
        self.assertEqual(cols["config.branch"], "predictable")

    def test_nested(self):
        cols = _pcfg.config_param_columns({"dcache": {"L1": {"hit_rate": 100}}})
        self.assertIn("config.dcache.L1.hit_rate", cols)
        self.assertEqual(cols["config.dcache.L1.hit_rate"], 100)


class TestEmbed(unittest.TestCase):
    def test_function_exists(self):
        self.assertTrue(callable(cli.v.embed))


class TestCachedCpuInfo(unittest.TestCase):
    def test_caches_result(self):
        from perf.sys import _cpuinfo

        info1 = _cpuinfo()
        info2 = _cpuinfo()
        self.assertIs(info1, info2)

    def test_returns_dict(self):
        from perf.sys import _cpuinfo

        result = _cpuinfo()
        self.assertIsInstance(result, dict)


class TestCpuInfoFreq(unittest.TestCase):
    def test_freq_included_in_cpuinfo(self):
        df = cli.perf.system.info()
        self.assertIn("freq", df.columns)
        self.assertNotIn("hz", df.columns)
        freq = df["freq"].iloc[0]
        if freq is not None:
            self.assertGreater(freq, 0)

    def test_table_abbreviates_freq_only(self):
        df = cli.perf.system.info()[["cpu", "freq"]].head(2)
        shown = df.assign(freq=[cli.perf.sys.format_hz(v) for v in df["freq"]])
        self.assertEqual(list(df["freq"]), list(cli.perf.system.info()["freq"][:2]))
        for value in shown["freq"]:
            if value is not None:
                self.assertTrue(str(value).endswith("hz"), value)
        self.assertEqual(list(df["cpu"]), list(shown["cpu"]))
        self.assertTrue(pd.api.types.is_numeric_dtype(df["freq"]))
        self.assertFalse(pd.api.types.is_numeric_dtype(shown["freq"]))

    def test_missing_freq_column_is_a_noop(self):
        df = cli.perf.system.info()[["cpu"]]
        self.assertNotIn("freq", cli.s.format_trace_table(df))


class TestSortByOption(unittest.TestCase):
    def test_all_commands_accept_sort_by(self):
        cases = (
            (cli.a._build_parser(), ["--sort-by=-size"], "-size"),
            (cli.bm._build_parser(), ["--sort-by=-cycles"], "-cycles"),
            (cli.p._build_parser(), ["--sort-by=-cycles"], "-cycles"),
            (cli.t._build_parser(), ["--sort-by=-count"], "-count"),
            (cli.v._build_parser(), ["--sort-by=-cycles"], "-cycles"),
        )
        for parser, argv, expected in cases:
            with self.subTest(argv=argv):
                self.assertEqual(parser.parse_args(argv).sort_by, expected)
        system_parser = cli.s._build_parser()
        for subcommand in ("info", "status", "tune"):
            with self.subTest(subcommand=subcommand):
                args = system_parser.parse_args([subcommand, "--sort-by=-cpu"])
                self.assertEqual(args.sort_by, "-cpu")
        optimize = _cmd("optimize")
        args = optimize.parse_exec_args(
            optimize._build_parser(), ["--sort-by=-hotness"]
        )
        self.assertEqual(args.sort_by, "-hotness")

    def test_system_tune_frame_sorts_list_payload(self):
        df = pd.DataFrame({"setting": ["b", "a"]})
        payload = [{"setting": "b"}, {"setting": "a"}]
        args = SimpleNamespace(json=True, sort_by="setting", interactive=False)
        with patch.object(cli.s, "emit_json") as emit:
            cli.s._emit_tune_frame(args, df, payload)
        emit.assert_called_once_with([{"setting": "a"}, {"setting": "b"}])


class TestViewCmd(unittest.TestCase):
    def _main(self, args, df):
        with (
            patch.object(cli.v, "load", return_value=df),
            patch.object(
                cli.v, "format_table", side_effect=lambda frame: frame
            ) as table,
            patch("builtins.print"),
        ):
            cli.v.main(args)
        return table.call_args[0][0]

    def _args(self, **kw):
        from perf.cfg import groupby_default

        base = {
            "event": None,
            "groupby": ",".join(groupby_default("view")),
            "stat": "min",
            "filter": None,
            "interactive": False,
            "paths": [],
        }
        base.update(kw)
        return SimpleNamespace(**base)

    def test_view_aggregates(self):
        out = self._main(
            self._args(
                event=["file,name,mode,cycles"],
                groupby="file,name,mode",
                stat="min,max",
            ),
            _view_df(),
        )
        self.assertEqual(out["stat"].unique().tolist(), ["min", "max"])
        self.assertEqual(
            out.columns.tolist(), ["file", "name", "mode", "stat", "cycles"]
        )

    def test_view_default_event(self):
        out = self._main(self._args(), _view_df())
        self.assertEqual(
            out.columns.tolist(),
            [
                "file",
                "name",
                "mode",
                "data.rdi",
                "stat",
                "duration_time/operations",
                "cycles/operations",
                "instructions/operations",
            ],
        )
        self.assertEqual(out["duration_time/operations"].tolist(), [10.0, 20.0])

    def test_view_expands_auto_event(self):
        out = self._main(self._args(event=["auto/operations"]), _view_df())
        self.assertEqual(
            out.columns.tolist(),
            [
                "file",
                "name",
                "mode",
                "data.rdi",
                "stat",
                "duration_time/operations",
                "cycles/operations",
                "instructions/operations",
            ],
        )

    def test_view_default_groupby_includes_config(self):
        df = _view_df()
        df["config.dcache"] = ["hot", "cold", "hot", "cold"]
        out = self._main(self._args(), df)
        self.assertEqual(
            out.columns.tolist(),
            [
                "file",
                "name",
                "mode",
                "config.dcache",
                "data.rdi",
                "stat",
                "duration_time/operations",
                "cycles/operations",
                "instructions/operations",
            ],
        )
        self.assertEqual(out["config.dcache"].tolist(), ["cold", "hot", "cold", "hot"])

    def test_view_default_event_skips_what_is_absent(self):
        out = self._main(self._args(), _df())
        self.assertEqual(
            out.columns.tolist(),
            [
                "file",
                "name",
                "mode",
                "stat",
                "duration_time",
                "cycles",
                "instructions",
            ],
        )

    def test_view_unknown_event_exits(self):
        with self.assertRaises(SystemExit):
            self._main(self._args(event=["nope"]), _view_df())

    def test_view_unusable_expression_exits(self):
        with self.assertRaises(SystemExit):
            self._main(self._args(event=["cycles/nope"]), _view_df())

    def test_present_evaluates_expression_events(self):
        df = _view_df()
        self.assertEqual(
            cli.v._present(df, ["cycles+instructions"]), ["cycles+instructions"]
        )
        self.assertEqual(cli.v._present(df, ["cycles/nope"]), [])
        self.assertEqual(cli.v._present(df, ["missing"]), [])

    def test_view_missing_context_column_exits(self):
        with self.assertRaises(SystemExit):
            self._main(
                self._args(event=["time,cycles"]), _view_df().drop(columns="time")
            )

    def test_view_accepts_a_baseline_expression(self):
        df = _view_df()
        df = pd.concat([df, df.assign(file="b", cycles=df["cycles"] * 2)])
        out = self._main(
            self._args(
                event=["file,name,cycles/'b'.cycles"],
                groupby="file",
                stat="min",
            ),
            df,
        )
        self.assertEqual(out.columns.tolist(), ["file", "stat", "cycles/'b'.cycles"])
        self.assertEqual(out["file"].tolist(), ["a", "b"])

    def test_view_expands_a_wildcard(self):
        out = self._main(self._args(event=["*"], groupby="", stat=""), _view_df())
        self.assertEqual(
            out.columns.tolist(),
            [
                "file",
                "name",
                "mode",
                "time",
                "samples",
                "duration_time",
                "cycles",
                "instructions",
                "operations",
                "data.rdi",
            ],
        )

    def test_view_expands_a_named_wildcard(self):
        out = self._main(
            self._args(event=["data*,cycles"], groupby="", stat=""), _view_df()
        )
        self.assertEqual(out.columns.tolist(), ["data.rdi", "cycles"])

    def test_view_no_groupby(self):
        out = self._main(self._args(event=["cycles"], groupby="", stat=""), _view_df())
        self.assertEqual(out.columns.tolist(), ["cycles"])
        self.assertEqual(out["cycles"].tolist(), [100.0, 200.0, 300.0, 400.0])

    def test_view_sorts_by_column(self):
        args = self._args(
            event=["file,name,mode,cycles"],
            groupby="file,name,mode",
            stat="min,max",
        )
        args.sort_by = "-cycles"
        out = self._main(args, _view_df())
        self.assertEqual(out["cycles"].tolist(), [400.0, 300.0, 200.0, 100.0])
        args.sort_by = "cycles"
        out = self._main(args, _view_df())
        self.assertEqual(out["cycles"].tolist(), [100.0, 200.0, 300.0, 400.0])

    def test_view_sort_missing_column_exits(self):
        args = self._args(event=["cycles"], stat="min")
        args.sort_by = "missing"
        with self.assertRaises(SystemExit):
            self._main(args, _view_df())

    def test_view_sort_by_parser(self):
        parser = cli.v._build_parser()
        self.assertIsNone(parser.parse_args([]).sort_by)
        self.assertEqual(parser.parse_args(["--sort-by=-cycles"]).sort_by, "-cycles")


class TestPlotCmd(unittest.TestCase):
    def test_plot_backend_config(self):
        args = SimpleNamespace(
            event=["cycles"],
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=False,
            config=None,
            unknown=["--config.backend=ascii"],
            paths=[],
        )
        with (
            patch.object(cli.p, "load", return_value=_df()),
            patch.object(cli.perf, "plot") as plot,
        ):
            cli.p.main(args)
        self.assertEqual(plot.call_args[0][6]["backend"], "ascii")

    @patch.object(cli.perf, "plot")
    @patch.object(cli.p, "load")
    def test_plot_dispatches(self, mock_load, mock_plot):
        mock_load.return_value = _df()
        args = SimpleNamespace(
            event=["cycles"],
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=False,
            config=None,
            unknown=[],
            paths=[],
        )
        cli.p.main(args)
        mock_plot.assert_called_once()

    @patch.object(cli.perf, "plot")
    @patch.object(cli.p, "load")
    def test_plot_type(self, mock_load, mock_plot):
        mock_load.return_value = _df()
        args = SimpleNamespace(
            event=None,
            groupby="file,name,mode",
            type=["bar"],
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=False,
            config=None,
            unknown=[],
            paths=[],
        )
        cli.p.main(args)
        call_args = mock_plot.call_args
        self.assertEqual(call_args[0][1], [[["bar"]]])

    @patch.object(cli.perf, "plot")
    @patch.object(cli.p, "load")
    def test_plot_expands_a_wildcard(self, mock_load, mock_plot):
        mock_load.return_value = _view_df()
        args = SimpleNamespace(
            event=["data*,cycles"],
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=False,
            config=None,
            unknown=[],
            paths=[],
        )
        cli.p.main(args)
        self.assertEqual(mock_plot.call_args[0][2], [["data.rdi"], ["cycles"]])

    @patch.object(cli.perf, "plot")
    @patch.object(cli.p, "load")
    def test_plot_expands_auto_event_per_metric(self, mock_load, mock_plot):
        mock_load.return_value = _view_df()
        args = SimpleNamespace(
            event=["auto/operations"],
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=False,
            config=None,
            unknown=[],
            paths=[],
        )
        cli.p.main(args)
        self.assertEqual(
            mock_plot.call_args[0][2],
            [
                ["duration_time/operations"],
                ["cycles/operations"],
                ["instructions/operations"],
            ],
        )

    @patch.object(cli.perf, "plot")
    @patch.object(cli.p, "load")
    def test_plot_rejects_unknown_event(self, mock_load, mock_plot):
        mock_load.return_value = _view_df()
        args = SimpleNamespace(
            event=["cycles", "nope"],
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=False,
            config=None,
            unknown=[],
            paths=[],
        )
        with self.assertRaisesRegex(SystemExit, "events not found in data"):
            cli.p.main(args)
        mock_plot.assert_not_called()

    @patch.object(cli.perf, "plot")
    @patch.object(cli.p, "load")
    def test_plot_axes_and_config_are_positional(self, mock_load, mock_plot):
        mock_load.return_value = _df()
        args = SimpleNamespace(
            event=["cycles"],
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis="instructions",
            output=None,
            interactive=False,
            config=None,
            unknown=["--config.logx=true", "--config.logy=true"],
            paths=[],
        )
        cli.p.main(args)
        call_args = mock_plot.call_args[0]
        self.assertEqual(
            call_args[3:6], (None, "instructions", ["file", "name", "mode"])
        )
        self.assertEqual(call_args[6]["logx"], True)
        self.assertEqual(call_args[6]["logy"], True)
        self.assertIsNone(call_args[7])

    @patch.object(cli.perf, "plot")
    @patch.object(cli.p, "load")
    def test_plot_xaxis_is_positional(self, mock_load, mock_plot):
        mock_load.return_value = _df()
        args = SimpleNamespace(
            event=["cycles"],
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis="time",
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=False,
            config=None,
            unknown=[],
            paths=[],
        )
        cli.p.main(args)
        self.assertEqual(mock_plot.call_args[0][3], "time")

    @patch.object(cli.perf, "plot")
    @patch.object(cli.p, "load")
    def test_plot_config_log_scale_works_without_the_flag(self, mock_load, mock_plot):
        mock_load.return_value = _df()
        args = SimpleNamespace(
            event=["cycles"],
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=False,
            config=None,
            unknown=["--config.logy=true"],
            paths=[],
        )
        cli.p.main(args)
        self.assertEqual(mock_plot.call_args[0][6]["logy"], True)
        self.assertFalse(mock_plot.call_args[0][6].get("logx", False))

    def test_plot_emits_json_for_a_result_table_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "run.txt")
            path.write_text(
                cli.v.format_table(_table_df()).to_string(index=False) + "\n",
                encoding="utf-8",
            )
            args = SimpleNamespace(
                data=[str(path)],
                event=None,
                groupby="file,name,mode",
                type=None,
                filter=None,
                plot_config={},
                xaxis=None,
                yaxis=None,
                json=True,
                logx=False,
                logy=True,
                interactive=False,
                config=None,
            )
            with patch("sys.stdout", new=io.StringIO()) as out:
                cli.p.main(args)
            records = json.loads(out.getvalue())
            self.assertGreater(len(records), 0)


class TestPipedInputDefaults(unittest.TestCase):
    def _data_seen(self, module, piped):
        seen = {}

        def fake_load(args):
            seen["data"] = args.data
            raise SystemExit("no data")

        args = SimpleNamespace(paths=[], data=None)
        with (
            patch.object(module, "stdin_is_pipe", return_value=piped),
            patch.object(module, "load", side_effect=fake_load),
        ):
            with self.assertRaises(SystemExit):
                module.main(args)
        return seen["data"]

    def test_piped_input_does_not_fall_back_to_cwd(self):
        for module in (cli.v, cli.p, cli.c2):
            with self.subTest(module=module._COMMAND):
                self.assertEqual(self._data_seen(module, True), [])

    def test_no_pipe_still_defaults_to_cwd(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            for module in (cli.v, cli.p, cli.c2):
                with self.subTest(module=module._COMMAND):
                    self.assertEqual(self._data_seen(module, False), ["."])


class TestPlotInteractive(unittest.TestCase):
    def test_plot_cmd_interactive_has_plt_defined(self):
        df = pd.DataFrame(
            {
                "file": ["a", "a"],
                "name": ["f", "f"],
                "mode": ["latency"] * 2,
                "samples": [0, 1],
                "duration_time": [1.0, 2.0],
            }
        )
        args = SimpleNamespace(
            event=None,
            groupby="file,name,mode",
            type=None,
            filter=None,
            plot_config={},
            xaxis=None,
            yaxis=None,
            output=None,
            logx=False,
            logy=False,
            interactive=True,
            config=None,
        )
        with (
            patch.object(cli.p, "load", return_value=df),
            patch.object(cli.perf, "plot") as mock_plot,
            patch.object(cli.p, "embed") as mock_embed,
            patch("matplotlib.pyplot.show"),
        ):
            cli.p.main(args)
            mock_plot.assert_called()
            mock_embed.assert_called_once()
            ns = mock_embed.call_args[0][0]
            self.assertIn("plt", ns)
            self.assertIsNotNone(ns["plt"])


class TestBenchCmd(unittest.TestCase):
    @patch.object(cli.bm, "_bench_asm")
    def test_asm_dispatch(self, mock_asm):
        args = SimpleNamespace(code="mov eax, 42", setup=None, teardown=None)
        cli.bm.main(args)
        mock_asm.assert_called_once_with(args)

    @patch.object(cli.bm, "_bench_file")
    def test_target_dispatch(self, mock_measure):
        args = SimpleNamespace(code="a.out:foo", setup=None, teardown=None)
        cli.bm.main(args)
        mock_measure.assert_called_once_with(args)


def _write_perfconfig(case, text):
    # pylint: disable-next=consider-using-with
    fh = tempfile.NamedTemporaryFile("w", suffix=".perfconfig", delete=False)
    try:
        fh.write(text)
    finally:
        fh.close()
    case.addCleanup(os.unlink, fh.name)
    return fh.name


class _PerfconfigParser:
    COMMANDS = {
        "analyze": "analyze",
        "bench": "benchmark",
        "benchmark": "benchmark",
        "compare": "compare",
        "info": "info",
        "plot": "plot",
        "profile": "profile",
        "view": "view",
    }
    MODULES = {
        "analyze": "a",
        "benchmark": "bm",
        "compare": "c2",
        "info": "i",
        "plot": "p",
        "profile": "t",
        "view": "v",
    }

    @staticmethod
    def parser(command):
        return getattr(
            cli, _PerfconfigParser.MODULES[_PerfconfigParser.COMMANDS[command]]
        )._build_parser()

    def apply(self, command, argv, text=None):
        parser = self.parser(command)
        if argv and argv[0] == command:
            argv = argv[1:]
        module = getattr(cli, self.MODULES[self.COMMANDS[command]])
        if text is None:
            return module.apply_perfconfig(parser, list(argv))
        return module.apply_perfconfig(
            parser, list(argv), config_path=_write_perfconfig(self, text)
        )


class TestLoadPerfconfig(unittest.TestCase):
    @staticmethod
    def _entries(path):
        from perf.cfg import perfconfig_entries

        return perfconfig_entries("view", path)

    def test_missing_returns_empty(self):
        path = str(Path(tempfile.mkdtemp()) / "does-not-exist.perfconfig")
        self.assertEqual(self._entries(path), {})

    def test_reads_only_own_section(self):
        path = _write_perfconfig(
            self, "[plot]\nstyle = dark_background\n\n[view]\nstat = p50\n"
        )
        self.assertEqual(self._entries(path), {"stat": "p50"})

    def test_default_section_is_not_read(self):
        path = _write_perfconfig(self, "[default]\nstat = p50\n")
        self.assertEqual(self._entries(path), {})

    def test_duplicate_option_collects_values(self):
        path = _write_perfconfig(self, "[view]\nstat=a\nstat=b\n")
        self.assertEqual(self._entries(path), {"stat": ["a", "b"]})

    def test_bad_syntax_returns_empty(self):
        self.assertEqual(self._entries(_write_perfconfig(self, "[view\nnope\n")), {})

    def test_hash_comments_are_ignored(self):
        path = _write_perfconfig(
            self,
            "# perf defaults\n[view]\n"
            "# stat = p50\n"
            "stat = min  # one row per group\n"
            "; semicolon comment\n"
            "groupby = file,name\n",
        )
        self.assertEqual(self._entries(path), {"stat": "min", "groupby": "file,name"})

    def test_empty_values_are_dropped(self):
        path = _write_perfconfig(self, "[view]\nstat =\ngroupby =\n")
        self.assertEqual(self._entries(path), {})


class TestApplyPerfconfig(_PerfconfigParser, unittest.TestCase):
    def test_no_file_returns_same_argv(self):
        argv = self.apply("plot", ["--", "data/"], "some-nonexistent@path")
        self.assertEqual(argv, ["--", "data/"])

    def test_commented_out_setting_is_not_applied(self):
        argv = self.apply(
            "bench",
            ["nop"],
            "[benchmark]\n# mode = throughput\n; backend = unroll\n",
        )
        self.assertEqual(argv, ["nop"])

    def test_inline_comment_is_stripped(self):
        argv = self.apply(
            "bench",
            ["nop"],
            "[benchmark]\nmode = latency # one call per iteration\n",
        )
        self.assertEqual(argv, ["--mode=latency", "nop"])

    def test_empty_config_returns_same_argv(self):
        argv = self.apply("plot", ["--", "data/"], "")
        self.assertEqual(argv, ["--", "data/"])

    def test_plot_style_default(self):
        from perf.cfg import perfconfig_section

        path = _write_perfconfig(self, "[plot]\nstyle=dark_background\n")
        argv = self.apply("plot", ["--", "data/"], "[plot]\nstyle=dark_background\n")
        self.assertEqual(argv, ["--", "data/"])
        self.assertEqual(perfconfig_section("plot", path)["style"], "dark_background")

    def test_cli_override_wins(self):
        argv = self.apply(
            "plot",
            ["--config.style=classic", "--", "data/"],
            "[plot]\nstyle=dark_background\n",
        )
        self.assertEqual(argv, ["--config.style=classic", "--", "data/"])

    def test_short_flag_override_wins(self):
        argv = self.apply(
            "bench",
            ["-m", "latency", "nop"],
            "[benchmark]\nmode=throughput\n",
        )
        self.assertEqual(argv, ["-m", "latency", "nop"])

    def test_analyze_event_key_is_a_column_key(self):
        argv = self.apply(
            "analyze",
            ["mov eax, 42"],
            "[analyze]\nevent = assembly-intel\n",
        )
        self.assertEqual(argv, ["--event=assembly-intel", "mov eax, 42"])

    def test_profile_event_does_not_override_the_flag(self):
        argv = self.apply(
            "profile",
            ["-e", "cycles"],
            "[profile]\nevent = branch-misses\n",
        )
        self.assertEqual(argv, ["-e", "cycles"])

    def test_bench_mode_default(self):
        argv = self.apply(
            "bench",
            ["nop"],
            "[benchmark]\nmode=throughput\n",
        )
        self.assertEqual(argv, ["--mode=throughput", "nop"])

    def test_default_section_is_ignored(self):
        argv = self.apply(
            "bench",
            ["nop"],
            "[default]\nmode=latency\n",
        )
        self.assertEqual(argv, ["nop"])

    def test_command_section_wins_over_ignored_default(self):
        argv = self.apply(
            "bench",
            ["nop"],
            "[default]\nmode=latency\n[benchmark]\nmode=throughput\n",
        )
        self.assertEqual(argv, ["--mode=throughput", "nop"])

    def test_unrelated_section_ignored(self):
        argv = self.apply(
            "bench",
            ["nop"],
            "[plot]\nstyle=dark_background\n",
        )
        self.assertEqual(argv, ["nop"])

    def test_config_dot_reads_from_plot_section(self):
        from perf.cfg import perfconfig_section

        path = _write_perfconfig(self, "[plot]\nstyle=dark_background\n")
        argv = self.apply("plot", ["--", "data/"], "[plot]\nstyle=dark_background\n")
        self.assertEqual(argv, ["--", "data/"])
        self.assertEqual(perfconfig_section("plot", path)["style"], "dark_background")

    def test_config_dot_does_not_apply_for_view(self):
        argv = self.apply(
            "view",
            ["--", "data/"],
            "[view]\nstyle=dark_background\n",
        )
        self.assertEqual(argv, ["--", "data/"])

    def test_view_group_by_default_is_applied(self):
        argv = self.apply(
            "view",
            ["--", "data/"],
            "@config = config.branch,config.dcache\n"
            "[view]\ngroup-by = file,name,mode,@config,data.*\n",
        )
        self.assertEqual(
            argv,
            [
                "--group-by=file,name,mode,config.branch,config.dcache,data.*",
                "--",
                "data/",
            ],
        )

    def test_unprefixed_config_reads_from_bench_section(self):
        from perf.cfg import benchmark_config

        path = _write_perfconfig(self, "[benchmark]\ndtlb=hot\n")
        argv = self.apply("bench", ["nop"], "[benchmark]\ndtlb=hot\n")
        self.assertEqual(argv, ["nop"])
        self.assertEqual(benchmark_config(path)["dtlb"], "hot")

    def test_unprefixed_config_reads_from_analyze_section(self):
        from perf.cfg import analyze_config

        text = "[analyze]\nmode=auto\nbackend.explore.steps=16\n"
        path = _write_perfconfig(self, text)
        argv = self.apply("analyze", ["nop"], text)
        self.assertEqual(argv, ["nop"])
        cfg = analyze_config(path)
        self.assertEqual(cfg["mode"], "auto")
        self.assertEqual(cfg["backend"]["explore"]["steps"], 16)

    def test_unprefixed_config_reads_bench_explore(self):
        from perf.cfg import benchmark_config

        text = (
            "[benchmark]\nbackend.explore.branches=128\n"
            "backend.explore.time_budget=30.0\n"
        )
        path = _write_perfconfig(self, text)
        argv = self.apply("bench", ["nop"], text)
        self.assertEqual(argv, ["nop"])
        explore = benchmark_config(path)["backend"]["explore"]
        self.assertEqual(explore["branches"], 128)
        self.assertEqual(explore["time_budget"], 30.0)

    def test_unsupported_explore_in_file_is_inert(self):
        self.assertEqual(
            self.apply("bench", ["nop"], "[benchmark]\nexplore.steps=16\n"), ["nop"]
        )
        self.assertEqual(
            self.apply("bench", ["nop"], "[benchmark]\nconfig.explore.steps=16\n"),
            ["nop"],
        )

    def test_unprefixed_config_reads_plot_section(self):
        from perf.cfg import plot_config

        text = "[plot]\nlogx=true\nfigure.figsize=[12,7]\n"
        path = _write_perfconfig(self, text)
        argv = self.apply("plot", ["--", "data/"], text)
        self.assertEqual(argv, ["--", "data/"])
        cfg = plot_config(path=path)
        self.assertIs(cfg["logx"], True)
        self.assertEqual(cfg["figure.figsize"], [12, 7])

    def test_benchmark_config_mode_is_rejected(self):
        argv = self.apply("bench", ["nop"], "[benchmark]\nmode=auto\n")
        self.assertEqual(argv, ["--mode=auto", "nop"])
        args = cli.bm.parse_target_args(cli.bm._build_parser(), argv)
        with self.assertRaises(SystemExit):
            cli.bm._require_mode_arg(args)

    def test_inserts_after_command(self):
        argv = self.apply("bench", ["sched"], "[benchmark]\nmode=throughput\n")
        self.assertEqual(argv, ["--mode=throughput", "sched"])

    def test_flows_into_plot_resolve(self):
        from perf.cfg import plot_config

        path = _write_perfconfig(self, "[plot]\nstyle=dark_background\n")
        argv = self.apply("plot", ["--", "data/"], "[plot]\nstyle=dark_background\n")
        self.assertEqual(argv, ["--", "data/"])
        self.assertEqual(plot_config(path=path)["style"], "dark_background")
        parser = self.parser("plot")
        args, unknown = parser.parse_known_args(["--config.style=classic"])
        cfg = cli.p._resolve_plot_config(args, unknown)
        self.assertEqual(cfg["style"], "classic")

    def test_boolean_config_default(self):
        from perf.cfg import plot_config

        path = _write_perfconfig(self, "[plot]\nlogx=true\n")
        argv = self.apply("plot", ["--", "data/"], "[plot]\nlogx=true\n")
        self.assertEqual(argv, ["--", "data/"])
        self.assertIs(plot_config(path=path)["logx"], True)

    def test_boolean_config_false_is_kept(self):
        from perf.cfg import plot_config

        path = _write_perfconfig(self, "[plot]\nlogx=false\n")
        argv = self.apply("plot", ["--", "data/"], "[plot]\nlogx=false\n")
        self.assertEqual(argv, ["--", "data/"])
        self.assertIs(plot_config(path=path)["logx"], False)

    def test_cli_config_wins_over_file_boolean(self):
        argv = self.apply(
            "plot",
            ["--config.logx=true", "--", "data/"],
            "[plot]\nlogx=false\n",
        )
        self.assertEqual(argv, ["--config.logx=true", "--", "data/"])


class TestLocalConfigParity(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, True)
        self._cwd = os.getcwd()
        self.addCleanup(os.chdir, self._cwd)
        os.chdir(self._tmp)
        Path(".perfconfig").write_text(
            "[benchmark]\nmode = latency\ndcache = hot\n"
            "backend.explore.steps = 12\n"
            "[analyze]\nmode = disassemble\n"
            "event = [size, assembly-intel]\n"
            "[view]\nstat = median\ngroup-by = name\nevent = [cycles]\n"
            "[plot]\nlogx = false\nbackend = ascii\nfigure.figsize = [8, 5]\n"
            "[profile]\nbuffer-size = 1024\nevent = [cycles]\nfilter = [hot]\n",
            encoding="utf-8",
        )

    def test_benchmark_cli_and_python_read_local_and_are_overridable(self):
        parser = cli.bm._build_parser()
        args = cli.bm.parse_target_args(parser, ["mov eax, 1"])
        self.assertEqual(args.config["dcache"], "hot")
        self.assertEqual(args.config["backend"]["explore"]["steps"], 12)
        cfg = perf.cfg.benchmark_config()
        self.assertEqual(cfg["dcache"], "hot")
        self.assertEqual(cfg["backend"]["explore"]["steps"], 12)

        cli_override = cli.bm.parse_target_args(
            parser,
            ["--config.dcache=cold", "--config.backend.explore.steps=2"],
        )
        self.assertEqual(cli_override.config["dcache"], "cold")
        self.assertEqual(cli_override.config["backend"]["explore"]["steps"], 2)
        py_override = perf.cfg.explore_config({"backend": {"explore": {"steps": 2}}})
        self.assertEqual(py_override["steps"], 2)
        self.assertEqual(py_override["time_budget"], 30.0)

        config_file = Path(self._tmp, "config.json")
        config_file.write_text(json.dumps({"dcache": "cold"}), encoding="utf-8")
        from_file = cli.bm.parse_target_args(parser, [f"--config={config_file}"])
        self.assertEqual(from_file.config["dcache"], "cold")
        from_file_cli = cli.bm.parse_target_args(
            parser,
            [f"--config={config_file}", "--dcache=warm"],
        )
        self.assertEqual(from_file_cli.config["dcache"], "warm")

    def test_analyze_cli_and_python_read_local_and_are_overridable(self):
        parser = cli.a._build_parser()
        args = cli.a.parse_target_args(
            parser, cli.a.apply_perfconfig(parser, ["mov eax, 1"])
        )
        self.assertEqual(args.config["mode"], "disassemble")
        self.assertEqual(perf.cfg.analyze_config()["mode"], "disassemble")
        self.assertEqual(perf.cfg.event_defaults("analyze"), ["size", "assembly-intel"])
        df = perf.analyze(target={"asm": "mov eax, 1"}, config=None)
        self.assertEqual(df.attrs["config"]["mode"], "disassemble")
        self.assertEqual(df.columns.tolist(), ["size", "assembly-intel"])

        cli_override = cli.a.parse_target_args(
            parser,
            cli.a.apply_perfconfig(parser, ["--config.mode=trace", "mov eax, 1"]),
        )
        self.assertEqual(cli_override.config["mode"], "trace")
        py_override = perf.analyze(
            target={"asm": "mov eax, 1"}, config={"mode": "trace"}
        )
        self.assertEqual(py_override.attrs["config"]["mode"], "trace")

    def test_view_plot_profile_cli_read_local_defaults(self):
        view_args = cli.v._build_parser().parse_args([])
        self.assertEqual(view_args.stat, "median")
        self.assertEqual(view_args.groupby, "name")
        self.assertEqual(perf.cfg.perfconfig_list("view", "event"), ["cycles"])

        plot_args = cli.p._build_parser().parse_args([])
        plot_cfg = perf.cfg.plot_config(None)
        self.assertIs(plot_cfg["logx"], False)
        self.assertEqual(plot_cfg["backend"], "ascii")
        self.assertEqual(plot_cfg["figure.figsize"], [8, 5])
        self.assertEqual(plot_args.groupby, ",".join(perf.cfg.groupby_default("plot")))
        resolved = cli.p._resolve_plot_config(plot_args, ["--config.logx=true"])
        self.assertEqual(resolved, {"logx": True})
        merged = perf.cfg.plot_config(resolved)
        self.assertIs(merged["logx"], True)
        self.assertEqual(merged["backend"], "ascii")

        profile_args = cli.t._build_parser().parse_args([])
        self.assertEqual(profile_args.buffer_size, 1024)
        self.assertEqual(perf.cfg.perfconfig_list("profile", "event"), ["cycles"])
        self.assertEqual(perf.cfg.perfconfig_list("profile", "filter"), ["hot"])


class TestGivenOptions(unittest.TestCase):
    def test_long_and_short(self):
        opts = cli.v._given(["-m", "latency", "--event=cycles", "--", "data/"])
        self.assertIn("m", opts)
        self.assertIn("event", opts)

    def test_nothing_past_double_dash(self):
        self.assertNotIn("event", cli.v._given(["--", "--event=cycles"]))


class TestOptionHelpers(unittest.TestCase):
    def test_known_matches_dest(self):
        from perf.cfg import _aliases as _cfg_aliases, _known as _cfg_known

        parser = _PerfconfigParser.parser("bench")
        self.assertTrue(_cfg_known(parser, "mode"))
        self.assertEqual(_cfg_aliases(parser, "mode"), {"mode", "m"})

    def test_known_only_matches_native_options(self):
        from perf.cfg import _known as _cfg_known

        self.assertFalse(_cfg_known(_PerfconfigParser.parser("bench"), "config.dcache"))
        self.assertFalse(_cfg_known(_PerfconfigParser.parser("analyze"), "data.rdi"))
        self.assertFalse(_cfg_known(_PerfconfigParser.parser("plot"), "config.style"))
        self.assertFalse(_cfg_known(_PerfconfigParser.parser("view"), "config.style"))
        self.assertFalse(_cfg_known(_PerfconfigParser.parser("compare"), "data.rdi"))
        self.assertTrue(_cfg_known(_PerfconfigParser.parser("bench"), "mode"))

    def test_known_unknown_false(self):
        from perf.cfg import _known as _cfg_known

        self.assertFalse(_cfg_known(_PerfconfigParser.parser("bench"), "nope"))

    def test_known_accepts_an_option_spelling(self):
        from perf.cfg import _known as _cfg_known

        self.assertTrue(_cfg_known(_PerfconfigParser.parser("view"), "group-by"))
        self.assertTrue(_cfg_known(_PerfconfigParser.parser("analyze"), "event"))
        self.assertTrue(_cfg_known(_PerfconfigParser.parser("bench"), "name"))
        self.assertTrue(_cfg_known(_PerfconfigParser.parser("profile"), "event"))

    def test_option_spelling_in_the_file_is_skipped_when_given(self):
        parser = _PerfconfigParser.parser("profile")
        argv = cli.t.apply_perfconfig(
            parser,
            ["-e", "cycles"],
            config_path=_write_perfconfig(self, ""),
        )
        self.assertEqual(argv, ["-e", "cycles"])

    def test_flag_only(self):
        parser = _PerfconfigParser.parser("plot")
        self.assertFalse(cli.p._flag_only(parser, "logx"))
        self.assertTrue(cli.p._flag_only(parser, "json"))
        self.assertFalse(cli.p._optional_value(parser, "json"))
        tune = cli.s._subparser(cli.s._build_parser(), "tune")
        self.assertTrue(cli.p._flag_only(tune, "dry-run"))

    def test_json_config_is_used_when_cli_is_absent(self):
        parser = cli.a._build_parser()
        argv = cli.a.apply_perfconfig(
            parser,
            ["mov eax, 42"],
            config_path=_write_perfconfig(self, "[analyze]\njson = true\n"),
        )
        self.assertEqual(argv, ["--json", "mov eax, 42"])
        args, unknown = parser.parse_known_args(argv)
        self.assertEqual(args.code, "mov eax, 42")
        self.assertTrue(args.json)
        self.assertEqual(unknown, [])

    def test_json_config_rejects_a_path(self):
        parser = cli.a._build_parser()
        with patch("sys.stderr", new=io.StringIO()):
            with self.assertRaises(SystemExit):
                cli.a.apply_perfconfig(
                    parser,
                    ["mov eax, 42"],
                    config_path=_write_perfconfig(self, "[analyze]\njson = out.json\n"),
                )

    def test_cli_json_is_not_duplicated(self):
        parser = cli.a._build_parser()
        argv = cli.a.apply_perfconfig(
            parser,
            ["--json", "mov eax, 42"],
            config_path=_write_perfconfig(self, "[analyze]\njson = true\n"),
        )
        self.assertEqual(argv, ["--json", "mov eax, 42"])

    def test_output_config_is_used_when_cli_is_absent(self):
        parser = cli.a._build_parser()
        argv = cli.a.apply_perfconfig(
            parser,
            ["mov eax, 42"],
            config_path=_write_perfconfig(self, "[analyze]\noutput = out.json\n"),
        )
        self.assertEqual(argv, ["--output=out.json", "mov eax, 42"])
        args, unknown = parser.parse_known_args(argv)
        self.assertEqual(args.code, "mov eax, 42")
        self.assertEqual(args.output, "out.json")
        self.assertEqual(unknown, [])

    def test_system_profile_overrides_are_ignored_for_info(self):
        parser = cli.s._build_parser()
        path = _write_perfconfig(
            self, "[system]\nprofile.aslr = true\nprofile.turbo = false\n"
        )
        info = cli.s.apply_perfconfig(parser, ["info"], config_path=path)
        status = cli.s.apply_perfconfig(parser, ["status"], config_path=path)
        tune = cli.s.apply_perfconfig(parser, ["tune", "--dry-run"], config_path=path)
        self.assertNotIn("--profile.aslr=true", info)
        self.assertIn("--profile.aslr=true", status)
        self.assertIn("--profile.aslr=true", tune)

    def test_truthy(self):
        self.assertTrue(cli.p._truthy("ON"))
        self.assertFalse(cli.p._truthy("off"))
        self.assertIsNone(cli.p._truthy("sometimes"))


class TestSystemInfo(unittest.TestCase):
    def test_system_info_cpu_lists_topology(self):
        listing = pd.DataFrame(
            {
                "cpu": [0],
                "arch": ["x86_64"],
            }
        )
        with patch.object(cli.perf.system, "info", return_value=listing):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(
                    SimpleNamespace(
                        command="info",
                        event=None,
                        json=False,
                        interactive=False,
                    )
                )
        out = buf.getvalue()
        self.assertIn("x86_64", out)

    def test_system_info_without_flag(self):
        listing = pd.DataFrame(
            {
                "cpu": [0],
                "arch": ["x86_64"],
            }
        )
        with patch.object(cli.perf.system, "info", return_value=listing):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(
                    SimpleNamespace(
                        command="info",
                        event=None,
                        json=False,
                        interactive=False,
                    )
                )
        self.assertIn("x86_64", buf.getvalue())

    def test_benchmark_list_filters_by_regex(self):
        listing = pd.DataFrame(
            {
                "kind": ["label", "func", "func"],
                "begin": [1, 2, 3],
                "end": [1, 10, 20],
                "size": [1, 8, 17],
                "name": ["hot", "foo", "bar"],
            }
        )
        with (
            patch.object(cli.perf.elf, "metadata", return_value=listing),
            patch.object(cli.bm.Path, "exists", return_value=True),
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.bm._list_targets(
                    SimpleNamespace(
                        code="a.out:fo",
                        file="a.out",
                        target="fo",
                        asm=None,
                        event=None,
                        json=False,
                        interactive=False,
                    )
                )
        out = buf.getvalue()
        self.assertIn("foo", out)
        self.assertNotIn("bar", out)
        self.assertNotIn("hot", out)


class TestSystemTune(unittest.TestCase):
    def args(self, **kwargs):
        values = {
            "command": "tune",
            "profile": None,
            "profile_overrides": None,
            "dry_run": True,
            "user": False,
            "json": False,
            "interactive": False,
            "event": None,
            "cpu": False,
        }
        values.update(kwargs)
        return SimpleNamespace(**values)

    def status_df(self, profile=None, **kwargs):
        df = pd.DataFrame(
            {
                "setting": ["governor"],
                "path": ["/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor"],
                "status": ["performance"],
            }
        )
        if profile is not None:
            df.attrs["profile"] = profile
        for key, value in kwargs.items():
            df.attrs[key] = value
        return df

    def test_parser_accepts_profile_and_dry_run(self):
        parser = cli.s._build_parser()
        args = parser.parse_args(["tune", "--profile=latency", "--dry-run", "--json"])
        self.assertEqual(args.command, "tune")
        self.assertEqual(args.profile, "latency")
        self.assertTrue(args.dry_run)
        self.assertTrue(args.json)

    def test_parser_accepts_user_for_tune_and_status(self):
        parser = cli.s._build_parser()
        args = parser.parse_args(["tune", "--user"])
        self.assertEqual(args.command, "tune")
        self.assertTrue(args.user)
        args = parser.parse_args(["tune", "--user", "--dry-run"])
        self.assertTrue(args.user)
        self.assertTrue(args.dry_run)
        args = parser.parse_args(["status", "--user"])
        self.assertEqual(args.command, "status")
        self.assertTrue(args.user)

    def test_system_test_forwards_cpu_options(self):
        with (
            patch.object(cli.s, "_system_test_script", return_value=Path("/bin/true")),
            patch.object(cli.s, "perfconfig_scalar", return_value=None),
            patch.object(
                cli.s.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=0),
            ) as run,
        ):
            with self.assertRaises(SystemExit) as error:
                cli.s._run_test(["--cpu", "0", "--cpu", "0,1,2"])
        self.assertEqual(error.exception.code, 0)
        self.assertEqual(
            run.call_args.args[0],
            ["/bin/true", "--cpu", "0", "--cpu", "0,1,2"],
        )

    def test_tune_user_passes_user(self):
        df = pd.DataFrame(
            {
                "setting": ["aslr"],
                "path": ["/proc/sys/kernel/randomize_va_space"],
                "before": ["on"],
                "after": ["on"],
                "status": ["planned"],
            }
        )
        with patch.object(cli.perf.system, "tune", return_value=df) as tune:
            with patch("sys.stdout", new=io.StringIO()):
                cli.s.main(self.args(user=True))
        tune.assert_called_once_with(
            profile=None, overrides=None, dry_run=True, user=True
        )

    def test_status_user_passes_user(self):
        with patch.object(
            cli.perf.system, "status", return_value=self.status_df()
        ) as status:
            with patch("sys.stdout", new=io.StringIO()):
                cli.s.main(self.args(command="status", user=True))
        status.assert_called_once_with(profile=None, overrides=None, user=True)

    def test_status_command_accepts_profile_without_applying(self):
        parser = cli.s._build_parser()
        args = parser.parse_args(["status", "--profile=latency", "--json"])
        self.assertEqual(args.command, "status")
        self.assertEqual(args.profile, "latency")
        self.assertTrue(args.json)
        self.assertFalse(hasattr(args, "dry_run"))
        self.assertFalse(hasattr(args, "reset"))

    def test_status_rejects_apply_options(self):
        parser = cli.s._build_parser()
        for argv in (
            ["status", "--dry-run"],
            ["status", "--reset"],
            ["status", "--status"],
        ):
            with self.subTest(argv=argv):
                with patch("sys.stderr", new=io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args(argv)

    def test_tune_rejects_status_options(self):
        parser = cli.s._build_parser()
        for argv in (["tune", "--status"], ["tune", "--reset"]):
            with self.subTest(argv=argv):
                with patch("sys.stderr", new=io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args(argv)

    def test_info_rejects_tune_options(self):
        parser = cli.s._build_parser()
        for argv in (
            ["info", "--profile=latency"],
            ["info", "--dry-run"],
            ["info", "--reset"],
            ["info", "--status"],
            ["info", "--profile.aslr=true"],
        ):
            with self.subTest(argv=argv):
                with patch("sys.stderr", new=io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args(argv)

    def test_tune_rejects_info_options(self):
        parser = cli.s._build_parser()
        for argv in (
            ["tune", "--cpu"],
            ["tune", "-e", "cpu"],
            ["tune", "--event=cpu"],
        ):
            with self.subTest(argv=argv):
                with patch("sys.stderr", new=io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args(argv)

    def test_each_subcommand_help_lists_only_its_options(self):
        parser = cli.s._build_parser()
        info_opts = {
            o
            for action in cli.s._subparser(parser, "info")._actions
            for o in action.option_strings
        }
        status_opts = {
            o
            for action in cli.s._subparser(parser, "status")._actions
            for o in action.option_strings
        }
        tune_opts = {
            o
            for action in cli.s._subparser(parser, "tune")._actions
            for o in action.option_strings
        }
        self.assertNotIn("--cpu", info_opts)
        self.assertIn("--event", info_opts)
        self.assertNotIn("--profile", info_opts)
        self.assertNotIn("--dry-run", info_opts)
        self.assertNotIn("--reset", info_opts)
        self.assertNotIn("--status", info_opts)
        self.assertIn("--profile", status_opts)
        self.assertIn("--json", status_opts)
        self.assertIn("-i", status_opts)
        self.assertNotIn("--dry-run", status_opts)
        self.assertNotIn("--reset", status_opts)
        self.assertNotIn("--status", status_opts)
        self.assertIn("--profile", tune_opts)
        self.assertIn("--dry-run", tune_opts)
        self.assertIn("--json", tune_opts)
        self.assertNotIn("--reset", tune_opts)
        self.assertNotIn("--status", tune_opts)
        self.assertNotIn("--cpu", tune_opts)
        self.assertNotIn("--event", tune_opts)
        self.assertIsNotNone(cli.s._subparser(parser, "status"))
        self.assertIsNone(cli.s._subparser(parser, "reset"))

    def test_perfconfig_options_are_scoped_per_subcommand(self):
        parser = cli.s._build_parser()
        path = _write_perfconfig(
            self,
            "[system]\nevent = cpu\nprofile = latency\n"
            "profile.aslr = true\ndry-run = true\njson = true\n",
        )
        info = cli.s.apply_perfconfig(parser, ["info"], config_path=path)
        self.assertIn("--event=cpu", info)
        self.assertIn("--json", info)
        self.assertNotIn("--profile=latency", info)
        self.assertNotIn("--profile.aslr=true", info)
        self.assertNotIn("--dry-run", info)
        tune = cli.s.apply_perfconfig(parser, ["tune"], config_path=path)
        self.assertIn("--profile=latency", tune)
        self.assertIn("--profile.aslr=true", tune)
        self.assertIn("--dry-run", tune)
        self.assertIn("--json", tune)
        self.assertNotIn("--event=cpu", tune)
        self.assertNotIn("--cpu", tune)
        status = cli.s.apply_perfconfig(parser, ["status"], config_path=path)
        self.assertIn("--profile=latency", status)
        self.assertIn("--profile.aslr=true", status)
        self.assertIn("--json", status)
        self.assertNotIn("--dry-run", status)
        self.assertNotIn("--event=cpu", status)
        self.assertNotIn("--cpu", status)

    def test_bare_tune_is_allowed(self):
        parser = cli.s._build_parser()
        for argv in (
            ["tune"],
            ["tune", "--profile=latency"],
            ["tune", "--dry-run"],
        ):
            self.assertEqual(parser.parse_args(argv).command, "tune")

    def test_bare_status_is_allowed(self):
        parser = cli.s._build_parser()
        for argv in (
            ["status"],
            ["status", "--profile=latency"],
            ["status", "--json"],
        ):
            self.assertEqual(parser.parse_args(argv).command, "status")

    def test_profile_default_is_unknown(self):
        with self.assertRaises(ValueError) as ex:
            cli.perf.system.tune(profile="default")
        self.assertIn("unknown profile 'default'", str(ex.exception))
        with self.assertRaises(ValueError) as ex:
            cli.perf.system.status(profile="default")
        self.assertIn("unknown profile 'default'", str(ex.exception))

    def test_bare_tune_applies_the_performance_profile(self):
        df = pd.DataFrame(
            {
                "setting": ["aslr"],
                "path": ["/proc/sys/kernel/randomize_va_space"],
                "before": ["on"],
                "after": ["off"],
            }
        )
        with patch.object(cli.perf.system, "tune", return_value=df) as tune:
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(self.args(dry_run=False))
        tune.assert_called_once_with(
            profile=None,
            overrides=None,
            dry_run=False,
            user=False,
        )
        self.assertIn("aslr", buf.getvalue())

    def test_profile_overrides_are_collected(self):
        parser = cli.s._build_parser()
        overrides, rest = cli.s.profile_overrides(
            parser,
            ["--profile.aslr=true", "--profile.swappiness=0", "nope"],
        )
        self.assertEqual(overrides, {"aslr": True, "swappiness": 0})
        self.assertEqual(rest, ["nope"])

    def test_profile_override_needs_a_value(self):
        parser = cli.s._build_parser()
        with self.assertRaises(SystemExit):
            cli.s.profile_overrides(parser, ["--profile.aslr"])

    def test_status_prints_a_table(self):
        with patch.object(
            cli.perf.system, "status", return_value=self.status_df()
        ) as status:
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(
                    self.args(
                        command="status",
                        profile="latency",
                        profile_overrides={"aslr": False},
                    )
                )
        status.assert_called_once_with(
            profile="latency",
            overrides={"aslr": False},
            user=False,
        )
        out = buf.getvalue()
        self.assertIn("setting", out)
        self.assertIn("governor", out)
        self.assertIn("performance", out)
        self.assertNotIn("tuned", out)
        self.assertNotIn("before", out)
        self.assertNotIn("after", out)

    def test_status_emits_the_current_profile(self):
        profile = {"aslr": 0, "governor": "performance"}
        with patch.object(
            cli.perf.system,
            "status",
            return_value=self.status_df(profile=profile),
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(self.args(command="status", json=True))
        out = buf.getvalue()
        self.assertIn('"aslr": 0', out)
        self.assertIn('"governor": "performance"', out)
        self.assertNotIn('"setting"', out)

    def test_status_emits_the_resolved_profile_when_requested(self):
        with (
            patch.object(
                cli.perf.system,
                "status",
                return_value=self.status_df(profile={"aslr": 0}),
            ),
            patch.object(
                cli.s,
                "resolve_profile",
                return_value={"aslr": True},
            ) as resolve,
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(
                    self.args(
                        command="status",
                        profile="latency",
                        profile_overrides={"aslr": True},
                        json=True,
                    )
                )
        resolve.assert_called_once_with("latency", {"aslr": True})
        self.assertIn('"aslr": true', buf.getvalue())

    def test_status_writes_the_json_profile_to_stdout(self):
        profile = {"aslr": 0, "governor": "performance"}
        buf = io.StringIO()
        with patch.object(
            cli.perf.system,
            "status",
            return_value=self.status_df(profile=profile),
        ):
            with patch("sys.stdout", buf):
                cli.s.main(self.args(command="status", json=True))
        self.assertEqual(json.loads(buf.getvalue()), profile)

    def test_status_json_falls_back_to_records_without_a_profile(self):
        with patch.object(cli.perf.system, "status", return_value=self.status_df()):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(self.args(command="status", json=True))
        self.assertIn('"setting": "governor"', buf.getvalue())
        self.assertIn('"status": "performance"', buf.getvalue())

    def test_status_reports_unknown_profile(self):
        with patch.object(
            cli.perf.system,
            "status",
            side_effect=ValueError("unknown profile 'nope'"),
        ):
            with self.assertRaises(SystemExit) as ex:
                cli.s.main(self.args(command="status", profile="nope"))
        self.assertEqual(str(ex.exception), "unknown profile 'nope'")

    def test_bare_status_checks_the_performance_profile(self):
        with patch.object(tune_mod, "_status", return_value=self.status_df()) as status:
            out = cli.perf.system.status()
        status.assert_called_once_with(
            profile="performance", overrides=None, user=False
        )
        self.assertEqual(
            list(out.columns),
            ["setting", "path", "status"],
        )

    def test_system_status_rejects_the_default_profile(self):
        with self.assertRaises(ValueError) as ex:
            cli.perf.system.status(profile="default")
        self.assertIn("unknown profile 'default'", str(ex.exception))

    def test_tune_prints_a_table(self):
        df = pd.DataFrame(
            {
                "setting": ["aslr"],
                "path": ["/proc/sys/kernel/randomize_va_space"],
                "before": ["on"],
                "after": ["off"],
                "status": ["planned"],
            }
        )
        with patch.object(cli.perf.system, "tune", return_value=df) as tune:
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(
                    self.args(
                        profile="latency",
                        profile_overrides={"aslr": False},
                    )
                )
        tune.assert_called_once_with(
            profile="latency",
            overrides={"aslr": False},
            dry_run=True,
            user=False,
        )
        out = buf.getvalue()
        self.assertIn("setting", out)
        self.assertIn("aslr", out)
        self.assertIn("planned", out)

    def test_tune_emits_json(self):
        df = pd.DataFrame(
            {
                "setting": ["aslr"],
                "path": ["/proc/sys/kernel/randomize_va_space"],
                "before": ["on"],
                "after": ["off"],
                "status": ["planned"],
            }
        )
        with patch.object(cli.perf.system, "tune", return_value=df):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(self.args(profile="latency", json=True))
        self.assertIn('"setting": "aslr"', buf.getvalue())
        self.assertIn('"after": "off"', buf.getvalue())

    def test_tune_reports_unknown_profile(self):
        with patch.object(
            cli.perf.system,
            "tune",
            side_effect=ValueError("unknown profile 'nope'"),
        ):
            with self.assertRaises(SystemExit) as ex:
                cli.s.main(self.args(profile="nope"))
        self.assertEqual(str(ex.exception), "unknown profile 'nope'")

    def test_tune_reports_denied_status_without_raising(self):
        df = pd.DataFrame(
            {
                "setting": ["aslr"],
                "path": ["/proc/sys/kernel/randomize_va_space"],
                "before": ["on"],
                "after": ["off"],
                "status": ["denied"],
            }
        )
        with patch.object(cli.perf.system, "tune", return_value=df):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(self.args(dry_run=False))
        self.assertIn("denied", buf.getvalue())

    def test_tune_reports_failed_status_without_raising(self):
        df = pd.DataFrame(
            {
                "setting": ["irq_affinity"],
                "path": ["/proc/irq/default_smp_affinity"],
                "before": ["off"],
                "after": ["on"],
                "status": ["failed"],
            }
        )
        with patch.object(cli.perf.system, "tune", return_value=df):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.s.main(self.args(dry_run=False))
        self.assertIn("failed", buf.getvalue())

    def test_system_tune_applies_the_performance_profile(self):
        df = pd.DataFrame(
            {
                "setting": ["aslr", "governor"],
                "path": ["p1", "p2"],
                "before": ["on", ""],
                "after": ["off", "performance"],
                "status": ["planned", "unavailable"],
            }
        )
        with patch.object(tune_mod, "_tune", return_value=df) as tune:
            out = cli.perf.system.tune()
        tune.assert_called_once_with(
            profile="performance", overrides=None, dry_run=False, user=False
        )
        self.assertEqual(list(out.columns), ["setting", "path", "before", "after"])
        self.assertEqual(out["after"].tolist(), ["off", "performance"])

    def test_system_tune_rejects_the_default_profile(self):
        with self.assertRaises(ValueError) as ex:
            cli.perf.system.tune(profile="default")
        self.assertIn("unknown profile 'default'", str(ex.exception))

    def test_system_status_is_exported(self):
        self.assertTrue(callable(cli.perf.system.status))
        self.assertFalse(hasattr(cli.perf.system, "reset"))

    def test_dry_run_without_profile_plans_the_performance_profile(self):
        df = pd.DataFrame(
            {
                "setting": ["aslr"],
                "path": ["/proc/sys/kernel/randomize_va_space"],
                "before": ["on"],
                "after": ["on"],
                "status": ["planned"],
            }
        )
        with patch.object(cli.perf.system, "tune", return_value=df) as tune:
            with patch("sys.stdout", new=io.StringIO()):
                cli.s.main(self.args())
        self.assertEqual(
            tune.call_args.kwargs,
            {"profile": None, "overrides": None, "dry_run": True, "user": False},
        )

    def test_sudo_command_preserves_user_perf_install(self):
        with (
            patch.object(cli.s.os, "geteuid", return_value=1000),
            patch.object(cli.s.shutil, "which", return_value="/usr/bin/sudo"),
        ):
            command = cli.s.sudo_command(["tune", "--profile=latency"])
        self.assertEqual(command[0], "/usr/bin/sudo")
        self.assertEqual(command[1], "env")
        self.assertTrue(command[2].startswith("PYTHONPATH="))
        self.assertIn(
            str(Path(cli.s.perf.__file__).resolve().parent.parent), command[2]
        )
        self.assertEqual(command[3], cli.s.sys.executable)
        self.assertEqual(Path(command[4]).name, "perf-system")
        self.assertEqual(command[5:], ["tune", "--profile=latency"])

    def test_sudo_command_is_skipped_as_root(self):
        with patch.object(cli.s.os, "geteuid", return_value=0):
            self.assertIsNone(cli.s.sudo_command(["tune"]))

    def test_sudo_command_is_skipped_without_sudo(self):
        with (
            patch.object(cli.s.os, "geteuid", return_value=1000),
            patch.object(cli.s.shutil, "which", return_value=None),
        ):
            self.assertIsNone(cli.s.sudo_command(["tune"]))


class TestBenchAsmCmdMeasure(unittest.TestCase):
    @patch.object(cli.bm, "_print_result")
    @patch.object(cli.perf, "benchmark")
    def test_backend_defaults_to_loop(self, mock_bench, mock_output):
        mock_bench.return_value = pd.DataFrame(
            {"duration_time": [1.0]}, index=pd.Index([0])
        )
        hot = {
            "dcache": "hot",
            "icache": "hot",
            "dtlb": "hot",
            "itlb": "hot",
        }
        base = {
            "asm": "nop",
            "name": None,
            "event": None,
            "config": hot,
            "config_explicit": (),
            "data": None,
            "setup": None,
            "teardown": None,
            "interactive": False,
            "topdown": False,
        }
        for mode in (["latency"], ["throughput"], ["latency", "throughput"]):
            cli.bm._bench_asm(SimpleNamespace(mode=mode, backend=None, **base))
            self.assertIsNone(mock_bench.call_args.kwargs["backend"])

        cli.bm._bench_asm(SimpleNamespace(mode=["latency"], backend="loop", **base))
        self.assertEqual(mock_bench.call_args.kwargs["backend"], "loop")

        cli.bm._bench_asm(SimpleNamespace(mode=["latency"], backend="unroll", **base))
        self.assertEqual(mock_bench.call_args.kwargs["backend"], "unroll")

    @patch.object(cli.bm, "_print_result")
    @patch.object(cli.perf, "benchmark")
    def test_cache_state_does_not_switch_backend(self, mock_bench, mock_output):
        mock_bench.return_value = pd.DataFrame(
            {"duration_time": [1.0]}, index=pd.Index([0])
        )
        base = {
            "asm": "nop",
            "name": None,
            "event": None,
            "config_explicit": (),
            "data": None,
            "setup": None,
            "teardown": None,
            "backend": None,
            "interactive": False,
            "topdown": False,
        }
        cli.bm._bench_asm(
            SimpleNamespace(
                mode=["latency"],
                config={
                    "dcache": ["hot", "warm", "cool", "cold"],
                    "icache": "hot",
                    "dtlb": "hot",
                    "itlb": "hot",
                },
                **base,
            )
        )
        self.assertIsNone(mock_bench.call_args.kwargs["backend"])
        self.assertNotIn("auto_backend", mock_bench.call_args.kwargs)

        cli.bm._bench_asm(
            SimpleNamespace(
                mode=["latency"],
                config={
                    "backend": {"latency": "unroll"},
                    "dcache": "cold",
                    "icache": "hot",
                    "dtlb": "hot",
                    "itlb": "hot",
                },
                **base,
            )
        )
        self.assertIsNone(mock_bench.call_args.kwargs["backend"])
        self.assertNotIn("auto_backend", mock_bench.call_args.kwargs)

    @patch.object(cli.bm, "_print_result")
    @patch.object(cli.perf, "benchmark")
    def test_output_called(self, mock_bench, mock_output):
        mock_bench.return_value = pd.DataFrame({"duration_time": [1.0], "samples": [0]})
        args = SimpleNamespace(
            mode=["latency"],
            asm="nop",
            name=None,
            event=None,
            config={},
            data=None,
            setup=None,
            teardown=None,
            backend=None,
            interactive=False,
            topdown=False,
        )
        cli.bm._bench_asm(args)
        mock_output.assert_called_once()


class TestRegexBasics(unittest.TestCase):
    def test_baseline_re_matches_simple(self):
        m = cli.v._BASELINE_RE.match("'foo'.bar")
        self.assertIsNotNone(m)
        self.assertEqual(m.group("key"), "foo")
        self.assertEqual(m.group("metric"), "bar")

    def test_baseline_re_no_match_without_quotes(self):
        m = cli.v._BASELINE_RE.match("foo.bar")
        self.assertIsNone(m)

    def test_baseline_re_metric_with_hyphens(self):
        m = cli.v._BASELINE_RE.match("'g'.my-metric")
        self.assertIsNotNone(m)
        self.assertEqual(m.group("metric"), "my-metric")


class TestTableToDf(unittest.TestCase):
    def _text(self):
        return cli.v.format_table(_table_df()).to_string(index=False)

    def test_round_trip_columns(self):
        parsed = cli.v.table_to_df(self._text())
        self.assertEqual(parsed.columns.tolist(), _table_df().columns.tolist())

    def test_multi_token_name_cells(self):
        parsed = cli.v.table_to_df(self._text())
        self.assertEqual(parsed["name"].tolist(), ["mov r11, rax"] * 2)

    def test_string_columns_preserved(self):
        parsed = cli.v.table_to_df(self._text())
        self.assertEqual(parsed["mode"].tolist(), ["latency"] * 2)
        self.assertEqual(
            parsed["config.branch"].tolist(),
            ["unpredictable", "as-is"],
        )
        self.assertFalse(pd.api.types.is_numeric_dtype(parsed["config.branch"]))

    def test_blank_file_cells(self):
        parsed = cli.v.table_to_df(self._text())
        self.assertTrue(parsed["file"].isna().all())

    def test_duration_denormalized(self):
        parsed = cli.v.table_to_df(self._text())
        self.assertTrue(pd.api.types.is_numeric_dtype(parsed["duration_time"]))
        self.assertAlmostEqual(parsed["duration_time"].iloc[0], 1.5, places=12)
        self.assertAlmostEqual(parsed["duration_time"].iloc[1], 2250.0, places=9)

    def test_numeric_columns_promoted(self):
        parsed = cli.v.table_to_df(self._text())
        self.assertTrue(pd.api.types.is_numeric_dtype(parsed["cycles"]))
        self.assertTrue(pd.api.types.is_numeric_dtype(parsed["operations"]))
        self.assertIn("duration_time", cli.v.metric_columns(parsed))
        self.assertIn("cycles", cli.v.metric_columns(parsed))
        self.assertNotIn("config.branch", cli.v.metric_columns(parsed))

    def test_empty_text(self):
        self.assertTrue(cli.v.table_to_df("").empty)
        self.assertTrue(cli.v.table_to_df("   \n  \n").empty)

    def test_header_only_rejected(self):
        with self.assertRaises(ValueError):
            cli.v.table_to_df("file name mode")

    def test_garbage_rejected(self):
        with self.assertRaises(ValueError):
            cli.v.table_to_df("not a perf table at all")

    def test_blank_data_rows_preserved(self):
        text = self._text().splitlines()
        parsed = cli.v.table_to_df("\n".join(text[:1] + ["   " * 4, *text[1:]]))
        self.assertEqual(len(parsed), len(text))
        self.assertTrue(parsed.iloc[0].isna().all())

    def test_all_blank_rows_return_nan(self):
        text = self._text().splitlines()
        parsed = cli.v.table_to_df("\n".join(text[:1] + ["   " * 4] * 2))
        self.assertEqual(len(parsed), 2)
        self.assertTrue(parsed.isna().all().all())

    def test_wide_config_table_keeps_mode_and_first_column(self):
        text = (
            "         file name    mode config.backend.loop.probes "
            "config.backend.loop.runs config.backend.loop.target config.branch\n"
            "fizz@33dfaf84 func latency                       3.00 "
            "                   10.00                       0.01   predictable\n"
        )
        parsed = cli.v.table_to_df(text)
        self.assertEqual(parsed["file"].tolist(), ["fizz@33dfaf84"])
        self.assertEqual(parsed["mode"].tolist(), ["latency"])

    def test_wide_cells_parsed(self):
        df = _table_df().copy()
        df["name"] = [
            "sub rsp, 8 and rsp, r15",
            "mov  r11, rax and rsp, r15 xor rax, rax",
        ]
        parsed = cli.v.table_to_df(cli.v.format_table(df).to_string(index=False))
        self.assertEqual(parsed["name"].tolist(), df["name"].tolist())


class TestLoadFromStdin(unittest.TestCase):
    def test_envelope_json(self):
        env = _record_envelope(_env_df())
        raw = json.dumps(env)
        buf = io.StringIO(raw)
        args = SimpleNamespace(data=None)
        with patch.object(sys, "stdin", buf):
            with patch.object(
                sys.stdin,
                "isatty",
                return_value=False,
            ):
                loaded = cli.v.load(args)
        self.assertEqual(len(loaded), 2)

    def test_plain_records_loaded(self):
        records = [
            {"cycles": 10, "name": "a"},
            {"cycles": 20, "name": "b"},
        ]
        raw = json.dumps(records)
        buf = io.StringIO(raw)
        args = SimpleNamespace(data=None)
        with patch.object(sys, "stdin", buf):
            with patch.object(
                sys.stdin,
                "isatty",
                return_value=False,
            ):
                loaded = cli.v.load(args)
        self.assertEqual(loaded["name"].tolist(), ["a", "b"])
        self.assertEqual(loaded["cycles"].tolist(), [10, 20])

    def test_bench_table(self):
        raw = cli.v.format_table(_table_df()).to_string(index=False)
        buf = io.StringIO(raw)
        args = SimpleNamespace(data=None)
        with patch.object(sys, "stdin", buf):
            with patch.object(
                sys.stdin,
                "isatty",
                return_value=False,
            ):
                loaded = cli.v.load(args)
        self.assertEqual(loaded["name"].tolist(), ["mov r11, rax"] * 2)
        self.assertTrue(pd.api.types.is_numeric_dtype(loaded["duration_time"]))
        self.assertAlmostEqual(loaded["duration_time"].iloc[0], 1.5, places=12)

    def test_garbage_stdin_rejected(self):
        buf = io.StringIO("definitely not a table")
        args = SimpleNamespace(data=None)
        with patch.object(sys, "stdin", buf):
            with patch.object(
                sys.stdin,
                "isatty",
                return_value=False,
            ):
                with self.assertRaises(SystemExit):
                    cli.v.load(args)

    def test_empty_stdin_no_data_raises(self):
        buf = io.StringIO("")
        args = SimpleNamespace(data=None)
        with patch.object(sys, "stdin", buf):
            with patch.object(
                sys.stdin,
                "isatty",
                return_value=False,
            ):
                with self.assertRaises(SystemExit):
                    cli.v.load(args)


class TestParseQuotedAndEscapedValues(unittest.TestCase):
    @staticmethod
    def _bench_parser():
        return cli.bm._build_parser()

    def _parse(self, *extra):
        return cli.bm.parse_target_args(self._bench_parser(), list(extra))

    def test_unknown_arg_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse("--bogus=1")

    def test_no_args_is_valid(self):
        args = self._parse()
        self.assertIsNone(args.data)
        self.assertIsInstance(args.config, dict)

    def test_data_file_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"reg": {"rdi": 42}}, f)
            f.flush()
            args = self._parse("--data", f.name)
        os.unlink(f.name)
        self.assertEqual(
            args.data,
            {"reg": {"rdi": 42}, "mem": {}},
        )

    def test_empty_data_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("{}")
            f.flush()
            args = self._parse("--data", f.name)
        os.unlink(f.name)
        self.assertIsNone(args.data)

    def test_invalid_json_data(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("not json")
            f.flush()
            with self.assertRaises(SystemExit):
                self._parse("--data", f.name)
        os.unlink(f.name)

    def test_invalid_json_string_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse("--data", "not json")

    def test_missing_config_file_rejected(self):
        with self.assertRaises(SystemExit):
            self._parse("--config", "/nonexistent/perf-config.json")

    def test_non_object_config_file_rejected(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("[1, 2, 3]")
            f.flush()
            with self.assertRaises(SystemExit):
                self._parse("--config", f.name)
        os.unlink(f.name)


class TestGlobalCaches(unittest.TestCase):
    def test_freq_cache_respected(self):
        from perf.sys import _cpu_freq

        first = _cpu_freq()
        self.assertEqual(_cpu_freq(), first)
        self.assertEqual(_cpu_freq.cache_info().hits >= 0, True)

    def test_cpuinfo_cache_respected(self):
        from perf.sys import _cpuinfo

        first = _cpuinfo()
        second = _cpuinfo()
        self.assertIs(first, second)


class TestLoadWalksDirectories(unittest.TestCase):
    def test_walks_subdirs_for_json(self):
        env = _record_envelope(_env_df())
        with tempfile.TemporaryDirectory() as tmp:
            subdir = Path(tmp, "sub")
            subdir.mkdir()
            subdir.joinpath("x.json").write_text(json.dumps(env), encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(len(loaded), 2)

    def test_finds_perf_data_files(self):
        env = _record_envelope(_env_df())
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "perf.data.abc")
            p.write_text(json.dumps(env), encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
            self.assertIsNotNone(loaded)

    def test_finds_dot_data_files(self):
        env = _record_envelope(_env_df())
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "run1.data")
            p.write_text(json.dumps(env), encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
            self.assertIsNotNone(loaded)
            self.assertEqual(len(loaded), 2)


def _binary_with_labels(tmp):
    src = os.path.join(tmp, "cmds.c")
    exe = os.path.join(tmp, "cmds")
    with open(src, "w", encoding="utf-8") as fh:
        fh.write(
            '#include "perf/perf.h"\n'
            "int add42(int x){return x+42;}\n"
            "const char* fizz_buzz(int n){\n"
            '  if(n%15==0) return "FizzBuzz";\n'
            '  else if(n%3==0) return "Fizz";\n'
            '  else if(n%5==0) return "Buzz";\n'
            '  else return "Unknown";\n'
            "}\n"
            "int hot(int n){\n"
            "  PERF_LABEL(hot_begin);\n"
            "  int s=0;\n"
            "  for(int i=0;i<n;++i) s+=i;\n"
            "  PERF_LABEL(hot_end);\n"
            "  return s;\n"
            "}\n"
            "int main(){return 0;}\n"
        )
    repo = Path(__file__).resolve().parent.parent
    r = subprocess.run(
        ["g++", "-O2", f"-I{repo}/lib", "-o", exe, src],
        capture_output=True,
        check=False,
    )
    if r.returncode != 0 or not os.path.exists(exe):
        return None
    return exe


_ARGV_SOURCE = r"""
volatile unsigned long args_sink;
unsigned long args_rec[8];

__attribute__((noinline)) long record_args(int argc, char **argv, char **envp) {
  unsigned long *mark = args_rec;
  mark[0] = (unsigned long)argc;
  mark[1] = (unsigned long)argv;
  mark[2] = (unsigned long)envp;
  mark[3] = (unsigned long)argv[0];
  mark[4] = (unsigned long)(argc > 1 ? argv[1] : 0);
  mark[5] = (unsigned long)(argc > 2 ? argv[2] : 0);
  mark[6] = (unsigned long)(envp ? envp[0] : 0);
  mark[7] = (unsigned long)(envp && envp[0] && envp[1] ? envp[1] : 0);
  args_sink = mark[0];
  return mark[0];
}

int main(int argc, char **argv, char **envp) {
  return (int)record_args(argc, argv, envp);
}

volatile unsigned long deep_sink;

__attribute__((noinline)) long deep_frame(int argc, char **argv, char **envp) {
  volatile char pad[8192];
  for (int i = 0; i < 8192; i++) {
    pad[i] = (char)i;
  }
  deep_sink = (unsigned char)pad[argc];
  return record_args(argc, argv, envp);
}
"""


def _binary_with_argv(tmp):
    if shutil.which("gcc") is None:
        return None
    src = os.path.join(tmp, "argv.c")
    exe = os.path.join(tmp, "argv")
    with open(src, "w", encoding="utf-8") as fh:
        fh.write(_ARGV_SOURCE)
    r = subprocess.run(
        ["gcc", "-O2", "-fPIE", "-pie", "-o", exe, src],
        capture_output=True,
        check=False,
    )
    if r.returncode != 0 or not os.path.exists(exe):
        return None
    return exe


class TestHarnessRegisterGuard(unittest.TestCase):
    def test_guard_asm_even_pushes(self):
        from perf.arch import x86_64

        pre, post = x86_64.guard_asm(["r8", "r9", "r10", "r11"])
        self.assertEqual(pre.count("push"), 4)
        self.assertEqual(post.count("pop"), 4)
        self.assertNotIn("sub rsp", pre)
        ks_pre, ks_post = pre, post
        import keystone

        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        enc, _ = ks.asm(ks_pre + "\nnop\n" + ks_post)
        self.assertTrue(enc)

    def test_guard_asm_odd_pushes_padded(self):
        from perf.arch import x86_64

        pre, post = x86_64.guard_asm(["r8", "r9", "r10", "rbx", "rbp"])
        self.assertEqual(pre.count("push"), 5)
        self.assertIn("lea rsp, [rsp-8]", pre)
        self.assertIn("lea rsp, [rsp+8]", post)
        self.assertNotIn("sub rsp", pre)
        self.assertNotIn("add rsp", post)
        import keystone

        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        enc, _ = ks.asm(pre + "\nnop\n" + post)
        self.assertTrue(enc)

    def test_guard_uses_lea(self):
        from perf.arch import x86_64

        pre, post = x86_64.guard_asm(["r8", "r9", "r10", "rbx", "rbp"])
        self.assertIn("lea rsp, [rsp-8]", pre)
        self.assertIn("lea rsp, [rsp+8]", post)
        self.assertNotIn("sub rsp", pre)
        self.assertNotIn("add rsp", post)
        x86_64.assemble(pre + "\nnop\n" + post, 0x1000)

    def test_guard_asm_dedups(self):
        from perf.arch import x86_64

        pre, _ = x86_64.guard_asm(["r8", "r8", "r9"])
        self.assertEqual(pre.count("push r8"), 1)

    def test_timing_regs_match_timing_choice(self):
        from perf.arch import x86_64

        self.assertEqual(x86_64.timing_regs("duration_time"), ["r11"])
        regs = x86_64.timing_regs("duration_time", callee_saved=True, avoid={"r11"})
        self.assertEqual(regs, ["rbx"])
        t0, _ = x86_64.timing("duration_time", [None])
        self.assertIn("mov r11, rax", t0)

    def test_timed_guard_covers_loop_and_baselines(self):
        from perf.arch import x86_64

        pre, post = x86_64.timed_guard("duration_time")
        for reg in x86_64._HARNESS_LOOP_REGS:
            self.assertIn(f"push {reg}", pre)
            self.assertIn(f"pop {reg}", post)
        self.assertIn("push r11", pre)
        self.assertIn("pop r11", post)

    def test_loop_asm_preserves_harness_regs(self):
        from perf.arch import arch as get_arch
        from perf.bench import _build_loop_asm

        arch = get_arch()
        for mode in ("latency", "throughput"):
            asm, _, _ = _build_loop_asm(
                128,
                mode,
                "mov r8, 42;",
                "",
                "",
                [],
                ["duration_time"],
                [None],
                {"L1d": 100, "L2": 100, "L3": 100},
                True,
                __import__("random").Random(0),
                arch,
            )
            for reg in arch._HARNESS_LOOP_REGS:
                self.assertIn(f"push {reg}", asm)
                self.assertIn(f"pop {reg}", asm)

    def test_clobbering_snippets_run(self):
        from perf.arch import arch as get_arch

        arch = get_arch()
        regs = list(arch._HARNESS_LOOP_REGS) + arch.timing_regs("duration_time")
        for reg in regs:
            for mode in ("latency", "throughput"):
                with self.subTest(reg=reg, mode=mode):
                    df = benchmark(
                        target={"asm": f"mov {reg}, 42"},
                        mode=[mode],
                        config=dict(_FAST),
                    )
                    self.assertFalse(df.empty)
                    self.assertIn("duration_time", df.columns)


class TestAsmCommands(unittest.TestCase):
    @staticmethod
    def _bench_retry(**kw):
        last = None
        for _ in range(3):
            try:
                return benchmark(**kw)
            except (ValueError, TypeError):
                raise
            except Exception as ex:
                last = ex
        raise last

    def test_modes_and_backends(self):
        for mode in ("latency", "throughput"):
            for backend in ("loop", "unroll"):
                with self.subTest(mode=[mode], backend=backend):
                    if mode == "throughput" and backend == "unroll":
                        with self.assertRaises(ValueError):
                            benchmark(
                                target={"asm": "mov eax, 42"},
                                mode=[mode],
                                backend=backend,
                                config=dict(_FAST),
                            )
                        continue
                    df = self._bench_retry(
                        target={"asm": "mov eax, 42"},
                        mode=[mode],
                        backend=backend,
                        config=dict(_FAST),
                    )
                    self.assertFalse(df.empty)
                    self.assertIn("duration_time", df.columns)
                    self.assertGreaterEqual(len(df), 1)
                    rec = df.reset_index()
                    if mode == "latency":
                        self.assertEqual(len(rec), _FAST["backend"]["iterations"])
                        self.assertNotIn("iteration", rec.columns)
                        self.assertNotIn("samples", rec.columns)
                    else:
                        self.assertEqual(len(rec), _FAST["backend"]["samples"])
                        self.assertNotIn("iteration", rec.columns)
                        self.assertNotIn("samples", rec.columns)

    def test_modes_default_backends(self):
        from perf.cfg import benchmark_config as _benchmark_config

        default_bench = _benchmark_config()

        df = benchmark(target={"asm": "nop"}, mode=["latency"], config=dict(_FAST))
        self.assertFalse(df.empty)
        self.assertIn("operations", df.columns)
        self.assertEqual(df["operations"].tolist(), [1] * len(df))
        self.assertEqual(
            df.attrs["config"]["backend"],
            {
                "loop": default_bench["backend"]["loop"],
                "seed": 0,
                "samples": _FAST["backend"]["samples"],
                "iterations": _FAST["backend"]["iterations"],
                "external": default_bench["backend"]["external"],
                "explore": default_bench["backend"]["explore"],
            },
        )

        df = benchmark(target={"asm": "nop"}, mode=["throughput"], config=dict(_FAST))
        self.assertFalse(df.empty)
        self.assertIn("operations", df.columns)
        self.assertEqual(
            df.attrs["config"]["backend"],
            {
                "loop": default_bench["backend"]["loop"],
                "seed": 0,
                "samples": _FAST["backend"]["samples"],
                "iterations": _FAST["backend"]["iterations"],
                "external": default_bench["backend"]["external"],
                "explore": default_bench["backend"]["explore"],
            },
        )
        if len(df) and not pd.isna(df["operations"].iloc[0]):
            self.assertGreater(df["operations"].iloc[0], 1)

    def test_both_modes_keep_the_per_mode_backend(self):
        from perf.cfg import benchmark_config as _benchmark_config

        default_bench = _benchmark_config()

        df = self._bench_retry(
            target={"asm": "imul eax, 42"},
            mode=["latency", "throughput"],
            backend={"latency": "unroll", "throughput": "loop"},
            config=dict(_FAST),
        )
        rec = df.reset_index()
        self.assertFalse(rec.empty)
        latency = rec[rec["mode"] == "latency"]
        throughput = rec[rec["mode"] == "throughput"]
        self.assertFalse(latency.empty)
        self.assertFalse(throughput.empty)
        self.assertFalse(
            [c for c in rec.columns if str(c).startswith("config.backend")]
        )
        self.assertIn("backend", df.attrs["config"])
        self.assertEqual(latency["operations"].tolist(), [1] * len(latency))
        self.assertEqual(
            throughput["operations"].tolist(),
            [_FAST["backend"]["iterations"] * default_bench["backend"]["loop"]["count"]]
            * _FAST["backend"]["samples"],
        )
        self.assertEqual(len(throughput), _FAST["backend"]["samples"])

    def test_both_modes_report_the_same_samples_per_config(self):
        df = self._bench_retry(
            target={"asm": "nop"},
            mode=["latency", "throughput"],
            config=dict(_FAST),
        )
        rec = df.reset_index()
        for mode in ("latency", "throughput"):
            with self.subTest(mode=mode):
                rows = rec[rec["mode"] == mode]
                self.assertGreaterEqual(len(rows), 1)
                if mode == "latency":
                    self.assertEqual(len(rows), _FAST["backend"]["iterations"])
                else:
                    self.assertEqual(len(rows), _FAST["backend"]["samples"])
                self.assertNotIn("iteration", rows.columns)
                self.assertNotIn("samples", rows.columns)

    def test_setup_and_teardown(self):
        df = benchmark(
            target={"asm": "nop"},
            mode=["latency"],
            setup=["mov ecx, 1"],
            teardown=["mov edx, 2"],
            config=dict(_FAST),
        )
        self.assertFalse(df.empty)

    def test_data_forms(self):
        for data in (
            {"rdi": 15},
            {"arg0": 15},
            {"eax": 7, "edx": 0, "ecx": 42},
            {"0x41000000000": 100},
            {"rdi": [3, 5, 15]},
        ):
            with self.subTest(data=data):
                df = benchmark(
                    target={"asm": "nop"},
                    mode=["latency"],
                    data=data,
                    config=dict(_FAST),
                )
                self.assertFalse(df.empty)

    def test_idiv_loop_backend(self):
        df = benchmark(
            target={"asm": "idiv ecx"},
            mode=["latency"],
            backend="loop",
            data={"eax": 100, "edx": 0, "ecx": 42},
            config=dict(_FAST),
        )
        self.assertFalse(df.empty)

    def test_events(self):
        from perf import pmc as core

        try:
            c = core.open_event("cycles")
        except Exception as ex:
            self.skipTest(f"rdpmc unavailable: {ex}")
        try:
            c.enable()
            _ = c.rdpmc_index
            c.close()
        except Exception as ex:
            self.skipTest(f"rdpmc unavailable: {ex}")
        df = benchmark(
            target={"asm": "nop"},
            mode=["latency"],
            event=["cycles", "instructions"],
            config=dict(_FAST),
        )
        self.assertIn("cycles", df.columns)
        self.assertIn("instructions", df.columns)
        df = benchmark(
            target={"asm": "nop"},
            mode=["latency"],
            event=[["cycles", "instructions"], ["duration_time"]],
            config=dict(_FAST),
        )
        self.assertIn("cycles", df.columns)
        self.assertIn("instructions", df.columns)

    def test_single_instruction_zero_delta_reports_zero(self):
        from perf import pmc as core

        try:
            c = core.open_event("cycles")
        except Exception as ex:
            self.skipTest(f"rdpmc unavailable: {ex}")
        try:
            c.enable()
            _ = c.rdpmc_index
            c.close()
        except Exception as ex:
            self.skipTest(f"rdpmc unavailable: {ex}")
        df = benchmark(
            target={"asm": "imul eax, eax, 3"},
            mode=["latency"],
            backend="loop",
            data={"eax": 7},
            event=["cycles", "instructions"],
            config=dict(_FAST),
        )
        self.assertFalse(df.empty)
        self.assertIn("cycles", df.columns)
        self.assertIn("instructions", df.columns)

    def test_errors(self):
        with self.assertRaises(TypeError):
            benchmark(target={"asm": "nop"}, mode="latency", config=dict(_FAST))
        with self.assertRaises(ValueError):
            benchmark(target={"asm": "nop"}, mode=["sideways"], config=dict(_FAST))
        with self.assertRaises(ValueError):
            benchmark(
                target={"asm": "nop"},
                mode=["latency"],
                backend="turbo",
                config=dict(_FAST),
            )


class TestFuncCommands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp()
        cls.exe = _binary_with_labels(cls._tmp)
        if cls.exe is None:
            raise unittest.SkipTest("g++ unavailable")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_modes(self):
        for mode in ("latency", "throughput"):
            with self.subTest(mode=mode):
                df = benchmark(
                    target=f"{self.exe}:fizz_buzz",
                    mode=[mode],
                    data={"rdi": 15},
                    config=dict(_FAST),
                )
                self.assertFalse(df.empty)
                self.assertIn("duration_time", df.columns)

    def test_backends(self):
        for backend in ("loop", "unroll"):
            with self.subTest(backend=backend):
                df = benchmark(
                    target=f"{self.exe}:add42",
                    mode=["latency"],
                    backend=backend,
                    data={"rdi": 1},
                    config=dict(_FAST),
                )
                self.assertFalse(df.empty)

    def test_arg_alias_symmetry(self):
        from perf.bench import data_param_value

        a = benchmark(
            target=f"{self.exe}:fizz_buzz",
            mode=["latency"],
            data={"rdi": 15},
            config=dict(_FAST),
        )
        b = benchmark(
            target=f"{self.exe}:fizz_buzz",
            mode=["latency"],
            data={"arg0": 15},
            config=dict(_FAST),
        )
        self.assertIn("data.rdi", a.columns)
        self.assertNotIn("data.arg0", a.columns)
        self.assertIn("data.rdi", b.columns)
        self.assertNotIn("data.arg0", b.columns)
        self.assertEqual(a["data.rdi"].tolist(), b["data.rdi"].tolist())
        self.assertEqual(
            data_param_value(a.attrs["data"], "data.rdi"),
            data_param_value(b.attrs["data"], "data.arg0"),
        )

    def test_branch_configs(self):
        for branch in ("predictable", "unpredictable"):
            with self.subTest(branch=branch):
                df = benchmark(
                    target=f"{self.exe}:fizz_buzz",
                    mode=["latency"],
                    config=dict(_FAST, branch=branch),
                )
                self.assertFalse(df.empty)

    def test_unknown_func_lists_available(self):

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(ValueError):
                benchmark(
                    target=f"{self.exe}:no_such_func",
                    mode=["latency"],
                    config=dict(_FAST),
                )
        text = err.getvalue()
        self.assertIn("available symbols", text)
        self.assertIn("func", text)
        self.assertIn("label", text)
        self.assertEqual(text.count("available symbols"), 1)


class TestArgvCommands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp()
        cls.exe = _binary_with_argv(cls._tmp)
        if cls.exe is None:
            raise unittest.SkipTest("gcc unavailable")
        import perf.bench as bench_mod

        cls._elfs = []
        real_elf = bench_mod.Elf

        class _RecordingElf(real_elf):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                cls._elfs.append(self)

        cls._elf_patcher = patch.object(bench_mod, "Elf", _RecordingElf)
        cls._elf_patcher.start()

    @classmethod
    def tearDownClass(cls):
        cls._elf_patcher.stop()
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def setUp(self):
        import perf.bench as bench_mod

        patcher = patch.object(bench_mod, "_bench", side_effect=bench_mod._bench_impl)
        self.addCleanup(patcher.stop)
        patcher.start()

    def _mapping(self):
        obj = next(
            (item for item in reversed(self._elfs) if item.requested == self.exe),
            None,
        )
        if obj is None and self._elfs:
            obj = self._elfs[-1]
        self.assertIsNotNone(obj)
        return obj

    def _words(self):
        obj = self._mapping()
        mark = obj.get_symbol("args_rec")
        words = []
        for i in range(8):
            slot = ctypes.c_uint64.from_address(mark + 8 * i).value
            words.append(
                obj.read_memory(slot, 64).split(b"\0")[0].decode()
                if i >= 3 and slot
                else slot
            )
        return words

    def _recorded(self, argv=("prog", "one", "two"), env=("A=1",)):
        df = benchmark(
            target=f"{self.exe}:record_args",
            mode=["latency"],
            argv=list(argv),
            env=list(env),
            config=dict(_FAST),
        )
        return df, self._words()

    def test_argc_argv_and_envp_reach_the_target(self):
        _df, words = self._recorded()
        self.assertEqual(words[0], 3)
        self.assertEqual(words[3], "prog")
        self.assertEqual(words[4], "one")
        self.assertEqual(words[5], "two")
        self.assertEqual(words[6], "A=1")
        self.assertEqual(words[7], 0)

    def test_an_empty_environment_is_a_null_envp(self):
        _df, words = self._recorded(env=())
        self.assertEqual(words[6], 0)

    def test_argv0_defaults_to_the_file(self):
        _df, words = self._recorded(argv=())
        self.assertEqual(words[0], 1)
        self.assertEqual(words[3], self.exe)

    def test_a_string_is_split_like_a_shell(self):
        df = benchmark(
            target=f"{self.exe}:record_args",
            mode=["latency"],
            argv="one two",
            config=dict(_FAST),
        )
        self.assertFalse(df.empty)
        obj = self._mapping()
        mark = obj.get_symbol("args_rec")
        self.assertEqual(ctypes.c_uint64.from_address(mark).value, 2)
        argv = ctypes.c_uint64.from_address(mark + 8 * 4).value
        self.assertEqual(obj.read_memory(argv, 4), b"two\0")
        self.assertEqual(ctypes.c_uint64.from_address(mark + 8 * 5).value, 0)

    def test_the_result_is_labelled_with_argv(self):
        df, _words = self._recorded()
        self.assertEqual(df.attrs["argv"], ["prog", "one", "two"])
        self.assertEqual(df.attrs["env"], ["A=1"])

    def test_data_for_the_arg_registers_is_refused(self):
        for reg in ("rdi", "arg0", "rsi", "arg1", "rdx", "arg2"):
            with self.subTest(reg=reg), self.assertRaises(ValueError) as ctx:
                benchmark(
                    target=f"{self.exe}:record_args",
                    mode=["latency"],
                    argv=["prog"],
                    data={reg: 1},
                    config=dict(_FAST),
                )
            self.assertIn("argv", str(ctx.exception))
            self.assertIn(
                "rdi"
                if reg in ("rdi", "arg0")
                else "rsi"
                if reg in ("rsi", "arg1")
                else "rdx",
                str(ctx.exception),
            )

    def test_argv_needs_a_binary(self):
        with self.assertRaises(ValueError) as ctx:
            benchmark(
                target={"asm": "mov eax, 42"},
                mode=["latency"],
                argv=["x"],
                config=dict(_FAST),
            )
        self.assertIn("binary", str(ctx.exception))

    def test_env_entries_need_an_equals_sign(self):
        with self.assertRaises(ValueError) as ctx:
            benchmark(
                target=f"{self.exe}:record_args",
                mode=["latency"],
                env=["NOPE"],
                config=dict(_FAST),
            )
        self.assertIn("KEY=VALUE", str(ctx.exception))

    def test_main_gets_argc_from_argv(self):
        df = benchmark(
            target=f"{self.exe}:main",
            mode=["latency"],
            argv=["prog", "one"],
            config=dict(_FAST),
        )
        self.assertFalse(df.empty)

    def test_a_deep_frame_does_not_overwrite_argv(self):
        df = benchmark(
            target=f"{self.exe}:deep_frame",
            mode=["latency"],
            argv=["prog", "one", "two"],
            env=["A=1"],
            config=dict(_FAST),
        )
        self.assertFalse(df.empty)
        words = self._words()
        self.assertEqual(words[0], 3)
        self.assertEqual(words[3], "prog")
        self.assertEqual(words[4], "one")
        self.assertEqual(words[5], "two")
        self.assertEqual(words[6], "A=1")

    def test_entry_data_carries_the_argv_strings(self):
        data = _entry_data("main", "/bin/prog", {"reg": {}, "mem": {}}, ["a", "b"], [])
        self.assertEqual(
            data["reg"], {"rdi": 2, "rsi": 0x4200000000, "rdx": 0x4200000018}
        )
        mem = data["mem"]
        self.assertEqual(mem["0x4200000000"], 0x4200000100)
        self.assertEqual(mem["0x4200000008"], 0x4200000108)
        self.assertEqual(mem["0x4200000010"], 0)
        self.assertEqual(mem["0x4200000018"], 0)
        self.assertEqual(
            mem["0x4200000100"], int.from_bytes(b"a\0\0\0\0\0\0", "little")
        )
        self.assertEqual(
            mem["0x4200000108"], int.from_bytes(b"b\0\0\0\0\0\0", "little")
        )

    def test_entry_data_without_argv_keeps_the_program_name(self):
        data = _entry_data("main", "/bin/prog", {"reg": {}, "mem": {}})
        self.assertEqual(data["reg"]["rdi"], 1)
        self.assertEqual(
            data["mem"]["0x4200000100"], int.from_bytes(b"prog\0\0\0\0\0", "little")
        )

    def test_entry_data_leaves_other_labels_and_registers_alone(self):
        keep = {"reg": {"rdi": 3}, "mem": {}}
        self.assertIs(_entry_data("fizz_buzz", "/bin/prog", keep, ["a"], []), keep)
        plain = {"reg": {}, "mem": {}}
        self.assertIsNot(_entry_data("main", "/bin/prog", plain), plain)


class TestArgvAsm(unittest.TestCase):
    def test_no_frame_gives_no_asm(self):
        from perf.arch import x86_64

        self.assertEqual(x86_64.argv_asm(None), ("", "", ""))

    def test_the_frame_drives_rsp_and_the_argument_registers(self):
        from perf.arch import x86_64

        frame = {
            "argc": 2,
            "argv": 0x7F00,
            "envp": 0x7F18,
            "sp": 0x7F08,
            "save": 0x7D00,
        }
        enter, leave, load = x86_64.argv_asm(frame)
        self.assertEqual(enter.splitlines()[-1], "mov rsp, r11")
        self.assertIn("mov r11, 0x7f00", enter)
        self.assertIn("mov [r11], rsp", enter)
        self.assertEqual(leave, "mov r11, 0x7d00\nmov rsp, [r11]")
        self.assertEqual(
            load.splitlines(),
            ["mov rdi, 0x2", "mov rsi, 0x7f00", "mov rdx, 0x7f18"],
        )

    def test_absolute_addresses_go_through_a_register(self):
        import keystone

        from perf.arch import x86_64

        frame = {
            "argc": 1,
            "argv": 0x7F00,
            "envp": 0x7F10,
            "sp": 0x7F08,
            "save": 0x7D00,
        }
        enter, leave, load = x86_64.argv_asm(frame)
        for line in enter.splitlines() + leave.splitlines() + load.splitlines():
            self.assertNotIn("[0x", line, line)
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        for line in enter.splitlines() + leave.splitlines() + load.splitlines():
            enc, _ = ks.asm(line)
            self.assertTrue(enc, line)

    def test_the_stack_move_is_balanced_by_the_saved_slot(self):
        from perf.arch import x86_64

        frame = {
            "argc": 1,
            "argv": 0x7F00,
            "envp": 0x7F10,
            "sp": 0x7F08,
            "save": 0x7D00,
        }
        enter, leave, load = x86_64.argv_asm(frame)
        self.assertEqual(enter.count("rsp"), 2)
        self.assertEqual(leave.count("rsp"), 1)
        self.assertNotIn("rsp", load)


class TestRegionCommands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp()
        cls.exe = _binary_with_labels(cls._tmp)
        if cls.exe is None:
            raise unittest.SkipTest("g++ unavailable")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_bench_region(self):
        df = benchmark(
            target=(self.exe, ("hot_begin", "hot_end")),
            mode=["latency"],
            data={"rdi": 50},
            config=dict(_FAST),
        )
        self.assertFalse(df.empty)
        self.assertIn("duration_time", df.columns)

    def test_unknown_region_errors(self):
        with self.assertRaises(ValueError):
            benchmark(
                target=(self.exe, ("nope_begin", "nope_end")),
                mode=["latency"],
                config=dict(_FAST),
            )

    def test_region_word_is_accepted(self):
        df = benchmark(
            target=f"{self.exe}:hot_begin..hot_end",
            mode=["latency"],
            config=dict(_FAST),
        )
        self.assertFalse(df.empty)

    def test_empty_region_rejected(self):
        with self.assertRaises(ValueError):
            benchmark(
                target=f"{self.exe}:hot_begin..",
                mode=["latency"],
                config=dict(_FAST),
            )


class TestInfoCommands(unittest.TestCase):
    def test_cpuinfo(self):
        df = perf.system.info()
        self.assertFalse(df.empty)
        for col in ("cpu", "arch", "L1d", "L2", "L3"):
            self.assertIn(col, df.columns)

    def test_metadata_kinds(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        exe = _binary_with_labels(tmp)
        if exe is None:
            self.skipTest("g++ unavailable")
        full = perf.elf.metadata(exe)
        kinds = full["kind"].tolist()
        self.assertIn("func", kinds)
        self.assertIn("label", kinds)
        self.assertNotIn("region", kinds)

    def test_event_selects_the_columns(self):
        df = perf.system.info(event=["cpu", "L2"])
        self.assertEqual(df.columns.tolist(), ["cpu", "L2"])

    def test_event_expands_a_wildcard(self):
        df = perf.system.info(event=["L*"])
        self.assertTrue(set(df.columns).issubset(set(cli.s.perf.sys._CPUINFO_FIELDS)))
        self.assertTrue(all(c.startswith("L") for c in df.columns))

    def test_event_expands_a_bare_wildcard(self):
        df = perf.system.info(event=["*"])
        self.assertTrue(set(cli.s.perf.sys._CPUINFO_FIELDS).issubset(set(df.columns)))
        self.assertGreater(len(df.columns), 0)

    def test_event_defaults_to_every_column(self):
        self.assertEqual(
            perf.system.info().columns.tolist(),
            list(cli.s.perf.sys._CPUINFO_FIELDS),
        )


class TestViewPlotCommands(unittest.TestCase):
    def test_envelope_view_plot_roundtrip(self):
        df = benchmark(target={"asm": "nop"}, mode=["latency"], config=dict(_FAST))
        env = _record_envelope(df)
        self.assertIn("output", env)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "x.json").write_text(json.dumps(env), encoding="utf-8")
            loaded = cli.v.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(len(loaded), len(df))
        agg = cli.v._aggregate(
            loaded, ["file", "name", "mode"], ["duration_time"], ["min", "max"]
        )
        self.assertEqual(set(agg["stat"]), {"min", "max"})
        with patch("perf.plot._plt.show"):
            perf.plot(loaded, ["ecdf"], ["duration_time"])

    def test_cli_plot_config_symmetry(self):
        args = SimpleNamespace(config=None)
        cfg = cli.p._resolve_plot_config(args, ["--config.style=dark_background"])
        perf.plot.config = cfg
        self.assertEqual(perf.plot.config["style"], "dark_background")
        perf.plot.config = None

    def test_import_perf_plot_delegates_to_module(self):
        import perf.plot as pl  # pylint: disable=import-error,no-name-in-module

        self.assertIs(pl.plot, perf.plot.plot)
        self.assertIs(pl.PlotConfig, perf.plot.PlotConfig)
        self.assertTrue(pl._is_branch("je"))


class TestCliBenchMapping(unittest.TestCase):
    def _asm_args(self, **kw):
        base = {
            "code": "nop",
            "name": "n",
            "mode": ["latency"],
            "event": None,
            "topdown": False,
            "config": {},
            "data": None,
            "setup": None,
            "teardown": None,
            "backend": None,
            "interactive": False,
            "output": None,
            "json": False,
            "list": False,
        }
        base.update(kw)
        return SimpleNamespace(**base)

    def _func_args(self, **kw):
        base = {
            "code": "a.out:foo",
            "name": "lbl",
            "mode": ["latency"],
            "event": None,
            "topdown": False,
            "config": {},
            "data": None,
            "setup": "s",
            "teardown": "t",
            "backend": None,
            "debug": False,
            "interactive": False,
            "output": None,
            "json": False,
            "list": False,
        }
        base.update(kw)
        return SimpleNamespace(**base)

    @patch.object(cli.bm, "_print_result")
    @patch.object(cli.perf, "benchmark")
    def test_asm_maps_setup_lists(self, mock_bench, _mock_out):
        mock_bench.return_value = pd.DataFrame({"duration_time": [1.0], "samples": [0]})
        args = self._asm_args(setup="mov eax, 1", teardown="mov ebx, 2")
        cli.bm.main(args)
        _, kwargs = mock_bench.call_args
        self.assertEqual(kwargs["setup"], ["mov eax, 1"])
        self.assertEqual(kwargs["teardown"], ["mov ebx, 2"])
        self.assertEqual(kwargs.get("target"), {"asm": "nop"})

    def test_maps_code(self):
        args = self._func_args()
        cli.bm._resolve_targets(args)
        with patch.object(cli.perf, "benchmark") as mock_bench:
            mock_bench.return_value = (pd.DataFrame(), [["duration_time"]])
            cli.bm._bench_file(args)
        _, kwargs = mock_bench.call_args
        self.assertEqual(kwargs["target"], "a.out:foo")
        self.assertEqual(kwargs["name"], "lbl")
        self.assertEqual(kwargs["setup"], ["s"])

    @patch.object(cli.perf, "benchmark")
    def test_region_word_becomes_pair(self, mock_bench):
        mock_bench.return_value = (pd.DataFrame(), [["duration_time"]])
        args = self._func_args(code="a.out:hot_begin..hot_end", name=None)
        cli.bm._resolve_targets(args)
        cli.bm._bench_file(args)
        _, kwargs = mock_bench.call_args
        self.assertEqual(kwargs["target"], "a.out:hot_begin..hot_end")
        self.assertIsNone(kwargs["name"])

    @patch.object(cli.perf, "benchmark")
    def test_region_word_hex_with_spaces(self, mock_bench):
        mock_bench.return_value = (pd.DataFrame(), [["duration_time"]])
        args = self._func_args(code="a.out: 0x1000 .. 0x2000 ", name=None)
        cli.bm._resolve_targets(args)
        cli.bm._bench_file(args)
        _, kwargs = mock_bench.call_args
        self.assertEqual(kwargs["target"], "a.out: 0x1000 .. 0x2000 ")

    @patch.object(cli.perf, "benchmark")
    def test_argv_prepends_the_program(self, mock_bench):
        mock_bench.return_value = (pd.DataFrame(), [["duration_time"]])
        args = self._func_args()
        cli.bm._resolve_targets(args)
        args.argv = ["extra"]
        cli.bm._bench_file(args)
        _, kwargs = mock_bench.call_args
        self.assertEqual(kwargs["argv"], ["a.out", "extra"])

    @patch.object(cli.perf, "benchmark")
    def test_argv_keeps_an_explicit_program(self, mock_bench):
        mock_bench.return_value = (pd.DataFrame(), [["duration_time"]])
        args = self._func_args()
        cli.bm._resolve_targets(args)
        args.argv = ["a.out", "extra"]
        cli.bm._bench_file(args)
        _, kwargs = mock_bench.call_args
        self.assertEqual(kwargs["argv"], ["a.out", "extra"])

    @patch.object(cli.perf, "benchmark")
    def test_missing_argv_stays_none(self, mock_bench):
        mock_bench.return_value = (pd.DataFrame(), [["duration_time"]])
        args = self._func_args()
        cli.bm._resolve_targets(args)
        args.argv = None
        cli.bm._bench_file(args)
        _, kwargs = mock_bench.call_args
        self.assertIsNone(kwargs["argv"])

    @patch.object(cli.perf, "benchmark")
    def test_empty_argv_list_stays_none(self, mock_bench):
        mock_bench.return_value = (pd.DataFrame(), [["duration_time"]])
        args = self._func_args()
        cli.bm._resolve_targets(args)
        args.argv = []
        cli.bm._bench_file(args)
        _, kwargs = mock_bench.call_args
        self.assertIsNone(kwargs["argv"])


class TestBenchArgvFlag(unittest.TestCase):
    @staticmethod
    def _bench_parser():
        return cli.bm._build_parser()

    def test_argv_is_collected_in_order(self):
        parser = self._bench_parser()
        args, _unknown = parser.parse_known_args(
            ["a.out:main", "-m", "latency", "--argv=-a", "--argv", "/tmp"]
        )
        self.assertEqual(args.argv, ["-a", "/tmp"])

    def test_argv_accepts_dash_prefixed_values_via_normalizer(self):
        argv = perf.util.normalize_argv(
            ["a.out:main", "--argv", "-a", "--argv", "--flag"]
        )
        args, _unknown = self._bench_parser().parse_known_args(argv)
        self.assertEqual(args.argv, ["-a", "--flag"])

    def test_argv_defaults_to_nothing(self):
        args, _unknown = self._bench_parser().parse_known_args(["a.out:main"])
        self.assertIsNone(args.argv)

    def test_env_is_collected_in_order(self):
        parser = self._bench_parser()
        args, _unknown = parser.parse_known_args(
            ["a.out:main", "-m", "latency", "--env", "A=1", "--env", "B=2"]
        )
        self.assertEqual(args.env, ["A=1", "B=2"])

    def test_env_defaults_to_nothing(self):
        args, _unknown = self._bench_parser().parse_known_args(["a.out:main"])
        self.assertIsNone(args.env)

    def test_the_help_text_explains_argv(self):
        text = cli.bm._build_parser().format_help()
        self.assertIn("--argv /path/to/folder", text)
        self.assertIn("argc", text)
        self.assertIn("rdi", text)
        self.assertIn("--env", text)
        self.assertIn("--argv", text)


class TestAnalyzeArgvFlag(unittest.TestCase):
    @staticmethod
    def _parser():
        return cli.analyze._build_parser()

    def test_argv_is_collected_in_order(self):
        args, _unknown = self._parser().parse_known_args(
            ["a.out:main", "--argv=-a", "--argv", "/tmp"]
        )
        self.assertEqual(args.argv, ["-a", "/tmp"])
        self.assertIsNone(args.env)

    def test_env_is_collected_in_order(self):
        args, _unknown = self._parser().parse_known_args(
            ["a.out:main", "--env", "A=1", "--env", "B=2"]
        )
        self.assertEqual(args.env, ["A=1", "B=2"])

    def test_defaults_to_nothing(self):
        args, _unknown = self._parser().parse_known_args(["a.out:main"])
        self.assertIsNone(args.argv)
        self.assertIsNone(args.env)

    @patch.object(cli.perf, "analyze")
    @patch.object(cli.analyze, "bench_code")
    def test_main_passes_argv_and_env(self, mock_bench_code, mock_analyze):
        mock_bench_code.return_value = ("a.out", "main", None)
        mock_analyze.return_value = pd.DataFrame(
            {"address": [0], "assembly-intel": ["nop"]}
        )
        parser = self._parser()
        argv = cli.analyze.normalize_argv(
            ["a.out:main", "--argv", "-a", "--argv", "/tmp", "--env", "A=1"]
        )
        args = cli.analyze.parse_target_args(
            parser, cli.analyze.apply_perfconfig(parser, argv)
        )
        cli.analyze.main(args, [])
        _, kwargs = mock_analyze.call_args
        self.assertEqual(kwargs["argv"], ["a.out", "-a", "/tmp"])
        self.assertEqual(kwargs["env"], ["A=1"])


class TestEnvelopeKeepsFileMode(unittest.TestCase):
    def test_keeps_file_and_mode_when_multiple(self):
        df = pd.DataFrame(
            {
                "file": ["a", "b"],
                "name": ["n1", "n2"],
                "mode": ["latency", "throughput"],
                "samples": [0, 0],
                "duration_time": [1.0, 2.0],
            }
        )
        env = _record_envelope(df)
        self.assertIn("file", env["output"][0])
        self.assertIn("name", env["output"][0])
        self.assertIn("mode", env["output"][0])


if __name__ == "__main__":
    unittest.main()
