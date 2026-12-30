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

import io
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd

import perf
import perf.cfg as _cfg
import perf.data as pr

_SAMPLES = (
    "# ========\n"
    "# captured on: 2026-09-08\n"
    "#\n"
    "       perf-exec 2631 425759.959363:          1 cpu_core/cycles/:  "
    "ffffffff9d140c27 [unknown] ([unknown])\n"
    "         python3 2632 425759.960681:    6169252 cycles:ppp:  "
    "7ffff7970e93 __memcmp_avx2_movbe (/usr/lib/x86_64-linux-gnu/libc.so.6)\n"
    "            perf 2633 425759.959502:    5519178 instructions:  "
    "4d1642 [unknown] (/usr/bin/python3.12)\n"
)


class TestIsRecord(unittest.TestCase):
    def test_magic_detected(self):
        with tempfile.TemporaryDirectory() as d:
            for magic in (b"PERFILE1", b"PERFILE2"):
                p = Path(d) / f"pd_{magic[:7].decode()}"
                p.write_bytes(magic + b"rest")
                self.assertTrue(pr.is_record(p))

    def test_non_record_files(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "data.json"
            p.write_bytes(b'[{"cycles": 1}]')
            self.assertFalse(pr.is_record(p))
            self.assertFalse(pr.is_record(Path(d) / "missing"))


class TestParseLines(unittest.TestCase):
    def test_parses_samples(self):
        df = pr._parse_lines(_SAMPLES)
        self.assertEqual(len(df), 3)
        self.assertEqual(list(df.columns), pr._FIELDS.split(","))
        self.assertEqual(df["comm"].tolist(), ["perf-exec", "python3", "perf"])
        self.assertEqual(df["pid"].tolist(), [2631, 2632, 2633])
        self.assertEqual(df["period"].tolist(), [1, 6169252, 5519178])
        self.assertEqual(df["event"].tolist(), ["cycles", "cycles", "instructions"])
        self.assertEqual(df["ip"].iloc[0], int("ffffffff9d140c27", 16))
        self.assertEqual(df["sym"].iloc[1], "__memcmp_avx2_movbe")
        self.assertEqual(df["dso"].iloc[1], "/usr/lib/x86_64-linux-gnu/libc.so.6")
        self.assertEqual(df["sym"].iloc[0], "[unknown]")

    def test_norm_event_strips_pmu_and_modifiers(self):
        self.assertEqual(pr._norm_event("cycles"), "cycles")
        self.assertEqual(pr._norm_event("cpu_core/cycles/"), "cycles")
        self.assertEqual(
            pr._norm_event("cpu_core/topdown-fe-bound/"), "topdown-fe-bound"
        )
        self.assertEqual(pr._norm_event("cycles:ppp"), "cycles")

    def test_norm_event_keeps_tracepoint_names(self):
        self.assertEqual(pr._norm_event("sched:sched_switch"), "sched:sched_switch")
        self.assertEqual(
            pr._norm_event("syscalls:sys_enter_openat"), "syscalls:sys_enter_openat"
        )

    def test_comm_with_spaces(self):
        df = pr._parse_lines(
            "Web Content 1234 100.000000: 1 cycles: "
            "ffffffff81000000 foo (/usr/bin/app)\n"
        )
        self.assertEqual(len(df), 1)
        self.assertEqual(df["comm"].iloc[0], "Web Content")

    def test_custom_fields_select_columns(self):
        df = pr._parse_lines(
            "       perf 2633 425759.959502: 5519178 instructions: "
            "4d1642 [unknown] (/usr/bin/python3.12)\n",
            "comm,pid,time,period,event,ip",
        )
        self.assertEqual(
            list(df.columns), ["comm", "pid", "time", "period", "event", "ip"]
        )
        self.assertEqual(df["event"].iloc[0], "instructions")

    def test_custom_fields_deduplicate_names(self):
        df = pr._parse_lines("1 Web Content\n", "pid,comm,comm")
        self.assertEqual(list(df.columns), ["pid", "comm"])
        self.assertEqual(df["comm"].iloc[0], "Web Content")


class TestSamples(unittest.TestCase):
    @patch("perf.data.subprocess.run")
    def test_calls_perf_script(self, run):
        proc = Mock(returncode=0, stdout=_SAMPLES, stderr="")
        run.return_value = proc
        df = pr.samples("perf.data", bin="/usr/bin/perf")
        self.assertEqual(len(df), 3)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:5], ["/usr/bin/perf", "script", "-i", "perf.data", "-F"])
        self.assertEqual(df["event"].tolist(), ["cycles", "cycles", "instructions"])

    @patch("perf.data.subprocess.run")
    def test_raises_on_failure(self, run):
        proc = Mock(returncode=1, stdout="", stderr="boom")
        run.return_value = proc
        with self.assertRaises(RuntimeError):
            pr.samples("perf.data", bin="/usr/bin/perf")


class TestMetrics(unittest.TestCase):
    def test_widens_into_event_columns(self):
        long = pd.DataFrame(
            {
                "file": ["a", "a", "a", "a"],
                "time": [1, 2, 3, 4],
                "event": ["cycles", "cycles", "instructions", "cycles"],
                "period": [10, 20, 30, 40],
            }
        )
        wide = pr.metrics(long)
        self.assertIn("cycles", wide.columns)
        self.assertIn("instructions", wide.columns)
        self.assertEqual([v for v in wide["cycles"] if pd.notna(v)], [10.0, 20.0, 40.0])
        self.assertEqual([v for v in wide["instructions"] if pd.notna(v)], [30.0])

    def test_filters_requested_events(self):
        long = pd.DataFrame(
            {
                "time": [1, 2],
                "event": ["cycles", "instructions"],
                "period": [10, 20],
            }
        )
        wide = pr.metrics(long, ["cycles"])
        self.assertEqual(wide.columns.tolist(), ["time", "cycles"])
        self.assertEqual([v for v in wide["cycles"] if pd.notna(v)], [10.0])

    def test_noop_without_event(self):
        df = pd.DataFrame({"a": [1]})
        self.assertIs(pr.metrics(df), df)


class TestParse(unittest.TestCase):
    @patch("perf.data.samples")
    def test_concats_files_with_file_column(self, samples):
        samples.side_effect = [
            pr._parse_lines(_SAMPLES),
            pr._parse_lines(_SAMPLES),
        ]
        df = pr.parse(["perf.data", "perf.data.old"])
        self.assertEqual(len(df), 6)
        self.assertCountEqual(df["file"].unique(), ["perf.data", "perf.data.old"])
        self.assertIn("cycles", df.columns)
        self.assertIn("instructions", df.columns)


class TestQueryMembership(unittest.TestCase):
    def _df(self):
        return pd.DataFrame(
            {
                "assembly": ["a", "b", "c"],
                "sym": ["4 in cycles", "other", "x"],
                "data.rdi": [[15], [15], [16]],
                "data.0x10": [[1], [2], [3]],
                "cycles": [1.0, 2.0, 3.0],
                "size": [1, 2, 3],
            }
        )

    def test_membership_over_a_list_column(self):
        out = pr.query(self._df(), "15 in `data.rdi`")
        self.assertEqual(out["assembly"].tolist(), ["a", "b"])
        out = pr.query(self._df(), "16 in `data.rdi` and size > 0")
        self.assertEqual(out["assembly"].tolist(), ["c"])

    def test_membership_over_a_plain_column(self):
        out = pr.query(self._df(), "2 in cycles")
        self.assertEqual(out["assembly"].tolist(), ["b"])

    def test_float_and_hex_literals(self):
        self.assertTrue(pr.query(self._df(), "2.5 in `data.rdi`").empty)
        self.assertTrue(pr.query(self._df(), "1e3 in cycles").empty)
        self.assertTrue(pr.query(self._df(), "0x9 in cycles").empty)
        self.assertEqual(
            pr.query(self._df(), "0x2 in cycles")["assembly"].tolist(), ["b"]
        )

    def test_string_literals_are_untouched(self):
        out = pr.query(self._df(), "sym == '4 in cycles'")
        self.assertEqual(out["assembly"].tolist(), ["a"])

    def test_plain_filter_still_works(self):
        out = pr.query(self._df(), "size > 1")
        self.assertEqual(out["assembly"].tolist(), ["b", "c"])


class TestFindSystemPerf(unittest.TestCase):
    def test_searches_path_then_fallbacks(self):
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "perf")
            Path(fake).touch()
            os.chmod(fake, 0o755)
            with patch.object(pr.os, "get_exec_path", return_value=[d]):
                self.assertEqual(pr._system_perf(), fake)

    def test_submodule_is_not_a_top_level_export(self):
        self.assertIs(perf.data, pr)
        self.assertIs(perf.data.samples, pr.samples)
        self.assertFalse(hasattr(perf, "samples"))
        self.assertNotIn("data", perf.__all__)
        self.assertNotIn("samples", perf.__all__)


class TestQuoteColumns(unittest.TestCase):
    def test_plain_identifier_untouched(self):
        df = pd.DataFrame({"cycles": [1]})
        self.assertEqual(pr.quote_columns(df, "cycles > 0"), "cycles > 0")

    def test_dotted_column_quoted(self):
        df = pd.DataFrame({"data.rdi": [[15]]})
        self.assertEqual(pr.quote_columns(df, "data.rdi == 1"), "`data.rdi` == 1")

    def test_already_quoted_not_double_quoted(self):
        df = pd.DataFrame({"data.rdi": [[15]]})
        self.assertEqual(pr.quote_columns(df, "`data.rdi` == 1"), "`data.rdi` == 1")

    def test_unknown_name_untouched(self):
        df = pd.DataFrame({"cycles": [1]})
        self.assertEqual(pr.quote_columns(df, "nope > 0"), "nope > 0")

    def test_hyphenated_column_next_to_operator(self):
        df = pd.DataFrame({"operations": [1], "context-switches": [2]})
        self.assertEqual(
            pr.quote_columns(df, "context-switches/operations"),
            "`context-switches`/operations",
        )

    def test_string_literal_is_untouched(self):
        df = pd.DataFrame({"data.rdi": [[1]], "sym": ["see data.rdi"]})
        self.assertEqual(
            pr.quote_columns(df, 'sym == "see data.rdi"'),
            'sym == "see data.rdi"',
        )


class TestEnvelopeHelpers(unittest.TestCase):
    def test_envelope_columns_data_buckets(self):
        self.assertEqual(
            pr._envelope_columns({"data": {"reg": {"rdi": 1}, "x": 2}}),
            {"data.rdi": 1, "data.x": 2},
        )

    def test_envelope_frame_shared_only(self):
        df = pr.envelope_frame({"output": [], "shared": {"mode": "latency"}})
        self.assertEqual(len(df), 1)
        self.assertEqual(df.iloc[0]["mode"], "latency")

    def test_envelope_frame_empty(self):
        self.assertTrue(pr.envelope_frame({"output": [], "shared": {}}).empty)

    def test_is_record_str_path(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "rec"
            p.write_bytes(b"PERFILE1rest")
            self.assertTrue(pr.is_record(str(p)))
            self.assertTrue(pr.is_record(p))

    def test_metrics_empty_events(self):

        df = pd.DataFrame({"event": ["cycles"], "period": [1]})
        self.assertTrue(pr.metrics(df, []).equals(df))
        self.assertTrue(pr.metrics(df, ["nope"]).equals(df))


class TestJsonFrame(unittest.TestCase):
    def test_split_orientation_does_not_expand_columns(self):
        payload = {
            "file": {str(i): "a" for i in range(50)},
            "cycles": {str(i): float(i) for i in range(50)},
        }
        with patch(
            "pandas.json_normalize", side_effect=AssertionError("must not normalize")
        ):
            df = pr.json_frame(payload)
        self.assertEqual(df.shape, (50, 2))
        self.assertEqual(df["cycles"].tolist(), [float(i) for i in range(50)])

    def test_records_orientation(self):
        df = pr.json_frame([{"a": 1, "b": 2}, {"a": 3, "b": 4}])
        self.assertEqual(df["a"].tolist(), [1, 3])

    def test_columns_orientation(self):
        df = pr.json_frame({"a": [1, 2], "b": [3, 4]})
        self.assertEqual(df.to_dict(orient="list"), {"a": [1, 2], "b": [3, 4]})

    def test_split_with_index_and_columns(self):
        df = pr.json_frame(
            {"columns": ["a", "b"], "index": [10, 11], "data": [[1, 2], [3, 4]]}
        )
        self.assertEqual(df.index.tolist(), [10, 11])
        self.assertEqual(df["b"].tolist(), [2, 4])

    def test_split_without_index(self):
        df = pr.json_frame({"columns": ["a", "b"], "data": [[1, 2], [3, 4]]})
        self.assertEqual(df.columns.tolist(), ["a", "b"])
        self.assertEqual(df["b"].tolist(), [2, 4])

    def test_table_schema_orientation(self):
        df = pr.json_frame(
            {
                "schema": {"fields": [{"name": "a"}, {"name": "b"}]},
                "data": [[1, 2], [3, 4]],
            }
        )
        self.assertEqual(df.columns.tolist(), ["a", "b"])
        self.assertEqual(df["a"].tolist(), [1, 3])

    def test_table_schema_orientation_with_record_rows(self):
        df = pr.json_frame(
            {
                "schema": {
                    "fields": [
                        {"name": "index"},
                        {"name": "a"},
                        {"name": "b"},
                    ]
                },
                "data": [
                    {"index": 0, "a": 1, "b": 2},
                    {"index": 1, "a": 3, "b": 4},
                ],
            }
        )
        self.assertEqual(df.columns.tolist(), ["index", "a", "b"])
        self.assertEqual(df["b"].tolist(), [2, 4])

    def test_malformed_table_schema_orientation_is_empty(self):
        frame = pr.json_frame(
            {
                "schema": {"fields": [{"name": "a"}, {"name": "b"}]},
                "data": [[1]],
            }
        )
        self.assertTrue(frame.empty)

    def test_empty_table_schema_keeps_columns(self):
        frame = pr.json_frame(
            {
                "schema": {"fields": [{"name": "a"}, {"name": "b"}]},
                "data": [],
            }
        )
        self.assertEqual(frame.columns.tolist(), ["a", "b"])
        self.assertTrue(frame.empty)

    def test_nested_records_are_found(self):
        df = pr.json_frame({"meta": {"x": 1}, "rows": [{"a": 1}, {"a": 2}]})
        self.assertEqual(df["a"].tolist(), [1, 2])

    def test_unequal_nested_dicts_are_normalized(self):
        df = pr.json_frame({"info": {"cpu": "x"}, "data": {"rows": 2}})
        self.assertEqual(df["info.cpu"].tolist(), ["x"])
        self.assertEqual(df["data.rows"].tolist(), [2])

    def test_scalar_mapping_is_one_row(self):
        df = pr.json_frame({"a": 1, "b": "x"})
        self.assertEqual(df.to_dict(orient="list"), {"a": [1], "b": ["x"]})

    def test_list_of_lists(self):
        df = pr.json_frame([[1, 2], [3, 4]])
        self.assertEqual(df.shape, (2, 2))

    def test_empty_payloads(self):
        self.assertTrue(pr.json_frame({}).empty)
        self.assertTrue(pr.json_frame([]).empty)
        self.assertTrue(pr.json_frame(None).empty)
        self.assertTrue(pr.json_frame("text").empty)

    def test_dataframe_passthrough(self):
        frame = pd.DataFrame({"a": [1]})
        self.assertIs(pr.json_frame(frame), frame)

    def test_loads_json_parses_json(self):
        self.assertEqual(pr.loads_json('{"a": 1}'), {"a": 1})

    def test_loads_json_rejects_invalid_text(self):
        with self.assertRaises(ValueError):
            pr.loads_json("{")

    def test_large_mixed_payload_skips_json_normalize(self):
        payload = {"meta": list(range(2500)), "x": 1}
        with patch(
            "pandas.json_normalize", side_effect=AssertionError("must not normalize")
        ):
            frame = pr.json_frame(payload)
        self.assertEqual(len(frame), 1)
        self.assertEqual(frame["x"].tolist(), [1])

    def test_malformed_split_orientation_is_empty(self):
        frame = pr.json_frame({"columns": ["a", "b"], "data": [[1]]})
        self.assertTrue(frame.empty)

    def test_ragged_columns_orientation_is_empty(self):
        frame = pr.json_frame({"a": [1, 2], "b": [3]})
        self.assertTrue(frame.empty)


class TestStdinIsPipe(unittest.TestCase):
    @staticmethod
    def _stdin(tty):
        stdin = Mock()
        stdin.isatty.return_value = tty
        stdin.fileno.return_value = 0
        return stdin

    def test_tty_is_not_pipe(self):
        with patch.object(pr.sys, "stdin", self._stdin(True)):
            self.assertFalse(pr.stdin_is_pipe())

    def test_fifo_is_pipe(self):
        with (
            patch.object(pr.sys, "stdin", self._stdin(False)),
            patch.object(pr.os, "fstat", return_value=Mock(st_mode=stat.S_IFIFO)),
        ):
            self.assertTrue(pr.stdin_is_pipe())

    def test_regular_file_is_pipe(self):
        with (
            patch.object(pr.sys, "stdin", self._stdin(False)),
            patch.object(pr.os, "fstat", return_value=Mock(st_mode=stat.S_IFREG)),
        ):
            self.assertTrue(pr.stdin_is_pipe())

    def test_character_device_is_not_pipe(self):
        with (
            patch.object(pr.sys, "stdin", self._stdin(False)),
            patch.object(pr.os, "fstat", return_value=Mock(st_mode=stat.S_IFCHR)),
        ):
            self.assertFalse(pr.stdin_is_pipe())

    def test_unknown_stdin_is_treated_as_pipe(self):
        stdin = self._stdin(False)
        stdin.isatty.side_effect = RuntimeError("no tty")
        with patch.object(pr.sys, "stdin", stdin):
            self.assertTrue(pr.stdin_is_pipe())
        with (
            patch.object(pr.sys, "stdin", self._stdin(False)),
            patch.object(pr.os, "fstat", side_effect=OSError("closed")),
        ):
            self.assertTrue(pr.stdin_is_pipe())

    def test_empty_pipe_reports_no_input(self):
        buf = io.StringIO("")
        args = Mock(data=None)
        with (
            patch.object(pr.sys, "stdin", buf),
            patch.object(buf, "isatty", return_value=False),
            patch.object(pr, "stdin_is_pipe", return_value=True),
        ):
            with self.assertRaises(SystemExit) as ex:
                pr.load(args)
        self.assertIn("no data received on stdin", str(ex.exception))


class TestIsRecordInvalidInputs(unittest.TestCase):
    def test_is_record_rejects_none_and_missing(self):
        self.assertFalse(pr.is_record(None))
        self.assertFalse(pr.is_record(12345))
        self.assertFalse(pr.is_record("/nonexistent/path/perf.data"))


class TestParseFileColumn(unittest.TestCase):
    def test_parse_does_not_fail_when_file_column_present(self):

        base = pr._parse_lines(
            "  proc 1 1.0: 1 cycles: 1234 sym (dso)\n"
            "  proc 1 1.0: 2 instructions: 1234 sym (dso)\n"
        )
        with patch("perf.data.samples", return_value=base):
            df = pr.parse(["a", "b"])
        self.assertIn("file", df.columns)
        self.assertEqual(set(df["file"].unique()), {"a", "b"})


class TestEnvelopeFrameBranches(unittest.TestCase):
    def test_output_rows_are_flattened_with_shared_columns(self):
        payload = {
            "output": [
                {"mode": "latency", "cycles": 1, "data": {"reg": {"rdi": 5}}},
                {"mode": "latency", "cycles": 2, "data": {"mem": {"0x10": 3}}},
            ],
            "shared": {"id": "x", "mode": "shared"},
        }
        df = pr.envelope_frame(payload)
        self.assertEqual(df["cycles"].tolist(), [1, 2])
        self.assertEqual(df["data.rdi"].tolist()[0], 5)
        self.assertEqual(df["data.0x10"].tolist()[1], 3)
        self.assertEqual(df["id"].tolist(), ["x", "x"])
        self.assertEqual(df["mode"].tolist(), ["latency", "latency"])

    def test_missing_shared_columns_are_appended(self):
        payload = {
            "output": [{"cycles": 1}, {"cycles": 2}],
            "shared": {
                "scalar": 7,
                "values": [1, 2],
                "mapping": {0: 10, 1: 20},
                "series": pd.Series([4, 5]),
            },
        }
        df = pr.envelope_frame(payload)
        self.assertEqual(df["scalar"].tolist(), [7, 7])
        self.assertEqual(df["values"].tolist(), [1, 2])
        self.assertEqual(df["mapping.0"].tolist(), [10, 10])
        self.assertEqual(df["mapping.1"].tolist(), [20, 20])
        self.assertEqual(df["series"].tolist(), [4, 5])

    def test_missing_shared_columns_manual_fallback(self):
        payload = {
            "output": [{"cycles": 1}, {"cycles": 2}],
            "shared": {
                "scalar": 7,
                "values": [1, 2],
                "wrong_length": [1, 2, 3],
                "mapping": {0: 10, 1: 20},
                "series": pd.Series([4, 5]),
            },
        }
        df = pr.envelope_frame(payload)
        self.assertEqual(df["scalar"].tolist(), [7, 7])
        self.assertEqual(df["values"].tolist(), [1, 2])
        self.assertEqual(df["mapping.0"].tolist(), [10, 10])
        self.assertEqual(df["mapping.1"].tolist(), [20, 20])
        self.assertEqual(df["series"].tolist(), [4, 5])
        self.assertNotIn("wrong_length", df.columns)

    def test_output_frame_construction_fallback(self):
        real_frame = pd.DataFrame

        def fake_frame(*args, **kwargs):
            if args and isinstance(args[0], list):
                raise RuntimeError("cannot build")
            return real_frame(*args, **kwargs)

        rows = [{"a": 1}, {"a": 2, "b": 3}, {"c": 4}]
        with patch("pandas.DataFrame", side_effect=fake_frame):
            df = pr.envelope_frame({"output": rows, "shared": {}})
        self.assertEqual(df["a"].iloc[:2].tolist(), [1.0, 2.0])
        self.assertTrue(pd.isna(df["a"].iloc[2]))
        self.assertEqual(df["b"].iloc[1], 3.0)
        self.assertTrue(pd.isna(df["b"].iloc[0]))
        self.assertEqual(df["c"].iloc[2], 4.0)
        self.assertTrue(pd.isna(df["c"].iloc[0]))

    def test_envelope_output_without_rows_uses_shared(self):
        df = pr.envelope_frame({"output": [], "shared": {"config": {"a": 1}}})
        self.assertEqual(df["config.a"].tolist(), [1])


class TestDataParsingBranches(unittest.TestCase):
    def setUp(self):
        pr._system_perf.cache_clear()

    def tearDown(self):
        pr._system_perf.cache_clear()

    def test_system_perf_falls_back_to_standard_paths(self):
        with (
            patch("os.get_exec_path", return_value=[]),
            patch("os.path.isfile", side_effect=lambda p: p == "/usr/bin/perf"),
            patch("os.access", return_value=True),
        ):
            self.assertEqual(pr._system_perf(), "/usr/bin/perf")

    def test_system_perf_returns_none_when_missing(self):
        with (
            patch("os.get_exec_path", return_value=[]),
            patch("os.path.isfile", return_value=False),
        ):
            self.assertIsNone(pr._system_perf())

    def test_system_perf_skips_non_executable_path_entries(self):
        with (
            patch("os.get_exec_path", return_value=["/bin"]),
            patch("os.path.isfile", return_value=True),
            patch("os.access", return_value=False),
        ):
            self.assertIsNone(pr._system_perf())

    def test_samples_without_perf_binary_raises(self):
        with patch.object(pr, "_system_perf", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                pr.samples("perf.data")
        self.assertIn("system perf not found", str(ctx.exception))

    @patch("perf.data.subprocess.run")
    def test_samples_accepts_string_fields(self, run):
        run.return_value = Mock(returncode=0, stdout=_SAMPLES, stderr="")
        pr.samples("perf.data", bin="/usr/bin/perf", fields="comm,pid")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[-1], "comm,pid")

    @patch("perf.data.subprocess.run")
    def test_samples_failure_without_stderr_uses_stdout(self, run):
        run.return_value = Mock(returncode=1, stdout="stdout detail", stderr="")
        with self.assertRaises(RuntimeError) as ctx:
            pr.samples("perf.data", bin="/usr/bin/perf")
        self.assertIn("stdout detail", str(ctx.exception))

    def test_metrics_without_key_columns_returns_input(self):
        df = pd.DataFrame({"event": ["cycles", "cycles"], "period": [1, 2]})
        self.assertIs(pr.metrics(df), df)

    @patch("perf.data.samples")
    def test_parse_without_rows_returns_schema(self, samples):
        samples.return_value = pd.DataFrame()
        df = pr.parse(["a.data"])
        self.assertTrue(df.empty)
        self.assertEqual(list(df.columns), ["file"] + pr._FIELDS.split(","))

    @patch("perf.data.samples")
    def test_parse_keeps_file_column_first(self, samples):
        frame = pd.DataFrame({"cycles": [1], "file": ["existing"]})
        samples.return_value = frame
        df = pr.parse(["new.data"])
        self.assertEqual(df["file"].tolist(), ["new.data"])
        self.assertEqual(df.columns[0], "file")

    def test_flatten_into_respects_data_buckets(self):
        out = {}
        pr._flatten_into(
            "data",
            {
                "reg": {"rdi": 1},
                "mem": {"0x10": 2},
                "plain": {"x": 3},
                "scalar": 4,
            },
            out,
            buckets=True,
        )
        self.assertEqual(
            out,
            {"data.rdi": 1, "data.0x10": 2, "data.plain.x": 3, "data.scalar": 4},
        )

    def test_scalar_conversions(self):
        self.assertEqual(pr._scalar("'abc'"), "abc")
        self.assertEqual(pr._scalar('"def"'), "def")
        self.assertEqual(pr._scalar("0x10"), 16)
        self.assertEqual(pr._scalar("12"), 12)
        self.assertEqual(pr._scalar("1.5"), 1.5)
        self.assertEqual(pr._scalar("plain"), "plain")

    def test_members_plain_and_container_columns(self):
        plain = pd.Series([1, 2, 3])
        self.assertEqual(pr._members(plain, "2").tolist(), [False, True, False])
        containers = pd.Series([[1, 2], [3], "x"])
        self.assertEqual(pr._members(containers, "1").tolist(), [True, False, False])
        self.assertEqual(
            pr._members(pd.Series(["None", 1]), "None").tolist(), [True, False]
        )

    def test_members_falls_back_when_isin_fails(self):
        frame = pd.Series([1, 2, 3])
        with patch.object(pd.Series, "isin", side_effect=RuntimeError("boom")):
            result = pr._members(frame, "2")
        self.assertEqual(result.tolist(), [False, True, False])

    def test_members_falls_back_when_mapping_fails(self):
        frame = pd.Series([1, 2, 3])
        with patch.object(pd.Series, "map", side_effect=RuntimeError("boom")):
            result = pr._members(frame, "2")
        self.assertEqual(result.tolist(), [False, True, False])

    def test_memberships_unknown_column_is_left_alone(self):
        df = pd.DataFrame({"cycles": [1, 2]})
        expr, local = pr._memberships(df, "3 in missing and cycles > 0")
        self.assertEqual(expr, "3 in missing and cycles > 0")
        self.assertEqual(local, {})

    def test_memberships_ignores_string_literals(self):
        df = pd.DataFrame({"sym": ["1 in cycles", "x"]})
        expr, local = pr._memberships(df, 'sym == "1 in cycles"')
        self.assertEqual(expr, 'sym == "1 in cycles"')
        self.assertEqual(local, {})

    def test_quote_columns_converts_non_string_expression(self):
        df = pd.DataFrame({"cycles": [1]})
        self.assertEqual(pr.quote_columns(df, 42), "42")

    def test_quote_columns_handles_bad_frame(self):
        class BadFrame:
            @property
            def columns(self):
                raise RuntimeError("boom")

        self.assertEqual(pr.quote_columns(BadFrame(), "cycles > 0"), "cycles > 0")

    def test_quote_columns_single_and_backtick_literals(self):
        df = pd.DataFrame({"data.rdi": [[1]], "sym": ["a data.rdi b"]})
        self.assertEqual(
            pr.quote_columns(df, "sym == 'a data.rdi b'"),
            "sym == 'a data.rdi b'",
        )
        self.assertEqual(pr.quote_columns(df, "`data.rdi` == [1]"), "`data.rdi` == [1]")

    def test_quote_columns_escapes_regex_characters(self):
        df = pd.DataFrame({"a+b": [1]})
        self.assertEqual(pr.quote_columns(df, "a+b > 0"), "`a+b` > 0")

    def test_quote_columns_ignores_non_string_column_names(self):
        df = pd.DataFrame({1: [1], "cycles": [2]})
        self.assertEqual(pr.quote_columns(df, "cycles > 0"), "cycles > 0")

    def test_norm_event_modifiers_and_nested_paths(self):
        self.assertEqual(pr._norm_event("cpu_core/cycles/u"), "cycles")
        self.assertEqual(pr._norm_event("a/b/c"), "b")
        self.assertEqual(pr._norm_event("cycles:zzzz"), "cycles:zzzz")
        self.assertEqual(pr._norm_event("sched:sched_switch"), "sched:sched_switch")

    def test_parse_lines_custom_field_suffixes(self):
        sym = pr._parse_lines(
            "1 2 3.0 4 cycles ff10 foo bar (/lib/x.so)\n",
            ["pid", "cpu", "time", "period", "event", "ip", "sym"],
        )
        self.assertEqual(sym["sym"].iloc[0], "foo bar (/lib/x.so)")

        dso = pr._parse_lines("1 2 (/lib/x.so)\n", ["pid", "cpu", "dso"])
        self.assertEqual(dso["dso"].iloc[0], "/lib/x.so")

        comm = pr._parse_lines("1 2 Web Content\n", ["pid", "cpu", "comm"])
        self.assertEqual(comm["comm"].iloc[0], "Web Content")

        event = pr._parse_lines("1 2 3.0 cycles:\n", ["pid", "cpu", "time", "event"])
        self.assertEqual(event["event"].iloc[0], "cycles")

        time = pr._parse_lines("1 2 3.0\n", ["pid", "cpu", "time"])
        self.assertEqual(time["time"].iloc[0], "3.0")

        extra = pr._parse_lines("1 2 3 extra\n", ["pid", "cpu", "unknown"])
        self.assertEqual(extra["unknown"].iloc[0], "3")

    def test_parse_lines_skips_comments_and_malformed_rows(self):
        text = "# comment\n\n  not a sample\n1 2 3.0 cycles:\n"
        df = pr._parse_lines(text, ["pid", "cpu", "time", "event"])
        self.assertEqual(len(df), 1)
        self.assertEqual(df["event"].iloc[0], "cycles")

    def test_parse_lines_custom_fields_convert_numbers(self):
        df = pr._parse_lines("1 2 3.5 4\n", ["pid", "cpu", "time", "period"])
        self.assertEqual(df["pid"].iloc[0], 1)
        self.assertEqual(df["cpu"].iloc[0], 2)
        self.assertEqual(df["period"].iloc[0], 4)

    @patch("perf.data.samples")
    def test_parse_concatenates_empty_and_nonempty_frames(self, samples):
        samples.side_effect = [
            pd.DataFrame(),
            pr._parse_lines(_SAMPLES),
        ]
        df = pr.parse(["empty.data", "perf.data"])
        self.assertEqual(set(df["file"].unique()), {"perf.data"})
        self.assertIn("cycles", df.columns)


class TestEnvelopePaths(unittest.TestCase):
    def test_shared_columns_are_added_to_an_empty_frame(self):
        frame = pr.envelope_frame(
            {"output": [], "shared": {"mode": "latency", "data.rdi": 15}}
        )
        self.assertEqual(frame["mode"].tolist(), ["latency"])
        self.assertEqual(frame["data.rdi"].tolist(), [15])

    def test_shared_columns_are_added_to_rows(self):
        frame = pr.envelope_frame(
            {
                "output": [{"cycles": 1}, {"cycles": 2}],
                "shared": {"mode": "latency"},
            }
        )
        self.assertEqual(frame["mode"].tolist(), ["latency", "latency"])


class TestParseLinesPaths(unittest.TestCase):
    def test_bad_numeric_fields_are_skipped(self):
        text = "comm bad 1.0 2 cycles: 1000 sym (dso)\n"
        self.assertTrue(pr._parse_lines(text).empty)

    def test_dso_in_parentheses_is_split_from_the_symbol(self):
        text = "comm 1 1.0 2 cycles: 1000 sym with spaces (dso)\n"
        rows = pr._parse_lines(text)
        self.assertEqual(rows["sym"].iloc[0], "sym with spaces")
        self.assertEqual(rows["dso"].iloc[0], "dso")

    def test_symbol_without_dso_is_kept(self):
        text = "comm 1 1.0 2 cycles: 1000 sym\n"
        rows = pr._parse_lines(text)
        self.assertEqual(rows["sym"].iloc[0], "sym")
        self.assertEqual(rows["dso"].iloc[0], "")


class TestTableHelpers(unittest.TestCase):
    def test_duration_columns(self):
        self.assertTrue(pr.is_duration_col("duration_time"))
        self.assertTrue(pr.is_duration_col("duration_time/operations"))
        self.assertFalse(pr.is_duration_col("cycles"))

    def test_table_number(self):
        self.assertTrue(pd.isna(pr._table_number("  ")))
        self.assertTrue(pd.isna(pr._table_number("-")))
        self.assertEqual(pr._table_number("10"), 10.0)
        self.assertEqual(pr._table_number("12.5%"), 12.5)
        self.assertEqual(pr._table_number("%"), "%")
        self.assertEqual(pr._table_number("1.50us", duration=True), 1500.0)
        self.assertEqual(pr._table_number("1.50", duration=True), 1.5)
        self.assertEqual(pr._table_number("hot"), "hot")

    def test_token_spans(self):
        self.assertEqual(pr._token_spans("  a  bb "), [(2, 3), (5, 7)])
        self.assertEqual(pr._token_spans("   "), [])


class TestTableFixedWidth(unittest.TestCase):
    def _frame(self):
        return pd.DataFrame(
            {
                "file": ["", ""],
                "name": ["mov r11, rax", "mov r11, rax"],
                "mode": ["latency", "latency"],
                "duration_time": [1.5, 2250.0],
                "cycles": [10.0, 20.0],
            }
        )

    def test_round_trip(self):
        df = pr.table_to_df(self._frame().to_string(index=False))
        self.assertEqual(df["name"].tolist(), ["mov r11, rax"] * 2)
        self.assertEqual(df["duration_time"].tolist(), [1.5, 2250.0])
        self.assertEqual(df["cycles"].tolist(), [10.0, 20.0])
        self.assertTrue(df["file"].isna().all())

    def test_blank_rows_preserved(self):
        text = self._frame().to_string(index=False).splitlines()
        df = pr.table_to_df("\n".join(text[:1] + ["   " * 4, *text[1:]]))
        self.assertEqual(len(df), 3)
        self.assertTrue(df.iloc[0].isna().all())

    def test_left_aligned_layout(self):
        text = "a bb\n 1 34\n 2 56\n"
        df = pr.table_to_df(text)
        self.assertEqual(df.columns.tolist(), ["a", "bb"])
        self.assertEqual(df["a"].tolist(), [1.0, 2.0])
        self.assertEqual(df["bb"].tolist(), [34.0, 56.0])

    def test_text_column_is_not_cut_before_a_later_column(self):
        text = (
            "index assembly                  data.rdi\n"
            "0     endbr64                   [1]\n"
            "1     imul eax, edi, 0xeeeeeeef [1]\n"
        )
        df = pr.table_to_df(text)
        self.assertEqual(
            df["assembly"].tolist(),
            ["endbr64", "imul eax, edi, 0xeeeeeeef"],
        )
        self.assertEqual(df["data.rdi"].tolist(), ["[1]", "[1]"])

    def test_analyze_encoding_table_keeps_the_full_encoding(self):
        text = (
            "encoding             assembly-intel\n"
            "f3 0f 1e fa          endbr64\n"
            "48 8d 15 03 0e 00 00 lea rdx, [rip + 0xe03]\n"
        )
        df = pr.table_to_df(text)
        self.assertEqual(
            df["encoding"].tolist(),
            ["f3 0f 1e fa", "48 8d 15 03 0e 00 00"],
        )
        self.assertEqual(
            df["assembly-intel"].tolist(),
            ["endbr64", "lea rdx, [rip + 0xe03]"],
        )

    def test_right_aligned_analyze_table_keeps_the_full_encoding(self):
        text = (
            "            encoding         assembly-intel\n"
            "         f3 0f 1e fa                endbr64\n"
            "48 8d 15 03 0e 00 00 lea rdx, [rip + 0xe03]\n"
        )
        df = pr.table_to_df(text)
        self.assertEqual(
            df["encoding"].tolist(),
            ["f3 0f 1e fa", "48 8d 15 03 0e 00 00"],
        )
        self.assertEqual(
            df["assembly-intel"].tolist(),
            ["endbr64", "lea rdx, [rip + 0xe03]"],
        )

    def test_large_tables_sample_the_layout(self):
        rows = [f"{i:6d} {i * 2:8.2f}" for i in range(600)]
        text = "count value\n" + "\n".join(rows) + "\n"
        df = pr.table_to_df(text)
        self.assertEqual(len(df), 600)
        self.assertEqual(df["count"].iloc[-1], 599.0)
        self.assertEqual(df["value"].iloc[-1], 1198.0)

    def test_repeated_text_is_kept(self):
        rows = ["fizz_buzz latency  10"] * 20
        text = "name      mode     cycles\n" + "\n".join(rows) + "\n"
        df = pr.table_to_df(text)
        self.assertEqual(df["name"].tolist(), ["fizz_buzz"] * 20)
        self.assertEqual(df["cycles"].tolist(), [10.0] * 20)

    def test_annotated_analyze_table_keeps_full_addresses(self):
        text = (
            "index address  encoding       size latency throughput uops ports"
            "        assembly           field-name field-offset field-size data.rdi\n"
            "    if (a0 > 2)\n"
            "2     0x401148 7e 26          2            0.50       "
            "1.00 1*p06        jle .L401170                                          "
            "[1, 3]\n"
        )
        df = pr.table_to_df(text)
        self.assertIn("0x401148", df["address"].tolist())
        self.assertIn("jle .L401170", df["assembly"].tolist())

    def test_leading_and_trailing_blank_lines(self):
        df = pr.table_to_df("\n\nname  cycles\nfunc      10\n\n")
        self.assertEqual(df["name"].tolist(), ["func"])
        self.assertEqual(df["cycles"].tolist(), [10.0])

    def test_fixed_width_durations(self):
        df = pr.table_to_df("duration_time\n       1.50ns\n       2.00us\n")
        self.assertEqual(df["duration_time"].tolist(), [1.5, 2000.0])

    def test_text_column_with_blank(self):
        text = pd.DataFrame({"name": ["foo", "", "bar"]}).to_string(index=False)
        df = pr.table_to_df(text)
        self.assertEqual(df["name"].tolist()[0], "foo")
        self.assertTrue(pd.isna(df["name"].tolist()[1]))
        self.assertEqual(df["name"].tolist()[2], "bar")

    def test_empty_text_markers_become_nan(self):
        text = pd.DataFrame({"name": ["foo", "none", "null"]}).to_string(index=False)
        df = pr.table_to_df(text)
        self.assertTrue(pd.isna(df["name"].tolist()[1]))
        self.assertTrue(pd.isna(df["name"].tolist()[2]))

    def test_unexpected_text_in_numeric_column(self):
        rows = [f"{i:6d}" for i in range(514)]
        rows[512] = "  oops"
        text = "value\n" + "\n".join(rows) + "\n"
        df = pr.table_to_df(text)
        self.assertEqual(df["value"].tolist()[0], 0.0)
        self.assertEqual(df["value"].tolist()[512], "oops")

    def test_unexpected_text_in_duration_column(self):
        rows = [" 1.00ns"] * 514
        rows[512] = "  oops"
        text = "duration_time\n" + "\n".join(rows) + "\n"
        df = pr.table_to_df(text)
        self.assertEqual(df["duration_time"].tolist()[0], 1.0)
        self.assertEqual(df["duration_time"].tolist()[512], "oops")

    def test_percentage_values_and_dash_placeholders(self):
        df = pr.table_to_df("name,value\na,10%\nb,-\nc,20%\n")
        self.assertEqual(df["value"].tolist()[0], 10.0)
        self.assertTrue(pd.isna(df["value"].tolist()[1]))
        self.assertEqual(df["value"].tolist()[2], 20.0)
        self.assertTrue(pd.api.types.is_numeric_dtype(df["value"]))

    def test_fixed_width_percentage_values_and_dash_placeholders(self):
        df = pr.table_to_df("name value\na    10%\nb    -\nc    20%\n")
        self.assertEqual(df["name"].tolist(), ["a", "b", "c"])
        self.assertEqual(df["value"].tolist()[0], 10.0)
        self.assertTrue(pd.isna(df["value"].tolist()[1]))
        self.assertEqual(df["value"].tolist()[2], 20.0)
        self.assertTrue(pd.api.types.is_numeric_dtype(df["value"]))

    def test_markdown_round_trip_keeps_leading_whitespace(self):
        frame = pd.DataFrame(
            {"index": [0, 1], "source": ["int f() {", "    return 0;"]}
        )
        text = pr.format_frame(frame)
        self.assertIn("    return 0;", text)
        parsed = pr.table_to_df(text)
        self.assertEqual(parsed["source"].tolist(), ["int f() {", "    return 0;"])

    def test_markdown_uses_minimal_padding_without_star_escapes(self):
        frame = pd.DataFrame(
            {
                "size": [4, 6],
                "ports": [[0, 2, 3, 6, 10], None],
            }
        )
        text = pr.format_frame(frame)
        lines = text.splitlines()
        self.assertEqual(lines[0], "|   | size | ports            |")
        self.assertEqual(lines[1], "|--:|-----:|:-----------------|")
        self.assertEqual(lines[2], "| 0 |    4 | [0, 2, 3, 6, 10] |")
        self.assertEqual(lines[3], "| 1 |    6 |                  |")
        self.assertNotIn("\\*", text)
        parsed = pr.table_to_df(text)
        self.assertEqual(parsed["ports"].tolist()[0], "[0, 2, 3, 6, 10]")

    def test_markdown_helpers_handle_escapes_and_alignment(self):
        self.assertEqual(pr._markdown_escape("a*b|c"), "a*b\\|c")
        self.assertEqual(pr._markdown_unescape(r"a\*b\|c"), "a*b|c")
        self.assertEqual(pr._markdown_unescape("a\\xb"), "a\\xb")
        self.assertEqual(pr._markdown_unescape("tail\\"), "tail\\")
        self.assertEqual(pr._markdown_raw_cells(r"a \| b | c"), [r"a \| b ", " c"])
        self.assertFalse(pr._is_markdown_separator([]))
        self.assertTrue(pr._is_markdown_separator([":---:"]))
        self.assertFalse(pr._is_markdown_separator([""]))
        self.assertFalse(pr._is_markdown_separator(["---", "oops"]))
        self.assertEqual(pr._markdown_alignment("---:"), "right")
        self.assertEqual(pr._markdown_alignment(":---"), "left")
        self.assertEqual(pr._markdown_alignment("---"), "center")
        self.assertEqual(pr._markdown_cell_value(" a ", "left", 1), "a")
        self.assertEqual(pr._markdown_cell_value(" a   ", "left", 5), "a")
        self.assertEqual(pr._markdown_cell_value("   a ", "right", 5), "a")
        self.assertEqual(pr._markdown_cell_value("  a  ", "center", 5), "a")

    def test_markdown_parses_aligned_columns(self):
        df = pr.table_to_df(
            "| Name  | Count | Center |\n"
            "|:------|------:|:------:|\n"
            "| a     |     1 |   x    |\n"
        )
        self.assertEqual(df.columns.tolist(), ["Name", "Count", "Center"])
        self.assertEqual(df["Name"].tolist(), ["a"])
        self.assertEqual(df["Count"].tolist(), [1.0])
        self.assertEqual(df["Center"].tolist(), ["x"])

    def test_markdown_invalid_and_unaligned_tables(self):
        with self.assertRaises(ValueError):
            pr.table_to_df("| only header |")
        with self.assertRaises(ValueError):
            pr.table_to_df("| a | b |\n| --- | --- |")
        df = pr.table_to_df("| a | b |\n| --- |\nnot a row\n| 1 | 2 |")
        self.assertEqual(df.columns.tolist(), ["a", "b"])
        self.assertEqual(df["a"].tolist(), [1.0])
        self.assertEqual(df["b"].tolist(), [2.0])
        df = pr.table_to_df("| a | b |\n| --- | --- |\n| 1 |")
        self.assertEqual(df["a"].tolist(), [1.0])
        self.assertTrue(pd.isna(df["b"].tolist()[0]))


class TestTableDelimited(unittest.TestCase):
    def test_csv(self):
        df = pr.table_to_df(
            "file,name,mode,operations,duration_time\n"
            "a.out,func,latency,1,3.00ns\n"
            "a.out,func,latency,1,1.50us\n"
        )
        self.assertEqual(df["duration_time"].tolist(), [3.0, 1500.0])
        self.assertEqual(df["operations"].tolist(), [1.0, 1.0])

    def test_tsv(self):
        df = pr.table_to_df("file\tname\tmode\na.out\tfunc\tlatency\n")
        self.assertEqual(df["name"].tolist(), ["func"])

    def test_mixed_numeric_column(self):
        df = pr.table_to_df("value,other\n1,a\nx,b\n,c\n2.5,d\n")
        self.assertEqual(df["value"].tolist()[0], 1.0)
        self.assertEqual(df["value"].tolist()[1], "x")
        self.assertTrue(pd.isna(df["value"].tolist()[2]))
        self.assertEqual(df["value"].tolist()[3], 2.5)

    def test_mixed_duration_column(self):
        df = pr.table_to_df("duration_time,other\n3.00ns,a\n1.50us,b\nplain,c\n")
        self.assertEqual(df["duration_time"].tolist(), [3.0, 1500.0, "plain"])

    def test_duration_column_with_plain_numbers(self):
        df = pr.table_to_df("duration_time,other\n3.00ns,a\n1.50,b\n")
        self.assertEqual(df["duration_time"].tolist(), [3.0, 1.5])

    def test_text_column_with_blank_from_csv(self):
        df = pr.table_to_df("name,other\nfoo,a\n,b\nbar,c\n")
        self.assertEqual(df["name"].tolist()[0], "foo")
        self.assertTrue(pd.isna(df["name"].tolist()[1]))
        self.assertEqual(df["name"].tolist()[2], "bar")

    def test_duration_conversion_of_non_strings(self):
        series = pd.Series([1.0, 2.0])
        out = pr._convert_column(series, True, "dur")
        self.assertEqual(out.tolist(), [1.0, 2.0])

    def test_blank_column_is_float(self):
        df = pr.table_to_df("a,b\n1,\n2,\n")
        self.assertTrue(pd.api.types.is_numeric_dtype(df["b"]))
        self.assertTrue(df["b"].isna().all())

    def test_engine_fallback(self):
        expected = pd.DataFrame({"a": [1.0], "b": [2.0]})

        def read_csv(_raw, **kwargs):
            if kwargs.get("engine") == "c":
                raise ValueError("no c engine")
            return expected

        with patch.object(pr.pd, "read_csv", side_effect=read_csv):
            df = pr.table_to_df("a,b\n1,2\n")
        self.assertEqual(df["a"].tolist(), [1.0])
        self.assertEqual(df["b"].tolist(), [2.0])

    def test_engine_failure_is_reported(self):
        with patch.object(pr.pd, "read_csv", side_effect=ValueError("boom")):
            with self.assertRaises(ValueError):
                pr.table_to_df("a,b\n1,2\n")

    def test_large_csv_uses_a_sample(self):
        rows = [f"{i},{i * 2}" for i in range(600)]
        text = "a,b\n" + "\n".join(rows) + "\n"
        df = pr.table_to_df(text)
        self.assertEqual(len(df), 600)
        self.assertEqual(df["a"].tolist()[-1], 599.0)
        self.assertEqual(df["b"].tolist()[-1], 1198.0)

    def test_direct_empty_helper(self):
        self.assertTrue(pr._is_empty(None))
        self.assertTrue(pr._is_empty(" none "))
        self.assertFalse(pr._is_empty("hot"))
        self.assertFalse(pr._is_empty([]))


class TestTableInvalidInput(unittest.TestCase):
    def test_empty(self):
        self.assertTrue(pr.table_to_df("").empty)
        self.assertTrue(pr.table_to_df("   \n  \n").empty)

    def test_header_only(self):
        with self.assertRaises(ValueError):
            pr.table_to_df("file name mode")

    def test_garbage(self):
        with self.assertRaises(ValueError):
            pr.table_to_df("not a perf table at all")


class TestFilterListVectorized(unittest.TestCase):
    def test_multiple_patterns_and_invalid(self):

        df = pd.DataFrame(
            {"name": ["hot", "cold", "hot_begin", "lukewarm"], "v": [1, 2, 3, 4]}
        )
        out = pr._filter_list_df(df, ["hot", "warm"])
        self.assertEqual(out["name"].tolist(), ["hot", "hot_begin", "lukewarm"])
        out = pr._filter_list_df(df, [])
        self.assertIs(out, df)
        out = pr._filter_list_df(None, ["hot"])
        self.assertIsNone(out)
        with self.assertRaises(SystemExit):
            pr._filter_list_df(df, ["(["])

    def test_patterns_are_independent(self):

        df = pd.DataFrame({"name": ["HOT", "cold", "hot_begin"]})
        out = pr._filter_list_df(df, ["(?i)hot"])
        self.assertEqual(out["name"].tolist(), ["HOT", "hot_begin"])
        df = pd.DataFrame({"name": ["aa", "bb", "ab"]})
        out = pr._filter_list_df(df, [r"(a)\1", r"(b)\1"])
        self.assertEqual(out["name"].tolist(), ["aa", "bb"])

    def test_no_name_column(self):

        df = pd.DataFrame({"v": [1, 2]})
        self.assertIs(pr._filter_list_df(df, ["hot"]), df)


class TestFormatFrameStateColumns(unittest.TestCase):
    def test_format_frame_formats_state_columns(self):
        import pandas as pd  # pylint: disable=redefined-outer-name,import-outside-toplevel

        from perf.data import format_frame

        df = pd.DataFrame({"data.rdi": [[1, 2], None], "name": ["a", "b"]})
        out = format_frame(df)
        self.assertIn("[1, 2]", out)
        self.assertNotIn("[[1, 2]]", out)


if __name__ == "__main__":
    unittest.main()


class TestJsonEmit(unittest.TestCase):
    def test_emit_json_writes_stdout(self):
        with patch("sys.stdout", new=io.StringIO()) as out:
            pr.emit_json({"value": 1})
        self.assertEqual(out.getvalue(), '{\n  "value": 1\n}\n')

    def test_write_json_text_writes_stdout(self):
        with patch("sys.stdout", new=io.StringIO()) as out:
            pr.write_json_text('{"value": 1}')
        self.assertEqual(out.getvalue(), '{"value": 1}\n')

    @staticmethod
    def _with_output(output):
        @pr.with_output
        def command(_args):
            print("hello")
            pr.emit_json({"value": 1})
            return "ok"

        return command(SimpleNamespace(output=output))

    def test_with_output_defaults_to_stdout(self):
        with patch("sys.stdout", new=io.StringIO()) as out:
            self.assertEqual(self._with_output(None), "ok")
            self.assertEqual(self._with_output("-"), "ok")
        self.assertEqual(
            out.getvalue(),
            'hello\n{\n  "value": 1\n}\nhello\n{\n  "value": 1\n}\n',
        )

    def test_with_output_writes_file_and_creates_parents(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "nested" / "out.txt"
            with patch("sys.stdout", new=io.StringIO()) as out:
                self.assertEqual(self._with_output(str(path)), "ok")
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(path.read_text(), 'hello\n{\n  "value": 1\n}\n')

    def test_with_output_reports_write_errors(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as ex:
                self._with_output(d)
            self.assertIn("cannot write --output", str(ex.exception))

    def test_emit_json_large_payload_round_trips(self):
        rows = [{"mode": "latency", "cycles": float(i)} for i in range(20000)]
        with patch("sys.stdout", new=io.StringIO()) as out:
            pr.emit_json({"output": rows})
        payload = pr.loads_json(out.getvalue())
        self.assertEqual(len(payload["output"]), len(rows))
        self.assertEqual(payload["output"][-1]["cycles"], 19999.0)


class TestFormattingHelpers(unittest.TestCase):
    def test_duration_and_number_formats(self):
        self.assertTrue(pr.format_duration(15.0).endswith("ns"))
        self.assertTrue(pr.format_duration(15e3).endswith("us"))
        self.assertTrue(pr.format_duration(15e6).endswith("ms"))
        self.assertTrue(pr.format_duration(5e9).endswith("s"))
        self.assertEqual(pr.format_duration(float("nan")), "")
        self.assertEqual(pr.format_duration("abc"), "abc")
        self.assertEqual(pr.format_duration(None), "")
        self.assertEqual(pr.format_number(1.234), "1.23")
        self.assertEqual(pr.format_number(float("nan")), "")
        self.assertEqual(pr.format_number("n/a"), "n/a")

    def test_format_table_keeps_plain_columns_and_formats_numbers(self):
        df = pd.DataFrame(
            {
                "stat": ["min"],
                "duration_time": [3.0],
                "cycles": [100.0],
                "enabled": [True],
            }
        )
        out = pr.format_table(df)
        self.assertEqual(out["stat"].iloc[0], "min")
        self.assertTrue(str(out["duration_time"].iloc[0]).endswith("ns"))
        self.assertEqual(out["cycles"].iloc[0], "100.00")
        self.assertEqual(out["enabled"].iloc[0], "True")

    def test_format_table_renders_known_char_columns(self):
        df = pd.DataFrame(
            {
                "data.0x1000": [104],
                "data.0x1001": [0],
                "data.0x1002": [1],
                "data.0x1003": [32],
                "data.0x1004": [[104, 105]],
            }
        )
        df.attrs["data_chars"] = [0x1000, 0x1001, 0x1002, 0x1003, 0x1004]
        out = pr.format_table(df)
        self.assertEqual(out["data.0x1000"].iloc[0], "h")
        self.assertEqual(out["data.0x1001"].iloc[0], "\\0")
        self.assertEqual(out["data.0x1002"].iloc[0], "\\x01")
        self.assertEqual(out["data.0x1003"].iloc[0], "\\x20")
        self.assertEqual(out["data.0x1004"].iloc[0], "hi")

    def test_format_table_reads_char_addrs_from_data_attrs(self):
        df = pd.DataFrame({"data.0x2000": [65]})
        df.attrs["data"] = {"chars": [0x2000]}
        self.assertEqual(pr.format_table(df)["data.0x2000"].iloc[0], "A")

    def test_format_table_does_not_reformat_character_text(self):
        df = pd.DataFrame(
            {"data.0x1000": ["1"], "data.0x1001": ["x"], "data.0x1002": ["\\0"]}
        )
        df.attrs["data_chars"] = [0x1000, 0x1001, 0x1002]
        out = pr.format_table(df)
        self.assertEqual(list(out["data.0x1000"]), ["1"])
        self.assertEqual(list(out["data.0x1001"]), ["x"])
        self.assertEqual(list(out["data.0x1002"]), ["\\0"])

    def test_as_records_keeps_data_attrs(self):
        df = pd.DataFrame(
            {"data.0x2000": [65]},
            index=pd.MultiIndex.from_tuples(
                [("f", "n", "latency")], names=["file", "name", "mode"]
            ),
        )
        df.attrs["data_chars"] = [0x2000]
        out = pr._as_records(df)
        self.assertEqual(out.attrs.get("data_chars"), [0x2000])

    def test_format_trace_table_and_numeric_probe(self):
        df = pd.DataFrame({"name": ["a"], "value": [2.5], "flag": [True]})
        self.assertTrue(pr._is_numeric(df, "value"))
        self.assertFalse(pr._is_numeric(df, "flag"))
        text = pr.format_trace_table(df)
        self.assertIn("name", text)
        self.assertIn("2.5", text)
        self.assertIn("True", text)
        self.assertEqual(pr.format_trace_table(None), "")

    def test_json_records_replace_nan_with_none(self):
        df = pd.DataFrame({"a": [1.0, float("nan")], "b": ["x", "y"]})
        records = pr._json_records(df)
        self.assertEqual(records[0]["a"], 1.0)
        self.assertIsNone(records[1]["a"])


class TestParsingAndListHelpers(unittest.TestCase):
    def test_parse_value_forms(self):
        self.assertEqual(pr.parse_value("42"), 42)
        self.assertEqual(pr.parse_value("0x10"), 16)
        self.assertEqual(pr.parse_value("1.5"), 1.5)
        self.assertIs(pr.parse_value("true"), True)
        self.assertIs(pr.parse_value("false"), False)
        self.assertEqual(pr.parse_value("{a:1}"), {"a": 1})
        self.assertEqual(pr.parse_value("[1, 2,3]"), [1, 2, 3])
        self.assertEqual(pr.parse_value("a,b,c"), ["a", "b", "c"])
        self.assertEqual(pr.parse_value("k:v"), {"k": "v"})
        self.assertEqual(pr.parse_value("module://agg"), "module://agg")
        with self.assertRaises(ValueError):
            pr.parse_value("{bad}")

    def test_parse_option_value_forms(self):
        self.assertIs(pr.parse_option_value("true"), True)
        self.assertIs(pr.parse_option_value("YES"), True)
        self.assertIs(pr.parse_option_value("on"), True)
        self.assertIs(pr.parse_option_value("false"), False)
        self.assertIs(pr.parse_option_value("NO"), False)
        self.assertIs(pr.parse_option_value("off"), False)
        self.assertEqual(pr.parse_option_value("'quoted'"), "quoted")
        self.assertEqual(pr.parse_option_value('"quoted"'), "quoted")
        self.assertEqual(pr.parse_option_value("0x10"), 16)
        self.assertEqual(pr.parse_option_value("2.5"), 2.5)
        self.assertEqual(pr.parse_option_value("null"), "null")
        self.assertEqual(pr.parse_option_value("NULL"), "NULL")
        self.assertEqual(pr.parse_option_value("nan"), "nan")
        self.assertEqual(pr.parse_option_value(""), "")

    def test_split_seq_and_atoms(self):
        self.assertEqual(_cfg._split_seq("a, b\tc"), ["a", "b", "c"])
        self.assertEqual(_cfg._parse_atom("[1,{a:2}]"), [1, {"a": 2}])

    def test_list_patterns_flatten_entries(self):
        self.assertEqual(pr._list_patterns(None), [])
        self.assertEqual(pr._list_patterns(" hot "), ["hot"])
        self.assertEqual(
            pr._list_patterns([("a", None), ["b", " "], "c"]), ["a", "b", "c"]
        )

    def test_list_filters_and_columns(self):
        df = pd.DataFrame(
            {
                "name": ["hot", "cold", "hot_begin"],
                "cycles": [1.0, 2.0, 3.0],
                "data.rdi": [1, 2, 3],
            }
        )
        filtered = pr._filter_list_df(df, ["hot"])
        self.assertEqual(filtered["name"].tolist(), ["hot", "hot_begin"])
        self.assertEqual(pr.expand_names(df, ["data.*"]), ["data.rdi"])
        self.assertEqual(pr.expand_names(df, ["cy*"]), ["cycles"])
        self.assertEqual(
            list(pr._resolve_list_columns(df, ["cycles", "name"]).columns),
            ["cycles", "name"],
        )
        with self.assertRaises(SystemExit):
            pr._resolve_list_columns(df, ["missing"])
        self.assertEqual(
            list(pr._resolve_list_columns(df, ["missing"], strict=False).columns),
            list(df.columns),
        )

    def test_format_list_table_aligns_numeric_columns(self):
        df = pd.DataFrame({"name": ["a", "bb"], "cycles": [1, 20]})
        text = pr.format_trace_table(df)
        self.assertIn("name", text)
        self.assertIn("bb", text)
        self.assertIn(" 1", text)
        self.assertEqual(pr.format_trace_table(pd.DataFrame()), "")


class TestFrameHelpers(unittest.TestCase):
    def _df(self):
        return pd.DataFrame(
            {
                "file": ["a", "a", "b", "b"],
                "name": ["f", "f", "g", "g"],
                "mode": ["latency"] * 4,
                "operations": [1, 2, 1, 2],
                "cycles": [100.0, 200.0, 300.0, 400.0],
                "instructions": [50.0, 100.0, 150.0, 200.0],
                "data.rdi": [15, 15, 16, 16],
            }
        )

    def test_metric_and_data_columns(self):
        df = self._df()
        self.assertEqual(pr.data_columns(df), ["data.rdi"])
        metrics = pr.metric_columns(df)
        self.assertIn("cycles", metrics)
        self.assertNotIn("file", metrics)
        self.assertNotIn("data.rdi", metrics)
        derived = pr.derived_metrics(df)
        self.assertIn("instructions/cycles", derived)
        self.assertIn("cycles/operations", derived)

    def test_bool_columns_are_not_metrics(self):
        df = pd.DataFrame(
            {"flag": [True, False], "cycles": [1.0, 2.0], "operations": [1, 1]}
        )
        self.assertEqual(pr.metric_columns(df), ["cycles"])
        self.assertNotIn("flag/operations", pr.derived_metrics(df))

    def test_eval_events_and_filter(self):
        df, events = pr.eval_events(self._df(), ["cycles/instructions"])
        self.assertEqual(events, ["cycles/instructions"])
        self.assertEqual(df["cycles/instructions"].iloc[0], 2.0)
        filtered = pr.apply_filter(self._df(), 'name == "f"')
        self.assertEqual(len(filtered), 2)
        with self.assertRaises(SystemExit):
            pr.apply_filter(self._df(), "this is not valid python")

    def test_baselines_are_injected_and_cleaned(self):
        df = self._df()
        rewritten, temps = pr._inject_baselines(df, "'a'.cycles", [0])
        self.assertEqual(len(temps), 1)
        self.assertIn(temps[0], rewritten)
        self.assertEqual(df[temps[0]].iloc[0], 150.0)

    def test_resolve_groupby_expands_data_columns(self):
        self.assertEqual(
            pr.resolve_groupby(self._df(), None),
            ["file", "name", "mode", "data.rdi"],
        )
        self.assertEqual(
            pr.resolve_groupby(self._df(), "file,data.*"),
            ["file", "data.rdi"],
        )

    def test_large_envelope_round_trip_is_lossless(self):
        rows = [
            {
                "mode": "latency",
                "operations": 1,
                "cycles": float(i),
                "data": {"rdi": i % 4},
            }
            for i in range(30000)
        ]
        payload = {
            "file": "a.out@abc",
            "name": "fizz-1",
            "id": "1",
            "time": "t",
            "output": rows,
        }
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "large.json"
            path.write_bytes(pr.dumps_json_bytes(payload))
            loaded = pr._read_envelope_json(path)
        self.assertEqual(len(loaded), len(rows))
        self.assertEqual(loaded["cycles"].iloc[-1], 29999.0)
        self.assertEqual(loaded["data.rdi"].iloc[3], 3)


class TestDataHelperInvalidInputs(unittest.TestCase):
    def test_duration_series_edge_branches(self):
        values = pd.Series([float("nan"), -1.0, 1.0, 1e3, 1e6, 1e9])
        formatted = pr._format_duration_values(values)
        self.assertEqual(formatted[1], "-1.00")
        self.assertTrue(formatted[2].endswith("ns"))
        self.assertTrue(formatted[3].endswith("us"))
        self.assertTrue(formatted[4].endswith("ms"))
        self.assertTrue(formatted[5].endswith("s"))
        self.assertEqual(pr.format_duration(-2.0), "-2.00")
        numbers = pr._format_number_values(pd.Series([float("nan"), 1.234]))
        self.assertEqual(numbers[0], "")
        self.assertEqual(numbers[1], "1.23")

    def test_has_numeric_probe(self):
        self.assertTrue(pr._has_numeric(pd.DataFrame({"a": [1.0]})))
        self.assertFalse(pr._has_numeric(pd.DataFrame({"a": ["x"]})))
        self.assertFalse(pr._has_numeric(pd.DataFrame()))

    def test_list_filter_edge_cases(self):
        df = pd.DataFrame({"value": [1]})
        self.assertIs(pr._filter_list_df(df, ["x"]), df)
        self.assertIs(pr._filter_list_df(None, ["x"]), None)
        named = pd.DataFrame({"name": ["a"]})
        with self.assertRaises(SystemExit):
            pr._filter_list_df(named, ["["])

    def test_code_detection_edges(self):
        self.assertTrue(perf.sys.is_asm_source("a.S"))
        self.assertTrue(perf.sys.is_asm_source("a.asm"))
        self.assertFalse(perf.sys.is_asm_source("a.out"))
        self.assertEqual(pr.target_text(("a", "b")), "a..b")
        self.assertEqual(pr.target_text(None), "")
        self.assertEqual(pr.bench_code("mov eax, 42")[2], "mov eax, 42")
        with self.assertRaises(SystemExit):
            pr.bench_code(["a.out", "foo.."])

    def test_cell_text_formats_each_scalar_kind(self):
        self.assertEqual(pr._cell_text("x"), "x")
        self.assertEqual(pr._cell_text(None), "")
        self.assertEqual(pr._cell_text(1.5), "1.5")
        self.assertEqual(pr._cell_text(float("nan")), "")
        self.assertEqual(pr._cell_text(3), "3")
        self.assertEqual(pr._cell_text(True), "True")
        self.assertEqual(pr._cell_text([1, 2]), "[1, 2]")
        value = object()
        with patch("perf.data.pd.isna", side_effect=TypeError("bad")):
            self.assertEqual(pr._cell_text(value), str(value))

    def test_bool_and_numeric_probes_tolerate_bad_inputs(self):
        class BadSeries:
            dtype = "bool"

            def __bool__(self):
                raise TypeError("bad")

        with patch("perf.data.pd.api.types.is_bool_dtype", side_effect=TypeError):
            self.assertTrue(pr._is_bool_series(BadSeries()))

        class BadFrame:
            @property
            def columns(self):
                raise TypeError("columns")

        self.assertFalse(pr._has_numeric(BadFrame()))
        with patch(
            "perf.data.pd.api.types.is_numeric_dtype", side_effect=TypeError("bad")
        ):
            self.assertFalse(pr._has_numeric(pd.DataFrame({"a": [1]})))

    def test_write_frame_handles_empty_and_numeric_frames(self):
        out = io.StringIO()
        with patch("sys.stdout", out):
            pr._write_frame(pd.DataFrame())
        self.assertIn("Empty DataFrame", out.getvalue())

        out = io.StringIO()
        with patch("sys.stdout", out):
            pr._write_frame(pd.DataFrame({"a": [1, 2]}))
        self.assertIn("a", out.getvalue())

        out = io.StringIO()
        with (
            patch(
                "perf.data.pd.api.types.is_numeric_dtype",
                side_effect=TypeError("bad"),
            ),
            patch("sys.stdout", out),
        ):
            pr._write_frame(pd.DataFrame({"a": [1]}))
        self.assertIn("a", out.getvalue())

    def test_restore_attrs_skips_existing_and_unwritable_values(self):
        frame = pd.DataFrame({"a": [1]})
        frame.attrs["data"] = {"x": 1}
        frame.attrs["config"] = {"y": 2}
        df = pd.DataFrame({"a": [1]})
        df.attrs["data"] = "kept"
        pr._restore_attrs([frame], df)
        self.assertEqual(df.attrs["data"], "kept")
        self.assertEqual(df.attrs["config"], {"y": 2})

        class BadAttrs(dict):
            def __setitem__(self, key, value):
                raise TypeError("readonly")

        class BadFrame:
            attrs = BadAttrs()

        pr._restore_attrs([frame], BadFrame())

    def test_order_bench_columns_handles_bad_events_and_frames(self):
        class BadEvents:
            def __iter__(self):
                raise TypeError("bad")

        df = pd.DataFrame({"b": [1], "a": [2]})
        self.assertEqual(
            pr._order_bench_columns(df, BadEvents()).columns.tolist(), ["b", "a"]
        )

        class BadFrame:
            columns = ["b", "config.x", "a"]

            def __getitem__(self, _key):
                raise TypeError("bad")

        frame = BadFrame()
        self.assertIs(pr._order_bench_columns(frame), frame)

    def test_read_result_paths_rejects_missing_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            with self.assertRaisesRegex(SystemExit, "does not exist"):
                pr._read_result_paths([missing])

    def test_json_dict_frame_rejects_mismatched_shape(self):
        self.assertIsNone(pr._json_dict_frame({"a": {"x": 1}, "b": {"x": 2, "y": 3}}))

    def test_format_table_tolerates_formatting_failures(self):
        df = pd.DataFrame(
            {
                "stat": ["min"],
                "duration_time": [3.0],
                "cycles": [100.0],
                "enabled": [True],
            }
        )
        with patch("perf.data._is_bool_series", side_effect=RuntimeError("boom")):
            self.assertEqual(pr.format_table(df).shape, df.shape)
        with patch(
            "perf.data._format_duration_values", side_effect=RuntimeError("boom")
        ):
            out = pr.format_table(df)
        self.assertTrue(str(out["duration_time"].iloc[0]).endswith("ns"))
        with patch("perf.data._format_number_values", side_effect=RuntimeError("boom")):
            out = pr.format_table(df)
        self.assertEqual(out["cycles"].iloc[0], "100.00")
        with patch("perf.data.pd.notna", side_effect=RuntimeError("boom")):
            out = pr.format_table(df)
        self.assertEqual(out.shape, df.shape)

    def test_json_records_tolerates_conversion_failures(self):
        df = pd.DataFrame({"a": [1.0]})
        with patch.object(pd.DataFrame, "to_dict", side_effect=RuntimeError("boom")):
            self.assertEqual(pr._json_records(df), [])
        with patch("perf.data.pd.isna", side_effect=TypeError("boom")):
            self.assertEqual(pr._json_records(df), [{"a": 1.0}])
        with patch("perf.data.pd.isna", side_effect=RuntimeError("boom")):
            self.assertEqual(pr._json_records(df), [{"a": 1.0}])

    def test_format_table_formats_plain_boolean_columns(self):
        out = pr.format_table(pd.DataFrame({"stat": [True, False]}))
        self.assertEqual(out["stat"].tolist(), ["True", "False"])

    def test_value_helpers_tolerate_bad_series(self):
        with patch("perf.data.pd.isna", side_effect=TypeError("boom")):
            self.assertFalse(pr._blank(object()))
        with patch("perf.data.pd.to_numeric", side_effect=RuntimeError("boom")):
            self.assertEqual(pr._format_duration_values([1.0]), ["1.00ns"])
            self.assertEqual(pr._format_number_values([1.234]), ["1.23"])

    def test_read_table_text_rejects_empty_tables(self):
        with patch("perf.data.table_to_df", return_value=pd.DataFrame()):
            self.assertIsNone(pr._read_table_text("x", "x", strict=False))
            with self.assertRaises(SystemExit):
                pr._read_table_text("x", "x", strict=True)

    def test_json_frame_tolerates_bad_payload_shapes(self):
        class FlakyDataFrame(pd.DataFrame):
            # pylint: disable-next=keyword-arg-before-vararg
            def __init__(self, data=None, *args, **kwargs):
                if data is not None and len(data):
                    raise TypeError("boom")
                super().__init__(data, *args, **kwargs)

        with patch("perf.data.pd.DataFrame", FlakyDataFrame):
            self.assertIsNone(pr._json_dict_frame({"a": 1}))
            self.assertTrue(pr.json_frame([1, 2]).empty)

    def test_parse_scalar_non_finite_and_quotes(self):
        self.assertEqual(_cfg._parse_scalar("'hello'"), "hello")
        self.assertEqual(_cfg._parse_scalar("nan"), "nan")
        self.assertEqual(_cfg._unquote('"x"'), "x")

    def test_read_helpers_handle_missing_and_bad_files(self):
        self.assertIsNone(pr._read_envelope_json("/does/not/exist", strict=False))
        with self.assertRaises(SystemExit):
            pr._read_envelope_json("/does/not/exist", strict=True)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bad.json"
            path.write_text("{not json")
            self.assertIsNone(pr._read_envelope_json(path, strict=False))
            with self.assertRaises(SystemExit):
                pr._read_envelope_json(path, strict=True)


class TestApplySort(unittest.TestCase):
    def _df(self):
        return pd.DataFrame(
            {
                "name": ["b", "a", "c", "d"],
                "cycles": [3.0, 1.0, 4.0, 2.0],
                "group": ["z", "a", "z", "a"],
            }
        )

    def test_none_and_empty_keep_frame(self):
        df = self._df()
        self.assertIs(pr.apply_sort(df, None), df)
        self.assertIs(pr.apply_sort(df, ""), df)
        self.assertIs(pr.apply_sort(df, ","), df)

    def test_ascending_descending_and_multi_key(self):
        df = self._df()
        self.assertEqual(
            pr.apply_sort(df, "cycles")["name"].tolist(), ["a", "d", "b", "c"]
        )
        self.assertEqual(
            pr.apply_sort(df, "-cycles")["name"].tolist(), ["c", "b", "d", "a"]
        )
        self.assertEqual(
            pr.apply_sort(df, "group,-cycles")["name"].tolist(), ["d", "a", "c", "b"]
        )
        self.assertEqual(
            pr.apply_sort(df, "cycles:desc")["name"].tolist(), ["c", "b", "d", "a"]
        )
        self.assertEqual(
            pr.apply_sort(df, "+cycles")["name"].tolist(), ["a", "d", "b", "c"]
        )
        self.assertEqual(
            pr.apply_sort(df, ["group", "cycles:asc"])["name"].tolist(),
            ["a", "d", "b", "c"],
        )
        self.assertEqual(pr.apply_sort(df, "-")["name"].tolist(), df["name"].tolist())

    def test_attrs_are_kept(self):
        df = self._df()
        df.attrs["alpha"] = 0.05
        out = pr.apply_sort(df, "cycles")
        self.assertEqual(out.attrs["alpha"], 0.05)

    def test_missing_column_exits(self):
        with self.assertRaisesRegex(SystemExit, "sort-by column not found"):
            pr.apply_sort(self._df(), "missing")

    def test_expression_and_alias_sort_drop_temp_columns(self):
        df = pd.DataFrame(
            {
                "name": ["a", "b", "c", "d"],
                "cycles": [3.0, 1.0, 4.0, 2.0],
                "instructions": [6.0, 2.0, 4.0, 1.0],
            }
        )
        out = pr.apply_sort(df, "cycles/instructions")
        self.assertEqual(out["name"].tolist(), ["a", "b", "c", "d"])
        self.assertNotIn("cycles/instructions", out.columns)
        out = pr.apply_sort(df, "-cycles/instructions")
        self.assertEqual(out["name"].tolist(), ["d", "c", "a", "b"])
        self.assertNotIn("cycles/instructions", out.columns)
        out = pr.apply_sort(df, "@ipc")
        self.assertEqual(out["name"].tolist(), ["d", "c", "a", "b"])
        self.assertNotIn("(instructions/cycles)", out.columns)
        out = pr.apply_sort(df, ["-@ipc"])
        self.assertEqual(out["name"].tolist(), ["a", "b", "c", "d"])

    def test_failed_expression_sort_exits(self):
        df = pd.DataFrame({"name": ["a"], "cycles": [1.0]})
        with self.assertRaisesRegex(SystemExit, "sort-by column not found"):
            pr.apply_sort(df, "missing/also_missing")

    def test_mixed_types_fall_back_to_text(self):
        df = pd.DataFrame({"name": ["b", "a", "c"], "value": [1, "x", 2]})
        out = pr.apply_sort(df, "value")
        self.assertEqual(out["name"].tolist(), ["b", "c", "a"])

    def test_unorderable_frame_exits(self):
        class _BadFrame:
            columns = ["value"]
            attrs = {}

            def sort_values(self, **kwargs):
                raise TypeError("bad order")

            def copy(self):
                return self

            def __getitem__(self, key):
                raise TypeError("bad get")

            def __setitem__(self, key, value):
                pass

        with self.assertRaisesRegex(SystemExit, "cannot sort"):
            pr.apply_sort(_BadFrame(), "value")


class TestSortArgument(unittest.TestCase):
    def test_sets_default_help_and_metavar(self):
        import argparse

        parser = argparse.ArgumentParser()
        pr.add_sort_argument(parser)
        self.assertIsNone(parser.parse_args([]).sort_by)
        self.assertEqual(parser.parse_args(["--sort-by=+cycles"]).sort_by, "+cycles")
        self.assertEqual(parser._actions[-1].metavar, "COLS")
        custom = argparse.ArgumentParser()
        pr.add_sort_argument(custom, default="-diff", help_text="custom help")
        self.assertEqual(custom.parse_args([]).sort_by, "-diff")
        self.assertIn("custom help", custom.format_help())


class TestExpandAuto(unittest.TestCase):
    def _df(self):
        return pd.DataFrame(
            {
                "name": ["a", "b"],
                "cycles": [1.0, 2.0],
                "instructions": [3.0, 4.0],
                "operations": [1, 2],
            }
        )

    def test_no_auto_and_edge_inputs(self):
        df = self._df()
        self.assertEqual(pr.expand_auto(df, None), [])
        self.assertEqual(pr.expand_auto(df, ["cycles", None]), ["cycles"])
        self.assertEqual(pr.expand_auto(df, 42), [42])
        self.assertEqual(pr.expand_auto(df, "cycles"), ["cycles"])

    def test_auto_expands_metrics_and_dedupes_explicit(self):
        df = self._df()
        self.assertEqual(
            pr.expand_auto(df, ["auto", "cycles"]), ["cycles", "instructions"]
        )
        self.assertEqual(
            pr.expand_auto(df, ["auto/operations"]),
            ["cycles/operations", "instructions/operations"],
        )
        self.assertEqual(pr.expand_auto(df, ["auto/nope"]), ["cycles", "instructions"])
        self.assertEqual(pr.expand_auto(df, "auto"), ["cycles", "instructions"])

    def test_auto_without_metrics_is_dropped(self):
        df = pd.DataFrame({"name": ["a"], "data.x": [1]})
        self.assertEqual(pr.expand_auto(df, ["auto", "cycles", "cycles"]), ["cycles"])
        with patch.object(pr, "metric_columns", return_value=[]):
            self.assertEqual(pr.expand_auto(df, ["auto"]), [])

    def test_auto_keeps_existing_suffixed_metrics(self):
        df = pd.DataFrame({"name": ["a"], "cycles": [1.0], "operations": [1]})
        with patch.object(
            pr, "metric_columns", return_value=["duration_time/operations"]
        ):
            self.assertEqual(
                pr.expand_auto(df, ["auto/operations"]),
                ["duration_time/operations"],
            )

    def test_auto_metric_fallback_uses_numeric_then_boolean_columns(self):
        numeric = pd.DataFrame({"name": ["a"], "cycles": [1.0], "flag": [True]})
        with patch.object(pr, "metric_columns", return_value=[]):
            self.assertEqual(pr._auto_metric_columns(numeric), ["cycles"])
        bools = pd.DataFrame({"name": ["a", "b"], "flag": [True, False]})
        with patch.object(pr, "metric_columns", return_value=[]):
            self.assertEqual(pr._auto_metric_columns(bools), ["flag"])

    def test_bool_like_column_detection(self):
        self.assertTrue(pr._bool_like_column(pd.DataFrame({"b": [True, False]}), "b"))
        self.assertTrue(
            pr._bool_like_column(pd.DataFrame({"b": ["true", "FALSE"]}), "b")
        )
        self.assertFalse(pr._bool_like_column(pd.DataFrame({"b": []}), "b"))
        self.assertFalse(pr._bool_like_column(pd.DataFrame({"b": ["yes"]}), "b"))
        self.assertFalse(pr._bool_like_column(pd.DataFrame({"b": ["yes"]}), "missing"))

    def test_eval_events_expands_auto(self):
        _df, events = pr.eval_events(self._df(), ["auto"])
        self.assertEqual(events, ["cycles", "instructions"])


class TestIsCompareFrame(unittest.TestCase):
    def test_detects_compare_result_frames(self):
        base = {"baseline": ["a"], "challenger": ["b"], "event": ["cycles"]}
        self.assertTrue(pr.is_compare_frame(pd.DataFrame({**base, "diff": [1.0]})))
        self.assertTrue(pr.is_compare_frame(pd.DataFrame({**base, "status": ["ok"]})))
        self.assertFalse(pr.is_compare_frame(pd.DataFrame({**base, "cycles": [1.0]})))
        self.assertFalse(
            pr.is_compare_frame(
                pd.DataFrame({"baseline": ["a"], "challenger": ["b"], "diff": [1.0]})
            )
        )

    def test_invalid_frame_returns_false(self):
        class BadFrame:
            @property
            def columns(self):
                raise RuntimeError("boom")

        self.assertFalse(pr.is_compare_frame(BadFrame()))
        self.assertFalse(pr.is_compare_frame(None))


class TestDataFormattingAndTypeChecks(unittest.TestCase):
    def test_format_char_handles_nan_objects_and_negative_numbers(self):
        self.assertEqual(pr._format_char(float("nan")), "")
        with patch.object(pr, "_blank", side_effect=RuntimeError("bad blank")):
            self.assertEqual(pr._format_char(65), "A")
        self.assertTrue(pr._format_char(object()))
        self.assertEqual(pr._format_char(-1), "-1.00")

    def test_data_char_addrs_skip_unparseable_values(self):
        df = pd.DataFrame({"data.0x1000": [65]})
        df.attrs["data_chars"] = ["bad", "0x1000"]
        df.attrs["data"] = {"chars": ["also-bad", "4096"]}
        self.assertEqual(pr._data_char_addrs(df), {4096})

    def test_is_numeric_returns_false_when_type_probe_fails(self):
        df = pd.DataFrame({"value": [1]})
        with patch.object(
            pr.pd.api.types, "is_bool_dtype", side_effect=TypeError("bad")
        ):
            self.assertFalse(pr._is_numeric(df, "value"))


class TestFrameRenderingFallbacks(unittest.TestCase):
    def test_format_frame_handles_missing_columns_and_fallbacks(self):
        self.assertEqual(pr.format_frame(None), "")
        self.assertEqual(pr.format_frame([1, 2]), "")
        self.assertEqual(pr.format_frame(pd.DataFrame()), "")
        df = pd.DataFrame({"a": [1], "b": [None]})
        self.assertIn("a", pr.format_frame(df))
        with patch.object(pr, "_to_markdown", side_effect=RuntimeError("bad")):
            self.assertIn("a", pr.format_frame(df))

        class _BadFrame:
            columns = ["a"]

            def to_string(self, index=False):
                raise RuntimeError("no")

            def __str__(self):
                return "bad-frame"

        with patch.object(pr, "format_table", side_effect=RuntimeError("bad")):
            self.assertEqual(pr.format_frame(_BadFrame()), "bad-frame")

    def test_markdown_frame_tolerates_formatting_failures(self):
        df = pd.DataFrame({"a": [None]})
        with patch.object(pr, "_markdown_escape", side_effect=RuntimeError("bad")):
            out = pr._markdown_frame(df)
        self.assertEqual(out.loc[0, "a"], "")
        with patch.object(pr.pd.DataFrame, "astype", side_effect=RuntimeError("bad")):
            out = pr._markdown_frame(df)
        self.assertEqual(out.loc[0, "a"], "")

    def test_write_frame_handles_none_and_rows(self):
        with patch("sys.stdout", new_callable=io.StringIO) as out:
            pr._write_frame(None)
            self.assertEqual(out.getvalue(), "")
            pr._write_frame(pd.DataFrame({"a": [1]}))
            self.assertIn("a", out.getvalue())


class TestParseValueNestedRegression(unittest.TestCase):
    def test_nested_dict_list_and_quoted_commas(self):

        self.assertEqual(
            pr.parse_value("{a: [1,2], b: {c: 3}}"), {"a": [1, 2], "b": {"c": 3}}
        )
        self.assertEqual(pr.parse_value("[[1,2],[3]]"), [[1, 2], [3]])
        self.assertEqual(_cfg._split_seq("[1,2], 3"), ["[1,2]", "3"])

    def test_load_numeric_stdin_rejects_non_numeric_records(self):
        import types

        args = types.SimpleNamespace(data=None)
        text = '{"name": {"0": "a"}, "value": {"0": "x"}}'
        with (
            patch.object(pr.sys.stdin, "isatty", return_value=False),
            patch.object(pr.sys.stdin, "read", return_value=text),
            patch.object(pr, "stdin_is_pipe", return_value=False),
        ):
            with self.assertRaises(SystemExit):
                pr.load(args, numeric=True)
        self.assertIsInstance(io.StringIO(""), io.StringIO)


class TestDataBranches(unittest.TestCase):
    def test_filter_list_df_paths(self):
        df = pd.DataFrame({"name": ["cycles", "ipc"]})
        self.assertIs(pr._filter_list_df(df, []), df)
        self.assertIs(pr._filter_list_df(df, None), df)
        plain = pd.DataFrame({"x": [1]})
        self.assertIs(pr._filter_list_df(plain, ["a"]), plain)
        with self.assertRaises(SystemExit):
            pr._filter_list_df(df, ["["])

        class _BadAstype(pd.Series):
            @property
            def _constructor(self):
                return _BadAstype

            # pylint: disable-next=overridden-final-method
            def astype(self, *args, **kwargs):
                raise RuntimeError("boom")

        class _BadAstypeFrame(pd.DataFrame):
            @property
            def _constructor(self):
                return _BadAstypeFrame

            @property
            def _constructor_sliced(self):
                return _BadAstype

        bad = _BadAstypeFrame({"name": ["a"]})
        self.assertIs(pr._filter_list_df(bad, ["a"]), bad)

        class _FlakyStr(pd.Series):
            @property
            def _constructor(self):
                return _FlakyStr

            @property
            def str(self):
                raise RuntimeError("boom")

        class _FlakyFrame(pd.DataFrame):
            @property
            def _constructor(self):
                return _FlakyFrame

            @property
            def _constructor_sliced(self):
                return _FlakyStr

            def __getitem__(self, key):
                if isinstance(key, list):
                    raise RuntimeError("boom")
                return super().__getitem__(key)

        flaky = _FlakyFrame({"name": ["cycles", "ipc"]})
        self.assertIs(pr._filter_list_df(flaky, ["cyc"]), flaky)
        with self.assertRaises(SystemExit):
            pr._filter_list_df(flaky, ["["])
        normal_flaky = _FlakyFrame({"name": ["cycles", "ipc"]})
        normal_flaky.__class__ = pd.DataFrame
        out = pr._filter_list_df(normal_flaky, ["cyc"])
        self.assertEqual(list(out["name"]), ["cycles"])

    def test_metric_columns_uncached_paths(self):
        df = pd.DataFrame(
            {
                "cycles": [1.0],
                "name": ["a"],
                "data.x": [1],
                "config.y": [2],
                "ipc": [2.0],
                "idx": [3.0],
            },
            index=pd.Index([0], name="idx"),
        )
        self.assertEqual(pr._metric_columns_uncached(df), ["cycles", "ipc"])
        with patch.object(pr, "_is_metric_series", side_effect=RuntimeError("bad")):
            self.assertEqual(pr._metric_columns_uncached(df), [])

        class _Frame:
            @property
            def index(self):
                raise RuntimeError("boom")

            columns = ["cycles", "label"]

            def __getitem__(self, key):
                return pd.Series([1.0] if key == "cycles" else ["a"])

        self.assertEqual(pr._metric_columns_uncached(_Frame()), ["cycles"])

    def test_derived_metrics_uncached_paths(self):
        df = pd.DataFrame(
            {
                "cycles": [1.0],
                "instructions": [2.0],
                "operations": [4.0],
                "threads": [2.0],
                "name": ["a"],
            }
        )
        derived = pr._derived_metrics_uncached(df)
        self.assertIn("cycles/operations", derived)
        self.assertIn("cycles/threads", derived)
        self.assertIn("cycles/operations/threads", derived)
        self.assertIn("instructions/cycles", derived)
        with patch.object(pr, "_is_numeric", side_effect=RuntimeError("bad")):
            self.assertEqual(pr._derived_metrics_uncached(df), [])

    def test_print_table_paths(self):
        import contextlib

        df = pd.DataFrame({"name": ["alpha", "beta", "gamma"], "v": [1, 2, 3]})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pr.print_table(df, max_rows=1)
        out = buf.getvalue()
        self.assertIn("alpha", out)
        self.assertNotIn("gamma", out)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pr.print_table(
                df,
                formatter=lambda frame: (_ for _ in ()).throw(RuntimeError("bad")),
            )
        self.assertIn("alpha", buf.getvalue())
        buf = io.StringIO()
        with (
            contextlib.redirect_stdout(buf),
            patch.object(pr, "_write_frame", side_effect=RuntimeError("bad")),
        ):
            pr.print_table(df)
        self.assertIn("alpha", buf.getvalue())

        class _BadLen:
            def __len__(self):
                raise RuntimeError("boom")

            def __str__(self):
                return "badlen-frame"

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pr.print_table(_BadLen(), max_rows=1)
        self.assertIn("badlen-frame", buf.getvalue())

    def test_expand_aliases_and_format_state_values(self):
        with patch.object(pr._cfg, "expand_perfconfig_aliases", return_value="X"):
            self.assertEqual(pr.expand_aliases("@x"), "X")
            self.assertEqual(pr.expand_aliases(("@x", 1)), ("X", 1))
            self.assertEqual(pr.expand_aliases(["@x"]), ["X"])
            self.assertEqual(pr.expand_aliases({"@x"}), {"X"})
        self.assertEqual(pr.expand_aliases(5), 5)
        self.assertEqual(pr.expand_aliases("plain"), "plain")
        self.assertEqual(
            pr._format_state_values([None, "s", [1, "bad", 2.5], 3]),
            ["", "s", "[1, bad, 2.5]", "[3]"],
        )

    def test_format_table_fallbacks(self):
        df = pd.DataFrame({"name": ["alpha"], "cycles": [1.0]})
        with patch.object(pr, "_is_bool_series", side_effect=RuntimeError("bad")):
            text = pr.format_table(df).to_string()
        self.assertIn("alpha", text)
        self.assertIn("1", text)
        with patch.object(pr, "_format_number_values", side_effect=RuntimeError("bad")):
            text = pr.format_table(df).to_string()
        self.assertIn("alpha", text)
        duration = pd.DataFrame({"duration_time": [1000000000]})
        with patch.object(
            pr, "_format_duration_values", side_effect=RuntimeError("bad")
        ):
            text = pr.format_table(duration).to_string()
        self.assertIn("duration_time", text)
        with patch.object(pr.pd, "notna", side_effect=RuntimeError("bad")):
            text = pr.format_table(df).to_string()
        self.assertIn("alpha", text)
