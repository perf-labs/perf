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

# pylint: disable=reimported,protected-access,too-few-public-methods,unused-argument

import importlib.machinery
import importlib.util
import inspect
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd
import pytest

import perf
import perf.dbg as dbg_mod
import perf.mca as mca_mod
from perf.arch import arch as get_arch
from perf.bench import to_json
from perf.mca import _instructions


def _cli():
    path = Path(__file__).resolve().parent.parent / "bin" / "perf-analyze"
    loader = importlib.machinery.SourceFileLoader("perfcli_analyze", str(path))
    spec = importlib.util.spec_from_loader("perfcli_analyze", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


cli = _cli()


_MODEL = {
    "mov": (1.0, 0.2, 1.0, "1*p0156B"),
    "imul": (3.0, 1.0, 1.0, "1*p1"),
    "nop": (float("nan"), 0.25, 0.0, None),
}
_BLANK = (float("nan"), float("nan"), float("nan"), None)


@pytest.fixture(autouse=True)
def _uops_info(monkeypatch):
    def fake(insns, target=None):
        return [
            _MODEL.get(str(getattr(insn, "mnemonic", "")).lower(), _BLANK)
            for insn in insns
        ]

    monkeypatch.setattr(mca_mod, "_arch_costs", fake)


def _insn_columns(df):
    return [
        c
        for c in df.columns
        if not str(c).startswith("data.") and c not in ("file", "name")
    ]


def _nonempty(df, column):
    return [
        str(value) for value in df[column].tolist() if pd.notna(value) and str(value)
    ]


def _args(**kw):
    code = kw.pop("code", None)
    file = kw.pop("file", None)
    target = kw.pop("target", None)
    if code is None:
        code = f"{file}:{target}" if file and target else (file or target)
    base = {
        "code": code,
        "name": kw.get("name", None),
        "config": kw.get("config", None),
        "data": kw.get("data", None),
        "event": kw.get("event", None),
        "data_paths": kw.get("data_paths", None),
        "json": kw.get("json", False),
        "interactive": False,
        "setup": kw.get("setup", None),
        "teardown": kw.get("teardown", None),
    }
    return SimpleNamespace(**base)


def _run(args):
    buf = io.StringIO()
    paths = getattr(args, "data_paths", None) or []
    with patch("sys.stdout", buf):
        cli.main(args, paths)
    return buf.getvalue()


class TestInstructions(unittest.TestCase):
    def _code(self, asm, base=0x1000000):
        arch = get_arch()
        return arch, arch.assemble(asm, base)

    def test_follows_branch_over_undecodable_bytes(self):
        arch, blob = self._code(
            "jmp 0x1000007; .byte 0xff, 0xff, 0xff, 0xff, 0xff; nop"
        )
        followed = [i.address for i in _instructions(arch, blob, 0x1000000)]
        linear = [i.address for i in arch.disassembler().disasm(blob, 0x1000000)]
        self.assertEqual(followed, [0x1000000, 0x1000007])
        self.assertEqual(linear, [0x1000000])

    def test_backward_branch_terminates(self):
        arch, blob = self._code("nop; jmp 0x1000000")
        got = [i.address for i in _instructions(arch, blob, 0x1000000)]
        self.assertEqual(got, [0x1000000, 0x1000001])

    def test_out_of_range_branch_is_not_followed(self):
        arch, blob = self._code("jmp 0x2000000; .byte 0xff, 0xff")
        got = [i.address for i in _instructions(arch, blob, 0x1000000)]
        self.assertEqual(got, [0x1000000])

    def test_sweep_continues_after_branch(self):
        arch, blob = self._code("jmp 0x2000000; nop")
        got = [i.address for i in _instructions(arch, blob, 0x1000000)]
        self.assertEqual(got, [0x1000000, 0x1000005])

    def test_branch_imm_targets_only_for_branches(self):
        arch, blob = self._code("mov rax, 0x1000000; jmp 0x1000011; nop")
        insns = list(_instructions(arch, blob, 0x1000000))
        self.assertEqual(arch.branch_imm_targets(insns[0]), ())
        self.assertEqual(arch.branch_imm_targets(insns[1]), [0x1000011])

    def test_memory_operand_is_not_a_branch_target(self):
        arch, blob = self._code("mov rax, [0x1000000]; ret")
        insns = list(_instructions(arch, blob, 0x1000000))
        self.assertEqual(arch.branch_imm_targets(insns[0]), ())


class TestInstructionFrame(unittest.TestCase):
    def test_many_data_columns_are_added_without_fragmentation(self):
        from perf.mca import _instruction_frame

        arch = get_arch()
        blob = arch.assemble("nop", 0x1000)
        insns = list(arch.disassembler().disasm(blob, 0x1000))
        records = {0x1000: {f"data.r{i}": i for i in range(40)}}
        with warnings.catch_warnings():
            warnings.simplefilter("error", pd.errors.PerformanceWarning)
            df = _instruction_frame(insns, records)
        self.assertEqual(df["data.r0"].tolist(), [0])
        self.assertEqual(df["data.r39"].tolist(), [39])
        self.assertEqual(len(df), 1)


class TestAsm(unittest.TestCase):
    def test_columns_and_rows(self):
        df = perf.analyze(target={"asm": "mov eax, 42; add eax, ebx"})
        self.assertEqual(
            df.columns.tolist(),
            [
                "address",
                "encoding",
                "size",
                "latency",
                "throughput",
                "uops",
                "ports",
                "assembly-intel",
                "source",
            ],
        )
        self.assertNotIn("depth", df.columns)
        with_depth = perf.analyze(
            target={"asm": "mov eax, 42; add eax, ebx"}, event=["depth"]
        )
        self.assertEqual(with_depth["depth"].tolist(), [0, 0])
        self.assertEqual(df.index.tolist(), [0, 1])
        self.assertEqual(len(df), 2)
        self.assertNotIn("mode", df.columns)
        self.assertEqual(
            df["assembly-intel"].tolist(), ["mov eax, 0x2a", "add eax, ebx"]
        )
        self.assertEqual(df["encoding"].tolist(), ["b8 2a 00 00 00", "01 d8"])
        self.assertEqual(df["size"].tolist(), [5, 2])
        self.assertEqual(df["address"].tolist(), [0x1000000, 0x1000005])

    def test_default_events(self):
        from perf.cfg import event_defaults

        self.assertEqual(
            event_defaults("analyze"),
            [
                "address",
                "encoding",
                "size",
                "latency",
                "throughput",
                "uops",
                "ports",
                "assembly-intel",
                "data.*",
                "field.*",
                "source",
            ],
        )

    def test_default_takes_the_state_columns(self):
        df = perf.analyze(target={"asm": "mov rax, rdi"}, data={"regs": {"rdi": 5}})
        self.assertIn("data.rdi", df.columns)

    def test_attrs(self):
        df = perf.analyze(target={"asm": "mov eax, 42"}, name="snip")
        self.assertEqual(df.attrs["name"], "snip")
        self.assertEqual(df.attrs["code"], "mov eax, 0x2a;")
        self.assertIsNone(df.attrs["file"])
        self.assertNotIn("data", df.attrs)

    def test_uops_info_latency_and_throughput(self):
        df = perf.analyze(target={"asm": "mov eax, 42; imul ecx, edx; nop"})
        self.assertEqual(df["latency"].tolist()[0:2], [1.0, 3.0])
        self.assertEqual(df["throughput"].tolist()[0:2], [0.2, 1.0])
        self.assertTrue(pd.isna(df["latency"].iloc[2]))
        self.assertEqual(df["throughput"].iloc[2], 0.25)

    def test_uops_info_reports_unknown_forms_as_nan(self):
        df = perf.analyze(target={"asm": "leave"})
        self.assertTrue(df["latency"].isna().all())
        self.assertTrue(df["throughput"].isna().all())
        self.assertTrue(df["uops"].isna().all())
        self.assertTrue(df["ports"].isna().all())

    def test_uops_info_columns_follow_the_instructions(self):
        df = perf.analyze(
            target={"asm": "mov eax, 42"}, event=["assembly-intel,latency,uops,ports"]
        )
        self.assertEqual(_insn_columns(df)[-1], "ports")

    def test_uops_arch_config_is_forwarded(self):
        seen = []

        def fake(insns, target=None):
            seen.append(target)
            return [(1.0, 0.5, 1.0, "1*p0") for _ in insns]

        with patch.object(mca_mod, "_arch_costs", fake):
            perf.analyze(target={"asm": "nop"}, config={"arch": "SKX"})
        self.assertEqual(seen, ["SKX"])

    def test_name_defaults_to_normalized_code(self):
        df = perf.analyze(target={"asm": "mov eax, 42"}, event=["name"])
        self.assertEqual(df["name"].unique().tolist(), ["mov eax, 0x2a;"])

    def test_branch_is_labelled(self):
        df = perf.analyze(target={"asm": "mov eax, 1; jl 0x1000007; mov ebx, 2"})
        self.assertIn("jl .L1000007", df["assembly-intel"].tolist())

    def test_state_columns_hold_the_explored_data(self):
        code = "mov rax, rdi; add rax, 1; ret"
        df = perf.analyze(target={"asm": code}, data={"regs": {"rdi": 15}})
        self.assertEqual(
            df["assembly-intel"].tolist(), ["mov rax, rdi", "add rax, 1", "ret"]
        )
        self.assertEqual(df["data.rdi"].tolist(), [[15], [15], [15]])

    def test_only_the_data_the_target_reads_is_state(self):
        code = "mov rax, rdi; add rax, 1; ret"
        df = perf.analyze(target={"asm": code}, data={"regs": {"rdi": 15}})
        self.assertEqual([c for c in df.columns if c.startswith("data.")], ["data.rdi"])
        self.assertNotIn("data.rax", df.columns)

    def test_state_columns_cover_every_state(self):
        df = perf.analyze(target={"asm": "mov rax, rdi; add rax, 1; ret"})
        self.assertEqual(len(df), 3)
        self.assertEqual(df.index.tolist(), [0, 1, 2])

    def test_harness_registers_are_not_state(self):
        df = perf.analyze(target={"asm": "mov rax, rdi; add rax, 1; ret"})
        self.assertNotIn("data.rsp", df.columns)
        self.assertNotIn("data.rbp", df.columns)
        self.assertNotIn("data.rip", df.columns)

    def test_state_columns_are_always_lists(self):
        df = perf.analyze(target={"asm": "mov rax, rdi"}, data={"regs": {"rdi": 1}})
        self.assertEqual(df["data.rdi"].tolist(), [[1]])

    def test_column_selects_columns(self):
        df = perf.analyze(
            target={"asm": "mov eax, 42; ret"}, event=["assembly-intel", "encoding"]
        )
        self.assertEqual(df.columns.tolist(), ["assembly-intel", "encoding"])

    def test_index_is_hidden_unless_selected(self):
        df = perf.analyze(target={"asm": "mov eax, 42; ret"}, event=["assembly-intel"])
        self.assertNotIn("index", df.columns)
        df = perf.analyze(
            target={"asm": "mov eax, 42; ret"}, event=["assembly-intel", "index"]
        )
        self.assertEqual(df.columns.tolist(), ["assembly-intel", "index"])

    def test_no_index_by_default(self):
        df = perf.analyze(target={"asm": "mov eax, 42; ret"})
        self.assertNotIn("index", df.columns)
        self.assertEqual(df.columns.tolist()[0], "address")

    def test_column_selects_data(self):
        df = perf.analyze(
            target={"asm": "mov rax, rdi"},
            data={"regs": {"rdi": 15}},
            event=["assembly-intel", "data*"],
        )
        self.assertEqual(df.columns.tolist(), ["assembly-intel", "data.rdi"])

    def test_column_expands_a_bare_wildcard(self):
        every = perf.analyze(target={"asm": "mov eax, 42; ret"}, event=["*"])
        default = perf.analyze(target={"asm": "mov eax, 42; ret"})
        self.assertEqual(
            every.columns.tolist(),
            [
                "address",
                "encoding",
                "size",
                "latency",
                "throughput",
                "uops",
                "ports",
                "depth",
                "assembly-intel",
                "assembly-att",
                "file",
                "name",
            ],
        )
        only = perf.analyze(target={"asm": "mov eax, 42"}, event=["size"])
        self.assertNotIn("index", only.columns)
        self.assertEqual(
            default.columns.tolist(),
            [
                "address",
                "encoding",
                "size",
                "latency",
                "throughput",
                "uops",
                "ports",
                "assembly-intel",
                "source",
            ],
        )
        self.assertTrue(
            (set(default.columns) - {"source"}).issubset(set(every.columns))
        )

    def test_column_selects_the_identity(self):
        df = perf.analyze(target={"asm": "mov eax, 42; ret"}, event=["name", "file"])
        self.assertEqual(df.columns.tolist(), ["name", "file"])

    def test_column_is_comma_separated(self):
        df = perf.analyze(
            target={"asm": "mov eax, 42; ret"}, event="assembly-intel,encoding"
        )
        self.assertEqual(df.columns.tolist(), ["assembly-intel", "encoding"])

    def test_column_takes_an_expression(self):
        df = perf.analyze(target={"asm": "mov eax, 42; ret"}, event=["size/latency"])
        self.assertEqual(df.columns.tolist(), ["size/latency"])
        self.assertEqual(df["size/latency"].iloc[0], 5.0)

    def test_unknown_column(self):
        with self.assertRaises(ValueError) as ctx:
            perf.analyze(target={"asm": "mov eax, 42"}, event=["nope"])
        self.assertIn("unknown columns: nope", str(ctx.exception))

    def test_memory_columns_hold_the_data(self):
        code = "mov rax, [rsi]; mov rcx, [rsi+8]; ret"
        data = {"regs": {"rsi": 0x3232}, "mem": {"0x3232": 99, "0x323a": 7}}
        df = perf.analyze(target={"asm": code}, data=data)
        self.assertEqual(df["data.0x3232"].iloc[0], [99])
        self.assertEqual(df["data.0x323a"].iloc[1], [7])
        self.assertEqual([c for c in df.columns if str(c).startswith("mem-")], [])

    def test_a_store_overrides_the_data_for_the_next_load(self):
        code = "mov qword ptr [rdi], rsi; mov rax, [rdi]; ret"
        data = {"regs": {"rdi": 0x3232, "rsi": 7}, "mem": {"0x3232": 0}}
        df = perf.analyze(target={"asm": code}, data=data)
        store = df[df["assembly-intel"].str.startswith("mov qword")]
        load = df[df["assembly-intel"].str.startswith("mov rax")]
        self.assertEqual(store["data.0x3232"].tolist(), [[7]])
        self.assertEqual(load["data.0x3232"].tolist(), [[7]])

    def test_bad_asm(self):
        with self.assertRaises(ValueError):
            perf.analyze(target={"asm": "not_an_instruction"})

    def test_requires_code(self):
        with self.assertRaises(TypeError):
            perf.analyze()

    def test_rejects_reserved_data_regs(self):
        for reg in ("r8", "r9", "r10", "rsp", "rip"):
            with self.subTest(reg=reg), self.assertRaisesRegex(ValueError, "reserved"):
                perf.analyze(target={"asm": "mov eax, 42"}, data={"regs": {reg: 1}})
        with self.assertRaisesRegex(ValueError, "reserved"):
            perf.analyze(target={"asm": "mov eax, 42"}, data={"r8": 1})

    def test_json_envelope(self):
        df = perf.analyze(target={"asm": "mov eax, 42"}, data={"regs": {"rax": 15}})
        payload = json.loads(to_json(df))
        self.assertIn("output", payload)
        row = payload["output"][0]
        self.assertEqual(row["assembly-intel"], "mov eax, 0x2a")
        self.assertIn("rax", row["data"])


class TestCli(unittest.TestCase):
    def test_table_renders_assembly(self):
        text = _run(_args(code="mov eax, 42; add eax, ebx"))
        parsed = cli.table_to_df(text)
        self.assertEqual(
            parsed["assembly-intel"].tolist(), ["mov eax, 0x2a", "add eax, ebx"]
        )

    def test_encoding_renders_assembly(self):
        text = _run(_args(code="mov eax, 42; add eax, ebx"))
        parsed = cli.table_to_df(text)
        self.assertEqual(parsed["encoding"].tolist(), ["b8 2a 00 00 00", "01 d8"])

    def test_printed_table_round_trips_through_the_reader(self):

        df = pd.DataFrame(
            {
                "index": [0, 1],
                "assembly-intel": ["mov eax, 0x2a", "add eax, ebx"],
                "encoding": ["b8 2a 00 00 00", "01 d8"],
                "size": [5, 2],
            }
        )
        text = cli.format_analyze_table(df)
        parsed = cli.table_to_df(text)
        self.assertEqual(
            parsed["assembly-intel"].tolist(), df["assembly-intel"].tolist()
        )
        self.assertEqual(parsed["encoding"].tolist(), df["encoding"].tolist())
        self.assertEqual(parsed["size"].tolist(), [5, 2])

    def test_display_does_not_indent_plain_assembly(self):
        df = pd.DataFrame(
            {
                "index": [0, 1, 2, 3],
                "address": [0x1000, 0x1002, 0x1004, 0x1007],
                "size": [2, 2, 3, 1],
                "assembly-intel": [
                    "test edi, 1",
                    "je .L1007",
                    "add eax, 1",
                    "nop",
                ],
            }
        )
        df.attrs["config"] = {"assembly-intel": {"syntax": "intel"}}
        parsed = cli.table_to_df(cli.format_analyze_table(df))
        self.assertEqual(
            parsed["assembly-intel"].tolist(), df["assembly-intel"].tolist()
        )

    def test_analyze_cli_rejects_filter_option(self):
        parser = cli._build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["mov eax, 42", "--filter", "size > 1"])

    def test_analyze_adds_assembly_and_depth(self):
        df = perf.analyze(
            target={"asm": "test edi, 1; jz 0x100000b; add eax, 1; nop"},
            event=["depth", "assembly-intel"],
        )
        self.assertEqual(df.columns.tolist(), ["depth", "assembly-intel"])
        self.assertEqual(
            df["assembly-intel"].tolist(),
            ["test edi, 1", "je .L100000b", "add eax, 1", "nop"],
        )
        self.assertEqual(df["depth"].tolist(), [0, 0, 1, 0])

    def test_depth_marks_a_loop_body(self):
        df = perf.analyze(
            target={"asm": "xor eax, eax; add eax, 1; cmp eax, 5; jne 0x1000000; ret"},
            event=["depth"],
        )
        self.assertEqual(df["depth"].tolist(), [0, 1, 1, 1, 0])

    def test_branch_to_a_lower_address_keeps_the_listing_order(self):
        df = perf.analyze(
            target={"asm": "nop; jmp 0x1000000; ret"},
            event=["index", "depth"],
            config={"mode": "disassemble"},
        )
        self.assertEqual(df["index"].tolist(), [0, 1, 2])
        self.assertEqual(df["depth"].tolist(), [0, 1, 0])

    def test_analyze_display_keeps_depth(self):
        df = perf.analyze(
            target={"asm": "test edi, 1; jz 0x100000b; add eax, 1; nop"},
            event=["index", "depth"],
        )
        parsed = cli.table_to_df(cli.format_analyze_table(df))
        self.assertEqual(parsed["depth"].tolist(), [0, 0, 1, 0])

    def test_removed_flow_columns_are_rejected(self):
        with self.assertRaises(ValueError):
            perf.analyze(
                target={"asm": "mov eax, 42"},
                event=["assembly-intel-flow"],
            )

    def test_empty_columns_are_hidden_but_kept_in_the_frame(self):
        df = pd.DataFrame(
            {
                "index": [0, 1],
                "assembly-intel": ["mov eax, 1", "ret"],
                "field-name": [None, None],
            }
        )
        text = cli.format_analyze_table(df)
        self.assertEqual(
            cli.table_to_df(text).columns.tolist(), ["index", "assembly-intel"]
        )
        self.assertIn("field-name", df.columns)

    def test_all_empty_columns_hide_the_table(self):
        df = pd.DataFrame(
            {
                "field-name": [None, float("nan")],
                "field-offset": ["", "  "],
            }
        )
        self.assertEqual(cli.format_analyze_table(df), "")

    def test_has_display_value_edge_cases(self):
        for value in (None, float("nan"), pd.NA, "", "  ", [], {}, [None], b""):
            with self.subTest(value=value):
                self.assertFalse(cli._has_display_value(value))
        for value in (0, False, "x", [0], {"a": 1}, b"x"):
            with self.subTest(value=value):
                self.assertTrue(cli._has_display_value(value))

    def test_drop_empty_columns_keeps_a_complete_frame(self):
        df = pd.DataFrame({"index": [0], "assembly-intel": ["ret"]})
        self.assertEqual(
            cli._drop_empty_columns(df).columns.tolist(), ["index", "assembly-intel"]
        )

    def test_drop_empty_columns_keeps_standard_columns(self):
        df = pd.DataFrame({"latency": [None], "field-name": [None]})
        self.assertEqual(cli._drop_empty_columns(df).columns.tolist(), ["latency"])

    def test_event_selects_the_columns(self):
        parser = cli._build_parser()
        for flag in ("-e", "--event"):
            options = parser.parse_args(
                ["mov eax, 42", flag, "assembly-intel,encoding"]
            )
            self.assertEqual(options.event, ["assembly-intel,encoding"], flag)

    def test_missing_config_file_is_a_clean_cli_error(self):
        with self.assertRaises(SystemExit):
            cli.parse_target_args(
                cli._build_parser(),
                ["mov eax, 42", "--config", "/nonexistent/analyze.json"],
            )

    def test_arch_config_is_accepted(self):
        args = cli.parse_target_args(
            cli._build_parser(), ["mov eax, 42", "--config.arch=SKX"]
        )
        self.assertEqual(args.config["arch"], "SKX")

    def test_debug_context_config_is_unknown(self):
        with self.assertRaises(SystemExit):
            cli.parse_target_args(
                cli._build_parser(),
                ["mov eax, 42", "--config.debug_context=1"],
            )

    def test_csv_duration_values_are_converted_to_ns(self):
        df = cli.table_to_df(
            "file,name,mode,operations,duration_time\n"
            "a.out,func,latency,1,3.00ns\n"
            "a.out,func,latency,1,1.50us\n"
        )
        self.assertEqual(df["duration_time"].tolist(), [3.0, 1500.0])


class TestCliDataPaths(unittest.TestCase):
    def test_load_paths_keeps_files_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "a.json")
            b = os.path.join(tmp, "b.json")
            Path(a).write_text(
                json.dumps({"file": "a@1", "name": "a", "output": [{"m": 1}]}),
                encoding="utf-8",
            )
            Path(b).write_text(
                json.dumps({"file": "b@1", "name": "b", "output": [{"m": 2}]}),
                encoding="utf-8",
            )
            frames = cli.load_paths([a, b])
        self.assertEqual(len(frames), 2)
        self.assertEqual([f["name"].unique().tolist() for f in frames], [["a"], ["b"]])

    def test_load_path_accepts_split_orientation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "data.json")
            Path(path).write_text(
                json.dumps(
                    {
                        "address": {"0": 0x1000, "1": 0x1001},
                        "cycles": {"0": 1.0, "1": 2.0},
                    }
                ),
                encoding="utf-8",
            )
            frames = cli.load_paths([path])
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["cycles"].tolist(), [1.0, 2.0])


class TestPerfConfig(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp, True)
        self._cwd = os.getcwd()
        self.addCleanup(os.chdir, self._cwd)
        os.chdir(self._tmp)
        Path(".perfconfig").write_text(
            "; a comment\n"
            "[analyze]\ncustom = analyze\nfunc.align = 32 # inline\n"
            "[view]\nstat = p50\n",
            encoding="utf-8",
        )
        from perf.cfg import perfconfig_entries

        self.entries = perfconfig_entries("analyze")

    def _subparser(self):
        import argparse

        parser = argparse.ArgumentParser(prog="perf")
        analyze = parser.add_subparsers(dest="command").add_parser("analyze")
        analyze.add_argument("file", nargs="?", default=None)
        analyze.add_argument("target", nargs="?", default=None)
        analyze.add_argument("asm", nargs="?", default=None)
        analyze.add_argument("-e", "--event", action="append", default=None)
        return analyze

    def test_only_the_own_section_is_read(self):
        self.assertEqual(self.entries["custom"], "analyze")
        self.assertEqual(self.entries["func.align"], "32")
        self.assertNotIn("stat", self.entries)

    def test_dotted_section_keys_merge_into_containers(self):
        from perf.cfg import _known, analyze_config

        sub = self._subparser()
        self.assertFalse(_known(sub, "config.func.align"))
        self.assertFalse(_known(sub, "data.rdi"))
        self.assertTrue(_known(sub, "event"))
        cfg = analyze_config()
        self.assertEqual(cfg["custom"], "analyze")
        self.assertEqual(cfg["func"], {"align": 32})

    def test_given_flags_win_over_the_file(self):
        parser = self._subparser()
        argv = cli.apply_perfconfig(parser, ["-e", "assembly-intel", "mov eax, 42"])
        self.assertEqual(argv, ["-e", "assembly-intel", "mov eax, 42"])

    def test_dotted_config_values_are_parsed(self):
        from perf.util import parse_value

        self.assertEqual(parse_value("hit_rate:100"), {"hit_rate": 100})
        self.assertEqual(parse_value("[1, 2,3]"), [1, 2, 3])


_DEBUG_EXE_CACHE = {}
_DEBUG_EXE_DIR = []


def _debug_exe(test, source=None, opt="-O0", debug=True, compiler="gcc"):
    key = (source or "default", opt, debug, compiler)
    cached = _DEBUG_EXE_CACHE.get(key)
    if cached is not None and os.path.exists(cached):
        return cached
    if not _DEBUG_EXE_DIR:
        _DEBUG_EXE_DIR.append(tempfile.mkdtemp(prefix="perf-debug-"))
    tmp = tempfile.mkdtemp(dir=_DEBUG_EXE_DIR[0])
    source_name = "prog.cpp" if compiler.endswith("++") else "prog.c"
    Path(os.path.join(tmp, source_name)).write_text(
        source
        or (
            "long myfunc(long x){\n"
            "  long sum = 0;\n"
            "  for (int i = 0; i < 4; i++) {\n"
            "    if (x > 2) sum += x * i;\n"
            "    else sum -= i;\n"
            "  }\n"
            "  return sum;\n"
            "}\n"
            "int main() { return (int)myfunc(3); }\n"
        ),
        encoding="utf-8",
    )
    if shutil.which(compiler) is None:
        test.skipTest(f"{compiler} unavailable")
    cwd = os.getcwd()
    os.chdir(tmp)
    try:
        command = [compiler, *str(opt).split()]
        if debug:
            command.append("-g")
        command += ["-fno-inline", "-o", "prog", source_name]
        done = subprocess.run(command, capture_output=True, check=False)
    finally:
        os.chdir(cwd)
    exe = os.path.join(tmp, "prog")
    if done.returncode != 0 or not os.path.exists(exe):
        test.skipTest(f"{compiler} build failed")
    _DEBUG_EXE_CACHE[key] = exe
    return exe


_FIELDS_SOURCE = """
struct Pair { double first; double second; };
struct Record { long id; double value; int count; struct Pair pair; };
struct Record record = {1, 2.5, 3, {4.0, 5.0}};
struct Coord { int x; int y; };
struct Item { long id; struct Coord pos; double amount; };
struct Catalog { struct Item items[2]; int count; };
struct Catalog catalog = {{{1, {2, 3}, 4.5}, {5, {6, 7}, 8.5}}, 2};

__attribute__((noinline)) double record_value(struct Record *r) {
  return r->value + r->pair.second;
}
__attribute__((noinline)) double global_value(void) {
  return record.value + record.pair.second;
}
__attribute__((noinline)) int catalog_y(void) {
  return catalog.items[1].pos.y + catalog.count;
}
__attribute__((noinline)) double item_amount(struct Catalog *c, int i) {
  return c->items[i].amount;
}
__attribute__((noinline)) double choose(struct Record *r, int c) {
  struct Record *p;
  if (c) p = r; else p = &record;
  return p->value;
}
int main(void) {
  return (int)(record_value(&record) + global_value()) + catalog_y() +
         (int)item_amount(&catalog, 0) + (int)choose(&record, 1);
}
"""


_FIELD_TYPES_SOURCE = """
struct Pad { char c; long d; };
struct Pad pad = {'a', 2};
enum Color { RED, GREEN };
struct Colors { enum Color color; int value; };
struct Colors colors = {GREEN, 7};
typedef double Money;
struct Wallet { Money amount; int currency; };
struct Wallet wallet = {3.5, 1};
struct Aligned { int values[2]; } __attribute__((aligned(64)));
struct Aligned aligned = {{1, 2}};
struct Bits { unsigned flag : 1; unsigned value : 31; };
struct Bits bits = {1, 7};

__attribute__((noinline)) int read_pad(void) {
  return *(int *)((char *)&pad + 4);
}
__attribute__((noinline)) int read_color(void) { return colors.value; }
__attribute__((noinline)) double read_wallet(void) { return wallet.amount; }
__attribute__((noinline)) int out_of_bounds(void) { return aligned.values[5]; }
__attribute__((noinline)) int scalar_pointer(int *p) { return *p; }
__attribute__((noinline)) int bitfield_value(void) { return bits.value; }
int main(void) {
  return read_pad() + read_color() + (int)read_wallet() + out_of_bounds() +
         scalar_pointer(&colors.value) + bitfield_value();
}
"""

_FIELD_CPP_SOURCE = """
namespace sample {
struct Base { int seq; };
struct Record : Base { double value; long count; double get() const; };
typedef Record RecordAlias;
Record record = {{1}, 2.5, 3};
double Record::get() const { return value + seq; }
struct Anon { int a; union { int b; long long c; }; };
Anon anon = {1, {2}};

__attribute__((noinline)) double value_of(const RecordAlias *r) {
  return r->value + r->seq;
}
__attribute__((noinline)) double global_value() {
  return record.value + record.seq;
}
__attribute__((noinline)) int anon_b() { return anon.b; }
}
int main() {
  return (int)(sample::value_of(&sample::record) + sample::global_value()) +
         sample::anon_b();
}
"""


def _field_rows_by_name(df):
    return {
        row["field-name"]: (
            int(row["field-offset"]),
            int(row["field-size"]),
        )
        for _, row in df.iterrows()
        if pd.notna(row["field-name"])
    }


def _debug_seen(test, exe, **kw):
    import angr

    from perf.bench import _bench_project_entry

    _bench_project_entry.cache_clear()
    test.addCleanup(_bench_project_entry.cache_clear)
    seen = []
    real = angr.Project

    def wrap(*args, **kwargs):
        seen.append(kwargs.get("load_debug_info"))
        return real(*args, **kwargs)

    with patch("angr.Project", side_effect=wrap):
        _bench_project_entry.cache_clear()
        df = perf.analyze(target=f"{exe}:myfunc", **kw)
    return seen, df


class TestDebugLoad(unittest.TestCase):
    def test_without_debug_never_loads_debug_info(self):
        exe = _debug_exe(self)
        seen, _ = _debug_seen(self, exe, event=["index", "assembly-intel"])
        self.assertTrue(seen)
        self.assertNotIn(True, seen)

    def test_with_debug_loads_debug_info_for_the_target(self):
        exe = _debug_exe(self)
        seen, _ = _debug_seen(self, exe, event=["source-debug"])
        self.assertIn(True, seen)

    def test_snippet_never_loads_debug_info(self):
        import angr

        seen = []
        real = angr.Project

        def wrap(*args, **kwargs):
            seen.append(kwargs.get("load_debug_info"))
            return real(*args, **kwargs)

        with patch("angr.Project", side_effect=wrap):
            perf.analyze(
                target={"asm": "mov eax, 42"},
                event=["source-debug"],
            )
        self.assertEqual(seen, [])


class TestDebugColumns(unittest.TestCase):
    def test_debug_adds_no_line_or_code_columns(self):
        df = perf.analyze(
            target={"asm": "mov eax, 42"},
            event=["source-debug"],
        )
        self.assertNotIn("line", df.columns)
        self.assertNotIn("code", df.columns)

    def test_binary_debug_adds_the_source_debug_column(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc",
            event=["source-debug"],
        )
        self.assertNotIn("line", df.columns)
        self.assertNotIn("code", df.columns)
        self.assertEqual(df.columns.tolist(), ["source-debug"])
        self.assertTrue(any(value for value in df["source-debug"].tolist()))

    def test_line_and_code_are_unknown_columns(self):
        with self.assertRaises(ValueError) as ctx:
            perf.analyze(target={"asm": "mov eax, 42"}, event=["line"])
        self.assertIn("unknown columns: line", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            perf.analyze(target={"asm": "mov eax, 42"}, event=["code"])
        self.assertIn("unknown columns: code", str(ctx.exception))

    def test_event_help_names_no_line_or_code(self):
        text = cli._build_parser().format_help()
        self.assertNotIn("line,code", text)


class TestFieldColumns(unittest.TestCase):
    def test_global_fields_use_dwarf_names_offsets_and_sizes(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:global_value",
            event=["assembly-intel", "field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertEqual(
            df.columns.tolist(),
            ["assembly-intel", "field-name", "field-offset", "field-size"],
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["record.value"], (8, 8))
        self.assertEqual(fields["record.pair.second"], (32, 8))

    def test_register_parameter_fields(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:record_value",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["r->value"], (8, 8))
        self.assertEqual(fields["r->pair.second"], (32, 8))

    def test_stack_parameter_fields_from_the_frame(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O0")
        df = perf.analyze(
            target=f"{exe}:record_value",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["r->value"], (8, 8))
        self.assertEqual(fields["r->pair.second"], (32, 8))

    def test_nested_and_array_fields(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:catalog_y",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["catalog.items[1].pos.y"], (36, 4))
        self.assertEqual(fields["catalog.count"], (48, 4))

    def test_cpp_namespaces_inheritance_aliases_and_anonymous_members(self):
        exe = _debug_exe(self, _FIELD_CPP_SOURCE, opt="-O2", compiler="g++")
        df = perf.analyze(
            target=f"{exe}:sample::value_of",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["r->seq"], (0, 4))
        self.assertEqual(fields["r->value"], (8, 8))

        df = perf.analyze(
            target=f"{exe}:sample::global_value",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["sample::record.seq"], (0, 4))
        self.assertEqual(fields["sample::record.value"], (8, 8))

        df = perf.analyze(
            target=f"{exe}:sample::anon_b",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertEqual(_field_rows_by_name(df)["sample::anon.b"], (8, 4))

    def test_cpp_member_function_uses_this(self):
        exe = _debug_exe(self, _FIELD_CPP_SOURCE, opt="-O2", compiler="g++")
        df = perf.analyze(
            target=f"{exe}:sample::Record::get",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["this->seq"], (0, 4))
        self.assertEqual(fields["this->value"], (8, 8))

    def test_clang_dwarf5_fields(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2", compiler="clang")
        df = perf.analyze(
            target=f"{exe}:global_value",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["record.value"], (8, 8))
        self.assertEqual(fields["record.pair.second"], (32, 8))
        df = perf.analyze(
            target=f"{exe}:catalog_y",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["catalog.items[1].pos.y"], (36, 4))
        self.assertEqual(fields["catalog.count"], (48, 4))

    def test_typedef_enum_padding_and_scalar_pointer(self):
        exe = _debug_exe(self, _FIELD_TYPES_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:read_wallet",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertEqual(_field_rows_by_name(df)["wallet.amount"], (0, 8))
        df = perf.analyze(
            target=f"{exe}:read_color",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertEqual(_field_rows_by_name(df)["colors.value"], (4, 4))
        for name in ("read_pad", "out_of_bounds", "scalar_pointer"):
            df = perf.analyze(
                target=f"{exe}:{name}",
                event=["field-name"],
                config={"mode": "disassemble"},
            )
            self.assertTrue(df["field-name"].isna().all(), name)
        df = perf.analyze(
            target=f"{exe}:bitfield_value",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertTrue(df["field-name"].isna().all())

    def test_dwarf2_member_offsets_are_expressions(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2 -gdwarf-2")
        df = perf.analyze(
            target=f"{exe}:global_value",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["record.value"], (8, 8))
        self.assertEqual(fields["record.pair.second"], (32, 8))

    def test_stack_local_pointer_fields(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O0")
        df = perf.analyze(
            target=f"{exe}:choose",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertEqual(_field_rows_by_name(df)["p->value"], (8, 8))

    def test_fields_from_a_relocatable_object(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        directory = os.path.dirname(exe)
        source = os.path.join(directory, "prog.c")
        obj = os.path.join(directory, "prog.o")
        done = subprocess.run(
            ["gcc", "-O2", "-g", "-fno-inline", "-c", "-o", obj, source],
            capture_output=True,
            check=False,
        )
        if done.returncode != 0:
            self.skipTest("gcc object build failed")
        df = perf.analyze(
            target=f"{obj}:record_value",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        fields = _field_rows_by_name(df)
        self.assertEqual(fields["r->value"], (8, 8))
        self.assertEqual(fields["r->pair.second"], (32, 8))

    def test_indexed_access_is_not_guessed(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:item_amount",
            event=["assembly-intel", "field-name"],
            config={"mode": "disassemble"},
        )
        self.assertTrue(df["field-name"].isna().all())

    def test_local_pointer_fields(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:choose",
            event=["field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertEqual(_field_rows_by_name(df)["p->value"], (8, 8))

    def test_fields_are_blank_without_dwarf(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2", debug=False)
        df = perf.analyze(
            target=f"{exe}:record_value",
            event=["assembly-intel", "field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertTrue(df["field-name"].isna().all())
        self.assertTrue(df["field-offset"].isna().all())
        self.assertTrue(df["field-size"].isna().all())

    def test_snippet_fields_are_blank(self):
        df = perf.analyze(
            target={"asm": "mov rax, [rdi + 8]"},
            event=["assembly-intel", "field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        self.assertTrue(df["field-name"].isna().all())

    def test_wildcard_adds_the_field_columns(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:global_value",
            event=["field-*"],
            config={"mode": "disassemble"},
        )
        self.assertEqual(
            df.columns.tolist(), ["field-name", "field-offset", "field-size"]
        )
        self.assertIn("record.value", _field_rows_by_name(df))

    def test_star_does_not_add_the_field_columns(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:global_value",
            event=["*"],
            config={"mode": "disassemble"},
        )
        self.assertNotIn("field-name", df.columns)

    def test_fields_can_be_filtered(self):
        exe = _debug_exe(self, _FIELDS_SOURCE, opt="-O2")
        df = perf.analyze(
            target=f"{exe}:global_value",
            event=["assembly-intel", "field-name", "field-offset", "field-size"],
            config={"mode": "disassemble"},
        )
        df = perf.data.apply_filter(df, '`field-name` == "record.value"')
        self.assertEqual(len(df), 1)
        self.assertEqual(_field_rows_by_name(df), {"record.value": (8, 8)})

    def test_near_miss_is_not_silently_added(self):
        with self.assertRaises(ValueError) as ctx:
            perf.analyze(
                target={"asm": "mov eax, 42"},
                event=["field-names"],
                config={"mode": "disassemble"},
            )
        self.assertIn("field-names", str(ctx.exception))


class TestDebugTable(unittest.TestCase):
    def test_debug_attr_holds_one_entry_per_row(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc",
            event=["source-debug"],
        )
        debug = df.attrs.get("debug")
        self.assertIsNotNone(debug)
        self.assertEqual(len(debug), len(df))
        self.assertTrue(any(entry is not None for entry in debug))
        for entry in debug:
            if entry is None:
                continue
            src, num, code = entry
            self.assertTrue(src.endswith("prog.c"))
            self.assertGreater(num, 0)
            self.assertIsInstance(code, str)

    def test_without_debug_there_is_no_debug_attr(self):
        exe = _debug_exe(self)
        df = perf.analyze(target=f"{exe}:myfunc", event=["index", "assembly-intel"])
        self.assertNotIn("debug", df.attrs)

    def test_source_is_shown_as_a_column_when_selected_alone(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc",
            event=["source-debug"],
        )
        self.assertEqual(df.columns.tolist(), ["source-debug"])
        text = cli.format_analyze_table(df)
        parsed = cli.table_to_df(text)
        self.assertEqual(parsed.columns.tolist(), ["source-debug"])
        debug = df.attrs["debug"]
        for entry in debug:
            if entry is not None:
                self.assertNotIn(f"{entry[0]}:{entry[1]}", text)
        values = _nonempty(df, "source-debug")
        self.assertTrue(values)
        for value in values:
            self.assertIn(value, text)
        self.assertTrue(any("sum" in value for value in values))

    def test_source_is_a_column_when_combined_with_assembly(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc",
            event=["index", "assembly-intel", "source-debug"],
        )
        self.assertEqual(
            df.columns.tolist(), ["index", "assembly-intel", "source-debug"]
        )
        text = cli.format_analyze_table(df)
        self.assertEqual(
            cli.table_to_df(text).columns.tolist(),
            ["index", "assembly-intel", "source-debug"],
        )
        self.assertIn("long sum = 0;", text)

    def test_source_keeps_indentation_in_combined_table(self):
        df = pd.DataFrame(
            {
                "index": [0, 1],
                "assembly-intel": ["mov", "ret"],
                "source": ["int f() {", "    return 0;"],
            }
        )
        text = cli.format_analyze_table(df)
        self.assertIn("    return 0;", text)
        parsed = cli.table_to_df(text)
        self.assertEqual(parsed["source"].tolist(), ["int f() {", "    return 0;"])

    def test_source_is_not_inlined_without_its_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "a.c"
            source.write_text("\n".join(f"line{i}" for i in range(1, 11)))
            df = pd.DataFrame({"index": [0], "assembly-intel": ["mov eax, 1"]})
            df.attrs["debug"] = [(str(source), 5, "line5")]
            df.attrs["decompile"] = "int f() { return 0; }"
            text = cli.format_analyze_table(df)
        self.assertIn("mov eax, 1", text)
        self.assertNotIn("line5", text)
        self.assertNotIn("int f()", text)
        self.assertNotIn("return 0;", text)

    def test_source_column_uses_its_values(self):
        df = pd.DataFrame(
            {
                "index": [0, 1, 2],
                "address": [0x1000, 0x1005, 0x1008],
                "assembly-intel": ["mov eax, 1", "add eax, 2", "ret"],
                "source": ["int x;", None, "return;"],
            }
        )
        df.attrs["debug"] = [
            ("a.c", 10, "ignored"),
            ("a.c", 10, "ignored"),
            ("a.c", 11, "ignored"),
        ]
        text = cli.format_analyze_table(df)
        self.assertNotIn("a.c:10", text)
        self.assertNotIn("a.c:11", text)
        self.assertNotIn("ignored", text)
        parsed = cli.table_to_df(text)
        self.assertEqual(parsed["source"].tolist()[0], "int x;")
        self.assertTrue(pd.isna(parsed["source"].tolist()[1]))
        self.assertEqual(parsed["source"].tolist()[2], "return;")

    def test_source_only_output_follows_column_order(self):
        df = pd.DataFrame({"source": ["line5", "line3", "line1"]})
        text = cli.format_analyze_table(df)
        parsed = cli.table_to_df(text)
        self.assertEqual(parsed.columns.tolist(), ["source"])
        self.assertEqual(parsed["source"].tolist(), ["line5", "line3", "line1"])

    def test_source_only_output_does_not_inline_debug_or_decompile(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "a.c"
            source.write_text("\n".join(f"line{i}" for i in range(1, 7)))
            df = pd.DataFrame({"source": [None, None, None]})
            df.attrs["debug"] = [
                (str(source), 5, "line5"),
                (str(source), 3, "line3"),
                (str(source), 1, "line1"),
            ]
            df.attrs["decompile"] = "a\nb\nc"
            text = cli.format_analyze_table(df)
        self.assertEqual(text, "")

    def test_unmapped_source_lines_are_not_filled_in(self):
        df = pd.DataFrame(
            {
                "index": [0, 1],
                "address": [0x1000, 0x1005],
                "assembly-intel": ["mov eax, 1", "ret"],
            }
        )
        df.attrs["debug"] = [("a.c", 10, "int x;"), ("a.c", 13, "return;")]
        text = cli.format_analyze_table(df)
        self.assertNotIn("int x;", text)
        self.assertNotIn("return;", text)


class TestSourceEvents(unittest.TestCase):
    def test_cli_accepts_source(self):
        parser = cli._build_parser()
        args = parser.parse_args(["a.out:main", "-e", "source"])
        self.assertEqual(args.event, ["source"])
        args = cli.parse_target_args(parser, ["a.out:main", "-e", "source"])
        self.assertEqual(args.event, ["source"])

    def test_unknown_source_events_are_rejected(self):
        for name in ("source-decompile", "source-decompile-python"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "unknown source event"):
                    perf.analyze(
                        target={"asm": "mov eax, 42"},
                        event=[name],
                    )

    def test_multiple_source_events_are_allowed(self):
        df = perf.analyze(
            target={"asm": "mov eax, 42"},
            event=[
                "source",
                "source-debug",
                "source-decompile-rust",
                "source-decompile-go",
            ],
        )
        self.assertEqual(
            df.columns.tolist(),
            [
                "source",
                "source-debug",
                "source-decompile-rust",
                "source-decompile-go",
            ],
        )

    def test_multiple_source_events_each_populate_their_column(self):
        exe = _debug_exe(self)
        events = [
            "index",
            "assembly-intel",
            "source",
            "source-debug",
            "source-decompile-go",
            "source-decompile-rust",
        ]
        df = perf.analyze(target=f"{exe}:myfunc", event=events)
        self.assertEqual(df.columns.tolist(), events)
        for event in events[2:]:
            self.assertTrue(_nonempty(df, event), event)
        rendered = cli.format_analyze_table(df)
        parsed = cli.table_to_df(rendered)
        self.assertEqual(parsed.columns.tolist(), events)
        for event in events[2:]:
            self.assertTrue(_nonempty(parsed, event), event)

    def test_source_events_select_debug_or_decompile(self):
        exe = _debug_exe(self)
        debug = perf.analyze(
            target=f"{exe}:myfunc",
            event=["source-debug"],
        )
        self.assertEqual(debug.columns.tolist(), ["source-debug"])
        self.assertIn("long sum = 0;", "\n".join(_nonempty(debug, "source-debug")))
        self.assertNotIn("decompile", debug.attrs)

        decompiled = perf.analyze(
            target=f"{exe}:myfunc",
            event=["source-decompile-c"],
        )
        self.assertEqual(decompiled.columns.tolist(), ["source-decompile-c"])
        self.assertTrue(_nonempty(decompiled, "source-decompile-c"))
        self.assertIn("decompile", decompiled.attrs)

    def test_source_defaults_to_auto(self):
        exe = _debug_exe(self)
        df = perf.analyze(target=f"{exe}:myfunc", event=["source"])
        self.assertEqual(df.columns.tolist(), ["source"])
        self.assertIn("long sum = 0;", "\n".join(_nonempty(df, "source")))

    def test_source_events_map_to_backends(self):
        from perf.mca import _source_event_backend

        for event, expected in (
            ("source", ("auto", None)),
            ("source-debug", ("debug", "c")),
            ("source-decompile-c", ("decompile", "c")),
            ("source-decompile-go", ("decompile", "go")),
            ("source-decompile-rust", ("decompile", "rust")),
        ):
            with self.subTest(event=event):
                self.assertEqual(_source_event_backend(event), expected)

    def test_auto_source_language_detection(self):
        from perf.mca import _auto_source_language

        self.assertEqual(
            _auto_source_language(
                SimpleNamespace(is_go_binary=True, is_rust_binary=False)
            ),
            "go",
        )
        self.assertEqual(
            _auto_source_language(
                SimpleNamespace(is_go_binary=False, is_rust_binary=True)
            ),
            "rust",
        )
        self.assertEqual(_auto_source_language(SimpleNamespace()), "c")

    def test_cli_accepts_source_events(self):
        parser = cli._build_parser()
        for name in (
            "source",
            "source-debug",
            "source-decompile-c",
            "source-decompile-go",
            "source-decompile-rust",
        ):
            with self.subTest(name=name):
                args = cli.parse_target_args(parser, ["a.out:main", "-e", name])
                self.assertEqual(args.event, [name])

    def test_source_auto_falls_back_to_decompile_without_debug_info(self):
        if shutil.which("gcc") is None:
            self.skipTest("gcc unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "plain.c"
            exe = Path(tmp) / "plain"
            source.write_text(
                "int myfunc(int x) { return x + 1; }\n"
                "int main(void) { return myfunc(1); }\n"
            )
            result = subprocess.run(
                ["gcc", "-O0", "-fno-inline", str(source), "-o", str(exe)],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode != 0:
                self.skipTest("gcc build failed")
            df = perf.analyze(
                target=f"{exe}:myfunc",
                event=["source"],
            )
        self.assertTrue(_nonempty(df, "source"))
        self.assertIn("decompile", df.attrs)

    def test_default_cli_uses_default_columns(self):
        exe = _debug_exe(self)
        parser = cli._build_parser()
        args = cli.parse_target_args(parser, [f"{exe}:myfunc"])
        self.assertIsNone(args.event)
        text = _run(args)
        self.assertIn("source", text.splitlines()[0].split())
        self.assertIn("assembly-intel", text.splitlines()[0].split())

    def test_source_is_a_column_when_selected_alone(self):
        exe = _debug_exe(self)
        df = perf.analyze(target=f"{exe}:myfunc", event=["source"])
        self.assertEqual(df.columns.tolist(), ["source"])

    def test_source_is_a_column_in_a_comma_group(self):
        exe = _debug_exe(self)
        df = perf.analyze(target=f"{exe}:myfunc", event=["index,assembly-intel,source"])
        self.assertEqual(df.columns.tolist(), ["index", "assembly-intel", "source"])
        text = cli.format_analyze_table(df)
        self.assertEqual(
            cli.table_to_df(text).columns.tolist(),
            ["index", "assembly-intel", "source"],
        )
        values = _nonempty(df, "source")
        self.assertTrue(values)
        self.assertIn(values[0], text)

    def test_repeated_events_are_combined(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc", event=["index,assembly-intel", "source"]
        )
        self.assertEqual(df.columns.tolist(), ["index", "assembly-intel", "source"])

    def test_source_debug_values_are_source_lines(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc",
            event=["source-debug"],
        )
        values = _nonempty(df, "source-debug")
        self.assertTrue(values)
        self.assertTrue(any("sum" in value for value in values))

    def test_python_event_string_matches_a_cli_comma_group(self):
        exe = _debug_exe(self)
        df = perf.analyze(target=f"{exe}:myfunc", event="index,assembly-intel,source")
        self.assertEqual(df.columns.tolist(), ["index", "assembly-intel", "source"])
        rendered = cli.format_analyze_table(df)
        self.assertEqual(
            cli.table_to_df(rendered).columns.tolist(),
            ["index", "assembly-intel", "source"],
        )
        self.assertIn("long sum = 0;", rendered)

    def test_source_events_work_from_perfconfig(self):
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "analyze.perfconfig"
        path.write_text("[analyze]\nevent = source\n")
        parser = cli._build_parser()
        argv = cli.apply_perfconfig(parser, ["a.out:main"], config_path=str(path))
        args = cli.parse_target_args(parser, argv)
        self.assertEqual(args.event, ["source"])

    def test_list_without_event_lists_targets(self):
        from contextlib import redirect_stdout

        exe = _debug_exe(self)
        parser = cli._build_parser()
        args = cli.parse_target_args(parser, [exe, "--list"])
        self.assertIsNone(args.event)
        output = io.StringIO()
        with redirect_stdout(output):
            cli.main(args, [])
        text = output.getvalue()
        self.assertEqual(
            cli.table_to_df(text).columns.tolist(),
            ["kind", "begin", "end", "size", "name"],
        )
        self.assertIn("myfunc", text)


class TestDecompile(unittest.TestCase):
    def test_snippet_ignores_source_decompile(self):
        df = perf.analyze(
            target={"asm": "mov eax, 42"},
            event=["source-decompile-c"],
        )
        self.assertNotIn("decompile", df.attrs)
        self.assertNotIn("debug", df.attrs)

    def test_decompile_adds_text_and_source_rows(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc",
            event=["source-decompile-c"],
        )
        text = df.attrs["decompile"]
        self.assertEqual(text, df.attrs["decompiled"])
        self.assertIn("myfunc", text)
        self.assertIn("return", text)
        self.assertEqual(df.columns.tolist(), ["source-decompile-c"])
        self.assertEqual(len(df.attrs["debug"]), len(df))
        self.assertEqual(df.attrs["debug"], df.attrs["decompile_debug"])
        self.assertTrue(any(entry is not None for entry in df.attrs["debug"]))
        values = _nonempty(df, "source-decompile-c")
        self.assertTrue(values)
        rendered = cli.format_analyze_table(df)
        self.assertIn("source-decompile-c", rendered)
        self.assertIn(values[0], rendered)

    def test_decompile_is_a_column_in_a_comma_group(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc",
            event=["index,assembly-intel,source-decompile-c"],
        )
        self.assertEqual(
            df.columns.tolist(), ["index", "assembly-intel", "source-decompile-c"]
        )
        rendered = cli.format_analyze_table(df)
        self.assertEqual(
            cli.table_to_df(rendered).columns.tolist(),
            ["index", "assembly-intel", "source-decompile-c"],
        )
        self.assertIn("return", rendered)

    def test_decompile_attr_is_not_rendered_without_a_column(self):
        df = pd.DataFrame({"index": [0], "assembly-intel": ["ret"]})
        df.attrs["decompile"] = "int f() {\n  return 0;\n}"
        rendered = cli.format_analyze_table(df)
        self.assertNotIn("int f() {", rendered)
        self.assertNotIn("return 0;", rendered)

    def test_decompile_c_suffix_reports_the_language(self):
        exe = _debug_exe(self)
        df = perf.analyze(
            target=f"{exe}:myfunc",
            event=["source-decompile-c"],
        )
        self.assertEqual(df.attrs["decompile_language"], "c")
        self.assertTrue(_nonempty(df, "source-decompile-c"))

    def test_decompile_go_and_rust_suffixes_are_accepted(self):
        exe = _debug_exe(self)
        for event, language in (
            ("source-decompile-go", "go"),
            ("source-decompile-rust", "rust"),
        ):
            with self.subTest(event=event):
                df = perf.analyze(
                    target=f"{exe}:myfunc",
                    event=[event],
                )
                self.assertEqual(df.attrs["decompile_language"], language)
                self.assertTrue(_nonempty(df, event))

    def test_decompile_language_suffixes_pass_the_angr_flavor(self):
        seen = []
        presets = []

        class _Codegen:
            text = "int f() {\n  return 0;\n}"
            map_addr_to_pos = {}

        class _Analyses:
            def CFGFast(self, **kwargs):  # pylint: disable=invalid-name
                return object()

            def Decompiler(  # pylint: disable=invalid-name
                self, func, cfg=None, flavor=None, preset=None
            ):
                seen.append(flavor)
                presets.append(preset)
                return SimpleNamespace(codegen=_Codegen())

        project = SimpleNamespace(analyses=_Analyses())
        with patch.object(mca_mod, "_decompile_function", return_value=object()):
            info = mca_mod._decompile_info(project, "f", 0x1000, [])
            self.assertEqual(seen, ["pseudocode"])
            self.assertEqual(presets, ["basic"])
            self.assertEqual(info["language"], "c")

            for language, flavor in (("go", "go"), ("rust", "rust")):
                with self.subTest(language=language):
                    info = mca_mod._decompile_info(
                        project, "f", 0x1000, [], language=language
                    )
                    self.assertEqual(seen[-1], flavor)
                    self.assertEqual(presets[-1], "basic")
                    self.assertEqual(info["language"], language)
                    self.assertEqual(info["flavor"], flavor)

    def test_fast_region_identifiers_skip_the_nested_loop_heuristic(self):
        import networkx as nx

        graph, scc, head = object(), {1, 2, 3}, 1
        self.assertEqual(
            mca_mod._FastRegionIdentifier._nested_loop_count(graph, scc, head), 0
        )
        cycle = nx.DiGraph([(1, 2), (2, 1)])
        mca_mod._fast_can_head_loop.cache_clear()
        self.assertTrue(mca_mod._FastRegionIdentifier._can_head_loop(cycle, {1, 2}, 1))
        self.assertTrue(mca_mod._FastRegionIdentifier._can_head_loop(cycle, {1, 2}, 1))
        self.assertEqual(mca_mod._fast_can_head_loop.cache_info().currsize, 1)

        package = mca_mod._angr_decompiler_pkg
        module = mca_mod._angr_decompiler
        original = package.RegionIdentifier
        try:
            with mca_mod._fast_region_identification():
                self.assertIs(package.RegionIdentifier, mca_mod._FastRegionIdentifier)
                self.assertIs(module.RegionIdentifier, mca_mod._FastRegionIdentifier)
                raise RuntimeError("stop")
        except RuntimeError:
            pass
        finally:
            restored = package.RegionIdentifier
        self.assertIs(restored, original)
        self.assertIs(module.RegionIdentifier, original)


class TestDecompileFunctionLookup(unittest.TestCase):
    def _cfg(self, funcs):
        return SimpleNamespace(kb=SimpleNamespace(functions=funcs))

    def test_missing_function_manager_returns_none(self):
        self.assertIsNone(mca_mod._decompile_function(SimpleNamespace(), "f", 0x10))
        self.assertIsNone(
            mca_mod._decompile_function(
                SimpleNamespace(kb=SimpleNamespace(functions=None)), "f", 0x10
            )
        )

    def test_lookup_by_address(self):
        func = object()
        funcs = SimpleNamespace(get_by_addr=lambda _addr: func)
        self.assertIs(mca_mod._decompile_function(self._cfg(funcs), "f", 0x10), func)

    def test_lookup_by_label_when_address_lookup_fails(self):
        func = object()

        def get_by_addr(_addr):
            raise KeyError("addr")

        def get(name):
            return func if name == "f" else None

        funcs = SimpleNamespace(get_by_addr=get_by_addr, get=get)
        self.assertIs(
            mca_mod._decompile_function(self._cfg(funcs), "f(int)", 0x10), func
        )

    def test_lookup_by_label_failure_is_tolerated(self):
        func = object()

        def get_by_addr(_addr):
            return None

        def get(name):
            if name == "f(int)":
                raise KeyError("label")
            return func

        funcs = SimpleNamespace(get_by_addr=get_by_addr, get=get)
        self.assertIs(
            mca_mod._decompile_function(self._cfg(funcs), "f(int)", 0x10), func
        )

    def test_lookup_by_floor_function_fallback(self):
        func = object()
        funcs = SimpleNamespace(
            get_by_addr=lambda _addr: None,
            get=lambda _name: None,
            floor_func=lambda _addr: func,
        )
        self.assertIs(mca_mod._decompile_function(self._cfg(funcs), None, 0x10), func)

    def test_lookup_by_floor_function_failure_returns_none(self):
        def floor_func(_addr):
            raise KeyError("floor")

        funcs = SimpleNamespace(
            get_by_addr=lambda _addr: None,
            get=lambda _name: None,
            floor_func=floor_func,
        )
        self.assertIsNone(mca_mod._decompile_function(self._cfg(funcs), "", 0x10))

    def test_decompile_info_rejects_missing_function_and_empty_code(self):
        project = SimpleNamespace(
            analyses=SimpleNamespace(CFGFast=lambda **_kw: object())
        )
        with patch.object(mca_mod, "_decompile_function", return_value=None):
            with self.assertRaises(ValueError):
                mca_mod._decompile_info(project, "f", 0x10, [])
        codegen = SimpleNamespace(text="", map_addr_to_pos={})
        dec = SimpleNamespace(codegen=codegen)
        with (
            patch.object(mca_mod, "_decompile_function", return_value=object()),
            patch.object(project.analyses, "Decompiler", return_value=dec, create=True),
        ):
            with self.assertRaises(ValueError):
                mca_mod._decompile_info(project, "f", 0x10, [])

    def test_decompile_info_unmangles_cpp_names_before_decompiling(self):
        codegen = SimpleNamespace(text="int f() { return 0; }", map_addr_to_pos={})
        dec = SimpleNamespace(codegen=codegen)
        func = SimpleNamespace(
            name="_Z1fi",
            short_name="f",
            is_rust_function=lambda: False,
        )
        seen = []

        def decompile(target, **_kw):
            seen.append(target.name)
            return dec

        project = SimpleNamespace(
            analyses=SimpleNamespace(
                CFGFast=lambda **_kw: object(),
                Decompiler=decompile,
            )
        )
        with patch.object(mca_mod, "_decompile_function", return_value=func):
            mca_mod._decompile_info(project, "f", 0x10, [])
        self.assertEqual(seen, ["f"])
        self.assertEqual(func.name, "_Z1fi")

    def test_decompile_info_tolerates_bad_address_maps(self):
        class BadMap:
            def items(self):
                raise TypeError("items")

            def get_nearest_pos(self, _addr):
                raise TypeError("nearest")

        codegen = SimpleNamespace(
            text="int f() { return 0; }", map_addr_to_pos=BadMap()
        )
        dec = SimpleNamespace(codegen=codegen)
        project = SimpleNamespace(
            analyses=SimpleNamespace(
                CFGFast=lambda **_kw: object(),
                Decompiler=lambda *_a, **_kw: dec,
            )
        )
        with patch.object(mca_mod, "_decompile_function", return_value=object()):
            info = mca_mod._decompile_info(
                project,
                "f",
                0x10,
                [SimpleNamespace(address=0x10), SimpleNamespace(address="bad")],
            )
        self.assertEqual(info["by_addr"], {})

    def test_decompile_info_skips_malformed_positions(self):
        class Table:
            def items(self):
                return [("bad",), ("neg", -1), ("badaddr", 0), (0x20, 0)]

        codegen = SimpleNamespace(text="int f() { return 0; }", map_addr_to_pos=Table())
        dec = SimpleNamespace(codegen=codegen)
        project = SimpleNamespace(
            analyses=SimpleNamespace(
                CFGFast=lambda **_kw: object(),
                Decompiler=lambda *_a, **_kw: dec,
            )
        )
        with patch.object(mca_mod, "_decompile_function", return_value=object()):
            info = mca_mod._decompile_info(
                project, "f", 0x10, [SimpleNamespace(address=0x20)]
            )
        self.assertEqual(info["by_addr"][0x20][1], 1)

    def test_decompile_rows_tolerates_bad_addresses(self):
        rows = mca_mod._decompile_rows(
            [0x10, "bad"], {"by_addr": {0x10: ("a", 1, "x")}}
        )
        self.assertEqual(rows, [("a", 1, "x"), None])

    def test_source_values_fall_back_when_the_line_is_not_numeric(self):
        self.assertEqual(mca_mod._source_values([("a.c", object(), "")], 1), ["a.c"])


class TestExploredDataDict(unittest.TestCase):
    def test_models_are_merged_and_harness_registers_are_skipped(self):
        models = [
            {
                "regs": {"rdi": 1, "rsp": 0x999},
                "reads": [(0x1000, 4, 7)],
                "writes": [],
            },
            {
                "regs": {"rdi": 2},
                "reads": [],
                "writes": [(0x1000, 4, 8), (0x2000, 8, 0)],
            },
            {"regs": {"rdi": "bad"}, "reads": [(object(), 1, 1)], "writes": []},
        ]
        out = mca_mod.explored_data_dict(models=models)
        self.assertEqual(out["regs"], {"rdi": [1, 2]})
        self.assertEqual(out["mem"]["0x1000"], [7, 8])
        self.assertEqual(out["mem"]["0x2000"], 0)


class TestDebugUnits(unittest.TestCase):
    def test_missing_loader_returns_empty(self):
        self.assertEqual(dbg_mod.debug_units(SimpleNamespace()), [])

    def test_units_are_normalized_and_filtered(self):
        class BadPath:
            @property
            def file_path(self):
                raise RuntimeError("path")

        class BadRange:
            def __init__(self):
                self.file_path = "/tmp/range.c"
                self.name = None
                self.min_addr = 4
                self.max_addr = 4

            @property
            def ranges(self):
                raise RuntimeError("ranges")

        class BadCompDir:
            def __init__(self):
                self.file_path = "rel.c"
                self.name = None
                self.min_addr = 0x30
                self.max_addr = 0x40

            @property
            def comp_dir(self):
                raise RuntimeError("comp_dir")

        units = [
            SimpleNamespace(
                file_path="/tmp/a.c",
                name=None,
                min_addr=0x10,
                max_addr=0x20,
                ranges=(),
            ),
            SimpleNamespace(
                file_path=None,
                name="rel.c",
                min_addr=0,
                max_addr=0,
                comp_dir="/tmp",
                ranges=[(0x100, 0x110)],
            ),
            SimpleNamespace(file_path=None, name=None, min_addr=0, max_addr=0),
            BadPath(),
            BadRange(),
            BadCompDir(),
            SimpleNamespace(
                file_path="/tmp/bad.c",
                name=None,
                min_addr="bad",
                max_addr="bad",
                ranges=(),
            ),
        ]
        obj = SimpleNamespace(compilation_units=units, mapped_base=0x1000)
        project = SimpleNamespace(loader=SimpleNamespace(main_object=obj))
        out = dbg_mod.debug_units(project)
        self.assertIn((0x10, 0x20, "/tmp/a.c"), out)
        self.assertIn((0x1100, 0x1110, "/tmp/rel.c"), out)
        self.assertIn((0x30, 0x40, "rel.c"), out)
        self.assertNotIn("/tmp/range.c", [path for _lo, _hi, path in out])

    def test_invalid_mapped_base_falls_back_to_zero(self):
        unit = SimpleNamespace(
            file_path="/tmp/a.c",
            name=None,
            min_addr=0,
            max_addr=0,
            ranges=[(0x100, 0x110)],
        )
        obj = SimpleNamespace(compilation_units=[unit], mapped_base="bad")
        project = SimpleNamespace(loader=SimpleNamespace(main_object=obj))
        self.assertEqual(dbg_mod.debug_units(project), [(0x100, 0x110, "/tmp/a.c")])


class TestCodeHelpers(unittest.TestCase):
    def test_bracket_to_dot(self):
        from perf.mca import _bracket_to_dot

        self.assertEqual(_bracket_to_dot("data[0x1000]"), "data.0x1000")
        self.assertEqual(_bracket_to_dot("cycles"), "cycles")

    def test_expand_bracket(self):

        from perf.mca import _expand

        df = pd.DataFrame({"data.0x1000": [1], "cycles": [2]})
        self.assertEqual(
            _expand(df, ["data[0x1000]", "cycles"]), ["data.0x1000", "cycles"]
        )

    def test_derive_strict(self):

        from perf.mca import _derive

        df = pd.DataFrame({"a": [1, 2]})
        self.assertIn("a", _derive(df, ["a/b"], strict=False).columns)
        with self.assertRaises(ValueError):
            _derive(pd.DataFrame({"a": [1, 2]}), ["a/b"], strict=True)


class TestAnalyzeJoins(unittest.TestCase):
    @staticmethod
    def _df():
        return pd.DataFrame(
            {
                "index": [0, 1],
                "address": [0x1000, 0x1010],
                "assembly-intel": ["mov eax, 42", "ret"],
                "file": ["prog@1", "prog@1"],
                "name": ["myfunc", "myfunc"],
            }
        )

    def test_per_ip_values_are_joined_and_summed(self):
        from perf.mca import _merge_args

        args = pd.DataFrame(
            {
                "address": [0x1010, 0x1010, 0xDEAD0000],
                "uops": [1.0, 2.0, 3.0],
                "assembly-intel": ["x", "y", "z"],
                "data.rdi": [4.0, 4.0, 4.0],
            }
        )
        out = _merge_args(self._df(), [args], "prog@1", "myfunc")
        self.assertIn("uops", out.columns)
        self.assertNotIn("assembly_x", out.columns)
        self.assertEqual(len(out), 2)
        self.assertTrue(pd.isna(out["uops"].iloc[0]))
        self.assertEqual(out["uops"].iloc[1], 3.0)

    def test_event_period_values_become_columns(self):
        from perf.mca import _merge_args

        args = pd.DataFrame(
            {
                "ip": [0x1000, 0x1000],
                "event": ["cycles", "instructions"],
                "period": [10.0, 20.0],
            }
        )
        out = _merge_args(self._df(), [args], "prog@1", "myfunc")
        self.assertEqual(out["cycles"].iloc[0], 10.0)
        self.assertEqual(out["instructions"].iloc[0], 20.0)
        self.assertNotIn("mode", out.columns)

    def test_args_without_an_address_are_not_joined(self):
        from perf.mca import _merge_args

        args = pd.DataFrame(
            {"cycles": [10.0, 12.0], "samples": [0, 1], "operations": [1, 1]}
        )
        out = _merge_args(self._df(), [args], "prog@1", "myfunc")
        self.assertNotIn("cycles", out.columns)
        self.assertEqual(len(out), 2)

    def test_multiple_frames_are_summed_per_instruction(self):
        from perf.mca import _merge_args

        first = pd.DataFrame({"ip": [0x1000], "uops": [1.0]})
        second = pd.DataFrame({"ip": [0x1000], "uops": [2.0]})
        out = _merge_args(self._df(), [first, second], "prog@1", "myfunc")
        self.assertEqual(out["uops"].iloc[0], 3.0)

    def test_analyze_joins_inputs_frames(self):
        plain = perf.analyze(target={"asm": "mov eax, 42; ret"})
        frame = pd.DataFrame({"ip": plain["address"], "cycles": [1.0, 2.0]})
        out = perf.analyze(
            target={"asm": "mov eax, 42; ret"},
            event=["address", "cycles"],
            inputs=[frame],
        )
        self.assertEqual(out["cycles"].tolist(), [1.0, 2.0])

    def test_column_expressions_over_joined_counters(self):
        from perf.mca import _select

        df = self._df()
        df["cycles"] = [2.0, 4.0]
        df["instructions"] = [8.0, 8.0]
        out = _select(df, ["instructions/cycles"])
        self.assertEqual(out.columns.tolist(), ["instructions/cycles"])
        self.assertEqual(out["instructions/cycles"].tolist(), [4.0, 2.0])

    def test_harness_registers_are_not_recorded_as_state(self):
        from perf.mca import _record_regs

        records = {}
        with patch("perf.mca.min_ints", return_value=[1, 2]):
            _record_regs(
                records,
                {"state": object(), "inputs": {"rdi": object(), "r11": object()}},
                [0x1000],
                {"r11"},
            )
        self.assertEqual(records, {0x1000: {"data.rdi": {1}}})

    def test_asm_analysis_numbers_and_addresses_every_instruction(self):
        df = perf.analyze(
            target={"asm": "mov eax, 42; add eax, 1; ret"},
            event=["index", "address", "assembly-intel"],
        )
        self.assertEqual(df["index"].tolist(), [0, 1, 2])
        self.assertEqual(df["address"].tolist(), sorted(df["address"].tolist()))
        self.assertEqual(
            df["assembly-intel"].tolist(), ["mov eax, 0x2a", "add eax, 1", "ret"]
        )

    def test_args_frames_rejects_non_dataframes(self):
        from perf.mca import _args_frames

        with self.assertRaisesRegex(ValueError, "must be a DataFrame"):
            _args_frames({})
        with self.assertRaisesRegex(ValueError, "must be a DataFrame"):
            _args_frames([pd.DataFrame({"a": [1]}), {"a": [1]}])

    def test_args_frames_skips_empty_frames(self):
        from perf.mca import _args_frames

        df = pd.DataFrame({"a": [1]})
        self.assertEqual(_args_frames([None, pd.DataFrame(), df]), [df])


class TestMcaParsingHelpers(unittest.TestCase):
    def test_split_columns(self):
        from perf.mca import _split_columns

        self.assertEqual(_split_columns(None), [])
        self.assertEqual(
            _split_columns("assembly-intel, encoding,assembly-intel"),
            ["assembly-intel", "encoding"],
        )
        self.assertEqual(_split_columns(["a,b", "", None, "b"]), ["a", "b"])
        self.assertEqual(_split_columns(["a", "b", "c"]), ["a", "b", "c"])

    def test_memory_image_parses_keys_and_first_values(self):
        from perf.mca import _memory_image

        image = _memory_image(
            {
                "mem": {
                    "0x1234:": 5,
                    "bad": 6,
                    "0x2000": [7, 8],
                    "0x3000": [None],
                }
            }
        )
        self.assertEqual(image, {0x1234: 5, 0x2000: 7, 0x3000: 0})
        self.assertEqual(_memory_image(None), {})

    def test_data_value_normalizes_sets(self):
        from perf.mca import _data_value

        self.assertEqual(_data_value({3, 1, 2}), [1, 2, 3])
        self.assertIsNone(_data_value(set()))
        self.assertEqual(_data_value([1, 2]), [1, 2])

    def test_file_label_without_content_hash(self):
        from perf.mca import _file_label

        with patch("perf.mca._content_hash8", return_value=""):
            self.assertEqual(_file_label("/tmp/prog"), "prog")
        with patch("perf.mca._content_hash8", return_value="deadbeef"):
            self.assertEqual(_file_label("/tmp/prog"), "prog@deadbeef")

    def test_record_memory_tracks_stores_and_loads(self):
        from perf.mca import _record_memory

        solution = {
            "state": object(),
            "data_addrs": {0x2000},
            "accesses": [
                (object(), 0x1000, "mem-stores", object()),
                (object(), 0x1000, "mem-loads", object()),
                (object(), 0x1001, "mem-loads", object()),
                (object(), 0x1002, "mem-stores", object()),
                (object(), 0x1003, "mem-loads", object()),
                (object(), 0x9999, "mem-loads", object()),
            ],
        }
        records = {}
        image = {}
        with patch(
            "perf.mca.eval_ints",
            return_value=[
                0x2000,
                9,
                0x2000,
                None,
                0x3000,
                4,
                0x2000,
                None,
                0x2000,
                1,
            ],
        ):
            _record_memory(records, solution, {0x1000, 0x1001, 0x1002, 0x1003}, image)
        self.assertEqual(image, {0x2000: 9})
        self.assertEqual(records[0x1000]["data.0x2000"], {9})
        self.assertEqual(records[0x1003]["data.0x2000"], {1})
        self.assertNotIn(0x1001, records)
        self.assertNotIn(0x1002, records)

    def test_record_registers_skip_missing_values(self):
        from perf.mca import _record_regs

        records = {}
        with patch("perf.mca.min_ints", return_value=[None, 7]):
            _record_regs(
                records,
                {
                    "state": object(),
                    "inputs": {"rdi": object(), "rsi": object()},
                },
                [0x1000],
                set(),
            )
        self.assertEqual(records, {0x1000: {"data.rsi": {7}}})
        _record_regs({}, {"inputs": {}}, [0x1000], set())

    def test_followed_ranges_skip_unreferenced_contained_functions(self):
        from perf.mca import _followed_ranges

        funcs = {
            "main": (0x1000, 0x1100),
            "inner": (0x1020, 0x1040),
            "outer": (0x0F00, 0x1080),
            "same": (0x1000, 0x1100),
        }
        with patch("perf.mca._tail_jump_targets", return_value=[]):
            self.assertEqual(
                _followed_ranges(None, "main", 0x1000, 0x1100, funcs),
                [("main", 0x1000, 0x1100)],
            )
        with patch("perf.mca._tail_jump_targets", return_value=[]):
            self.assertEqual(
                _followed_ranges(None, "x", 0x1000, 0x2000, None),
                [("x", 0x1000, 0x2000)],
            )

    def test_followed_ranges_ignores_unknown_and_duplicate_tail_targets(self):
        from perf.mca import _followed_ranges

        funcs = {
            "head": (0x1000, 0x1100),
            "tail": (0x2000, 0x2010),
            "end": (0x3000, 0x3010),
        }
        with patch(
            "perf.mca._tail_jump_targets",
            return_value=(0x9999, 0x2000, 0x2000, 0x3000, 0x3000),
        ):
            self.assertEqual(
                _followed_ranges(None, "head", 0x1000, 0x1100, funcs),
                [
                    ("head", 0x1000, 0x1100),
                    ("tail", 0x2000, 0x2010),
                    ("end", 0x3000, 0x3010),
                ],
            )

    def test_explore_target_is_canonical_binary_exploration(self):
        from perf.mca import _explore_target

        project = SimpleNamespace(loader=SimpleNamespace(main_object=object()))
        with patch("perf.mca.explore", return_value=["sol"]) as explored:
            result = _explore_target(
                project,
                0x1000,
                0x1100,
                setup_asm="setup",
                teardown_asm="teardown",
                funcs={"f": (0x1000, 0x1100)},
                data={"regs": {"rdi": [1, 2]}, "mem": {}},
                prototype="proto",
                stack_size=32,
                stack_align=8,
                stack_mode="zero",
                stack_seed=7,
                config={"backend": {"explore": {"steps": 1}}},
                debug=True,
                errors=True,
            )
        self.assertEqual(result, ["sol"])
        explored.assert_called_once()
        kwargs = explored.call_args.kwargs
        self.assertEqual(kwargs["setup_asm"], "setup")
        self.assertEqual(kwargs["teardown_asm"], "teardown")
        self.assertEqual(kwargs["data"], {"regs": {"rdi": 1}, "mem": {}})
        self.assertTrue(kwargs["errors"])
        self.assertEqual(kwargs["stack_size"], 32)
        self.assertEqual(kwargs["stack_align"], 8)
        self.assertEqual(kwargs["stack_mode"], "zero")
        self.assertEqual(kwargs["stack_seed"], 7)
        self.assertTrue(kwargs["debug"])

    def test_followed_ranges_include_tail_jump_targets(self):
        import angr

        from perf.mca import _followed_ranges, _range_instructions

        code = b"\xe9\x0b\x00\x00\x00" + b"\x90" * 11 + b"\xc3"
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        arch = get_arch()
        funcs = {"head": (0x1000, 0x1005), "tail": (0x1010, 0x1011)}
        ranges = _followed_ranges(project, "head", 0x1000, 0x1005, funcs)
        self.assertEqual(ranges, [("head", 0x1000, 0x1005), ("tail", 0x1010, 0x1011)])
        self.assertEqual(
            [insn.address for insn in _range_instructions(project, arch, ranges)],
            [0x1000, 0x1010],
        )

    def test_range_has_calls_detects_call_instructions(self):
        import angr

        from perf.arch import x86_64

        call = angr.load_shellcode(
            b"\xe8\x00\x00\x00\x00\xc3", arch="x86_64", load_address=0x1000
        )
        self.assertTrue(x86_64.range_has_calls(call, 0x1000, 0x1006))
        nop = angr.load_shellcode(b"\x90\xc3", arch="x86_64", load_address=0x1000)
        self.assertFalse(x86_64.range_has_calls(nop, 0x1000, 0x1002))
        self.assertFalse(x86_64.range_has_calls(object(), 0x1000, 0x1002))
        self.assertEqual(x86_64.range_call_targets(call, 0x1000, 0x1006), (0x1005,))

    def test_analyze_mode_defaults_and_validates(self):
        from perf.mca import _analyze_mode

        self.assertEqual(_analyze_mode(None), "auto")
        self.assertEqual(_analyze_mode({"mode": "trace"}), "trace")
        self.assertEqual(_analyze_mode({"mode": "disassemble"}), "disassemble")
        self.assertEqual(_analyze_mode({"mode": "explore"}), "explore")
        with self.assertRaises(ValueError):
            _analyze_mode({"mode": "nope"})

    def test_explicit_data_records_cover_every_instruction(self):

        from perf.mca import _explicit_data_records

        arch = get_arch()
        insns = [
            SimpleNamespace(address=0x1000),
            SimpleNamespace(address=0x1001),
        ]
        records = _explicit_data_records(
            arch, insns, {"regs": {"rdi": 15, "rsi": [1, 2]}}
        )
        self.assertEqual(records[0x1000]["data.rdi"], {15})
        self.assertEqual(records[0x1001]["data.rsi"], {1, 2})

    def test_traced_ranges_follow_direct_calls(self):
        import angr

        from perf.mca import _traced_ranges

        code = b"\xe8\x0b\x00\x00\x00" + b"\x90" * 11 + b"\xc3"
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        funcs = {"head": (0x1000, 0x1005), "tail": (0x1010, 0x1011)}
        ranges = _traced_ranges(project, "head", 0x1000, 0x1005, funcs)
        self.assertEqual(ranges, [("head", 0x1000, 0x1005), ("tail", 0x1010, 0x1011)])

    def test_traced_ranges_skip_unreferenced_contained_functions(self):
        import angr

        from perf.mca import _traced_ranges

        project = angr.load_shellcode(
            b"\x90" * 8 + b"\xc3", arch="x86_64", load_address=0x1000
        )
        funcs = {
            "main": (0x1000, 0x1008),
            "inner": (0x1002, 0x1004),
        }
        ranges = _traced_ranges(project, "main", 0x1000, 0x1008, funcs)
        self.assertEqual(ranges, [("main", 0x1000, 0x1008)])

    def test_traced_ranges_follow_nested_calls(self):
        import angr

        from perf.mca import _traced_ranges

        code = (
            b"\xe8\x0b\x00\x00\x00\xc3"
            + b"\x90" * 10
            + b"\xe8\x0b\x00\x00\x00\xc3"
            + b"\x90" * 10
            + b"\xc3"
        )
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        funcs = {
            "head": (0x1000, 0x1006),
            "middle": (0x1010, 0x1016),
            "leaf": (0x1020, 0x1021),
        }
        self.assertEqual(
            _traced_ranges(project, "head", 0x1000, 0x1006, funcs),
            [
                ("head", 0x1000, 0x1006),
                ("middle", 0x1010, 0x1016),
                ("leaf", 0x1020, 0x1021),
            ],
        )

    def test_traced_instructions_follow_calls_and_skip_padding(self):
        import angr

        from perf.mca import _traced_instructions

        code = b"\xe8\x0b\x00\x00\x00\xc3" + b"\x90" * 10 + b"\xc3\x90"
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        ranges = [("head", 0x1000, 0x1006), ("tail", 0x1010, 0x1012)]
        insns = _traced_instructions(project, get_arch(), ranges)
        self.assertEqual(
            [insn.address for insn in insns],
            [0x1000, 0x1005, 0x1010],
        )

    def test_traced_instructions_skip_after_unconditional_jump(self):
        import angr

        from perf.mca import _traced_instructions

        code = b"\xeb\x01\x90\xc3\x90"
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        insns = _traced_instructions(project, get_arch(), [("head", 0x1000, 0x1005)])
        self.assertEqual([insn.address for insn in insns], [0x1000, 0x1003])

    def test_asm_features_report_memory_branches_and_faults(self):
        from perf.arch import x86_64

        features = x86_64.asm_features(b"\x48\x8b\x07\x74\x02\xc3\x90\xf7\xf1", 0x1000)
        self.assertTrue(features["memory"])
        self.assertTrue(features["branches"])
        self.assertTrue(features["fault"])
        self.assertFalse(features["calls"])
        self.assertEqual(x86_64.asm_features(b"\x90\xc3", 0x1000)["call_targets"], [])

    def test_stack_spec_parsing(self):
        from perf.cfg import default_stack_size as _config_stack_size
        from perf.mca import _stack_align, _stack_size

        default_stack_size = _config_stack_size()

        self.assertEqual(_stack_size({"stack": {"size": "4096"}}), 4096)
        self.assertEqual(_stack_size({}), default_stack_size)
        self.assertIsNone(_stack_size({"stack": {"size": "auto"}}))
        self.assertIsNone(_stack_size({"stack": {"size": "bad"}}))
        self.assertEqual(_stack_align({"stack": {"align": "32"}}), 32)
        self.assertEqual(_stack_align({}), 16)
        self.assertEqual(_stack_align({"stack": {"align": "native"}}), 16)
        self.assertEqual(_stack_align({"stack": {"align": "bogus"}}), 16)
        self.assertEqual(_stack_align({"stack": {"align": "bad"}}), 16)


class TestMcaDebugHelpers(unittest.TestCase):
    def test_source_text_reads_and_caches(self):
        from perf.dbg import source_text

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.c"
            path.write_text("one\ntwo\n")
            cache = {}
            self.assertEqual(source_text(str(path), 2, cache), "two")
            self.assertIn(str(path), cache)
            self.assertEqual(source_text(str(path), "1", cache), "one")
            self.assertEqual(source_text(str(path), 0, cache), "")
            self.assertEqual(source_text(str(path), "bad", cache), "")
            self.assertEqual(source_text(str(path), 10, cache), "")
            self.assertEqual(source_text(str(Path(tmp) / "missing"), 1, {}), "")

    def test_debug_rows_tolerates_a_malformed_entry(self):
        from perf.dbg import debug_rows

        self.assertEqual(debug_rows([0x1000], {0x1000: 1}), [None])

    def test_debug_rows(self):
        from perf.dbg import debug_rows

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.c"
            path.write_text("one\ntwo\n")
            rows = debug_rows(
                [0x1000, "bad", 0x2000, 0x3000],
                {
                    0x1000: (str(path), 1),
                    0x3000: (str(path), 99),
                    0x4000: (str(path), "bad"),
                },
            )
        self.assertEqual(rows[0], (str(path), 1, "one"))
        self.assertIsNone(rows[1])
        self.assertIsNone(rows[2])
        self.assertEqual(rows[3], (str(path), 99, ""))

    def test_debug_entries_filters_bad_entries(self):
        from perf.dbg import debug_entries

        def project_with(table):
            return SimpleNamespace(
                loader=SimpleNamespace(main_object=SimpleNamespace(addr_to_line=table))
            )

        project = project_with(
            {
                0x1000: [("a.c", 3)],
                "bad": [("b.c", 4)],
                0x2000: [],
                0x3000: [("c.c", "bad")],
                0x4000: [("d.c", 5)],
            }
        )
        self.assertEqual(
            debug_entries(project),
            {0x1000: ("a.c", 3), 0x4000: ("d.c", 5)},
        )
        self.assertEqual(debug_entries(SimpleNamespace(loader=None)), {})
        broken = project_with(
            SimpleNamespace(items=lambda: (_ for _ in ()).throw(ValueError()))
        )
        self.assertEqual(debug_entries(broken), {})

    def test_debug_entries_skips_unorderable_entries(self):
        from perf.dbg import debug_entries

        project = SimpleNamespace(
            loader=SimpleNamespace(
                main_object=SimpleNamespace(addr_to_line={0x1000: [1, "a"]})
            )
        )
        self.assertEqual(debug_entries(project), {})

    def test_debug_entries_use_the_first_source_line_at_an_address(self):
        from perf.dbg import debug_entries

        project = SimpleNamespace(
            loader=SimpleNamespace(
                main_object=SimpleNamespace(
                    addr_to_line={0x1000: {("a.c", 7), ("a.c", 15)}}
                )
            )
        )
        self.assertEqual(debug_entries(project), {0x1000: ("a.c", 7)})

    def test_debug_entries_skip_a_repeated_return_line(self):
        from perf.dbg import debug_entries

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "a.c"
            source.write_text("if (x) {\n  return 1;\n} else {\n  return 2;\n}\n")
            project = SimpleNamespace(
                loader=SimpleNamespace(
                    main_object=SimpleNamespace(
                        addr_to_line={
                            0x1000: {(str(source), 1)},
                            0x1004: {(str(source), 2)},
                            0x1008: {(str(source), 4)},
                            0x100C: {(str(source), 1)},
                        }
                    )
                )
            )
            self.assertEqual(
                debug_entries(project),
                {
                    0x1000: (str(source), 1),
                    0x1004: (str(source), 2),
                    0x1008: (str(source), 1),
                    0x100C: (str(source), 1),
                },
            )

    def test_debug_entries_skip_a_closing_brace_when_possible(self):
        from perf.dbg import debug_entries

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "a.c"
            source.write_text("{\nreturn;\n}\n")
            project = SimpleNamespace(
                loader=SimpleNamespace(
                    main_object=SimpleNamespace(
                        addr_to_line={
                            0x1000: {(str(source), 2), (str(source), 3)},
                            0x1004: {(str(source), 3)},
                        }
                    )
                )
            )
            self.assertEqual(
                debug_entries(project),
                {0x1000: (str(source), 2), 0x1004: (str(source), 3)},
            )

    def test_debug_entries_uses_the_compilation_unit_path(self):
        from perf.dbg import debug_entries

        project = SimpleNamespace(
            loader=SimpleNamespace(
                main_object=SimpleNamespace(
                    addr_to_line={0x401000: {("wrong.c", 3)}},
                    compilation_units=[
                        SimpleNamespace(
                            file_path="/src/right.c",
                            comp_dir="/build",
                            min_addr=0x400000,
                            max_addr=0x402000,
                            ranges=[(0x1000, 0x2000)],
                        )
                    ],
                    mapped_base=0x400000,
                )
            )
        )
        self.assertEqual(debug_entries(project), {0x401000: ("/src/right.c", 3)})

    def test_debug_entries_maps_relative_compilation_unit_ranges(self):
        from perf.dbg import debug_entries

        project = SimpleNamespace(
            loader=SimpleNamespace(
                main_object=SimpleNamespace(
                    addr_to_line={0x401000: {("wrong.c", 3)}},
                    compilation_units=[
                        SimpleNamespace(
                            file_path="right.c",
                            comp_dir="/src",
                            min_addr=0,
                            max_addr=0,
                            ranges=[(0x1000, 0x2000)],
                        )
                    ],
                    mapped_base=0x400000,
                )
            )
        )
        self.assertEqual(debug_entries(project), {0x401000: ("/src/right.c", 3)})

    def test_source_values_fall_back_to_the_location(self):
        from perf.mca import _source_values

        self.assertEqual(
            _source_values([("a.c", 3, "int x;"), None], 3),
            ["int x;", None, None],
        )
        self.assertEqual(_source_values([("a.c", 3, "")], 1), ["a.c:3"])
        self.assertEqual(_source_values([("a.c",)], 1), [None])
        self.assertEqual(_source_values([("a.c", "bad", "int x;")], 1), ["int x;"])

    def test_source_values_do_not_repeat_a_source_line(self):
        from perf.mca import _source_values

        rows = [("a.c", 3, "int x;"), ("a.c", 3, "int x;"), ("a.c", 4, "ret;")]
        self.assertEqual(_source_values(rows, 3), ["int x;", None, "ret;"])


class TestMcaAddressMapping(unittest.TestCase):
    def test_target_lowmap_groups_by_page_offset(self):
        from perf.mca import _target_lowmap

        self.assertEqual(
            _target_lowmap([0x401010, 0x402010, "bad", None]),
            {0x10: [0x401010, 0x402010]},
        )
        self.assertEqual(_target_lowmap(None), {})

    def test_infer_biases_and_threshold(self):
        from perf.mca import _infer_biases

        targets = [0x401010, 0x402020]
        self.assertEqual(_infer_biases(["0x501010"], targets), [(0x100000, 1)])
        self.assertEqual(
            _infer_biases([0x501010, "bad", None], targets), [(0x100000, 1)]
        )
        self.assertEqual(_infer_biases([], targets), [])
        self.assertEqual(_infer_biases([0x501010], []), [])

    def test_translate_frame_ips_by_page_bias(self):
        from perf.mca import _translate_frame_ips

        frame = pd.DataFrame(
            {"ip": [0x501010, 0x501010, 0x999999], "cycles": [1, 2, 3]}
        )
        buf = io.StringIO()
        with patch("sys.stderr", buf):
            out = _translate_frame_ips(frame, [0x401010])
        self.assertEqual(out["ip"].tolist()[:2], [0x401010, 0x401010])
        self.assertTrue(pd.isna(out["ip"].iloc[2]))
        self.assertIn("cannot map 1 sample(s)", buf.getvalue())

    def test_translate_frame_ips_filters_by_dso(self):
        from perf.mca import _translate_frame_ips

        frame = pd.DataFrame(
            {
                "ip": [0x501010, 0x501020, 0x888888],
                "dso": ["prog", "prog", "lib"],
                "cycles": [1, 2, 3],
            }
        )
        buf = io.StringIO()
        with patch("sys.stderr", buf):
            out = _translate_frame_ips(frame, [0x401010, 0x402020])
        self.assertEqual(out["ip"].tolist()[:2], [0x401010, 0x402020])
        self.assertTrue(pd.isna(out["ip"].iloc[2]))
        self.assertIn("cannot map 1 sample(s)", buf.getvalue())

    def test_translate_frame_ips_skips_non_ip_frames(self):
        from perf.mca import _translate_frame_ips

        frame = pd.DataFrame({"cycles": [1]})
        self.assertIs(_translate_frame_ips(frame, [0x401010]), frame)
        frame = pd.DataFrame({"address": [0x1000]})
        self.assertIs(_translate_frame_ips(frame, [0x401010]), frame)
        frame = pd.DataFrame({"ip": [0x1000]})
        self.assertIs(_translate_frame_ips(frame, []), frame)

    def test_per_ip_table_rejects_unusable_frames(self):
        from perf.mca import _per_ip_table

        self.assertIsNone(_per_ip_table(None))
        self.assertIsNone(_per_ip_table(pd.DataFrame()))
        self.assertIsNone(_per_ip_table(pd.DataFrame({"cycles": [1]})))
        self.assertIsNone(_per_ip_table(pd.DataFrame({"ip": ["bad"], "cycles": [1]})))
        self.assertIsNone(_per_ip_table(pd.DataFrame({"ip": [0x1000], "name": ["x"]})))

    def test_per_ip_frame_handles_unreadable_frames(self):
        from perf.mca import _per_ip_frame

        class BrokenColumns:
            @property
            def columns(self):
                raise RuntimeError("bad")

        class BrokenMode:
            columns = {"mode"}

            def __getitem__(self, key):
                raise RuntimeError("bad")

        self.assertFalse(_per_ip_frame(BrokenColumns()))
        self.assertFalse(_per_ip_frame(BrokenMode()))
        self.assertTrue(
            _per_ip_frame(
                pd.DataFrame({"address": [0x1000], "event": ["cycles"], "period": [1]})
            )
        )

    def test_translate_frame_ips_ignores_bad_addresses(self):
        from perf.mca import _translate_frame_ips

        frame = pd.DataFrame({"ip": [0x1000]})
        self.assertIs(_translate_frame_ips(frame, ["bad"]), frame)

    def test_infer_biases_without_page_hits(self):
        from perf.mca import _infer_biases

        self.assertEqual(_infer_biases([0x1001], [0x2000]), [])

    def test_identity_matches_requires_a_name(self):
        from perf.mca import _identity_matches

        self.assertFalse(_identity_matches({"name": "x"}, ""))
        self.assertFalse(_identity_matches({}, "x"))

    def test_per_ip_table_translation_errors_are_ignored(self):
        from perf.mca import _per_ip_table

        frame = pd.DataFrame({"ip": [0x1000], "cycles": [1.0]})
        with patch("perf.mca._translate_frame_ips", side_effect=ValueError("bad")):
            out = _per_ip_table(frame, [0x1000])
        self.assertEqual(out["cycles"].tolist(), [1.0])

    def test_args_identity_and_identities(self):
        from perf.mca import _args_identity, _identities

        no_addresses = pd.DataFrame({"name": ["x"], "mode": ["latency"]})
        self.assertEqual(
            _identities(no_addresses, "prog@1", "fallback"),
            [{"file": "prog@1", "name": "x"}],
        )
        self.assertEqual(
            _identities(pd.DataFrame({"x": [1]}), "prog@1", "fallback"),
            [{"file": "prog@1", "name": "fallback"}],
        )
        keyed = pd.DataFrame({"name": ["x", None], "mode": ["latency", "latency"]})
        self.assertEqual(
            _identities(keyed, "prog@1", "fallback"),
            [
                {"file": "prog@1", "name": "x"},
                {"file": "prog@1", "name": "fallback"},
            ],
        )
        self.assertEqual(
            _args_identity([no_addresses], "prog@1", "fallback"),
            {"file": "prog@1", "name": "x"},
        )
        self.assertEqual(
            _args_identity([pd.DataFrame({"cycles": [1]})], "prog@1", "fallback"),
            {"file": "prog@1", "name": "fallback"},
        )
        self.assertEqual(
            _identities(pd.DataFrame({"address": [0x1000]}), "prog@1", "fallback"),
            [{"file": "prog@1", "name": "fallback"}],
        )

    def test_args_table_combines_frames(self):
        from perf.mca import _args_table

        self.assertIsNone(_args_table(None))
        first = pd.DataFrame({"ip": [0x1000], "uops": [1.0]})
        second = pd.DataFrame({"ip": [0x1000], "uops": [2.0]})
        table = _args_table([first, second])
        self.assertEqual(table.loc[0x1000, "uops"], 3.0)

    def test_merge_args_warns_about_duplicate_columns(self):
        from perf.mca import _merge_args

        df = pd.DataFrame(
            {
                "index": [0],
                "address": [0x1000],
                "assembly-intel": ["mov"],
                "uops": [99.0],
            }
        )
        args = pd.DataFrame({"ip": [0x1000], "uops": [1.0]})
        buf = io.StringIO()
        with patch("sys.stderr", buf):
            out = _merge_args(df, [args], "prog@1", "f")
        self.assertEqual(out["uops"].tolist(), [99.0])
        self.assertIn("measured column(s) uops", buf.getvalue())
        self.assertEqual(out["file"].tolist(), ["prog@1"])
        self.assertEqual(out["name"].tolist(), ["f"])


class TestMcaExecutionHelpers(unittest.TestCase):
    def test_state_rip_handles_solver_errors(self):
        from perf.mca import _state_rip

        state = SimpleNamespace(
            solver=SimpleNamespace(eval=lambda _r: 0x1000),
            regs=SimpleNamespace(rip=None),
        )
        self.assertEqual(_state_rip(state), 0x1000)
        broken = SimpleNamespace(
            solver=SimpleNamespace(eval=lambda _r: (_ for _ in ()).throw(ValueError())),
            regs=SimpleNamespace(rip=None),
        )
        self.assertIsNone(_state_rip(broken))

    def test_block_insn_addrs_filters_and_skips_bad_blocks(self):
        from perf.mca import _block_insn_addrs

        class Block:
            def __init__(self, addrs):
                self.capstone = SimpleNamespace(
                    insns=[SimpleNamespace(address=addr) for addr in addrs]
                )

        project = SimpleNamespace(
            factory=SimpleNamespace(
                block=lambda addr: Block([0x1000, 0x1001, 0x1002, "bad"])
            )
        )
        self.assertEqual(_block_insn_addrs(project, [0x1000], 0x1001, 0x1002), {0x1001})
        self.assertEqual(
            _block_insn_addrs(
                project,
                [0x1000],
                None,
                None,
                [("a", 0x1000, 0x1001), ("b", 0x1002, 0x1003)],
            ),
            {0x1000, 0x1002},
        )

        class Broken:
            @property
            def factory(self):
                raise RuntimeError("bad")

        self.assertEqual(_block_insn_addrs(Broken(), [0x1000], None, None), set())

    def test_block_addrs_include_the_head_for_a_mid_block_rip(self):
        from perf.mca import _block_addrs

        arch = get_arch()
        blob = arch.assemble("nop\nnop\nnop\nret", 0x1000)
        got = _block_addrs(arch, blob, 0x1000, 0x1001)
        self.assertEqual(got[0], 0x1000)
        self.assertIn(0x1001, got)

    def test_block_insn_addrs_include_the_head_for_a_mid_block_rip(self):
        import angr

        from perf.mca import _block_insn_addrs

        proj = angr.load_shellcode(
            b"\x90\x90\x90\xc3", arch="x86_64", load_address=0x1000
        )
        expected = {0x1000, 0x1001, 0x1002, 0x1003}
        for rip in (0x1001, 0x1002):
            with self.subTest(rip=rip):
                got = _block_insn_addrs(proj, [rip], 0x1000, 0x1004, probe={rip})
                self.assertEqual(got, expected)

    def test_block_insn_addrs_probe_at_block_entry(self):
        import angr

        from perf.mca import _block_insn_addrs

        proj = angr.load_shellcode(
            b"\x90\x90\x90\xc3", arch="x86_64", load_address=0x1000
        )
        expected = {0x1000, 0x1001, 0x1002, 0x1003}
        got = _block_insn_addrs(proj, [0x1000], 0x1000, 0x1004, probe={0x1000})
        self.assertEqual(got, expected)

    def test_block_insn_addrs_without_probe_includes_the_block_head(self):
        import angr

        from perf.mca import _block_insn_addrs

        proj = angr.load_shellcode(
            b"\x90\x90\x90\xc3", arch="x86_64", load_address=0x1000
        )
        expected = {0x1000, 0x1001, 0x1002, 0x1003}
        got = _block_insn_addrs(proj, [0x1001], 0x1000, 0x1004)
        self.assertEqual(got, expected)

    def test_block_addrs_stops_at_a_branch_target(self):
        from perf.mca import _block_addrs

        arch = get_arch()
        blob = arch.assemble(
            "test rsi, rsi\n"
            "jz 0x100000c\n"
            "mov rax, qword ptr [rsi]\n"
            "nop\n"
            "mov rbx, 5\n"
            "ret",
            0x1000000,
        )
        got = _block_addrs(arch, blob, 0x1000000, 0x100000C)
        self.assertEqual(got[0], 0x100000C)
        self.assertNotIn(0x1000005, got)

    def test_block_insn_addrs_probe_rejects_overlapping_decodes(self):
        import angr

        from perf.mca import _block_insn_addrs

        code = b"\xe8\x0b\x00\x00\x00" + b"\x90" * 11 + b"\x90\x90\xc3"
        proj = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        got = _block_insn_addrs(proj, [0x1010], 0x1000, 0x1013, probe={0x1010})
        self.assertIn(0x1010, got)
        self.assertNotIn(0x1001, got)
        self.assertNotIn(0x1003, got)

    def test_block_insn_addrs_probe_walks_past_63_bytes(self):
        import angr

        from perf.mca import _block_insn_addrs

        code = b"\x90" * 80 + b"\xc3"
        proj = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        rip = 0x1040
        got = _block_insn_addrs(proj, [rip], 0x1000, 0x1051, probe={rip})
        self.assertEqual(got, set(range(0x1000, 0x1051)))

    def test_executed_by_solution_adds_the_final_rip(self):
        from perf.mca import _executed_by_solution

        solution = {"state": object()}
        with (
            patch("perf.mca._executed_bbl_addrs", return_value=[0x1000]),
            patch("perf.mca._state_rip", return_value=0x2000),
            patch("perf.mca._block_insn_addrs", return_value={0x1000}) as blocks,
        ):
            out = _executed_by_solution(None, [solution], 0x1000, 0x3000)
        self.assertEqual(out, [{0x1000}])
        blocks.assert_called_once_with(
            None, [0x1000, 0x2000], 0x1000, 0x3000, probe={0x2000}
        )

    def test_executed_by_solution_without_a_rip(self):
        from perf.mca import _executed_by_solution

        with (
            patch("perf.mca._executed_bbl_addrs", return_value=[]),
            patch("perf.mca._state_rip", return_value=None),
            patch("perf.mca._block_insn_addrs", return_value=set()) as blocks,
        ):
            self.assertEqual(
                _executed_by_solution(None, [{"state": object()}], 0, None),
                [set()],
            )
        blocks.assert_called_once_with(None, [], 0, None, probe=set())

    def test_range_instructions_skips_unreadable_ranges(self):
        from perf.mca import _range_instructions

        project = SimpleNamespace(
            loader=SimpleNamespace(
                memory=SimpleNamespace(load=Mock(side_effect=RuntimeError("bad")))
            )
        )
        self.assertEqual(
            _range_instructions(project, get_arch(), [("x", 0x1000, 0x1010)]),
            [],
        )

    def test_range_instructions_deduplicates_addresses(self):
        import angr

        from perf.mca import _range_instructions

        project = angr.load_shellcode(b"\x90\xc3", arch="x86_64", load_address=0x1000)
        ranges = [("a", 0x1000, 0x1001), ("b", 0x1000, 0x1001)]
        self.assertEqual(
            [insn.address for insn in _range_instructions(project, get_arch(), ranges)],
            [0x1000],
        )

    def test_block_addrs_falls_back_when_full_disassembly_fails(self):
        from perf.mca import _block_addrs

        class Arch:
            def disassembler(self):
                return SimpleNamespace(disasm=self.disasm)

            def disasm(self, blob, base):
                if len(blob) > 1:
                    raise RuntimeError("bad")
                return [SimpleNamespace(address=base, mnemonic="nop")]

            def is_branch_mnemonic(self, mnemonic):
                return False

            def is_return_mnemonic(self, mnemonic):
                return False

        self.assertEqual(_block_addrs(Arch(), b"\x90\x90", 0x1000, 0x1001), [0x1001])

    def test_asm_instructions_reports_assembly_failures(self):
        from perf.mca import _asm_instructions

        arch = SimpleNamespace(
            normalize_asm=lambda code: code,
            _SETUP_BASE=0x1000,
            assemble=Mock(side_effect=RuntimeError("bad")),
        )
        with patch("perf.mca.get_arch", return_value=arch):
            with self.assertRaisesRegex(ValueError, "cannot assemble"):
                _asm_instructions("nop")
        arch.assemble = Mock(return_value=b"")
        with patch("perf.mca.get_arch", return_value=arch):
            with self.assertRaisesRegex(ValueError, "no instructions"):
                _asm_instructions("nop")

    def test_asm_instructions_supports_setup_and_teardown_lists(self):
        from perf.mca import _asm_instructions

        code, insns = _asm_instructions(
            "mov eax, 1",
            setup=["mov ebx, 2"],
            teardown=["nop"],
            records={},
            data=None,
        )
        self.assertEqual(code, "mov eax, 0x1;")
        self.assertEqual(insns[0].mnemonic, "mov")

    def test_explored_asm_addrs_warns_on_exploration_errors(self):
        from perf.mca import _explored_asm_addrs

        arch = get_arch()
        buf = io.StringIO()
        with (
            patch("perf.mca.explore_asm", side_effect=RuntimeError("boom")),
            patch("sys.stderr", buf),
        ):
            keep, records = _explored_asm_addrs(arch, "nop", b"\x90", 0x1000, None)
        self.assertEqual((keep, records), (set(), {}))
        self.assertIn("cannot explore", buf.getvalue())

    def test_explored_asm_addrs_warns_with_hint_on_incomplete(self):
        from perf.mca import _explored_asm_addrs

        def _fake(*_args, **kwargs):
            meta = kwargs.get("meta")
            if meta is not None:
                meta.update(
                    {
                        "complete": False,
                        "exhausted": ["steps"],
                        "budget": {"steps": 1},
                        "hint": (
                            "increase backend.explore.steps from 1 "
                            "(e.g. --config.backend.explore.steps=...); "
                            "or concretize inputs (--data.rdi=1)"
                        ),
                    }
                )
            return []

        arch = get_arch()
        buf = io.StringIO()
        with patch("perf.mca.explore_asm", side_effect=_fake), patch("sys.stderr", buf):
            keep, records = _explored_asm_addrs(arch, "nop", b"\x90", 0x1000, None)
        self.assertEqual((keep, records), (set(), {}))
        self.assertIn("cannot fully explore", buf.getvalue())
        self.assertIn("concretize", buf.getvalue())

    def test_explored_asm_addrs_collects_blocks(self):
        from perf.mca import _explored_asm_addrs

        arch = get_arch()
        solution = {"state": object()}
        with (
            patch("perf.mca.explore_asm", return_value=[solution]),
            patch("perf.mca._executed_bbl_addrs", return_value=[0x1000]),
            patch("perf.mca._state_rip", return_value=0x1001),
            patch("perf.mca._data_records", return_value={0x1000: {"data.x": {1}}}),
        ):
            keep, records = _explored_asm_addrs(arch, "nop", b"\x90\x90", 0x1000, None)
        self.assertEqual(keep, {0x1000, 0x1001})
        self.assertEqual(records, {0x1000: {"data.x": {1}}})

    def test_explored_asm_addrs_passes_stack_config(self):
        from perf.mca import _explored_asm_addrs

        arch = get_arch()
        config = {"stack": {"size": 32, "align": 8}}
        with patch("perf.mca.explore_asm", return_value=[]) as explore:
            _explored_asm_addrs(arch, "nop", b"\x90", 0x1000, None, config=config)
        kwargs = explore.call_args.kwargs
        self.assertEqual(kwargs["stack_size"], 32)
        self.assertEqual(kwargs["stack_align"], 8)

    def test_prepare_asm_explore_data_applies_heap_and_keeps_override(self):
        from perf.mca import _prepare_asm_explore_data

        arch = get_arch()
        config = {"heap": {"size": 4096}}
        data = _prepare_asm_explore_data(
            arch,
            "mov eax, [rdi]; ret",
            {"regs": {"rsi": 4}, "mem": {}},
            config,
        )
        self.assertIn("rdi", data["regs"])
        self.assertTrue(any(str(key).startswith("0x") for key in data["mem"]))
        explicit = _prepare_asm_explore_data(
            arch,
            "mov eax, [rdi]; ret",
            {"regs": {"rdi": 0x1234}, "mem": {}},
            config,
        )
        self.assertEqual(explicit["regs"]["rdi"], 0x1234)

    def test_debug_exploration_solutions_logs_only_when_debug(self):
        from perf.mca import _debug_exploration_solutions

        with (
            patch("perf.mca._debug_log") as log,
            patch("perf.mca._debug_json") as debug_json,
            patch("perf.mca._solution_summary", return_value=[]),
            patch("perf.mca.explored_data_dict", return_value={}),
        ):
            _debug_exploration_solutions("f", ["sol"], False)
            log.assert_not_called()
            _debug_exploration_solutions("f", ["sol"], True)
            log.assert_called_once_with("found 1 solution(s) for target f")
            log.reset_mock()
            _debug_exploration_solutions(None, ["sol"], True, suffix="(asm)")
            log.assert_called_once_with("found 1 solution(s) (asm)")
            log.reset_mock()
            with patch("perf.mca._solution_summary", return_value=[]) as summary:
                _debug_exploration_solutions("f", (item for item in ["sol"]), True)
            log.assert_called_once_with("found 1 solution(s) for target f")
            summary.assert_called_once_with(["sol"])
        self.assertEqual(debug_json.call_count, 6)

    def _explored_binary_addrs_call(
        self,
        *,
        setup=None,
        teardown=None,
        funcs=None,
        data=None,
        ranges=None,
        omit_ranges=False,
        side_effect=None,
        return_value=None,
        executed=None,
        records=None,
        **kwargs,
    ):
        from perf.mca import _explored_binary_addrs

        project = self._project()
        explored = Mock(side_effect=side_effect, return_value=return_value)
        if side_effect is not None:
            explored.return_value = None
        executed_mock = Mock(
            return_value=executed if executed is not None else [{0x1000}]
        )
        records_mock = Mock(
            return_value=records if records is not None else {0x1000: {"data.x": {1}}}
        )
        call_kwargs = {
            "data": data,
            "teardown": teardown,
            "debug": kwargs.get("debug", False),
        }
        if not omit_ranges:
            call_kwargs["ranges"] = (
                ranges if ranges is not None else [("f", 0x1000, 0x1010)]
            )
        with (
            patch("perf.mca._setup_asm_for", return_value="derived"),
            patch("perf.mca._func_prototype", return_value="proto"),
            patch("perf.mca._bench._project_cache_id", return_value="cache"),
            patch("perf.mca._explore_target_cached", new=explored),
            patch("perf.mca._executed_by_solution", new=executed_mock),
            patch("perf.mca._data_records", new=records_mock),
        ):
            result = _explored_binary_addrs(
                project,
                "/prog",
                get_arch(),
                {"stack": {"size": 16, "align": 8}, "backend": {"explore": {}}},
                "f",
                0x1000,
                0x1010,
                funcs if funcs is not None else {"f": (0x1000, 0x1010)},
                {},
                setup,
                **call_kwargs,
            )
        return result, explored, executed_mock, records_mock

    def test_explored_binary_addrs_uses_one_canonical_exploration(self):
        (keep, records), explored, executed, records_mock = (
            self._explored_binary_addrs_call(
                funcs={
                    "f": (0x1000, 0x1010),
                    "inner": (0x1004, 0x1008),
                },
                setup="setup",
                teardown="teardown",
                return_value=[{"state": object()}],
            )
        )
        self.assertEqual(keep, {0x1000})
        self.assertEqual(records, {0x1000: {"data.x": {1}}})
        explored.assert_called_once()
        args = explored.call_args.args
        kwargs = explored.call_args.kwargs
        self.assertEqual(args[1], "cache")
        self.assertEqual(args[5], "derived")
        self.assertEqual(kwargs["teardown_asm"], "derived")
        self.assertTrue(kwargs["errors"])
        executed.assert_called_once()
        self.assertEqual(
            executed.call_args.kwargs["ranges"],
            [("f", 0x1000, 0x1010)],
        )
        records_mock.assert_called_once()

    def test_explored_binary_addrs_uses_followed_ranges_by_default(self):
        funcs = {
            "f": (0x1000, 0x1010),
            "tail": (0x2000, 0x2010),
        }
        followed = [("f", 0x1000, 0x1010), ("tail", 0x2000, 0x2010)]
        with patch("perf.mca._followed_ranges", return_value=followed) as follow:
            (keep, records), explored, executed, records_mock = (
                self._explored_binary_addrs_call(
                    funcs=funcs,
                    omit_ranges=True,
                    return_value=[],
                    executed=[],
                )
            )
        follow.assert_called_once()
        self.assertEqual(follow.call_args.args[1:], ("f", 0x1000, 0x1010, funcs))
        self.assertEqual((keep, records), (set(), {0x1000: {"data.x": {1}}}))
        explored.assert_called_once()
        self.assertEqual(executed.call_args.kwargs["ranges"], followed)
        records_mock.assert_called_once()

    def test_explored_binary_addrs_maps_data_over_called_ranges(self):
        ranges = [
            ("f", 0x1000, 0x1010),
            ("helper", 0x2000, 0x2020),
        ]
        solutions = [{"state": object()}]
        rows = {0x2010: {"data.rdi": {3}}}
        (keep, records), explored, executed, records_mock = (
            self._explored_binary_addrs_call(
                funcs={"f": (0x1000, 0x1010), "helper": (0x2000, 0x2020)},
                ranges=ranges,
                return_value=solutions,
                executed=[{0x1000, 0x2010}],
                records=rows,
            )
        )
        self.assertEqual(keep, {0x1000, 0x2010})
        self.assertEqual(records, rows)
        explored.assert_called_once()
        self.assertEqual(executed.call_args.kwargs["ranges"], ranges)
        self.assertEqual(executed.call_args.args[1:], (solutions, 0x1000, 0x1010))
        self.assertEqual(
            records_mock.call_args.args[1:],
            (solutions, [{0x1000, 0x2010}], None),
        )

    def test_explored_binary_addrs_falls_back_to_original_setup(self):
        calls = []

        def fake_explore(*args, **kwargs):
            calls.append((args, kwargs))
            if len(calls) == 1:
                raise RuntimeError("first")
            return []

        (keep, records), explored, _executed, _records_mock = (
            self._explored_binary_addrs_call(
                setup=["mov rdi, 1", "nop"],
                teardown="ret",
                side_effect=fake_explore,
            )
        )
        self.assertEqual(keep, {0x1000})
        self.assertEqual(records, {0x1000: {"data.x": {1}}})
        self.assertEqual(explored.call_count, 2)
        self.assertEqual(calls[0][0][5], "derived")
        self.assertEqual(calls[1][0][5], "mov rdi, 1\nnop")
        self.assertEqual(calls[1][0][9], 16)
        self.assertEqual(calls[1][0][10], 8)
        self.assertEqual(calls[1][1]["teardown_asm"], "derived")

    def test_explored_binary_addrs_warns_when_both_attempts_fail(self):
        buf = io.StringIO()
        with patch("sys.stderr", buf):
            (keep, records), explored, _executed, _records_mock = (
                self._explored_binary_addrs_call(
                    setup="raw",
                    side_effect=RuntimeError("boom"),
                )
            )
        self.assertEqual((keep, records), (set(), {}))
        self.assertEqual(explored.call_count, 2)
        self.assertIn("cannot explore", buf.getvalue())

    @staticmethod
    def _project():
        return SimpleNamespace(loader=SimpleNamespace(main_object=object()))

    def test_binary_instructions_validation(self):
        from perf.mca import _binary_instructions

        with (
            patch("perf.mca.resolve_exec", return_value="/nope"),
            patch("perf.mca.os.path.exists", return_value=False),
        ):
            with self.assertRaisesRegex(ValueError, "does not exist"):
                _binary_instructions("/nope", "main", None, None)

        project = SimpleNamespace(loader=SimpleNamespace(main_object=SimpleNamespace()))
        with (
            patch("perf.mca.resolve_exec", return_value="/prog"),
            patch("perf.mca.os.path.exists", return_value=True),
            patch("angr.Project", return_value=project),
            patch("perf.bench._merge_config", return_value={}),
        ):
            with self.assertRaisesRegex(ValueError, "symbol or region"):
                _binary_instructions("/prog", None, None, None)
            with (
                patch("perf.mca.functions", return_value=({}, {})),
                patch("perf.mca.resolve_targets", return_value=[]),
                patch(
                    "perf.mca._unresolved", return_value=ValueError("unresolved")
                ) as unresolved,
            ):
                with self.assertRaisesRegex(ValueError, "unresolved"):
                    _binary_instructions("/prog", "main", None, None)
                unresolved.assert_called_once()
            with (
                patch("perf.mca.functions", return_value=({}, {})),
                patch(
                    "perf.mca.resolve_targets",
                    return_value=[("a", 0x1000, 0x1010), ("b", 0x2000, 0x2010)],
                ),
                patch(
                    "perf.mca._unresolved", return_value=ValueError("ambiguous")
                ) as unresolved,
            ):
                with self.assertRaisesRegex(ValueError, "ambiguous"):
                    _binary_instructions("/prog", "main", None, None)
                self.assertEqual(unresolved.call_args.kwargs, {"ambiguous": True})
            with (
                patch("perf.mca.functions", return_value=({}, {})),
                patch(
                    "perf.mca.resolve_targets",
                    return_value=[("a", 0x1000, 0x1000)],
                ),
            ):
                with self.assertRaisesRegex(ValueError, "empty region"):
                    _binary_instructions("/prog", "main", None, None)
            project.loader.memory = SimpleNamespace(
                load=Mock(side_effect=RuntimeError("unmapped"))
            )
            with (
                patch("perf.mca.functions", return_value=({}, {})),
                patch(
                    "perf.mca.resolve_targets",
                    return_value=[("a", 0x1000, 0x1010)],
                ),
            ):
                with self.assertRaisesRegex(ValueError, "cannot read"):
                    _binary_instructions("/prog", "main", None, None)


class TestMcaDataRecords(unittest.TestCase):
    def test_data_records_tolerates_a_broken_harness(self):
        from perf.mca import _data_records

        class Arch:
            @property
            def _HARNESS_REGS(self):  # pylint: disable=invalid-name
                raise RuntimeError("bad")

        solution = {"state": object(), "inputs": {}}
        self.assertEqual(_data_records(Arch(), [solution], [{0x1000}]), {})

    def test_data_records_skips_empty_execution_sets(self):
        from perf.mca import _data_records

        arch = SimpleNamespace(_HARNESS_REGS=())
        with (
            patch("perf.mca._record_regs") as regs,
            patch("perf.mca._record_memory") as mem,
        ):
            self.assertEqual(_data_records(arch, [{}], [set()]), {})
        regs.assert_not_called()
        mem.assert_not_called()


class TestAnalyzeJoinsRegression(unittest.TestCase):
    def test_profile_rows_contribute_identity_not_instruction_counts(self):
        from perf.mca import _merge_args

        target = pd.DataFrame(
            {
                "index": [0],
                "address": [0x1000],
                "assembly-intel": ["ret"],
                "file": ["target@1"],
                "name": ["func"],
            }
        )
        profile = pd.DataFrame(
            {
                "name": ["hot..cold", "hot..cold"],
                "iteration": [0, 1],
                "operations": [1, 1],
                "address": [0x2000, 0x2000],
                "cycles": [10.0, 20.0],
                "mode": ["record", "record"],
                "file": ["prog@2", "prog@2"],
            }
        )
        out = _merge_args(target, [profile], "target@1", "func")
        self.assertNotIn("cycles", out.columns)
        self.assertEqual(out["name"].tolist(), ["hot..cold"])


class TestPerIpRecordRegression(unittest.TestCase):
    def test_ip_record_is_not_per_ip(self):

        from perf.mca import _per_ip_frame

        ip_record = pd.DataFrame({"ip": [0x1000], "mode": ["record"]})
        self.assertFalse(_per_ip_frame(ip_record))
        addr_record = pd.DataFrame({"address": [0x1000], "mode": ["record"]})
        self.assertFalse(_per_ip_frame(addr_record))

    def test_optimize_report_is_not_per_ip(self):

        from perf.mca import _per_ip_frame

        report = pd.DataFrame(
            {
                "name": ["f"],
                "address": [0x1000],
                "new_address": [0x2000],
                "hotness": [1.0],
                "moved": [True],
            }
        )
        self.assertFalse(_per_ip_frame(report))

    def test_unmatched_wildcard_is_an_error(self):

        from perf.mca import _select

        df = pd.DataFrame({"a": [1]})
        with self.assertRaisesRegex(ValueError, "unknown columns"):
            _select(df, ["nope*"], strict=True)

    def test_unmatched_wildcard_is_ignored_with_other_columns(self):

        from perf.mca import _select

        df = pd.DataFrame({"a": [1]})
        out = _select(df, ["a", "nope*"], strict=True)
        self.assertEqual(out.columns.tolist(), ["a"])

    def test_unmatched_wildcard_is_ignored_when_an_expression_is_valid(self):

        from perf.mca import _select

        df = pd.DataFrame({"size": [4], "latency": [2]})
        out = _select(df, ["data*", "size/latency"], strict=True)
        self.assertEqual(out.columns.tolist(), ["size/latency"])
        self.assertEqual(out["size/latency"].tolist(), [2.0])


class TestStackConfigRegression(unittest.TestCase):
    def test_stack_helpers_accept_the_canonical_list_shape(self):
        from perf.cfg import default_stack_size as _config_stack_size
        from perf.mca import _stack_align, _stack_size

        default_stack_size = _config_stack_size()

        config = {"stack": [{"size": 65536, "align": 64}]}
        self.assertEqual(_stack_size(config), 65536)
        self.assertEqual(_stack_align(config), 64)
        self.assertEqual(_stack_size({"stack": {"size": 4096}}), 4096)
        self.assertEqual(_stack_size({}), default_stack_size)
        self.assertIsNone(_stack_size({"stack": {"size": "auto"}}))
        self.assertEqual(_stack_align({}), 16)


class TestArgsIdentityRegression(unittest.TestCase):
    def test_exact_name_match_wins(self):
        from perf.mca import _identity_matches

        self.assertTrue(_identity_matches({"name": "func"}, "func"))

    def test_run_id_suffix_is_stripped(self):
        from perf.mca import _identity_matches

        self.assertTrue(_identity_matches({"name": "func-1a2b3c4d"}, "func"))

    def test_non_hex_suffix_does_not_match(self):
        from perf.mca import _identity_matches

        self.assertFalse(_identity_matches({"name": "func-zzzzzzzz"}, "func"))

    def test_missing_args_uses_identity(self):
        from perf.mca import _merge_args

        df = pd.DataFrame(
            {
                "index": [0],
                "address": [0x1000],
                "assembly-intel": ["ret"],
            }
        )
        out = _merge_args(df, None, "a.out", "func")
        self.assertEqual(out["name"].tolist(), ["func"])

    def test_multi_name_profile_uses_the_analyzed_target(self):

        from perf.mca import _args_identity

        profile = pd.DataFrame(
            {
                "name": ["main", "foo", "bar"],
                "iteration": [0, 0, 0],
                "operations": [1, 1, 1],
                "cycles": [10.0, 20.0, 30.0],
                "address": [0x2000, 0x3000, 0x4000],
            }
        )
        self.assertEqual(_args_identity([profile], "a.out@1", "foo")["name"], "foo")
        self.assertEqual(
            _args_identity([profile], "a.out@1", "missing")["name"], "main"
        )


class TestSolveReturnValueSplit(unittest.TestCase):
    def _solution(self, rax_expr, x=None):
        import angr

        proj = angr.load_shellcode(b"\x90", arch="x86_64", load_address=0x1000)
        state = proj.factory.blank_state(addr=0x1000)
        if x is None:
            from angr import claripy

            x = claripy.BVS("x_1_64", 64)
        state.regs.rdi = x
        state.regs.rax = rax_expr
        return {"state": state, "reg": {"rdi": x}, "reads": [], "writes": []}

    def test_conditional_return_splits_into_two(self):
        from angr import claripy

        from perf.mca import solve

        x = claripy.BVS("rdi_1_64", 64)
        sol = self._solution(
            claripy.If(x == 0, claripy.BVV(0x1111, 64), claripy.BVV(0x2222, 64)), x
        )
        models = solve([sol])
        self.assertEqual(len(models), 2)
        vals = {m["regs"]["rdi"] for m in models}
        self.assertIn(0, vals)
        self.assertEqual(len(vals), 2)

    def test_linear_return_not_split(self):
        from angr import claripy

        from perf.mca import solve

        x = claripy.BVS("x_1_64", 64)
        models = solve([self._solution(x + 5)])
        self.assertEqual(len(models), 1)

    def test_concrete_return_not_split(self):
        from perf.mca import solve

        models = solve([self._solution(0x4242)])
        self.assertEqual(len(models), 1)

    def test_incomplete_memory_resolution_is_skipped(self):
        from angr import claripy

        from perf.mca import solve

        solution = self._solution(0x4242)
        solution["reads"] = [
            (claripy.BVV(0x1000, 64), claripy.BVV(4, 64), claripy.BVV(1, 64))
        ]
        with patch("perf.mca.eval_ints", return_value=[0x1000, 4]):
            models = solve([solution])
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0]["reads"], [])


class TestModelEvaluator(unittest.TestCase):
    def setUp(self):
        import angr

        self.project = angr.load_shellcode(b"\x90", arch="x86_64", load_address=0x1000)

    def test_components_are_cached_across_state_copies(self):
        from angr import claripy

        from perf.mca import _ModelEvaluator

        state = self.project.factory.blank_state(addr=0x1000)
        x = claripy.BVS("eval_cached_reg", 64)
        state.solver.add(x + 1 == 7)
        evaluator = _ModelEvaluator()
        key = evaluator._var_key(x)
        self.assertEqual(evaluator.assignments(state)[key], 6)
        copied = state.copy()
        self.assertEqual(evaluator.assignments(copied)[key], 6)
        self.assertEqual(len(evaluator._component_cache), 1)

    def test_value_evaluates_expressions_and_prunes_wide_bounds(self):
        from angr import claripy

        from perf.mca import _bound_unknown, _ModelEvaluator

        state = self.project.factory.blank_state(addr=0x1000)
        x = claripy.BVS("eval_value_reg", 64)
        state.solver.add(x == 5)
        wide = claripy.BVS("eval_value_wide", 256, explicit_name=True)
        _bound_unknown(state, 0x4100010000, wide)
        evaluator = _ModelEvaluator(prune_bounds=True)
        assignment = evaluator.assignments(state)
        self.assertEqual(evaluator.value(state, None, assignment), None)
        self.assertEqual(evaluator.value(state, 7, assignment), 7)
        self.assertEqual(evaluator.value(state, x, assignment), 5)
        self.assertEqual(evaluator.value(state, x + 1, assignment), 6)
        constraint = next(c for c in state.solver.constraints if "<= 126" in str(c))
        bounds = set(state.globals.get("_printable_bounds") or ())
        self.assertEqual(
            len(_ModelEvaluator()._pruned_constraint(constraint, bounds).args), 32
        )
        pruned = evaluator._pruned_constraint(constraint, bounds)
        self.assertEqual(len(pruned.args), 8)


class TestExploreAsm(unittest.TestCase):
    def test_solver_maps_scratch_without_data(self):
        from perf.mca import explore_asm, solve

        sols = explore_asm("add r11, [rax];", data={"regs": {}, "mem": {}})
        self.assertTrue(sols)
        models = solve(sols)
        self.assertTrue(models)
        addrs = [a for m in models for a, _, _ in m["reads"] + m["writes"]]
        self.assertTrue(addrs)
        for a in addrs:
            self.assertGreater(a, 0x10000)

    def test_solver_respects_explicit_rax(self):
        from perf.mca import explore_asm, solve

        data = {"regs": {"rax": 0x400000}, "mem": {"0x400000": 100}}
        sols = explore_asm("add r11, [rax];", data=data)
        self.assertTrue(sols)
        models = solve(sols)
        addrs = [a for m in models for a, _, _ in m["reads"] + m["writes"]]
        self.assertIn(0x400000, addrs)

    def test_nop_needs_no_models(self):
        from perf.mca import explore_asm

        sols = explore_asm("nop;", data={"regs": {}, "mem": {}})
        self.assertTrue(
            all(
                not s.get("reg") and not s.get("reads") and not s.get("writes")
                for s in sols
            )
        )

    def test_idiv_needs_explicit_state(self):
        from perf.mca import explore_asm

        data = {"regs": {"eax": 100, "edx": 0, "ecx": 42}, "mem": {}}
        sols = explore_asm("idiv ecx;", data=data)
        self.assertTrue(sols)


class TestProve(unittest.TestCase):
    def test_equal_snippets_are_proven(self):
        result = mca_mod.prove("mov eax, 1; lea eax, [eax + 2]", "mov eax, 3")
        self.assertTrue(result)
        self.assertTrue(result.equivalent)
        self.assertTrue(result.proven)
        self.assertTrue(result["equivalent"])
        self.assertEqual(result.status, "proven")
        self.assertIsNone(result.counterexample)

    def test_different_snippets_have_a_counterexample(self):
        result = mca_mod.prove("mov rax, rdi", "mov rax, rsi")
        self.assertFalse(result)
        self.assertEqual(result, False)
        self.assertEqual(result.status, "counterexample")
        self.assertEqual(result.detail, "rax")
        self.assertIn("rdi", result.counterexample["regs"])
        self.assertNotEqual(
            result.counterexample["regs"]["rdi"],
            result.counterexample["regs"]["rsi"],
        )

    def test_flags_are_part_of_the_state(self):
        result = mca_mod.prove("cmp rax, rbx", "cmp rbx, rax")
        self.assertFalse(result)
        self.assertEqual(result.detail, "eflags")
        self.assertTrue(mca_mod.prove("add rax, rbx", "add rax, rbx", flags=False))

    def test_memory_effects_are_compared(self):
        self.assertTrue(mca_mod.prove("mov [rdi], rax", "mov [rdi], rax"))
        result = mca_mod.prove("mov [rdi], eax", "mov [rdi], rax")
        self.assertFalse(result)
        self.assertEqual(result.detail, "memory")
        self.assertTrue(mca_mod.prove("mov [rdi], rax", "mov [rdi], rax", memory=False))

    def test_memory_reads_use_the_same_symbolic_cells(self):
        self.assertTrue(mca_mod.prove("mov rax, [rdi]", "mov rax, [rdi]"))
        result = mca_mod.prove("mov rax, [rdi]", "mov rax, [rsi]")
        self.assertFalse(result)
        self.assertEqual(result.detail, "memory")
        self.assertFalse(mca_mod.prove("mov rax, [rdi]", "xor rax, rax"))
        self.assertTrue(
            mca_mod.prove(
                "mov rax, rdi",
                "mov rax, 0x4100010000",
                data={"regs": {"rdi": 0x4100010000}},
            )
        )

    def test_branches_are_explored(self):
        code = "test rdi, rdi; jz 0x100000a; mov eax, 1; ret"
        self.assertTrue(mca_mod.prove(code, code))
        result = mca_mod.prove(code, "test rdi, rdi; jnz 0x100000a; mov eax, 1; ret")
        self.assertFalse(result)
        self.assertEqual(result.status, "counterexample")

    def test_data_constrains_the_inputs(self):
        self.assertTrue(
            mca_mod.prove(
                "cmp rdi, 1; ret",
                "cmp rdi, 1; ret",
                data={"regs": {"rdi": 1}},
            )
        )
        result = mca_mod.prove("mov eax, edi", "mov eax, 1", data={"regs": {"rdi": 1}})
        self.assertTrue(result)

    def test_bytes_inputs_use_the_base_address(self):
        arch = get_arch()
        left = arch.assemble("mov eax, 1; ret", 0x400000)
        right = arch.assemble("mov eax, 1; nop; ret", 0x400000)
        self.assertTrue(mca_mod.prove(left, right, base=0x400000))
        self.assertTrue(
            mca_mod.prove(
                {"bytes": left},
                {"asm": "mov eax, 1; ret"},
                base=0x400000,
            )
        )
        self.assertFalse(
            mca_mod.prove(
                left,
                arch.assemble("mov eax, 2; ret", 0x400000),
                base=0x400000,
            )
        )

    def test_bytes_support_setup_and_empty_code(self):
        arch = get_arch()
        code = arch.assemble("mov eax, 1; ret", 0x400000)
        result = mca_mod.prove(code, code, base=0x400000, setup="mov rdi, 1")
        self.assertTrue(result)
        result = mca_mod.prove(b"", b"", base=0x400000)
        self.assertFalse(result)
        self.assertEqual(result.status, "inconclusive")

    def test_invalid_inputs_are_inconclusive_or_rejected(self):
        self.assertEqual(
            mca_mod.prove("not_an_instruction", "nop").status, "inconclusive"
        )
        with self.assertRaises(ValueError):
            mca_mod.prove({"nope": 1}, "nop")
        with self.assertRaises(ValueError):
            mca_mod.prove("nop", "nop", data=[])
        with self.assertRaises(ValueError):
            mca_mod.prove(1, "nop")

    def test_result_behaves_like_a_mapping(self):
        result = mca_mod.prove("nop", "nop")
        self.assertEqual(result["status"], "proven")
        self.assertEqual(result.get("proven"), True)
        self.assertIn("proven", repr(result))
        with self.assertRaises(AttributeError):
            _ = result.missing

    def test_helpers(self):
        import angr
        from angr import claripy

        from perf.mca import (
            _ADDRESS_WINDOW,
            _prove_branchy,
            _prove_code,
            _prove_covers,
            _prove_int,
            _prove_sat,
            _prove_window_equality,
        )

        self.assertEqual(_prove_code({"asm": "nop"}), "nop")
        self.assertEqual(_prove_code({"blob": b"\x90"}), b"\x90")
        self.assertEqual(_prove_int(claripy.BVV(7, 64)), 7)
        self.assertIsNone(_prove_int(object()))
        window = claripy.BVS("asm_window", 64, explicit_name=True)
        self.assertTrue(
            _prove_window_equality(window == claripy.BVV(_ADDRESS_WINDOW[0], 64))
        )
        self.assertFalse(_prove_window_equality(window == claripy.BVV(1, 64)))
        self.assertFalse(_prove_window_equality(claripy.BoolV(True)))

        proj = angr.load_shellcode(b"\x90", arch="AMD64", load_address=0x1000)
        state = proj.factory.blank_state(addr=0x1000)
        self.assertFalse(_prove_branchy([state]))
        self.assertTrue(_prove_covers([state]))
        state.globals["branches"] = 1
        self.assertTrue(_prove_branchy([state]))
        state.solver.add(claripy.BVS("x", 8) == 0)
        self.assertFalse(_prove_covers([state]))

        solver = claripy.Solver()
        self.assertTrue(_prove_sat(solver, claripy.BoolV(True)))
        self.assertFalse(_prove_sat(solver, claripy.BoolV(False)))
        self.assertIsNone(_prove_sat(object(), object()))

    def test_inconclusive_guards(self):
        code = "test rdi, rdi; jz 0x100000a; mov eax, 1; ret"

        with patch.object(mca_mod, "_prove_covers", return_value=False):
            result = mca_mod.prove(code, code)
        self.assertEqual(result.status, "inconclusive")
        self.assertIn("cover every input", result.reason)

        with patch.object(mca_mod, "_prove_pair", return_value=("incomplete", {})):
            result = mca_mod.prove("nop", "nop")
        self.assertEqual(result.status, "inconclusive")
        self.assertIn("state comparison", result.reason)

        def _fake(_code, **kw):
            meta = kw.get("meta")
            if meta is not None:
                meta["complete"] = False
            return [{"state": object()}]

        with patch.object(mca_mod, "explore_asm", side_effect=_fake):
            result = mca_mod.prove("nop", "nop")
        self.assertEqual(result.status, "inconclusive")
        self.assertIn("incomplete", result.reason)

    def test_comparison_error_paths(self):
        import angr
        from angr import claripy

        proj = angr.load_shellcode(b"\x90", arch="AMD64", load_address=0x1000)
        state = proj.factory.blank_state(addr=0x1000)
        other = state.copy()
        symbol = claripy.BVS("x_compare", 8, explicit_name=True)
        state.solver.add(symbol == 0)
        other.solver.add(symbol == 1)
        self.assertEqual(mca_mod._prove_pair(state, other, ["rax"]), (None, {}))

        left = Mock()
        left.solver.constraints = []
        left.registers.load.side_effect = RuntimeError("bad register")
        right = Mock()
        right.solver.constraints = []
        self.assertEqual(mca_mod._prove_pair(left, right, ["rax"])[0], "incomplete")

        with patch.object(mca_mod, "_prove_sat", return_value=None):
            self.assertEqual(
                mca_mod._prove_pair(state, state, ["rax"])[0], "incomplete"
            )

    def test_memory_error_paths(self):
        solver = Mock()

        left = Mock()
        left.globals.get.side_effect = RuntimeError("bad globals")
        self.assertEqual(mca_mod._prove_memory(left, Mock(), solver)[0], "incomplete")

        def _globals(writes):
            return lambda key: writes if key == "writes" else []

        for writes in ([("bad",)], [(0, 0, 0)]):
            left = Mock()
            left.globals.get.side_effect = _globals(writes)
            right = Mock()
            right.globals.get.side_effect = _globals([])
            self.assertEqual(
                mca_mod._prove_memory(left, right, solver)[0], "incomplete"
            )

        left = Mock()
        left.globals.get.side_effect = _globals([(0x1000, 8, 1)])
        left.memory.load.side_effect = RuntimeError("bad load")
        right = Mock()
        right.globals.get.side_effect = _globals([])
        self.assertEqual(mca_mod._prove_memory(left, right, solver)[0], "incomplete")

        left = Mock()
        left.globals.get.side_effect = _globals([(0x1000, 8, 1)])
        left.memory.load.return_value = 1
        right = Mock()
        right.globals.get.side_effect = _globals([])
        right.memory.load.return_value = 1
        solver.satisfiable.return_value = False
        self.assertEqual(mca_mod._prove_memory(left, right, solver), (None, {}))

    def test_explore_asm_symbols_and_meta(self):
        meta = {}
        records = mca_mod.explore_asm(
            "mov rax, rdi",
            pin=False,
            keep_all=True,
            symbolic_flags=True,
            symbolic_vectors=True,
            explicit_names=True,
            meta=meta,
            stack_mode="zero",
            stack_seed=0,
            timeout=1,
        )
        self.assertTrue(records)
        self.assertTrue(meta["complete"])
        self.assertIn("rdi", meta["sym_regs"])
        self.assertIn("zmm0", meta["vector_regs"])
        self.assertIn("pins", meta)
        self.assertEqual(meta["end"], meta["base"] + len(meta["encoding"]))
        self.assertTrue(records[0]["reg"])


class TestExploreConfig(unittest.TestCase):
    def test_explore_limits_from_config(self):
        from perf.cfg import (
            explore_branches_limit as _explore_branches_limit,
            explore_states_limit as _explore_states_limit,
            explore_steps as _explore_steps,
            explore_time_budget_value as _explore_timeout_value,
        )
        from perf.mca import _is_over_budget

        def located(explore):
            return {"backend": {"explore": explore}}

        self.assertEqual(_explore_steps(None), 0)
        self.assertEqual(_explore_steps(located({"steps": 77})), 77)
        self.assertEqual(_explore_states_limit(located({"states": 33})), 33)
        self.assertEqual(_explore_branches_limit(located({"branches": 5})), 5)
        self.assertEqual(_explore_branches_limit(located({"branches": 128})), 128)
        self.assertEqual(_explore_branches_limit(None), 0)
        self.assertEqual(_explore_timeout_value(located({"time_budget": 2.5})), 2.5)
        self.assertEqual(_explore_timeout_value(located({"time_budget": 0})), 0.0)
        self.assertEqual(_explore_timeout_value(None), 30.0)

        class _State:
            def __init__(self, branches):
                self.globals = {"branches": branches}

        self.assertFalse(_is_over_budget(_State(5), 10))
        self.assertTrue(_is_over_budget(_State(11), 10))
        self.assertFalse(_is_over_budget(_State(0), None))

    def test_explore_key_uses_all_limits(self):
        self.assertEqual(
            mca_mod._explore_key(
                {
                    "backend": {
                        "explore": {
                            "steps": 7,
                            "states": 8,
                            "branches": 9,
                            "time_budget": 1.5,
                        }
                    }
                }
            ),
            (7, 8, 9, 1.5),
        )
        self.assertEqual(mca_mod._explore_key(None), (0, 0, 0, 30.0))
        self.assertEqual(
            mca_mod._explore_key({"backend": {"explore": {"time_budget": 0}}}),
            (0, 0, 0, 0.0),
        )

    def test_explore_helpers_fall_back_to_defaults(self):
        from perf.cfg import (
            explore_branches_limit as _explore_branches_limit,
            explore_states_limit as _explore_states_limit,
            explore_steps as _explore_steps,
            explore_time_budget_value as _explore_timeout_value,
        )

        def located(explore):
            return {"backend": {"explore": explore}}

        with patch("perf.cfg.explore_int_value", side_effect=RuntimeError("boom")):
            self.assertEqual(_explore_steps(located({"steps": 2})), 0)
            self.assertEqual(_explore_states_limit(located({"states": 2})), 0)
            self.assertEqual(_explore_branches_limit(located({"branches": 2})), 0)
        with patch("perf.cfg.explore_float_value", side_effect=RuntimeError("boom")):
            self.assertEqual(_explore_timeout_value(located({"time_budget": 2})), 30.0)

    def test_explore_limits_above_old_maxima_are_accepted(self):
        from perf.cfg import (
            explore_branches_limit as _explore_branches_limit,
            explore_states_limit as _explore_states_limit,
            explore_steps as _explore_steps,
            explore_time_budget_value as _explore_timeout_value,
        )
        from perf.mca import _validate_explore

        def located(explore):
            return {"backend": {"explore": explore}}

        limits = (
            ("steps", 4097, _explore_steps),
            ("states", 513, _explore_states_limit),
            ("branches", 129, _explore_branches_limit),
            ("time_budget", 30.1, _explore_timeout_value),
        )
        for key, value, getter in limits:
            with self.subTest(key=key):
                _validate_explore(located({key: value}))
                self.assertEqual(getter(located({key: value})), value)
        _validate_explore({"explore": {"steps": 1}})

    def test_explore_budget_hint_offers_increase_or_concretize(self):
        from perf.mca import _explore_budget_hint

        hint = _explore_budget_hint(["steps"], {"steps": 1})
        self.assertIn("increase backend.explore.steps from 1", hint)
        self.assertIn("--config.backend.explore.steps=", hint)
        self.assertIn("concretize inputs", hint)
        self.assertIn("--data.rdi=1", hint)

        hint = _explore_budget_hint(["steps"], {"steps": 4096})
        self.assertIn("increase backend.explore.steps from 4096", hint)
        self.assertIn("concretize inputs", hint)

        hint = _explore_budget_hint([], None)
        self.assertIn("increase backend.explore.steps/states/branches/timeout", hint)
        hint = _explore_budget_hint(["unknown", "steps", "steps"], {})
        self.assertIn("increase backend.explore.steps;", hint)
        hint = _explore_budget_hint(["time_budget"], {"time_budget": 1.5})
        self.assertIn("increase backend.explore.time_budget from 1.5", hint)
        hint = _explore_budget_hint(["time_budget"], {"time_budget": "bad"})
        self.assertIn("increase backend.explore.time_budget from bad", hint)

    def test_explore_budget_formatting_and_effective_budget_edges(self):
        from perf.cfg import explore_default, explore_defaults
        from perf.mca import _explore_effective_budget, _fmt_explore_value

        self.assertEqual(_fmt_explore_value("time_budget", 30), "30")
        self.assertEqual(_fmt_explore_value("time_budget", 0), "0")
        self.assertEqual(_fmt_explore_value("time_budget", 0.5), "0.5")
        self.assertEqual(_fmt_explore_value("time_budget", "bad"), "bad")
        self.assertEqual(_fmt_explore_value("steps", 5), "5")

        def located(explore):
            return {"backend": {"explore": explore}}

        budget = _explore_effective_budget(
            located({"steps": 11, "states": 12, "branches": "bad", "time_budget": 2}),
            timeout=3.5,
            steps="14",
        )
        self.assertEqual(budget["steps"], 14)
        self.assertEqual(budget["states"], 12)
        self.assertEqual(budget["branches"], explore_default("branches"))
        self.assertEqual(budget["time_budget"], 3.5)

        fallback = _explore_effective_budget(
            located({"steps": "bad", "states": "bad", "branches": "bad"}),
            timeout="bad",
        )
        defaults = explore_defaults()
        self.assertEqual(fallback["steps"], defaults["steps"])
        self.assertEqual(fallback["states"], defaults["states"])
        self.assertEqual(fallback["branches"], defaults["branches"])
        self.assertEqual(fallback["time_budget"], 30.0)
        unlimited = _explore_effective_budget(
            located({"time_budget": 0}),
        )
        self.assertEqual(unlimited["time_budget"], 0.0)

        unparsable = _explore_effective_budget(steps=object(), states=[1, 2])
        self.assertEqual(unparsable["steps"], defaults["steps"])
        self.assertEqual(unparsable["states"], defaults["states"])
        with patch("perf.cfg.explore_steps", side_effect=RuntimeError("boom")):
            self.assertEqual(_explore_effective_budget()["steps"], defaults["steps"])

    def test_zero_time_budget_is_unlimited(self):
        meta = {}
        records = mca_mod.explore_asm(
            "mov rax, rdi",
            config={"backend": {"explore": {"time_budget": 0}}},
            meta=meta,
        )
        self.assertTrue(records)
        self.assertTrue(meta["complete"])
        self.assertEqual(meta["budget"]["time_budget"], 0.0)
        self.assertNotIn("time_budget", meta["exhausted"])
        self.assertEqual(
            mca_mod._resolve_timeout(
                {"backend": {"explore": {"time_budget": 0}}}, None
            ),
            0.0,
        )
        self.assertEqual(mca_mod._resolve_timeout({}, 0), 0.0)
        self.assertIsNone(mca_mod._explore_deadline(0))
        self.assertIsNotNone(mca_mod._explore_deadline(1))

    def test_explore_limits_are_part_of_cache_keys(self):
        from perf.mca import (
            _explore_asm_cached,
            _explore_cached,
            _explore_target_cached,
        )

        _explore_cached.cache_clear()
        self.addCleanup(_explore_cached.cache_clear)
        arch = get_arch()
        configs = (
            {"backend": {"explore": {"steps": 1}}},
            {"backend": {"explore": {"steps": 2}}},
        )
        with patch.object(mca_mod, "explore_asm", return_value=[]) as explored:
            for config in (*configs, configs[0]):
                _explore_asm_cached(
                    "nop",
                    None,
                    {"regs": {}, "mem": {}},
                    arch,
                    16,
                    16,
                    "zero",
                    0,
                    config=config,
                )
        self.assertEqual(explored.call_count, 2)

        _explore_cached.cache_clear()
        funcs = {"f": (0x1000, 0x1010)}
        with patch.object(mca_mod, "explore", return_value=[]) as explored:
            for config in configs:
                _explore_target_cached(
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
                    0,
                    config=config,
                )
        self.assertEqual(explored.call_count, 2)

    def test_asm_cache_key_includes_teardown_and_errors(self):
        from perf.mca import _explore_asm_cached, _explore_cached

        _explore_cached.cache_clear()
        self.addCleanup(_explore_cached.cache_clear)
        arch = get_arch()
        with patch.object(mca_mod, "explore_asm", return_value=[]) as explored:
            for teardown, errors in (
                (None, False),
                ("ret", False),
                (None, True),
                (None, False),
            ):
                _explore_asm_cached(
                    "nop",
                    None,
                    {"regs": {}, "mem": {}},
                    arch,
                    16,
                    16,
                    "zero",
                    0,
                    teardown_asm=teardown,
                    errors=errors,
                )
        self.assertEqual(explored.call_count, 3)

    def test_target_cache_key_includes_teardown_and_errors(self):
        from perf.mca import _explore_cached, _explore_target_cached

        _explore_cached.cache_clear()
        self.addCleanup(_explore_cached.cache_clear)
        funcs = {"f": (0x1000, 0x1010)}
        with patch.object(mca_mod, "explore", return_value=[]) as explored:
            for teardown, errors in (
                (None, False),
                ("ret", False),
                (None, True),
                (None, False),
            ):
                _explore_target_cached(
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
                    0,
                    teardown_asm=teardown,
                    errors=errors,
                )
        self.assertEqual(explored.call_count, 3)

    def test_target_cache_key_normalizes_list_data(self):
        from perf.mca import _explore_cached, _explore_target_cached

        _explore_cached.cache_clear()
        self.addCleanup(_explore_cached.cache_clear)
        funcs = {"f": (0x1000, 0x1010)}
        with patch.object(mca_mod, "explore", return_value=[]) as explored:
            for data in (
                {"regs": {"rdi": [1, 2]}, "mem": {}},
                {"regs": {"rdi": 1}, "mem": {}},
            ):
                _explore_target_cached(
                    None,
                    "id",
                    "f",
                    0x1000,
                    0x1010,
                    None,
                    funcs,
                    data,
                    None,
                    0,
                    16,
                    "random",
                    0,
                )
        self.assertEqual(explored.call_count, 1)

    def test_asm_exploration_helper_forwards_options(self):
        from perf.mca import _explore_asm

        with patch("perf.mca.explore_asm", return_value=["sol"]) as explored:
            result = _explore_asm(
                "nop",
                setup_asm="setup",
                data={"regs": {}, "mem": {}},
                arch=get_arch(),
                stack_size=32,
                stack_align=8,
                stack_mode="zero",
                stack_seed=3,
                teardown_asm="ret",
                errors=True,
                config={"backend": {"explore": {"steps": 2}}},
                debug=True,
                meta={"m": 1},
                deadline=12.0,
            )
        self.assertEqual(result, ["sol"])
        explored.assert_called_once()
        kwargs = explored.call_args.kwargs
        self.assertEqual(kwargs["setup_asm"], "setup")
        self.assertEqual(kwargs["teardown_asm"], "ret")
        self.assertTrue(kwargs["errors"])
        self.assertEqual(kwargs["meta"], {"m": 1})
        self.assertEqual(kwargs["_deadline"], 12.0)

    def test_caches_are_unlimited(self):
        from perf.mca import _explore_cached, _models_cached

        _explore_cached.cache_clear()
        _models_cached.cache_clear()
        self.addCleanup(_explore_cached.cache_clear)
        self.addCleanup(_models_cached.cache_clear)
        with patch.object(mca_mod, "solve", return_value=[]):
            for i in range(20):
                _models_cached([{"key": i}], None, None)
        self.assertEqual(_models_cached.cache_info().currsize, 20)
        for i in range(40):
            _explore_cached(f"k{i}", lambda: [])
        self.assertEqual(_explore_cached.cache_info().currsize, 40)

    def test_ifunc_exploration_uses_config(self):
        from perf.mca import _ifunc_impl_cached

        _ifunc_impl_cached.cache_clear()
        self.addCleanup(_ifunc_impl_cached.cache_clear)
        project = SimpleNamespace(
            loader=SimpleNamespace(main_object=SimpleNamespace(binary="a.out"))
        )
        with (
            patch.object(mca_mod, "host_symbol_offset", side_effect=OSError("no")),
            patch.object(mca_mod, "explore", return_value=[]) as explored,
        ):
            for steps in (1, 2):
                _ifunc_impl_cached(
                    project,
                    "id",
                    "f",
                    0x1000,
                    0x1010,
                    {},
                    None,
                    None,
                    16,
                    16,
                    "zero",
                    0,
                    config={"backend": {"explore": {"steps": steps}}},
                )
        self.assertEqual(explored.call_count, 2)
        self.assertEqual(
            explored.call_args.kwargs["config"],
            {"backend": {"explore": {"steps": 2}}},
        )

    def test_explore_states_respects_config(self):
        import angr

        proj = angr.load_shellcode(b"\x90", arch="AMD64", load_address=0x1000)
        state = proj.factory.blank_state(addr=0x1000)
        simgr = mca_mod._explore_states(
            proj,
            state,
            {0x1001},
            (),
            timeout=1,
            config={"backend": {"explore": {"steps": 1}}},
        )
        self.assertIsNotNone(simgr)

    def test_prove_respects_config_steps(self):
        code = "test rdi, rdi; jz 0x100000a; mov eax, 1; ret"
        result = mca_mod.prove(
            code, code, config={"backend": {"explore": {"steps": 1}}}
        )
        self.assertFalse(result)
        self.assertEqual(result.status, "inconclusive")
        self.assertEqual(result.exhausted, ["steps"])
        self.assertEqual(result.budget["steps"], 1)
        self.assertIn("exploration was incomplete", result.reason)
        self.assertIn("increase backend.explore.steps from 1", result.hint)
        self.assertIn("--data.rdi=1", result.hint)
        self.assertIn("concretize", result.reason)
        result = mca_mod.prove(
            "mov eax, 1",
            "mov eax, 1",
            config={"backend": {"explore": {"time_budget": 5.0}}},
        )
        self.assertTrue(result)

    def test_prove_vectors_flag(self):
        self.assertTrue(
            mca_mod.prove("movaps xmm0, xmm1", "movaps xmm0, xmm1", vectors=True)
        )
        self.assertTrue(
            mca_mod.prove("movaps xmm0, xmm1", "movaps xmm0, xmm1", vectors=False)
        )
        result = mca_mod.prove("movaps xmm0, xmm1", "movaps xmm0, xmm2")
        self.assertFalse(result)
        self.assertIn(result.detail, ("xmm0", "ymm0", "zmm0"))

    def test_prove_pin_and_teardown(self):
        result = mca_mod.prove(
            "mov eax, edi", "mov eax, 1", data={"regs": {"rdi": 1}}, pin=True
        )
        self.assertTrue(result)
        result = mca_mod.prove(
            "mov eax, 1; ret",
            "mov eax, 1; ret",
            teardown="ret",
        )
        self.assertTrue(result)

    def test_bytes_setup_without_base_does_not_collide(self):

        arch = get_arch()
        code = arch.assemble("mov eax, 1; ret", arch._SETUP_BASE)
        result = mca_mod.prove(code, code, setup="mov rdi, 1")
        self.assertTrue(result)
        self.assertEqual(result.status, "proven")

    def test_cache_max_constants_absent(self):
        for name in (
            "_EXPLORE_CACHE_MAX",
            "_SOLVE_CACHE_MAX",
            "_STATIC_TABLE_CACHE_MAX",
            "_IFUNC_TARGETS_MAX",
        ):
            self.assertFalse(hasattr(mca_mod, name), name)

    def test_analyze_debug_logs_to_stderr(self):
        import io as _io

        buf = _io.StringIO()
        with patch("sys.stderr", buf):
            df = perf.analyze(target={"asm": "nop"}, debug=True)
        self.assertFalse(df.empty)
        self.assertIn("effective config", buf.getvalue())
        self.assertIn("analyze target=", buf.getvalue())

    def test_prove_and_explore_asm_debug(self):
        import io as _io

        buf = _io.StringIO()
        with patch("sys.stderr", buf):
            result = mca_mod.prove("nop", "nop", debug=True)
        self.assertTrue(result)
        buf = _io.StringIO()
        with patch("sys.stderr", buf):
            records = mca_mod.explore_asm("nop", debug=True)
        self.assertTrue(records)
        self.assertIn("explore config:", buf.getvalue())


class TestSolveSignature(unittest.TestCase):
    def test_no_unused_rng_params(self):
        from perf.mca import solve

        params = set(inspect.signature(solve).parameters)
        self.assertNotIn("rng", params)
        self.assertNotIn("n", params)


class TestMapStateMemPages(unittest.TestCase):
    def test_maps_pages_and_dedups(self):
        from perf.mca import _map_state_mem_pages

        state = Mock()
        _map_state_mem_pages(state, {"0x1000": 1, "0x1001": 2, "bogus": 3})
        self.assertEqual(state.memory.map_region.call_count, 1)
        args, _ = state.memory.map_region.call_args
        self.assertEqual(args[0], 0x1000)
        self.assertEqual(args[1], 0x1000)

    def test_range_suffix(self):
        from perf.mca import _map_state_mem_pages

        state = Mock()
        _map_state_mem_pages(state, {"0x2000:": 1})
        state.memory.map_region.assert_called_once()
        args, _ = state.memory.map_region.call_args
        self.assertEqual(args[0], 0x2000)

    def test_empty(self):
        from perf.mca import _map_state_mem_pages

        state = Mock()
        _map_state_mem_pages(state, {})
        _map_state_mem_pages(state, None)
        state.memory.map_region.assert_not_called()


class TestPinUnknownRegsConcrete(unittest.TestCase):
    def _arch(self):

        return get_arch()

    def test_concrete_false_adds_constraint_only(self):
        from angr import claripy

        from perf.arch.x86_64 import _ASM_SCRATCH_BASE
        from perf.mca import _pin_unknown_regs

        arch = self._arch()
        state = Mock()
        state.solver.symbolic.return_value = True
        sym = claripy.BVS("rdi_sym", 64)
        pins = _pin_unknown_regs(state, {"rdi": sym}, set(), arch, concrete=False)
        self.assertEqual(pins, {"rdi"})
        state.solver.add.assert_called_once()
        state.registers.store.assert_not_called()
        state.memory.map_region.assert_called_once()
        constraint = state.solver.add.call_args.args[0]
        self.assertIn("rdi_sym", str(constraint))
        self.assertIn(hex(_ASM_SCRATCH_BASE), str(constraint).lower())

    def test_concrete_true_stores_scratch_concretely(self):
        from angr import claripy

        from perf.arch.x86_64 import _ASM_SCRATCH_BASE
        from perf.mca import _pin_unknown_regs

        arch = self._arch()
        state = Mock()
        state.solver.symbolic.return_value = True
        syms = {
            "rdi": claripy.BVS("rdi_sym", 64),
            "rsi": claripy.BVS("rsi_sym", 64),
        }
        pins = _pin_unknown_regs(state, syms, set(), arch, concrete=True)
        self.assertEqual(pins, {"rdi", "rsi"})
        self.assertEqual(state.solver.add.call_count, 2)
        self.assertEqual(state.registers.store.call_count, 2)
        stored = {
            call.args[0]: call.args[1] for call in state.registers.store.call_args_list
        }
        self.assertEqual(set(stored), {"rdi", "rsi"})
        values = sorted(bvv.args[0] for bvv in stored.values())
        self.assertEqual(values, [_ASM_SCRATCH_BASE, _ASM_SCRATCH_BASE + 0x1000])
        for bvv in stored.values():
            self.assertEqual(bvv.size(), 64)

    def test_skips_explicit_and_harness(self):
        from angr import claripy

        from perf.mca import _pin_unknown_regs

        arch = self._arch()
        state = Mock()
        state.solver.symbolic.return_value = True
        syms = {
            "rdi": claripy.BVS("rdi_sym", 64),
            "rax": claripy.BVS("rax_sym", 64),
            "r8": claripy.BVS("r8_sym", 64),
        }
        pins = _pin_unknown_regs(state, syms, {"rdi"}, arch, concrete=True)
        self.assertEqual(pins, {"rax"})
        self.assertEqual(state.solver.add.call_count, 1)
        self.assertEqual(state.registers.store.call_count, 1)

    def test_bits_fallback_to_64(self):
        from perf.arch.x86_64 import _ASM_SCRATCH_BASE
        from perf.mca import _pin_unknown_regs

        arch = self._arch()
        state = Mock()
        state.solver.symbolic.return_value = True

        class _NoSize:
            def size(self):
                raise RuntimeError("no size")

        pins = _pin_unknown_regs(state, {"rdi": _NoSize()}, set(), arch, concrete=True)
        self.assertEqual(pins, {"rdi"})
        _name, bvv = state.registers.store.call_args.args
        self.assertEqual(_name, "rdi")
        self.assertEqual(bvv.size(), 64)
        self.assertEqual(bvv.args[0], _ASM_SCRATCH_BASE)

    def test_store_failure_still_pins(self):
        from angr import claripy

        from perf.mca import _pin_unknown_regs

        arch = self._arch()
        state = Mock()
        state.solver.symbolic.return_value = True
        state.registers.store.side_effect = RuntimeError("boom")
        pins = _pin_unknown_regs(
            state, {"rdi": claripy.BVS("x", 64)}, set(), arch, concrete=True
        )
        self.assertEqual(pins, {"rdi"})

    def test_symbolic_and_solver_failures_skipped(self):
        from angr import claripy

        from perf.mca import _pin_unknown_regs

        arch = self._arch()
        state = Mock()
        state.solver.symbolic.side_effect = RuntimeError("boom")
        pins = _pin_unknown_regs(
            state, {"rdi": claripy.BVS("x", 64)}, set(), arch, concrete=True
        )
        self.assertEqual(pins, set())
        state2 = Mock()
        state2.solver.symbolic.return_value = True
        state2.solver.add.side_effect = RuntimeError("boom")
        pins2 = _pin_unknown_regs(
            state2, {"rdi": claripy.BVS("x", 64)}, set(), arch, concrete=True
        )
        self.assertEqual(pins2, set())


class TestExploreExplicitConcretePinning(unittest.TestCase):
    def _explore_with(self, sym_regs, explicit_regs, use_funcs=True, **kw):

        proj = Mock()
        state = Mock()
        state.solver.add = Mock()
        state.registers.store = Mock()
        state.memory.map_region = Mock()
        proj.factory.call_state.return_value = state
        patches = [
            patch.object(mca_mod, "_symbolic_options"),
            patch.object(mca_mod, "_symbolic_regs", return_value=sym_regs),
            patch("perf.bench._normalize_data_regs", return_value=explicit_regs),
            patch.object(mca_mod, "_map_state_mem_pages"),
            patch.object(mca_mod, "_nondet_options"),
            patch.object(mca_mod, "_ret_addrs", return_value={0x2000}),
            patch.object(mca_mod, "_target_ranges", return_value=[]),
            patch.object(mca_mod, "_setup_ranges", return_value=()),
            patch.object(mca_mod, "_explore_states"),
            patch.object(mca_mod, "_reached", return_value=kw.pop("reached", [])),
            patch.object(
                mca_mod,
                "_needs_reg_pinning",
                return_value=kw.pop("needs_pinning", False),
            ),
            patch.object(
                mca_mod, "_solution_records", return_value=kw.pop("records", ["ok"])
            ),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        call_kw = {"funcs": {"f": (0x1000, 0x2000)}} if use_funcs else {}
        return proj, state, mca_mod.explore(proj, 0x1000, 0x2000, **call_kw, **kw)

    def test_missing_funcs_uses_info_functions(self):

        with patch.object(
            mca_mod,
            "functions",
            return_value=({"f": (0x1000, 0x2000)}, {}),
        ) as mock_functions:
            _proj, _state, out = self._explore_with({}, {}, use_funcs=False)
        self.assertEqual(out, ["ok"])
        mock_functions.assert_called_once()

    def test_explicit_list_value_skipped(self):
        from angr import claripy

        sym_regs = {"rdi": claripy.BVS("rdi_sym", 64)}
        _proj, state, out = self._explore_with(sym_regs, {"rdi": [1, 2]})
        self.assertEqual(out, ["ok"])
        state.solver.add.assert_not_called()
        state.registers.store.assert_not_called()

    def test_explicit_values_masked_and_stored(self):
        from angr import claripy

        sym_regs = {"rdi": claripy.BVS("rdi_sym", 64)}
        _proj, state, _out = self._explore_with(sym_regs, {"rdi": -1})
        state.solver.add.assert_called_once()
        state.registers.store.assert_called_once()
        name, bvv = state.registers.store.call_args.args
        self.assertEqual(name, "rdi")
        self.assertEqual(bvv.args[0], 0xFFFFFFFFFFFFFFFF)
        self.assertEqual(bvv.size(), 64)

    def test_explicit_overflow_masked(self):
        from angr import claripy

        sym_regs = {"rdi": claripy.BVS("rdi_sym", 64)}
        _proj, state, _out = self._explore_with(sym_regs, {"rdi": (1 << 70) + 5})
        _name, bvv = state.registers.store.call_args.args
        self.assertEqual(bvv.args[0], ((1 << 70) + 5) & 0xFFFFFFFFFFFFFFFF)

    def test_explicit_bits_fallback(self):
        class _NoSize:
            def __eq__(self, other):
                return ("eq", other)

            def size(self):
                raise RuntimeError("no size")

        _proj, state, _out = self._explore_with({"rsi": _NoSize()}, {"rsi": 99})
        state.registers.store.assert_called_once()
        _name, bvv = state.registers.store.call_args.args
        self.assertEqual(bvv.size(), 64)
        self.assertEqual(bvv.args[0], 99)

    def test_explicit_store_failure_ignored(self):
        from angr import claripy

        sym_regs = {"rdi": claripy.BVS("rdi_sym", 64)}
        proj = Mock()
        state = Mock()
        state.solver.add = Mock()
        state.registers.store = Mock(side_effect=RuntimeError("boom"))
        state.memory.map_region = Mock()
        proj.factory.call_state.return_value = state

        with (
            patch.object(mca_mod, "_symbolic_options"),
            patch.object(mca_mod, "_symbolic_regs", return_value=sym_regs),
            patch("perf.bench._normalize_data_regs", return_value={"rdi": 7}),
            patch.object(mca_mod, "_map_state_mem_pages"),
            patch.object(mca_mod, "_nondet_options"),
            patch.object(mca_mod, "_ret_addrs", return_value={0x2000}),
            patch.object(mca_mod, "_target_ranges", return_value=[]),
            patch.object(mca_mod, "_setup_ranges", return_value=()),
            patch.object(mca_mod, "_explore_states"),
            patch.object(mca_mod, "_reached", return_value=[]),
            patch.object(mca_mod, "_needs_reg_pinning", return_value=False),
            patch.object(mca_mod, "_solution_records", return_value=["ok"]),
        ):
            out = mca_mod.explore(proj, 0x1000, 0x2000, funcs={"f": (0x1000, 0x2000)})
        self.assertEqual(out, ["ok"])
        state.solver.add.assert_called_once()

    def test_explicit_invalid_value_ignored(self):
        from angr import claripy

        sym_regs = {"rcx": claripy.BVS("rcx_sym", 64)}
        _proj, state, out = self._explore_with(sym_regs, {"rcx": "bad"})
        self.assertEqual(out, ["ok"])
        state.solver.add.assert_not_called()
        state.registers.store.assert_not_called()

    def test_explicit_solver_type_error_ignored(self):
        from angr import claripy

        sym_regs = {"rdi": claripy.BVS("rdi_sym", 64)}
        proj = Mock()
        state = Mock()
        state.solver.add = Mock(side_effect=TypeError("bad constraint"))
        state.registers.store = Mock()
        state.memory.map_region = Mock()
        proj.factory.call_state.return_value = state

        with (
            patch.object(mca_mod, "_symbolic_options"),
            patch.object(mca_mod, "_symbolic_regs", return_value=sym_regs),
            patch("perf.bench._normalize_data_regs", return_value={"rdi": 1}),
            patch.object(mca_mod, "_map_state_mem_pages"),
            patch.object(mca_mod, "_nondet_options"),
            patch.object(mca_mod, "_ret_addrs", return_value={0x2000}),
            patch.object(mca_mod, "_target_ranges", return_value=[]),
            patch.object(mca_mod, "_setup_ranges", return_value=()),
            patch.object(mca_mod, "_explore_states"),
            patch.object(mca_mod, "_reached", return_value=[]),
            patch.object(mca_mod, "_needs_reg_pinning", return_value=False),
            patch.object(mca_mod, "_solution_records", return_value=["ok"]),
        ):
            out = mca_mod.explore(proj, 0x1000, 0x2000, funcs={"f": (0x1000, 0x2000)})
        self.assertEqual(out, ["ok"])

    def test_second_pass_pins_concretely_with_fallbacks_and_teardown(self):
        from angr import claripy

        proj = Mock()
        state = Mock()
        state.solver.add = Mock()
        state.registers.store = Mock()
        state.memory.map_region = Mock()
        proj.factory.call_state.return_value = state
        sym_regs = {"rdi": claripy.BVS("rdi_sym", 64)}
        fake_arch = Mock()
        fake_arch.canonical_register.side_effect = RuntimeError("no canon")
        fake_arch._HARNESS_REGS = set()

        def _get_arch(arg=None):
            if arg is proj:
                raise RuntimeError("no arch for proj")
            return fake_arch

        with (
            patch.object(mca_mod, "_symbolic_options"),
            patch.object(mca_mod, "_symbolic_regs", return_value=sym_regs),
            patch("perf.bench._normalize_data_regs", return_value={"rdi": 1}),
            patch.object(mca_mod, "_map_state_mem_pages"),
            patch.object(mca_mod, "_nondet_options"),
            patch.object(mca_mod, "_ret_addrs", return_value={0x2000}),
            patch.object(mca_mod, "_target_ranges", return_value=[]),
            patch.object(mca_mod, "_setup_ranges", return_value=()),
            patch.object(mca_mod, "_explore_states"),
            patch.object(mca_mod, "_reached", return_value=["s1"]),
            patch.object(mca_mod, "_needs_reg_pinning", return_value=True),
            patch.object(mca_mod, "get_arch", side_effect=_get_arch),
            patch.object(
                mca_mod, "_pin_unknown_regs", return_value={"rsi"}
            ) as mock_pin,
            patch.object(mca_mod, "_solution_records", return_value=["rec"]),
            patch.object(
                mca_mod, "_explore_teardown", return_value=["torn"]
            ) as mock_teardown,
        ):
            out = mca_mod.explore(
                proj,
                0x1000,
                0x2000,
                funcs={"f": (0x1000, 0x2000)},
                teardown_asm="ret",
            )
        self.assertEqual(out, ["torn"])
        mock_pin.assert_called_once()
        _args, kwargs = mock_pin.call_args
        self.assertTrue(kwargs.get("concrete", _args[4] if len(_args) > 4 else None))
        self.assertEqual(_args[2], {"rdi"})
        mock_teardown.assert_called_once()


class TestCondBranchAnalysis(unittest.TestCase):
    def test_finds_controlling_regs_and_mem(self):
        import capstone

        from perf.mca import _cond_branch_analysis

        code = bytes.fromhex("488b4d004989c04839d97f05")
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        md.detail = True
        insns = list(md.disasm(code, 0x401175))
        regs, mems = _cond_branch_analysis(insns)
        self.assertIn("rcx", regs)
        self.assertIn("rbx", regs)
        self.assertTrue(mems)
        base, *_ = mems[0]

        self.assertTrue(base)

    def test_unconditional_block_returns_empty(self):
        import capstone

        from perf.mca import _cond_branch_analysis

        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        md.detail = True
        insns = list(md.disasm(bytes.fromhex("4883c101ebf8"), 0x1000))
        regs, mems = _cond_branch_analysis(insns)
        self.assertEqual(regs, set())
        self.assertEqual(mems, [])


class TestConcreteAddrValue(unittest.TestCase):
    def test_values_and_symbolic_expressions(self):

        from perf.mca import _concrete_addr_value

        self.assertIsNone(_concrete_addr_value(True))
        self.assertEqual(_concrete_addr_value(0x1000), 0x1000)
        self.assertEqual(_concrete_addr_value("0xff"), 0xFF)
        self.assertIsNone(_concrete_addr_value("nope"))
        self.assertIsNone(_concrete_addr_value(None))
        concrete = SimpleNamespace(symbolic=False, args=(0x1234, 64))
        self.assertEqual(_concrete_addr_value(concrete), 0x1234)
        symbolic = SimpleNamespace(symbolic=True, args=(0x1234, 64))
        self.assertIsNone(_concrete_addr_value(symbolic))
        no_args = SimpleNamespace(symbolic=False, args=None)
        self.assertIsNone(_concrete_addr_value(no_args))
        empty_args = SimpleNamespace(symbolic=False, args=())
        self.assertIsNone(_concrete_addr_value(empty_args))
        no_symbolic = SimpleNamespace(args=(5, 64))
        self.assertIsNone(_concrete_addr_value(no_symbolic))

    def test_objects_without_a_numeric_value(self):
        from perf.mca import _concrete_addr_value

        class Opaque:
            def __int__(self):
                raise TypeError("no")

        self.assertIsNone(_concrete_addr_value(Opaque()))


class TestBranchDeps(unittest.TestCase):
    def test_memory_operands_record_register_and_address_dependencies(self):
        import angr

        from perf.mca import _branch_deps

        code = bytes.fromhex("48837f0800750290c3")
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x400000)
        state = project.factory.blank_state(addr=0x400000)
        deps = _branch_deps(state, {"regs": {"rdi": 0x500000}}, {0x400000})
        self.assertEqual(deps[0x400000]["regs"], {"rdi"})
        self.assertEqual(deps[0x400000]["mem"], {0x500008})

    def test_non_branch_and_broken_blocks_are_skipped(self):
        import angr

        from perf.mca import _branch_deps

        code = bytes.fromhex("4885ff7401c3")
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x500000)
        state = project.factory.blank_state(addr=0x500000)
        deps = _branch_deps(
            state,
            {"regs": {"rdi": 1}},
            {0x500005, 0x700000},
        )
        self.assertEqual(deps, {})

    def test_a_state_without_a_project_has_no_dependencies(self):
        from perf.mca import _branch_deps

        self.assertEqual(_branch_deps(SimpleNamespace(), {"regs": {}}, {0x1000}), {})


class TestRetAddrs(unittest.TestCase):
    def test_returns_are_found_in_the_code(self):
        import angr

        from perf.mca import _ret_addrs

        project = angr.load_shellcode(b"\x90\xc3", arch="x86_64", load_address=0x1000)
        self.assertIn(0x1001, _ret_addrs(project, 0x1000, 0x1002))

    def test_a_region_without_a_return_uses_its_end(self):
        import angr

        from perf.mca import _ret_addrs

        project = angr.load_shellcode(b"\x90\x90", arch="x86_64", load_address=0x1000)
        self.assertEqual(_ret_addrs(project, 0x1000, 0x1002), {0x1002})

    def test_returns_are_followed_through_a_tail_jump(self):
        import angr

        from perf.mca import _ret_addrs

        code = b"\xe9\x0b\x00\x00\x00" + b"\x90" * 11 + b"\xc3"
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        funcs = {"head": (0x1000, 0x1005), "tail": (0x1010, 0x1011)}
        self.assertEqual(_ret_addrs(project, 0x1000, 0x1005, funcs), {0x1010})

    def test_conditional_jumps_are_not_tail_calls(self):
        import angr

        from perf.mca import _tail_jump_targets

        code = b"\x0f\x84\xfa\x0f\x00\x00\xc3"
        project = angr.load_shellcode(code, arch="x86_64", load_address=0x1000)
        self.assertEqual(_tail_jump_targets(project, 0x1000, 0x1007), ())


class TestUnknownMemoryBounds(unittest.TestCase):
    def test_wide_reads_keep_byte_level_choices(self):
        import angr
        from angr import claripy

        from perf.mca import _bound_unknown

        project = angr.load_shellcode(b"\x90", arch="x86_64", load_address=0x1000)
        state = project.factory.blank_state(addr=0x1000)
        _bound_unknown(state, 0x4100010000, claripy.BVS("wide", 256))
        self.assertTrue(state.solver.constraints)

    def test_narrow_reads_keep_the_small_value_bound(self):
        import angr
        from angr import claripy

        from perf.mca import _bound_unknown

        project = angr.load_shellcode(b"\x90", arch="x86_64", load_address=0x1000)
        state = project.factory.blank_state(addr=0x1000)
        _bound_unknown(state, 0x4100010000, claripy.BVS("narrow", 32))
        self.assertTrue(state.solver.constraints)

    def test_concrete_wide_values_add_no_bounds(self):
        import angr
        from angr import claripy

        from perf.mca import _bound_unknown

        project = angr.load_shellcode(b"\x90", arch="x86_64", load_address=0x1000)
        state = project.factory.blank_state(addr=0x1000)
        expr = claripy.BVV(0x80FF00FF00FF00FF, 128)
        _bound_unknown(state, 0x4100010000, expr)
        self.assertFalse(state.solver.constraints)

    def test_wide_reads_allow_any_printable_byte_not_just_letters(self):
        import angr
        from angr import claripy

        from perf.mca import _bound_unknown

        project = angr.load_shellcode(b"\x90", arch="x86_64", load_address=0x1000)
        for text in (
            b"Z9!~" + b"\0" * 28,
            b"\0" * 32,
            b"abcdefghijklmnopqrstuvwxyz012345",
        ):
            state = project.factory.blank_state(addr=0x1000)
            expr = claripy.BVS("wide", 256)
            _bound_unknown(state, 0x4100010000, expr)
            value = int.from_bytes(text, "little")
            state.solver.add(expr == claripy.BVV(value, 256))
            self.assertTrue(state.solver.satisfiable())


class TestDebugSources(unittest.TestCase):
    def test_missing_source_files_are_unavailable(self):
        from tempfile import TemporaryDirectory

        from perf.dbg import debug_sources_available

        with TemporaryDirectory() as directory:
            path = f"{directory}/ok.c"
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("int f(void) { return 0; }\n")
            table = {0x1000: (path, 1), 0x1001: (path, 2)}
            self.assertTrue(debug_sources_available(table, {0x1000, 0x1001}))
            self.assertFalse(debug_sources_available(table, {0x2000}))
            missing = {0x1002: ("/nonexistent/perf/source.c", 1)}
            self.assertFalse(debug_sources_available(missing, {0x1002}))


class TestSlowProbeAsm(unittest.TestCase):
    def test_exploration_seed_is_ignored_for_stack_insensitive_snippets(self):
        from perf.mca import _explore_asm_seed_key

        arch = get_arch()
        self.assertIsNone(_explore_asm_seed_key("mov eax, 42", None, arch, 7))
        self.assertEqual(_explore_asm_seed_key("push rbx\npop rbx", None, arch, 7), 7)
        self.assertEqual(_explore_asm_seed_key("mov eax, 42", "push rbx", arch, 7), 7)
        self.assertEqual(
            _explore_asm_seed_key(
                "mov eax, [rdi]",
                None,
                arch,
                7,
                data={"regs": {"rdi": arch._STACK_ADDR + 0x100}},
            ),
            7,
        )

    def test_teardown_snippet_is_explored(self):
        from perf.mca import explore_asm

        sols = explore_asm("mov eax, 42", teardown_asm="mov ebx, 7")
        self.assertTrue(sols)
        self.assertEqual([sol["branches"] for sol in sols], [0])
        state = sols[0]["state"]
        self.assertEqual(int(state.solver.eval(state.regs.ebx)), 7)

    def test_binary_teardown_is_explored(self):
        import angr

        from perf.mca import _explore_teardown

        proj = angr.load_shellcode(b"\x90\xc3", arch="x86_64", load_address=0x1000)
        state = proj.factory.blank_state(addr=0x1000)
        sols = _explore_teardown(proj, [state], {}, "mov ebx, 7", None)
        self.assertTrue(sols)
        found = sols[0]["state"]
        self.assertEqual(int(found.solver.eval(found.regs.ebx)), 7)

    def test_string_and_invalid_register_values_are_filtered(self):
        from perf.mca import explore_asm

        sols = explore_asm(
            "mov eax, 42",
            data={"regs": {"rax": "0x10", "rsi": "bad"}, "mem": {}},
        )
        self.assertTrue(sols)

    def test_invalid_assembly_returns_no_solutions(self):
        from perf.mca import explore_asm

        self.assertEqual(explore_asm("this is not assembly"), [])
        self.assertEqual(explore_asm(""), [])

    def test_stack_insensitive_snippet_skips_random_stack_store(self):

        from perf.arch import x86_64
        from perf.mca import explore_asm

        calls = []
        original = x86_64.map_stack

        def wrapper(state, *args, **kwargs):
            calls.append(kwargs.get("mode"))
            return original(state, *args, **kwargs)

        with patch.object(x86_64, "map_stack", side_effect=wrapper):
            self.assertTrue(explore_asm("mov eax, 42"))
            self.assertTrue(explore_asm("push rbx\npop rbx"))
        self.assertEqual(calls, ["zero", "random"])


class TestStaticTableAddrs(unittest.TestCase):
    ASM = (
        "lea rax, [rip + 0x20]\nmov rbx, [rip + 0x28]\njmp qword ptr [rip + 0x30]\nret"
    )
    BASE = 0x1000

    def _project(self):
        import angr

        arch = get_arch()
        return angr.load_shellcode(
            arch.assemble(self.ASM, self.BASE),
            arch=arch._ANGR_ARCH_NAME,
            load_address=self.BASE,
        )

    def _refs(self):

        arch = get_arch()
        md = arch.disassembler()
        md.detail = True
        out = {}
        for insn in md.disasm(arch.assemble(self.ASM, self.BASE), self.BASE):
            for ref in arch.mem_refs(insn):
                out[insn.mnemonic] = ref
        return out

    def _addrs(self, solutions):
        from perf.mca import _static_table_addrs

        return set(
            _static_table_addrs(
                self._project(),
                self.BASE,
                self.BASE + len(self.ASM),
                None,
                solutions=solutions,
            )
        )

    def test_only_recorded_data_is_kept(self):
        data, control = self._refs()["mov"], self._refs()["jmp"]
        sol = [{"data_addrs": {data}, "control_addrs": {control}}]
        self.assertEqual(self._addrs(sol), {data})

    def test_a_data_read_wins_over_a_control_flow_read(self):
        data, control = self._refs()["mov"], self._refs()["jmp"]
        sol = [{"data_addrs": {data, control}, "control_addrs": set()}]
        self.assertEqual(self._addrs(sol), {data, control})

    def test_nothing_recorded_keeps_nothing(self):
        self.assertEqual(self._addrs(None), set())
        self.assertEqual(
            self._addrs([{"data_addrs": set(), "control_addrs": set()}]), set()
        )

    def test_recorded_stats_split_data_from_control_flow(self):
        import angr

        from perf.mca import _recorded_stats, _track_branches, _track_mem_access

        arch = get_arch()
        blob = arch.assemble(self.ASM, self.BASE)
        end = self.BASE + len(blob)
        proj = angr.load_shellcode(
            blob, arch=arch._ANGR_ARCH_NAME, load_address=self.BASE
        )
        state = proj.factory.blank_state(addr=self.BASE)
        arch.map_stack(state)
        state.memory.store(self._refs()["jmp"], end.to_bytes(8, "little"))
        _track_mem_access(state)
        _track_branches(state)
        simgr = proj.factory.simgr(state)
        simgr.explore(find=[end])
        found = simgr.found + simgr.active + simgr.deadended
        self.assertTrue(found)
        data, control, branches = _recorded_stats(found[0])
        refs = self._refs()
        self.assertIn(refs["mov"], data)
        self.assertNotIn(refs["mov"], control)
        self.assertIn(refs["jmp"], control)
        self.assertNotIn(refs["jmp"], data)
        self.assertIn(end, branches)
        self.assertNotIn(refs["lea"], data | control)


class TestReservedAddressesUnit(unittest.TestCase):
    def test_reserved_addresses_come_from_relocations(self):
        from perf.mca import _reserved_addresses

        class _Obj:
            def relocated_addresses(self):
                return {0x1000, 0x2000}

        self.assertEqual(_reserved_addresses(_Obj()), {0x1000, 0x2000})

    def test_reserved_addresses_are_empty_when_unavailable(self):
        from perf.mca import _reserved_addresses

        class _Obj:
            def relocated_addresses(self):
                raise RuntimeError("no load")

        self.assertEqual(_reserved_addresses(_Obj()), set())
        self.assertEqual(_reserved_addresses(object()), set())


class TestAsmTextHelpers(unittest.TestCase):
    def test_left_align_asm_strips_indentation(self):
        from perf.bench import _left_align_asm

        self.assertEqual(_left_align_asm(""), "")
        self.assertEqual(_left_align_asm(None), "")
        self.assertEqual(
            _left_align_asm("  mov eax, 1\n    ret\n\n"),
            "mov eax, 1\nret\n\n",
        )

    def test_executed_bbl_addresses_are_deduplicated(self):
        from perf.mca import _executed_bbl_addrs

        history = SimpleNamespace(bbl_addrs=[0x1000, 0x1001, 0x1000, "bad"])
        solution = {"state": SimpleNamespace(history=history)}
        self.assertEqual(_executed_bbl_addrs([solution]), [0x1000, 0x1001])
        direct = SimpleNamespace(history=SimpleNamespace(bbl_addrs=[0x2000, 0x2000]))
        self.assertEqual(_executed_bbl_addrs([direct]), [0x2000])
        self.assertEqual(_executed_bbl_addrs([{}]), [])
        self.assertEqual(_executed_bbl_addrs([None]), [])
        broken = SimpleNamespace(
            history=SimpleNamespace(bbl_addrs=SimpleNamespace(__iter__=None))
        )
        self.assertEqual(_executed_bbl_addrs([broken]), [])

    def test_sub_intel_labels_replaces_known_addresses(self):
        from perf.mca import _sub_intel_labels

        self.assertEqual(_sub_intel_labels("0x1000", {0x1000: "loop"}), "loop")
        self.assertEqual(
            _sub_intel_labels("0x10, 0x1000", {0x1000: "loop"}),
            "0x10, loop",
        )
        self.assertEqual(_sub_intel_labels("0xzz", {0x1000: "loop"}), "0xzz")
        self.assertEqual(_sub_intel_labels(None, {}), "")


class TestMcaPure(unittest.TestCase):
    def test_source_event_names(self):
        from perf.mca import _source_event_names

        self.assertEqual(_source_event_names(["a", "source"]), ["source"])
        self.assertEqual(
            _source_event_names(["a", "source-debug", "source-decompile-c"]),
            ["source-debug", "source-decompile-c"],
        )
        self.assertEqual(_source_event_names([]), [])
        self.assertEqual(_source_event_names(None), [])

    def test_unmapped_fault(self):
        from perf.mca import _unmapped_fault

        self.assertTrue(_unmapped_fault(SimpleNamespace(error="unmapped addr")))
        self.assertTrue(_unmapped_fault(SimpleNamespace(error="non-readable")))
        self.assertTrue(_unmapped_fault(SimpleNamespace(error="non-writable")))
        self.assertTrue(_unmapped_fault("UNMAPPED thing"))
        self.assertFalse(_unmapped_fault(Exception("other")))
        self.assertFalse(_unmapped_fault(None))

    def test_solution_summary(self):
        from perf.mca import _solution_summary

        out = _solution_summary(
            [
                {"reg": {"rax": 1}, "branches": 2, "reads": [1], "writes": []},
                None,
                {},
            ]
        )
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0]["regs"], ["rax"])
        self.assertEqual(out[0]["branches"], 2)
        self.assertEqual(out[0]["reads"], 1)
        self.assertEqual(out[1]["regs"], [])

    def test_faulted_on_unmapped(self):
        from perf.mca import _faulted_on_unmapped

        self.assertTrue(
            _faulted_on_unmapped(
                SimpleNamespace(errored=[SimpleNamespace(error="unmapped addr")])
            )
        )
        self.assertFalse(_faulted_on_unmapped(SimpleNamespace(errored=[])))
        self.assertFalse(_faulted_on_unmapped(SimpleNamespace(errored=None)))
        self.assertFalse(_faulted_on_unmapped(SimpleNamespace()))

    def test_state_addr(self):
        from perf.mca import _state_addr

        class Bad:
            @property
            def addr(self):
                raise RuntimeError("no addr")

        self.assertEqual(_state_addr(SimpleNamespace(addr=0x1000)), 0x1000)
        self.assertIsNone(_state_addr(Bad()))
        self.assertIsNone(_state_addr(SimpleNamespace()))


class TestAssemblyEvents(unittest.TestCase):
    def test_default_is_intel(self):
        df = perf.analyze(target={"asm": "mov eax, 42"})
        self.assertEqual(df["assembly-intel"].tolist(), ["mov eax, 0x2a"])

    def test_att_event(self):
        df = perf.analyze(
            target={"asm": "mov eax, 42"},
            event=["assembly-att"],
        )
        self.assertEqual(df.columns.tolist(), ["assembly-att"])
        self.assertEqual(df["assembly-att"].tolist(), ["movl $0x2a, %eax"])

    def test_att_branch_is_labelled(self):
        df = perf.analyze(
            target={"asm": "mov eax, 1; jl 0x1000007; mov ebx, 2"},
            event=["assembly-att"],
        )
        self.assertIn("jl .L1000007", df["assembly-att"].tolist())

    def test_depth_event(self):
        df = perf.analyze(
            target={"asm": "nop; jmp 0x1000000; ret"},
            event=["depth"],
        )
        self.assertEqual(df["depth"].tolist(), [0, 1, 0])

    def test_depth_matches_assembly_syntaxes(self):
        df = perf.analyze(
            target={"asm": "nop; jmp 0x1000000; ret"},
            event=["depth", "assembly-intel", "assembly-att"],
        )
        self.assertEqual(df["depth"].tolist(), [0, 1, 0])
        self.assertEqual(df["assembly-intel"].tolist(), ["nop", "jmp .L1000000", "ret"])
        self.assertEqual(df["assembly-att"].tolist(), ["nop", "jmp .L1000000", "retq"])

    def test_assembly_indents_edges(self):
        from perf.mca import _assembly_indents

        self.assertEqual(_assembly_indents([]), [])
        self.assertEqual(_assembly_indents(None), [])

    def test_add_depth_edge_cases(self):
        from perf.mca import _add_depth

        self.assertIsNone(_add_depth(None, []))
        df = pd.DataFrame(
            {
                "address": [0x1000, "bad"],
                "assembly-intel": ["nop", "ret"],
            }
        )
        out = _add_depth(df, [])
        self.assertEqual(out["depth"].tolist(), [0, 0])
        self.assertEqual(out.columns.tolist(), ["address", "depth", "assembly-intel"])
        df = pd.DataFrame({"address": [0x1000], "depth": [9]})
        self.assertEqual(_add_depth(df, [])["depth"].tolist(), [0])
        df = pd.DataFrame({"assembly-intel": ["nop", "ret"]})
        self.assertEqual(_add_depth(df, [])["depth"].tolist(), [0, 0])

    def test_instruction_frame_renders_both_syntaxes(self):
        from perf.mca import _instruction_frame

        arch = get_arch()
        blob = arch.assemble("mov eax, 42", 0x1000)
        insns = list(arch.disassembler().disasm(blob, 0x1000))
        frame = _instruction_frame(insns, {})
        self.assertEqual(frame["assembly-intel"].tolist(), ["mov eax, 0x2a"])
        self.assertEqual(frame["assembly-att"].tolist(), ["movl $0x2a, %eax"])

    def test_cli_accepts_assembly_events(self):
        parser = cli._build_parser()
        for name in ("depth", "assembly-intel", "assembly-att"):
            with self.subTest(name=name):
                args = parser.parse_args(["a.out:main", "-e", name])
                self.assertEqual(args.event, [name])

    def test_cli_table_header_matches_syntax_event(self):
        for event, header in (
            ("assembly-intel", ".intel_syntax"),
            ("assembly-att", ".att_syntax"),
        ):
            with self.subTest(event=event):
                df = perf.analyze(target={"asm": "mov eax, 42"}, event=[event])
                text = cli.format_analyze_table(df)
                self.assertEqual(cli.table_to_df(text).columns.tolist(), [header])
                self.assertEqual(df.columns.tolist(), [event])

    def test_assembly_event_works_from_perfconfig(self):
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "analyze.perfconfig"
        path.write_text("[analyze]\nevent = assembly-att\n")
        parser = cli._build_parser()
        argv = cli.apply_perfconfig(parser, ["a.out:main"], config_path=str(path))
        args = cli.parse_target_args(parser, argv)
        self.assertEqual(args.event, ["assembly-att"])

    def test_asm_syntax_helper(self):
        arch = get_arch()

        self.assertEqual(arch.asm_syntax(), ".intel_syntax")
        self.assertEqual(arch.asm_syntax("intel"), ".intel_syntax")
        self.assertEqual(arch.asm_syntax("att"), ".att_syntax")
        self.assertEqual(arch.asm_syntax("ATT"), ".att_syntax")


class TestAnalyzeFrameHelpers(unittest.TestCase):
    def test_analysis_frame_helpers(self):
        from perf.mca import (
            is_analyze_frame,
            normalize_analyze_columns,
            prepare_analyze_frame,
        )

        self.assertTrue(is_analyze_frame(pd.DataFrame({"encoding": ["90"]})))
        self.assertTrue(is_analyze_frame(pd.DataFrame({"index": [0], "latency": [1]})))
        self.assertFalse(is_analyze_frame(pd.DataFrame({"cycles": [1.0]})))
        self.assertFalse(is_analyze_frame(pd.DataFrame({"index": [0]})))
        self.assertFalse(is_analyze_frame(None))
        table = pd.DataFrame({".intel_syntax": ["nop"]})
        normalized = normalize_analyze_columns(table)
        self.assertEqual(normalized.columns.tolist(), ["assembly-intel"])
        prepared = prepare_analyze_frame(
            pd.DataFrame({"name": ["x"], "index": [0]}), explicit=False
        )
        self.assertEqual(prepared.columns.tolist(), ["name", "index"])
        df = pd.DataFrame({"name": ["x"], "index": [0]})
        df.attrs["analyze_columns"] = ["index"]
        df.attrs["analyze_name"] = "label"
        trimmed = prepare_analyze_frame(df)
        self.assertEqual(trimmed.columns.tolist(), ["index"])
        explicit = prepare_analyze_frame(df, explicit=True)
        self.assertEqual(explicit.columns.tolist(), ["name", "index"])
        self.assertEqual(explicit["name"].tolist(), ["label"])

    def test_analysis_frame_helpers_cover_att_empty_meta_and_none_labels(self):
        from perf.mca import normalize_analyze_columns, prepare_analyze_frame

        att = normalize_analyze_columns(pd.DataFrame({".att_syntax": ["nop"]}))
        self.assertEqual(att.columns.tolist(), ["assembly-att"])
        both = pd.DataFrame({".intel_syntax": ["nop"], "assembly-intel": ["ret"]})
        self.assertEqual(
            normalize_analyze_columns(both).columns.tolist(),
            [".intel_syntax", "assembly-intel"],
        )
        labeled = pd.DataFrame({"file": ["old"], "index": [0]})
        labeled.attrs["analyze_file"] = "new.out"
        self.assertEqual(prepare_analyze_frame(labeled)["file"].tolist(), ["new.out"])
        df = pd.DataFrame({"name": ["x"], "file": ["a.out"], "index": [0]})
        df.attrs["analyze_columns"] = []
        df.attrs["analyze_name"] = None
        df.attrs["analyze_file"] = None
        prepared = prepare_analyze_frame(df)
        self.assertEqual(prepared.columns.tolist(), ["name", "file", "index"])
        self.assertEqual(prepared["name"].tolist(), ["x"])
        self.assertEqual(prepared["file"].tolist(), ["a.out"])

    def test_format_analyze_table_formats_state_columns(self):
        from perf.mca import format_analyze_table

        df = pd.DataFrame(
            {
                "index": [0, 1, 2],
                "data.rdi": [[1, 2], [3], None],
                "assembly-intel": ["mov", "add", "ret"],
            }
        )
        text = format_analyze_table(df)
        self.assertIn("[1, 2]", text)
        self.assertNotIn("[[1, 2]]", text)
        self.assertNotIn("[]", text)
        analyzed = perf.analyze(
            target={"asm": "mov rax, rdi"},
            data={"regs": {"rdi": 15}},
            event=["assembly-intel", "data*"],
        )
        rendered = format_analyze_table(analyzed)
        self.assertIn("[15]", rendered)
        self.assertNotIn("[[15]]", rendered)
        self.assertEqual(format_analyze_table(None), "")
        self.assertEqual(format_analyze_table(pd.DataFrame(index=[0])), "")


class TestAnalyzeInputsParam(unittest.TestCase):
    def test_inputs_param_exists_and_defaults(self):

        from perf.mca import analyze

        sig = inspect.signature(analyze)
        self.assertIn("inputs", sig.parameters)
        self.assertNotIn("args", sig.parameters)
        self.assertIsNone(sig.parameters["inputs"].default)


class TestMcaCaches(unittest.TestCase):
    def test_solution_key_content_based(self):

        mca_mod._models_cached.cache_clear()
        sols = [{"a": 1}, {"b": 2}]
        with patch.object(mca_mod, "solve", return_value=[{"m": 1}]) as mock_solve:
            out1 = mca_mod._models_cached(sols, {}, mca_mod.get_arch())
            out2 = mca_mod._models_cached(sols, {}, mca_mod.get_arch())
            self.assertEqual(mock_solve.call_count, 1)
            self.assertEqual(out1, out2)

    def test_cache_keeps_everything(self):

        mca_mod._explore_cached.cache_clear()
        mca_mod._explore_cached("k1", lambda: "v1")
        mca_mod._explore_cached("k2", lambda: "v2")
        mca_mod._explore_cached("k3", lambda: "v3")
        self.assertEqual(mca_mod._explore_cached.cache_info().currsize, 3)
        mca_mod._explore_cached.cache_clear()


if __name__ == "__main__":
    unittest.main()


class TestMcAAuditRegressions(unittest.TestCase):
    def test_models_cached_keeps_every_solution(self):

        mca_mod._models_cached.cache_clear()
        solutions = [{"n": i} for i in range(7)]
        with patch.object(
            mca_mod,
            "solve",
            side_effect=lambda sols, **kw: [{"n": s["n"]} for s in sols],
        ) as solve:
            out = mca_mod._models_cached(solutions, None, None)
        self.assertEqual(len(out), 7)
        self.assertEqual(len(solve.call_args.args[0]), 7)
        mca_mod._models_cached.cache_clear()

    def test_map_state_mem_pages_stores_64bit_and_maps_crossing_page(self):
        from angr import claripy

        from perf.mca import _map_state_mem_pages

        state = Mock()
        state.arch.memory_endness = "Iend_LE"
        _map_state_mem_pages(state, {"0xff9": 1})
        pages = [call.args[0] for call in state.memory.map_region.call_args_list]
        self.assertEqual(pages, [0x0, 0x1000])
        store = state.memory.store.call_args
        self.assertEqual(store.kwargs["size"], 8)
        self.assertIsInstance(store.args[1], claripy.ast.BV)
        self.assertEqual(store.args[1].size(), 64)

    def test_explore_asm_bytes_keeps_memory_base_registers(self):
        from perf.arch import x86_64 as arch
        from perf.mca import explore_asm

        raw = bytes(arch.assemble("mov rax, [rdi]", arch._SETUP_BASE))
        records = explore_asm(raw, pin=False, stack_mode="zero", timeout=2)
        self.assertTrue(records)
        regs = records[0].get("reg") or {}
        self.assertTrue(any("rdi" in str(name) for name in regs))

    def test_explore_asm_step_budget_completion(self):
        from perf.mca import explore_asm

        meta = {}
        records = explore_asm(
            "mov eax, 1", steps=1, pin=False, stack_mode="zero", meta=meta, timeout=2
        )
        self.assertTrue(records)
        self.assertTrue(meta["complete"])
        self.assertEqual(meta["exhausted"], [])
        self.assertEqual(meta["hint"], "")

        meta = {}
        explore_asm(
            "test rdi, rdi; jz 0x100000a; mov eax, 1; ret",
            steps=1,
            pin=False,
            stack_mode="zero",
            meta=meta,
            timeout=2,
        )
        self.assertFalse(meta["complete"])
        self.assertEqual(meta["exhausted"], ["steps"])
        self.assertEqual(meta["budget"]["steps"], 1)
        self.assertIn("increase backend.explore.steps from 1", meta["hint"])
        self.assertIn("concretize", meta["hint"])

    def test_explore_asm_explicit_values_concretize_and_limit_paths(self):
        from perf.mca import explore_asm

        meta = {}
        records = explore_asm(
            "mov eax, edi; ret",
            data={"regs": {"rdi": 1}},
            pin=False,
            stack_mode="zero",
            meta=meta,
            timeout=2,
        )
        self.assertEqual(len(records), 1)
        self.assertTrue(meta["complete"])
        self.assertEqual(len(meta["states"]), 1)
        state = records[0]["state"]
        self.assertFalse(state.solver.symbolic(state.registers.load("rdi")))

        code = "mov eax, 0\nloop:\ndec rdi\nadd eax, 1\ntest rdi, rdi\njnz loop\nret"
        meta = {}
        records = explore_asm(
            code,
            data={"regs": {"rdi": 3}},
            pin=False,
            stack_mode="zero",
            meta=meta,
            timeout=2,
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(len(meta["states"]), 1)
        self.assertTrue(meta["complete"])
        self.assertEqual(records[0]["branches"], 0)

        code = (
            "mov eax, [rdi]; cmp eax, 7; je hit; mov eax, 1; ret; hit: mov eax, 2; ret"
        )
        addr = 0x4200000000
        meta = {}
        records = explore_asm(
            code,
            data={"regs": {"rdi": addr}, "mem": {hex(addr): 7}},
            pin=False,
            stack_mode="zero",
            meta=meta,
            timeout=2,
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(len(meta["states"]), 1)
        self.assertTrue(meta["complete"])
        self.assertEqual(records[0]["branches"], 0)
        state = records[0]["state"]
        self.assertFalse(state.solver.symbolic(state.registers.load("rdi")))
        self.assertFalse(state.solver.symbolic(state.memory.load(addr, 8)))

    def test_explicit_data_limits_branch_tree_states_and_branches(self):
        from perf.mca import explore_asm

        code = (
            "cmp rdi, 1; je one; cmp rdi, 2; je two; mov eax, 3; ret; "
            "one: mov eax, 1; ret; two: mov eax, 2; ret"
        )
        for value in (1, 2, 3):
            with self.subTest(value=value):
                meta = {}
                records = explore_asm(
                    code,
                    data={"regs": {"rdi": value}},
                    pin=False,
                    stack_mode="zero",
                    meta=meta,
                    timeout=2,
                )
                self.assertEqual(len(records), 1)
                self.assertEqual(len(meta["states"]), 1)
                self.assertTrue(meta["complete"])
                self.assertEqual(records[0]["branches"], 0)

    def test_concretize_explicit_regs_handles_vectors_lists_and_failures(self):
        from angr import claripy

        from perf.mca import _concretize_explicit_regs

        arch = get_arch()
        syms = {
            "rdi": claripy.BVS("rdi", 64),
            "zmm0": claripy.BVS("zmm0", 512),
        }
        state = Mock()
        state.solver.add = Mock()
        state.registers.store = Mock()
        _concretize_explicit_regs(
            state,
            arch,
            syms,
            {"rdi": 1, "zmm0": [1, 2]},
        )
        self.assertEqual(state.solver.add.call_count, 1)
        name, bvv = state.registers.store.call_args.args
        self.assertEqual(name, "rdi")
        self.assertEqual(bvv.args[0], 1)
        self.assertEqual(bvv.size(), 64)

        state = Mock()
        state.solver.add.side_effect = RuntimeError("unsat")
        state.registers.store = Mock()
        _concretize_explicit_regs(state, arch, syms, {"rdi": 1, "zmm0": 2})
        state.registers.store.assert_not_called()

        state = Mock()
        state.solver.add = Mock()
        state.registers.store.side_effect = RuntimeError("boom")
        _concretize_explicit_regs(state, arch, syms, {"zmm0": 2})
        state.solver.add.assert_called_once()
        self.assertEqual(state.registers.store.call_count, 1)

    def test_explicit_memory_values_limit_paths_and_states(self):
        from perf.mca import explore_asm

        code = (
            "mov eax, [rdi]; cmp eax, 7; je hit; mov eax, 1; ret; hit: mov eax, 2; ret"
        )
        addr = 0x4200000000
        for value, expected in ((0, 1), (7, 2), (8, 1)):
            with self.subTest(value=value):
                meta = {}
                records = explore_asm(
                    code,
                    data={"regs": {"rdi": addr}, "mem": {hex(addr): value}},
                    pin=False,
                    stack_mode="zero",
                    meta=meta,
                    timeout=2,
                    steps=2,
                    states=1,
                    branches=1,
                )
                self.assertEqual(len(records), 1)
                self.assertEqual(len(meta["states"]), 1)
                self.assertTrue(meta["complete"])
                self.assertEqual(records[0]["branches"], 0)
                state = records[0]["state"]
                self.assertFalse(state.solver.symbolic(state.memory.load(addr, 8)))
                self.assertEqual(
                    state.solver.eval(state.registers.load("rax")), expected
                )

    def test_explicit_memory_loop_limits_states_and_branches(self):
        from perf.mca import explore_asm

        code = "mov rcx, [rdi]; loop: dec rcx; jnz loop; ret"
        addr = 0x4200000000
        for count in (1, 2, 4):
            with self.subTest(count=count):
                meta = {}
                records = explore_asm(
                    code,
                    data={"regs": {"rdi": addr}, "mem": {hex(addr): count}},
                    pin=False,
                    stack_mode="zero",
                    meta=meta,
                    timeout=2,
                )
                self.assertEqual(len(records), 1)
                self.assertEqual(len(meta["states"]), 1)
                self.assertTrue(meta["complete"])
                self.assertEqual(records[0]["branches"], 0)
                state = records[0]["state"]
                self.assertFalse(state.solver.symbolic(state.memory.load(addr, 8)))
                self.assertEqual(state.solver.eval(state.registers.load("rcx")), 0)

    def test_explicit_register_and_memory_combination_limits_paths(self):
        from perf.mca import explore_asm

        code = (
            "mov eax, [rdi]; add eax, esi; cmp eax, 12; je match; "
            "mov eax, 0; ret; match: mov eax, 1; ret"
        )
        addr = 0x4200000000
        meta = {}
        records = explore_asm(
            code,
            data={
                "regs": {"rdi": addr, "rsi": 5},
                "mem": {hex(addr): 7},
            },
            pin=False,
            stack_mode="zero",
            meta=meta,
            timeout=2,
            steps=2,
            states=1,
            branches=1,
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(len(meta["states"]), 1)
        self.assertTrue(meta["complete"])
        self.assertEqual(records[0]["branches"], 0)
        state = records[0]["state"]
        self.assertFalse(state.solver.symbolic(state.memory.load(addr, 8)))
        self.assertEqual(state.solver.eval(state.registers.load("rax")), 1)

    def test_faulted_on_unmapped_handles_non_readable(self):
        from perf.mca import _faulted_on_unmapped

        self.assertTrue(
            _faulted_on_unmapped(
                SimpleNamespace(errored=[SimpleNamespace(error="non-readable")])
            )
        )


class TestMcAApiConsistency(unittest.TestCase):
    def test_analyze_accepts_nested_event_groups(self):
        df = perf.analyze(
            target={"asm": "nop"},
            event=[["assembly-intel"], ["assembly-att"]],
        )
        self.assertEqual(df.columns.tolist(), ["assembly-intel", "assembly-att"])

    def test_explore_asm_does_not_mutate_config(self):
        from perf.mca import explore_asm

        config = {"backend": {"explore": {"time_budget": "5"}}}
        records = explore_asm(
            "nop", config=config, pin=False, stack_mode="zero", timeout=2
        )
        self.assertTrue(records)
        self.assertEqual(config, {"backend": {"explore": {"time_budget": "5"}}})

    def test_prove_does_not_mutate_config(self):
        config = {"backend": {"explore": {"time_budget": "5", "steps": "1"}}}
        result = mca_mod.prove("nop", "nop", config=config)
        self.assertTrue(result)
        self.assertEqual(
            config,
            {"backend": {"explore": {"time_budget": "5", "steps": "1"}}},
        )


class _IfuncLoader:
    def __init__(self, blob, executable_from=0x500000, segment=True):
        self.main_object = SimpleNamespace(
            max_addr=0x1100,
            mapped_base=0x400000,
            binary=object(),
            find_segment_containing=self._find_segment,
        )
        self.memory = SimpleNamespace(load=lambda addr, size: blob[:size])
        self._executable_from = executable_from
        self._segment = segment

    def _find_segment(self, addr):
        if not self._segment:
            return None
        return SimpleNamespace(
            vaddr=0x1000,
            memsize=0x100,
            is_executable=addr >= self._executable_from,
        )


def _ifunc_project(blob=b"", executable_from=0x500000, segment=True):
    return SimpleNamespace(
        loader=_IfuncLoader(blob, executable_from=executable_from, segment=segment)
    )


class _IfuncState:
    def __init__(self, value):
        self.regs = SimpleNamespace(rax=value)
        self.solver = self

    def symbolic(self, value):
        return value is None

    def eval(self, value):
        return value


class TestIfuncHelpers(unittest.TestCase):
    def test_ifunc_end_covers_padding_and_targets(self):
        from perf.arch import x86_64

        with patch.object(mca_mod, "get_arch", lambda project=None: x86_64):
            self.assertEqual(
                mca_mod._ifunc_end(
                    _ifunc_project(b"\x90" * 8 + b"\xc3" + b"\x90" * 8 + b"\x31\xc0"),
                    0x1000,
                ),
                0x1009,
            )
            self.assertEqual(
                mca_mod._ifunc_end(
                    _ifunc_project(
                        b"\x90" * 8 + b"\xc3" + b"\x00\x00" * 4 + b"\x31\xc0"
                    ),
                    0x1000,
                ),
                0x1009,
            )
            self.assertEqual(
                mca_mod._ifunc_end(
                    _ifunc_project(b"\xeb\x0a" + b"\xc3" + b"\x90" * 9 + b"\x31\xc0"),
                    0x1000,
                ),
                0x1003,
            )
            self.assertEqual(
                mca_mod._ifunc_end(_ifunc_project(b"\x90\x90\x90"), 0x1000),
                0x1100,
            )
            self.assertEqual(
                mca_mod._ifunc_end(
                    _ifunc_project(
                        b"\x90" * 8 + b"\xc3" + b"\x90" * 8,
                        segment=False,
                    ),
                    0x1000,
                ),
                0x1009,
            )

    def test_ifunc_impl_cached_paths(self):
        mca_mod._ifunc_impl_cached.cache_clear()
        self.addCleanup(mca_mod._ifunc_impl_cached.cache_clear)
        project = _ifunc_project(b"\xc3" + b"\x90" * 8)
        with (
            patch.object(
                mca_mod, "host_symbol_offset", return_value=0x100000
            ) as symbol,
            patch.object(mca_mod, "_ifunc_end", return_value=0x600000),
        ):
            first = mca_mod._ifunc_impl_cached(
                project, "offset", "label", 0x400000, 0x400100, {}, {}, None, 0, 16
            )
            second = mca_mod._ifunc_impl_cached(
                project, "offset", "label", 0x400000, 0x400100, {}, {}, None, 0, 16
            )
        self.assertEqual(first, (0x500000, 0x600000))
        self.assertEqual(second, first)
        self.assertEqual(symbol.call_count, 1)

        solutions = [
            {"state": None},
            {"state": _IfuncState(None)},
            {"state": _IfuncState(0x400100)},
            {"state": _IfuncState(0x500001)},
        ]
        with (
            patch.object(
                mca_mod, "host_symbol_offset", side_effect=RuntimeError("bad")
            ),
            patch.object(mca_mod, "_explore_target", return_value=solutions),
            patch.object(mca_mod, "_ifunc_end", return_value=0x500020),
        ):
            resolved = mca_mod._ifunc_impl_cached(
                project, "explore", "label2", 0x400000, 0x400100, {}, {}, None, 0, 16
            )
        self.assertEqual(resolved, (0x500001, 0x500020))

        with (
            patch.object(mca_mod, "host_symbol_offset", return_value=None),
            patch.object(mca_mod, "_explore_target", return_value=[]),
        ):
            unresolved = mca_mod._ifunc_impl_cached(
                project, "empty", "label3", 0x400000, 0x400100, {}, {}, None, 0, 16
            )
        self.assertIsNone(unresolved)

    def test_combo_and_range_helpers(self):
        combos = [{"a": 1, "b": 2}, {"a": 1, "b": 2}, {"a": 2, "b": 2}]
        self.assertEqual(mca_mod._dedupe_combos([], ["a"]), [])
        self.assertEqual(mca_mod._dedupe_combos(combos, []), combos)
        self.assertEqual(mca_mod._dedupe_combos(combos, ["b"]), combos)
        self.assertEqual(mca_mod._dedupe_combos(combos, ["a"]), [{"a": 1, "b": 2}])
        self.assertEqual(mca_mod._setup_ranges(None), ())
        self.assertEqual(len(mca_mod._setup_ranges("nop")), 1)
        self.assertEqual(mca_mod._setup_ranges("not valid ???"), ())
        project = SimpleNamespace(
            loader=SimpleNamespace(
                main_object=SimpleNamespace(min_addr=0x100, max_addr=0x200)
            )
        )
        self.assertEqual(
            mca_mod._target_ranges(project, [(0x300, 0x10), ("bad", 1), (0x400, 0)]),
            [(0x100, 0x200), (0x300, 0x310)],
        )
        self.assertEqual(
            mca_mod._target_ranges(SimpleNamespace(), [(0x10, 4)]), [(0x10, 0x14)]
        )
        branch = {
            "mem": {
                0x1000: "predictable",
                "bad": "predictable",
                0x2000: "unpredictable",
            }
        }
        self.assertEqual(mca_mod._pinned_branch_addrs(branch), {0x1000})
        accesses = []
        index = {}
        mca_mod._collapse_access(accesses, index, 0x10, "bad", 1)
        mca_mod._collapse_access(accesses, index, 0x10, 4, 0x12345678)
        mca_mod._collapse_access(accesses, index, 0x10, 2, 0xFF)
        mca_mod._collapse_access(accesses, index, 0x10, 1, 0xFF, last=True)
        mca_mod._collapse_access(accesses, index, 0x20, 2, 0x1FF)
        self.assertEqual(accesses, [(0x10, 1, 0xFF), (0x20, 2, 0x1FF)])
        state = SimpleNamespace(globals={"branches": 5})
        self.assertTrue(mca_mod._is_over_budget(state, 2))
        self.assertFalse(mca_mod._is_over_budget(state, None))
        self.assertFalse(mca_mod._is_over_budget(state, "bad"))
        self.assertFalse(mca_mod._is_over_budget(SimpleNamespace(), 2))
        self.assertEqual(mca_mod._state_addr(SimpleNamespace(addr=0x100)), 0x100)
        self.assertIsNone(mca_mod._state_addr(SimpleNamespace(addr="bad")))


class TestMcaHelperFallbacks(unittest.TestCase):
    def test_proof_result_dict_semantics(self):
        self.assertEqual(
            mca_mod.ProofResult({"equivalent": True}), {"equivalent": True}
        )
        self.assertTrue(mca_mod.ProofResult({"a": 1}) != {"a": 2})
        self.assertFalse(mca_mod.ProofResult({"a": 1}) != {"a": 1})
        self.assertEqual(mca_mod.ProofResult({"equivalent": True}), True)
        self.assertFalse(mca_mod.ProofResult({}))
        result = mca_mod.ProofResult({"equivalent": True, "status": "proved"})
        self.assertTrue(result.equivalent)
        with self.assertRaises(AttributeError):
            _ = result.missing
        self.assertIn("proved", repr(result))

    def test_module_lazy_attributes_and_wrappers(self):
        self.assertEqual(mca_mod._stack_size({"stack": {"size": 4096}}), 4096)
        self.assertEqual(mca_mod._stack_align({"stack": {"align": 32}}), 32)
        cache_id = mca_mod._project_cache_id("prog", {"stack": {"size": 4096}})
        self.assertIsInstance(cache_id, tuple)
        with self.assertRaises(AttributeError):
            mca_mod.__getattr__("no_such_attribute_xyz")

    def test_merge_analyze_config_and_uops_target(self):
        with self.assertRaisesRegex(ValueError, "config must be a dict"):
            mca_mod._merge_analyze_config("x")
        merged = mca_mod._merge_analyze_config({"mode": "disassemble"})
        self.assertEqual(merged["mode"], "disassemble")
        self.assertIsNone(mca_mod._uops_target("x"))
        self.assertIsNone(mca_mod._uops_target({"arch": []}))
        self.assertIsNone(mca_mod._uops_target({"arch": "  "}))
        self.assertIsNone(mca_mod._uops_target({"arch": None}))
        self.assertEqual(mca_mod._uops_target({"arch": ["x86_64", "y"]}), "x86_64")
        self.assertEqual(mca_mod._uops_target({"arch": "x86_64"}), "x86_64")

    def test_analyze_mode_perfconfig_fallback(self):
        with (
            patch.object(mca_mod._bench, "_merge_config", return_value={}),
            patch.object(mca_mod._cfg, "perfconfig_value", return_value="auto"),
        ):
            self.assertEqual(mca_mod._analyze_mode({"anything": 1}), "auto")
        with (
            patch.object(mca_mod._bench, "_merge_config", return_value={}),
            patch.object(mca_mod._cfg, "perfconfig_value", return_value="bogus"),
        ):
            with self.assertRaisesRegex(ValueError, "unknown analyze mode"):
                mca_mod._analyze_mode({"anything": 1})

    def test_event_groups_fields_and_field_columns(self):
        self.assertEqual(mca_mod._event_groups(""), [])
        self.assertEqual(mca_mod._event_groups(["", "cycles"]), [["cycles"]])
        self.assertTrue(mca_mod._fields_requested(["field-*"]))
        self.assertTrue(mca_mod._fields_requested(["field-name"]))
        self.assertFalse(mca_mod._fields_requested(["field-zzz*"]))
        self.assertFalse(mca_mod._fields_requested(["cycles"]))
        frame = pd.DataFrame({"address": [0x1001], "x": [1]})
        insns = [
            SimpleNamespace(address="bogus"),
            SimpleNamespace(address=0x1001),
        ]
        rows = [(None, None, None), ("field", 2, 4)]
        out = mca_mod._add_field_columns(frame, insns, rows)
        self.assertEqual(out["field-name"].tolist(), ["field"])
        self.assertEqual(out["field-offset"].tolist(), [2])
        empty = mca_mod._add_field_columns(pd.DataFrame({"x": []}), [], [])
        self.assertIn("field-name", empty.columns)

    def test_add_depth_bad_addresses(self):
        frame = pd.DataFrame({"address": ["bogus", 0x1000000]})
        out = mca_mod._add_depth(frame, [])
        self.assertEqual(out["depth"].tolist(), [0, 0])
        self.assertEqual(mca_mod._add_depth("not-a-frame", []), "not-a-frame")

    def test_timeout_and_deadline_forms(self):
        self.assertEqual(mca_mod._resolve_timeout(timeout=2.5), 2.5)
        for bad in (True, "bogus", -1, float("nan")):
            with self.subTest(timeout=bad):
                self.assertGreater(mca_mod._resolve_timeout(timeout=bad), 0)
        self.assertEqual(mca_mod._explore_deadline(deadline=123.0), 123.0)
        self.assertIsNone(mca_mod._explore_deadline(timeout=0))
        self.assertIsNone(mca_mod._explore_deadline())

    def test_target_ranges_and_collapse_guards(self):
        project = SimpleNamespace(
            loader=SimpleNamespace(
                main_object=SimpleNamespace(min_addr="bogus", max_addr=0x200)
            )
        )
        ranges = mca_mod._target_ranges(
            project, [("bad", 1), (0x300, "bad"), (0x400, 0), (0x300, 0x10)]
        )
        self.assertEqual(ranges, [(0x300, 0x310)])
        accesses = []
        index = {}
        mca_mod._collapse_access(accesses, index, 0x10, 0, 1)
        mca_mod._collapse_access(accesses, index, 0x10, -4, 1)
        self.assertEqual(accesses, [])
        self.assertTrue(mca_mod._terminal(SimpleNamespace(addr="bad"), set(), ()))
        self.assertFalse(mca_mod._terminal(SimpleNamespace(addr=5), set(), ((0, 10),)))
        self.assertTrue(mca_mod._terminal(SimpleNamespace(addr=50), set(), ((0, 10),)))
        with patch.object(mca_mod, "_state_branch_count", side_effect=TypeError("x")):
            self.assertFalse(mca_mod._is_over_budget(SimpleNamespace(), 2))
            self.assertTrue(mca_mod._prove_branchy([object()]))

    def test_solution_key_and_cache_fallbacks(self):
        with patch.object(mca_mod, "_stable", side_effect=RuntimeError("x")):
            self.assertEqual(
                mca_mod._solution_key({"state": SimpleNamespace(addr=5)}),
                ("state", 5),
            )
            self.assertEqual(mca_mod._solution_key({"a": 1}), ("repr", "{'a': 1}"))
        self.assertEqual(mca_mod._explore_cached([], lambda: 42), 42)
        self.assertEqual(mca_mod._explore_cached(("k", 1), lambda: 43), 43)

        class BadLen:
            def __len__(self):
                raise TypeError("x")

            def __iter__(self):
                return iter([])

        self.assertEqual(mca_mod._models_cached(BadLen(), None, None), [])

        class EvilArch:
            @property
            def _ANGR_ARCH_NAME(self):  # pylint: disable=invalid-name
                raise RuntimeError("x")

            def __repr__(self):
                return "EvilArch()"

        self.assertEqual(mca_mod._models_cached([], None, EvilArch()), [])

    def test_warn_exploration_message(self):
        buf = io.StringIO()
        with patch("sys.stderr", buf):
            mca_mod._warn_exploration("target", ValueError("boom"))
        self.assertIn("cannot explore 'target': boom", buf.getvalue())
        self.assertIn("unconstrained inputs", buf.getvalue())

    def test_data_touches_stack_colon_and_bad_values(self):
        arch = mca_mod.get_arch()
        stack = int(getattr(arch, "_STACK_ADDR"))
        self.assertTrue(
            mca_mod._data_touches_stack({"mem": {f"0x{stack:x}:": 1}}, arch)
        )
        self.assertFalse(mca_mod._data_touches_stack({"regs": {"rax": "bogus"}}, arch))
        self.assertFalse(mca_mod._data_touches_stack({}, arch))
        self.assertIsNone(mca_mod._explore_asm_seed_key("nop", None, arch, None))

    def test_static_snippet_features_fallbacks(self):
        self.assertIsNone(mca_mod._static_snippet_features(""))
        self.assertIsNone(mca_mod._static_snippet_features("not valid ???"))
        self.assertEqual(
            mca_mod._static_snippet_features("nop", setup=["nop"]),
            {"branches": False, "memory": False},
        )
        prune_raises = SimpleNamespace(
            normalize_asm=lambda code: code,
            assemble=lambda code, base: b"\x90",
            prune_features=lambda blob, base: (_ for _ in ()).throw(RuntimeError("x")),
            _SETUP_BASE=0,
        )
        with patch.object(mca_mod, "get_arch", return_value=prune_raises):
            self.assertIsNone(mca_mod._static_snippet_features("nop"))
        empty_blob = SimpleNamespace(
            normalize_asm=lambda code: code,
            assemble=lambda code, base: b"",
            prune_features=lambda blob, base: {"branches": True},
            _SETUP_BASE=0,
        )
        with patch.object(mca_mod, "get_arch", return_value=empty_blob):
            self.assertIsNone(mca_mod._static_snippet_features("nop"))

    def test_setup_asm_for_skips_empty_names(self):
        arch = mca_mod.get_arch()
        self.assertIsNone(mca_mod._setup_asm_for(None, None, arch, None))
        self.assertIsNone(mca_mod._setup_asm_for(None, None, arch, ["", None]))

    def test_prune_for_target_debug_paths(self):
        combos = [
            {"func": {"order": "original"}, "branch": "predictable"},
            {"func": {"order": "random"}, "branch": "predictable"},
        ]
        pruned = mca_mod._prune_for_target(None, None, "nop", combos, None, debug=True)
        self.assertEqual(len(pruned), 1)
        branch_combos = [{"branch": "predictable"}, {"branch": "unpredictable"}]
        pruned = mca_mod._prune_for_target(
            None, None, "nop", branch_combos, None, debug=True
        )
        self.assertEqual(len(pruned), 1)
        modes = [{"mode": "latency"}, {"mode": "throughput"}]
        self.assertEqual(
            mca_mod._prune_for_target(None, None, "nop", modes, None, debug=True),
            modes,
        )
        with patch.object(
            mca_mod, "_target_features", side_effect=RuntimeError("boom")
        ):
            self.assertEqual(
                mca_mod._prune_for_target(
                    "prog", "main", None, branch_combos, None, debug=True
                ),
                branch_combos,
            )

    def test_budget_helpers(self):
        self.assertEqual(mca_mod._fmt_explore_value("time_budget", "bogus"), "bogus")
        self.assertEqual(mca_mod._fmt_explore_value("time_budget", 2.5), "2.5")
        self.assertEqual(mca_mod._fmt_explore_value("time_budget", 2.0), "2")
        hint = mca_mod._explore_budget_hint(("bogus", "steps", "steps"), {"steps": 10})
        self.assertIn("backend.explore.steps from 10", hint)
        budget, exhausted = mca_mod._budgets_from_metas(
            [
                None,
                {"budget": {"steps": 9, "exhausted": ["states"]}},
                {"exhausted": ["branches", "bogus"]},
            ],
            {"steps": 1},
        )
        self.assertEqual(budget["steps"], 9)
        self.assertEqual(exhausted, ["states", "branches"])
        simgr = SimpleNamespace(_perf_explore_budget={"steps": 1})
        self.assertEqual(mca_mod._simgr_budget(simgr), {"steps": 1})
        self.assertEqual(mca_mod._simgr_budget(SimpleNamespace()), {})

    def test_explore_status_and_debug_with_broken_simgr(self):
        class EvilList(list):
            def __len__(self):
                raise RuntimeError("x")

        simgr = SimpleNamespace(
            stashes={"active": EvilList([1]), "weird": 2}, found=[1]
        )
        status = mca_mod._explore_status(simgr)
        self.assertEqual(status["active"], 0)
        self.assertEqual(status["weird"], 0)
        self.assertEqual(status["found"], 1)

        class RaisingProps:
            @property
            def active(self):
                raise RuntimeError("x")

            @property
            def errored(self):
                raise RuntimeError("x")

        self.assertEqual(mca_mod._explore_status(RaisingProps())["active"], 0)
        logged = []
        with patch.object(mca_mod, "_debug_log", logged.append):
            mca_mod._debug_explore(
                RaisingProps(),
                steps_used=1,
                total_steps=2,
                max_states=3,
                max_branches=4,
                timeout=5,
                exhausted=("steps",),
            )
            mca_mod._debug_explore(
                SimpleNamespace(
                    stashes={
                        "extra-stash": [1, 2],
                        "active": [],
                        "found": [],
                        "deadended": [],
                        "pruned": [],
                        "unsat": [],
                        "unconstrained": [],
                        "errored": [],
                    },
                    active=[],
                    found=[],
                    deadended=[],
                    pruned=[],
                    unsat=[],
                    unconstrained=[],
                    errored=[],
                ),
                steps_used=0,
                total_steps=0,
                max_states=0,
                max_branches=0,
                timeout="x",
            )
        self.assertTrue(any("extra-stash 2" in line for line in logged))


class _FakeSimgr:
    def __init__(self, active):
        self.active = list(active)
        self.found = []
        self.pruned = []
        self.deadended = []
        self.errored = []
        self.unsat = []
        self.unconstrained = []
        self.stashes = {"active": self.active, "found": self.found}
        self.steps = 0

    def move(self, from_stash, to_stash, filter_func=None):
        source = getattr(self, from_stash)
        target = getattr(self, to_stash)
        keep = []
        for state in source:
            if filter_func is not None and filter_func(state):
                target.append(state)
            else:
                keep.append(state)
        setattr(self, from_stash, keep)
        setattr(self, to_stash, target)
        self.stashes[from_stash] = keep
        self.stashes[to_stash] = target

    def step(self):
        self.steps += 1
        if self.active:
            self.active.pop(0)


class TestExploreStatesImplFallbacks(unittest.TestCase):
    def _project(self, simgr):
        return SimpleNamespace(factory=SimpleNamespace(simgr=lambda state: simgr))

    def test_bogus_budget_values_fall_back_to_config(self):
        state = SimpleNamespace(addr=0x1000, globals={})
        simgr = _FakeSimgr([state])
        result = mca_mod._explore_states_impl(
            self._project(simgr),
            state,
            [],
            timeout="bogus",
            steps="bogus",
            states="bogus",
            branches="bogus",
        )
        self.assertEqual(result._perf_explore_budget["time_budget"], 30.0)
        self.assertIn(state, result.found)

    def test_branch_budget_prunes_states(self):
        state = SimpleNamespace(addr=0x1000, globals={"branches": 5}, history=None)
        simgr = _FakeSimgr([state])
        result = mca_mod._explore_states_impl(
            self._project(simgr),
            state,
            [],
            timeout=0,
            steps=100,
            states=100,
            branches=2,
        )
        self.assertEqual(result._perf_explore_budget["exhausted"], ["branches"])
        self.assertIn(state, result.pruned)

    def test_state_and_step_limits_stop_exploration(self):
        state = SimpleNamespace(addr=0x1000, globals={})

        class StuckSimgr(_FakeSimgr):
            def step(self):
                self.steps += 1

        simgr = StuckSimgr([state, state])
        result = mca_mod._explore_states_impl(
            self._project(simgr),
            state,
            [0x9999],
            world=((0, 0x2000),),
            timeout=0,
            steps=100,
            states=1,
            branches=100,
        )
        self.assertEqual(simgr.steps, 0)
        self.assertIn("states", result._perf_explore_budget["exhausted"])
        simgr = StuckSimgr([state])
        result = mca_mod._explore_states_impl(
            self._project(simgr),
            state,
            [],
            timeout=0,
            steps=1,
            states=100,
            branches=100,
        )
        self.assertEqual(result._perf_explore_budget["steps"], 1)

    def test_past_deadline_stops_before_stepping(self):
        state = SimpleNamespace(addr=0x1000, globals={})
        simgr = _FakeSimgr([state])
        mca_mod._explore_states_impl(
            self._project(simgr),
            state,
            [],
            timeout=30,
            steps=100,
            states=100,
            branches=100,
            deadline=0.0,
        )
        self.assertEqual(simgr.steps, 0)

    def test_debug_logging_with_bogus_budgets(self):
        state = SimpleNamespace(addr=0x1000, globals={})
        simgr = _FakeSimgr([])
        logged = []
        with patch.object(mca_mod, "_debug_log", logged.append):
            mca_mod._explore_states_impl(
                self._project(simgr),
                state,
                [],
                timeout="bogus",
                steps="bogus",
                states="bogus",
                branches="bogus",
                debug=True,
            )
        self.assertTrue(any("explore config" in line for line in logged))


class TestProveHelperFallbacks(unittest.TestCase):
    def test_covers_and_branchy_fallbacks(self):
        from angr import claripy

        self.assertFalse(mca_mod._prove_covers([]))
        self.assertFalse(mca_mod._prove_covers([object()]))
        unconstrained = SimpleNamespace(solver=SimpleNamespace(constraints=[]))
        self.assertTrue(mca_mod._prove_covers([unconstrained]))
        bad_and = SimpleNamespace(solver=SimpleNamespace(constraints=[object()]))
        self.assertFalse(mca_mod._prove_covers([bad_and]))

        class BadSolver:
            def add(self, *args, **kwargs):
                raise RuntimeError("x")

        with patch.object(mca_mod._claripy, "Solver", return_value=BadSolver()):
            constrained = SimpleNamespace(
                solver=SimpleNamespace(constraints=[claripy.BoolV(True)])
            )
            self.assertFalse(mca_mod._prove_covers([constrained]))

    def test_window_equality_fallbacks(self):
        class BadEq:
            op = "__eq__"

            @property
            def args(self):
                raise TypeError("x")

        self.assertFalse(mca_mod._prove_window_equality(BadEq()))
        bad_bvv = SimpleNamespace(op="BVV", args=("bogus",))
        other = SimpleNamespace(op="BVS", variables=())
        bad_eq = SimpleNamespace(op="__eq__", args=(bad_bvv, other))
        self.assertFalse(mca_mod._prove_window_equality(bad_eq))

        class BadVars:
            op = "BVS"

            @property
            def variables(self):
                raise RuntimeError("x")

        good_bvv = SimpleNamespace(op="BVV", args=(mca_mod._ADDRESS_WINDOW[0] + 8,))
        eq = SimpleNamespace(op="__eq__", args=(good_bvv, BadVars()))
        self.assertFalse(mca_mod._prove_window_equality(eq))

    def test_prove_pair_fallbacks(self):
        from angr import claripy

        self.assertEqual(
            mca_mod._prove_pair(object(), object(), ["rax"]),
            ("incomplete", {}),
        )

        def fake_state(value):
            return SimpleNamespace(
                solver=SimpleNamespace(constraints=[]),
                registers=SimpleNamespace(load=lambda name: value),
                globals={},
                memory=SimpleNamespace(load=lambda addr, size: claripy.BVV(0, size)),
            )

        def raising_load(_name):
            raise RuntimeError("load")

        broken = SimpleNamespace(
            solver=SimpleNamespace(constraints=[]),
            registers=SimpleNamespace(load=raising_load),
            globals={},
        )
        self.assertEqual(
            mca_mod._prove_pair(broken, broken, ["rax"], memory=False)[0],
            "incomplete",
        )

        class BadNe:
            def __ne__(self, _other):
                raise RuntimeError("ne")

        self.assertEqual(
            mca_mod._prove_pair(
                fake_state(BadNe()), fake_state(BadNe()), ["rax"], memory=False
            )[0],
            "incomplete",
        )
        same = fake_state(claripy.BVV(1, 64))
        self.assertEqual(
            mca_mod._prove_pair(same, same, ["rax", "rax"], memory=False),
            (None, {}),
        )
        status, detail = mca_mod._prove_pair(
            fake_state(claripy.BVV(1, 64)),
            fake_state(claripy.BVV(2, 64)),
            ["rax"],
            memory=False,
        )
        self.assertEqual(status, "mismatch")
        self.assertEqual(detail["name"], "rax")
        unsat_left = SimpleNamespace(
            solver=SimpleNamespace(constraints=[claripy.BoolV(False)]),
            registers=SimpleNamespace(load=lambda name: claripy.BVV(0, 64)),
            globals={},
        )
        self.assertEqual(
            mca_mod._prove_pair(
                unsat_left, fake_state(claripy.BVV(0, 64)), ["rax"], memory=False
            ),
            (None, {}),
        )

    def test_prove_reads_and_memory_fallbacks(self):
        from angr import claripy

        solver = claripy.Solver()
        self.assertEqual(
            mca_mod._prove_reads(object(), object(), solver)[0], "incomplete"
        )
        left = SimpleNamespace(
            globals={"reads": [(claripy.BVV(0, 64), 8, claripy.BVV(0, 8))]}
        )
        right = SimpleNamespace(globals={"reads": []})
        self.assertEqual(mca_mod._prove_reads(left, right, solver)[0], "mismatch")
        short_left = SimpleNamespace(globals={"reads": [("bad",)]})
        short_right = SimpleNamespace(globals={"reads": [("bad",)]})
        self.assertEqual(
            mca_mod._prove_reads(short_left, short_right, solver)[0],
            "incomplete",
        )
        len_right = SimpleNamespace(globals={"reads": [(claripy.BVV(0, 64), 4, 0)]})
        len_left = SimpleNamespace(globals={"reads": [(claripy.BVV(0, 64), 8, 0)]})
        self.assertEqual(
            mca_mod._prove_reads(len_left, len_right, solver)[0], "mismatch"
        )
        equal = SimpleNamespace(globals={"reads": [(claripy.BVV(0, 64), 8, 0)]})
        self.assertEqual(mca_mod._prove_reads(len_left, equal, solver), (None, {}))

        class BadNe:
            def __ne__(self, _other):
                raise RuntimeError("x")

        bad_left = SimpleNamespace(globals={"reads": [(BadNe(), 8, 0)]})
        bad_right = SimpleNamespace(globals={"reads": [(BadNe(), 8, 0)]})
        self.assertEqual(
            mca_mod._prove_reads(bad_left, bad_right, solver)[0], "incomplete"
        )
        self.assertEqual(
            mca_mod._prove_reads(len_left, equal, object())[0], "incomplete"
        )
        self.assertIsNone(mca_mod._prove_sat(object(), claripy.BoolV(True)))
        self.assertIsNone(mca_mod._prove_counterexample(None, claripy.BoolV(True), {}))

        def mem_state(writes, reads=()):
            return SimpleNamespace(
                globals={"reads": list(reads), "writes": list(writes)},
                memory=SimpleNamespace(load=lambda addr, size: claripy.BVV(3, size)),
            )

        self.assertEqual(
            mca_mod._prove_memory(mem_state([("x",)]), mem_state([]), solver)[0],
            "incomplete",
        )
        self.assertEqual(
            mca_mod._prove_memory(mem_state([(0, 999, 0)]), mem_state([]), solver)[0],
            "incomplete",
        )

        class BadWritesGlobals(dict):
            def get(self, *args, **kwargs):
                key = args[0] if args else kwargs.get("key")
                if key == "writes":
                    raise RuntimeError("x")
                return super().get(*args, **kwargs)

        bad_writes = SimpleNamespace(
            globals=BadWritesGlobals(reads=[]),
            memory=SimpleNamespace(load=lambda addr, size: claripy.BVV(3, size)),
        )
        self.assertEqual(
            mca_mod._prove_memory(bad_writes, mem_state([]), solver)[0],
            "incomplete",
        )
        self.assertEqual(
            mca_mod._prove_memory(
                mem_state([(0, 8, 0)]), mem_state([(0, 8, 0)]), object()
            )[0],
            "incomplete",
        )

    def test_prove_counterexample_fallbacks(self):
        from angr import claripy

        sym = claripy.BVS("counterexample_reg", 64)
        with patch.object(claripy.Solver, "eval", side_effect=RuntimeError("x")):
            result = mca_mod._prove_counterexample(
                claripy.Solver(), claripy.BoolV(True), {"rax": sym}
            )
        self.assertEqual(result, {"regs": {}})

        class EmptySolver:
            def eval(self, *args, **kwargs):
                return []

        self.assertEqual(
            mca_mod._prove_counterexample(
                EmptySolver(), claripy.BoolV(True), {"rax": sym}
            ),
            {"regs": {}},
        )


class TestModelEvaluatorFallbacks(unittest.TestCase):
    def test_var_key_and_leaves_fallbacks(self):
        evaluator = mca_mod._ModelEvaluator()

        self.assertEqual(evaluator.leaves(object()), ())
        self.assertEqual(evaluator._var_key(object())[1], 0)
        non_str = SimpleNamespace(args=(123,), size=lambda: 8)
        self.assertEqual(evaluator._var_key(non_str)[1], 8)
        pruned = mca_mod._ModelEvaluator(prune_bounds=True)
        wide = SimpleNamespace(args=tuple(range(10)))
        self.assertIs(pruned._pruned_constraint(wide, {id(wide)}), wide)

    def test_assignments_fallbacks(self):
        from angr import claripy

        evaluator = mca_mod._ModelEvaluator()
        self.assertIsNone(evaluator.assignments(object()))
        empty = SimpleNamespace(solver=SimpleNamespace(constraints=[]), globals={})
        self.assertIsNone(evaluator.assignments(empty))
        var = claripy.BVS("assign_var", 64)
        state = SimpleNamespace(solver=SimpleNamespace(constraints=[var == 5]))
        self.assertEqual(evaluator.assignments(state, needed=set()), {})

        class FakeSolver:
            def add(self, *args, **kwargs):
                pass

            def batch_eval(self, *args, **kwargs):
                raise RuntimeError("batch")

            def eval(self, node, count=1, **kwargs):
                return [7]

        fresh = mca_mod._ModelEvaluator()
        with patch.object(mca_mod._claripy, "Solver", return_value=FakeSolver()):
            values = fresh.assignments(state)
        self.assertEqual(list(values.values()), [7])
        bool_state = SimpleNamespace(
            solver=SimpleNamespace(constraints=[claripy.BoolV(True)]),
            globals={},
        )
        self.assertEqual(mca_mod._ModelEvaluator().assignments(bool_state), {})

        class BadEvalSolver(FakeSolver):
            def eval(self, node, count=1, **kwargs):
                raise RuntimeError("eval")

        with patch.object(mca_mod._claripy, "Solver", return_value=BadEvalSolver()):
            values = mca_mod._ModelEvaluator().assignments(state)
        self.assertEqual(list(values.values()), [None])

    def test_value_fallbacks(self):
        from angr import claripy

        evaluator = mca_mod._ModelEvaluator()
        state = SimpleNamespace(solver=claripy.Solver())
        self.assertIsNone(evaluator.value(state, None, {}))
        self.assertEqual(evaluator.value(state, 7, {}), 7)
        var = claripy.BVS("value_var", 64)
        self.assertEqual(evaluator.value(state, var, {evaluator._var_key(var): 3}), 3)
        self.assertIsNone(evaluator.value(state, var, {}))
        self.assertIsNone(evaluator.value(state, claripy.BoolV(True), {}))
        other = claripy.BVS("value_other", 64)
        self.assertIsNone(
            evaluator.value(state, var + other, {evaluator._var_key(var): 1})
        )
        self.assertEqual(
            evaluator.value(
                state,
                var + other,
                {evaluator._var_key(var): 1, evaluator._var_key(other): 2},
            ),
            3,
        )
        with patch.object(mca_mod._claripy, "replace", side_effect=RuntimeError("x")):
            self.assertIsNone(
                evaluator.value(
                    state,
                    var + other,
                    {
                        evaluator._var_key(var): 1,
                        evaluator._var_key(other): 2,
                    },
                )
            )
        with patch.object(
            mca_mod._claripy, "replace", side_effect=lambda expr, *_a: expr
        ):
            self.assertIsNone(
                evaluator.value(
                    state,
                    var + other,
                    {
                        evaluator._var_key(var): 1,
                        evaluator._var_key(other): 2,
                    },
                )
            )


class TestMcaStateHelpers(unittest.TestCase):
    def test_state_branch_count_from_history(self):
        guard = SimpleNamespace(concrete=False)
        history = SimpleNamespace(
            jump_target=0x1000,
            jump_source=1,
            jump_guard=guard,
            jumpkind="Ijk_Boring",
            parent=None,
        )
        state = SimpleNamespace(globals={"branches": "bogus"}, history=history)
        self.assertEqual(mca_mod._state_branch_count(state), 1)
        self.assertEqual(mca_mod._state_branch_depth([state]), 1)
        self.assertTrue(mca_mod._prove_branchy([state]))

        class BadParent:
            jump_target = 1
            jump_source = 2
            jump_guard = None
            jumpkind = None

            @property
            def parent(self):
                raise TypeError("x")

        broken = SimpleNamespace(globals={}, history=BadParent())
        self.assertEqual(mca_mod._state_branch_depth([broken]), 0)

        class BadHistory:
            parent = None

            @property
            def jump_target(self):
                raise RuntimeError("x")

        bad_state = SimpleNamespace(globals={}, history=BadHistory())
        self.assertEqual(mca_mod._state_exit_records(bad_state), [])

    def test_recorded_stats_with_concrete_addrs(self):
        from angr import claripy

        state = SimpleNamespace(
            solver=claripy.Solver(),
            globals={
                "exits": [
                    (claripy.BVV(0x2000, 64), "bogus"),
                    (claripy.BVV(0x2001, 64), 0x1000),
                ],
                "accesses": [
                    (claripy.BVV(0x3000, 64), "bogus", "r", 1),
                    (claripy.BVV(0x3001, 64), 0x1000, "r", 1),
                    (claripy.BVV(0x2001, 64), 0x9999, "r", 1),
                ],
            },
        )
        data, control, branches = mca_mod._recorded_stats(state)
        self.assertEqual(data, {0x3000})
        self.assertEqual(control, {0x3001})
        self.assertEqual(branches, {0x2000, 0x2001})
        self.assertEqual(
            mca_mod._eval_addrs(state, [claripy.BVV(0x44, 64), 5, -1]),
            [0x44, None, None],
        )

    def test_map_state_mem_pages_with_broken_memory(self):
        class BadMemory:
            def map_region(self, *args, **kwargs):
                raise RuntimeError("map")

            def store(self, *args, **kwargs):
                raise RuntimeError("store")

        state = SimpleNamespace(
            memory=BadMemory(), arch=SimpleNamespace(memory_endness="Iend_BE")
        )
        mca_mod._map_state_mem_pages(
            state,
            {"bogus": 1, "0x1fffe": 5, "0x1fff0": [1], "0x2000": None},
        )

    def test_state_exits_and_nondet_options_fallbacks(self):
        class BadGlobals(dict):
            def get(self, *args, **kwargs):
                raise RuntimeError("x")

        history = SimpleNamespace(
            jump_target=0x1111,
            jump_source=0x1000,
            jump_guard=None,
            jumpkind="Ijk_Boring",
            parent=None,
        )
        state = SimpleNamespace(globals=BadGlobals(), history=history)
        self.assertEqual(mca_mod._state_exits(state), ((0x1111, 0x1000),))
        with (
            patch.object(mca_mod, "_install_address_window"),
            patch.object(mca_mod, "_map_address_window"),
            patch.object(mca_mod, "_install_memory_tracking"),
            patch.object(mca_mod, "_track_branches"),
        ):

            class BadState:
                @property
                def globals(self):
                    raise RuntimeError("x")

            mca_mod._nondet_options(BadState())
        mca_mod._install_address_window(SimpleNamespace(memory=None))
        broken = SimpleNamespace(
            memory=SimpleNamespace(
                map_region=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
            )
        )
        mca_mod._map_address_window(broken)

    def test_solution_records_and_return_helpers(self):
        from angr import claripy

        state = SimpleNamespace(
            solver=claripy.Solver(),
            globals={
                "reads": [],
                "writes": [],
                "accesses": [(claripy.BVV(0x3000, 64), 0x1000, "r", 1)],
                "exits": [(claripy.BVV(0x2000, 64), 0x1000)],
            },
            history=None,
        )
        records = mca_mod._solution_records(
            [state], {"rax": claripy.BVS("record_reg", 64)}
        )
        self.assertEqual(records[0]["control_addrs"], {0x3000})
        self.assertIsNone(mca_mod._return_sym(object()))
        cond = claripy.BVS("ret_cond", 8)
        ret = claripy.If(cond == 0, claripy.BVV(3, 64), claripy.BVV(1, 64))
        self.assertEqual(mca_mod._return_values(ret), [1, 3])
        self.assertEqual(mca_mod._return_values(claripy.BVS("ret_var", 64)), [])

    def test_executed_bbl_addrs_skips_broken_histories(self):
        class BadHist:
            @property
            def bbl_addrs(self):
                raise RuntimeError("x")

        class BadIter:
            def __iter__(self):
                raise RuntimeError("x")

        solutions = [
            {
                "state": SimpleNamespace(
                    history=SimpleNamespace(bbl_addrs=[1, "bogus", 1, 2])
                )
            },
            {"state": BadHist()},
            {"state": SimpleNamespace(history=SimpleNamespace(bbl_addrs=BadIter()))},
            object(),
        ]
        self.assertEqual(mca_mod._executed_bbl_addrs(solutions), [1, 2])


class TestMcaRenderAndLoopHelpers(unittest.TestCase):
    def test_assembly_indents_with_broken_insns(self):
        class BadIter:
            def __bool__(self):
                return True

            def __iter__(self):
                raise RuntimeError("x")

        self.assertEqual(mca_mod._assembly_indents(BadIter()), [])

        class BadAddress:
            mnemonic = "nop"

            @property
            def address(self):
                raise RuntimeError("x")

        self.assertEqual(mca_mod._assembly_indents([BadAddress()]), [0])
        with patch.object(mca_mod, "get_arch", side_effect=RuntimeError("x")):
            insn = SimpleNamespace(address=0x1000, mnemonic="nop")
            self.assertEqual(mca_mod._assembly_indents([insn]), [0])

        class BadMnemonic:
            address = 0x1000

            @property
            def mnemonic(self):
                raise RuntimeError("x")

        self.assertEqual(mca_mod._assembly_indents([BadMnemonic()]), [0])
        insn = SimpleNamespace(address=0x1000, mnemonic="jmp")
        raising_branch = SimpleNamespace(
            is_branch=lambda mnemonic: (_ for _ in ()).throw(RuntimeError("x")),
            branch_imm_targets=lambda item: (),
        )
        self.assertEqual(mca_mod._assembly_indents([insn], arch=raising_branch), [0])
        raising_targets = SimpleNamespace(
            is_branch=lambda mnemonic: True,
            branch_imm_targets=lambda item: (_ for _ in ()).throw(RuntimeError("x")),
        )
        self.assertEqual(mca_mod._assembly_indents([insn], arch=raising_targets), [0])
        bad_targets = SimpleNamespace(
            is_branch=lambda mnemonic: True,
            branch_imm_targets=lambda item: [object(), "bogus", 0x1000],
        )
        self.assertEqual(mca_mod._assembly_indents([insn], arch=bad_targets), [0])

    def test_fast_can_head_loop_rejects_multi_entry_scc(self):
        import networkx as nx

        graph = nx.DiGraph([(0, 1), (0, 2), (1, 2), (2, 1), (2, 3), (3, 3)])
        mca_mod._fast_can_head_loop.cache_clear()
        self.addCleanup(mca_mod._fast_can_head_loop.cache_clear)
        self.assertFalse(mca_mod._fast_can_head_loop(graph, frozenset({0, 1, 2, 3}), 0))

    def test_render_att_lines_fallbacks(self):
        insn = SimpleNamespace(mnemonic="nop", op_str="", bytes=b"\x90", address=0x1000)
        decoder_raises = SimpleNamespace(
            att_disassembler=lambda: (_ for _ in ()).throw(RuntimeError("x")),
            is_branch_mnemonic=lambda mnemonic: False,
        )
        with patch.object(mca_mod, "get_arch", return_value=decoder_raises):
            self.assertEqual(mca_mod._render_att_lines([insn], {}), ["nop"])

        class BadDecoder:
            def disasm(self, blob, addr):
                raise RuntimeError("x")

        insn_raises = SimpleNamespace(
            att_disassembler=BadDecoder,
            is_branch_mnemonic=lambda mnemonic: False,
        )
        with patch.object(mca_mod, "get_arch", return_value=insn_raises):
            self.assertEqual(mca_mod._render_att_lines([insn], {}), ["nop"])

    def test_sub_intel_labels_with_broken_labels(self):
        class BadLabels(dict):
            def get(self, *args, **kwargs):
                raise ValueError("x")

        self.assertEqual(
            mca_mod._sub_intel_labels("jmp 0x1000", BadLabels()),
            "jmp 0x1000",
        )
        self.assertEqual(
            mca_mod._sub_intel_labels("jmp 0x1000", {0x1000: "loop"}),
            "jmp loop",
        )

    def test_has_display_value_and_drop_empty_columns_fallbacks(self):
        import numpy as np

        self.assertTrue(mca_mod._has_display_value(np.array([1, 2])))
        self.assertFalse(mca_mod._has_display_value({"a": [None, " "]}))
        self.assertTrue(mca_mod._has_display_value({"a": "x"}))

        class EvilFrame:
            @property
            def columns(self):
                raise RuntimeError("x")

        evil = EvilFrame()
        self.assertIs(mca_mod._drop_empty_columns(evil), evil)
        frame = pd.DataFrame({"a": [None], "b": [1]})
        self.assertEqual(mca_mod._drop_empty_columns(frame).columns.tolist(), ["b"])

    def test_symbolic_options_with_fake_state(self):
        state = SimpleNamespace(options=set())
        mca_mod._symbolic_options(state)
        self.assertTrue(state.options)

    def test_fast_min_int_fallbacks(self):
        from angr import claripy

        state = SimpleNamespace(solver=claripy.Solver())
        self.assertIsNone(mca_mod._fast_min_int(state, None))
        self.assertEqual(mca_mod._fast_min_int(state, claripy.BVV(7, 64)), 7)
        self.assertIsNone(
            mca_mod._fast_min_int(state, claripy.BVS("fast_min_cap", 32), cap=0)
        )
        self.assertIsNone(
            mca_mod._fast_min_int(state, claripy.BVS("fast_min_wide", 128))
        )
        self.assertIsNone(mca_mod._fast_min_int(state, object()))

        class BadMinSolver:
            def min(self, *args, **kwargs):
                raise RuntimeError("x")

        bad_state = SimpleNamespace(solver=BadMinSolver())
        self.assertIsNone(
            mca_mod._fast_min_int(bad_state, claripy.BVS("fast_min_bad", 32))
        )
        var = claripy.BVS("fast_mins_var", 32)
        self.assertEqual(
            mca_mod._fast_min_ints(state, [None, claripy.BVV(3, 64), var, var]),
            [None, 3, 1, 1],
        )
        self.assertEqual(mca_mod._fast_min_ints(state, [[1, 2]]), [None])

    def test_address_window_concretize_fallbacks(self):
        from angr import claripy

        strategy = mca_mod._address_window_class()()

        class FakeSolver:
            def eval(self, addr, extra_constraints=None, **kwargs):
                return 0x1234

        memory = SimpleNamespace(state=SimpleNamespace(solver=FakeSolver()))
        self.assertIsNone(strategy._concretize(memory, claripy.BVV(5, 8)))
        self.assertIsNone(strategy._concretize(memory, object()))
        self.assertEqual(
            strategy._concretize(
                memory,
                claripy.BVS("window_addr", 64),
                extra_constraints=(claripy.BoolV(True),),
            ),
            [0x1234],
        )

        class BadSolver:
            def eval(self, *args, **kwargs):
                raise RuntimeError("x")

        bad_memory = SimpleNamespace(state=SimpleNamespace(solver=BadSolver()))
        self.assertIsNone(
            strategy._concretize(bad_memory, claripy.BVS("window_bad_addr", 64))
        )


class TestMcaBranchAndRetFallbacks(unittest.TestCase):
    def test_branch_deps_with_broken_blocks_and_regs(self):
        class Insn:
            mnemonic = "je"
            address = 0x4000

            def reg_name(self, ident):
                return {1: "rax", 2: "rcx"}[ident]

        class BadBaseInsn:
            mnemonic = "je"
            address = 0x4000

            def reg_name(self, ident):
                raise RuntimeError("x")

        class BadIndexInsn:
            mnemonic = "je"
            address = 0x4000

            def reg_name(self, ident):
                if ident == 2:
                    raise RuntimeError("x")
                return "rax"

        def deps_for(insn, block_raises=False):
            arch = SimpleNamespace(
                canonical_register=lambda reg: reg,
                block_insns=lambda block: [insn],
            )

            def block(addr):
                if block_raises:
                    raise RuntimeError("x")
                return object()

            project = SimpleNamespace(factory=SimpleNamespace(block=block))
            state = SimpleNamespace(project=project)
            with patch.object(
                mca_mod,
                "_cond_branch_analysis",
                return_value=(set(), [(1, 2, 8, 16)]),
            ):
                return mca_mod._branch_deps(
                    state,
                    {"regs": {"rax": 0x1000, "rcx": 2}},
                    {0x4000},
                    arch=arch,
                )

        self.assertEqual(deps_for(Insn())[0x4000]["mem"], {4128})
        self.assertEqual(deps_for(BadBaseInsn())[0x4000]["mem"], set())
        self.assertEqual(deps_for(BadIndexInsn())[0x4000]["mem"], set())
        self.assertEqual(deps_for(Insn(), block_raises=True), {})

    def test_ret_addrs_at_fallbacks(self):
        arch = mca_mod.get_arch()
        loader = SimpleNamespace(
            memory=SimpleNamespace(load=lambda addr, size: b"\xc3\x90\xc3")
        )
        project = SimpleNamespace(kb=SimpleNamespace(functions={}), loader=loader)
        with patch.object(mca_mod, "_tail_jump_targets", return_value=()):
            self.assertEqual(
                mca_mod._ret_addrs_at(project, arch, 0x1000, 0x1003, {}, set()),
                {0x1000, 0x1002},
            )
            seen = set()
            mca_mod._ret_addrs_at(project, arch, 0x1000, 0x1003, {}, seen)
            self.assertEqual(
                mca_mod._ret_addrs_at(project, arch, 0x1000, 0x1003, {}, seen),
                set(),
            )
            with patch.object(mca_mod, "get_arch", return_value=arch):
                self.assertEqual(
                    mca_mod._ret_addrs(
                        project,
                        0x1000,
                        0x1003,
                        {"a": ("bad", 1), "b": (0x1000,)},
                    ),
                    {0x1000, 0x1002},
                )

        class Func:
            addr = 0x1000
            blocks = [object()]

        kb_project = SimpleNamespace(
            kb=SimpleNamespace(functions={1: Func()}), loader=loader
        )
        fake_arch = SimpleNamespace(
            block_insns=lambda block: [SimpleNamespace(address=0x1005, mnemonic="ret")],
            is_return_mnemonic=lambda mnemonic: mnemonic == "ret",
        )
        with patch.object(mca_mod, "_tail_jump_targets", return_value=()):
            self.assertEqual(
                mca_mod._ret_addrs_at(kb_project, fake_arch, 0x1000, 0x1006, {}, set()),
                {0x1005},
            )

    def test_tail_jump_targets_load_failure(self):
        arch = mca_mod.get_arch()
        project = SimpleNamespace(
            loader=SimpleNamespace(
                memory=SimpleNamespace(
                    load=lambda addr, size: (_ for _ in ()).throw(RuntimeError("x"))
                )
            )
        )
        with patch.object(mca_mod, "get_arch", return_value=arch):
            self.assertEqual(mca_mod._tail_jump_targets(project, 0x1000, 0x1003), ())
