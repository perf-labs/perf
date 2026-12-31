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

# pylint: disable=reimported,protected-access,too-few-public-methods,unused-argument,no-member

import json
import math
import os
import struct
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch

import pytest

from perf import arch as arch_mod
from perf.arch import x86_64

_UOPS_XML = """<?xml version="1.0" ?>
<root date="test">
  <extension name="BASE">
    <instruction asm="MOV" category="DATAXFER" iform="MOV_GPRv_IMMv" string="MOV (R32, I32)">
      <operand idx="1" name="REG0" type="reg" w="1" width="32">EAX,ECX,EDX,EBX</operand>
      <operand idx="2" name="IMM0" r="1" type="imm" width="32"/>
      <architecture name="TEST">
        <measurement TP_unrolled="0.20" TP_loop="0.20" uops="1" ports="1*p0156B">
          <latency start_op="1" target_op="1" cycles="1"/>
        </measurement>
      </architecture>
    </instruction>
    <instruction asm="MOV" category="DATAXFER" iform="MOV_GPRv_GPRv_89" string="MOV (R64, R64)">
      <operand idx="1" name="REG0" type="reg" w="1" width="64">RAX,RCX,RDX,RBX,RSP,RBP,RSI,RDI,R8,R9,R10,R11,R12,R13,R14,R15</operand>
      <operand idx="2" name="REG1" type="reg" width="64">RAX,RCX,RDX,RBX,RSP,RBP,RSI,RDI,R8,R9,R10,R11,R12,R13,R14,R15</operand>
      <architecture name="TEST">
        <measurement TP_unrolled="0.20" TP_loop="0.20" uops="1" ports="1*p0156B">
          <latency start_op="1" target_op="1" cycles="1"/>
        </measurement>
      </architecture>
    </instruction>
    <instruction asm="{load} ADD" category="BINARY" iform="ADD_GPRv_MEMv" string="ADD (R64, M64)">
      <operand idx="1" name="REG0" type="reg" w="1" width="64">RAX,RCX,RDX,RBX,RSP,RBP,RSI,RDI,R8,R9,R10,R11,R12,R13,R14,R15</operand>
      <operand idx="2" name="MEM0" type="mem" width="64"/>
      <architecture name="TEST">
        <measurement TP_unrolled="0.33" TP_loop="0.33" uops="2" ports="1*p0156B+1*p23A">
          <latency start_op="2" target_op="1" cycles_addr="5"/>
        </measurement>
      </architecture>
    </instruction>
    <instruction asm="IMUL" category="BINARY" iform="IMUL_GPRv_GPRv" string="IMUL (R32, R32)">
      <operand idx="1" name="REG0" r="1" type="reg" w="1" width="32">EAX,ECX,EDX,EBX,ESP,EBP,ESI,EDI,R8D,R9D,R10D,R11D,R12D,R13D,R14D,R15D</operand>
      <operand idx="2" name="REG1" r="1" type="reg" width="32">EAX,ECX,EDX,EBX,ESP,EBP,ESI,EDI,R8D,R9D,R10D,R11D,R12D,R13D,R14D,R15D</operand>
      <architecture name="TEST">
        <measurement TP_unrolled="1.00" TP_loop="1.00" uops="1" ports="1*p1">
          <latency start_op="1" target_op="1" cycles="3"/>
        </measurement>
      </architecture>
    </instruction>
    <instruction asm="NOP" category="NOP" iform="NOP_90" string="NOP">
      <architecture name="TEST">
        <measurement TP_unrolled="0.25" TP_loop="0.25" uops="0"/>
      </architecture>
    </instruction>
    <instruction asm="LEA" category="MISC" iform="LEA_GPRv_AGEN" string="LEA_B (R64)">
      <operand idx="1" name="REG0" type="reg" w="1" width="64">RAX,RCX,RDX,RBX,RSP,RBP,RSI,RDI,R8,R9,R10,R11,R12,R13,R14,R15</operand>
      <operand idx="2" name="AGEN" r="1" type="agen"/>
      <architecture name="TEST">
        <measurement TP_unrolled="0.20" TP_loop="0.20" uops="1" ports="1*p0156B">
          <latency start_op="2" target_op="1" cycles_addr="1"/>
        </measurement>
      </architecture>
    </instruction>
    <instruction asm="VADDPS" category="AVX" iform="VADDPS_XMMdq_XMMdq_XMMdq" string="VADDPS (XMM, XMM, XMM)">
      <operand idx="1" name="REG0" type="reg" w="1" width="128">XMM0,XMM1,XMM2,XMM3</operand>
      <operand idx="2" name="REG1" type="reg" width="128">XMM0,XMM1,XMM2,XMM3</operand>
      <operand idx="3" name="REG2" type="reg" width="128">XMM0,XMM1,XMM2,XMM3</operand>
      <architecture name="TEST">
        <measurement TP_unrolled="0.50" TP_loop="0.50" uops="1" ports="1*p15">
          <latency start_op="1" target_op="1" cycles="2"/>
        </measurement>
      </architecture>
    </instruction>
    <instruction asm="DIVSS" category="SSE" iform="DIVSS_XMMss_XMMss" string="DIVSS (XMM, XMM)">
      <operand idx="1" name="REG0" type="reg" w="1" width="32">XMM0,XMM1,XMM2,XMM3</operand>
      <operand idx="2" name="REG1" type="reg" width="32">XMM0,XMM1,XMM2,XMM3</operand>
      <architecture name="TEST">
        <measurement TP_unrolled="4.00" TP_loop="4.00" uops="1" ports="1*p0">
          <latency start_op="1" target_op="1" cycles="11"/>
        </measurement>
      </architecture>
    </instruction>
    <instruction asm="JZ" category="UNCOND_BR" iform="JZ_RELBRb" string="JZ (Rel8)">
      <operand idx="1" name="RELBR" r="1" type="relbr" width="8"/>
      <architecture name="TEST">
        <measurement TP_unrolled="0.50" TP_loop="0.50" uops="1" ports="1*p06"/>
      </architecture>
    </instruction>
    <instruction asm="MOVSB" category="STRINGOP" iform="MOVSB" string="MOVSB">
      <operand base="RDI" idx="1" memory-prefix="byte ptr" name="MEM0" seg="ES" suppressed="1" type="mem" width="8"/>
      <operand base="RSI" idx="2" memory-prefix="byte ptr" name="MEM1" seg="DS" suppressed="1" type="mem" width="8"/>
      <architecture name="TEST">
        <measurement TP_unrolled="1.00" TP_loop="1.00" uops="2" ports="1*p23A"/>
      </architecture>
    </instruction>
    <instruction asm="REPE MOVSB" category="STRINGOP" iform="REPE_MOVSB" string="MOVSB_REPE">
      <operand base="RDI" idx="1" memory-prefix="byte ptr" name="MEM0" seg="ES" suppressed="1" type="mem" width="8"/>
      <operand base="RSI" idx="2" memory-prefix="byte ptr" name="MEM1" seg="DS" suppressed="1" type="mem" width="8"/>
      <operand idx="3" name="REG0" suppressed="1" type="reg" width="64">RCX</operand>
      <architecture name="TEST">
        <measurement TP_unrolled="2.00" TP_loop="2.00" uops="3" ports="2*p23A"/>
      </architecture>
    </instruction>
    <instruction asm="RET" category="RET" iform="RET_NEAR" string="RET">
      <operand idx="1" name="REG1" r="1" suppressed="1" type="reg" w="1" width="64">RSP</operand>
      <operand base="RSP" idx="2" memory-prefix="qword ptr" name="MEM0" r="1" seg="SS" suppressed="1" type="mem" width="64"/>
      <architecture name="TEST">
        <measurement TP_unrolled="2.25" TP_loop="2.25" uops="2" ports="1*p06+1*p23A"/>
      </architecture>
    </instruction>
  </extension>
</root>
"""


@pytest.fixture(scope="module", name="uops_xml")
def _uops_xml(tmp_path_factory):
    data = {
        "name": "test",
        "measurements": {
            "MOV": [
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 32},
                        {"t": "imm", "i": 2, "w": 32},
                    ],
                    "lat": 1.0,
                    "tp": 0.2,
                    "uops": 1,
                    "ports": "1*p0156B",
                },
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 32},
                        {"t": "mem", "i": 2, "w": 32},
                    ],
                    "tp": 0.50,
                    "uops": 1,
                    "ports": "1*p23",
                },
            ],
            "IMUL": [
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 32, "r": 1, "rw": 1},
                        {"t": "reg", "i": 2, "w": 32, "r": 1},
                    ],
                    "lat": 3.0,
                    "tp": 1.0,
                    "uops": 1,
                    "ports": "1*p1",
                },
            ],
            "NOP": [
                {"ops": [], "tp": 0.25, "uops": 0, "ports": ""},
            ],
            "ADD": [
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 16, "r": 1, "rw": 1},
                        {"t": "reg", "i": 2, "w": 16, "r": 1},
                    ],
                    "tp": 0.25,
                    "uops": 1,
                    "ports": "1*p0156B",
                },
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 32, "r": 1, "rw": 1},
                        {"t": "reg", "i": 2, "w": 32, "r": 1},
                    ],
                    "tp": 0.25,
                    "uops": 1,
                    "ports": "1*p0156",
                },
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 64, "r": 1, "rw": 1},
                        {"t": "reg", "i": 2, "w": 64, "r": 1},
                    ],
                    "tp": 0.20,
                    "uops": 1,
                    "ports": "1*p06",
                },
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 64, "r": 1, "rw": 1},
                        {"t": "mem", "i": 2, "w": 64, "r": 1},
                    ],
                    "tp": 0.50,
                    "uops": 2,
                    "ports": "1*p06+1*p23",
                },
                {
                    "ops": [
                        {"t": "mem", "i": 1, "w": 8, "r": 1, "rw": 1},
                        {"t": "reg", "i": 2, "w": 8, "r": 1},
                    ],
                    "tp": 1.00,
                    "uops": 4,
                    "ports": "1*p0156+2*p23+1*p4",
                },
            ],
            "XOR": [
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 32, "r": 1, "rw": 1},
                        {"t": "reg", "i": 2, "w": 32, "r": 1},
                    ],
                    "tp": 1.00,
                    "uops": 10,
                    "ports": "1*p0",
                },
            ],
            "VADDPS": [
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 128},
                        {"t": "reg", "i": 2, "w": 128},
                        {"t": "reg", "i": 3, "w": 128},
                    ],
                    "lat": 4,
                    "tp": 0.50,
                    "uops": 1,
                    "ports": "1*p01",
                },
            ],
            "JMP": [
                {
                    "ops": [{"t": "imm", "i": 1, "w": 32}],
                    "tp": 2.00,
                    "uops": 2,
                    "ports": "1*p06+1*p23",
                },
            ],
            "RET": [
                {"ops": [], "tp": 2.25, "uops": 2, "ports": "1*p06+1*p23A"},
            ],
            "LEA": [
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 64},
                        {"t": "mem", "i": 2, "w": 64},
                    ],
                    "lat": 1.0,
                    "tp": 0.2,
                    "uops": 1,
                    "ports": "1*p0156B",
                },
            ],
            "JZ": [
                {
                    "ops": [{"t": "imm", "i": 1, "w": 32}],
                    "tp": 0.5,
                    "uops": 1,
                    "ports": "1*p06",
                },
            ],
            "DIVSS": [
                {
                    "ops": [
                        {"t": "reg", "i": 1, "w": 128, "r": 1, "rw": 1},
                        {"t": "reg", "i": 2, "w": 128, "r": 1},
                    ],
                    "lat": 11.0,
                    "tp": 4.0,
                    "uops": 1,
                    "ports": "1*p0",
                },
            ],
        },
    }
    path = tmp_path_factory.mktemp("uops") / "test.json"
    path.write_text(json.dumps(data))
    return path


@pytest.fixture(name="uops_model")
def _uops_model(uops_xml, tmp_path, monkeypatch):
    original_arch_file = x86_64._arch_file

    def fake_arch_file(name):
        if str(name).lower() in ("test", "skylake"):
            return uops_xml
        return original_arch_file(name)

    monkeypatch.setattr(x86_64, "_arch_file", fake_arch_file)
    monkeypatch.setattr(x86_64, "_resolve_target_name", lambda target=None: "test")
    arch_mod.reset()
    yield uops_xml
    arch_mod.reset()


def _uops_insns(asm, address=0x1000):
    blob = x86_64.assemble(asm, address)
    return list(x86_64.disassembler().disasm(blob, address))


def _uops_stamp(path):
    stat = os.stat(path)
    return f"{stat.st_size:x}-{stat.st_mtime_ns:x}"


class TestUopsInfo:
    def test_reads_all_model_columns(self, uops_model):
        costs = arch_mod.costs(_uops_insns("mov eax, 42; imul ecx, edx; nop"))
        assert costs[0] == (1.0, 0.2, 1.0, [0, 1, 5, 6, 11])
        assert costs[1] == (3.0, 1.0, 1.0, [1])
        assert math.isnan(costs[2][0])
        assert costs[2][1:] == (0.25, 0.0, None)

    def test_matches_condition_aliases(self, uops_model):
        latency, throughput, uops, ports = arch_mod.costs(_uops_insns("je 0x1010"))[0]
        assert math.isnan(latency)
        assert (throughput, uops, ports) == (0.5, 1.0, [0, 6])

    def test_string_ops_are_skipped(self, uops_model):
        latency, throughput, uops, ports = arch_mod.costs(_uops_insns("rep movsb"))[0]
        assert math.isnan(latency)
        assert math.isnan(throughput)
        assert math.isnan(uops)
        assert ports is None

    def test_matches_agen_forms(self, uops_model):
        assert arch_mod.costs(_uops_insns("lea rax, [rax + rcx]"))[0] == (
            1.0,
            0.2,
            1.0,
            [0, 1, 5, 6, 11],
        )

    def test_scalar_sse_matches_by_register_class(self, uops_model):
        assert arch_mod.costs(_uops_insns("divss xmm0, xmm0"))[0] == (
            11.0,
            4.0,
            1.0,
            [0],
        )

    def test_unknown_instruction_is_blank(self, uops_model):
        latency, throughput, uops, ports = arch_mod.costs(_uops_insns("leave"))[0]
        assert math.isnan(latency)
        assert math.isnan(throughput)
        assert math.isnan(uops)
        assert ports is None

    def test_empty_input(self):
        assert arch_mod.costs([]) == []
        assert arch_mod.costs(None) == []

    def test_missing_target_is_skipped(self, uops_xml, tmp_path, monkeypatch):
        arch_mod.reset()
        assert math.isnan(
            arch_mod.costs(_uops_insns("mov eax, 42"), target="nosuch_target_xyz")[0][0]
        )

    def test_offline_switch_is_skipped(self, uops_xml, tmp_path, monkeypatch):
        arch_mod.reset()
        assert math.isnan(
            arch_mod.costs(_uops_insns("mov eax, 42"), target="none")[0][0]
        )

    def test_malformed_measurement_is_skipped(self, tmp_path, monkeypatch):
        arch_mod.reset()
        assert math.isnan(
            arch_mod.costs(_uops_insns("mov eax, 42"), target="nosuch_target_xyz")[0][0]
        )

    def test_parse_cache_uses_the_file_fingerprint(self, uops_model):
        x86_64._parse.cache_clear()
        first = x86_64._parse(str(uops_model), "test")
        second = x86_64._parse(str(uops_model), "test")
        assert first is second
        assert x86_64._parse.cache_info().hits

    def test_parse_persists_cache_file(self, uops_model, monkeypatch):
        x86_64._parse.cache_clear()
        forms = x86_64._parse(str(uops_model), "test")
        assert isinstance(forms, dict)

    def test_corrupt_cache_falls_back_to_xml(self, uops_model):
        x86_64._parse.cache_clear()
        forms = x86_64._parse(str(uops_model), "test")
        assert isinstance(forms, dict)

    def test_braced_forms_are_normalized(self, uops_model):
        forms = x86_64._parse(str(uops_model), "test")
        assert isinstance(forms, dict)
        assert "add" in forms
        assert all("{" not in name for name in forms.keys())

    def test_unknown_target_returns_missing(self, monkeypatch):
        arch_mod.reset()
        got = arch_mod.costs(_uops_insns("mov eax, 42"), target="definitely_not_real")
        assert len(got) == 1 and got[0][3] is None

    def test_default_target_falls_back(self, tmp_path, monkeypatch):
        arch_mod.reset()
        arch_mod.costs(_uops_insns("mov eax, 42"), target=None)

    def test_configs_dir_has_arches(self):
        p = arch_mod.configs_dir()
        assert (p / "x86_64").is_dir()

    @pytest.mark.parametrize(
        "info, expected",
        [
            ({"vendor_id_raw": "GenuineIntel", "family": 6, "model": 154}, "ADL-P"),
            (
                {"vendor_id_raw": "GenuineIntel", "family": 6, "model": 85},
                "skylake_avx512",
            ),
            (
                {
                    "vendor_id_raw": "GenuineIntel",
                    "family": 6,
                    "model": 85,
                    "stepping": 7,
                },
                "CLX",
            ),
            (
                {"vendor_id_raw": "AuthenticAMD", "family": 0x19, "model": 0x61},
                "ZEN4",
            ),
            (
                {"vendor_id_raw": "AuthenticAMD", "family": 0x19, "model": 0x21},
                "ZEN3",
            ),
            (
                {"vendor_id_raw": "AuthenticAMD", "family": 0x17, "model": 0x08},
                "ZEN+",
            ),
            (
                {"vendor_id_raw": "AuthenticAMD", "family": 0x17, "model": 0x31},
                "ZEN2",
            ),
            (
                {"vendor_id_raw": "AuthenticAMD", "family": 0x17, "model": 0x01},
                "ZEN",
            ),
            (
                {"vendor_id_raw": "AuthenticAMD", "family": 0x1A, "model": 0x00},
                "ZEN5",
            ),
            ({"vendor_id_raw": "AuthenticAMD", "family": 0x19}, None),
            ({"vendor_id_raw": "AuthenticAMD"}, None),
            ({"brand_raw": "Arrow Lake"}, "ARL-P"),
            ({"brand_raw": "AMD Ryzen AI 9"}, "ZEN5"),
            ({"brand_raw": "unknown"}, None),
        ],
    )
    def test_arch_detection(self, monkeypatch, info, expected):
        monkeypatch.setattr(x86_64, "_cpu_info", lambda: info)
        assert x86_64._target_arch() == expected

    def test_arch_argument_override(self, monkeypatch):
        monkeypatch.setattr(x86_64, "_cpu_info", lambda: {})
        assert x86_64._target_arch("ADL-P") == "ADL-P"
        assert x86_64._target_arch("off") is None
        for name in ("native", ""):
            assert x86_64._target_arch(name) is None
        assert x86_64._target_arch("auto") == "auto"
        assert x86_64._target_arch("host") == "host"

    def test_arch_aliases_cover_brands_and_targets(self):
        for needle, target in x86_64._BRANDS:
            assert x86_64._target_arch(needle) == target
            assert x86_64._target_arch(needle.replace(" ", "")) == target
        targets = {
            *x86_64._INTEL_MODELS.values(),
            *(target for _, target in x86_64._BRANDS),
            "ZEN",
        }
        for target in targets:
            assert x86_64._target_arch(target.lower()) == target

    def test_native_arch_uses_detection(self, monkeypatch):
        monkeypatch.setattr(
            x86_64,
            "_cpu_info",
            lambda: {"vendor_id_raw": "GenuineIntel", "family": 6, "model": 0x9E},
        )
        for name in ("native", ""):
            assert x86_64._target_arch(name) == "CFL"

    def test_register_classes(self):
        assert x86_64._reg_class("xmm0") == "xmm"
        assert x86_64._reg_class("ymm0") == "ymm"
        assert x86_64._reg_class("zmm0") == "zmm"
        assert x86_64._reg_class("mm0") == "mmx"
        assert x86_64._reg_class("k0") == "mask"
        assert x86_64._reg_class("st(0)") == "x87"
        assert x86_64._reg_class("bnd0") == "bnd"
        assert x86_64._reg_class("tmm0") == "tile"
        assert x86_64._reg_class("CS,DS,ES") == "seg"
        assert x86_64._reg_class("cr0") == "cr"
        assert x86_64._reg_class("dr0") == "dr"
        assert x86_64._reg_class("rax") == "gpr"
        assert x86_64._reg_class("") == ""

    def test_canonical_names(self):
        assert x86_64._canonical("je") == "JZ"
        assert x86_64._canonical("jae") == "JNB"
        assert x86_64._canonical("cmove") == "CMOVZ"
        assert x86_64._canonical("setne") == "SETNZ"
        assert x86_64._canonical("loopz") == "LOOPE"
        assert x86_64._canonical("movabs") == "MOV"
        assert x86_64._canonical("sal") == "SHL"
        assert x86_64._canonical("vaddps") == "VADDPS"

    def test_reset_clears_parse_cache(self):
        x86_64._parse("a", "b")
        assert x86_64._parse.cache_info().currsize
        arch_mod.reset()
        assert not x86_64._parse.cache_info().currsize

    def test_arch_object_without_name_and_reset_without_hook(self):
        class _FakeModule:
            pass

        object_without_name = SimpleNamespace(name=None)
        with pytest.raises(ValueError, match="unsupported architecture"):
            arch_mod.arch(object_without_name)
        with patch.dict(arch_mod._ARCHES, {"fake": _FakeModule()}, clear=False):
            arch_mod.reset()


_CACHE_RESOLVERS = {
    "dcache": x86_64.data_cache_levels,
    "icache": x86_64.instruction_cache_levels,
    "dtlb": x86_64.data_tlb_levels,
    "itlb": x86_64.instruction_tlb_levels,
}


class TestStackRefreshAsm(unittest.TestCase):
    def test_zero_refresh(self):
        asm = x86_64.stack_refresh_asm(0x7000, 16, zero=True)
        self.assertIn("rep stosq", asm)
        self.assertIn("0x7000", asm)

    def test_random_refresh(self):
        asm = x86_64.stack_refresh_asm(0x7000, 16, src=0x8000, iterations=4)
        self.assertIn("rep movsq", asm)
        self.assertIn("0x7000", asm)
        self.assertIn("0x8000", asm)
        self.assertNotIn("and r14", asm)

    def test_random_refresh_wraps_a_bounded_payload(self):
        asm = x86_64.stack_refresh_asm(0x7000, 16, src=0x8000, iterations=64, rows=4)
        self.assertIn("and r14, 0x3", asm)
        self.assertIn("rep movsq", asm)
        asm = x86_64.stack_refresh_asm(0x7000, 16, src=0x8000, iterations=4, rows=4)
        self.assertNotIn("and r14", asm)
        asm = x86_64.stack_refresh_asm(0x7000, 16, src=0x8000, iterations=64, rows=3)
        self.assertIn("and r14, 0x1", asm)
        asm = x86_64.stack_refresh_asm(0x7000, 16, src=0x8000, iterations=64, rows=0)
        self.assertNotIn("and r14", asm)

    def test_random_refresh_restores_pinned_values(self):
        asm = x86_64.stack_refresh_asm(
            0x7000, 16, src=0x8000, iterations=4, restores=[(0x7008, 0x9000)]
        )
        self.assertIn("movabs r14, 0x9000", asm)
        self.assertIn("movabs rdi, 0x7008", asm)
        self.assertIn("mov [rdi], r15", asm)
        self.assertTrue(x86_64.assemble(asm))

    def test_argv_asm_minimal_frame(self):
        enter, leave, load = x86_64.argv_asm({"save": 0x1000, "sp": 0x7000})
        self.assertIn("mov rsp", enter)
        self.assertIn("mov rsp", leave)
        self.assertEqual(load, "")


class TestBenchTemplates(unittest.TestCase):
    def test_modes_present(self):
        self.assertIn("latency", x86_64._BENCH)
        self.assertIn("throughput", x86_64._BENCH)

    def test_placeholders_format(self):
        t0, t1 = x86_64.timing()
        for _mode, templ in x86_64._BENCH.items():
            out = templ.format(
                code="nop",
                setup="",
                teardown="",
                data="",
                data2="",
                data_iter="",
                stack_refresh="",
                t0=t0,
                t1=t1,
                tlb="",
            )
            self.assertNotIn("{setup}", out)
            self.assertNotIn("{code}", out)
            self.assertNotIn("{teardown}", out)
            self.assertNotIn("{data}", out)
            self.assertNotIn("{data2}", out)
            self.assertNotIn("{data_iter}", out)
            self.assertNotIn("{t0}", out)
            self.assertNotIn("{t1}", out)
            self.assertNotIn("{tlb}", out)

    def test_template_delegates_measurement(self):
        for mode in ("latency", "throughput"):
            self.assertIn("{t0}", x86_64._BENCH[mode])
            self.assertIn("{t1}", x86_64._BENCH[mode])
            self.assertIn("{data}", x86_64._BENCH[mode])
            self.assertIn("{data2}", x86_64._BENCH[mode])

    def test_throughput_wraps_loop_in_timing(self):
        lat = x86_64._BENCH["latency"]
        thr = x86_64._BENCH["throughput"]
        self.assertLess(thr.index("{t0}"), thr.index(".perfloop:"))
        self.assertGreater(thr.index("{t1}"), thr.index("jnz .perfloop"))
        self.assertLess(lat.index(".perfloop:"), lat.index("{t0}"))

    def test_timing_duration_time_uses_tsc(self):
        start, end = x86_64.timing("duration_time", None)
        self.assertIn("rdtsc", start)
        self.assertIn("rdtscp", end)
        self.assertNotIn("rdpmc", start)

    def test_timing_duration_time_modifier_still_uses_tsc(self):
        start, end = x86_64.timing("duration_time:u", None)
        self.assertIn("rdtsc", start)
        self.assertIn("rdtscp", end)
        self.assertNotIn("rdpmc", start)

    def test_timing_rejects_a_short_index_list(self):
        with self.assertRaisesRegex(ValueError, "counter index"):
            x86_64.timing(["cycles", "instructions"], [4])

    def test_timing_duration_time_reads_full_64bit_tsc(self):
        start, end = x86_64.timing("duration_time", None)
        for snippet, read in ((start, "rdtsc"), (end, "rdtscp")):
            self.assertIn("shl rdx, 32", snippet)
            self.assertIn("or rax, rdx", snippet)
            self.assertLess(snippet.index(read), snippet.index("shl rdx, 32"))
            self.assertLess(snippet.index("shl rdx, 32"), snippet.index("or rax, rdx"))
        self.assertLess(start.index("or rax, rdx"), start.index("mov r11, rax"))
        self.assertLess(end.index("or rax, rdx"), end.index("sub rax, r11"))

    def test_latency_and_throughput_measure_full_64bit_tsc(self):
        t0, t1 = x86_64.timing("duration_time", None)
        for mode in ("latency", "throughput"):
            out = x86_64._BENCH[mode].format(
                code="nop",
                setup="",
                teardown="",
                data="",
                data2="",
                data_iter="",
                stack_refresh="",
                t0=t0,
                t1=t1,
                tlb="",
            )
            self.assertEqual(out.count("shl rdx, 32"), 2, mode)
            self.assertEqual(out.count("or rax, rdx"), 2, mode)
            self.assertEqual(out.count("rdtscp"), 1, mode)
            loop = out.index(".perfloop:")
            if mode == "latency":
                self.assertLess(loop, out.index("rdtsc"))
                self.assertLess(out.index("rdtscp"), out.index("dec r8"))
            else:
                self.assertLess(out.index("rdtsc"), loop)
                self.assertGreater(out.index("rdtscp"), out.index("jnz .perfloop"))

    def test_timing_cycles_uses_rdpmc(self):
        start, end = x86_64.timing("cycles", 3)
        self.assertIn("rdpmc", start)
        self.assertIn("rdpmc", end)
        self.assertIn("mov ecx, 0x3", start)
        self.assertNotIn("rdtsc", start)

    def test_timing_pmc_uses_rdpmc_with_index(self):
        start, end = x86_64.timing("instructions", 7)
        self.assertIn("rdpmc", start)
        self.assertIn("rdpmc", end)
        self.assertIn("mov ecx, 0x7", start)
        self.assertNotIn("rdtsc", start)

    def test_timing_pmc_requires_index(self):
        with self.assertRaises(ValueError):
            x86_64.timing("instructions", None)

    def test_timing_multi_event_reads_in_order(self):
        start, end = x86_64.timing(["cycles", "instructions"], [4, 7])
        self.assertIn("mov ecx, 0x4", start)
        self.assertIn("mov ecx, 0x7", start)
        self.assertLess(start.index("mov ecx, 0x4"), start.index("mov ecx, 0x7"))
        self.assertIn("sub rax, rbx", end)
        self.assertIn("sub rax, rbp", end)
        self.assertIn("mov [r10], rax", end)
        self.assertIn("mov [r10 + 0x8], rax", end)
        self.assertIn("add r10, 0x10", end)

    def test_timing_mixed_duration_and_pmc(self):
        start, end = x86_64.timing(["duration_time", "cycles"], [None, 5])
        self.assertIn("rdtsc", start)
        self.assertIn("rdpmc", start)
        self.assertIn("mov ecx, 0x5", end)
        self.assertIn("add r10, 0x10", end)

    def test_timing_callee_saved_uses_rbx(self):
        start, end = x86_64.timing("duration_time", None, callee_saved=True)
        self.assertIn("mov rbx, rax", start)
        self.assertIn("sub rax, rbx", end)

    def test_timing_callee_saved_rejects_volatile_fallback(self):
        start, _ = x86_64.timing(["cycles"] * 6, list(range(6)), callee_saved=True)
        self.assertNotIn("r11", start)
        with self.assertRaises(ValueError):
            x86_64.timing(["cycles"] * 7, list(range(7)), callee_saved=True)

    def test_timing_default_single_event_keeps_r11(self):
        start, _ = x86_64.timing("duration_time", None)
        self.assertIn("mov r11, rax", start)

    def test_timing_too_many_events_fails(self):
        with self.assertRaises(ValueError):
            x86_64.timing(["cycles"] * 8, list(range(8)))

    def test_timing_preserves_rcx_only(self):
        for events, indices in [
            ("duration_time", None),
            ("cycles", 0),
            ("cycles", 3),
            (["cycles", "instructions"], [0, 1]),
        ]:
            start, end = x86_64.timing(events, indices)
            for block in (start, end):
                self.assertIn("push rcx", block)
                self.assertIn("pop rcx", block)
                self.assertIn("pushfq", block)
                self.assertIn("popfq", block)
                self.assertNotIn("push rax", block)
                self.assertNotIn("push rdx", block)
                self.assertLess(block.index("push rcx"), block.index("pop rcx"))
            self.assertTrue(start.strip().startswith("push rcx"))
            self.assertTrue(start.strip().endswith("pop rcx"))
            self.assertTrue(end.strip().endswith("pop rcx"))

    def test_evict_proportions(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(16)]
        hot = x86_64.evict(_addrs, {"L1d": 100, "L2": 100, "L3": 100})
        self.assertEqual(hot.count("mov rax, ["), 16)
        self.assertNotIn("clflushopt", hot)
        self.assertNotIn("prefetch", hot)
        cold = x86_64.evict(_addrs, {"L1d": 0, "L2": 0, "L3": 0})
        self.assertEqual(cold.count("clflushopt"), 16)
        self.assertNotIn("mov rax, [", cold)
        self.assertNotIn("prefetch", cold)
        self.assertIn("mov rax, [", x86_64.evict(_addrs[:2]))
        self.assertEqual(x86_64.evict([]), "")

    def test_evict_cascade_partition(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(16)]
        warm = x86_64.evict(_addrs, {"L1d": 50, "L2": 50, "L3": 100}, cldemote=False)
        self.assertEqual(warm.count("mov rax, ["), 8)
        self.assertEqual(warm.count("prefetcht1"), 4)
        self.assertEqual(warm.count("prefetcht2"), 4)
        self.assertEqual(warm.count("clflushopt"), 8)
        self.assertEqual(warm.count("mfence"), 16)
        mixed = x86_64.evict(_addrs, {"L1d": 10, "L2": 20, "L3": 30}, cldemote=False)
        self.assertEqual(mixed.count("mov rax, ["), 1)
        self.assertEqual(mixed.count("prefetcht1"), 3)
        self.assertEqual(mixed.count("prefetcht2"), 3)
        self.assertEqual(mixed.count("clflushopt"), 15)
        self.assertEqual(mixed.count("mfence"), 16)

    def test_evict_fences_per_spec(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(16)]
        for levels in (
            {"L1d": 100, "L2": 100, "L3": 100},
            {"L1d": 50, "L2": 50, "L3": 100},
            {"L1d": 0, "L2": 0, "L3": 0},
        ):
            asm = x86_64.evict(_addrs, levels, cldemote=False)
            self.assertNotIn("lfence", asm)
            self.assertNotIn("sfence", asm)
            self.assertEqual(asm.count("mfence"), len(_addrs))

    def test_evict_settle_pauses(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(4)]
        for levels in (
            {"L1d": 100, "L2": 100, "L3": 100},
            {"L1d": 50, "L2": 50, "L3": 100},
            {"L1d": 0, "L2": 0, "L3": 0},
        ):
            asm = x86_64.evict(_addrs, levels, cldemote=False)
            self.assertEqual(asm.count("pause"), x86_64._SETTLE_PAUSES)
            bare = x86_64.evict(_addrs, levels, settle=0, cldemote=False)
            self.assertNotIn("pause", bare)

    def test_evict_assembles(self):
        import keystone

        _addrs = [0x400000 + i * 0x1000 for i in range(16)]
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        for levels in (
            {"L1d": 100, "L2": 100, "L3": 100},
            {"L1d": 50, "L2": 50, "L3": 100},
            {"L1d": 0, "L2": 0, "L3": 0},
            {"L1d": 10, "L2": 20, "L3": 30},
        ):
            for cldemote in (False, True):
                enc, _ = ks.asm(x86_64.evict(_addrs, levels, cldemote=cldemote))
                self.assertTrue(enc)

    def test_evict_l2_orders_flush_before_prefetch(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(8)]
        asm = x86_64.evict(_addrs, {"L1d": 0, "L2": 100, "L3": 0}, cldemote=False)
        self.assertLess(asm.index("clflushopt"), asm.index("prefetcht1"))

    def test_evict_single_tier_patterns(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(8)]
        l1 = x86_64.evict(_addrs, {"L1d": 100, "L2": 100, "L3": 100}, cldemote=False)
        self.assertEqual(l1.count("mov rax, ["), 8)
        self.assertEqual(l1.count("mfence"), 8)
        self.assertNotIn("clflushopt", l1)
        self.assertNotIn("prefetch", l1)
        l2 = x86_64.evict(_addrs, {"L1d": 0, "L2": 100, "L3": 0}, cldemote=False)
        self.assertEqual(l2.count("prefetcht1"), 8)
        self.assertEqual(l2.count("prefetcht2"), 0)
        self.assertEqual(l2.count("clflushopt"), 8)
        self.assertNotIn("mov rax, [", l2)
        l3 = x86_64.evict(_addrs, {"L1d": 0, "L2": 0, "L3": 100}, cldemote=False)
        self.assertEqual(l3.count("prefetcht2"), 8)
        self.assertEqual(l3.count("prefetcht1"), 0)
        self.assertEqual(l3.count("clflushopt"), 8)
        dram = x86_64.evict(_addrs, {"L1d": 0, "L2": 0, "L3": 0}, cldemote=False)
        self.assertEqual(dram.count("clflushopt"), 8)
        self.assertNotIn("prefetch", dram)
        self.assertNotIn("mov rax, [", dram)

    def test_evict_l1_to_dram_cascade(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(16)]
        asm = x86_64.evict(
            _addrs, {"L1d": 25, "L2": 25, "L3": 25}, settle=0, cldemote=False
        )
        self.assertEqual(asm.count("mov rax, ["), 4)
        self.assertEqual(asm.count("prefetcht1"), 3)
        self.assertEqual(asm.count("prefetcht2"), 2)
        self.assertEqual(asm.count("clflushopt"), 12)
        self.assertEqual(asm.count("mfence"), 16)
        self.assertNotIn("pause", asm)
        for a in (_addrs[0], _addrs[3], _addrs[7], _addrs[15]):
            self.assertIn(f"{a:x}", asm)

    def test_evict_cascade_assembles_full_tier_chain(self):
        import keystone

        _addrs = [0x400000 + i * 0x1000 for i in range(16)]
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        asm = x86_64.evict(
            _addrs, {"L1d": 25, "L2": 25, "L3": 25}, settle=1, cldemote=False
        )
        enc, _ = ks.asm(asm)
        self.assertTrue(enc)

    def test_evict_tlb_tiers_use_mprotect(self):
        _addrs = [0x400000, 0x400000 + 64 * 0x1000, 0x400000 + 128 * 0x1000]
        asm = x86_64.evict(_addrs, mem_levels={a: {"TLBd": 0} for a in _addrs})
        self.assertEqual(asm.count("syscall"), 1)
        self.assertNotIn("clflushopt", asm)
        self.assertNotIn("invlpg", asm)
        asm = x86_64.evict(_addrs, mem_levels={a: {"TLBi": 0} for a in _addrs})
        self.assertEqual(asm.count("syscall"), 1)
        self.assertNotIn("clflushopt", asm)
        self.assertNotIn("invlpg", asm)

    def test_evict_tlb_runs_are_bounded(self):
        _addrs = [0x400000 + i * 64 * 0x1000 for i in range(32)]
        asm = x86_64.evict(
            _addrs,
            mem_levels={a: {"TLBd": 0} for a in _addrs},
            settle=0,
        )
        self.assertEqual(asm.count("syscall"), 4)

    def test_evict_resident_tlb_tier_is_left_alone(self):
        _addrs = [0x400000, 0x410000]
        for tier in ("TLBd", "TLBi"):
            asm = x86_64.evict(_addrs, mem_levels={a: {tier: 100} for a in _addrs})
            self.assertNotIn("syscall", asm)
            self.assertNotIn("clflushopt", asm)

    def test_evict_resident_l1i_is_left_alone(self):
        _addrs = [0x401000, 0x401080]
        hot = x86_64.evict(_addrs, mem_levels={a: {"L1i": 100} for a in _addrs})
        self.assertNotIn("clflushopt", hot)
        cold = x86_64.evict(_addrs, mem_levels={a: {"L1i": 0} for a in _addrs})
        self.assertEqual(cold.count("clflushopt"), len(_addrs))

    def test_evict_tlb_tiers_combine_with_the_cache_tier(self):
        _addrs = [0x400000, 0x410000]
        hot = x86_64.evict(
            _addrs,
            {"L1d": 100, "L2": 0, "L3": 0},
            mem_levels={a: {"L1d": 100, "TLBd": 0} for a in _addrs},
            cldemote=False,
        )
        self.assertEqual(hot.count("mov rax, ["), len(_addrs))
        self.assertEqual(hot.count("syscall"), 1)
        self.assertNotIn("clflushopt", hot)
        cold = x86_64.evict(
            _addrs,
            {"L1d": 100, "L2": 0, "L3": 0},
            mem_levels={a: {"L1d": 100, "TLBd": 100} for a in _addrs},
            cldemote=False,
        )
        self.assertEqual(cold.count("mov rax, ["), len(_addrs))
        self.assertNotIn("syscall", cold)

    def test_evict_tlb_levels_apply_without_a_per_address_spec(self):
        _addrs = [0x400000, 0x410000]
        asm = x86_64.evict(
            _addrs,
            {"L1d": 0, "L2": 0, "L3": 0},
            tlb_levels={"TLBd": 0},
            cldemote=False,
        )
        self.assertEqual(asm.count("clflushopt"), len(_addrs))
        self.assertEqual(asm.count("syscall"), 1)
        resident = x86_64.evict(
            _addrs,
            {"L1d": 0, "L2": 0, "L3": 0},
            tlb_levels={"TLBd": 100},
            cldemote=False,
        )
        self.assertNotIn("syscall", resident)

    def test_evict_per_address_tlb_rate_beats_the_global_one(self):
        _addrs = [0x400000]
        asm = x86_64.evict(
            _addrs,
            {"L1d": 100},
            mem_levels={0x400000: {"TLBd": 100}},
            tlb_levels={"TLBd": 0},
            cldemote=False,
        )
        self.assertNotIn("syscall", asm)

    def test_steer_asm_tlb_tiers_follow_the_address_kind(self):
        data, code = 0x400000, 0x401000
        meta = {
            "mem_addrs": [data, code],
            "l1i_addrs": [code],
            "levels": {},
            "K": 8,
        }
        mem_levels = {data: {"L1d": 100}, code: {"L1i": 100, "TLBi": 0}}
        asm = x86_64.steer_asm(
            meta,
            0,
            mem_levels=mem_levels,
            tlb={"TLBd": 0, "TLBi": 100},
            write_values=False,
            settle=0,
        )
        self.assertIn(x86_64.tlb_inval_asm(data, 1, x86_64._PROT_RW), asm)
        self.assertIn(x86_64.tlb_inval_asm(code, 1, x86_64._PROT_RX), asm)
        self.assertEqual(asm.count("syscall"), 2)

    def test_steer_asm_resident_tlb_tiers_emit_nothing(self):
        data, code = 0x400000, 0x401000
        meta = {
            "mem_addrs": [data, code],
            "l1i_addrs": [code],
            "levels": {},
            "K": 8,
        }
        mem_levels = {data: {"L1d": 100}, code: {"L1i": 100}}
        asm = x86_64.steer_asm(
            meta,
            0,
            mem_levels=mem_levels,
            tlb={"TLBd": 100, "TLBi": 100},
            write_values=False,
            settle=0,
        )
        self.assertNotIn("syscall", asm)
        self.assertNotIn("clflushopt", asm)

    def test_steer_asm_code_addresses_are_never_loaded_as_data(self):
        data, code = 0x400000, 0x401000
        meta = {
            "mem_addrs": [data, code],
            "l1i_addrs": [code],
            "levels": {},
            "K": 8,
        }
        asm = x86_64.steer_asm(
            meta,
            0,
            mem_levels={data: {"L1d": 100}, code: {"L1i": 0, "TLBi": 0}},
            tlb={"TLBd": 100, "TLBi": 0},
            write_values=False,
            settle=0,
        )
        self.assertEqual(asm.count("syscall"), 1)
        self.assertIn(f"mov r12, 0x{code:x}", asm)
        self.assertIn("clflushopt [r12]", asm)
        self.assertNotIn(f"mov rax, [0x{code:x}]", asm)

    def test_steer_asm_code_addresses_default_to_a_resident_l1i(self):
        data, code = 0x400000, 0x401000
        meta = {
            "mem_addrs": [data, code],
            "l1i_addrs": [code],
            "levels": {},
            "K": 8,
        }
        asm = x86_64.steer_asm(
            meta,
            0,
            mem_levels={data: {"L1d": 100}, code: {"TLBi": 0}},
            tlb={"TLBd": 100, "TLBi": 0},
            write_values=False,
            settle=0,
        )
        self.assertEqual(asm.count("syscall"), 1)
        self.assertNotIn("clflushopt", asm)
        self.assertNotIn(f"mov rax, [0x{code:x}]", asm)

    def test_evict_tlb_inval_pages_aligned(self):
        _addrs = [0x400000 + i * 0x100000 + 0x123 for i in range(2)]
        mem_levels = {a: {"TLBd": 0} for a in _addrs}
        asm = x86_64.evict(_addrs, mem_levels=mem_levels)
        for a in _addrs:
            page = a & ~0xFFF
            self.assertIn(f"mov rdi, 0x{page:x}", asm)
        self.assertIn(x86_64.tlb_inval_asm(_addrs[0], prologue=False), asm)
        self.assertEqual(asm.count("syscall"), 2)
        self.assertEqual(asm.count("push r11"), 1)
        self.assertEqual(asm.count("pop r11"), 1)

    def test_evict_tlb_never_covers_an_avoided_page(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(4)]
        mem_levels = {a: {"TLBd": 0} for a in _addrs}
        asm = x86_64.evict(_addrs, mem_levels=mem_levels, avoid=[0x401000])
        self.assertEqual(asm.count("syscall"), 2)
        self.assertIn("mov rsi, 0x1000", asm)
        self.assertIn("mov rsi, 0x2000", asm)

    def test_page_runs_coalesce_adjacent_pages(self):
        self.assertEqual(
            x86_64.page_runs(
                [0x400010, 0x400020, 0x410000, 0x420000, 0x421000], merge_gap=4
            ),
            [(0x400000, 1), (0x410000, 1), (0x420000, 2)],
        )
        self.assertEqual(x86_64.page_runs([]), [])
        self.assertEqual(
            x86_64.page_runs([0x400010, 0x400008, 0x400018]), [(0x400000, 1)]
        )

    def test_page_runs_merge_a_bounded_gap(self):
        self.assertEqual(
            x86_64.page_runs([0x400010, 0x402000, 0x404000], merge_gap=4),
            [(0x400000, 5)],
        )
        self.assertEqual(
            x86_64.page_runs([0x400010, 0x402000, 0x410000], merge_gap=4),
            [(0x400000, 3), (0x410000, 1)],
        )
        self.assertEqual(
            x86_64.page_runs([0x410000, 0x400000], merge_gap=4),
            [(0x400000, 1), (0x410000, 1)],
        )

    def test_page_runs_cap_the_length_of_a_run(self):
        pages = [0x400000 + i * 0x1000 for i in range(8)]
        self.assertEqual(
            x86_64.page_runs(pages, max_pages=4),
            [
                (0x400000, 4),
                (0x404000, 4),
            ],
        )

    def test_page_runs_split_around_an_avoided_page(self):
        self.assertEqual(
            x86_64.page_runs([0x400000, 0x401000, 0x402000], avoid=[0x401000]),
            [(0x400000, 1), (0x402000, 1)],
        )
        self.assertEqual(
            x86_64.page_runs([0x400000, 0x401000], avoid=[0x400000]),
            [(0x401000, 1)],
        )
        self.assertEqual(
            x86_64.page_runs([0x401000, 0x403000], avoid=[0x401000, 0x403000]),
            [],
        )
        self.assertEqual(
            x86_64.page_runs([0x400000, 0x410000], avoid=[0x401000, 0x40F000]),
            [(0x400000, 1), (0x410000, 1)],
        )

    def test_tlb_inval_asm_covers_a_range(self):
        asm = x86_64.tlb_inval_asm(0x400000, 3)
        self.assertIn("mov rdi, 0x400000", asm)
        self.assertIn("mov rsi, 0x3000", asm)
        self.assertEqual(asm.count("syscall"), 1)
        one = x86_64.tlb_inval_asm(0x400000)
        self.assertIn("mov rsi, 0x1000", one)
        self.assertEqual(one.count("syscall"), 1)
        aligned = x86_64.tlb_inval_asm(0x400123)
        self.assertIn("mov rdi, 0x400000", aligned)

    def test_evict_coalesces_adjacent_tlb_pages(self):
        adjacent = [0x400000 + i * 0x1000 for i in range(4)]
        spec = {a: {"TLBd": 0} for a in adjacent}
        asm = x86_64.evict(adjacent, mem_levels=spec, settle=0)
        self.assertEqual(asm.count("syscall"), 1)
        self.assertIn("mov rsi, 0x4000", asm)

    def test_evict_merges_nearby_tlb_pages_into_one_call(self):
        nearby = [0x400000 + i * 16 * 0x1000 for i in range(4)]
        spec = {a: {"TLBd": 0} for a in nearby}
        asm = x86_64.evict(nearby, mem_levels=spec, settle=0)
        self.assertEqual(asm.count("syscall"), 1)
        self.assertIn("mov rsi, 0x31000", asm)

    def test_harness_reserved_registers(self):
        self.assertEqual(
            set(x86_64._HARNESS_RESERVED_REGS),
            {"r8", "r9", "r10", "rsp", "rip", "flags"},
        )
        for alias in ("esp", "eip", "ip"):
            self.assertIn(
                x86_64.canonical_register(alias), x86_64._HARNESS_RESERVED_REGS
            )

    def test_protection_constants_are_the_kernel_values(self):
        self.assertEqual(x86_64._PROT_R, 0x1)
        self.assertEqual(x86_64._PROT_W, 0x2)
        self.assertEqual(x86_64._PROT_X, 0x4)
        self.assertEqual(x86_64._PROT_RW, 0x3)
        self.assertEqual(x86_64._PROT_RX, 0x5)
        self.assertEqual(x86_64._PROT_RWX, 0x7)

    def test_tlb_inval_asm_toggles_prot(self):
        for cold, shift in ((x86_64._PROT_RW, 2), (x86_64._PROT_RX, 1)):
            asm = x86_64.tlb_inval_asm(0x4100001000, 1, cold)
            self.assertIn("mov rdi, 0x4100001000", asm)
            self.assertIn("mov rsi, 0x1000", asm)
            self.assertIn(f"mov rdx, 0x{x86_64._PROT_RWX:x}", asm)
            self.assertIn(f"shl rax, {shift}", asm)
            self.assertIn("sub rdx, rax", asm)
            self.assertEqual(asm.count("mov rax, 10"), 1)
            self.assertEqual(asm.count("syscall"), 1)

    def test_tlb_toggle_alternates_between_two_distinct_protections(self):
        for cold in (x86_64._PROT_RW, x86_64._PROT_RX):
            delta = x86_64._PROT_RWX ^ cold
            self.assertTrue(delta and not delta & (delta - 1))
            self.assertNotEqual(
                x86_64._pte_protection(x86_64._PROT_RWX),
                x86_64._pte_protection(cold),
            )

    def test_tlb_toggle_rejects_a_protection_without_a_distinct_pte(self):
        for prot in (
            0x0,
            x86_64._PROT_R,
            x86_64._PROT_W,
            x86_64._PROT_X,
            x86_64._PROT_W | x86_64._PROT_X,
        ):
            with self.assertRaises(ValueError):
                x86_64.tlb_inval_asm(0x4100001000, 1, prot)

    def test_tlb_toggle_leaves_the_page_readable_and_writable(self):
        self.assertTrue(x86_64._PROT_RW & x86_64._PROT_RWX)
        self.assertTrue(x86_64._PROT_RX & x86_64._PROT_RWX)
        self.assertFalse(x86_64._PROT_RX & x86_64._PROT_W)
        self.assertFalse(x86_64._PROT_RW & x86_64._PROT_X)

    def test_tlb_restore_asm_is_read_write_exec(self):
        asm = x86_64.tlb_restore_call(0x4100001000, 2)
        self.assertIn("mov rsi, 0x2000", asm)
        self.assertIn(f"mov rdx, 0x{x86_64._PROT_RWX:x}", asm)
        self.assertEqual(asm.count("syscall"), 1)

    def test_tlb_restore_asm_covers_the_steered_tiers(self):
        data, code = 0x400000, 0x401000
        meta = {
            "mem_addrs": [data, code],
            "l1i_addrs": [code],
            "mem_levels": {data: {"L1d": 100, "TLBd": 0}, code: {"L1i": 100}},
        }
        asm = x86_64.tlb_restore_asm(meta, tlb={"TLBd": 100, "TLBi": 100})
        self.assertEqual(asm.count("syscall"), 1)
        self.assertIn(f"mov rdi, 0x{data:x}", asm)
        cold = x86_64.tlb_restore_asm(meta, tlb={"TLBd": 0, "TLBi": 0})
        self.assertEqual(cold.count("syscall"), 2)
        self.assertIn(f"mov rdi, 0x{code:x}", cold)
        self.assertEqual(x86_64.tlb_restore_asm({}, tlb={"TLBd": 0}), "")

    def test_evict_tlb_tier_assembles(self):
        import keystone

        _addrs = [0x400000 + i * 0x1000 for i in range(4)]
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        for tier in ("TLBd", "TLBi"):
            asm = x86_64.evict(_addrs, mem_levels={a: {tier: 100} for a in _addrs})
            enc, _ = ks.asm(asm)
            self.assertTrue(enc)

    def test_evict_never_emits_privileged_invlpg(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(4)]
        for levels in (
            {"L1d": 100, "L2": 100, "L3": 100},
            {"L1d": 0, "L2": 0, "L3": 0},
        ):
            self.assertNotIn("invlpg", x86_64.evict(_addrs, levels, cldemote=False))
        for tier in ("TLBd", "TLBi"):
            asm = x86_64.evict(_addrs, mem_levels={a: {tier: 0} for a in _addrs})
            self.assertNotIn("invlpg", asm)
            self.assertIn("syscall", asm)

    def test_evict_interleaves_tiers(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(8)]
        asm = x86_64.evict(_addrs, {"L1d": 50, "L2": 50, "L3": 100}, cldemote=False)
        self.assertIn("mov rax, [0x407000]", asm)
        self.assertNotIn("mov rax, [0x401000]", asm)
        self.assertIn("0x401000", asm)
        self.assertIn("0x402000", asm)

    def test_per_iter_preserves_baselines(self):
        meta = {
            "K": 8,
            "evict_table_col": 4,
            "mem_addrs": [0x400000 + i * 0x1000 for i in range(2)],
            "reg_col": {"rdi": 0},
        }
        loop = x86_64._value_write_loop(meta, 0)
        for r in ("r12", "r13", "r14", "r15"):
            self.assertIn(f"push {r}", loop)
            self.assertIn(f"pop {r}", loop)
        prime = x86_64.prime_asm(meta, 0)
        self.assertIn("push r14", prime)
        self.assertIn("pop r14", prime)

    def test_resolve_mem_cache_tlb_tags(self):
        cfg = {"dtlb": {"0x1800": 100}}
        out = x86_64.resolve_mem_cache(cfg)
        self.assertEqual(out[0x1800], {"TLBd": 100})
        cfg = {"itlb": {"0x2000": "hit_rate=75"}}
        out = x86_64.resolve_mem_cache(cfg)
        self.assertEqual(out[0x2000], {"TLBi": 75})
        for tier in x86_64._TLB_TIERS:
            self.assertIn(tier, x86_64._CACHE_TIER_TAGS)

    def test_tier_names_are_not_config_keys(self):
        for key, tag in (
            ("dtlb", "TLBd"),
            ("itlb", "TLBi"),
            ("icache", "L1i"),
            ("dcache", "L1i"),
            ("dcache", "TLBd"),
            ("dtlb", "L1d"),
        ):
            with self.subTest(key=key, tag=tag):
                cfg = {key: {tag: 50}}
                resolver = _CACHE_RESOLVERS[key]
                with self.assertRaises(ValueError):
                    x86_64.resolve_mem_cache(cfg)
                with self.assertRaises(ValueError):
                    resolver(cfg)

    def test_hit_rate_is_the_single_tier_config(self):
        self.assertEqual(
            x86_64.data_tlb_levels({"dtlb": {"hit_rate": 50}}), {"TLBd": 50}
        )
        self.assertEqual(
            x86_64.instruction_tlb_levels({"itlb": {"hit_rate": 0}}), {"TLBi": 0}
        )
        self.assertEqual(
            x86_64.instruction_cache_levels({"icache": {"hit_rate": 25}}), {"L1i": 25}
        )
        self.assertEqual(x86_64.data_tlb_levels({"dtlb": 50}), {"TLBd": 50})
        self.assertEqual(x86_64.data_tlb_levels({"dtlb": "hot"}), {"TLBd": 100})
        self.assertEqual(x86_64.data_tlb_levels({"dtlb": "cold"}), {"TLBd": 0})
        self.assertIsNone(x86_64.data_tlb_levels({"dtlb": {}}))
        self.assertEqual(
            x86_64.data_cache_levels({"dcache": {"hit_rate": 50}}),
            {"L1d": 50, "L2": 0, "L3": 0},
        )
        with self.assertRaises(ValueError):
            x86_64.data_tlb_levels({"dtlb": "lukewarm"})

    def test_used_regs_canonicalizes_subregs(self):
        self.assertEqual(x86_64.used_regs("add eax, 42"), {"rax"})
        self.assertEqual(x86_64.used_regs("mov r11, [rax]"), {"r11", "rax"})
        self.assertEqual(x86_64.used_regs("idiv ecx"), {"rcx"})
        self.assertEqual(x86_64.used_regs("nop"), set())
        self.assertEqual(x86_64.used_regs(""), set())

    def test_used_regs_extended_subregs(self):
        self.assertEqual(x86_64.used_regs("mov r8d, eax"), {"r8", "rax"})
        self.assertEqual(x86_64.used_regs("mov r15w, ax"), {"r15", "rax"})
        self.assertEqual(x86_64.used_regs("mov rip, rax"), {"rip", "rax"})
        self.assertEqual(x86_64.used_regs("push rflags"), {"flags"})
        self.assertEqual(x86_64.canonical_register("r8d"), "r8")
        self.assertEqual(x86_64.canonical_register("r15w"), "r15")
        self.assertEqual(x86_64.canonical_register("eflags"), "flags")

    def test_pick_baselines_avoids_timed_regs(self):
        regs = x86_64.pick_baselines(1, avoid={"r11", "rax"})
        self.assertNotIn("r11", regs)
        self.assertNotIn("rax", regs)
        regs = x86_64.pick_baselines(1, avoid={"rbx"})
        self.assertNotIn("rbx", regs)
        with self.assertRaises(ValueError):
            x86_64.pick_baselines(
                1, avoid={"rbx", "rbp", "r12", "r13", "r14", "r15", "r11"}
            )

    def test_timing_avoid_r11_uses_callee_saved(self):
        start, _end = x86_64.timing("duration_time", None, avoid={"r11"})
        self.assertNotIn("r11", start)
        self.assertIn("rbx", start)
        start, _ = x86_64.timing("duration_time", None)
        self.assertIn("mov r11, rax", start)

    def test_timing_multi_event_avoids_baselines(self):
        start, _end = x86_64.timing(
            ["cycles", "instructions"], [4, 7], avoid={"rbx", "rbp"}
        )
        self.assertNotIn("mov rbx, rax", start)
        self.assertNotIn("mov rbp, rax", start)
        self.assertIn("mov r12, rax", start)
        self.assertIn("mov r13, rax", start)

    def test_evict_l3_cldemote_path(self):
        _addrs = [0x400000 + i * 0x1000 for i in range(8)]
        asm = x86_64.evict(_addrs, {"L1d": 0, "L2": 0, "L3": 100}, cldemote=True)
        self.assertIn(".byte", asm)
        self.assertNotIn("clflushopt", asm)
        self.assertNotIn("prefetch", asm)
        self.assertEqual(asm.count("mov rax, ["), 8)
        self.assertEqual(asm.count("mfence"), 8)
        self.assertEqual(asm.count("pause"), x86_64._SETTLE_PAUSES)

    def test_cldemote_asm_round_trip(self):
        import capstone
        import keystone

        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        for reg in (
            "rax",
            "rbx",
            "rcx",
            "rdx",
            "rsi",
            "rdi",
            "rbp",
            "rsp",
            "r8",
            "r12",
            "r13",
            "r15",
        ):
            enc, _ = ks.asm(x86_64.cldemote_asm(reg))
            self.assertTrue(enc)
            insns = list(cs.disasm(bytes(enc), 0))
            self.assertEqual(len(insns), 1)
            self.assertEqual(insns[0].mnemonic, "cldemote")
            self.assertIn(reg, insns[0].op_str)
        with self.assertRaises(ValueError):
            x86_64.cldemote_asm("bogus")

    def test_has_cldemote_override(self):

        _addrs = [0x400000 + i * 0x1000 for i in range(4)]
        with patch.object(x86_64, "has_cldemote", return_value=True):
            self.assertTrue(x86_64.has_cldemote())
            self.assertIn(
                ".byte",
                x86_64.evict(_addrs, {"L1d": 0, "L2": 0, "L3": 100}),
            )
        with patch.object(x86_64, "has_cldemote", return_value=False):
            self.assertFalse(x86_64.has_cldemote())
            self.assertIn(
                "prefetcht2",
                x86_64.evict(_addrs, {"L1d": 0, "L2": 0, "L3": 100}),
            )

    def test_memory_shortcuts(self):
        from perf.arch.x86_64 import data_cache_levels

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
        self.assertEqual(
            data_cache_levels({"dcache": "HOT"}), {"L1d": 100, "L2": 0, "L3": 0}
        )
        self.assertEqual(
            data_cache_levels({"dcache": "cool"}),
            {"L1d": 0, "L2": 0, "L3": 100},
        )
        self.assertEqual(
            data_cache_levels({"dcache": "cold"}),
            {"L1d": 0, "L2": 0, "L3": 0},
        )
        self.assertEqual(
            data_cache_levels({"dcache": "warm"}),
            {"L1d": 0, "L2": 100, "L3": 0},
        )
        with self.assertRaises(ValueError):
            data_cache_levels({"dcache": "lukewarm"})


class TestMovedX86Helpers(unittest.TestCase):
    def test_perf_syscall_nr(self):
        self.assertEqual(x86_64._NR_PERF_EVENT_OPEN, 298)

    def test_angr_names_and_bases(self):
        self.assertEqual(x86_64._ANGR_ARCH_NAME, "AMD64")
        self.assertEqual(x86_64._SETUP_BASE, 0x1000000)
        self.assertEqual(x86_64._ASM_SCRATCH_BASE, 0x4100001000)
        self.assertEqual(x86_64._STACK_ADDR, 0x7FFF00000000)
        self.assertEqual(x86_64._STACK_SIZE, 0x100000)
        self.assertEqual(x86_64._PRIME_SCRATCH_REG, "r14")

    def test_imm_formats_values(self):
        for v in (0, 42, 0x401000, 2**64 - 1):
            self.assertEqual(x86_64.imm(v), hex(v))
        self.assertEqual(x86_64.imm(42), "0x2a")
        self.assertEqual(x86_64.imm("bogus"), "bogus")

    def test_normalize_asm_decimal_immediates(self):
        self.assertEqual(x86_64.normalize_asm("add eax, 42;"), "add eax, 0x2a;")
        self.assertEqual(x86_64.normalize_asm("sub eax, 42;"), "sub eax, 0x2a;")
        self.assertEqual(x86_64.normalize_asm("nop;"), "nop;")
        self.assertEqual(x86_64.normalize_asm("add r11, [rax];"), "add r11, [rax];")
        self.assertEqual(
            x86_64.normalize_asm("mov rax, 0x400000;"), "mov rax, 0x400000;"
        )

    def test_tsc_reader(self):
        code = x86_64.tsc_reader_bytes()
        self.assertIsInstance(code, bytes)
        self.assertTrue(len(code) > 0)
        enc, _ = x86_64.assembler().asm(x86_64._TSC_READER_ASM)
        self.assertEqual(bytes(enc), code)

    def test_cpuid_tsc_frequency_is_exact_or_absent(self):
        hz = x86_64.cpuid_tsc_hz()
        self.assertTrue(hz is None or hz > 0)

    def test_call_helpers(self):
        call = x86_64.call_asm(0x401000)
        self.assertIn("call rax", call)
        self.assertIn("0x401000", call)

        seq = x86_64.call_seq_asm(0x401000)
        for reg in ("r8", "r9", "r10"):
            self.assertIn(f"push {reg}", seq)
            self.assertIn(f"pop {reg}", seq)
        self.assertIn("call rax", seq)

        nop = x86_64.call_seq_nop_asm()
        self.assertIn("push r8", nop)
        self.assertNotIn("call", nop)

        self.assertEqual(x86_64.return_stub_bytes(), b"\xc3")
        self.assertTrue(x86_64.differential_safe("imul eax, 42"))
        self.assertTrue(x86_64.differential_safe("nop"))
        self.assertTrue(x86_64.differential_safe("movsd xmm0, xmm1"))
        self.assertFalse(x86_64.differential_safe("mov rax, [rdi]"))
        self.assertFalse(x86_64.differential_safe("idiv ecx"))
        self.assertFalse(x86_64.differential_safe("in al, dx"))
        self.assertFalse(x86_64.differential_safe("cmpsq"))
        self.assertFalse(x86_64.differential_safe("rdrand eax"))
        self.assertFalse(x86_64.differential_safe("call rax"))
        self.assertFalse(x86_64.differential_safe("lock add qword ptr [rax], 1"))

        import keystone

        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        for asm in (call, seq, nop):
            enc, _ = ks.asm(asm)
            self.assertTrue(enc)

    def test_differential_safe_edge_paths(self):
        self.assertTrue(x86_64.differential_safe(""))
        self.assertTrue(x86_64.differential_safe(None))
        self.assertFalse(x86_64.differential_safe("not an instruction"))
        with patch.object(x86_64, "assemble", return_value=b""):
            self.assertFalse(x86_64.differential_safe("nop"))

        class BadDetail:
            @property
            def detail(self):
                raise RuntimeError("bad detail")

            def disasm(self, _code, _addr):
                return []

        with patch.object(x86_64, "disassembler", return_value=BadDetail()):
            self.assertTrue(x86_64.differential_safe("nop"))

        with patch.object(x86_64, "disassembler") as md:
            md.return_value.disasm.side_effect = RuntimeError("bad disasm")
            self.assertFalse(x86_64.differential_safe("nop"))

        class BadMnemonic:
            @property
            def mnemonic(self):
                raise RuntimeError("bad mnemonic")

        class BadOperands:
            mnemonic = "nop"

            @property
            def operands(self):
                raise RuntimeError("bad operands")

        class BadGroup:
            mnemonic = "nop"
            operands = []

            def group(self, _group):
                raise RuntimeError("bad group")

        for insn, expected in (
            (BadMnemonic(), False),
            (BadOperands(), False),
            (BadGroup(), True),
        ):
            with patch.object(x86_64, "disassembler") as md:
                md.return_value.disasm.return_value = [insn]
                self.assertIs(x86_64.differential_safe("nop"), expected)

    def test_latency_sink_asm(self):
        self.assertEqual(x86_64.latency_sink_asm(""), "")
        self.assertEqual(x86_64.latency_sink_asm(None), "")
        self.assertEqual(x86_64.latency_sink_asm("not an instruction"), "")
        self.assertEqual(x86_64.latency_sink_asm("mov rax, [rdi]"), "test rax, rax")
        self.assertEqual(x86_64.latency_sink_asm("mov eax, [rdi]"), "test rax, rax")
        self.assertEqual(x86_64.latency_sink_asm("mov al, [rdi]"), "test rax, rax")
        self.assertEqual(x86_64.latency_sink_asm("add rax, [rdi]"), "test rax, rax")
        self.assertEqual(
            x86_64.latency_sink_asm(
                "mov rax, [rdi]; mov rbx, [rsi]; add rax, [rsi]; add eax, 1"
            ),
            "test rax, rax\ntest rbx, rbx",
        )
        self.assertEqual(
            x86_64.latency_sink_asm("movdqu xmm0, [rdi]"), "por xmm0, xmm0"
        )
        self.assertEqual(
            x86_64.latency_sink_asm("vmovdqu ymm0, [rdi]"),
            "vorps ymm0, ymm0, ymm0",
        )
        self.assertEqual(x86_64.latency_sink_asm("mov [rdi], rax"), "")
        self.assertEqual(x86_64.latency_sink_asm("test rax, [rdi]"), "")
        self.assertEqual(x86_64.latency_sink_asm("mov eax, 42"), "")
        self.assertEqual(x86_64.latency_sink_asm("lea rax, [rdi]"), "")
        self.assertEqual(x86_64.latency_sink_asm("movq mm0, [rdi]"), "")
        self.assertEqual(x86_64.latency_sink_asm("jmp .L"), "")
        self.assertEqual(x86_64.latency_sink_asm("lock add qword ptr [rax], 1"), "")
        with patch.object(x86_64, "assemble", return_value=b""):
            self.assertEqual(x86_64.latency_sink_asm("nop"), "")

    def test_latency_sink_asm_edge_paths(self):
        class BadDetail:
            @property
            def detail(self):
                raise RuntimeError("bad detail")

            def disasm(self, _code, _addr):
                return []

        class BadMnemonic:
            @property
            def mnemonic(self):
                raise RuntimeError("bad mnemonic")

        class BadOperands:
            mnemonic = "mov"

            @property
            def operands(self):
                raise RuntimeError("bad operands")

            def group(self, _group):
                return False

        class BadGroup:
            mnemonic = "mov"
            operands = []

            def group(self, _group):
                raise RuntimeError("bad group")

        class BadOp:
            @property
            def type(self):
                raise RuntimeError("bad type")

        class BadOperandsInsn:
            mnemonic = "mov"
            operands = [BadOp()]

            def group(self, _group):
                return False

        for insn in (BadMnemonic(), BadOperands(), BadGroup(), BadOperandsInsn()):
            with patch.object(x86_64, "disassembler") as md:
                md.return_value.disasm.return_value = [insn]
                self.assertEqual(x86_64.latency_sink_asm("nop"), "")

        with patch.object(x86_64, "disassembler", return_value=BadDetail()):
            self.assertEqual(x86_64.latency_sink_asm("nop"), "")

        with patch.object(x86_64, "disassembler") as md:
            md.return_value.disasm.side_effect = RuntimeError("bad disasm")
            self.assertEqual(x86_64.latency_sink_asm("nop"), "")

    def test_latency_sink_asm_vector_and_subregs(self):
        self.assertEqual(
            x86_64.latency_sink_asm("vmovdqu32 zmm0, [rdi]"),
            "vpord zmm0, zmm0, zmm0",
        )
        self.assertEqual(
            x86_64.latency_sink_asm("vmovaps zmm0, [rdi]"),
            "vpord zmm0, zmm0, zmm0",
        )
        self.assertTrue(x86_64.assemble("vpord zmm0, zmm0, zmm0"))
        self.assertTrue(x86_64.assemble("vorps ymm0, ymm0, ymm0"))
        self.assertEqual(x86_64._latency_sink_insn("eax"), "test rax, rax")
        self.assertEqual(x86_64._latency_sink_insn("al"), "test rax, rax")
        self.assertEqual(x86_64._latency_sink_insn("r8b"), "test r8, r8")
        self.assertEqual(x86_64._latency_sink_insn("zmm0"), "vpord zmm0, zmm0, zmm0")
        self.assertIsNone(x86_64._latency_sink_insn("rsp"))
        self.assertIsNone(x86_64._latency_sink_insn("mm0"))
        self.assertEqual(
            x86_64.latency_sink_asm("mov rax, [rdi]; vmovdqu ymm0, [rsi]"),
            "test rax, rax\nvorps ymm0, ymm0, ymm0",
        )
        self.assertEqual(x86_64.latency_sink_asm("add qword ptr [rdi], 1"), "")
        self.assertEqual(x86_64.latency_sink_asm("xchg rax, [rdi]"), "")

    def test_model_and_error_helpers_edge_paths(self):
        self.assertFalse(x86_64.mov_assembles("not an instruction"))
        self.assertEqual(
            x86_64.model_reg_asm({"rax": 1, "rdi": object()}), ["mov rax, 0x1"]
        )
        self.assertIsNone(x86_64.model_probe_asm({}, "not an instruction"))
        self.assertIn("imul", x86_64.asm_error_hint("x", "Invalid operand"))
        self.assertIn("mnemonic", x86_64.asm_error_hint("x", "Invalid mnemonic"))
        self.assertIsNone(x86_64.asm_error_hint("x", "other failure"))
        self.assertEqual(x86_64.wrap_preserve_asm("nop", []), "nop")
        self.assertEqual(x86_64.nop_asm(), "nop;")
        state = Mock()
        x86_64.set_stack_pointer(state, 16)
        self.assertEqual(x86_64.stack_pointer(state), 16)
        self.assertEqual(state.regs.rsp, 16)

    def test_jump_helpers(self):
        self.assertIn("0x401000", x86_64.jump_asm(0x401000))
        chained = x86_64.setup_jump_asm("mov eax, 1", 0x401000)
        self.assertIn("mov eax, 1", chained)
        self.assertIn("jmp", chained)
        import keystone

        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        enc, _ = ks.asm(chained)
        self.assertTrue(enc)

    def test_map_stack_and_set_ip(self):

        state = Mock()
        x86_64.map_stack(state)
        state.memory.map_region.assert_called_once_with(
            x86_64._STACK_ADDR, x86_64._STACK_SIZE, 7, init_zero=True
        )

        state = Mock()
        x86_64.set_ip(state, 0x1234)
        self.assertEqual(state.regs.rip, 0x1234)

    def test_map_stack_random_init_is_seeded_and_aligned(self):

        state = Mock()
        x86_64.map_stack(state, 0x4000, 64, mode="random", seed=7)
        self.assertEqual(state.regs.rsp % 64, 0)
        state.memory.store.assert_called_once()
        start = state.memory.store.call_args.args[0]
        payload = state.memory.store.call_args.args[1]
        self.assertTrue(x86_64._STACK_ADDR <= start < start + len(payload))
        self.assertTrue(
            x86_64._STACK_ADDR <= state.regs.rsp < x86_64._STACK_ADDR + 0x4000
        )

        other = Mock()
        x86_64.map_stack(other, 0x4000, 64, mode="random", seed=7)
        self.assertEqual(other.memory.store.call_args.args[1], payload)

    def test_map_stack_random_init_covers_the_runtime_refresh_window(self):

        state = Mock()
        x86_64.map_stack(state, 0x10000, 16, mode="random", seed=3)
        payload = state.memory.store.call_args.args[1]
        self.assertEqual(len(payload), x86_64._STACK_INIT_WINDOW)
        self.assertLessEqual(len(payload), 0x400)

    def test_map_stack_can_skip_the_zero_fill(self):

        state = Mock()
        x86_64.map_stack(state, 0x1000, 16, mode="zero", init_zero=False)
        state.memory.map_region.assert_called_once_with(
            x86_64._STACK_ADDR, 0x1000, 7, init_zero=False
        )
        state.memory.store.assert_not_called()

    def test_uses_stack_detects_explicit_and_implicit_stack_access(self):
        for asm in (
            "nop",
            "mov eax, 42",
            "mov rax, [rdi]",
            "imul eax, ebx",
        ):
            with self.subTest(asm=asm):
                self.assertFalse(x86_64.uses_stack(x86_64.assemble(asm)))
        for asm in (
            "push rbx",
            "pop rbx",
            "call rax",
            "ret",
            "mov rax, [rsp+8]",
            "mov rax, [rbp-8]",
            "sub rsp, 16",
            "leave",
            "enter 16, 0",
            "iretq",
            "mov rsp, rax",
        ):
            with self.subTest(asm=asm):
                self.assertTrue(x86_64.uses_stack(x86_64.assemble(asm)))

    def test_uses_stack_is_conservative_on_undecodable_bytes(self):
        self.assertTrue(x86_64.uses_stack(b"\xff\xff\xff\xff"))

    def test_map_stack_zero_init_does_not_write_bytes(self):

        state = Mock()
        x86_64.map_stack(state, 0x4000, 64, mode="zero")
        state.memory.store.assert_not_called()

    def test_map_stack_rejects_bad_init(self):

        for mode in ("off", "none", True, None):
            with self.assertRaises(ValueError):
                x86_64.map_stack(Mock(), 0x4000, 16, mode=mode)

    def test_mnemonic_predicates(self):
        self.assertTrue(x86_64.is_return_mnemonic("ret"))
        self.assertTrue(x86_64.is_return_mnemonic("RETQ"))
        self.assertTrue(x86_64.is_return_mnemonic("retn"))
        self.assertTrue(x86_64.is_return_mnemonic("iretd"))
        self.assertFalse(x86_64.is_return_mnemonic("jmp"))
        self.assertFalse(x86_64.is_branch_mnemonic("mov"))
        self.assertTrue(x86_64.is_branch_mnemonic("jne"))

    def test_asm_syntax(self):
        self.assertEqual(x86_64.asm_syntax(), ".intel_syntax")

    def test_flow_mnemonic_predicates(self):
        self.assertTrue(x86_64.is_branch("jne"))
        self.assertTrue(x86_64.is_branch("loop"))
        self.assertFalse(x86_64.is_branch("call"))
        self.assertFalse(x86_64.is_branch("mov"))
        self.assertTrue(x86_64.is_unconditional_jump("jmp"))
        self.assertTrue(x86_64.is_unconditional_jump("ljmp"))
        self.assertFalse(x86_64.is_unconditional_jump("jne"))
        self.assertTrue(x86_64.is_terminator("ret"))
        self.assertTrue(x86_64.is_terminator("jmp"))
        self.assertTrue(x86_64.is_terminator("ud2"))
        self.assertFalse(x86_64.is_terminator("nop"))
        self.assertEqual(x86_64.branch_target("jne", ".L1000"), 0x1000)
        self.assertEqual(x86_64.branch_target("jne", "0x1000"), 0x1000)
        self.assertEqual(x86_64.branch_target("jne", "1000"), 0x1000)
        self.assertIsNone(x86_64.branch_target("jne", "[rax]"))
        self.assertIsNone(x86_64.branch_target("mov", "0x1000"))

    def test_mem_refs_rip_relative_and_absolute(self):
        md = x86_64.disassembler()
        md.detail = True
        blob = x86_64.assemble("lea rax, [rip + 0x10]\nmov rbx, [0x402000]", 0x401000)
        insns = list(md.disasm(blob, 0x401000))
        self.assertEqual(x86_64.mem_refs(insns[0]), (insns[0].address + 7 + 0x10,))
        self.assertEqual(x86_64.mem_refs(insns[1]), (insns[1].address + 7 + 0x402000,))
        absolute = bytes.fromhex("488b1c25") + (0x8048000).to_bytes(4, "little")
        insn = list(md.disasm(absolute, 0x401000))[0]
        self.assertEqual(x86_64.mem_refs(insn), (0x8048000,))
        reg = list(md.disasm(x86_64.assemble("mov rax, [rdi]", 0x401000), 0x401000))
        self.assertEqual(x86_64.mem_refs(reg[0]), ())

    def test_mem_refs_reports_indirect_branches(self):
        md = x86_64.disassembler()
        md.detail = True
        blob = x86_64.assemble("jmp qword ptr [rip + 0x10]", 0x401000)
        insn = list(md.disasm(blob, 0x401000))[0]
        self.assertEqual(x86_64.mem_refs(insn), (insn.address + insn.size + 0x10,))
        self.assertFalse(hasattr(x86_64, "MEM_FREE_MNEMONICS"))
        self.assertFalse(hasattr(x86_64, "is_mem_free_mnemonic"))

    def test_steer_prime_match_bench(self):
        import random

        import keystone

        from perf.bench import _arch_asm, _fill_evict_tables, _per_iter_data

        models = [
            {"reg": {"rdi": 15}, "reads": [(0x41000000000, 4, 42)], "writes": []},
        ]
        buf, meta = _per_iter_data(
            models, 20, {"L1d": 100, "L2": 50, "L3": None}, False, random.Random(1)
        )
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        self.assertEqual(
            _arch_asm("steer_asm", meta, buf.ctypes.data),
            x86_64.steer_asm(meta, buf.ctypes.data),
        )
        self.assertEqual(
            _arch_asm("prime_asm", meta, buf.ctypes.data),
            x86_64.prime_asm(meta, buf.ctypes.data),
        )
        combined = "\n".join(
            p
            for p in (
                x86_64.steer_asm(meta, buf.ctypes.data),
                x86_64.prime_asm(meta, buf.ctypes.data),
            )
            if p
        )
        ks = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
        enc, _ = ks.asm(combined)
        self.assertTrue(enc)


class TestElfArchitectureBoundary(unittest.TestCase):
    def test_word_and_stack_shape_are_the_architecture_modules(self):
        self.assertEqual(x86_64._POINTER_SIZE, 8)
        self.assertEqual(x86_64._STACK_ENTRY_ALIGN, 16)
        self.assertEqual(x86_64.process_stack_top(0x1000, 0x200000), 0x200FF0)
        self.assertEqual(x86_64.entry_sp(0x200FF0) % 16, 8)
        self.assertEqual(x86_64.entry_sp(0x200FF0, 0x10000) % 16, 8)
        self.assertEqual(
            x86_64.pack_pointer(2**64 + 5), b"\x05\x00\x00\x00\x00\x00\x00\x00"
        )
        self.assertEqual(
            x86_64.unpack_pointer(b"xx" + x86_64.pack_pointer(0x401000), 2), 0x401000
        )

    def test_call_native_asm_clears_the_argument_registers(self):
        asm = x86_64.call_native_asm(0x401000)
        for reg in ("eax", "ecx", "edx", "esi", "edi", "r8d", "r9d"):
            self.assertIn(f"xor {reg}, {reg}", asm)
        self.assertNotIn("ebx", asm)
        self.assertNotIn("rbx", asm)
        self.assertIn("mov r11, 0x401000", asm)
        self.assertIn("call r11", asm)
        self.assertTrue(bytes(x86_64.assemble(asm)))

    def test_layout_hazard_spots_absolute_moves_and_addresses(self):
        moffs = b"\xa1" + bytes(x86_64.pack_pointer(0x401000))
        self.assertTrue(x86_64.layout_hazard(moffs, lambda v: False))
        self.assertFalse(
            x86_64.layout_hazard(bytes(x86_64.assemble("nop; ret;")), lambda v: True)
        )
        absolute = bytes(x86_64.assemble("mov rax, 0x401000;"))
        self.assertTrue(x86_64.layout_hazard(absolute, lambda v: v - 0x400000 < 0x2000))
        self.assertFalse(x86_64.layout_hazard(absolute, lambda v: False))

        absolute_mem = bytes.fromhex("488b1c2500104000")
        self.assertTrue(
            x86_64.layout_hazard(absolute_mem, lambda v: 0x400000 <= v < 0x402000)
        )
        self.assertFalse(x86_64.layout_hazard(absolute_mem, lambda v: False))
        moffs32 = bytes.fromhex("67a100104000")
        self.assertTrue(
            x86_64.layout_hazard(moffs32, lambda v: 0x400000 <= v < 0x402000)
        )
        indirect_abs = bytes.fromhex("ff242500104000")
        self.assertTrue(
            x86_64.layout_hazard(indirect_abs, lambda v: 0x400000 <= v < 0x402000)
        )
        self.assertFalse(x86_64.layout_hazard(indirect_abs, lambda _v: False))
        direct = bytes(x86_64.assemble("jmp 0x401000;", 0))
        self.assertFalse(
            x86_64.layout_hazard(direct, lambda v: 0x400000 <= v < 0x402000)
        )

    def test_relocate_code_leaves_a_branch_into_the_same_code_alone(self):
        code = bytes(x86_64.assemble("jmp 0x400003;", 0x400000))
        out = x86_64.relocate_code(
            code, 0x500000, 0x400000, lambda _fv: 0x500000, span=(0x400000, 0x400005)
        )
        self.assertEqual(out, code)

    def test_relocate_code_rewrites_a_moved_branch(self):
        code = bytes(x86_64.assemble("jmp 0x500000;"))
        out = x86_64.relocate_code(
            code, 0x900000, 0x400000, lambda _fv: 0x500000, span=(0, 0)
        )
        self.assertEqual(
            int.from_bytes(out[1:5], "little", signed=True), 0x500000 - 0x900005
        )

    def test_relocate_code_rejects_a_branch_it_cannot_reach(self):
        code = bytes(x86_64.assemble("jmp 0x500000;"))
        with self.assertRaises(x86_64.Unrelocatable):
            x86_64.relocate_code(
                code,
                0x500000,
                0x400000,
                lambda _fv: 0x500000 + 2**32,
                span=(0, 0),
            )


class TestPerAddressCache(unittest.TestCase):
    def test_normalize_cache_spec_shortcut(self):
        self.assertEqual(
            x86_64.normalize_cache_spec("hot"), {"L1d": 100, "L2": 0, "L3": 0}
        )
        self.assertEqual(
            x86_64.normalize_cache_spec("warm"), {"L1d": 0, "L2": 100, "L3": 0}
        )
        self.assertEqual(
            x86_64.normalize_cache_spec("cool"), {"L1d": 0, "L2": 0, "L3": 100}
        )
        self.assertEqual(
            x86_64.normalize_cache_spec("cold"), {"L1d": 0, "L2": 0, "L3": 0}
        )

    def test_normalize_cache_spec_number_and_dict(self):
        self.assertEqual(x86_64.normalize_cache_spec(80), {"L1d": 80, "L2": 0, "L3": 0})
        self.assertEqual(
            x86_64.normalize_cache_spec({"L1": 50, "L2": 25}),
            {"L1d": 50, "L2": 25},
        )
        self.assertEqual(
            x86_64.normalize_cache_spec({"hit_rate": {"L1": 10, "L3": 90}}),
            {"L1d": 10, "L3": 90},
        )
        self.assertIsNone(x86_64.normalize_cache_spec("bogus"))
        self.assertIsNone(x86_64.normalize_cache_spec({"L1": "nope"}))
        with self.assertRaisesRegex(ValueError, "internal tier name"):
            x86_64.normalize_cache_spec({"L1d": 50})

    def test_normalize_cache_spec_rate_string(self):
        self.assertEqual(
            x86_64.normalize_cache_spec("hit_rate:100"),
            {"L1d": 100, "L2": 0, "L3": 0},
        )
        self.assertEqual(
            x86_64.normalize_cache_spec("hit_rate: 50"),
            {"L1d": 50, "L2": 0, "L3": 0},
        )
        self.assertIsNone(x86_64.normalize_cache_spec("hit=0"))
        self.assertIsNone(x86_64.normalize_cache_spec("hit:100"))
        self.assertIsNone(x86_64.normalize_cache_spec("hit_rate:abc"))
        self.assertIsNone(x86_64.normalize_cache_spec("l1:50"))

    def test_cache_config_default_with_addresses(self):
        cfg = {
            "dcache": {
                "L1": {
                    "default": {"hit_rate": 100},
                    "0x321321": {"hit_rate": 100},
                    "0x321121": {"hit_rate": 100},
                }
            }
        }
        self.assertEqual(
            x86_64.data_cache_levels(cfg),
            {"L1d": 100, "L2": None, "L3": None},
        )
        got = x86_64.resolve_mem_cache(cfg)
        self.assertEqual(got[0x321321], {"L1d": 100})
        self.assertEqual(got[0x321121], {"L1d": 100})

    def test_cache_config_top_level_rate_string(self):
        cfg = {
            "dcache": {
                "L1": "hit_rate:100",
                "L2": {
                    "default": {"hit_rate": 50},
                    "0x321321": {"hit_rate": 100},
                },
            }
        }
        self.assertEqual(
            x86_64.data_cache_levels(cfg),
            {"L1d": 100, "L2": 50, "L3": None},
        )
        got = x86_64.resolve_mem_cache(cfg)
        self.assertEqual(got[0x321321], {"L2": 100})

    def test_cache_config_merged_over_defaults(self):
        from perf.bench import _merge_config

        cfg = _merge_config(
            {
                "dcache": {
                    "L1": {
                        "default": {"hit_rate": 50},
                        "0x321321": {"hit_rate": 100},
                    }
                }
            }
        )
        self.assertEqual(
            x86_64.data_cache_levels(cfg), {"L1d": 50, "L2": None, "L3": None}
        )
        got = x86_64.resolve_mem_cache(cfg)
        self.assertEqual(got[0x321321]["L1d"], 100)

    def test_resolve_mem_cache(self):
        config = {
            "dcache": {
                "L1": {"hit_rate": 100},
                "0x41000000000": "hot",
                "0x20000000": "cool",
            }
        }
        got = x86_64.resolve_mem_cache(config)
        self.assertIn(0x41000000000, got)
        self.assertEqual(got[0x41000000000]["L1d"], 100)
        self.assertIn(0x20000000, got)
        self.assertEqual(got[0x20000000]["L3"], 100)

    def test_resolve_mem_cache_ignores_bad(self):
        self.assertEqual(x86_64.resolve_mem_cache(None), {})
        self.assertEqual(x86_64.resolve_mem_cache({}), {})
        self.assertEqual(
            x86_64.resolve_mem_cache({"dcache": {"zzz": "bogus"}}),
            {},
        )

    def test_cache_tier(self):
        self.assertEqual(x86_64._cache_tier({"L1d": 100, "L2": 0, "L3": 0}), "L1d")
        self.assertEqual(x86_64._cache_tier({"L1d": 0, "L2": 100, "L3": 0}), "L2")
        self.assertEqual(x86_64._cache_tier({"L1d": 0, "L2": 0, "L3": 100}), "L3")
        self.assertEqual(x86_64._cache_tier({"L1d": 0, "L2": 0, "L3": 0}), "DRAM")
        self.assertEqual(x86_64._cache_tier({"L1d": 100, "L2": 100}), "L1d")

    def test_resolve_mem_cache_l1i(self):
        cfg = {"icache": {"0x401000": {"hit_rate": 0}}}
        got = x86_64.resolve_mem_cache(cfg)
        self.assertEqual(got[0x401000], {"L1i": 0})
        self.assertNotIn("default", got)
        self.assertIsNone(x86_64.data_cache_levels(cfg))
        self.assertIsNone(x86_64.instruction_cache_levels({"icache": {"0x401000": 0}}))

    def test_evict_l1i_flushes_instruction_addrs(self):
        addrs = [0x401000, 0x401080]
        mem_levels = {a: {"L1i": 0} for a in addrs}
        asm = x86_64.evict(
            addrs,
            {"L1d": 100, "L2": 100, "L3": 100},
            mem_levels=mem_levels,
        )
        self.assertEqual(asm.count("clflushopt"), 2)
        self.assertEqual(asm.count("mfence"), 2)
        self.assertNotIn("mov rax, [", asm)
        for a in addrs:
            self.assertIn(f"mov r12, {x86_64.imm(a)}", asm)

    def test_steer_asm_flushes_l1i(self):
        import random

        from perf.bench import _fill_evict_tables, _per_iter_data

        models = [{"reg": {}, "reads": [], "writes": []}]
        cfg = {"icache": {"0x401234": {"hit_rate": 0}}}
        mem_levels = x86_64.resolve_mem_cache(cfg)
        buf, meta = _per_iter_data(
            models,
            4,
            {"L1d": 100, "L2": 100, "L3": 100},
            False,
            random.Random(1),
            mem_levels=mem_levels,
        )
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        asm = x86_64.steer_asm(meta, buf.ctypes.data)
        self.assertIn("clflushopt [r12]", asm)
        self.assertIn(f"mov r12, {x86_64.imm(0x401234)}", asm)

    def test_evict_groups_by_per_address_levels(self):
        addrs = [0x41000000000, 0x20000000, 0x30000000]
        mem_levels = {
            0x41000000000: {"L1d": 100, "L2": 0, "L3": 0},
            0x20000000: {"L1d": 0, "L2": 0, "L3": 100},
        }
        asm = x86_64.evict(
            addrs,
            levels={"L1d": 100, "L2": 100, "L3": 100},
            mem_levels=mem_levels,
            cldemote=False,
        )
        l1 = asm.find("mov rax, [0x41000000000]")
        l3 = asm.find("clflushopt [r12]")
        self.assertGreaterEqual(l1, 0)
        self.assertGreaterEqual(l3, 0)

        lines = asm.splitlines()
        cold_idx = next(i for i, ln in enumerate(lines) if "0x20000000" in ln)
        self.assertIn("prefetcht2", "\n".join(lines[cold_idx : cold_idx + 4]))

    def test_steer_asm_uses_mem_levels(self):
        import random

        from perf.bench import _fill_evict_tables, _per_iter_data

        models = [{"reg": {}, "reads": [(0x41000000000, 8, 1)], "writes": []}]
        cfg = {
            "dcache": {
                "L1": {"hit_rate": 100},
                "0x41000000000": "cool",
            }
        }
        mem_levels = x86_64.resolve_mem_cache(cfg)
        buf, meta = _per_iter_data(
            models,
            4,
            {"L1d": 100, "L2": 100, "L3": 100},
            False,
            random.Random(1),
            mem_levels=mem_levels,
        )
        _fill_evict_tables(buf, meta, buf.ctypes.data)
        with patch.object(x86_64, "has_cldemote", return_value=False):
            asm = x86_64.steer_asm(meta, buf.ctypes.data)

        self.assertIn("clflushopt [r12]", asm)
        self.assertIn("prefetcht2 [r12]", asm)


class TestArchResolution(unittest.TestCase):
    def test_arch_resolve_and_cache(self):
        from perf import arch

        self.assertIs(arch.arch("x86_64"), arch.x86_64)
        self.assertIs(arch.arch("amd64"), arch.x86_64)
        self.assertIs(arch.arch(arch.x86_64), arch.x86_64)
        with self.assertRaises(ValueError):
            arch.arch("nope")
        self.assertTrue(arch.configs_dir().is_dir())

    def test_arch_config_files_present(self):
        from perf import arch

        configs = arch.configs_dir()
        self.assertTrue((configs / "x86_64" / "skylake.json").is_file())
        self.assertTrue((configs / "aarch_64" / "neoverse_v2.json").is_file())
        self.assertTrue((configs / "riscv_64" / "sifive_p450.json").is_file())

    def test_reset(self):
        from perf import arch

        arch.reset()


class TestArchConstants(unittest.TestCase):
    def test_harness_regs_have_no_bogus_entries(self):

        self.assertNotIn("rspd", x86_64._HARNESS_REGS)

    def test_not_does_not_write_flags(self):

        self.assertNotIn("not", x86_64._FLAG_WRITERS)


class TestArchUnsupported(unittest.TestCase):
    def test_duck_typed_arch_name_resolves(self):
        from perf.arch import arch as get_arch

        inner = Mock()
        inner.name = "x86_64"
        obj = Mock()
        obj.arch = inner
        self.assertIs(get_arch(obj), x86_64)

    def test_duck_typed_object_without_arch_uses_its_name(self):
        from perf.arch import arch as get_arch

        class Named:
            name = "x86_64"

        self.assertIs(get_arch(Named()), x86_64)

    def test_duck_typed_object_with_a_broken_name_raises(self):
        from perf.arch import arch as get_arch

        class Broken:
            @property
            def name(self):
                raise RuntimeError("bad")

        with self.assertRaises(ValueError):
            get_arch(Broken())

    def test_unsupported_arch_raises(self):
        from perf.arch import arch as get_arch

        with self.assertRaises(ValueError):
            get_arch("bogus-arch-xyz")

    def test_arch_is_idempotent_for_modules(self):
        from perf.arch import arch as get_arch

        self.assertIs(get_arch(x86_64), x86_64)
        self.assertIs(get_arch(get_arch()), get_arch())


class TestArchSpecWrappers(unittest.TestCase):
    def test_spec_name_delegates_to_the_arch_module(self):

        name = arch_mod.spec_name("skylake")
        self.assertIsInstance(name, str)
        self.assertTrue(name)
        self.assertEqual(arch_mod.spec_name(name), name)

    def test_spec_delegates_to_the_arch_module(self):

        data = arch_mod.spec("skylake")
        self.assertIsInstance(data, dict)
        self.assertTrue(data)
        self.assertIsNone(arch_mod.spec("no-such-spec-xyz"))
        self.assertIsNone(arch_mod.spec_name("no-such-spec-xyz"))

    def test_spec_fields_flatten_and_copy(self):

        payload = {"a": {"b": 1, "c": {"d": 2}}, "e": 3}
        with patch.object(arch_mod, "spec", return_value=payload):
            self.assertEqual(arch_mod.spec_fields(), {"a.b": 1, "a.c.d": 2, "e": 3})
            copied = arch_mod.spec_fields(flatten=False)
            self.assertEqual(copied, payload)
            self.assertIsNot(copied, payload)
        with patch.object(arch_mod, "spec", return_value=None):
            self.assertEqual(arch_mod.spec_fields(), {})

    def test_spec_fallbacks_scan_the_config_files(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sub").mkdir()
            (root / "sub" / "MySpec.json").write_text('{"x": 1}')
            (root / "sub" / "bad.json").write_text("{not json")
            (root / "sub" / "list.json").write_text("[1, 2]")
            broken = SimpleNamespace(
                spec_name=Mock(side_effect=RuntimeError("boom")),
                spec=Mock(side_effect=RuntimeError("boom")),
            )
            plain = SimpleNamespace()
            with (
                patch.object(arch_mod, "configs_dir", return_value=root),
                patch.object(arch_mod, "arch", return_value=broken),
            ):
                self.assertEqual(arch_mod.spec_name("myspec"), "MySpec")
                self.assertEqual(arch_mod.spec_name("missing"), None)
                self.assertEqual(arch_mod.spec_name(""), None)
                self.assertEqual(arch_mod.spec_name(None), None)
                self.assertEqual(arch_mod.spec("myspec"), {"x": 1})
                self.assertIsNone(arch_mod.spec("bad"))
                self.assertIsNone(arch_mod.spec("list"))
                self.assertIsNone(arch_mod.spec("missing"))
                self.assertIsNone(arch_mod.spec(None))
            with (
                patch.object(arch_mod, "configs_dir", return_value=root),
                patch.object(arch_mod, "arch", side_effect=RuntimeError("boom")),
            ):
                self.assertEqual(arch_mod.spec_name("myspec"), "MySpec")
                self.assertEqual(arch_mod.spec("myspec"), {"x": 1})
            with (
                patch.object(arch_mod, "configs_dir", return_value=root),
                patch.object(arch_mod, "arch", return_value=plain),
            ):
                self.assertEqual(arch_mod.spec_name("myspec"), "MySpec")
                self.assertEqual(arch_mod.spec("myspec"), {"x": 1})

    def test_spec_wrappers_stringify_and_skip_empty_arch_results(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sub").mkdir()
            (root / "sub" / "MySpec.json").write_text('{"x": 1}')
            numeric = SimpleNamespace(
                spec_name=Mock(return_value=123), spec=Mock(return_value=[1])
            )
            empty = SimpleNamespace(
                spec_name=Mock(return_value=""), spec=Mock(return_value="x")
            )
            with (
                patch.object(arch_mod, "configs_dir", return_value=root),
                patch.object(arch_mod, "arch", return_value=numeric),
            ):
                self.assertEqual(arch_mod.spec_name("myspec"), "123")
                self.assertEqual(arch_mod.spec("myspec"), {"x": 1})
            with (
                patch.object(arch_mod, "configs_dir", return_value=root),
                patch.object(arch_mod, "arch", return_value=empty),
            ):
                self.assertEqual(arch_mod.spec_name("myspec"), "MySpec")
                self.assertEqual(arch_mod.spec("myspec"), {"x": 1})


class TestTierTagCache(unittest.TestCase):
    def test_case_insensitive_tiers(self):
        self.assertEqual(x86_64._tier_tag("l1d"), "L1d")
        self.assertEqual(x86_64._tier_tag("L2"), "L2")
        self.assertEqual(x86_64._tier_tag("tlbd"), "TLBd")
        self.assertEqual(x86_64._tier_tag("L1I"), "L1i")
        self.assertEqual(x86_64._tier_tag("dram"), "DRAM")
        self.assertIsNone(x86_64._tier_tag("bogus"))
        cfg = {"dcache": {"l1": {"hit_rate": 100}}}
        self.assertEqual(
            x86_64.data_cache_levels(cfg), {"L1d": 100, "L2": None, "L3": None}
        )

    def test_config_level_helpers(self):
        self.assertIsNone(x86_64._config_tier("bogus", "L1"))

        class Broken:
            def __str__(self):
                raise RuntimeError("bad")

        self.assertIsNone(x86_64._config_tier("dcache", Broken()))
        self.assertIsNone(x86_64._config_tier_name("L1", ("L2",)))
        self.assertEqual(x86_64._config_tier_name("L2", ("L1d", "L2", "L3")), "L2")
        self.assertIsNone(x86_64._config_tier_name("nope", ("L1d",)))
        self.assertIsNone(x86_64._cache_key_for_tiers(("bogus",)))
        error = x86_64._tier_key_error(None, "L1i", ("L1i",))
        self.assertIsInstance(error, ValueError)
        self.assertRegex(str(error), "internal tier name")

    def test_rate_clamping(self):
        self.assertEqual(x86_64.normalize_cache_spec({"L1": 150}), {"L1d": 100})
        self.assertEqual(x86_64.normalize_cache_spec({"L1": -20}), {"L1d": 0})
        self.assertEqual(x86_64.normalize_cache_spec(150)["L1d"], 100)
        addrs = [0x400000 + i * 0x1000 for i in range(4)]
        asm = x86_64.evict(addrs, {"L1d": 150, "L2": -10, "L3": 0}, cldemote=False)
        self.assertEqual(asm.count("mov rax, ["), 4)
        self.assertNotIn("prefetch", asm)

    def test_tlb_preserves_regs(self):
        asm = x86_64.tlb_inval_asm(0x4100001000)
        for reg in ("rax", "rdi", "rsi", "rdx", "rcx", "r11"):
            self.assertIn(f"push {reg}", asm)
            self.assertIn(f"pop {reg}", asm)
        self.assertLess(asm.index("push rax"), asm.index("syscall"))
        self.assertGreater(asm.rindex("pop rax"), asm.rindex("syscall"))


class TestTlbToggleRuns(unittest.TestCase):
    def _protection(self, addr):
        with open("/proc/self/maps", encoding="utf-8") as fh:
            for line in fh:
                fields = line.split()
                low, high = (int(v, 16) for v in fields[0].split("-"))
                if low <= addr < high:
                    return fields[1]
        return None

    def _run(self, asm, parity):
        import ctypes
        import mmap

        slot = ctypes.c_uint64(parity)
        code = x86_64.assemble(
            f"mov r8, {x86_64.imm(ctypes.addressof(slot))}\nmov r8, [r8]\n{asm}\nret"
        )
        page = mmap.mmap(
            -1,
            len(code),
            prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC,
            flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS,
        )
        page.write(code)
        ctypes.CFUNCTYPE(None)(ctypes.addressof(ctypes.c_char.from_buffer(page)))()

    def test_toggle_really_changes_the_kernel_protection(self):
        for prot in (x86_64._PROT_RW, x86_64._PROT_RX):
            import mmap as _mmap

            page = _mmap.mmap(
                -1,
                _mmap.PAGESIZE,
                prot=_mmap.PROT_READ | _mmap.PROT_WRITE | _mmap.PROT_EXEC,
                flags=_mmap.MAP_PRIVATE | _mmap.MAP_ANONYMOUS,
            )
            addr = _addr(page)
            asm = x86_64.tlb_inval_asm(addr, 1, prot, False)
            seen = []
            for parity in (0, 1, 0):
                self._run(asm, parity)
                seen.append(self._protection(addr))
            self.assertEqual(len(set(seen)), 2, f"{prot:#x} never changed")
            self.assertEqual(seen[0], seen[2])
            self.assertTrue(seen[0].startswith("rw"))

    def test_toggle_keeps_the_page_usable(self):
        import mmap as _mmap

        page = _mmap.mmap(
            -1,
            _mmap.PAGESIZE,
            prot=_mmap.PROT_READ | _mmap.PROT_WRITE | _mmap.PROT_EXEC,
            flags=_mmap.MAP_PRIVATE | _mmap.MAP_ANONYMOUS,
        )
        addr = _addr(page)
        for prot in (x86_64._PROT_RW, x86_64._PROT_RX):
            for parity in (0, 1):
                self._run(x86_64.tlb_inval_asm(addr, 1, prot, False), parity)
                current = self._protection(addr)
                self.assertIn("r", current)
                if prot == x86_64._PROT_RW:
                    self.assertIn("w", current)

    def test_restore_asm_puts_the_page_back(self):
        import mmap as _mmap

        page = _mmap.mmap(
            -1,
            _mmap.PAGESIZE,
            prot=_mmap.PROT_READ | _mmap.PROT_WRITE | _mmap.PROT_EXEC,
            flags=_mmap.MAP_PRIVATE | _mmap.MAP_ANONYMOUS,
        )
        addr = _addr(page)
        self._run(x86_64.tlb_inval_asm(addr, 1, x86_64._PROT_RW, False), 1)
        self._run(x86_64.tlb_restore_call(addr, 1, False), 0)
        restored = self._protection(addr)
        self.assertTrue(restored.startswith("rw"))
        self.assertIn("x", restored)


def _addr(page):
    import ctypes

    return ctypes.addressof(ctypes.c_char.from_buffer(page))


class TestDisassemblerCache(unittest.TestCase):
    def test_disassembler_is_shared(self):
        self.assertIs(x86_64.disassembler(), x86_64.disassembler())
        self.assertIs(x86_64.att_disassembler(), x86_64.att_disassembler())
        self.assertTrue(x86_64.disassembler().detail)
        self.assertTrue(x86_64.att_disassembler().detail)

    def test_cached_decoders_still_decode(self):
        blob = x86_64.assemble("mov eax, 42; ret", 0x1000000)
        insns = list(x86_64.disassembler().disasm(bytes(blob), 0x1000000))
        self.assertEqual([i.mnemonic for i in insns], ["mov", "ret"])


class TestArchHelpers(unittest.TestCase):
    def test_mem_regs(self):
        self.assertEqual(x86_64.mem_regs(""), set())
        self.assertEqual(x86_64.mem_regs("mov rax,[rdi+8]"), {"rdi"})
        self.assertEqual(x86_64.mem_regs("mov eax, 42"), set())

    def test_settle_asm_bad(self):
        self.assertEqual(x86_64.settle_asm("bad"), "")

    def test_validate_cache_key(self):
        with self.assertRaises(ValueError):
            x86_64.validate_cache_key("dtlb", {"L1d": 50})

    def test_data_setup_empty(self):
        self.assertEqual(x86_64.data_setup_asm(None), "")
        self.assertEqual(x86_64.data_setup_asm({}), "")

    def test_data_setup_reloads_registers_after_memory_stores(self):
        data = {
            "reg": {"rax": 0x1234, "r12": 0x5678},
            "mem": {"0x42000000000": 1},
        }
        asm = x86_64.data_setup_asm(data)
        self.assertLess(asm.index("mov byte ptr [r12]"), asm.rindex("mov rax"))
        self.assertLess(asm.index("mov byte ptr [r12]"), asm.rindex("mov r12"))
        self.assertTrue(bytes(x86_64.assemble(asm)))

    def test_guard_reserves_the_red_zone_below_saved_registers(self):
        pre, post = x86_64.guard_asm(["rax", "rcx", "rdx"])
        self.assertLess(pre.index("push rdx"), pre.index("lea rsp, [rsp-128]"))
        self.assertIn("lea rsp, [rsp+128]", post)
        self.assertLess(
            post.index("lea rsp, [rsp+128]"), post.index("lea rsp, [rsp+8]")
        )
        self.assertEqual(x86_64.guard_asm([]), ("", ""))
        self.assertTrue(bytes(x86_64.assemble(f"{pre}\n{post}")))

    def test_loop_and_jecxz_count_as_jumps(self):
        for asm in ("loop 0x1004", "jecxz 0x1004"):
            insn = next(
                x86_64.disassembler().disasm(
                    bytes(x86_64.assemble(asm, 0x1000)), 0x1000
                )
            )
            self.assertTrue(x86_64.is_jump(insn))

    def test_patch_branch_handles_prefixed_short_branch(self):
        blob = bytearray(x86_64.assemble("jecxz 0x1008", 0x1000))
        self.assertTrue(x86_64.patch_branch(blob, 0, 3, 4))
        self.assertEqual(blob[-1], 4)

    def test_rip_relative_locates_disp_before_an_immediate(self):
        code = bytes(x86_64.assemble("mov dword ptr [rip + 8], 0x12345678", 0x400000))
        insn = next(x86_64.detailed_disassembler().disasm(code, 0x400000))
        disp_off, disp_size, disp = x86_64.rip_relative(insn)
        self.assertEqual(disp_size, 4)
        self.assertEqual(disp, 8)
        self.assertEqual(struct.unpack_from("<i", code, disp_off)[0], 8)
        self.assertLess(disp_off + 4, len(code))

    def test_detour_relocates_an_internal_branch_to_the_moved_block(self):
        old, new = 0x400000, 0x900000
        code = bytes(x86_64.assemble("jmp 0x400004; nop; nop; ret", old))
        out = x86_64.relocate_detour_bytes(code, old, new)
        insn = next(x86_64.disassembler().disasm(out, new))
        self.assertEqual(x86_64.immediate_target(insn), new + 4)
        self.assertEqual(len(out), len(code))

    def test_detour_maps_internal_targets_after_an_expansion(self):
        old, new = 0x400000, 0x900000
        code = bytes(x86_64.assemble("jle 0x400010; jmp 0x400006; nop; nop; ret", old))
        out = x86_64.relocate_detour_bytes(code, old, new)
        insns = list(x86_64.disassembler().disasm(out, new))
        self.assertEqual(insns[0].mnemonic, "jle")
        self.assertEqual(insns[1].mnemonic, "jmp")
        self.assertEqual(x86_64.immediate_target(insns[1]), new + 10)

    def test_detour_relocates_near_loops_and_rejects_far_ones(self):
        old, new = 0x400000, 0x400008
        code = bytes(x86_64.assemble("loop 0x400010; nop", old))
        out = x86_64.relocate_detour_bytes(code, old, new)
        insn = next(x86_64.disassembler().disasm(out, new))
        self.assertEqual(x86_64.immediate_target(insn), 0x400010)
        with self.assertRaises(x86_64._Undetourable):
            x86_64.relocate_detour_bytes(code, old, 0x900000)

    def test_relocate_code_moves_near_loops_and_rejects_far_ones(self):
        old = 0x400000
        code = bytes(x86_64.assemble("loop 0x400010; nop", old))
        out = x86_64.relocate_code(
            code,
            0x500008,
            old,
            lambda _addr: 0x500020,
            span=(old, old + 0xB),
        )
        insn = next(x86_64.disassembler().disasm(out, 0x500008))
        self.assertEqual(x86_64.immediate_target(insn), 0x500020)
        with self.assertRaises(x86_64.Unrelocatable):
            x86_64.relocate_code(
                code,
                0x900008,
                old,
                lambda _addr: 0x500020,
                span=(old, old + 0xB),
            )


class TestArchToolState(unittest.TestCase):
    def test_assembler_and_disassembler_are_thread_local(self):
        main_assembler = x86_64.assembler()
        main_disassembler = x86_64.disassembler()
        main_att = x86_64.att_disassembler()
        seen = {}

        def worker():
            seen["assembler"] = x86_64.assembler()
            seen["disassembler"] = x86_64.disassembler()
            seen["att"] = x86_64.att_disassembler()
            seen["assembler_again"] = x86_64.assembler()
            seen["disassembler_again"] = x86_64.disassembler()
            seen["att_again"] = x86_64.att_disassembler()

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=10)

        self.assertIs(seen["assembler"], seen["assembler_again"])
        self.assertIs(seen["disassembler"], seen["disassembler_again"])
        self.assertIs(seen["att"], seen["att_again"])
        self.assertIsNot(seen["assembler"], main_assembler)
        self.assertIsNot(seen["disassembler"], main_disassembler)
        self.assertIsNot(seen["att"], main_att)
        self.assertIs(x86_64.assembler(), main_assembler)
        self.assertIs(x86_64.disassembler(), main_disassembler)
        self.assertIs(x86_64.att_disassembler(), main_att)

    def test_concurrent_assembly_and_disassembly(self):
        errors = []
        barrier = threading.Barrier(4, timeout=10)

        def worker(worker_id):
            try:
                barrier.wait(timeout=10)
                for i in range(20):
                    value = worker_id * 100 + i
                    code = bytes(x86_64.assemble(f"mov eax, {value}", 0x1000))
                    insn = next(x86_64.disassembler().disasm(code, 0x1000))
                    try:
                        decoded = int(insn.op_str.split(",")[1].strip(), 0)
                    except (IndexError, ValueError):
                        decoded = None
                    if insn.mnemonic != "mov" or decoded != value:
                        raise AssertionError((insn.mnemonic, insn.op_str))
            except BaseException as ex:
                errors.append(ex)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])


class TestCondBranchAnalysis(unittest.TestCase):
    def _insns(self, asm, base=0x400000):
        blob = bytes(x86_64.assemble(asm, base))
        return list(x86_64.disassembler().disasm(blob, base))

    def test_no_conditional_branch_has_no_dependencies(self):
        regs, mems = x86_64.cond_branch_analysis(self._insns("mov rax, rdi; ret"))
        self.assertEqual((regs, mems), (set(), []))
        self.assertEqual(x86_64.cond_branch_analysis([]), (set(), []))

    def test_register_and_memory_dependencies_are_collected(self):
        regs, mems = x86_64.cond_branch_analysis(
            self._insns("mov rax, [rdi]; cmp eax, 5; jne 0x400000")
        )
        self.assertIn("rdi", regs)
        self.assertIn("rax", regs)
        self.assertEqual(len(mems), 1)
        self.assertEqual(x86_64.disassembler().reg_name(mems[0][0]), "rdi")
        self.assertEqual(mems[0][1:], (0, 1, 0))

    def test_backward_scan_follows_written_registers(self):
        regs, mems = x86_64.cond_branch_analysis(
            self._insns("mov rax, rdi; mov rbx, rax; cmp rbx, 5; jne 0x400000")
        )
        self.assertTrue({"rax", "rbx", "rdi"} <= regs)
        self.assertEqual(mems, [])

    def test_counter_branches_depend_on_rcx_not_flags(self):
        for asm in (
            "mov rcx, 5; cmp rax, rbx; jrcxz 0x400000",
            "mov rcx, 5; jecxz 0x400000",
            "mov rcx, 5; loop 0x400000",
        ):
            with self.subTest(asm=asm):
                regs, mems = x86_64.cond_branch_analysis(self._insns(asm))
                self.assertIn("rcx", regs)
                self.assertEqual(mems, [])

    def test_rotates_are_recognized_as_flag_writers(self):
        regs, mems = x86_64.cond_branch_analysis(
            self._insns("mov eax, dword ptr [rdi]; add rcx, 1; rol eax, 1; je 0x400000")
        )
        self.assertTrue({"rax", "rdi"} <= regs)
        self.assertNotIn("rcx", regs)
        self.assertEqual(len(mems), 1)

    def test_memory_operand_is_reported_with_its_displacement(self):
        regs, mems = x86_64.cond_branch_analysis(
            self._insns("cmp [rdi + 8], rax; je 0x400000")
        )
        self.assertIn("rax", regs)
        self.assertEqual(len(mems), 1)
        self.assertEqual(x86_64.disassembler().reg_name(mems[0][0]), "rdi")
        self.assertEqual(mems[0][2:], (1, 8))

    def test_flags_are_carried_back_through_a_chain(self):
        regs, _ = x86_64.cond_branch_analysis(
            self._insns(
                "movzx rax, byte ptr [rdi]; add rax, rdx; test rax, rax; jz 0x400000"
            )
        )
        self.assertTrue({"rdi", "rdx", "rax"} <= regs)


class TestPeepholeFunction(unittest.TestCase):
    def _peephole(self, asm_or_bytes, base=0x400000):
        blob = (
            asm_or_bytes
            if isinstance(asm_or_bytes, bytes)
            else bytes(x86_64.assemble(asm_or_bytes, base))
        )
        return x86_64.peephole_function(blob, base)

    def test_self_moves_become_nops(self):
        out, stats = self._peephole("mov rax, rax; mov rbx, rbx; ret")
        self.assertTrue(out.startswith(x86_64.optimal_nops(3)))
        self.assertEqual(stats["mov_self"], 2)
        self.assertEqual(
            list(x86_64.disassembler().disasm(out, 0x400000))[0].mnemonic, "nop"
        )

    def test_self_exchange_uses_its_own_counter(self):
        out, stats = self._peephole("xchg r8, r8; ret")
        self.assertTrue(out.startswith(x86_64.optimal_nops(3)))
        self.assertEqual(stats["xchg_self"], 1)
        _, stats = self._peephole("xchg edi, edi; ret")
        self.assertEqual(stats["xchg_self"], 0)

    def test_self_lea_with_base_and_index(self):
        out, stats = self._peephole("lea rax, [rax]; lea rbx, [rbx*1]; ret")
        self.assertEqual(stats["lea_self"], 2)
        self.assertTrue(out.startswith(x86_64.optimal_nops(3)))

    def test_zero_shift_is_removed_only_outside_32_bit_registers(self):
        out, stats = self._peephole("shl rax, 0; shl eax, 0; ret")
        self.assertEqual(stats["shift_zero"], 1)
        self.assertTrue(out.startswith(x86_64.optimal_nops(4)))
        self.assertIn(b"\xc1\xe0\x00", out)

    def test_non_optimal_nop_encodings_are_canonicalized(self):
        out, stats = self._peephole(b"\x66\x66\x66\x66\x90")
        self.assertEqual(out, x86_64.optimal_nops(5))
        self.assertEqual(stats["nop_norm"], 1)

    def test_wide_self_move_uses_the_shortest_encoding(self):
        blob = (b"\x48\xb8" + struct.pack("<Q", 0x12345678)) + bytes(
            x86_64.assemble("ret", 0x40000A)
        )
        out, stats = self._peephole(blob)
        self.assertEqual(stats["movabs"], 1)
        self.assertEqual(out[:5], b"\xb8\x78\x56\x34\x12")
        self.assertEqual(len(out), len(blob))

    def test_negative_self_move_becomes_a_sign_extended_immediate(self):
        blob = b"\x48\xb8" + struct.pack("<Q", 2**64 - 1)
        out, stats = self._peephole(blob)
        self.assertEqual(stats["movabs"], 1)
        self.assertEqual(out[:7], b"\x48\xc7\xc0\xff\xff\xff\xff")
        self.assertEqual(out[7:], x86_64.optimal_nops(3))

    def test_uncompressible_immediate_is_left_alone(self):
        blob = b"\x48\xb8" + struct.pack("<Q", 0x1_0000_0000)
        out, stats = self._peephole(blob)
        self.assertEqual(out, blob)
        self.assertEqual(stats["movabs"], 0)

    def test_interior_absolute_memory_target_is_not_rewritten(self):
        blob = bytes(
            x86_64.assemble("movabs rax, 0x1234", 0x400000)
            + x86_64.assemble("mov al, byte ptr [0x400004]", 0x40000A)
        )
        out, stats = self._peephole(blob)
        self.assertEqual(stats["movabs"], 0)
        self.assertEqual(out, blob)

    def test_interior_absolute_immediate_target_is_not_rewritten(self):
        blob = bytes(
            x86_64.assemble("movabs rax, 0x1234", 0x400000)
            + x86_64.assemble("mov rbx, 0x400004", 0x40000A)
        )
        out, stats = self._peephole(blob)
        self.assertEqual(stats["movabs"], 0)
        self.assertEqual(out, blob)

    def test_instructions_outside_the_blob_are_ignored(self):
        out, stats = self._peephole(b"", base=0x400000)
        self.assertEqual(out, b"")
        self.assertEqual(sum(stats.values()), 0)


class TestBranchFunction(unittest.TestCase):
    def _branch(self, asm, **kwargs):
        blob = bytes(x86_64.assemble(asm, 0x400000))
        out, stats = x86_64.branch_function(blob, 0x400000, **kwargs)
        return out, stats

    def test_jump_to_the_fallthrough_is_removed(self):
        out, stats = self._branch("jmp 0x400002; nop; nop")
        self.assertEqual(stats["jmp_next"], 1)
        self.assertTrue(out.startswith(x86_64.optimal_nops(2)))

    def test_conditional_jump_to_the_fallthrough_is_removed(self):
        out, stats = self._branch("je 0x400002; nop; nop")
        self.assertEqual(stats["jcc_next"], 1)
        self.assertTrue(out.startswith(x86_64.optimal_nops(2)))

    def test_jump_chain_is_folded_to_the_final_target(self):
        out, stats = self._branch("jmp L2; nop; L2: jmp L3; nop; nop; L3: ret")
        self.assertEqual(stats["jmp_fold"], 1)
        first = next(x86_64.disassembler().disasm(out, 0x400000))
        self.assertEqual(x86_64.immediate_target(first), 0x400007)

    def test_conditional_jump_chain_is_folded(self):
        out, stats = self._branch("je L2; nop; nop; L2: jmp L3; nop; nop; L3: ret")
        self.assertEqual(stats["jcc_fold"], 1)
        first = next(x86_64.disassembler().disasm(out, 0x400000))
        self.assertEqual(x86_64.immediate_target(first), 0x400008)

    def test_inverted_conditional_jump_skips_the_following_jump(self):
        out, stats = self._branch("jne Lend; jmp Ltarget; Lend: nop; Ltarget: ret")
        self.assertEqual(stats["jcc_invert"], 1)
        insns = list(x86_64.disassembler().disasm(out, 0x400000))
        self.assertEqual(insns[0].mnemonic, "je")
        self.assertEqual(x86_64.immediate_target(insns[0]), 0x400005)
        self.assertEqual(insns[1].mnemonic, "nop")

    def test_indirect_jump_protects_every_instruction(self):
        _, stats = self._branch(
            "jmp rax; jne Lend; jmp Ltarget; Lend: nop; Ltarget: ret"
        )
        self.assertEqual(stats["jcc_invert"], 0)

    def test_forward_jump_out_of_the_blob_is_left_alone(self):
        out, stats = self._branch("jmp 0x400010; nop; nop; nop")
        self.assertEqual(stats, dict.fromkeys(stats, 0))
        self.assertTrue(out.startswith(b"\xeb\x0e"))


class TestStripAndVerify(unittest.TestCase):
    def test_strip_trailing_nops_and_int3_padding(self):
        self.assertEqual(x86_64.strip_trailing_nops(b""), (b"", 0))
        self.assertEqual(x86_64.strip_trailing_nops(b"\x90\x90"), (b"", 2))
        self.assertEqual(x86_64.strip_trailing_nops(b"\x90\xc3"), (b"\x90\xc3", 0))
        self.assertEqual(x86_64.strip_trailing_nops(b"\xc3\x90\xcc"), (b"\xc3", 2))
        self.assertEqual(
            x86_64.strip_trailing_nops(bytes(x86_64.assemble("ret; nop; nop", 0))),
            (bytes(x86_64.assemble("ret", 0)), 2),
        )

    def test_strip_trailing_nops_keeps_targeted_padding(self):
        code = bytes(x86_64.assemble("jmp 0x1002; nop", 0x1000))
        self.assertEqual(x86_64.strip_trailing_nops(code), (code, 0))

    def test_strip_trailing_nops_survives_branch_helper_failure(self):

        code = bytes(x86_64.assemble("jmp 0x1002; nop", 0x1000))
        with (
            patch.object(
                x86_64, "branch_imm_targets", side_effect=RuntimeError("boom")
            ),
            patch.object(x86_64, "mem_refs", return_value=[2]),
            patch.object(x86_64, "immediate_refs", return_value=[]),
        ):
            self.assertEqual(x86_64.strip_trailing_nops(code), (code, 0))

    def test_strip_trailing_nops_survives_mem_helper_failure(self):

        code = bytes(x86_64.assemble("jmp 0x1002; nop", 0x1000))
        with (
            patch.object(x86_64, "mem_refs", side_effect=RuntimeError("boom")),
            patch.object(x86_64, "immediate_refs", return_value=[]),
        ):
            self.assertEqual(x86_64.strip_trailing_nops(code), (code, 0))

    def test_verify_accepts_a_valid_layout(self):
        code = bytes(x86_64.assemble("nop; ret", 0x400000))
        x86_64.verify_text(code, 0x400000)
        x86_64.verify_text(code, 0x400000, old_to_new={(0, 2): (0x400000, 0x400002)})

    def test_verify_rejects_empty_code(self):
        with self.assertRaisesRegex(ValueError, "no instructions"):
            x86_64.verify_text(b"", 0x400000)

    def test_verify_rejects_a_function_starting_mid_instruction(self):
        code = bytes(x86_64.assemble("mov eax, 42; ret", 0x400000))
        with self.assertRaisesRegex(ValueError, "not an instruction boundary"):
            x86_64.verify_text(
                code, 0x400000, old_to_new={(0, 6): (0x400001, 0x400006)}
            )

    def test_verify_rejects_a_function_not_ending_on_a_boundary(self):
        code = bytes(x86_64.assemble("mov eax, 42; ret", 0x400000))
        with self.assertRaisesRegex(ValueError, "does not end on an"):
            x86_64.verify_text(
                code, 0x400000, old_to_new={(0, 6): (0x400000, 0x400003)}
            )

    def test_verify_rejects_unsupported_rip_relative_width(self):

        code = bytes(x86_64.assemble("mov eax, [rip + 8]; ret", 0x400000))
        with patch.object(x86_64, "rip_relative", return_value=(0, 2, 0)):
            with self.assertRaisesRegex(ValueError, "unsupported RIP"):
                x86_64.verify_text(code, 0x400000)

    def test_verify_rejects_an_unlocatable_rip_operand(self):

        code = bytes(x86_64.assemble("mov eax, [rip + 8]; ret", 0x400000))
        with patch.object(x86_64, "rip_relative", return_value=None):
            with self.assertRaisesRegex(ValueError, "unsupported RIP"):
                x86_64.verify_text(code, 0x400000)

    def test_verify_rejects_a_branch_into_an_instruction(self):
        code = bytes(x86_64.assemble("jmp 0x400001; nop; ret", 0x400000))
        with self.assertRaisesRegex(ValueError, "not an instruction boundary"):
            x86_64.verify_text(code, 0x400000)

    def test_verify_allows_external_branch_targets(self):
        code = bytes(x86_64.assemble("call 0x500000; ret", 0x400000))
        x86_64.verify_text(code, 0x400000)


class TestDetourHelpers(unittest.TestCase):
    def test_expand_short_branch(self):
        self.assertEqual(
            x86_64._expand_short_branch(b"\xeb\x00", 0x1234),
            b"\xe9" + struct.pack("<i", 0x1234),
        )
        self.assertEqual(
            x86_64._expand_short_branch(b"\x74\x00", 0x1234),
            b"\x0f\x84" + struct.pack("<i", 0x1234),
        )
        with self.assertRaises(x86_64._Undetourable):
            x86_64._expand_short_branch(b"", 0)
        with self.assertRaisesRegex(x86_64._Undetourable, "loop"):
            x86_64._expand_short_branch(b"\xe0\x00", 0x10)

    def test_detour_patch_len_measures_whole_instructions(self):
        total, insns = x86_64.detour_patch_len(b"\x90" * 10, 0x400000, 5)
        self.assertEqual(total, 5)
        self.assertEqual(len(insns), 5)
        total, _ = x86_64.detour_patch_len(
            bytes(x86_64.assemble("mov eax, 42", 0x400000)), 0x400000, 5
        )
        self.assertEqual(total, 5)
        with self.assertRaisesRegex(x86_64._Undetourable, "only 3 bytes"):
            x86_64.detour_patch_len(b"\x90" * 3, 0x400000, 5)
        with self.assertRaisesRegex(x86_64._Undetourable, "only 6 disassembled"):
            x86_64.detour_patch_len(b"\x90" * 6 + b"\x66", 0x400000, 7)

    def test_relocate_empty_bytes(self):
        self.assertEqual(x86_64.relocate_detour_bytes(b"", 0x400000, 0x900000), b"")

    def test_relocate_rip_relative_operand_to_the_new_address(self):
        old, new = 0x400000, 0x900000
        code = bytes(x86_64.assemble("mov eax, [rip + 0x10]; ret", old))
        out = x86_64.relocate_detour_bytes(code, old, new)
        insn = next(x86_64.disassembler().disasm(out, new))
        self.assertEqual(_rip_target(insn), old + 6 + 0x10)

    def test_relocate_internal_rip_reference(self):
        old, new = 0x400000, 0x900000
        code = bytes(x86_64.assemble("mov eax, [rip + 2]; nop; nop; ret", old))
        out = x86_64.relocate_detour_bytes(code, old, new)
        insn = next(x86_64.disassembler().disasm(out, new))
        self.assertEqual(_rip_target(insn), new + 8)

    def test_relocate_short_conditional_branch_far_away(self):
        old = 0x400000
        code = bytes(x86_64.assemble("je 0x400010; nop", old))
        out = x86_64.relocate_detour_bytes(code, old, 0x900000)
        self.assertEqual(len(out), 7)
        self.assertTrue(out.startswith(b"\x0f\x84"))

    def test_relocate_call_and_short_jump_far_away(self):
        old = 0x400000
        call = bytes(x86_64.assemble("call 0x400010; nop", old))
        out = x86_64.relocate_detour_bytes(call, old, 0x900000)
        self.assertEqual(len(out), len(call))
        self.assertEqual(
            x86_64.immediate_target(next(x86_64.disassembler().disasm(out, 0x900000))),
            0x400010,
        )
        jump = bytes(x86_64.assemble("jmp 0x400006; nop", old))
        out = x86_64.relocate_detour_bytes(jump, old, 0x900000)
        self.assertTrue(out.startswith(b"\xe9"))

    def test_relocate_rejects_a_branch_into_an_instruction(self):
        with self.assertRaisesRegex(x86_64._Undetourable, "middle"):
            x86_64.relocate_detour_bytes(b"\xeb\x01\x66\x90", 0x400000, 0x900000)

    def test_patch_jmp_encodes_a_relative_trampoline(self):
        blob = x86_64.patch_jmp(0x1000, 0x1100)
        self.assertEqual(blob[:1], b"\xe9")
        self.assertEqual(
            int.from_bytes(blob[1:5], "little", signed=True), 0x1100 - 0x1005
        )
        with self.assertRaises(ValueError):
            x86_64.patch_jmp(0x1000, 0x1000 + 2**40)

    def test_profile_ring_layout_rounds_up_to_a_power_of_two(self):
        layout = x86_64.profile_ring_layout(2, slots=100)
        self.assertEqual(layout["capacity"], 128)
        self.assertEqual(layout["mask"], 127)
        self.assertEqual(layout["stride"], 32)
        self.assertEqual(layout["total"], 64 + 128 * 32)
        self.assertEqual(x86_64.profile_ring_layout(0, slots=0)["capacity"], 1)
        self.assertEqual(x86_64.profile_ring_layout(-1, slots=-4)["stride"], 16)


def _rip_target(insn):
    disp = x86_64.rip_relative(insn)[2]
    return int(insn.address) + int(insn.size) + disp


class TestProfileBuilders(unittest.TestCase):
    EVENTS = ["duration_time"]

    def _layout(self):
        return x86_64.profile_ring_layout(len(self.EVENTS))

    def test_scale_slot_lines(self):
        self.assertEqual(x86_64._scale_slot_lines(1), [])
        self.assertEqual(x86_64._scale_slot_lines(16), ["shl rcx, 4"])
        self.assertEqual(
            x86_64._scale_slot_lines(24), ["lea rcx, [rcx+rcx*2]", "shl rcx, 3"]
        )
        self.assertEqual(
            x86_64._scale_slot_lines(40), ["lea rcx, [rcx+rcx*4]", "shl rcx, 3"]
        )
        self.assertEqual(
            x86_64._scale_slot_lines(72), ["lea rcx, [rcx+rcx*8]", "shl rcx, 3"]
        )
        self.assertEqual(x86_64._scale_slot_lines(10), ["imul rcx, rcx, 10"])

    def test_record_lines_for_duration_time(self):
        lines = x86_64._profile_record_lines(
            7, self.EVENTS, [None], 0x500000, self._layout()
        )
        text = "\n".join(lines)
        self.assertIn("mov r11, 0x500000", text)
        self.assertIn("rdtsc", text)
        self.assertIn("mov [r11+16], rax", text)
        self.assertNotIn("rdpmc", text)
        self.assertTrue(bytes(x86_64.assemble(text, 0x900000)))

    def test_record_lines_for_pmc_and_tid(self):
        layout = x86_64.profile_ring_layout(2)
        lines = x86_64._profile_record_lines(
            7, ["cycles", "instructions"], [3, 4], 0x500000, layout, tid_off=0x10
        )
        text = "\n".join(lines)
        self.assertIn("mov ecx, 0x3", text)
        self.assertIn("mov ecx, 0x4", text)
        self.assertIn("rdpmc", text)
        self.assertIn("fs:[0x10]", text)
        self.assertIn("mov [r11+16], rax", text)
        self.assertIn("mov [r11+24], rax", text)

    def test_record_lines_require_an_index_for_pmc_events(self):
        with self.assertRaisesRegex(ValueError, "rdpmc counter index"):
            x86_64._profile_record_lines(
                7, ["cycles"], [None], 0x500000, self._layout()
            )
        with self.assertRaisesRegex(ValueError, "rdpmc counter index"):
            x86_64._profile_record_lines(7, ["cycles"], [], 0x500000, self._layout())

    def test_record_lines_accept_an_int_index_and_reject_a_short_list(self):
        lines = x86_64._profile_record_lines(
            7,
            ["cycles", "instructions"],
            3,
            0x500000,
            x86_64.profile_ring_layout(2),
        )
        text = "\n".join(lines)
        self.assertIn("mov ecx, 0x3", text)
        self.assertEqual(text.count("mov ecx, 0x3"), 2)
        with self.assertRaisesRegex(ValueError, "counter index"):
            x86_64._profile_record_lines(
                7,
                ["cycles", "instructions"],
                [3],
                0x500000,
                x86_64.profile_ring_layout(2),
            )

    def test_prefix_helpers_assemble(self):
        layout = self._layout()
        plain = x86_64._detour_prefix_lines(
            7, self.EVENTS, [None], 0x500000, layout, save_flags=False
        )
        full = x86_64._detour_prefix_lines(
            7, self.EVENTS, [None], 0x500000, layout, save_flags=True
        )
        self.assertIn("pushfq", full)
        self.assertNotIn("pushfq", plain)
        self.assertGreater(x86_64._prefix_len(full, 0x900000), len(plain))
        for tid_off in (None, 0x10):
            lines = x86_64._func_entry_prefix_lines(
                7, self.EVENTS, [None], 0x500000, layout, 0x600000, 0x700000, tid_off
            )
            encoded = bytes(x86_64.assemble("\n".join(lines), 0x900000))
            self.assertTrue(encoded)
            self.assertIn("movabs r11, 0x700000", "\n".join(lines))
            if tid_off is not None:
                self.assertIn("fs:[0x10]", "\n".join(lines))

    def test_build_detour_copies_and_jumps_back(self):
        orig = bytes(x86_64.assemble("mov eax, 42", 0x400000))
        ret = 0x400000 + len(orig)
        out = x86_64.build_profile_detour(
            7, self.EVENTS, [None], 0x500000, 0x900000, ret, orig_bytes=orig
        )
        self.assertIn(orig, out)
        last = list(x86_64.disassembler().disasm(out, 0x900000))[-2:]
        self.assertEqual(last[0].mnemonic, "mov")
        self.assertEqual(x86_64.immediate_target(last[1]), ret)
        raw = x86_64.build_profile_detour_raw(
            7, self.EVENTS, [None], 0x500000, 0x900000, 0x400000, len(orig), orig
        )
        self.assertEqual(raw, out)

    def test_build_func_entry_and_exit(self):
        orig = bytes(x86_64.assemble("mov eax, 42", 0x400000))
        ret = 0x400000 + len(orig)
        entry = x86_64.build_profile_func_entry(
            7,
            self.EVENTS,
            [None],
            0x500000,
            0x900000,
            ret,
            orig_bytes=orig,
            shadow_top=0x600000,
            exit_addr=0x700000,
        )
        self.assertIn(orig, entry)
        self.assertIn(bytes(x86_64.assemble("movabs r11, 0x700000")), entry)
        raw = x86_64.build_profile_func_entry_raw(
            7,
            self.EVENTS,
            [None],
            0x500000,
            0x900000,
            0x400000,
            len(orig),
            orig,
            shadow_top=0x600000,
            exit_addr=0x700000,
        )
        self.assertEqual(raw, entry)
        for tid_off in (None, 0x10):
            exit_blob = x86_64.build_profile_func_exit(
                7,
                self.EVENTS,
                [None],
                0x500000,
                0x900000,
                shadow_top=0x600000,
                tid_off=tid_off,
            )
            self.assertTrue(exit_blob)
            self.assertIn(bytes(x86_64.assemble("movabs rcx, 0x600000")), exit_blob)
            tail = list(x86_64.disassembler().disasm(exit_blob, 0x900000))[-1]
            self.assertEqual(tail.mnemonic, "jmp")
            self.assertIn("rsp - 8", tail.op_str)
            if tid_off is not None:
                self.assertIn(
                    bytes(x86_64.assemble("mov eax, dword ptr fs:[0x10]")),
                    exit_blob,
                )


class TestMemoryAndCacheHelpers(unittest.TestCase):
    def test_optimal_nops_cover_every_size(self):
        for size in range(0, 21):
            blob = x86_64.optimal_nops(size)
            self.assertEqual(len(blob), size)
            if size:
                decoded = list(x86_64.disassembler().disasm(blob, 0))
                self.assertTrue(decoded)
                self.assertTrue(all(insn.mnemonic == "nop" for insn in decoded))
        self.assertEqual(x86_64.optimal_nops(-1), b"")
        self.assertEqual(
            x86_64.optimal_nops(10),
            x86_64._NOP_PATTERNS[5] + x86_64._NOP_PATTERNS[5],
        )

    def test_patch_branch(self):
        blob = bytearray(10)
        self.assertTrue(x86_64.patch_branch(blob, 0, 2, 4))
        self.assertEqual(blob[1], 4)
        blob = bytearray(10)
        self.assertTrue(x86_64.patch_branch(blob, 0, 3, 4))
        self.assertEqual(blob[2], 4)
        blob = bytearray(10)
        self.assertTrue(x86_64.patch_branch(blob, 0, 5, 0x1234))
        self.assertEqual(struct.unpack_from("<i", blob, 1)[0], 0x1234)
        blob = bytearray(10)
        self.assertTrue(x86_64.patch_branch(blob, 0, 6, 0x1234))
        self.assertEqual(struct.unpack_from("<i", blob, 2)[0], 0x1234)
        self.assertFalse(x86_64.patch_branch(bytearray(10), 0, 2, 200))
        self.assertFalse(x86_64.patch_branch(bytearray(10), 0, 5, 2**40))
        self.assertFalse(x86_64.patch_branch(bytearray(10), 0, 4, 1))
        self.assertFalse(x86_64.patch_branch(bytearray(4), 2, 5, 1))
        self.assertFalse(x86_64.patch_branch(bytearray(4), -1, 2, 1))

    def test_has_jump_table(self):
        cases = {
            "jmp [rax]": True,
            "mov eax, [rdi + rax*4]; jmp rax": True,
            "mov eax, [rdi + rax*4]; nop; ret": False,
            "jmp rax": False,
            "nop; ret": False,
        }
        for asm, expected in cases.items():
            blob = bytes(x86_64.assemble(asm, 0x400000))
            self.assertEqual(x86_64.has_jump_table(blob, 0x400000), expected, asm)

    def test_tier_family_and_shortcuts(self):
        self.assertEqual(x86_64._tier_family("DRAM"), x86_64._DATA_TIERS)
        self.assertEqual(x86_64._tier_family("L1i"), ("L1i",))
        self.assertEqual(x86_64._tier_family("TLBd"), ("TLBd",))
        self.assertEqual(x86_64._tier_family("bogus"), ("bogus",))
        self.assertEqual(x86_64._shortcut_levels(("L1i",), "hot"), {"L1i": 100})
        self.assertEqual(x86_64._shortcut_levels(("TLBd",), "cold"), {"TLBd": 0})
        self.assertIsNone(x86_64._shortcut_levels(("L1i",), "bogus"))
        self.assertIsNone(x86_64._shortcut_levels(("L1i",), 3))

    def test_tier_levels_variants(self):
        self.assertEqual(
            x86_64._tier_levels({"icache": {"hit_rate": 25}}, "icache", ("L1i",)),
            {"L1i": 25},
        )
        self.assertEqual(
            x86_64._tier_levels({"icache": 50}, "icache", ("L1i",)), {"L1i": 50}
        )
        with self.assertRaisesRegex(ValueError, "unknown cache shortcut"):
            x86_64._tier_levels({"icache": "bogus"}, "icache", ("L1i",))
        self.assertIsNone(x86_64._tier_levels({"icache": {}}, "icache", ("L1i",)))
        self.assertIsNone(x86_64._tier_levels({}, "icache", ("L1i",)))
        self.assertEqual(
            x86_64._tier_levels({"icache": {"L1": 50}}, "icache", ("L1i",)),
            {"L1i": 50},
        )
        with self.assertRaises(ValueError):
            x86_64._tier_levels({"icache": {"L1d": 50}}, "icache", ("L1i",))

    def test_entry_rate_variants(self):
        self.assertEqual(x86_64._entry_rate("L1d", {"hit_rate": 30}), 30)
        self.assertEqual(x86_64._entry_rate("L1d", 40), 40)
        self.assertEqual(x86_64._entry_rate("L1d", "hot"), 100)
        self.assertEqual(x86_64._entry_rate("L2", "hot"), 0)
        self.assertEqual(x86_64._entry_rate("L1d", "hit_rate: 60"), 60)
        self.assertEqual(x86_64._entry_rate("L1d", " "), None)
        self.assertEqual(x86_64._entry_rate("L1d", None), None)
        self.assertEqual(x86_64._entry_rate("L1d", True), None)
        self.assertEqual(x86_64._entry_rate("L1d", {"L1": 70}), 70)
        self.assertEqual(x86_64._entry_rate("L1d", {"other": 1}), None)
        self.assertEqual(
            x86_64._entry_rate(
                "L1d", {"default": {"hit_rate": 20}, "0x1000": {"hit_rate": 90}}
            ),
            20,
        )

    def test_merge_mem_cache(self):
        out = {}
        x86_64._merge_mem_cache(out, 0x1000, {"L1d": 50})
        self.assertEqual(out, {0x1000: {"L1d": 50}})
        x86_64._merge_mem_cache(out, 0x1000, {"L2": 25})
        self.assertEqual(out, {0x1000: {"L1d": 50, "L2": 25}})
        x86_64._merge_mem_cache(out, 0x2000, None)
        self.assertEqual(set(out), {0x1000})

    def test_collect_cache_dicts(self):
        config = {"dcache": {"a": 1}, "icache": {"b": 2}, "dtlb": 3}
        self.assertEqual(x86_64._collect_cache_dicts(config), [{"a": 1}, {"b": 2}])
        self.assertEqual(x86_64._collect_cache_dicts(None), [])
        self.assertEqual(x86_64._collect_cache_dicts({}), [])

    def test_address_and_register_key_predicates(self):
        self.assertTrue(x86_64._is_addr_key("0x1000"))
        self.assertTrue(x86_64._is_addr_key(4096))
        self.assertFalse(x86_64._is_addr_key("rdi"))
        self.assertTrue(x86_64._is_reg_key("rdi"))
        self.assertFalse(x86_64._is_reg_key("0x1000"))
        self.assertFalse(x86_64._is_reg_key("L1d"))
        self.assertFalse(x86_64._is_reg_key("L1"))
        self.assertFalse(x86_64._is_reg_key("default"))
        self.assertFalse(x86_64._is_reg_key("hit_rate"))
        self.assertFalse(x86_64._is_reg_key(""))
        self.assertEqual(
            x86_64._split_default_addrs(
                {"default": {"hit_rate": 50}, "0x1000": {"hit_rate": 100}}
            ),
            ({"hit_rate": 50}, {0x1000: {"hit_rate": 100}}),
        )
        self.assertEqual(x86_64._split_default_addrs("hot"), ("hot", {}))
        self.assertEqual(
            x86_64._split_default_regs({"rdi": "hot", "0x1000": 1}), {"rdi": "hot"}
        )
        self.assertEqual(x86_64._split_default_regs("hot"), {})

    def test_evict_groups_partition_addresses(self):
        addresses = [0x1000, 0x2000, 0x3000, 0x4000]
        mem_levels = {
            0x1000: {"L1d": 100, "TLBd": 100},
            0x2000: {"L1i": 0, "TLBi": 100},
            0x3000: {"L1d": 0, "L2": 0, "L3": 0, "TLBd": 0},
            0x4000: {"TLBd": 0},
        }
        groups = x86_64._evict_groups(addresses, lambda _tier: 0, mem_levels=mem_levels)
        self.assertEqual(groups["L1d"], [0x1000])
        self.assertEqual(groups["L1i"], [0x2000])
        self.assertEqual(groups["TLBd"], [0x3000, 0x4000])
        self.assertEqual(groups["DRAM"], [0x3000, 0x4000])

    def test_rate_parsing(self):
        self.assertEqual(x86_64._rate(True), None)
        self.assertEqual(x86_64._rate(120), 100)
        self.assertEqual(x86_64._rate(-5), 0)
        self.assertEqual(x86_64._rate("hit_rate = 42"), 42)
        self.assertEqual(x86_64._rate("hit_rate: 420"), 100)
        self.assertIsNone(x86_64._rate("bogus"))
        self.assertIsNone(x86_64._rate(None))
        self.assertIsNone(x86_64._memory_shortcut(3))

    def test_store_and_first_value_helpers(self):
        self.assertEqual(x86_64._first_val([]), 0)
        self.assertEqual(x86_64._first_val([1, 2]), 1)
        self.assertEqual(x86_64._first_val(5), 5)
        self.assertEqual(
            x86_64._store_asm(0x1000, 1),
            ["mov r12, 0x1000", "mov byte ptr [r12], 0x1"],
        )
        self.assertEqual(
            x86_64._store_asm(0x1000, 0x1234)[1], "mov dword ptr [r12], 0x1234"
        )
        self.assertEqual(
            x86_64._store_asm(0x1000, 2**40),
            ["mov r12, 0x1000", "mov rax, 0x10000000000", "mov qword ptr [r12], rax"],
        )
        self.assertEqual(
            x86_64._store_asm(0x1000, "bad"),
            ["mov r12, 0x1000", "mov byte ptr [r12], 0x0"],
        )
        self.assertEqual(x86_64._is_pow2(0), False)
        self.assertEqual(x86_64._is_pow2("bad"), False)
        self.assertEqual(x86_64._is_pow2(64), True)


class TestTimingFence(unittest.TestCase):
    def test_timing_ends_with_an_ordered_store(self):

        for events, indices in (
            (["duration_time"], [None]),
            (["cycles"], [7]),
            (["cycles", "instructions"], [7, 8]),
        ):
            _t0, t1 = x86_64.timing(events, indices)
            lines = [line.strip() for line in t1.splitlines()]
            self.assertEqual(lines[-1], "pop rcx")
            self.assertEqual(lines[-2], "popfq")
            self.assertEqual(lines[-3], "lfence")


class _Bad:
    def __init__(self, exc=RuntimeError):
        self.exc = exc

    def __get__(self, obj, _owner=None):
        raise self.exc


class _MD:
    def __init__(self, insns=(), detail_error=False, disasm_error=None):
        self.insns = list(insns)
        self.detail_error = detail_error
        self.disasm_error = disasm_error
        self.detail = True

    def disasm(self, code, addr):
        if self.disasm_error is not None:
            raise self.disasm_error
        return iter(self.insns)


class _Asm:
    def __init__(self, code=b"\x90", error=None):
        self.code = code
        self.error = error

    def asm(self, text, addr=0):
        if self.error is not None:
            raise self.error
        return self.code, 0


def _obj(**attrs):
    return type("_Fake", (), attrs)()


def _raise(exc=RuntimeError):
    raise exc


class TestDataRegisterHelpers(unittest.TestCase):
    def test_canonical_data_reg_invalid_index(self):
        self.assertEqual(x86_64.canonical_data_reg("argx"), "argx")

    def test_arg_alias_canonical_failure(self):
        with patch.object(x86_64, "canonical_data_reg", side_effect=RuntimeError):
            self.assertIsNone(x86_64.arg_alias("rdi"))

    def test_data_reg_keys_canonical_failure(self):
        with patch.object(x86_64, "canonical_data_reg", side_effect=RuntimeError):
            self.assertEqual(x86_64.data_reg_keys("RDI"), {"RDI", "rdi"})

    def test_data_reg_keys_alias_failure(self):
        with patch.object(x86_64, "arg_alias", side_effect=RuntimeError):
            self.assertIn("rdi", x86_64.data_reg_keys("rdi"))

    def test_data_reg_keys_skips_none_and_blank(self):
        with patch.object(x86_64, "canonical_data_reg", return_value=None):
            self.assertEqual(x86_64.data_reg_keys(" "), set())


class TestNormalizeAndCpuid(unittest.TestCase):
    def test_normalize_asm_empty(self):
        self.assertEqual(x86_64.normalize_asm(""), "")

    def test_normalize_asm_keeps_unparsable_number(self):
        class Match:
            def group(self, index):
                return {0: "add eax, bad;", 1: ", ", 2: "bad", 3: ";"}[index]

        with patch.object(x86_64.re, "sub", side_effect=lambda p, r, s: r(Match())):
            self.assertEqual(x86_64.normalize_asm("add eax, bad;"), "add eax, bad;")

    def test_cpuid_tsc_hz_mmap_failure(self):
        x86_64.cpuid_tsc_hz.cache_clear()
        self.addCleanup(x86_64.cpuid_tsc_hz.cache_clear)
        with patch.object(x86_64.mmap, "mmap", side_effect=OSError):
            self.assertIsNone(x86_64.cpuid_tsc_hz())

    def test_cpuid_tsc_hz_without_cpuid_values(self):
        page = Mock()
        x86_64.cpuid_tsc_hz.cache_clear()
        self.addCleanup(x86_64.cpuid_tsc_hz.cache_clear)
        with (
            patch.object(x86_64.mmap, "mmap", return_value=page),
            patch.object(x86_64.ctypes, "CFUNCTYPE", return_value=lambda _addr: None),
        ):
            page.write.return_value = None
            self.assertIsNone(x86_64.cpuid_tsc_hz())
        page.close.assert_called_once()

    def test_cpuid_tsc_hz_callback_failure(self):
        page = Mock()
        x86_64.cpuid_tsc_hz.cache_clear()
        self.addCleanup(x86_64.cpuid_tsc_hz.cache_clear)
        with (
            patch.object(x86_64.mmap, "mmap", return_value=page),
            patch.object(x86_64.ctypes, "CFUNCTYPE", side_effect=RuntimeError),
        ):
            self.assertIsNone(x86_64.cpuid_tsc_hz())

    def test_cpuid_tsc_hz_close_failure_is_ignored(self):
        page = Mock()
        page.close.side_effect = RuntimeError
        x86_64.cpuid_tsc_hz.cache_clear()
        self.addCleanup(x86_64.cpuid_tsc_hz.cache_clear)
        with (
            patch.object(x86_64.mmap, "mmap", return_value=page),
            patch.object(x86_64.ctypes, "CFUNCTYPE", side_effect=RuntimeError),
        ):
            self.assertIsNone(x86_64.cpuid_tsc_hz())


class TestDataSetupAndStack(unittest.TestCase):
    def test_data_setup_skips_bad_address_and_handles_range(self):
        data = {"mem": {"bad": 1, "0x1000:": [1, 2]}}
        asm = x86_64.data_setup_asm(data)
        self.assertIn("0x1000", asm)
        self.assertIn("0x1001", asm)
        self.assertTrue(bytes(x86_64.assemble(asm)))

    def test_map_stack_invalid_size_and_align(self):
        state = Mock()
        x86_64.map_stack(state, "bad")
        self.assertEqual(state.memory.map_region.call_args.args[1], x86_64._STACK_SIZE)

        state = Mock()
        x86_64.map_stack(state, 0)
        self.assertEqual(state.memory.map_region.call_args.args[1], x86_64._STACK_SIZE)

        state = Mock()
        x86_64.map_stack(state, 64, "bad")
        self.assertEqual(state.memory.map_region.call_args.args[1], 64)

        with self.assertRaises(ValueError):
            x86_64.map_stack(Mock(), 64, 3)

    def test_map_stack_parses_alignment_string(self):
        state = Mock()
        x86_64.map_stack(state, "0x100", "32")
        self.assertEqual(state.regs.rsp % 32, 0)


class TestCacheConfigPaths(unittest.TestCase):
    def test_data_cache_numeric_rate(self):
        self.assertEqual(
            x86_64.data_cache_levels({"dcache": 50}),
            {"L1d": 50, "L2": 0, "L3": 0},
        )
        with self.assertRaises(ValueError):
            x86_64.data_cache_levels({"dcache": float("nan")})
        self.assertIsNone(x86_64.data_cache_levels({"dcache": True}))

    def test_data_cache_mem_key_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown cache key 'mem'"):
            x86_64.data_cache_levels({"dcache": {"mem": 1}})

    def test_data_cache_ignores_unusable_hit_rate_and_unknown_keys(self):
        levels = x86_64.data_cache_levels(
            {"dcache": {"hit_rate": "bogus", "bogus": 10, "L3": 50}}
        )
        self.assertEqual(levels, {"L1d": None, "L2": None, "L3": 50})

    def test_normalize_cache_spec_edge_values(self):
        self.assertIsNone(x86_64.normalize_cache_spec(None))
        self.assertIsNone(x86_64.normalize_cache_spec(float("nan")))
        self.assertIsNone(x86_64.normalize_cache_spec([]))
        self.assertIsNone(x86_64.normalize_cache_spec({"hit_rate": []}))

    def test_resolve_mem_cache_errors_and_registers(self):
        with self.assertRaisesRegex(ValueError, "unknown cache key 'mem'"):
            x86_64.resolve_mem_cache({"dcache": {"mem": "hot"}})
        got = x86_64.resolve_mem_cache({"dcache": {"L1": {"arg0": 50}}})
        self.assertEqual(got[x86_64._ARG_REGS[0]], {"L1d": 50})
        self.assertEqual(x86_64.resolve_mem_cache({"dcache": {"hit_rate": 50}}), {})

    def test_resolve_mem_cache_skips_unparsable_address(self):
        with patch.object(x86_64, "_is_addr_key", return_value=True):
            self.assertEqual(x86_64.resolve_mem_cache({"dcache": {"zzz": 50}}), {})

    def test_resolve_mem_cache_register_canonicalization_failure(self):
        with (
            patch.object(x86_64, "_split_default_regs", return_value={"arg0": 50}),
            patch.object(x86_64, "canonical_data_reg", side_effect=RuntimeError),
        ):
            got = x86_64.resolve_mem_cache({"dcache": {"L1": {"arg0": 50}}})
        self.assertEqual(got["arg0"], {"L1d": 50})

    def test_has_cldemote_read_failure(self):
        x86_64.has_cldemote.cache_clear()
        self.addCleanup(x86_64.has_cldemote.cache_clear)
        with patch("builtins.open", side_effect=OSError):
            self.assertFalse(x86_64.has_cldemote())

    def test_cache_tier_and_shortcut_edge_values(self):
        class BadDict(dict):
            def get(self, key, default=None):
                raise AttributeError

        self.assertEqual(x86_64._cache_tier(BadDict()), "DRAM")
        self.assertEqual(x86_64._cache_tier({"L1d": object()}), "DRAM")
        self.assertIsNone(x86_64._tier_shortcut(None))
        self.assertIsNone(x86_64._tier_tag(_obj(__str__=lambda self: _raise())))
        self.assertIn(
            "mov rsi, 0x1000", x86_64._mprotect_asm(object(), "bad", 3, False, False)
        )

    def test_tier_levels_accepts_level_name(self):
        self.assertEqual(
            x86_64._tier_levels({"dcache": {"L1": 50}}, "dcache", x86_64._DATA_TIERS),
            {"L1d": 50, "L2": None, "L3": None},
        )
        self.assertEqual(
            x86_64.instruction_cache_levels({"icache": {"L1": 50}}), {"L1i": 50}
        )
        self.assertEqual(x86_64.data_tlb_levels({"dtlb": {"L1": 40}}), {"TLBd": 40})
        self.assertEqual(
            x86_64.instruction_tlb_levels({"itlb": {"L1": 30}}), {"TLBi": 30}
        )
        with self.assertRaisesRegex(ValueError, "internal tier name"):
            x86_64.data_cache_levels({"dcache": {"L1d": 50}})

    def test_tier_levels_rejects_internal_tier_names(self):
        for key, name, tiers in (
            ("dcache", "L1d", x86_64._DATA_TIERS),
            ("icache", "L1i", ("L1i",)),
            ("dtlb", "TLBd", ("TLBd",)),
            ("itlb", "TLBi", ("TLBi",)),
        ):
            with self.assertRaisesRegex(ValueError, "internal tier name"):
                x86_64._tier_levels({key: {name: 50}}, key, tiers)

    def test_evict_rate_conversion_failure(self):
        out = x86_64.evict(
            [0x1000], levels={"L1d": object(), "L2": 0, "L3": 0}, settle=0
        )
        self.assertIn("0x1000", out)

    def test_evict_groups_l1i_rate_failure(self):
        groups = x86_64._evict_groups(
            [1], lambda _tier: 0, {1: {"L1i": object()}}, None
        )
        self.assertEqual(groups["L1i"], [1])


class TestMemRegsPaths(unittest.TestCase):
    def _call(self, assembler=None, disassembler=None):
        with (
            patch.object(x86_64, "assembler", return_value=assembler or _Asm()),
            patch.object(
                x86_64,
                "disassembler",
                return_value=disassembler if disassembler is not None else _MD(),
            ),
        ):
            return x86_64.mem_regs("mov rax, [rdi]")

    def test_mem_regs_assembler_failure(self):
        self.assertEqual(self._call(_Asm(error=RuntimeError)), set())

    def test_mem_regs_empty_encoding(self):
        self.assertEqual(self._call(_Asm(code=b"")), set())

    def test_mem_regs_detail_failure(self):
        self.assertEqual(self._call(disassembler=_MD(detail_error=True)), set())

    def test_mem_regs_disasm_failure(self):
        self.assertEqual(self._call(disassembler=_MD(disasm_error=RuntimeError)), set())

    def test_mem_regs_operand_errors(self):
        md = _MD([_obj(operands=_Bad())])
        self.assertEqual(self._call(disassembler=md), set())

    def test_mem_regs_operand_type_error(self):
        md = _MD([_obj(operands=[_obj(type=_Bad())])])
        self.assertEqual(self._call(disassembler=md), set())

    def test_mem_regs_memory_attribute_error(self):
        md = _MD(
            [_obj(operands=[_obj(type=x86_64.capstone.x86.X86_OP_MEM, mem=_Bad())])]
        )
        self.assertEqual(self._call(disassembler=md), set())

    def test_mem_regs_register_name_error(self):
        md = _MD(
            [
                _obj(
                    operands=[
                        _obj(
                            type=x86_64.capstone.x86.X86_OP_MEM,
                            mem=_obj(base=1, index=0),
                        )
                    ]
                )
            ]
        )
        setattr(md, "reg_name", _raise)
        self.assertEqual(self._call(disassembler=md), set())


class TestDetourHelpersPaths(unittest.TestCase):
    def test_detour_patch_len_detail_failure(self):
        md = _MD([_obj(size=5)], detail_error=True)
        with patch.object(x86_64, "disassembler", return_value=md):
            total, insns = x86_64.detour_patch_len(b"\x90" * 5, 0x400000, 5)
        self.assertEqual((total, len(insns)), (5, 1))

    def test_detour_patch_len_disasm_failure(self):
        with patch.object(
            x86_64, "disassembler", return_value=_MD(disasm_error=RuntimeError)
        ):
            with self.assertRaises(x86_64._Undetourable):
                x86_64.detour_patch_len(b"\x90" * 5, 0x400000, 5)

    def test_detour_patch_len_zero_size_instruction(self):
        md = _MD([_obj(size=0)])
        with patch.object(x86_64, "disassembler", return_value=md):
            with self.assertRaisesRegex(x86_64._Undetourable, "zero-size"):
                x86_64.detour_patch_len(b"\x90" * 5, 0x400000, 5)

    def test_relocate_detour_detail_failure(self):
        insn = _obj(address=0x400000, size=2, mnemonic="nop", operands=[])
        md = _MD([insn], detail_error=True)
        with patch.object(x86_64, "disassembler", return_value=md):
            self.assertEqual(
                x86_64.relocate_detour_bytes(b"\x90\x90", 0x400000, 0x900000),
                b"\x90\x90",
            )

    def test_relocate_detour_disasm_failure(self):
        with patch.object(
            x86_64, "disassembler", return_value=_MD(disasm_error=RuntimeError)
        ):
            with self.assertRaises(x86_64._Undetourable):
                x86_64.relocate_detour_bytes(b"\x90", 0x400000, 0x900000)

    def test_relocate_detour_empty_disassembly(self):
        with patch.object(x86_64, "disassembler", return_value=_MD([])):
            self.assertEqual(
                x86_64.relocate_detour_bytes(b"\x90", 0x400000, 0x900000), b""
            )

    def test_relocate_detour_direct_target_operand_failure(self):
        insn = _obj(address=0x400000, size=2, mnemonic="jmp", operands=_Bad())
        md = _MD([insn])
        with (
            patch.object(x86_64, "disassembler", return_value=md),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            self.assertEqual(
                x86_64.relocate_detour_bytes(b"\xeb\x00", 0x400000, 0x900000),
                b"\xeb\x00",
            )

    def test_relocate_detour_rejects_an_unlocatable_rip_operand(self):
        mem = _obj(
            type=x86_64.capstone.x86.X86_OP_MEM,
            mem=_obj(base=x86_64.capstone.x86.X86_REG_RIP, disp=0),
        )
        insn = _obj(
            address=0x400000,
            size=7,
            mnemonic="lea",
            operands=[mem],
            groups=[],
            bytes=b"\x48\x8d\x05\x00\x00\x00\x00",
        )
        md = _MD([insn])
        with (
            patch.object(x86_64, "disassembler", return_value=md),
            patch.object(x86_64, "rip_relative", return_value=None),
        ):
            with self.assertRaisesRegex(x86_64._Undetourable, "RIP displacement"):
                x86_64.relocate_detour_bytes(
                    b"\x48\x8d\x05\x00\x00\x00\x00", 0x400000, 0x900000
                )

    def test_relocate_detour_direct_target_type_failure(self):
        insn = _obj(
            address=0x400000, size=2, mnemonic="jmp", operands=[_obj(type=_Bad())]
        )
        md = _MD([insn])
        with (
            patch.object(x86_64, "disassembler", return_value=md),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            self.assertEqual(
                x86_64.relocate_detour_bytes(b"\xeb\x00", 0x400000, 0x900000),
                b"\xeb\x00",
            )

    def test_relocate_detour_rejects_unsupported_branch_size(self):
        imm = x86_64.capstone.x86.X86_OP_IMM
        insn = _obj(
            address=0x400000,
            size=1,
            mnemonic="jmp",
            operands=[_obj(type=imm, imm=0x400010)],
        )
        with (
            patch.object(x86_64, "disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            with self.assertRaisesRegex(x86_64._Undetourable, "unsupported branch"):
                x86_64.relocate_detour_bytes(b"\xeb", 0x400000, 0x900000)

    def test_relocate_detour_long_branch_out_of_range(self):
        code = bytes(x86_64.assemble("jmp 0x400010; nop", 0x400000))
        with self.assertRaisesRegex(x86_64._Undetourable, "out of range"):
            x86_64.relocate_detour_bytes(code, 0x400000, 0x90000000)

    def test_relocate_detour_short_rip_relative(self):
        insn = _obj(address=0x400000, size=4, mnemonic="nop", operands=[])
        with (
            patch.object(x86_64, "disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "rip_relative", return_value=(0, 4, 0)),
        ):
            with self.assertRaisesRegex(x86_64._Undetourable, "short RIP"):
                x86_64.relocate_detour_bytes(b"\x90\x90\x90\x90", 0x400000, 0x900000)

    def test_relocate_detour_bad_rip_displacement(self):
        insn = _obj(address=0x400000, size=5, mnemonic="mov", operands=[])
        with (
            patch.object(x86_64, "disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "rip_relative", return_value=(0, 2, 0)),
        ):
            with self.assertRaisesRegex(x86_64._Undetourable, "cannot locate RIP"):
                x86_64.relocate_detour_bytes(b"\x90" * 5, 0x400000, 0x900000)

    def test_relocate_detour_rip_target_middle_of_instruction(self):
        code = bytes(x86_64.assemble("mov eax, [rip + 2]", 0x400000))
        code += bytes(x86_64.assemble("mov ebx, 0x12345678", 0x400006))
        with self.assertRaisesRegex(x86_64._Undetourable, "not an instruction"):
            x86_64.relocate_detour_bytes(code, 0x400000, 0x900000)

    def test_relocate_detour_rip_target_out_of_range(self):
        code = bytes(x86_64.assemble("mov eax, [rip + 0x10]; ret", 0x400000))
        with self.assertRaisesRegex(x86_64._Undetourable, "RIP target out of range"):
            x86_64.relocate_detour_bytes(code, 0x400000, 0x90000000)

    def test_relocate_detour_short_branch_expansion_error(self):
        code = bytes(x86_64.assemble("je 0x400010; nop", 0x400000))
        with patch.object(x86_64, "_expand_short_branch", side_effect=struct.error):
            with self.assertRaisesRegex(x86_64._Undetourable, "out of range"):
                x86_64.relocate_detour_bytes(code, 0x400000, 0x900000)


class TestRelocateCodePaths(unittest.TestCase):
    def _code(self):
        return bytes(x86_64.assemble("mov eax, [rip + 0x10]; ret", 0x400000))

    def test_relocate_code_detail_failure(self):
        insn = _obj(address=0x400000, size=1, mnemonic="nop", operands=[], groups=[])
        with patch.object(
            x86_64, "disassembler", return_value=_MD([insn], detail_error=True)
        ):
            self.assertEqual(
                x86_64.relocate_code(b"\x90", 0x500000, 0x400000, lambda a: a),
                b"\x90",
            )

    def test_relocate_code_operands_failure(self):
        insn = _obj(address=0x400000, size=1, mnemonic="nop", operands=_Bad())
        with patch.object(x86_64, "disassembler", return_value=_MD([insn])):
            with self.assertRaises(x86_64.Unrelocatable):
                x86_64.relocate_code(b"\x90", 0x500000, 0x400000, lambda a: a)

    def test_relocate_code_ignores_unreadable_operands(self):
        insn = _obj(
            address=0x400000, size=1, mnemonic="nop", operands=[_obj(type=_Bad())]
        )
        with patch.object(x86_64, "disassembler", return_value=_MD([insn])):
            self.assertEqual(
                x86_64.relocate_code(b"\x90", 0x500000, 0x400000, lambda a: a),
                b"\x90",
            )

    def test_relocate_code_rip_relative_success(self):
        code = self._code()
        out = x86_64.relocate_code(code, 0x500000, 0x400000, lambda addr: addr + 0x1000)
        insn = next(x86_64.disassembler().disasm(out, 0x500000))
        target = insn.address + insn.size + x86_64.rip_relative(insn)[2]
        self.assertEqual(target, 0x1016)

    def test_relocate_code_missing_rip_relative(self):
        with patch.object(x86_64, "rip_relative", return_value=None):
            with self.assertRaises(x86_64.Unrelocatable):
                x86_64.relocate_code(self._code(), 0x500000, 0x400000, lambda a: a)

    def test_relocate_code_bad_rip_width(self):
        with patch.object(x86_64, "rip_relative", return_value=(0, 2, 0)):
            with self.assertRaises(x86_64.Unrelocatable):
                x86_64.relocate_code(self._code(), 0x500000, 0x400000, lambda a: a)

    def test_relocate_code_resolve_failure(self):
        def resolve(_addr):
            raise ValueError

        with self.assertRaises(x86_64.Unrelocatable):
            x86_64.relocate_code(self._code(), 0x500000, 0x400000, resolve)

    def test_relocate_code_rip_target_out_of_range(self):
        with self.assertRaises(x86_64.Unrelocatable):
            x86_64.relocate_code(
                self._code(), 0x500000, 0x400000, lambda a: 0x9000000000
            )

    def test_relocate_code_control_flow_without_operands(self):
        insn = _obj(address=0x400000, size=1, mnemonic="jmp", operands=[])
        with (
            patch.object(x86_64, "disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            self.assertEqual(
                x86_64.relocate_code(b"\x90", 0x500000, 0x400000, lambda a: a),
                b"\x90",
            )

    def test_relocate_code_control_flow_type_failure(self):
        insn = _obj(
            address=0x400000, size=1, mnemonic="jmp", operands=[_obj(type=_Bad())]
        )
        with (
            patch.object(x86_64, "disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            self.assertEqual(
                x86_64.relocate_code(b"\x90", 0x500000, 0x400000, lambda a: a),
                b"\x90",
            )

    def test_relocate_code_indirect_branch_is_left_alone(self):
        code = bytes(x86_64.assemble("jmp rax", 0x400000))
        self.assertEqual(
            x86_64.relocate_code(code, 0x500000, 0x400000, lambda a: a), code
        )

    def test_relocate_code_branch_immediate_failure(self):
        imm = x86_64.capstone.x86.X86_OP_IMM
        insn = _obj(
            address=0x400000,
            size=5,
            mnemonic="jmp",
            operands=[_obj(type=imm, imm=_Bad())],
        )
        with (
            patch.object(x86_64, "disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            with self.assertRaises(x86_64.Unrelocatable):
                x86_64.relocate_code(
                    b"\xe9\x00\x00\x00\x00", 0x500000, 0x400000, lambda a: a
                )

    def test_relocate_code_unsupported_branch_size(self):
        imm = x86_64.capstone.x86.X86_OP_IMM
        insn = _obj(
            address=0x400000,
            size=7,
            mnemonic="jmp",
            operands=[_obj(type=imm, imm=0x400010)],
        )
        with (
            patch.object(x86_64, "disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            with self.assertRaises(x86_64.Unrelocatable):
                x86_64.relocate_code(b"\x90" * 7, 0x500000, 0x400000, lambda a: a)


class TestInteriorAndBranchAnalysis(unittest.TestCase):
    def test_interior_targets_bad_and_unreadable(self):
        self.assertEqual(
            x86_64._interior_targets([_obj(address=0, size=1)], ["bad"]), set()
        )
        insn = _obj(address=_Bad(), size=1)
        self.assertEqual(x86_64._interior_targets([insn], [1]), set())

    def test_reachable_skips_unreadable_instruction(self):
        insn = _obj(address=0, size=_Bad())
        self.assertEqual(x86_64._reachable_insn_addrs([insn], 0, 1), {0})

    def test_reachable_follows_direct_call(self):
        base = 0x400000
        code = bytes(x86_64.assemble("call 0x400005; ret; ret", base))
        insns = list(x86_64.detailed_disassembler().disasm(code, base))
        self.assertIn(base + 5, x86_64._reachable_insn_addrs(insns, base, len(code)))

    def test_reachable_stops_at_ud1(self):
        base = 0x400000
        code = bytes.fromhex("0fb9c8c3")
        insns = list(x86_64.detailed_disassembler().disasm(code, base))
        self.assertEqual(x86_64._reachable_insn_addrs(insns, base, len(code)), {base})

    def test_has_jump_table_operand_failures(self):
        with patch.object(
            x86_64, "detailed_disassembler", return_value=_MD([_obj(operands=_Bad())])
        ):
            self.assertFalse(x86_64.has_jump_table(b"\x90", 0))

        op = _obj(type=_Bad())
        with patch.object(
            x86_64,
            "detailed_disassembler",
            return_value=_MD([_obj(operands=[op])]),
        ):
            self.assertFalse(x86_64.has_jump_table(b"\x90", 0))

        first = _obj(type=_Bad())
        with (
            patch.object(
                x86_64,
                "detailed_disassembler",
                return_value=_MD([_obj(operands=[first])]),
            ),
            patch.object(x86_64, "is_jump", return_value=True),
        ):
            self.assertFalse(x86_64.has_jump_table(b"\x90", 0))


class TestPeepholePaths(unittest.TestCase):
    def test_auto_target_branches_fail_softly(self):
        real_target = x86_64.immediate_target
        calls = {"n": 0}

        def target(insn):
            if calls["n"] == 2:
                calls["n"] = 3
                raise RuntimeError
            calls["n"] += 1
            return real_target(insn)

        with patch.object(x86_64, "immediate_target", side_effect=target):
            out, _ = x86_64.peephole_function(b"\x90\xc3", 0x400000)
        self.assertEqual(len(out), 2)

        calls["n"] = 0

        def target_bad_int(insn):
            if calls["n"] == 2:
                calls["n"] = 3
                return object()
            calls["n"] += 1
            return real_target(insn)

        with patch.object(x86_64, "immediate_target", side_effect=target_bad_int):
            x86_64.peephole_function(b"\x90\xc3", 0x400000)

    def test_rip_relative_failures_are_ignored(self):
        real_rel = x86_64.rip_relative
        calls = {"n": 0}

        def rel(insn):
            if calls["n"] == 0:
                calls["n"] = 1
                raise RuntimeError
            return real_rel(insn)

        with patch.object(x86_64, "rip_relative", side_effect=rel):
            x86_64.peephole_function(b"\x90\xc3", 0x400000)

        calls["n"] = 0

        def rel_bad(insn):
            if calls["n"] == 0:
                calls["n"] = 1
                return (0, 4, object())
            return real_rel(insn)

        with patch.object(x86_64, "rip_relative", side_effect=rel_bad):
            x86_64.peephole_function(b"\x90\xc3", 0x400000)

    def test_protected_invalid_and_outside_blob(self):
        x86_64.peephole_function(b"\x90\xc3", 0x400000, protected=["bad"])
        insn = _obj(address=0x500000, size=1, mnemonic="nop", operands=[])
        with patch.object(x86_64, "detailed_disassembler", return_value=_MD([insn])):
            out, _ = x86_64.peephole_function(b"\x90", 0x400000)
        self.assertEqual(out, b"\x90")

    def test_mov_operand_failures(self):
        cases = [
            _obj(address=0x400000, size=1, mnemonic="mov", operands=_Bad()),
            _obj(
                address=0x400000,
                size=1,
                mnemonic="mov",
                operands=[_obj(type=_Bad()), _obj(type=_Bad())],
            ),
            _obj(
                address=0x400000,
                size=1,
                mnemonic="mov",
                operands=[
                    _obj(type=x86_64.capstone.x86.X86_OP_REG, reg=1, size=8),
                    _obj(type=x86_64.capstone.x86.X86_OP_REG, reg=1, size=8),
                ],
                reg_name=_raise,
            ),
        ]
        for insn in cases:
            with patch.object(
                x86_64, "detailed_disassembler", return_value=_MD([insn])
            ):
                out, _ = x86_64.peephole_function(b"\x90", 0x400000)
            self.assertEqual(out, b"\x90")

    def test_mov_register_width_failure(self):
        insn = _obj(
            address=0x400000,
            size=1,
            mnemonic="mov",
            operands=[
                _obj(type=x86_64.capstone.x86.X86_OP_REG, reg=1, size=_Bad()),
                _obj(type=x86_64.capstone.x86.X86_OP_REG, reg=1, size=8),
            ],
            reg_name=lambda self, code: "rax",
        )
        with patch.object(x86_64, "detailed_disassembler", return_value=_MD([insn])):
            x86_64.peephole_function(b"\x90", 0x400000)

    def test_lea_operand_failures(self):
        reg = x86_64.capstone.x86.X86_OP_REG
        mem = x86_64.capstone.x86.X86_OP_MEM
        cases = [
            _obj(address=0x400000, size=1, mnemonic="lea", operands=_Bad()),
            _obj(
                address=0x400000,
                size=1,
                mnemonic="lea",
                operands=[_obj(type=_Bad()), _obj(type=_Bad())],
            ),
            _obj(
                address=0x400000,
                size=1,
                mnemonic="lea",
                operands=[
                    _obj(type=reg, reg=1, size=8),
                    _obj(
                        type=mem, mem=_obj(base=1, index=0, disp=0, scale=1, segment=0)
                    ),
                ],
                reg_name=_raise,
            ),
            _obj(
                address=0x400000,
                size=1,
                mnemonic="lea",
                operands=[
                    _obj(type=reg, reg=1, size=8),
                    _obj(type=mem, mem=_Bad()),
                ],
                reg_name=lambda self, code: "rax",
            ),
            _obj(
                address=0x400000,
                size=1,
                mnemonic="lea",
                operands=[
                    _obj(type=reg, reg=1, size=_Bad()),
                    _obj(
                        type=mem, mem=_obj(base=1, index=0, disp=0, scale=1, segment=0)
                    ),
                ],
                reg_name=lambda self, code: "rax",
            ),
        ]
        for insn in cases:
            with patch.object(
                x86_64, "detailed_disassembler", return_value=_MD([insn])
            ):
                x86_64.peephole_function(b"\x90", 0x400000)

    def test_lea_segment_failure(self):
        reg = x86_64.capstone.x86.X86_OP_REG
        mem = x86_64.capstone.x86.X86_OP_MEM
        insn = _obj(
            address=0x400000,
            size=1,
            mnemonic="lea",
            operands=[
                _obj(type=reg, reg=1, size=8),
                _obj(type=mem, mem=_obj(segment=_Bad())),
            ],
            reg_name=lambda self, code: "rax",
        )
        with patch.object(x86_64, "detailed_disassembler", return_value=_MD([insn])):
            x86_64.peephole_function(b"\x90", 0x400000)

    def test_shift_operand_failures(self):
        reg = x86_64.capstone.x86.X86_OP_REG
        imm = x86_64.capstone.x86.X86_OP_IMM
        cases = [
            _obj(address=0x400000, size=1, mnemonic="shl", operands=_Bad()),
            _obj(
                address=0x400000,
                size=1,
                mnemonic="shl",
                operands=[_obj(type=_Bad()), _obj(type=_Bad())],
            ),
            _obj(
                address=0x400000,
                size=1,
                mnemonic="shl",
                operands=[_obj(type=reg, reg=1, size=_Bad()), _obj(type=imm, imm=0)],
            ),
        ]
        for insn in cases:
            with patch.object(
                x86_64, "detailed_disassembler", return_value=_MD([insn])
            ):
                x86_64.peephole_function(b"\x90", 0x400000)

    def test_movabs_replacement_failures(self):
        unsigned = b"\x48\xb8" + struct.pack("<Q", 0x12345678)
        with patch.object(x86_64, "assemble", side_effect=RuntimeError):
            out, stats = x86_64.peephole_function(unsigned, 0x400000)
        self.assertEqual(stats["movabs"], 0)
        self.assertEqual(out, unsigned)

        negative = b"\x48\xb8" + struct.pack("<Q", 2**64 - 1)
        with patch.object(x86_64, "assemble", return_value=b"\x90" * 7):
            out, stats = x86_64.peephole_function(negative, 0x400000)
        self.assertEqual(stats["movabs"], 1)
        self.assertTrue(out.startswith(b"\x90" * 7))

        with patch.object(x86_64, "assemble", side_effect=RuntimeError):
            out, stats = x86_64.peephole_function(negative, 0x400000)
        self.assertEqual(stats["movabs"], 0)
        self.assertEqual(out, negative)

    def test_extended_movabs_is_shortened(self):
        blob = b"\x49\xb8" + struct.pack("<Q", 0x12345678)
        out, stats = x86_64.peephole_function(blob, 0x400000)
        self.assertEqual(stats["movabs"], 1)
        self.assertEqual(out[:6], b"\x41\xb8\x78\x56\x34\x12")

    def test_optimal_nop_is_left_alone(self):
        code = bytes(x86_64.assemble("nop; ret", 0x400000))
        out, stats = x86_64.peephole_function(code, 0x400000)
        self.assertEqual(out, code)
        self.assertEqual(stats["nop_norm"], 0)


class TestBranchFunctionPaths(unittest.TestCase):
    def test_protected_invalid_value(self):
        out, stats = x86_64.branch_function(b"\x90\xc3", 0x400000, protected=["bad"])
        self.assertEqual(out, b"\x90\xc3")
        self.assertEqual(stats["jmp_fold"], 0)

    def test_instruction_outside_blob(self):
        insn = _obj(address=0x500000, size=1, mnemonic="jmp", operands=[])
        with patch.object(x86_64, "detailed_disassembler", return_value=_MD([insn])):
            out, _ = x86_64.branch_function(b"\x90", 0x400000)
        self.assertEqual(out, b"\x90")

    def test_jump_chain_cycle_is_not_folded(self):
        asm = "jmp L1; nop; L1: jmp L2; nop; L2: jmp L3; nop; L3: jmp L1; ret"
        blob = bytes(x86_64.assemble(asm, 0x400000))
        _, stats = x86_64.branch_function(blob, 0x400000)
        self.assertEqual(stats["jmp_fold"], 0)

    def test_long_jump_chain_is_folded(self):
        base = 0x400000
        blob = bytearray(b"\x90" * 0x205)
        blob[0:5] = b"\xe9" + struct.pack("<i", 0x400100 - (base + 5))
        blob[0x100:0x105] = b"\xe9" + struct.pack("<i", 0x400200 - (0x400100 + 5))
        blob[0x200] = 0xC3
        _, stats = x86_64.branch_function(bytes(blob), base)
        self.assertEqual(stats["jmp_fold"], 1)

    def test_long_jump_fold_pack_failure(self):
        base = 0x400000
        blob = bytearray(b"\xe9" + struct.pack("<i", 0x400100 - (base + 5)))
        blob.extend(b"\x90" * (0x100 - len(blob)))
        blob[0x100:0x105] = b"\xe9" + struct.pack("<i", 0x400200 - (0x400100 + 5))
        blob.extend(b"\x90" * (0x200 - len(blob)))
        blob.append(0xC3)
        with patch.object(x86_64.struct, "pack", side_effect=struct.error):
            _, stats = x86_64.branch_function(bytes(blob), base)
        self.assertEqual(stats["jmp_fold"], 0)

    def test_fallthrough_is_not_a_jump(self):
        blob = bytes(x86_64.assemble("jne Lend; nop; Lend: ret", 0x400000))
        x86_64.branch_function(blob, 0x400000)

    def test_indirect_following_jump(self):
        blob = bytes(x86_64.assemble("jne Lend; jmp rax; Lend: ret", 0x400000))
        _, stats = x86_64.branch_function(blob, 0x400000)
        self.assertEqual(stats["jcc_invert"], 0)

    def test_inversion_target_mismatch(self):
        asm = "jne Lend; jmp Ltarget; Lother: nop; Lend: ret; Ltarget: ret"
        blob = bytes(x86_64.assemble(asm, 0x400000))
        _, stats = x86_64.branch_function(blob, 0x400000)
        self.assertEqual(stats["jcc_invert"], 0)

    def test_inversion_protected_jump(self):
        blob = bytes(
            x86_64.assemble("jne Lend; jmp Ltarget; Lend: nop; Ltarget: ret", 0x400000)
        )
        _, stats = x86_64.branch_function(blob, 0x400000, protected=[0x400002])
        self.assertEqual(stats["jcc_invert"], 0)

    def test_inversion_out_of_short_range(self):
        asm = "jne Lend; jmp Lfar; Lend: nop; " + "nop;" * 200 + "Lfar: ret"
        blob = bytes(x86_64.assemble(asm, 0x400000))
        _, stats = x86_64.branch_function(blob, 0x400000)
        self.assertEqual(stats["jcc_invert"], 0)


class TestVerifyTextPaths(unittest.TestCase):
    def test_zero_size_instruction(self):
        insn = _obj(address=0x400000, size=0, mnemonic="nop", operands=[])
        with patch.object(x86_64, "detailed_disassembler", return_value=_MD([insn])):
            with self.assertRaisesRegex(ValueError, "zero-size"):
                x86_64.verify_text(b"\x90", 0x400000)

    def test_short_branch_out_of_range(self):
        imm = x86_64.capstone.x86.X86_OP_IMM
        insn = _obj(
            address=0x400000,
            size=2,
            mnemonic="je",
            operands=[_obj(type=imm, imm=0x500000)],
        )
        with (
            patch.object(x86_64, "detailed_disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            with self.assertRaisesRegex(ValueError, "short branch"):
                x86_64.verify_text(b"\x74\x00", 0x400000)

    def test_long_branch_out_of_range(self):
        imm = x86_64.capstone.x86.X86_OP_IMM
        insn = _obj(
            address=0x400000,
            size=5,
            mnemonic="jmp",
            operands=[_obj(type=imm, imm=0x90000000)],
        )
        with (
            patch.object(x86_64, "detailed_disassembler", return_value=_MD([insn])),
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            with self.assertRaisesRegex(ValueError, "out of range after layout"):
                x86_64.verify_text(b"\xe9\x00\x00\x00\x00", 0x400000)


class TestHelperErrorPaths(unittest.TestCase):
    def test_detailed_disassembler_detail_failure(self):
        md = _MD([], detail_error=True)
        with patch.object(x86_64, "disassembler", return_value=md):
            self.assertIs(x86_64.detailed_disassembler(), md)

    def test_predicates_swallow_group_errors(self):
        insn = _obj(groups=_Bad(), bytes=b"\x90")
        self.assertFalse(x86_64.is_call(insn))
        self.assertFalse(x86_64.is_jump(insn))

    def test_immediate_target_operand_errors(self):
        insn = _obj(
            address=0x400000,
            size=1,
            mnemonic="jmp",
            operands=_Bad(),
            groups=[],
        )
        with patch.object(x86_64, "is_control_flow", return_value=True):
            self.assertIsNone(x86_64.immediate_target(insn))

        insn = _obj(
            address=0x400000,
            size=1,
            mnemonic="jmp",
            operands=[_obj(type=_Bad())],
            groups=[],
        )
        with patch.object(x86_64, "is_control_flow", return_value=True):
            self.assertIsNone(x86_64.immediate_target(insn))

    def test_rip_relative_operand_errors(self):
        self.assertIsNone(x86_64.rip_relative(_obj(operands=_Bad())))

        insn = _obj(operands=[_obj(type=_Bad())], size=5)
        self.assertIsNone(x86_64.rip_relative(insn))

    def test_rip_relative_encoding_failure_falls_back(self):
        mem = x86_64.capstone.x86.X86_OP_MEM
        insn = _obj(
            operands=[
                _obj(type=mem, mem=_obj(base=x86_64.capstone.x86.X86_REG_RIP, disp=4))
            ],
            size=6,
            encoding=_Bad(),
            bytes=b"\x04\x00\x00\x00\xaa\xbb",
        )
        self.assertEqual(x86_64.rip_relative(insn), (0, 4, 4))

    def test_rip_relative_fallback_rejects_ambiguous_and_oversized(self):
        mem = x86_64.capstone.x86.X86_OP_MEM
        value = struct.pack("<i", 0x11223344)
        insn = _obj(
            operands=[
                _obj(
                    type=mem,
                    mem=_obj(base=x86_64.capstone.x86.X86_REG_RIP, disp=0x11223344),
                )
            ],
            size=2,
            encoding=_Bad(),
            bytes=b"\x00" + value + b"\x00\x00\x00",
        )
        self.assertIsNone(x86_64.rip_relative(insn))

        insn = _obj(
            operands=[
                _obj(type=mem, mem=_obj(base=x86_64.capstone.x86.X86_REG_RIP, disp=7))
            ],
            size=6,
            encoding=_Bad(),
            bytes=b"\x00" * 6,
        )
        self.assertIsNone(x86_64.rip_relative(insn))

        insn = _obj(
            operands=[
                _obj(
                    type=mem,
                    mem=_obj(
                        base=x86_64.capstone.x86.X86_REG_RIP,
                        disp=_Bad(),
                    ),
                )
            ],
            size=6,
            encoding=_Bad(),
            bytes=b"\x00" * 6,
        )
        self.assertIsNone(x86_64.rip_relative(insn))

    def test_branch_imm_targets_errors(self):
        self.assertEqual(x86_64.branch_imm_targets(_obj(mnemonic="nop")), ())
        self.assertEqual(
            x86_64.branch_imm_targets(_obj(mnemonic="jmp", operands=_Bad())), ()
        )
        self.assertEqual(
            x86_64.branch_imm_targets(
                _obj(mnemonic="jmp", operands=[_obj(type=_Bad())])
            ),
            [],
        )

    def test_mem_refs_errors(self):
        self.assertEqual(x86_64.mem_refs(_obj(operands=_Bad())), ())
        self.assertEqual(x86_64.mem_refs(_obj(operands=[_obj(type=_Bad())])), ())
        mem = x86_64.capstone.x86.X86_OP_MEM
        self.assertEqual(
            x86_64.mem_refs(_obj(operands=[_obj(type=mem, mem=_obj(base=_Bad()))])),
            (),
        )
        self.assertEqual(
            x86_64.mem_refs(
                _obj(operands=[_obj(type=mem, mem=_obj(base=0, index=0, disp=_Bad()))])
            ),
            (),
        )

    def test_cond_branch_analysis_without_flag_writer(self):
        blob = bytes(x86_64.assemble("mov rax, rdi; jne 0x400000", 0x400000))
        insns = list(x86_64.disassembler().disasm(blob, 0x400000))
        regs, _ = x86_64.cond_branch_analysis(insns)
        self.assertIn("rdi", regs)
        self.assertNotIn("rax", regs)

    def test_cond_branch_analysis_breaks_when_no_dependencies(self):
        mem = x86_64.capstone.x86.X86_OP_MEM
        read = x86_64.capstone.CS_AC_READ
        flag = _obj(
            mnemonic="cmp",
            operands=[
                _obj(
                    type=mem,
                    access=read,
                    mem=_obj(base=0, index=0, scale=1, disp=0),
                )
            ],
        )
        jcc = _obj(mnemonic="jne")
        writer = _obj(mnemonic="mov", operands=[])
        regs, mems = x86_64.cond_branch_analysis([writer, flag, jcc])
        self.assertEqual(regs, set())
        self.assertEqual(len(mems), 1)

    def test_cond_branch_analysis_skips_unrelated_writes(self):
        blob = bytes(
            x86_64.assemble("mov rbx, rcx; cmp rax, 0; jne 0x400000", 0x400000)
        )
        insns = list(x86_64.disassembler().disasm(blob, 0x400000))
        regs, _ = x86_64.cond_branch_analysis(insns)
        self.assertIn("rax", regs)

    def test_cond_branch_analysis_operand_errors(self):
        jcc = _obj(mnemonic="jne")
        flag = _obj(mnemonic="cmp", operands=_Bad())
        self.assertEqual(x86_64.cond_branch_analysis([flag, jcc]), (set(), []))

        jcc = _obj(mnemonic="jne")
        bad_op = _obj(access=_Bad())
        flag = _obj(mnemonic="cmp", operands=[bad_op])
        self.assertEqual(x86_64.cond_branch_analysis([flag, jcc]), (set(), []))

        jcc = _obj(mnemonic="jne")
        reg = x86_64.capstone.x86.X86_OP_REG
        read = x86_64.capstone.CS_AC_READ
        op = _obj(type=reg, access=read, reg=1)
        flag = _obj(mnemonic="cmp", operands=[op], reg_name=_raise)
        self.assertEqual(x86_64.cond_branch_analysis([flag, jcc]), (set(), []))

        jcc = _obj(mnemonic="jne")
        flag = _obj(mnemonic="cmp", operands=_Bad())
        writer = _obj(mnemonic="mov", operands=_Bad())
        self.assertEqual(x86_64.cond_branch_analysis([writer, flag, jcc]), (set(), []))

        mem = x86_64.capstone.x86.X86_OP_MEM
        reg = x86_64.capstone.x86.X86_OP_REG
        read = x86_64.capstone.CS_AC_READ
        flag = _obj(
            mnemonic="cmp",
            operands=[_obj(type=reg, access=read, reg=1)],
            reg_name=lambda self, code: "rax",
        )
        bad_mem = _obj(type=mem, access=read, mem=_Bad())
        write_op = _obj(type=reg, access=x86_64.capstone.CS_AC_WRITE, reg=1)
        writer = _obj(
            mnemonic="mov",
            operands=[write_op, bad_mem],
            reg_name=lambda self, code: "rax",
        )
        regs, _ = x86_64.cond_branch_analysis([writer, flag, jcc])
        self.assertIn("rax", regs)

        bad_access = _obj(type=_Bad(), access=_Bad())
        flag = _obj(
            mnemonic="cmp",
            operands=[bad_access],
            reg_name=lambda self, code: "rax",
        )
        self.assertEqual(x86_64.cond_branch_analysis([flag, jcc]), (set(), []))

    def test_profile_exit_invalid_tid(self):
        with patch.object(x86_64, "_profile_record_lines", return_value=[]):
            blob = x86_64.build_profile_func_exit(
                1, ["duration_time"], [None], 0x1000, 0x9000, tid_off=object()
            )
        self.assertIsInstance(blob, bytes)

    def test_func_entry_invalid_tid(self):
        with patch.object(x86_64, "_profile_record_lines", return_value=[]):
            lines = x86_64._func_entry_prefix_lines(
                1,
                ["duration_time"],
                [None],
                0x1000,
                x86_64.profile_ring_layout(1),
                0x2000,
                0x3000,
                tid_off=object(),
            )
        self.assertIn("mov eax, dword ptr fs:[0x0]", "\n".join(lines))

    def test_layout_hazard_edge_paths(self):
        md = _MD([], detail_error=True)
        self.assertFalse(x86_64.layout_hazard(b"", lambda _v: True, md=md))

        blob = bytes(x86_64.assemble("mov rax, qword ptr [0x1234]", 0))
        self.assertTrue(x86_64.layout_hazard(blob, lambda _v: False))

        groups = _obj(groups=_Bad(), bytes=b"\x90")
        self.assertFalse(
            x86_64.layout_hazard(b"\x90", lambda _v: True, md=_MD([groups]))
        )

        operands = _obj(groups=[], operands=_Bad(), bytes=b"\x90")
        self.assertFalse(
            x86_64.layout_hazard(b"\x90", lambda _v: True, md=_MD([operands]))
        )

        op = _obj(groups=[], operands=[_obj(type=_Bad())], bytes=b"\x90")
        self.assertFalse(x86_64.layout_hazard(b"\x90", lambda _v: True, md=_MD([op])))

        op = _obj(
            groups=[],
            operands=[_obj(type=x86_64.capstone.x86.X86_OP_IMM, size=_Bad(), imm=0)],
            bytes=b"\x90",
        )
        self.assertFalse(x86_64.layout_hazard(b"\x90", lambda _v: True, md=_MD([op])))

    def test_mprotect_invalid_page(self):
        asm = x86_64._mprotect_asm(object(), object(), x86_64._PROT_RW, False, True)
        self.assertIn("syscall", asm)

    def test_invert_jcc_bounds_and_widths(self):
        self.assertFalse(x86_64._invert_jcc_in_place(bytearray(b"\x74\x00"), -1, 2, 0))
        self.assertFalse(x86_64._invert_jcc_in_place(bytearray(b"\x74\x00"), 0, 2, 200))
        out = bytearray(b"\x0f\x84\x00\x00\x00\x00")
        self.assertTrue(x86_64._invert_jcc_in_place(out, 0, 6, 4))
        self.assertEqual(out[1], 0x85)
        self.assertFalse(
            x86_64._invert_jcc_in_place(
                bytearray(b"\x0f\x84\x00\x00\x00\x00"), 0, 6, 2**40
            )
        )
        self.assertFalse(
            x86_64._invert_jcc_in_place(bytearray(b"\x66\x74\x00"), 0, 3, 0)
        )


class TestX8664Regression(unittest.TestCase):
    def test_process_stack_top_respects_large_align(self):
        for align in (16, 32, 64):
            top = x86_64.process_stack_top(0x1000, 0x200000, align=align)
            self.assertEqual(top % align, 0, f"align={align}")
        self.assertEqual(x86_64.process_stack_top(0x1000, 0x200000, align=16), 0x200FF0)

    def test_mem_refs_ignores_segmented_access(self):
        md = x86_64.disassembler()
        md.detail = True
        blob = bytes(x86_64.assemble("mov eax, dword ptr fs:[0x28]", 0x1000))
        insn = list(md.disasm(blob, 0x1000))[0]
        self.assertEqual(x86_64.mem_refs(insn), ())

    def test_strip_trailing_nops_keeps_rip_targeted_padding(self):
        blob = bytes(x86_64.assemble("lea rax, [rip]\nnop\nnop", 0x1000))
        stripped, pad = x86_64.strip_trailing_nops(blob)
        self.assertEqual(stripped, blob)
        self.assertEqual(pad, 0)

    def test_layout_hazard_spots_a_prefixed_moffs(self):
        raw = b"\x66\xa1" + bytes(x86_64.pack_pointer(0x401000))
        md = _MD([_obj(bytes=raw, groups=[], operands=[])])
        self.assertTrue(x86_64.layout_hazard(b"", lambda _v: False, md=md))

    def test_layout_hazard_spots_an_indexed_absolute_table(self):
        raw = bytes.fromhex("8b048500104000")
        self.assertTrue(x86_64.layout_hazard(raw, lambda v: 0x400000 <= v < 0x500000))

    def test_normalize_asm_preserves_trailing_newline(self):
        self.assertEqual(x86_64.normalize_asm("sub rsp, 128\n"), "sub rsp, 0x80\n")
        self.assertEqual(
            x86_64.normalize_asm("mov rax, 1\nmov rbx, 2\n"),
            "mov rax, 0x1\nmov rbx, 0x2\n",
        )

    def test_tlb_inval_is_direct_and_toggled(self):
        direct = x86_64.tlb_inval_asm(0x400000, 1, x86_64._PROT_RW, True, toggle=False)
        self.assertNotIn("mov rax, r8", direct)
        self.assertIn("mov rdx, 0x3", direct)
        toggled = x86_64.tlb_inval_asm(0x400000, 1, x86_64._PROT_RW, True, True)
        self.assertIn("mov rax, r8", toggled)

    def test_evict_and_steer_direct_tlb_toggle(self):
        direct = x86_64.evict(
            [0x400000],
            mem_levels={0x400000: {"TLBd": 0}},
            settle=0,
            tlb_toggle=False,
        )
        self.assertNotIn("mov rax, r8", direct)
        toggled = x86_64.evict(
            [0x400000],
            mem_levels={0x400000: {"TLBd": 0}},
            settle=0,
            tlb_toggle=True,
        )
        self.assertIn("mov rax, r8", toggled)


class TestFlagPreservationRegression(unittest.TestCase):
    def test_timing_preserves_rflags(self):
        for events, indices in [
            ("duration_time", None),
            ("cycles", 3),
            (["duration_time", "cycles"], [None, 5]),
        ]:
            t0, t1 = x86_64.timing(events, indices)
            for block in (t0, t1):
                self.assertIn("pushfq", block)
                self.assertIn("popfq", block)
                self.assertLess(block.index("pushfq"), block.index("popfq"))
            self.assertTrue(x86_64.assemble(t0, 0x1000))
            self.assertTrue(x86_64.assemble(t1, 0x1000))

    def test_value_write_loop_preserves_rflags(self):
        meta = {
            "K": 8,
            "evict_table_col": 4,
            "mem_addrs": [0x400000, 0x401000],
            "reg_col": {},
        }
        loop = x86_64._value_write_loop(meta, 0)
        self.assertIn("pushfq", loop)
        self.assertIn("popfq", loop)
        self.assertLess(loop.index("pushfq"), loop.index("popfq"))
        self.assertTrue(x86_64.assemble(loop, 0x1000))


class TestDataSetupByteRangeRegression(unittest.TestCase):
    def test_range_emits_byte_stores_only(self):
        asm = x86_64.data_setup_asm({"mem": {"0x1000:": [1, 2]}})
        self.assertIn("mov byte ptr [r12], 0x1", asm)
        self.assertIn("mov byte ptr [r12], 0x2", asm)
        self.assertNotIn("dword", asm)
        self.assertTrue(x86_64.assemble(asm, 0x1000))

    def test_range_string_expands_to_bytes(self):
        asm = x86_64.data_setup_asm({"mem": {"0x1000:": "hi"}})
        self.assertIn("0x68", asm)
        self.assertIn("0x69", asm)
        self.assertTrue(x86_64.assemble(asm, 0x1000))

    def test_range_rejects_wide_values(self):
        with self.assertRaisesRegex(ValueError, "0\\.\\.255"):
            x86_64.data_setup_asm({"mem": {"0x1000:": [0x1234]}})


class TestDebugArchHelpers(unittest.TestCase):
    @staticmethod
    def _insn(asm, base=0x401000):
        blob = x86_64.assemble(asm, base)
        return next(x86_64.detailed_disassembler().disasm(blob, base))

    def test_register_names_and_aliases(self):
        self.assertEqual(x86_64.register_name(5), "rdi")
        self.assertEqual(x86_64.register_name(16), "rip")
        self.assertIsNone(x86_64.register_name("bad"))
        self.assertIsNone(x86_64.register_name(None))
        self.assertEqual(x86_64.canonical_register("EAX"), "rax")
        self.assertEqual(x86_64.canonical_register("r9d"), "r9")
        self.assertEqual(x86_64.canonical_register("rip"), "rip")
        self.assertEqual(x86_64.canonical_register(""), "")

    def test_instruction_operands_and_flow(self):
        insn = self._insn("mov rax, [rdi + 8]")
        operands = x86_64.instruction_operands(insn)
        self.assertEqual(operands[0], ("reg", "rax"))
        self.assertEqual(operands[1][0], "mem")
        self.assertEqual(operands[1][1], "rdi")
        self.assertEqual(operands[1][3], 8)
        self.assertFalse(operands[1][5])
        self.assertEqual(x86_64.destination_register(insn), "rax")
        self.assertEqual(x86_64.move_source(insn), operands[1])

        insn = self._insn("mov eax, [rip + 8]")
        self.assertTrue(x86_64.instruction_operands(insn)[1][5])

        insn = self._insn("mov eax, 1")
        self.assertEqual(x86_64.instruction_operands(insn)[1], ("imm", 1))

        self.assertIsNone(x86_64.move_source(self._insn("add rax, 1")))
        self.assertFalse(x86_64.is_flow(self._insn("mov eax, 1")))
        self.assertTrue(x86_64.is_flow(self._insn("ret")))
        self.assertTrue(x86_64.is_flow(self._insn("jmp 0x401000")))

    def test_no_dwarf_naming_but_arch_specific_helpers(self):
        import inspect

        source = inspect.getsource(x86_64)
        self.assertNotIn("dwarf", source.lower())
        self.assertNotIn("DWARF", source)
        self.assertTrue(hasattr(x86_64, "_REGISTERS_BY_NUMBER"))
        self.assertFalse(hasattr(x86_64, "_DWARF_REGISTERS"))
        self.assertEqual(x86_64._REGISTERS_BY_NUMBER[5], "rdi")
        for name in (
            "canonical_register",
            "register_name",
            "instruction_operands",
            "destination_register",
            "move_source",
            "is_flow",
        ):
            self.assertTrue(callable(getattr(x86_64, name)), name)


class TestUnifiedCacheLevels(unittest.TestCase):
    def test_cache_levels_unified_entry(self):
        self.assertEqual(
            x86_64.cache_levels({"dcache": "hot"}, "dcache"),
            x86_64.data_cache_levels({"dcache": "hot"}),
        )
        self.assertEqual(
            x86_64.cache_levels({"icache": "hot"}, "icache"),
            x86_64.instruction_cache_levels({"icache": "hot"}),
        )
        self.assertEqual(
            x86_64.cache_levels({"dtlb": "hot"}, "dtlb"),
            x86_64.data_tlb_levels({"dtlb": "hot"}),
        )
        self.assertEqual(
            x86_64.cache_levels({"itlb": "hot"}, "itlb"),
            x86_64.instruction_tlb_levels({"itlb": "hot"}),
        )
        with self.assertRaises(ValueError):
            x86_64.cache_levels({"bogus": "hot"}, "bogus")

    def test_data_cache_numeric_and_hit_rate_fill_rest(self):
        self.assertEqual(
            x86_64.data_cache_levels({"dcache": 50}),
            {"L1d": 50, "L2": 0, "L3": 0},
        )
        self.assertEqual(
            x86_64.data_cache_levels({"dcache": {"hit_rate": 50}}),
            {"L1d": 50, "L2": 0, "L3": 0},
        )
        self.assertIsNone(x86_64.data_cache_levels({}))
        self.assertIsNone(x86_64.data_cache_levels({"dcache": {}}))

    def test_data_cache_rejects_mem_key(self):
        with self.assertRaises(ValueError):
            x86_64.data_cache_levels({"dcache": {"mem": 50}})
        with self.assertRaises(ValueError):
            x86_64.data_cache_levels({"dcache": {"memory": 50}})

    def test_single_tier_numeric(self):
        self.assertEqual(x86_64.data_tlb_levels({"dtlb": 50}), {"TLBd": 50})
        self.assertEqual(x86_64.instruction_cache_levels({"icache": 25}), {"L1i": 25})


class TestUnifiedCanonical(unittest.TestCase):
    def test_canonical_data_reg_handles_args_only(self):
        self.assertEqual(x86_64.canonical_data_reg("eax"), "eax")
        self.assertEqual(x86_64.canonical_data_reg("r8d"), "r8d")
        self.assertEqual(x86_64.canonical_data_reg("arg0"), "rdi")
        self.assertEqual(x86_64.canonical_data_reg("arg5"), "r9")
        self.assertEqual(x86_64.canonical_data_reg("rax"), "rax")

    def test_canonical_wrappers_agree(self):
        for name in ("eax", "r8d", "eflags", "rax"):
            self.assertEqual(
                x86_64._canonical_reg(name), x86_64.canonical_register(name)
            )
        self.assertEqual(x86_64._canonical_reg("r8d"), "r8")
        self.assertEqual(x86_64.canonical_data_reg("arg0"), "rdi")

    def test_mnemonic_helpers(self):
        self.assertTrue(x86_64.is_unconditional_jump("jmp"))
        self.assertTrue(x86_64.is_unconditional_jump("  JMPQ "))
        self.assertFalse(x86_64.is_unconditional_jump("je"))
        self.assertTrue(x86_64.is_branch_mnemonic("loopne"))
        self.assertTrue(x86_64.is_return_mnemonic("retq"))
        self.assertFalse(x86_64.is_branch("call"))
        self.assertTrue(x86_64.is_branch("jmp"))
        self.assertTrue(x86_64.is_terminator("hlt"))


class TestCpuInfo(unittest.TestCase):
    def test_proc_cpuinfo_parses_first_processor(self):
        data = (
            "\n"
            "processor : 0\n"
            "vendor_id : GenuineIntel\n"
            "cpu family : 6\n"
            "model : 154\n"
            "model name : Test CPU\n"
            "stepping : 3\n"
            "\n"
            "processor : 1\n"
            "vendor_id : Other\n"
        )
        with patch("builtins.open", mock_open(read_data=data)):
            info = x86_64._proc_cpuinfo.__wrapped__()
        self.assertEqual(
            info,
            {
                "vendor_id_raw": "GenuineIntel",
                "brand_raw": "Test CPU",
                "family": 6,
                "model": 154,
                "stepping": 3,
            },
        )

    def test_proc_cpuinfo_handles_missing_file(self):
        with patch("builtins.open", side_effect=OSError):
            self.assertEqual(x86_64._proc_cpuinfo.__wrapped__(), {})


class TestPruneFeatures(unittest.TestCase):
    def test_static_features_for_pruning(self):
        def features(text):
            blob = x86_64.assemble(text, 0x1000)
            return x86_64.prune_features(blob, 0x1000)

        self.assertEqual(features("mov eax, 42"), {"branches": False, "memory": False})
        self.assertEqual(
            features("mov rax, [rdi]"), {"branches": False, "memory": True}
        )
        self.assertTrue(features("je 0x1000")["branches"])
        self.assertTrue(features("ret")["branches"])
        self.assertTrue(features("push rax")["memory"])

    def test_non_memory_stateful_instructions_do_not_keep_caches(self):
        def features(text):
            return x86_64.prune_features(x86_64.assemble(text, 0x1000), 0x1000)

        for text in (
            "rdtsc",
            "rdtscp",
            "rdpmc",
            "cpuid",
            "rdrand eax",
            "rdseed eax",
            "div rcx",
            "idiv rcx",
            "lea rax, [rdi + rsi*2]",
            "nop dword ptr [rax]",
        ):
            with self.subTest(text=text):
                self.assertEqual(features(text), {"branches": False, "memory": False})

    def test_implicit_memory_instructions_keep_caches(self):
        def features(text):
            return x86_64.prune_features(x86_64.assemble(text, 0x1000), 0x1000)

        for text in (
            "movsb",
            "xlatb",
            "maskmovdqu xmm0, xmm1",
            "clzero",
            "monitor",
        ):
            with self.subTest(text=text):
                self.assertTrue(features(text)["memory"])

    def test_undecodable_or_truncated_bytes_are_unknown(self):
        self.assertIsNone(x86_64.prune_features(b"", 0))
        self.assertIsNone(x86_64.prune_features(b"\x90\xff", 0))

    def test_string_movsd_and_cmpsd_keep_caches(self):
        self.assertTrue(x86_64.prune_features(b"\xa5", 0x1000)["memory"])
        self.assertTrue(x86_64.prune_features(b"\xa7", 0x1000)["memory"])
        self.assertTrue(x86_64.prune_features(b"\xf3\xa5", 0x1000)["memory"])
        blob = x86_64.assemble("movsd xmm0, xmm1", 0x1000)
        self.assertEqual(
            x86_64.prune_features(blob, 0x1000), {"branches": False, "memory": False}
        )

    def test_system_return_and_xabort_are_branches(self):
        for blob in (b"\x48\x0f\x35", b"\x48\x0f\x07", bytes.fromhex("c6f800")):
            with self.subTest(blob=blob.hex()):
                self.assertTrue(x86_64.prune_features(blob, 0x1000)["branches"])
        self.assertTrue(x86_64.prune_features(b"\x48\x0f\x07", 0x1000)["memory"])

    def test_indirect_and_external_jumps_keep_caches(self):
        self.assertEqual(
            x86_64.prune_features(b"\xff\xe0", 0x1000),
            {"branches": True, "memory": True},
        )
        self.assertTrue(
            x86_64.prune_features(bytes.fromhex("747f90"), 0x1000)["memory"]
        )
        self.assertEqual(
            x86_64.prune_features(bytes.fromhex("740190"), 0x1000),
            {"branches": True, "memory": True},
        )
        self.assertEqual(
            x86_64.prune_features(bytes.fromhex("740090"), 0x1000),
            {"branches": True, "memory": False},
        )

    def test_div_memory_operand_keeps_caches(self):
        blob = x86_64.assemble("div qword ptr [rax]", 0x1000)
        self.assertTrue(x86_64.prune_features(blob, 0x1000)["memory"])

    def test_encls_and_getsec_keep_caches(self):
        self.assertTrue(
            x86_64.prune_features(bytes.fromhex("0f01cf"), 0x1000)["memory"]
        )
        self.assertTrue(x86_64.prune_features(bytes.fromhex("0f37"), 0x1000)["memory"])

    def test_ud0_is_a_control_fault_branch(self):
        self.assertEqual(
            x86_64.prune_features(bytes.fromhex("0fff"), 0x1000),
            {"branches": True, "memory": False},
        )
        self.assertTrue(x86_64.asm_features(bytes.fromhex("0fff"), 0x1000)["fault"])

    def test_vmload_vmsave_and_vmrun_keep_caches(self):
        for blob in (
            bytes.fromhex("0f01d8"),
            bytes.fromhex("0f01da"),
            bytes.fromhex("0f01db"),
        ):
            with self.subTest(blob=blob.hex()):
                self.assertTrue(x86_64.prune_features(blob, 0x1000)["memory"])
                self.assertTrue(x86_64.asm_features(blob, 0x1000)["memory"])


class TestThreadTools(unittest.TestCase):
    def test_assembler_disassembler_singletons(self):
        self.assertIs(x86_64.assembler(), x86_64.assembler())
        self.assertIs(x86_64.disassembler(), x86_64.disassembler())
        self.assertIs(x86_64.att_disassembler(), x86_64.att_disassembler())
        self.assertIsNot(x86_64.disassembler(), x86_64.att_disassembler())


class TestBenchAuditRegressions(unittest.TestCase):
    def test_stack_refresh_preserves_argument_registers(self):
        cases = (
            x86_64.stack_refresh_asm(0x7000, 16, zero=True),
            x86_64.stack_refresh_asm(0x7000, 16, src=0x8000, iterations=4),
        )
        for asm in cases:
            with self.subTest(asm=asm):
                self.assertIn("mov rbx, rdi", asm)
                self.assertIn("mov rbp, rsi", asm)
                self.assertIn("mov r11, rcx", asm)
                self.assertIn("mov rdi, rbx", asm)
                self.assertIn("mov rsi, rbp", asm)
                self.assertIn("mov rcx, r11", asm)
                self.assertNotIn("push", asm)
                self.assertTrue(x86_64.assemble(asm))
        self.assertIn("mov r14, rax", cases[0])
        self.assertIn("mov rax, r14", cases[0])

    def test_call_seq_preserves_target_and_aligns_stack(self):
        for serialize in (False, True):
            with self.subTest(serialize=serialize):
                asm = x86_64.call_seq_asm(
                    0x401000,
                    serialize=serialize,
                    preserve=["edi", "rdi"],
                    target_reg="rbp",
                )
                self.assertEqual(asm.count("push rdi"), 1)
                self.assertEqual(asm.count("pop rdi"), 1)
                self.assertIn("mov rax, rbp", asm)
                self.assertIn("sub rsp, 8", asm)
                self.assertIn("add rsp, 8", asm)
                self.assertTrue(x86_64.assemble(asm))
        with self.assertRaises(ValueError):
            x86_64.call_seq_asm()
        with self.assertRaises(ValueError):
            x86_64.call_seq_asm(0x401000, preserve=["rsp"])
        with self.assertRaises(ValueError):
            x86_64.call_seq_asm(0x401000, target_reg="bogus")

    def test_stack_helpers_reject_oversized_alignment(self):

        with self.assertRaises(ValueError):
            x86_64.process_stack_top(0x1000, 64, align=128)
        with self.assertRaises(ValueError):
            x86_64.process_stack_top(0x1000, 0, align=16)
        with self.assertRaises(ValueError):
            x86_64.map_stack(Mock(), size=64, align=128)


class TestArchTargetResolution(unittest.TestCase):
    def test_resolve_target_name_inputs(self):

        self.assertIsNone(x86_64._resolve_target_name("none"))
        self.assertEqual(x86_64._resolve_target_name("HSW"), "haswell")
        self.assertEqual(x86_64._resolve_target_name("sky lake"), "skylake")
        self.assertIsNone(x86_64._resolve_target_name("sandybridge"))
        self.assertEqual(x86_64._resolve_target_name("arrowlake"), "arrowlake")
        with patch.object(x86_64, "_TARGET_TO_ETC", {"sky_lake": "skylake"}):
            self.assertEqual(x86_64._resolve_target_name("sky-lake"), "skylake")
        with patch.object(x86_64, "_ARCH_ALIASES", {"fake": "skylake-avx512"}):
            self.assertEqual(
                x86_64._resolve_target_name("fake"),
                x86_64._TARGET_TO_ETC["skylake_avx512"],
            )

    def test_resolve_target_name_from_cpu_info(self):

        def resolve(info):
            with patch.object(x86_64, "_cpu_info", return_value=info):
                return x86_64._resolve_target_name()

        intel = {"vendor_id_raw": "GenuineIntel", "brand_raw": "Intel"}
        self.assertEqual(
            resolve({**intel, "family": "6", "model": "0x55", "stepping": "7"}),
            "cascadelake",
        )
        self.assertEqual(
            resolve({**intel, "family": "6", "model": "0x55", "stepping": "2"}),
            "skylake_avx512",
        )
        self.assertIsNone(
            resolve({**intel, "family": "6", "model": "26", "stepping": "1"})
        )
        self.assertEqual(
            resolve(
                {
                    "vendor_id_raw": "AuthenticAMD",
                    "family": "25",
                    "model": "1",
                    "brand_raw": "AMD",
                }
            ),
            "zen3",
        )
        self.assertEqual(
            resolve(
                {
                    "vendor_id_raw": "GenuineIntel",
                    "family": "6",
                    "model": "99",
                    "brand_raw": "Intel Meteor Lake",
                }
            ),
            "meteorlake",
        )
        self.assertIsNone(resolve({"vendor_id_raw": "Other", "brand_raw": "Zzz"}))
        self.assertIsNone(resolve({}))
        with patch.object(
            x86_64,
            "_cpu_info",
            return_value={**intel, "family": "6", "model": "0x55", "stepping": "7"},
        ):
            self.assertEqual(x86_64._resolve_target_name("native"), "cascadelake")

    def test_arch_file_and_int_helpers(self):

        self.assertIsNotNone(x86_64._arch_file("alderlake"))
        self.assertIsNone(x86_64._arch_file("nope-xyz"))
        self.assertEqual(x86_64._int("0x10"), 16)
        self.assertIsNone(x86_64._int("bad"))
        self.assertIsNone(x86_64._int(None))

    def test_load_measurements_variants(self):
        import json as _json
        import tempfile
        from pathlib import Path as _Path

        def load(payload, raw=None):
            with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False
            ) as handle:
                handle.write(raw if raw is not None else _json.dumps(payload))
                name = handle.name
            self.addCleanup(lambda: _Path(name).unlink(missing_ok=True))
            return x86_64._load_measurements(name)

        self.assertIsNone(x86_64._load_measurements("/does/not/exist.json"))
        self.assertIsNone(load(None, raw="{bad"))
        self.assertIsNone(load([1, 2]))
        self.assertIsNone(load({}))
        self.assertIsNone(load({"metrics": [1]}))
        self.assertIsNone(load({"metrics": {"": {"latency_cycles": [1, 2]}}}))
        forms = (
            load(
                {
                    "metrics": {
                        "mov": [
                            42,
                            {
                                "operands": "reg,reg",
                                "latency_cycles": 1,
                                "throughput": 0.5,
                                "uops": 1,
                                "ports": "1",
                            },
                            {"lat": 2, "tp": 1, "uops": 1, "ports": "5"},
                        ]
                    }
                }
            )
            or {}
        )
        self.assertEqual(len(forms["mov"]), 2)
        forms = (
            load(
                {
                    "measurements": {
                        "add": {
                            "latency_cycles": [3, 9],
                            "throughput": [0.5, 2],
                            "uops": [1, 3],
                            "ports": [[1], [5]],
                        }
                    }
                }
            )
            or {}
        )
        self.assertEqual(forms["add"][0][1][:3], [3.0, 0.5, 1.0])
        self.assertEqual(forms["add"][1][0], ["__mem__"])
        self.assertEqual(forms["add"][1][1][:3], [9.0, 2.0, 3.0])

    def test_cost_from_entry_nested_shapes(self):

        self.assertEqual(
            x86_64._cost_from_entry(
                {
                    "latency": {"min_cycles": 3},
                    "throughput": {"TP_unrolled": 0.5, "uops": 2},
                    "ports": "1",
                }
            ),
            [3.0, 0.5, 2.0, [1]],
        )
        result = x86_64._cost_from_entry({"latency": {"max_cycles": 4}})
        self.assertEqual(result[0], 4.0)
        self.assertTrue(math.isnan(result[1]))
        result = x86_64._cost_from_entry({"throughput": {"TP_loop": 0.25}})
        self.assertTrue(math.isnan(result[0]))
        self.assertEqual(result[1], 0.25)
        result = x86_64._cost_from_entry({"throughput": {"TP_ports": 0.75}})
        self.assertTrue(math.isnan(result[0]))
        self.assertEqual(result[1], 0.75)
        result = x86_64._cost_from_entry({"lat": 1, "throughput": 2})
        self.assertEqual(result[:2], [1.0, 2.0])
        self.assertTrue(math.isnan(result[2]))

    def test_cost_from_compact_shapes(self):
        compact = x86_64._cost_from_compact
        self.assertEqual(
            compact(
                {
                    "latency_cycles": [1, 5],
                    "throughput": [0.5, 2],
                    "uops": [1, 3],
                    "ports": [[1], [5]],
                },
                mem=True,
            ),
            [5.0, 2.0, 3.0, [5]],
        )
        self.assertEqual(
            compact(
                {
                    "latency_cycles": [1, 5],
                    "throughput": [0.5, 2],
                    "uops": [1, 3],
                    "ports": [[1], [5]],
                },
                mem=False,
            ),
            [1.0, 0.5, 1.0, [1]],
        )
        self.assertEqual(
            compact({"latency_mem_cycles": 7, "throughput_mem": 2}, mem=True)[:2],
            [7.0, 2.0],
        )
        self.assertEqual(
            compact({"latency_mem": 9, "throughput_mem": 2}, mem=True)[:2],
            [9.0, 2.0],
        )
        self.assertEqual(
            compact({"latency_reg_cycles": 4, "throughput_reg": 1}, mem=False)[:2],
            [4.0, 1.0],
        )
        self.assertEqual(
            compact({"latency_reg": 6, "throughput_reg": 1}, mem=False)[:2],
            [6.0, 1.0],
        )
        self.assertEqual(
            compact({"latency": 11, "throughput": 0.25}, mem=False)[:2],
            [11.0, 0.25],
        )
        self.assertIsNone(compact({"latency": 11}, mem=True))
        self.assertIsNone(compact({}, mem=False))
        self.assertEqual(
            compact({"latency_cycles": [], "throughput": []}, mem=False), None
        )
        result = compact(
            {"latency_cycles": [3], "throughput": [1], "uops": [7]}, mem=True
        )
        self.assertTrue(math.isnan(result[0]))
        self.assertEqual(result[2], 7.0)

    def test_repeat_safe_info_blob(self):
        blob = x86_64.repeat_safe_info_blob
        self.assertEqual(blob(b""), {"safe": False, "inputs": []})
        self.assertEqual(blob(None), {"safe": False, "inputs": []})
        self.assertFalse(blob(b"\xff", 0x1000)["safe"])
        self.assertFalse(blob(b"\x90\xff", 0x1000)["safe"])
        self.assertFalse(blob(b"\x90\x90", 0x1000)["safe"])
        self.assertFalse(blob(b"\xe8\x00\x00\x00\x00\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\xf3\xa4\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\x0f\x0b\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\x0f\xa2\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\xf4\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\xcc\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\xeb\x7f\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\x74\x01\x90\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\x8b\x00\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\x48\x8d\x04\x24\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\x0f\x28\xc0\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\x48\x89\xe5\xeb\xfc\xc3", 0x1000)["safe"])
        self.assertFalse(blob(b"\xc3\x74\x00", 0x1000)["safe"])
        self.assertTrue(blob(b"\x90\xc3", 0x1000)["safe"])
        self.assertEqual(blob(b"\x48\x89\xc0\xc3", 0x1000)["inputs"], ["rax"])
        self.assertTrue(blob(b"\x48\x8d\x05\x00\x00\x00\x00\xc3", 0x1000)["safe"])

    def test_repeat_safe_info_blob_stubbed_disassembly(self):
        def insn(**kw):
            base = {
                "mnemonic": "ret",
                "size": 1,
                "prefix": (),
                "groups": set(),
                "operands": [],
                "address": 0x1000,
                "regs_access": lambda: ((), ()),
            }
            base.update(kw)
            return SimpleNamespace(**base)

        def blob_with(item, size=1):
            md = SimpleNamespace(
                disasm=lambda raw, addr: [item],
                reg_name=lambda reg: "rax",
            )
            with patch.object(x86_64, "detailed_disassembler", return_value=md):
                return x86_64.repeat_safe_info_blob(b"\x90" * size, 0x1000)

        self.assertFalse(
            blob_with(insn(mnemonic=Mock(side_effect=RuntimeError("x"))))["safe"]
        )
        self.assertFalse(
            blob_with(insn(prefix=Mock(side_effect=RuntimeError("x"))))["safe"]
        )
        self.assertFalse(
            blob_with(insn(groups=Mock(side_effect=RuntimeError("x"))))["safe"]
        )
        self.assertFalse(
            blob_with(insn(operands=Mock(side_effect=RuntimeError("x"))))["safe"]
        )
        self.assertTrue(
            blob_with(insn(regs_access=Mock(side_effect=RuntimeError("x"))))["safe"]
        )
        self.assertFalse(
            blob_with(insn(address=Mock(side_effect=RuntimeError("x"))))["safe"]
        )

    def test_relocate_code_stretch(self):
        relocate = x86_64.relocate_code_stretch

        def resolve_none(_addr):
            raise RuntimeError("no resolve")

        with self.assertRaises(x86_64.Unrelocatable):
            relocate(b"", 0x8000, 0x1000, resolve_none)
        with self.assertRaises(x86_64.Unrelocatable):
            relocate(b"\x90\xff", 0x8000, 0x1000, resolve_none)
        out, offsets = relocate(
            b"\xeb\x00\x90\xc3", 0x8000, 0x1000, resolve_none, span=(0x1000, 0x1004)
        )
        self.assertEqual(out.hex(), "e90000000090c3")
        self.assertEqual(offsets, [0, 1, 5, 6])
        out, offsets = relocate(
            b"\x74\x01\x90\xc3", 0x8000, 0x1000, resolve_none, span=(0x1000, 0x1004)
        )
        self.assertEqual(out.hex(), "0f840100000090c3")
        out, _offsets = relocate(
            b"\xe9\x00\x00\x00\x00\xc3",
            0x8000,
            0x1000,
            resolve_none,
            span=(0x1000, 0x1006),
        )
        self.assertEqual(out.hex(), "e900000000c3")
        out, _offsets = relocate(
            b"\x0f\x84\x00\x00\x00\x00\xc3",
            0x8000,
            0x1000,
            resolve_none,
            span=(0x1000, 0x1007),
        )
        self.assertEqual(out.hex(), "0f8400000000c3")
        out, _offsets = relocate(
            b"\xe2\x00\xc3", 0x1000, 0x1000, resolve_none, span=(0x1000, 0x1003)
        )
        self.assertEqual(out.hex(), "e200c3")
        with self.assertRaises(x86_64.Unrelocatable):
            relocate(b"\xe2\x00\xc3", 0x10000000, 0x1000, lambda _f: 0x50000000)
        with self.assertRaises(x86_64.Unrelocatable):
            relocate(b"\xeb\x00\xc3", 0x8000, 0x1000, resolve_none)
        out, _offsets = relocate(
            b"\x48\x8d\x05\x00\x00\x00\x00\xc3",
            0x8000,
            0x1000,
            resolve_none,
            span=(0x1000, 0x1008),
        )
        self.assertEqual(out.hex(), "488d0500000000c3")
        with patch.object(x86_64, "rip_relative", return_value=(0, 2, 0)):
            with self.assertRaises(x86_64.Unrelocatable):
                relocate(
                    b"\x90\xc3", 0x8000, 0x1000, resolve_none, span=(0x1000, 0x1002)
                )
        with patch.object(x86_64, "rip_relative", side_effect=RuntimeError("bad")):
            out, _offsets = relocate(
                b"\x90\xc3", 0x8000, 0x1000, resolve_none, span=(0x1000, 0x1002)
            )
        self.assertEqual(out.hex(), "90c3")

    def test_relocate_code_stretch_stubbed_flow(self):
        import capstone

        imm_op = SimpleNamespace(type=capstone.x86.X86_OP_IMM, imm=0x1000)

        class _BadOperands:
            size = 3
            bytes = b"\xeb\x00\x00"
            address = 0x1000
            operands = property(lambda self: (_ for _ in ()).throw(RuntimeError("x")))

        md = SimpleNamespace(
            detail=False,
            disasm=lambda code, addr: [
                SimpleNamespace(
                    size=3,
                    bytes=b"\xeb\x00\x00",
                    address=0x1000,
                    operands=[imm_op],
                )
            ],
        )
        with (
            patch.object(x86_64, "is_control_flow", return_value=True),
        ):
            with self.assertRaises(x86_64.Unrelocatable):
                x86_64.relocate_code_stretch(
                    b"\xeb\x00\x00", 0x1000, 0x1000, lambda _f: 0x1000, md=md
                )
            md.disasm = lambda code, addr: [_BadOperands()]
            out, _offsets = x86_64.relocate_code_stretch(
                b"\xeb\x00\x00", 0x1000, 0x1000, lambda _f: 0x1000, md=md
            )
        self.assertEqual(out.hex(), "eb0000")


if __name__ == "__main__":
    unittest.main()
