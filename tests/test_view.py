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

# pylint: disable=protected-access

import functools
import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from perf.bench import _as_records, _record_envelope, to_json


def _cli():
    path = Path(__file__).resolve().parent.parent / "bin" / "perf-view"
    loader = importlib.machinery.SourceFileLoader("perfcli_view", str(path))
    spec = importlib.util.spec_from_loader("perfcli_view", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@functools.cache
def _bench():
    path = Path(__file__).resolve().parent.parent / "bin" / "perf-benchmark"
    loader = importlib.machinery.SourceFileLoader("perfcli_bench", str(path))
    spec = importlib.util.spec_from_loader("perfcli_bench", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


cli = _cli()


def _df():
    return pd.DataFrame(
        {
            "file": ["cur", "cur", "base@1", "base@1"],
            "name": ["cur", "cur", "base", "base"],
            "mode": ["latency"] * 4,
            "instructions": [20.0, 40.0, 5.0, 5.0],
            "cycles": [10.0, 10.0, 10.0, 20.0],
        }
    )


class TestBaselineRefs(unittest.TestCase):
    def test_speedup_sample_aligned(self):
        df, out = cli.eval_events(_df(), ["instructions/'base@1'.cycles"])
        self.assertEqual(out, ["instructions/'base@1'.cycles"])
        self.assertEqual(
            df[out[0]].tolist(),
            [20.0 / 15.0, 40.0 / 15.0, 5.0 / 15.0, 5.0 / 15.0],
        )

    def test_baseline_ref_alone(self):
        df, out = cli.eval_events(_df(), ["'base@1'.cycles"])
        self.assertEqual(df[out[0]].tolist(), [15.0, 15.0, 15.0, 15.0])

    def test_name_fallback(self):
        df, out = cli.eval_events(_df(), ["instructions/'base'.cycles"])
        self.assertEqual(
            df[out[0]].tolist(),
            [20.0 / 15.0, 40.0 / 15.0, 5.0 / 15.0, 5.0 / 15.0],
        )

    def test_double_quotes(self):
        df, out = cli.eval_events(_df(), ['instructions/"base@1".cycles'])
        self.assertEqual(
            df[out[0]].tolist(),
            [20.0 / 15.0, 40.0 / 15.0, 5.0 / 15.0, 5.0 / 15.0],
        )

    def test_plain_expression_unchanged(self):
        df, out = cli.eval_events(_df(), ["cycles/instructions"])
        self.assertEqual(out, ["cycles/instructions"])
        self.assertEqual(df[out[0]].tolist(), [0.5, 0.25, 2.0, 4.0])

    def test_pandas_call_expression_is_one_event(self):
        df, out = cli.eval_events(_df(), ["(instructions/cycles).clip(0, 3)"])
        self.assertEqual(out, ["(instructions/cycles).clip(0, 3)"])
        self.assertEqual(df[out[0]].tolist(), [2.0, 3.0, 0.5, 0.25])

    def test_pandas_calls_work_with_aliases_and_combinations(self):
        from perf.cfg import expand_perfconfig_aliases

        path = Path(__file__).resolve().parent.parent / ".perfconfig"
        expanded = expand_perfconfig_aliases(
            "@ipc.clip(0, 3),(@ipc).rolling(2).mean()", path=path
        )
        self.assertEqual(
            expanded,
            "(instructions/cycles).clip(0, 3),"
            "((instructions/cycles)).rolling(2).mean()",
        )
        df, out = cli.eval_events(_df(), cli.split_spec(expanded))
        self.assertEqual(
            out,
            [
                "(instructions/cycles).clip(0, 3)",
                "((instructions/cycles)).rolling(2).mean()",
            ],
        )
        self.assertEqual(df[out[0]].tolist(), [2.0, 3.0, 0.5, 0.25])
        self.assertEqual(
            [str(v) for v in df[out[1]].tolist()],
            ["nan", "3.0", "2.25", "0.375"],
        )

    def test_unknown_group_skipped(self):
        _frame_df, out = cli.eval_events(_df(), ["cycles/'nope'.cycles", "cycles"])
        self.assertEqual(out, ["cycles"])

    def test_unknown_metric_skipped(self):
        with self.assertRaises(SystemExit):
            cli.eval_events(_df(), ["cycles/'base@1'.nope"])

    def test_no_temp_columns_leaked(self):
        df, _ = cli.eval_events(_df(), ["instructions/'base@1'.cycles"])
        self.assertFalse([c for c in df.columns if "perf_base" in c])

    def test_no_temp_columns_leaked_on_failure(self):
        df, out = cli.eval_events(_df(), ["instructions/'nope'.cycles", "cycles"])
        self.assertEqual(out, ["cycles"])
        self.assertFalse([c for c in df.columns if "perf_base" in c])

    def test_duplicate_samples_use_mean(self):
        df = pd.DataFrame(
            {
                "file": ["c"] * 4 + ["d"] * 4,
                "name": ["c"] * 4 + ["d"] * 4,
                "mode": ["latency"] * 8,
                "cycles": [8.0, 10.0, 12.0, 10.0, 100.0, 100.0, 100.0, 100.0],
            }
        )
        _, out = cli.eval_events(df, ["cycles/'c'.cycles"])
        self.assertEqual(
            _df_col(df, out[0]),
            [0.8, 1.0, 1.2, 1.0, 10.0, 10.0, 10.0, 10.0],
        )

    def test_aggregate_speedup(self):
        from perf.pmc import _split_list

        df, evs = cli.eval_events(_df(), ["instructions/'base@1'.cycles"])
        out = cli._aggregate(df, ["file", "name", "mode"], evs, _split_list("min"))
        got = {(r["file"], r["stat"]): r[evs[0]] for _, r in out.iterrows()}
        self.assertAlmostEqual(got[("cur", "min")], 20.0 / 15.0)
        self.assertAlmostEqual(got[("base@1", "min")], 5.0 / 15.0)

    def test_aggregate_groups_by_mode(self):
        from perf.pmc import _split_list

        df = pd.DataFrame(
            {
                "file": ["b"] * 4,
                "name": ["f"] * 4,
                "mode": ["throughput", "latency", "throughput", "latency"],
                "duration_time": [100.0, 10.0, 110.0, 12.0],
            }
        )
        out = cli._aggregate(
            df, ["file", "name"], ["duration_time"], _split_list("min")
        )
        self.assertIn("mode", out.columns)
        got = {r["mode"]: r["duration_time"] for _, r in out.iterrows()}
        self.assertAlmostEqual(got["latency"], 10.0)
        self.assertAlmostEqual(got["throughput"], 100.0)

    def test_format_table_durations_per_operation(self):
        df = pd.DataFrame(
            {
                "file": ["b"],
                "name": ["f"],
                "mode": ["latency"],
                "stat": ["min"],
                "duration_time": [8.93],
                "duration_time/operations": [8.93],
            }
        )
        out = cli.format_table(df)
        self.assertTrue(str(out["duration_time"].iloc[0]).endswith("ns"))
        self.assertTrue(str(out["duration_time/operations"].iloc[0]).endswith("ns"))


class TestAggregateSampling(unittest.TestCase):
    def test_high_cardinality_groups_use_the_row_budget(self):
        from perf.pmc import _split_list

        n = 30000
        df = pd.DataFrame(
            {
                "file": ["a"] * n,
                "name": [f"n{i}" for i in range(n)],
                "mode": ["latency"] * n,
                "cycles": [float(i) for i in range(n)],
            }
        )
        out = cli._aggregate(
            df, ["file", "name", "mode"], ["cycles"], _split_list("min,max")
        )
        self.assertLessEqual(len(out), 40000)

    def test_small_groups_keep_a_per_group_sample(self):
        from perf.pmc import _split_list

        n = 25000
        df = pd.DataFrame(
            {
                "file": ["a"] * n,
                "name": [f"n{i % 2}" for i in range(n)],
                "mode": ["latency"] * n,
                "cycles": [float(i) for i in range(n)],
            }
        )
        out = cli._aggregate(
            df, ["file", "name", "mode"], ["cycles"], _split_list("min")
        )
        self.assertEqual(len(out), 2)


def _df_col(df, expr):
    df2, out = cli.eval_events(df, [expr])
    return df2[out[0]].tolist()


class TestEnvelope(unittest.TestCase):
    def _df(self):
        df = pd.DataFrame(
            {
                "file": ["branch@abc12345"] * 2,
                "name": ["fizz"] * 2,
                "mode": ["latency"] * 2,
                "duration_time": [2.0, 2.0],
            }
        )
        df = df.set_index(["file", "name", "mode"])
        df.attrs["data"] = {"reg": {"rdi": 5}, "mem": {}}
        df.attrs["config"] = {"samples": 100}
        df.attrs["info"] = {
            "cpu": {"arch": "x86_64"},
            "binary": {"path": "branch", "sha": "abc12345"},
        }
        return df

    def test_envelope_structure(self):
        env = _record_envelope(self._df())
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
        self.assertIn("id", env)
        self.assertNotIn("results", env)
        self.assertEqual(env["file"], "branch@abc12345")
        from perf.bench import _id_hash

        df = self._df()
        expected_id = _id_hash(
            df.attrs["data"], df.attrs["config"], df.attrs["info"]["binary"]
        )
        self.assertEqual(env["id"], expected_id)
        self.assertEqual(env["name"], f"fizz-{expected_id}")
        self.assertEqual(set(env["info"]), {"cpu", "hostname", "system"})
        self.assertEqual(
            env["output"],
            [
                {"mode": "latency", "duration_time": 2.0},
                {"mode": "latency", "duration_time": 2.0},
            ],
        )

    def test_load_reinflates(self):
        env = _record_envelope(self._df())
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "x.json").write_text(json.dumps(env), encoding="utf-8")
            loaded = cli.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(loaded["file"].tolist(), ["branch@abc12345"] * 2)
        self.assertEqual(loaded["name"].tolist(), [env["name"]] * 2)
        self.assertEqual(loaded["mode"].tolist(), ["latency"] * 2)
        self.assertTrue((loaded["time"] == env["time"]).all())

        payload = env["output"]
        self.assertEqual(set(payload[0]), {"mode", "duration_time"})


class TestGenericJsonLoad(unittest.TestCase):
    def _split_payload(self):
        return {
            "file": {str(i): "a" for i in range(20)},
            "name": {str(i): "f" for i in range(20)},
            "mode": {str(i): "latency" for i in range(20)},
            "cycles": {str(i): float(i) for i in range(20)},
        }

    def test_load_split_orientation_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "data.json").write_text(
                json.dumps(self._split_payload()), encoding="utf-8"
            )
            loaded = cli.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(len(loaded), 20)
        self.assertEqual(loaded["cycles"].tolist(), [float(i) for i in range(20)])

    def test_column_named_output_is_not_an_envelope(self):
        payload = {"output": {"0": "ok"}, "cycles": {"0": 1.0}}
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "data.json").write_text(json.dumps(payload), encoding="utf-8")
            loaded = cli.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(loaded["output"].tolist(), ["ok"])
        self.assertEqual(loaded["cycles"].tolist(), [1.0])

    def test_load_records_orientation_file(self):
        payload = [{"file": "a", "cycles": 1.0}, {"file": "a", "cycles": 2.0}]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "data.json").write_text(json.dumps(payload), encoding="utf-8")
            loaded = cli.load(SimpleNamespace(data=[tmp]))
        self.assertEqual(loaded["cycles"].tolist(), [1.0, 2.0])

    def test_load_split_orientation_stdin(self):
        import io
        import sys

        old = sys.stdin
        try:
            sys.stdin = io.StringIO(json.dumps(self._split_payload()))
            loaded = cli.load(SimpleNamespace(data=None))
        finally:
            sys.stdin = old
        self.assertEqual(len(loaded), 20)
        self.assertEqual(loaded["file"].unique().tolist(), ["a"])

    def test_load_records_orientation_stdin(self):
        import io
        import sys

        old = sys.stdin
        try:
            sys.stdin = io.StringIO(json.dumps([{"file": "a", "cycles": 3.0}]))
            loaded = cli.load(SimpleNamespace(data=None))
        finally:
            sys.stdin = old
        self.assertEqual(loaded["cycles"].tolist(), [3.0])


def _reject_constant(name):
    raise ValueError(f"non-JSON constant {name!r} in the envelope")


class TestOutputRoundTrip(unittest.TestCase):
    _SERIES = (
        ("latency", "config.backend.unroll.count", 5, 3.0, 1),
        ("latency", "config.backend.unroll.count", 5, 3.0, 1),
        ("throughput", "config.backend.loop.runs", 10, 3000.0, 1000),
        ("throughput", "config.backend.loop.runs", 10, 2600.0, 1000),
    )

    def _frame(self, series):
        rows = []
        for _i, (mode, col, value, cycles, iterations) in enumerate(series):
            rows.append(
                {
                    "file": None,
                    "name": "imul eax, 42",
                    "mode": mode,
                    col: value,
                    "config.dcache": "hot",
                    "config.dtlb.hit_rate": 50,
                    "iterations": iterations,
                    "operations": iterations,
                    "cycles": cycles,
                }
            )
        return pd.DataFrame(rows).set_index(["file", "name", "mode"])

    def _df(self):
        df = pd.concat([self._frame(self._SERIES[:2]), self._frame(self._SERIES[2:])])
        df.attrs["data"] = {"reg": {}, "mem": {}}
        df.attrs["config"] = {"dcache": "hot", "dtlb": {"hit_rate": 50}}
        df.attrs["info"] = {"cpu": {"arch": "x86_64"}}
        return df

    def _assert_same(self, got):
        want = self._df().reset_index()
        self.assertEqual(len(got), len(want))
        self.assertEqual(got["mode"].tolist(), want["mode"].tolist())
        for col in ("iterations", "operations", "cycles"):
            self.assertEqual(got[col].astype(float).tolist(), want[col].tolist(), col)
        for col in (
            "config.backend.unroll.count",
            "config.backend.loop.runs",
            "config.dcache",
            "config.dtlb.hit_rate",
        ):
            self._assert_column(got[col].tolist(), want[col].tolist(), col)

    def _assert_column(self, got, want, col):
        for a, b in zip(got, want):
            if pd.isna(b):
                self.assertTrue(pd.isna(a), f"{col}: {a!r} != {b!r}")
            else:
                self.assertEqual(a, b, col)

    def test_table_round_trip(self):
        rec = _as_records(self._df())
        text = cli.format_table(rec).to_string(index=False)
        self._assert_same(cli.table_to_df(text))

    def test_csv_duration_values_are_converted_to_ns(self):
        text = (
            "file,name,mode,operations,duration_time\n"
            "a.out,func,latency,1,3.00ns\n"
            "a.out,func,latency,1,1.50us\n"
        )
        df = cli.table_to_df(text)
        self.assertEqual(df["duration_time"].tolist(), [3.0, 1500.0])
        self.assertTrue(pd.api.types.is_numeric_dtype(df["duration_time"]))

    def test_envelope_round_trip(self):
        df = self._df()
        env = json.loads(to_json(df))
        self.assertEqual(
            env["output"][0]["config"]["backend"], {"unroll": {"count": 5.0}}
        )
        self.assertEqual(
            env["output"][2]["config"]["backend"], {"loop": {"runs": 10.0}}
        )
        self.assertEqual(env["output"][0]["config"]["dtlb"], {"hit_rate": 50})
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "x.json").write_text(json.dumps(env), encoding="utf-8")
            loaded = cli.load(SimpleNamespace(data=[tmp]))
        self._assert_same(loaded)

    def test_unread_counters_are_null_not_zero(self):
        df = self._df()
        df["cycles"] = [3.0, float("nan"), float("nan"), 2600.0]
        env = json.loads(to_json(df))
        self.assertEqual(
            [row["cycles"] for row in env["output"]], [3.0, None, None, 2600.0]
        )
        text = to_json(df)
        json.loads(text, parse_constant=_reject_constant)


class TestThreadsView(unittest.TestCase):
    def _df(self):
        return pd.DataFrame(
            {
                "file": ["a"] * 4,
                "name": ["n"] * 4,
                "mode": ["latency"] * 4,
                "operations": [1, 1, 1, 1],
                "threads": [1, 1, 2, 2],
                "cycles": [10.0, 20.0, 20.0, 40.0],
            }
        )

    def test_derived_includes_threads(self):
        derived = cli.derived_metrics(self._df())
        self.assertIn("cycles/threads", derived)
        self.assertIn("cycles/operations/threads", derived)

    def test_eval_threads_expression(self):
        df, out = cli.eval_events(self._df(), ["cycles/operations/threads"])
        self.assertEqual(out, ["cycles/operations/threads"])
        self.assertEqual(df[out[0]].tolist(), [10.0, 20.0, 10.0, 20.0])

    def test_groupby_threads(self):
        df = self._df()
        grouped = df.groupby("threads")["cycles"].mean()
        self.assertEqual(grouped.loc[1], 15.0)
        self.assertEqual(grouped.loc[2], 30.0)


class TestCompareView(unittest.TestCase):
    def _df(self):
        return pd.DataFrame(
            {
                "baseline": ["a", "a"],
                "challenger": ["b", "c"],
                "event": ["cycles", "cycles"],
                "diff": [-2.0, 3.0],
                "p_value": [0.1, 0.01],
            }
        )

    def test_compare_view_passes_plain_text_through(self):
        import io
        from unittest.mock import patch

        args = SimpleNamespace(
            event=None,
            groupby=None,
            stat=None,
            sort_by=None,
            json=False,
            interactive=False,
        )
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            handled = cli._view_compare(args, self._df(), raw="raw table\n")
        self.assertTrue(handled)
        self.assertEqual(buf.getvalue(), "raw table\n")

    def test_compare_view_filter_blocks_raw_passthrough(self):
        from unittest.mock import patch

        args = SimpleNamespace(
            event=None,
            groupby=None,
            stat=None,
            sort_by=None,
            json=False,
            interactive=False,
            filter="diff > 0",
        )
        with patch.object(cli, "print_table") as table:
            handled = cli._view_compare(args, self._df(), raw="raw table\n")
        self.assertTrue(handled)
        table.assert_called_once()

    def test_compare_view_dispatches_and_sorts_json(self):
        import io
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "compare.json")
            path.write_text(
                json.dumps(self._df().to_dict(orient="records")),
                encoding="utf-8",
            )
            args = SimpleNamespace(
                paths=[str(path)],
                data=None,
                event=None,
                filter=None,
                sort_by="-diff",
                json=True,
                interactive=False,
            )
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                cli.main(args)
        records = json.loads(buf.getvalue())
        self.assertEqual([row["challenger"] for row in records], ["c", "b"])

    def test_compare_view_returns_false_for_custom_options(self):

        df = self._df()
        self.assertFalse(cli._view_compare(SimpleNamespace(event=["cycles"]), df))
        self.assertFalse(
            cli._view_compare(SimpleNamespace(event=None, groupby="name"), df)
        )
        self.assertFalse(
            cli._view_compare(SimpleNamespace(event=None, groupby=None, stat="min"), df)
        )

    def test_compare_view_interactive_embeds_and_prints_json(self):
        import io
        from unittest.mock import patch

        args = SimpleNamespace(
            event=None,
            groupby=None,
            stat=None,
            sort_by="diff",
            json=False,
            interactive=True,
        )
        with (
            patch.object(cli, "print_table") as table,
            patch.object(cli, "embed") as embed,
        ):
            handled = cli._view_compare(args, self._df(), raw="[1]")
        self.assertTrue(handled)
        table.assert_called_once()
        embed.assert_called_once()
        args.json = True
        args.interactive = False
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            handled = cli._view_compare(args, self._df())
        self.assertTrue(handled)
        self.assertEqual(
            [row["challenger"] for row in json.loads(buf.getvalue())], ["b", "c"]
        )


class TestAnalyzeView(unittest.TestCase):
    def _df(self):
        import perf

        return perf.analyze(
            target={"asm": "mov eax, 42; add eax, ebx"},
            event=["index", "assembly-intel", "size", "latency", "throughput"],
        )

    def _args(self, paths=(), **kw):
        base = {
            "paths": list(paths),
            "data": None,
            "event": None,
            "filter": None,
            "sort_by": None,
            "json": False,
            "interactive": False,
        }
        base.update(kw)
        return SimpleNamespace(**base)

    def _run(self, args):
        import io
        from unittest.mock import patch

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            cli.main(args)
        return buf.getvalue()

    def test_analyze_envelope_renders_like_analyze(self):
        from perf.mca import format_analyze_table

        df = self._df()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "analyze.json")
            path.write_text(json.dumps(_record_envelope(df)), encoding="utf-8")
            text = self._run(self._args([str(path)]))
        self.assertEqual(text, f"{format_analyze_table(df)}\n")

    def test_analyze_envelope_filter_keeps_matching_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "analyze.json")
            path.write_text(json.dumps(_record_envelope(self._df())), encoding="utf-8")
            text = self._run(self._args([str(path)], filter="size > 2"))
        self.assertIn("mov eax", text)
        self.assertNotIn("add eax", text)

    def test_analyze_view_expands_auto_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "analyze.json")
            path.write_text(json.dumps(_record_envelope(self._df())), encoding="utf-8")
            text = self._run(self._args([str(path)], event=["auto"]))
        self.assertIn("throughput", text)

    def test_analyze_envelope_event_selects_and_evaluates(self):
        import re

        df = self._df()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "analyze.json")
            path.write_text(json.dumps(_record_envelope(df)), encoding="utf-8")
            selected = self._run(self._args([str(path)], event=["assembly-intel"]))
            computed = self._run(self._args([str(path)], event=["size/throughput"]))
        self.assertTrue(selected.startswith(".intel_syntax\nmov eax, 0x2a\n"))
        self.assertIn("size/throughput", computed)
        nums = [float(n) for n in re.findall(r"\d+\.\d+", computed)]
        self.assertEqual(len(nums), len(df))
        for got, want in zip(nums, df["size"] / df["throughput"]):
            self.assertAlmostEqual(got, want, places=2)
        self.assertNotIn("assembly-intel", computed)

    def test_analyze_table_pipe_echoes_like_analyze(self):
        import io
        from unittest.mock import patch

        from perf.mca import format_analyze_table

        df = self._df()
        raw = f"{format_analyze_table(df)}\n"
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(raw)), patch("sys.stdout", buf):
            cli.main(self._args())
        self.assertEqual(buf.getvalue(), raw)

    def test_analyze_envelope_drops_legacy_inline_source_metadata(self):
        df = pd.DataFrame({"index": [0], "assembly-intel": ["ret"]})
        df.attrs["analyze"] = True
        df.attrs["debug"] = [("a.c", 3, "return 0;")]
        df.attrs["decompile"] = "int f() { return 0; }"
        env = _record_envelope(df)
        self.assertNotIn("debug", env["analyze"])
        self.assertNotIn("decompile", env["analyze"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "analyze.json")
            path.write_text(json.dumps(env), encoding="utf-8")
            loaded = cli.load(SimpleNamespace(data=[str(path)]))
            rendered = self._run(self._args([str(path)], event=["assembly-intel"]))
        self.assertTrue(loaded.attrs.get("analyze"))
        self.assertNotIn("debug", loaded.attrs)
        self.assertNotIn("decompile", loaded.attrs)
        self.assertNotIn("return 0;", rendered)

    def test_analyze_envelope_sort_json_and_missing_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "analyze.json")
            path.write_text(json.dumps(_record_envelope(self._df())), encoding="utf-8")
            sorted_text = self._run(self._args([str(path)], sort_by="size"))
            json_text = self._run(self._args([str(path)], json=True))
            with self.assertRaises(SystemExit):
                self._run(self._args([str(path)], event=["boguscol"]))
        self.assertLess(sorted_text.index("add eax"), sorted_text.index("mov eax"))
        records = json.loads(json_text)
        self.assertEqual([row["index"] for row in records], [0, 1])
        self.assertEqual(records[0]["size"], 5)

    def test_analyze_view_tolerates_missing_interactive_attr(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "analyze.json")
            path.write_text(json.dumps(_record_envelope(self._df())), encoding="utf-8")
            view_args = self._args([str(path)])
            del view_args.interactive
            text = self._run(view_args)
        self.assertIn("mov eax", text)

    def test_merged_analyze_envelopes_restore_analyze_attrs(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for part in ("a", "b"):
                path = Path(tmp, f"{part}.json")
                path.write_text(
                    json.dumps(_record_envelope(self._df())), encoding="utf-8"
                )
                paths.append(str(path))
            loaded = cli.load(SimpleNamespace(data=paths))
        self.assertTrue(loaded.attrs.get("analyze"))
        self.assertEqual(
            loaded.attrs.get("analyze_columns"),
            ["index", "assembly-intel", "size", "latency", "throughput"],
        )
        self.assertEqual(len(loaded), 4)

    def test_legacy_analyze_json_does_not_inline_source_code(self):
        env = _record_envelope(self._df())
        env["analyze"]["debug"] = [["a.c", 3, "return 0;"]]
        env["analyze"]["decompile"] = "int f() { return 0; }"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "analyze.json")
            path.write_text(json.dumps(env), encoding="utf-8")
            text = self._run(self._args([str(path)], event=["assembly-intel"]))
        self.assertTrue(text.startswith(".intel_syntax\nmov eax, 0x2a\n"))
        self.assertNotIn("return 0;", text)
        self.assertNotIn("int f()", text)


if __name__ == "__main__":
    unittest.main()
